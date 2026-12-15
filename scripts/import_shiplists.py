#!/usr/bin/env python3
"""Import VGA Planets ship lists from the ``!SHIPLST`` collection.

Builds the runtime ship-list library (``shiplists/<id>/``) from the
read-only DOS_F collection, using ``library-manifest.draft.json`` as the
authoritative list of unique ``.DAT`` sets.  Only the Python standard
library is used.

Package layout (see ``specs/archive/m6-shiplists/plan.md`` §4)::

    shiplists/<id>/
      shiplist.json
      HULLSPEC.DAT ENGSPEC.DAT BEAMSPEC.DAT TORPSPEC.DAT TRUEHULL.DAT
      SHIPLIST.TXT | HULLFUNC.TXT     # host text config
      HULLFUNC.TXT                   # client copy for VPA (no Level = lines)
      PCONFIG.SRC                    # optional
      RACE.NM PLANET.NM              # optional

Sources are manifest strings relative to ``--source``.  A plain directory is
written as-is; a ZIP member directory uses ``path::member-dir`` (``.`` means
the archive root), for example ``PLIST/v3/pl32_std.zip::plist3.2``.

Usage::

    python scripts/import_shiplists.py --dry-run
    python scripts/import_shiplists.py
    python scripts/import_shiplists.py --verify
    python scripts/import_shiplists.py --force --verify
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_mod
import json
import re
import shutil
import struct
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = Path("/home/max/DOS_F/!SHIPLST")
DEFAULT_MANIFEST = PROJECT_ROOT / "specs" / "archive" / "m6-shiplists" / "research" / "library-manifest.draft.json"
PCONFIG_TEMPLATE = PROJECT_ROOT / "assets" / "phost" / "pconfig.src"
VERIFY_ROOT = Path("/tmp/opencode/shiplist_verify")

CORE_DAT = (
    "HULLSPEC.DAT",
    "ENGSPEC.DAT",
    "BEAMSPEC.DAT",
    "TORPSPEC.DAT",
    "TRUEHULL.DAT",
)
TRUEHULL_SIZE = 440
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
HULLFUNC_MAGIC = 0xB1297F35


class ImportError_(RuntimeError):
    """A package could not be assembled."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dat_set_signature(files: dict[str, bytes]) -> str:
    """Manifest ``dat_set_sha256``: sha256 of sorted ``NAME:sha256`` lines."""
    lines = sorted(f"{name.upper()}:{sha256(data)}" for name, data in files.items())
    return sha256("\n".join(lines).encode("ascii"))


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def looks_html(data: bytes) -> bool:
    head = data[:300].lower()
    return b"<html" in head or b"<!doctype html" in head


def html_to_text(data: bytes) -> str:
    """Extract the ``<pre>`` body of an HTML-wrapped text file (PLIST24)."""
    text = data.decode("utf-8", errors="replace")
    match = re.search(r"<pre[^>]*>(.*?)</pre>", text, re.S | re.I)
    inner = match.group(1) if match else text
    inner = re.sub(r"<[^>]+>", "", inner)
    return html_mod.unescape(inner)


def encode_text(text: str) -> bytes:
    try:
        return text.encode("latin-1")
    except UnicodeEncodeError:
        return text.encode("utf-8")


def ensure_newline(text: str) -> str:
    if text and not text.endswith(("\n", "\r")):
        return text + "\n"
    return text


def strip_level_lines(text: str) -> tuple[str, int]:
    """Remove ``Level = ...`` lines (VPA 3.67.6 does not understand them)."""
    kept: list[str] = []
    removed = 0
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*level\s*=", line, re.I):
            removed += 1
            continue
        kept.append(line)
    return "".join(kept), removed


def section_body(data: bytes | str, names: tuple[str, ...]) -> str | None:
    """Return the body of the first ``% <name>`` section, header excluded."""
    text = data if isinstance(data, str) else data.decode("latin-1")
    wanted = {name.lower() for name in names}
    body: list[str] = []
    inside = False
    found = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("%"):
            header = stripped[1:].strip().lower()
            inside = header in wanted
            found = found or inside
            continue
        if inside:
            body.append(line)
    if not found:
        return None
    return "".join(body)


def has_section(data: bytes | str, names: tuple[str, ...]) -> bool:
    text = data if isinstance(data, str) else data.decode("latin-1")
    wanted = {name.lower() for name in names}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("%") and stripped[1:].strip().lower() in wanted:
            return True
    return False


def assemble_pconfig(template: bytes, overrides: str) -> bytes:
    """Template pconfig.src with package overrides appended to ``% PHOST``."""
    lines = template.decode("latin-1").splitlines(keepends=True)
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("%") and stripped[1:].strip().lower() == "phost":
            start = index
            break
    if start is None:
        raise ImportError_("в шаблоне pconfig.src нет секции % PHOST")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].strip().startswith("%"):
            end = index
            break
    block = ["# --- ship list overrides ---\n"]
    for line in overrides.rstrip().splitlines():
        block.append(line if line.endswith(("\n", "\r")) else line + "\n")
    if end > 0 and not lines[end - 1].endswith(("\n", "\r")):
        lines[end - 1] = lines[end - 1] + "\n"
    merged = lines[:end] + block + lines[end:]
    return "".join(merged).encode("latin-1")


def decode_hullfunc_dat(data: bytes) -> str:
    """Decode PHost's binary ``hullfunc.dat`` into hullfunc.txt text.

    Format: DWORD magic 0xB1297F35, WORD minor/major, char[32] game name,
    16 service bytes, WORD count, then ``count`` records of
    ``hull, nfunc, nfunc * (function, player-bitfield)`` and a trailer.
    The bitfield bit ``N-1`` means race ``N``.
    """
    if len(data) < 0x38:
        raise ImportError_("hullfunc.dat слишком короткий")
    (magic,) = struct.unpack_from("<I", data, 0)
    if magic != HULLFUNC_MAGIC:
        raise ImportError_(f"hullfunc.dat: неверная сигнатура {magic:#x}")
    (count,) = struct.unpack_from("<H", data, 0x36)
    offset = 0x38
    lines = ["Init = Default", ""]
    try:
        for _ in range(count):
            hull, nfunc = struct.unpack_from("<HH", data, offset)
            offset += 4
            for _ in range(nfunc):
                function, bitfield = struct.unpack_from("<HH", data, offset)
                offset += 4
                lines.append(f"Hull = {hull}")
                lines.append(f"Function = {function}")
                if bitfield != 0xFFFF:
                    races = [
                        str(race)
                        for race in range(1, 13)
                        if bitfield & (1 << (race - 1))
                    ]
                    if races:
                        lines.append("RacesAllowed = - " + " ".join("+" + r for r in races))
                    else:
                        lines.append("RacesAllowed = -")
                lines.append("")
    except struct.error as exc:
        raise ImportError_(f"hullfunc.dat повреждён: {exc}") from exc
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# sources (plain directories and ZIP member directories)
# ---------------------------------------------------------------------------
@dataclass
class SourceRef:
    raw: str
    path: Path
    member: str | None = None
    _names: dict[str, str] | None = field(default=None, repr=False)

    def _zip(self) -> zipfile.ZipFile:
        return zipfile.ZipFile(self.path)

    def names(self) -> dict[str, str]:
        """Map lowercase base name -> exact name of direct children."""
        if self._names is not None:
            return self._names
        if self.member is None:
            names = {
                entry.name.lower(): entry.name
                for entry in sorted(self.path.iterdir())
                if entry.is_file()
            }
        else:
            prefix = "" if self.member in (".", "") else self.member.rstrip("/") + "/"
            names = {}
            with self._zip() as archive:
                for name in archive.namelist():
                    if name.endswith("/") or not name.startswith(prefix):
                        continue
                    rest = name[len(prefix):]
                    if not rest or "/" in rest:
                        continue
                    names.setdefault(rest.lower(), name)
        self._names = names
        return names

    def has(self, name: str) -> bool:
        return name.lower() in self.names()

    def read(self, name: str) -> bytes:
        exact = self.names()[name.lower()]
        if self.member is None:
            return (self.path / exact).read_bytes()
        with self._zip() as archive:
            return archive.read(exact)


def parse_source_ref(raw: str, source_root: Path) -> SourceRef | None:
    path_part, separator, member = raw.partition("::")
    path = Path(path_part)
    if not path.is_absolute():
        path = source_root / path
    if not path.exists():
        return None
    if separator:
        if not path.is_file():
            return None
        return SourceRef(raw, path, member.strip() or ".")
    if path.is_file():
        if path.suffix.lower() == ".zip":
            return SourceRef(raw, path, ".")
        return None
    return SourceRef(raw, path, None)


def resolve_sources(entry: dict, source_root: Path) -> list[SourceRef]:
    refs: list[SourceRef] = []
    for raw in entry.get("source", []):
        ref = parse_source_ref(raw, source_root)
        if ref is None:
            print(f"    ! источник не найден: {raw}")
            continue
        refs.append(ref)
    return refs


# ---------------------------------------------------------------------------
# package assembly
# ---------------------------------------------------------------------------
@dataclass
class Package:
    entry: dict
    primary: SourceRef
    dat_files: dict[str, bytes]
    shiplist: bytes | None
    hullfunc: bytes | None
    hullfunc_origin: str | None
    pconfig: bytes | None
    pconfig_origin: str | None
    race_nm: bytes | None
    planet_nm: bytes | None
    operations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


def _score(ref: SourceRef) -> int:
    score = 0
    for name, weight in (
        ("shiplist.txt", 8),
        ("hullfunc.txt", 4),
        ("hullfunc.dat", 2),
        ("pconfig.src", 4),
        ("race.nm", 2),
        ("planet.nm", 2),
    ):
        if ref.has(name):
            score += weight
    return score


def _detect_combat(kind: str, pconfig: bytes | None, shiplist: bytes | None) -> str:
    for blob in (pconfig, shiplist):
        if not blob:
            continue
        match = re.search(
            rb"AllowAlternativeCombat\s*=\s*(\w+)", blob, re.I
        )
        if match:
            return "alternative" if match.group(1).lower() in (b"yes", b"true", b"1") else "standard"
    return "alternative" if kind.upper() == "PHOST" else "standard"


def build_package(entry: dict, refs: list[SourceRef]) -> Package:
    entry_id = entry.get("id", "?")
    if not ID_RE.match(entry_id):
        raise ImportError_(f"недопустимый id: {entry_id!r}")
    expected = entry.get("dat_set_sha256")
    if not expected:
        raise ImportError_(f"{entry_id}: в манифесте нет dat_set_sha256")

    warnings: list[str] = []
    valid: list[tuple[SourceRef, dict[str, bytes]]] = []
    for ref in refs:
        try:
            files = {name: ref.read(name) for name in CORE_DAT}
        except KeyError as exc:
            warnings.append(f"{ref.raw}: отсутствует {exc.args[0]}")
            continue
        signature = dat_set_signature(files)
        if signature != expected:
            warnings.append(
                f"{ref.raw}: набор .DAT не совпадает с манифестом "
                f"({signature[:16]} != {expected[:16]})"
            )
            continue
        host_files = entry.get("host_files") or {}
        for name, data in files.items():
            want = host_files.get(name)
            if want and sha256(data) != want:
                warnings.append(f"{ref.raw}: {name} sha256 не совпадает с манифестом")
        valid.append((ref, files))
    if not valid:
        raise ImportError_(f"{entry_id}: не найден ни один совместимый источник")

    # Canonical source: the most complete copy; manifest order breaks ties.
    primary, dat_files = max(
        enumerate(valid), key=lambda item: (_score(item[1][0]), -item[0])
    )[1]
    dat_files = dict(dat_files)

    operations: list[str] = []
    truehull = dat_files["TRUEHULL.DAT"]
    if len(truehull) < TRUEHULL_SIZE:
        raise ImportError_(
            f"{entry_id}: TRUEHULL.DAT {len(truehull)} байт, нужно >= {TRUEHULL_SIZE}"
        )
    if len(truehull) > TRUEHULL_SIZE:
        operations.append(f"TRUEHULL.DAT {len(truehull)} -> {TRUEHULL_SIZE} байт")
        dat_files["TRUEHULL.DAT"] = truehull[:TRUEHULL_SIZE]

    valid_refs = [ref for ref, _ in valid]

    shiplist: bytes | None = None
    shiplist_ref: SourceRef | None = None
    for ref in valid_refs:
        if ref.has("shiplist.txt"):
            shiplist = ref.read("shiplist.txt")
            shiplist_ref = ref
            break

    plain_hullfunc: tuple[SourceRef, bytes] | None = None
    html_hullfunc: tuple[SourceRef, bytes] | None = None
    binary_hullfunc: tuple[SourceRef, bytes] | None = None
    pconfig: bytes | None = None
    pconfig_ref: SourceRef | None = None
    race_nm: bytes | None = None
    planet_nm: bytes | None = None
    for ref in valid_refs:
        if ref.has("hullfunc.txt"):
            data = ref.read("hullfunc.txt")
            if looks_html(data):
                html_hullfunc = html_hullfunc or (ref, data)
            else:
                plain_hullfunc = plain_hullfunc or (ref, data)
        if ref.has("hullfunc.dat") and binary_hullfunc is None:
            binary_hullfunc = (ref, ref.read("hullfunc.dat"))
        if ref.has("pconfig.src") and pconfig is None:
            pconfig = ref.read("pconfig.src")
            pconfig_ref = ref
        if ref.has("race.nm") and race_nm is None:
            race_nm = ref.read("race.nm")
        if ref.has("planet.nm") and planet_nm is None:
            planet_nm = ref.read("planet.nm")

    hullfunc_text: str | None = None
    hullfunc_origin: str | None = None
    if plain_hullfunc is not None:
        hullfunc_text = plain_hullfunc[1].decode("latin-1")
        hullfunc_origin = "hullfunc.txt"
    elif html_hullfunc is not None:
        hullfunc_text = html_to_text(html_hullfunc[1])
        hullfunc_origin = "hullfunc.txt (HTML <pre>)"
    elif shiplist is not None and section_body(shiplist, ("hullfunc",)) is not None:
        hullfunc_text = section_body(shiplist, ("hullfunc",))
        hullfunc_origin = "%HULLFUNC из SHIPLIST.TXT"
    elif binary_hullfunc is not None:
        hullfunc_text = decode_hullfunc_dat(binary_hullfunc[1])
        hullfunc_origin = "hullfunc.dat"

    hullfunc: bytes | None = None
    if hullfunc_text is not None:
        client_text, removed = strip_level_lines(hullfunc_text)
        client_text = ensure_newline(client_text)
        if removed:
            operations.append(f"HULLFUNC.TXT: удалено Level-строк: {removed}")
        if client_text.strip():
            hullfunc = encode_text(client_text)
            operations.append(f"HULLFUNC.TXT <- {hullfunc_origin}")
        else:
            warnings.append("HULLFUNC.TXT пустой после нормализации")
    if shiplist is not None:
        operations.append(f"SHIPLIST.TXT <- {shiplist_ref.raw if shiplist_ref else 'источник'}")

    pconfig_origin: str | None = None
    if pconfig is not None:
        pconfig_origin = f"PCONFIG.SRC <- {pconfig_ref.raw if pconfig_ref else 'источник'}"
        operations.append(pconfig_origin)
    elif shiplist is not None and has_section(shiplist, ("phost",)):
        if PCONFIG_TEMPLATE.exists():
            overrides = section_body(shiplist, ("phost",)) or ""
            pconfig = assemble_pconfig(PCONFIG_TEMPLATE.read_bytes(), overrides)
            pconfig_origin = "PCONFIG.SRC <- шаблон + % PHOST из SHIPLIST.TXT"
            operations.append(pconfig_origin)
        else:
            warnings.append(f"нет шаблона {PCONFIG_TEMPLATE}, PCONFIG.SRC не собран")

    if race_nm is not None:
        operations.append("RACE.NM <- источник")
    if planet_nm is not None:
        operations.append("PLANET.NM <- источник")
    for excluded in ("XYPLAN.DAT", "HCONFIG.HST", "PATH.DAT"):
        if any(ref.has(excluded) for ref in valid_refs):
            operations.append(f"игнорируется {excluded}")
    if binary_hullfunc is not None and hullfunc_origin != "hullfunc.dat":
        operations.append("игнорируется HULLFUNC.DAT")

    kind = entry.get("kind", "")
    client_hullfunc: str | None
    if hullfunc is None:
        client_hullfunc = None
    elif hullfunc_origin == "%HULLFUNC из SHIPLIST.TXT":
        client_hullfunc = "shiplist.txt"
    else:
        client_hullfunc = "hullfunc.txt"

    name = entry.get("name", entry_id)
    version = entry.get("version", "")
    title = name if version and version.lower() in name.lower() else f"{name} {version}".strip()
    description = (
        f"{title} ({kind} ship list, {entry.get('era', 'unknown era')}). "
        f"Author: {entry.get('author', 'not stated')}."
    )
    all_warnings = list(entry.get("warnings") or []) + warnings
    metadata = {
        "format": 1,
        "id": entry_id,
        "name": entry.get("name", entry_id),
        "version": entry.get("version", ""),
        "author": entry.get("author", ""),
        "era": entry.get("era", ""),
        "description": description,
        "source": primary.raw,
        "dat_set_sha256": expected,
        "status": entry.get("status", "ok"),
        "category": entry.get("category", ""),
        "repair_notes": entry.get("repair_notes", "-"),
        "warnings": all_warnings,
        "client_hullfunc": client_hullfunc,
        "combat": _detect_combat(kind, pconfig, shiplist),
    }
    return Package(
        entry=entry,
        primary=primary,
        dat_files=dat_files,
        shiplist=shiplist,
        hullfunc=hullfunc,
        hullfunc_origin=hullfunc_origin,
        pconfig=pconfig,
        pconfig_origin=pconfig_origin,
        race_nm=race_nm,
        planet_nm=planet_nm,
        operations=operations,
        warnings=warnings,
        metadata=metadata,
    )


def package_files(package: Package) -> dict[str, bytes]:
    files = dict(package.dat_files)
    if package.shiplist is not None:
        files["SHIPLIST.TXT"] = package.shiplist
    if package.hullfunc is not None:
        files["HULLFUNC.TXT"] = package.hullfunc
    if package.pconfig is not None:
        files["PCONFIG.SRC"] = package.pconfig
    if package.race_nm is not None:
        files["RACE.NM"] = package.race_nm
    if package.planet_nm is not None:
        files["PLANET.NM"] = package.planet_nm
    files["shiplist.json"] = (
        json.dumps(package.metadata, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    return files


def write_package(package: Package, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{destination.name}.import"
    if temporary.exists():
        shutil.rmtree(temporary)
    temporary.mkdir()
    try:
        for name, data in package_files(package).items():
            (temporary / name).write_bytes(data)
        if destination.exists():
            shutil.rmtree(destination)
        temporary.rename(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


# ---------------------------------------------------------------------------
# target index and verification
# ---------------------------------------------------------------------------
def existing_index(target: Path) -> dict[str, str]:
    index: dict[str, str] = {}
    if not target.exists():
        return index
    for entry in target.iterdir():
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        metadata = read_json(entry / "shiplist.json") or {}
        signature = metadata.get("dat_set_sha256")
        if signature:
            index[signature] = entry.name
    return index


def default_target() -> Path:
    try:
        from vgap_host.workspace import load_workspace

        root = getattr(load_workspace(), "shiplists_root", None)
        if root:
            return Path(root)
    except Exception:
        pass
    return PROJECT_ROOT / "shiplists"


def replace_game_file(game_dir: Path, name: str, data: bytes) -> Path:
    matches = [entry for entry in game_dir.iterdir() if entry.name.lower() == name.lower()]
    target = matches[0] if matches else game_dir / name.lower()
    target.write_bytes(data)
    return target


def host_log_tail(game_dir: Path, lines: int = 25) -> str:
    path = game_dir / "host.log"
    if not path.exists():
        return ""
    text = path.read_text(encoding="cp1251", errors="replace")
    meaningful = [
        line
        for line in text.splitlines()
        if line.strip() and not line.strip().lower().startswith("generating result file")
    ]
    tail = (meaningful or text.splitlines())[-lines:]
    return "\n".join(tail)


def verify_package(package_dir: Path, package_id: str, keep: bool = False) -> tuple[bool, str]:
    """Master a throw-away universe with the package files and run turn 1."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from vgap_host.master import create_universe
    from vgap_host.phost import PhostEngine

    VERIFY_ROOT.mkdir(parents=True, exist_ok=True)
    game = VERIFY_ROOT / package_id
    if game.exists():
        shutil.rmtree(game)
    try:
        create_universe(game, seed=42, force=True)
    except Exception as exc:  # noqa: BLE001 - report, keep going
        return False, f"create_universe: {exc}"
    for name in CORE_DAT + ("SHIPLIST.TXT", "HULLFUNC.TXT", "PCONFIG.SRC"):
        source = package_dir / name
        if source.exists():
            replace_game_file(game, name, source.read_bytes())
    try:
        engine = PhostEngine(game)
        engine.run_turns(1)
        ok = engine.current_turn() == 1
        error = "" if ok else f"счётчик хода не продвинулся: {engine.current_turn()}"
    except Exception as exc:  # noqa: BLE001 - a package may legitimately fail
        ok = False
        error = str(exc)
    tail = host_log_tail(game)
    if ok and not keep:
        shutil.rmtree(game, ignore_errors=True)
    return ok, tail or error


def mark_broken(package_dir: Path) -> None:
    metadata = read_json(package_dir / "shiplist.json")
    if metadata is None:
        return
    metadata["status"] = "broken"
    write_json(package_dir / "shiplist.json", metadata)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Импорт библиотеки ship-list'ов из коллекции !SHIPLST.",
    )
    parser.add_argument(
        "--source",
        default=str(DEFAULT_SOURCE),
        help=f"каталог коллекции (по умолчанию {DEFAULT_SOURCE})",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="каталог библиотеки (по умолчанию shiplists_root или ./shiplists)",
    )
    parser.add_argument(
        "--manifest",
        default=str(DEFAULT_MANIFEST),
        help="JSON-манифест библиотеки",
    )
    parser.add_argument("--dry-run", action="store_true", help="только отчёт, ничего не писать")
    parser.add_argument("--verify", action="store_true", help="прогнать ход 1 PHost для каждого пакета")
    parser.add_argument("--force", action="store_true", help="перезаписать существующие пакеты")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    source_root = Path(args.source).expanduser()
    manifest_path = Path(args.manifest).expanduser()
    target = Path(args.target).expanduser() if args.target else default_target()

    if not source_root.is_dir():
        print(f"ошибка: источник не найден: {source_root}", file=sys.stderr)
        return 2
    if not manifest_path.is_file():
        print(f"ошибка: манифест не найден: {manifest_path}", file=sys.stderr)
        return 2
    manifest = read_json(manifest_path)
    if manifest is None:
        print(f"ошибка: не удалось прочитать манифест {manifest_path}", file=sys.stderr)
        return 2
    entries = manifest.get("entries") or []

    # Deduplicate the manifest by the .DAT set signature.
    unique: list[dict] = []
    seen: dict[str, str] = {}
    duplicates: list[tuple[str, str]] = []
    for entry in entries:
        signature = entry.get("dat_set_sha256")
        if not signature:
            continue
        if signature in seen:
            duplicates.append((entry.get("id", "?"), seen[signature]))
            continue
        seen[signature] = entry.get("id", "?")
        unique.append(entry)

    print(f"Источник: {source_root}")
    print(f"Манифест: {manifest_path}")
    print(f"Библиотека: {target}{' (dry-run)' if args.dry_run else ''}")
    print(
        f"Записей в манифесте: {len(entries)}, уникальных наборов: {len(unique)}, "
        f"дублей: {len(duplicates)}"
    )
    for duplicate_id, original_id in duplicates:
        print(f"  дубль: {duplicate_id} = {original_id}")

    index = existing_index(target)
    results: list[tuple[dict, str]] = []
    errors = 0
    for entry in unique:
        entry_id = entry.get("id", "?")
        refs = resolve_sources(entry, source_root)
        if not refs:
            print(f"  [{entry_id}] ошибка: нет доступных источников")
            results.append((entry, "error"))
            errors += 1
            continue
        try:
            package = build_package(entry, refs)
        except ImportError_ as exc:
            print(f"  [{entry_id}] ошибка: {exc}")
            results.append((entry, "error"))
            errors += 1
            continue

        destination = target / entry_id
        signature = package.metadata["dat_set_sha256"]
        action: str
        if destination.exists() and not args.force:
            metadata = read_json(destination / "shiplist.json") or {}
            if metadata.get("dat_set_sha256") == signature:
                action = "unchanged"
            else:
                action = "skipped"
        elif not args.force and signature in index and index[signature] != entry_id:
            action = "duplicate"
        else:
            action = "replaced" if destination.exists() else "created"

        if action in ("created", "replaced"):
            if args.dry_run:
                print(f"  [{entry_id}] будет {action[:-1] if action.endswith('d') else action}: {package.primary.raw}")
            else:
                write_package(package, destination)
                print(f"  [{entry_id}] {action}: {package.primary.raw}")
                index[signature] = entry_id
        else:
            print(f"  [{entry_id}] {action}: {package.primary.raw}")
        for operation in package.operations:
            print(f"      - {operation}")
        for warning in package.warnings:
            print(f"      ! {warning}")
        results.append((entry, action))

    verified_ok = 0
    verified_fail = 0
    if args.verify:
        if args.dry_run:
            print("--verify пропущен в режиме --dry-run")
        else:
            print("Проверка хода 1 (PHost):")
            for entry, action in results:
                if action in ("error", "skipped", "duplicate"):
                    continue
                package_dir = target / entry["id"]
                if not package_dir.is_dir():
                    continue
                ok, tail = verify_package(package_dir, entry["id"])
                if ok:
                    verified_ok += 1
                    print(f"  [{entry['id']}] OK")
                else:
                    verified_fail += 1
                    mark_broken(package_dir)
                    print(f"  [{entry['id']}] FAIL (status=broken)")
                if tail:
                    for line in tail.splitlines()[-10:]:
                        print(f"      | {line}")

    counts = {name: 0 for name in ("created", "replaced", "unchanged", "skipped", "duplicate", "error")}
    for _, action in results:
        counts[action] = counts.get(action, 0) + 1
    print("Итог:")
    print(
        f"  создано {counts['created']}, заменено {counts['replaced']}, "
        f"без изменений {counts['unchanged']}, пропущено {counts['skipped']}, "
        f"дублей {counts['duplicate']}, ошибок {counts['error']}"
    )
    if args.verify and not args.dry_run:
        print(f"  проверка хода 1: OK {verified_ok}, fail {verified_fail}")
    if args.dry_run:
        print("  DRY-RUN: ничего не записано")
    return 0 if errors == 0 and verified_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
