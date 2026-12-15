"""Ship-list library: discovery, validation and installation.

A ship list is a set of binary ``.DAT`` files (hulls, engines, beams, torpedoes
and the hull/player assignment table) plus optional text configuration
(``shiplist.txt`` / ``hullfunc.txt``), race/planet names and a PHost
``pconfig.src``.  Packages live in one directory (``shiplists_root``) and each
package is a subdirectory with an id matching :data:`ID_RE`.

The module is deliberately file based and dependency free: the web panel only
needs to list packages, validate them before a universe is created and copy the
right files into a game directory.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .workspace import PROJECT_ROOT, load_workspace

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
REQUIRED_SPECS = {
    "hullspec.dat": 6300,
    "engspec.dat": 598,
    "beamspec.dat": 360,
    "torpspec.dat": 470,
}
TRUEHULL_NAME = "truehull.dat"
TRUEHULL_SIZE = 440
RACE_NM_SIZE = 682
PLANET_NM_SIZE = 10000
METADATA_NAME = "shiplist.json"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

#: Files which are sometimes shipped inside a package but must not be used.
IGNORED_FILES = ("xyplan.dat", "hconfig.hst", "path.dat", "hullfunc.dat")

_MAX_HULLS = 105
_MAX_TRUEHULL_ENTRIES = 220
#: Size of one ``HULLSPEC.DAT`` record (30-byte name plus 30 bytes of data).
_HULLSPEC_RECORD_SIZE = 60


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class ShipListInfo:
    """One ship-list package as seen by the library/API."""

    id: str
    name: str
    version: str = ""
    author: str = ""
    era: str = ""
    description: str = ""
    path: Path = field(default_factory=lambda: Path("."))
    source: str = ""
    combat: str = ""
    valid: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def shiplists_root() -> Path:
    """Return the configured ship-list library directory."""

    root = load_workspace().shiplists_root
    if root is None:  # pragma: no cover - workspace always resolves a default
        return (PROJECT_ROOT / "shiplists").resolve()
    return Path(root)


def _find_file(directory: Path, name: str) -> Path | None:
    """Find *name* in *directory*, case-insensitively (DOS package names)."""

    if not directory.is_dir():
        return None
    direct = directory / name
    if direct.is_file():
        return direct
    wanted = name.lower()
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return None
    for entry in entries:
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def _decode_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _metadata_path(path: str | Path) -> Path:
    target = Path(path)
    if target.is_dir():
        return target / METADATA_NAME
    if target.suffix.lower() == ".json":
        return target
    return target / METADATA_NAME


def read_metadata(path: str | Path) -> dict:
    """Read ``shiplist.json``; missing or broken files yield ``{}``."""

    target = _metadata_path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_metadata(path: str | Path, data: dict) -> Path:
    """Write *data* as ``shiplist.json``; returns the written file."""

    target = _metadata_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def _meta_str(metadata: dict, key: str, default: str = "") -> str:
    value = metadata.get(key, default)
    return default if value is None else str(value)


def _build_info(path: Path) -> ShipListInfo:
    path = path.resolve()
    metadata = read_metadata(path)
    errors, warnings = validate_package(path)
    meta_warnings = metadata.get("warnings")
    if isinstance(meta_warnings, list):
        warnings.extend(str(item) for item in meta_warnings)
    try:
        files = sorted(
            entry.name for entry in path.iterdir() if entry.is_file()
        )
    except OSError:
        files = []
    return ShipListInfo(
        id=path.name,
        name=_meta_str(metadata, "name") or path.name,
        version=_meta_str(metadata, "version"),
        author=_meta_str(metadata, "author"),
        era=_meta_str(metadata, "era"),
        description=_meta_str(metadata, "description"),
        path=path,
        source=_meta_str(metadata, "source"),
        combat=_meta_str(metadata, "combat"),
        valid=not errors,
        errors=errors,
        warnings=warnings,
        files=files,
    )


# ---------------------------------------------------------------------------
# Library discovery
# ---------------------------------------------------------------------------
def list_shiplists(root: str | Path | None = None) -> list[ShipListInfo]:
    """List packages in *root* (default :func:`shiplists_root`).

    Only directories which carry metadata or at least one ``.DAT`` file are
    considered packages.  The result is sorted by display name, then id.
    """

    base = Path(root) if root is not None else shiplists_root()
    base = base.expanduser()
    if not base.is_dir():
        return []
    result: list[ShipListInfo] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        has_metadata = _find_file(entry, METADATA_NAME) is not None
        has_dat = any(
            item.is_file() and item.suffix.lower() == ".dat"
            for item in entry.iterdir()
        )
        if has_metadata or has_dat:
            result.append(_build_info(entry))
    result.sort(key=lambda info: (info.name.lower(), info.id))
    return result


def get_shiplist(
    shiplist_id: str, root: str | Path | None = None
) -> ShipListInfo:
    """Return one package by id, refusing anything outside *root*."""

    base = Path(root) if root is not None else shiplists_root()
    base = base.expanduser().resolve()
    if not isinstance(shiplist_id, str) or not ID_RE.fullmatch(shiplist_id):
        raise ValueError(f"недопустимый id ship-list'а: {shiplist_id!r}")
    candidate = (base / shiplist_id).resolve()
    if candidate == base or not candidate.is_relative_to(base):
        raise ValueError(f"ship-list вне каталога библиотеки: {shiplist_id!r}")
    if not candidate.is_dir():
        raise ValueError(f"ship-list не найден: {shiplist_id}")
    return _build_info(candidate)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def _parse_sections(text: str) -> tuple[list[str], dict[str, list[tuple[str, str]]]]:
    sections: list[str] = []
    assignments: dict[str, list[tuple[str, str]]] = {}
    current = ""
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("%"):
            current = line[1:].strip().lower()
            sections.append(current)
            assignments.setdefault(current, [])
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        assignments.setdefault(current, []).append(
            (key.strip().lower(), value.strip())
        )
    return sections, assignments


def _assignments(text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("%"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        result.setdefault(key.strip().lower(), []).append(value.strip())
    return result


def _hull_numbers(value: str) -> list[int]:
    text = re.sub(r"\([^)]*\)", " ", value)
    numbers: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part or part == "*":
            continue
        match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if match:
            numbers.extend((int(match.group(1)), int(match.group(2))))
            continue
        match = re.match(r"(\d+)", part)
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def _validate_hullfunc_text(
    text: str, filename: str, errors: list[str]
) -> None:
    hull_set = False
    function_set = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip().lower()
        value = value.strip()
        if key == "hull":
            hull_set = True
            for hull in _hull_numbers(value):
                if not 1 <= hull <= _MAX_HULLS:
                    errors.append(
                        f"{filename}: Hull = {hull} вне диапазона 1..{_MAX_HULLS} "
                        f"(строка {lineno})"
                    )
        elif key == "function":
            function_set = True
            match = re.match(r"(\d+)", value)
            if match and not 0 <= int(match.group(1)) <= 32767:
                errors.append(
                    f"{filename}: Function = {match.group(1)} вне диапазона "
                    f"0..32767 (строка {lineno})"
                )
        elif key in ("racesallowed", "playersallowed"):
            if not (hull_set and function_set):
                errors.append(
                    f"{filename}: {key.capitalize()} без предшествующих Hull и "
                    f"Function (строка {lineno})"
                )


def validate_package(path: str | Path) -> tuple[list[str], list[str]]:
    """Validate one package directory.

    Returns ``(errors, warnings)``.  Errors make a package unusable; warnings
    are compatibility hints.
    """

    errors: list[str] = []
    warnings: list[str] = []
    directory = Path(path)
    if not directory.is_dir():
        return [f"каталог ship-list'а не найден: {directory}"], warnings

    # Required binary specs -------------------------------------------------
    for name, expected in REQUIRED_SPECS.items():
        found = _find_file(directory, name)
        if found is None:
            errors.append(f"отсутствует обязательный файл: {name}")
        else:
            size = found.stat().st_size
            if size != expected:
                errors.append(
                    f"{name}: ожидается {expected} байт, получено {size}"
                )

    # TRUEHULL -------------------------------------------------------------
    truehull = _find_file(directory, TRUEHULL_NAME)
    truehull_values: tuple[int, ...] | None = None
    if truehull is None:
        errors.append(f"отсутствует обязательный файл: {TRUEHULL_NAME}")
    else:
        raw = truehull.read_bytes()
        if len(raw) < TRUEHULL_SIZE:
            errors.append(
                f"{TRUEHULL_NAME}: ожидается не менее {TRUEHULL_SIZE} байт, "
                f"получено {len(raw)}"
            )
        else:
            if len(raw) > TRUEHULL_SIZE:
                warnings.append(
                    f"{TRUEHULL_NAME}: {len(raw)} байт, используется первые "
                    f"{TRUEHULL_SIZE}"
                )
            truehull_values = struct.unpack_from(
                f"<{_MAX_TRUEHULL_ENTRIES}H", raw, 0
            )
            bad = sorted({value for value in truehull_values if value > _MAX_HULLS})
            if bad:
                errors.append(
                    f"{TRUEHULL_NAME}: значения вне 0..{_MAX_HULLS}: {bad}"
                )
            for race in range(1, 12):
                block = truehull_values[(race - 1) * 20:race * 20]
                if not any(block):
                    warnings.append(
                        f"{TRUEHULL_NAME}: у расы {race} нет ни одного корпуса"
                    )

    # HULLSPEC -------------------------------------------------------------
    hullspec = _find_file(directory, "hullspec.dat")
    if (
        hullspec is not None
        and hullspec.stat().st_size == REQUIRED_SPECS["hullspec.dat"]
        and truehull_values is not None
    ):
        raw = hullspec.read_bytes()
        for hull in sorted({value for value in truehull_values if value}):
            offset = (hull - 1) * 60
            name = raw[offset:offset + 30].split(b"\x00", 1)[0].strip()
            if not name:
                warnings.append(
                    f"hullspec.dat: пустое имя корпуса #{hull}, на который "
                    f"ссылается {TRUEHULL_NAME}"
                )

    # Name files -----------------------------------------------------------
    for name, expected in (
        ("race.nm", RACE_NM_SIZE),
        ("planet.nm", PLANET_NM_SIZE),
    ):
        found = _find_file(directory, name)
        if found is not None:
            size = found.stat().st_size
            if size != expected:
                errors.append(f"{name}: ожидается {expected} байт, получено {size}")

    # shiplist.txt ---------------------------------------------------------
    shiplist = _find_file(directory, "shiplist.txt")
    if shiplist is not None:
        text = _decode_text(shiplist.read_bytes())
        sections, assignments = _parse_sections(text)
        if not sections:
            errors.append("shiplist.txt: нет ни одной %-секции")
        if "phost" not in sections:
            warnings.append("shiplist.txt: нет секции % PHOST")
        hullfunc_lines = assignments.get("hullfunc", [])
        init_values = [
            value
            for key, value in hullfunc_lines
            if key in ("init", "initialize")
        ]
        if "hullfunc" in sections and not init_values:
            warnings.append(
                "shiplist.txt: секция % HULLFUNC без Init/Initialize"
            )
        for values in assignments.values():
            for key, value in values:
                if key in ("init", "initialize") and value.lower().startswith("clear"):
                    warnings.append(
                        "shiplist.txt: Init = Clear может сбросить стартовые "
                        "назначения способностей"
                    )

    # hullfunc.txt ---------------------------------------------------------
    hullfunc = _find_file(directory, "hullfunc.txt")
    if hullfunc is not None:
        _validate_hullfunc_text(
            _decode_text(hullfunc.read_bytes()), "hullfunc.txt", errors
        )

    # pconfig.src ----------------------------------------------------------
    pconfig = _find_file(directory, "pconfig.src")
    if pconfig is not None:
        values = _assignments(_decode_text(pconfig.read_bytes()))
        if any(
            item.lower().startswith("yes")
            for item in values.get("allowincompatibleconfiguration", [])
        ):
            warnings.append(
                "pconfig.src: AllowIncompatibleConfiguration = Yes"
            )
        if any(
            item.lower().startswith("yes")
            for item in values.get("maptruehullbyplayerrace", [])
        ):
            warnings.append("pconfig.src: MapTruehullByPlayerRace = Yes")
        for item in values.get("playerrace", []):
            for token in re.findall(r"-?\d+", item):
                if not 1 <= int(token) <= 11:
                    warnings.append(
                        f"pconfig.src: PlayerRace = {token} вне диапазона 1..11"
                    )

    # Files which are part of other tools / the map section ---------------
    for name in IGNORED_FILES:
        found = _find_file(directory, name)
        if found is not None:
            warnings.append(f"{found.name} игнорируется")

    return errors, warnings


# ---------------------------------------------------------------------------
# Package resolution / client hull functions
# ---------------------------------------------------------------------------
def _resolve_package(package: ShipListInfo | str | Path) -> Path:
    if isinstance(package, ShipListInfo):
        return Path(package.path)
    if isinstance(package, Path):
        return package
    if isinstance(package, str):
        candidate = Path(package)
        if (
            candidate.exists()
            or candidate.is_absolute()
            or "/" in package
            or "\\" in package
        ):
            return candidate
        return get_shiplist(package).path
    raise TypeError(f"неподдерживаемый тип пакета: {type(package)!r}")


def _section_bytes(raw: bytes, section: str) -> bytes:
    header = re.compile(
        rb"^\s*%\s*" + re.escape(section.encode("ascii")) + rb"\b",
        re.IGNORECASE,
    )
    any_header = re.compile(rb"^\s*%")
    output: list[bytes] = []
    inside = False
    for line in raw.splitlines(keepends=True):
        if any_header.match(line):
            if inside:
                break
            inside = bool(header.match(line))
            continue
        if inside:
            output.append(line)
    return b"".join(output)


def _strip_level_lines(raw: bytes) -> bytes:
    output = []
    for line in raw.splitlines(keepends=True):
        if re.match(rb"^\s*level\s*=", line, re.IGNORECASE):
            continue
        output.append(line)
    return b"".join(output)


def _hull_count(directory: Path) -> int:
    """Return the number of hulls defined by the package's ``HULLSPEC.DAT``.

    VPA stores one hull per 60-byte record.  A missing or empty file falls
    back to :data:`_MAX_HULLS` (105), the number VPA itself supports.
    """

    hullspec = _find_file(directory, "hullspec.dat")
    if hullspec is None:
        return _MAX_HULLS
    try:
        size = hullspec.stat().st_size
    except OSError:
        return _MAX_HULLS
    count = size // _HULLSPEC_RECORD_SIZE
    if count <= 0:
        return _MAX_HULLS
    return min(count, _MAX_HULLS)


def _line_assignment(line: bytes) -> tuple[bytes, bytes]:
    """Split ``Key = Value`` (comment stripped); empty key when absent."""

    code = line.split(b"#", 1)[0]
    key, sep, value = code.partition(b"=")
    if not sep:
        return b"", b""
    return key.strip().lower(), value.strip()


def _is_wildcard_hull(line: bytes) -> bool:
    """Whether *line* is a ``Hull`` assignment containing the ``*`` token."""

    key, value = _line_assignment(line)
    if key != b"hull":
        return False
    return any(token.strip() == b"*" for token in value.split(b","))


def _starts_hull_block(line: bytes) -> bool:
    """Whether *line* ends the directives belonging to the previous Hull."""

    if line.lstrip().startswith(b"%"):
        return True
    key, _ = _line_assignment(line)
    return key == b"hull"


def _hull_line_for(line: bytes, hull: int) -> bytes:
    """Rewrite a ``Hull`` line for one explicit hull, keeping indentation/comment."""

    hash_pos = line.find(b"#")
    if hash_pos >= 0:
        code, comment = line[:hash_pos], line[hash_pos:]
    else:
        code, comment = line, b""
    equals = code.find(b"=")
    if equals < 0:
        return line
    head = code[: equals + 1]
    tail = code[equals + 1:]
    leading = tail[: len(tail) - len(tail.lstrip())]
    result = head + leading + str(hull).encode("ascii")
    if comment:
        result += b" " + comment
    return result


def _expand_hull_wildcards(raw: bytes, hull_count: int) -> bytes:
    """Replace every ``Hull = *`` with one block per hull.

    VPA's config parser only accepts a single hull number per ``Hull`` line
    (unlike PHost's ``HULLFUNC.PAS``, which understands ``*`` and comma
    lists).  The directives following a wildcard line apply to the current
    hull set, so they are repeated for every explicit ``Hull = N`` block;
    ``Function``/``Level``/``AssignTo`` state then evolves exactly as before.
    """

    lines = raw.split(b"\n")
    output: list[bytes] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not _is_wildcard_hull(line):
            output.append(line)
            index += 1
            continue
        end = index + 1
        while end < len(lines) and not _starts_hull_block(lines[end]):
            end += 1
        block = lines[index + 1:end]
        for hull in range(1, hull_count + 1):
            output.append(_hull_line_for(line, hull))
            output.extend(block)
        index = end
    return b"\n".join(output)


def client_hullfunc_bytes(package: ShipListInfo | str | Path) -> bytes | None:
    """Return a VPA-compatible hull function file, or ``None``.

    ``hullfunc.txt`` wins; otherwise the ``% HULLFUNC`` section of
    ``shiplist.txt`` is used.  Processing is byte based so the source encoding
    is preserved; ``Level = ...`` lines are removed because VPA 3.67.6 rejects
    them, DOS line endings are normalised to LF because VPA compares values
    exactly (``Hull = *\\r`` is not ``*``), and ``Hull = *`` is expanded into
    explicit per-hull blocks because VPA only accepts one hull per line.
    """

    directory = _resolve_package(package)
    hullfunc = _find_file(directory, "hullfunc.txt")
    if hullfunc is not None:
        raw = hullfunc.read_bytes()
    else:
        shiplist = _find_file(directory, "shiplist.txt")
        if shiplist is None:
            return None
        raw = _section_bytes(shiplist.read_bytes(), "hullfunc")
    result = _strip_level_lines(raw).replace(b"\r\n", b"\n")
    result = _expand_hull_wildcards(result, _hull_count(directory))
    if not result.strip():
        return None
    return result


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------
def install_shiplist(
    package: ShipListInfo | str | Path, game_dir: str | Path
) -> dict:
    """Copy a package into *game_dir* and return a manifest.

    The manifest is ``{"files": [...], "warnings": [...],
    "hullfunc_for_client": bool}``.
    """

    directory = _resolve_package(package)
    if not directory.is_dir():
        raise ValueError(f"каталог ship-list'а не найден: {directory}")
    game = Path(game_dir)
    game.mkdir(parents=True, exist_ok=True)

    _, warnings = validate_package(directory)
    files: list[str] = []
    hullfunc_for_client = False

    for name in REQUIRED_SPECS:
        source = _find_file(directory, name)
        if source is not None:
            (game / name).write_bytes(source.read_bytes())
            files.append(name)

    truehull = _find_file(directory, TRUEHULL_NAME)
    if truehull is not None:
        (game / TRUEHULL_NAME).write_bytes(truehull.read_bytes()[:TRUEHULL_SIZE])
        files.append(TRUEHULL_NAME)

    for name in ("race.nm", "planet.nm"):
        source = _find_file(directory, name)
        if source is not None:
            (game / name).write_bytes(source.read_bytes())
            files.append(name)

    shiplist_source = _find_file(directory, "shiplist.txt")
    hullfunc_source = _find_file(directory, "hullfunc.txt")
    if shiplist_source is not None:
        (game / "shiplist.txt").write_bytes(shiplist_source.read_bytes())
        files.append("shiplist.txt")

    # The client (VPA) only reads hullfunc.txt; PHost ignores it while
    # shiplist.txt exists, so it is safe (and required) to always provide the
    # client version when one can be produced.  Write it exactly once.
    client_hullfunc = client_hullfunc_bytes(directory)
    if client_hullfunc is not None:
        (game / "hullfunc.txt").write_bytes(client_hullfunc)
        files.append("hullfunc.txt")
        hullfunc_for_client = True
    elif shiplist_source is not None and hullfunc_source is None:
        sections, _ = _parse_sections(_decode_text(shiplist_source.read_bytes()))
        if "hullfunc" in sections:
            warnings.append(
                "секция % HULLFUNC пуста: клиентский hullfunc.txt не создан"
            )

    pconfig = _find_file(directory, "pconfig.src")
    if pconfig is not None:
        (game / "pconfig.src").write_bytes(pconfig.read_bytes())
        files.append("pconfig.src")

    return {
        "files": files,
        "warnings": warnings,
        "hullfunc_for_client": hullfunc_for_client,
    }
