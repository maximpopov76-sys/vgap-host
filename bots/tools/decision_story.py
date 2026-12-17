#!/usr/bin/env python3
"""Chronological natural-language story of bot decisions.

Reads decision JSONL records (the same format as ``race_reports``) and renders
them as a human walkthrough: what was ordered, why (ascending rule/strategy
chain leaf -> G0), and what changed in RST state.  Diagnostic flags mark
suspicious patterns for review.  No scoring/fitness.

Usage::

    python -m bots.tools.decision_story <archive-or-decisions-dir> --race 1
    python -m bots.tools.decision_story <archive> --race 1 --out-dir /tmp/story
    python -m bots.tools.decision_story <dir> --race 1 --all
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bots.tools.bot_metrics import parse_races  # noqa: E402
from bots.tools.race_reports import (  # noqa: E402
    _played_races,
    decisions_root,
    load_race,
)

__all__ = [
    "build_story",
    "detect_flags",
    "load_race_allies",
    "load_records_for_race",
    "main",
    "render_race_story",
]

# ---------------------------------------------------------------------------
# Command translation
# ---------------------------------------------------------------------------
# TRN command code -> (name, Russian verb/template kind)
CMD_RU: dict[int, str] = {
    0x01: "дружеский код",
    0x02: "скорость (warp)",
    0x03: "точка назначения (waypoint)",
    0x04: "миссия",
    0x05: "главный враг (primary enemy)",
    0x08: "разгрузить груз на планету",
    0x0A: "перехват (intercept)",
    0x0B: "загрузить нейтроний (топливо)",
    0x0C: "загрузить тритан",
    0x0D: "загрузить дюран",
    0x0E: "загрузить молибден",
    0x0F: "загрузить припасы",
    0x10: "загрузить колонистов",
    0x11: "загрузить кредиты",
    0x13: "выгрузить нейтроний",
    0x14: "выгрузить тритан",
    0x15: "код планеты",
    0x16: "шахты (строить)",
    0x17: "фабрики (строить)",
    0x18: "оборонные посты (строить)",
    0x19: "груз нейтрония (установить)",
    0x1A: "груз тритана (установить)",
    0x1B: "груз дюрана (установить)",
    0x1C: "груз молибдена (установить)",
    0x1D: "груз колонистов (установить)",
    0x1E: "груз припасов (установить)",
    0x1F: "груз кредитов (установить)",
    0x20: "налог колонистов",
    0x21: "налог нативов",
    0x22: "строить базу",
    0x28: "защита базы",
    0x29: "тех двигателей базы",
    0x2A: "тех корпусов базы",
    0x2B: "тех оружия базы",
    0x2C: "склад двигателей базы",
    0x2D: "склад корпусов базы",
    0x2E: "склад лучевого оружия базы",
    0x2F: "склад торпед базы",
    0x34: "миссия базы",
    0x35: "сборка базы",
    0x36: "торпеды базы",
}

MISSION_RU = {
    0: "нет миссии",
    1: "разведка/эксплор",
    2: "добыча минералов",
    3: "сбор тёмной материи (tow)",
    4: "уничтожить/kill",
    5: "сканирование сенсорами",
    6: "приземление/колонизация",
    7: "tow",
    8: "перехват",
    9: "сбор нейтрония у планеты (beam up fuel)",
    10: "заминировать",
    11: "сбор нейтрония (beam up fuel / GATHER_FUEL)",
    12: "ремонт",
}

BASE_MISSION_RU = {
    0: "нет",
    1: "заправка",
    2: "макс. защита",
    3: "починка",
    4: "разгрузка фрахтов",
    5: "сборка корабля",
    6: "разборка",
}


def _one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fmt_code(value: object) -> str:
    """Friendly code: show printable + raw int when it looks encoded."""
    if isinstance(value, int):
        raw = value
        # 16-bit or 24-bit packed fcode
        if 0 <= raw <= 0xFFFFFF:
            chars = []
            for shift in (16, 8, 0):
                b = (raw >> shift) & 0xFF
                if b == 0 and shift == 16 and raw <= 0xFFFF:
                    continue
                if 32 <= b < 127:
                    chars.append(chr(b))
                elif b == 0:
                    chars.append("")
            text = "".join(chars).strip()
            if text:
                return f"{text!r} (0x{raw:X})"
        return str(raw)
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return repr(bytes(value).decode("ascii", errors="replace").strip())
        except Exception:
            return repr(value)
    return str(value)


def translate_command(cmd: dict) -> str:
    """Natural Russian description of one TRN command."""
    code = _as_int((cmd or {}).get("code"), -1)
    name = str((cmd or {}).get("name") or "")
    value = (cmd or {}).get("value")
    label = CMD_RU.get(code, name or f"код 0x{code:02X}")

    if code in (0x01, 0x15):  # fcode / planet_fcode
        return f"{label} = {_fmt_code(value)}"
    if code == 0x02:
        return f"задать {label} = {value}"
    if code == 0x03:
        # waypoint may be encoded as planet id or coord in summary; value is raw
        return f"задать {label} = {value}"
    if code == 0x04:
        mission = _as_int(value, -1)
        mname = MISSION_RU.get(mission, "неизвестная миссия")
        return f"установить миссию {mission} ({mname})"
    if code == 0x34:
        mission = _as_int(value, -1)
        mname = BASE_MISSION_RU.get(mission, "неизвестная миссия базы")
        return f"установить миссию базы {mission} ({mname})"
    if code == 0x05:
        return f"назначить {label} = {value}"
    if code == 0x08:
        return f"{label} (код 0x08, цель={value})"
    if code == 0x0A:
        return f"перехватить цель {value} (код 0x0A)"
    if code in (0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11):
        return f"{label} = {value} kt/ед."
    if code in (0x13, 0x14):
        return f"{label} = {value}"
    if code in (0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F):
        return f"установить {label} = {value}"
    if code in (0x16, 0x17, 0x18, 0x20, 0x21, 0x22, 0x28, 0x29, 0x2A, 0x2B,
                0x2C, 0x2D, 0x2E, 0x2F, 0x35, 0x36):
        return f"{label} = {value}"
    # fallback
    if name:
        return f"{name} = {value} (код 0x{code:02X})"
    return f"код 0x{code:02X} = {value}"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def _read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return records
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            obj.setdefault("_source", str(path))
            records.append(obj)
    return records


def _extract_tar_member(tar_path: Path, prefix: str, dest: Path) -> Path:
    """Extract members under prefix from tar.gz into dest; return dest."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.name == prefix or m.name.startswith(prefix.rstrip("/") + "/")]
        for member in members:
            # safety: no absolute/parent traversal
            name = member.name
            if name.startswith("/") or ".." in Path(name).parts:
                continue
            tar.extract(member, dest, filter="data")
    return dest


def _ensure_extracted(source: Path, name: str, tmp_root: Path, *, tar_name: str | None = None, member_prefix: str | None = None) -> Path | None:
    """Return path to extracted dir `name` (from dir or tar.gz).

    ``tar_name`` overrides the tar filename (default ``{name}.tar.gz``).
    ``member_prefix`` overrides the prefix extracted from the tar (default ``name``).
    """
    direct = source / name
    if direct.is_dir():
        return direct
    tar_path = source / (tar_name or f"{name}.tar.gz")
    prefix = member_prefix or name
    if tar_path.is_file():
        out = tmp_root / name
        marker = out / f".extracted_{Path(tar_path.name).stem.replace('.', '_')}_{prefix.replace('/', '_')}"
        if not marker.exists():
            # extract into tmp_root; members keep their paths
            _extract_tar_member(tar_path, prefix, tmp_root)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("ok", encoding="utf-8")
        # the extracted content may be at tmp_root/prefix
        cand = tmp_root / prefix
        if cand.is_dir():
            return cand
        return out if out.is_dir() else None
    return None


def _resolve_decisions_root(source: Path, tmp_root: Path) -> Path:
    source = Path(source)
    # direct decisions root
    try:
        root = decisions_root(source)
        if any(root.rglob("race*.jsonl")):
            return root
    except FileNotFoundError:
        pass

    # decisions may be inside logs.tar.gz (top-level 'decisions/' prefix)
    for tar_name, prefix, name in (
        ("logs.tar.gz", "decisions", "decisions"),
        ("decisions.tar.gz", "decisions", "decisions"),
    ):
        tar_path = source / tar_name
        if tar_path.is_file():
            extracted = _ensure_extracted(source, name, tmp_root, tar_name=tar_name, member_prefix=prefix)
            if extracted is not None:
                try:
                    root = decisions_root(extracted)
                    if any(root.rglob("race*.jsonl")):
                        return root
                except FileNotFoundError:
                    pass
                for cand in (extracted / "decisions" / "mp", extracted / "mp", extracted):
                    if cand.is_dir() and any(cand.rglob("race*.jsonl")):
                        return cand

    # inside extracted logs dir
    logs = _ensure_extracted(source, "logs", tmp_root)
    if logs is not None:
        try:
            root = decisions_root(logs)
            if any(root.rglob("race*.jsonl")):
                return root
        except FileNotFoundError:
            pass
        for cand in (logs / "decisions" / "mp", logs / "mp", logs):
            if cand.is_dir() and any(cand.rglob("race*.jsonl")):
                return cand

    # generic fallback: find any dir that contains race*.jsonl
    for cand in (source / "decisions" / "mp", source / "mp", source):
        if cand.is_dir() and any(cand.rglob("race*.jsonl")):
            # prefer the mp/turn* root
            if any(cand.glob("turn*")) or cand.name == "mp":
                return cand
            # but still return it
            return cand
    # maybe source itself is a logs dir inside tar extraction point
    if source.is_file() and source.suffix == ".jsonl":
        return source.parent
    raise FileNotFoundError(f"no decision logs found under {source}")


def load_records_for_race(source: Path, race: int, *, tmp_root: Path | None = None) -> tuple[list[dict], list[dict], list[Path], Path]:
    """Return (records, errors, files, decisions_root)."""
    source = Path(source)
    tmp_root = Path(tmp_root) if tmp_root else Path(tempfile.gettempdir()) / "opencode" / "decision_story"
    if source.is_file() and source.suffix == ".jsonl":
        records = _read_jsonl(source)
        return records, [], [source], source.parent
    root = _resolve_decisions_root(source, tmp_root)
    records, errors, files = load_race(root, race)
    return records, errors, files, root


def _find_match_json(source: Path, max_parents: int = 4) -> Path | None:
    """Locate ``match.json`` in *source* or a few parent directories."""
    source = Path(source)
    base = source.parent if source.is_file() else source
    candidates = [base, *base.parents][: max_parents + 1]
    for directory in candidates:
        candidate = directory / "match.json"
        if candidate.is_file():
            return candidate
    return None


def load_race_allies(source: Path, race: int) -> set[int]:
    """Races allied with *race* according to the archive ``match.json``.

    Arena matches run several bot races on one team, so contacts owned by a
    teammate must not be reported as ignored enemies.  ``races`` maps a seat
    group (``mp``/``opponent``/...) to its race numbers: every other race in
    the same group is an ally.  Missing or malformed ``match.json`` yields an
    empty set (old behaviour: only the current race is treated as friendly).
    """
    match_path = _find_match_json(Path(source))
    if match_path is None:
        return set()
    try:
        data = json.loads(match_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict):
        return set()
    races = data.get("races")
    if not isinstance(races, dict):
        return set()
    race = int(race)
    for seats in races.values():
        if not isinstance(seats, (list, tuple)):
            continue
        try:
            seat_races = {int(seat) for seat in seats}
        except (TypeError, ValueError):
            continue
        if race in seat_races:
            seat_races.discard(race)
            return seat_races
    return set()


def _played_races_safe(source: Path, tmp_root: Path) -> tuple[int, ...]:
    source = Path(source)
    # try match.json
    races = _played_races(source)
    if races:
        return races
    try:
        root = _resolve_decisions_root(source, tmp_root)
    except FileNotFoundError:
        return ()
    found = {
        int(p.stem[len("race"):])
        for p in root.rglob("race*.jsonl")
        if p.stem.startswith("race") and p.stem[len("race"):].isdigit()
    }
    return tuple(sorted(found))


# ---------------------------------------------------------------------------
# RST access
# ---------------------------------------------------------------------------
class RstStore:
    """Lazy access to player RST snapshots from an archive/turns dir."""

    def __init__(self, source: Path, tmp_root: Path):
        self.source = Path(source)
        self.tmp_root = Path(tmp_root)
        self._turns_dir: Path | None = None
        self._cache: dict[tuple[int, int], object] = {}
        self._available: set[tuple[int, int]] | None = None

    def _ensure_turns(self) -> Path | None:
        if self._turns_dir is not None:
            return self._turns_dir
        # direct turns dir
        direct = self.source / "turns"
        if direct.is_dir():
            self._turns_dir = direct
            return self._turns_dir
        # extracted from tar
        extracted = _ensure_extracted(self.source, "turns", self.tmp_root)
        if extracted is not None:
            # turns.tar.gz contains turns/...
            cand = extracted / "turns"
            self._turns_dir = cand if cand.is_dir() else extracted
            return self._turns_dir
        # maybe source is already the turns dir
        if any(self.source.glob("t*/rst/player*.rst")):
            self._turns_dir = self.source
            return self._turns_dir
        self._turns_dir = None
        return None

    def get(self, turn: int, race: int):
        key = (int(turn), int(race))
        if key in self._cache:
            return self._cache[key]
        turns = self._ensure_turns()
        if turns is None:
            self._cache[key] = None
            return None
        path = turns / f"t{int(turn):03d}" / "rst" / f"player{int(race)}.rst"
        if not path.is_file():
            self._cache[key] = None
            return None
        try:
            from vgap_bot.rst import parse_rst
            rst = parse_rst(path)
        except Exception:
            rst = None
        self._cache[key] = rst
        return rst


def _planet_by_id(rst, planet_id: int):
    if rst is None:
        return None
    for p in getattr(rst, "planets", []):
        # RST model names: Id is planet number, pNum is owner
        pid = getattr(p, "Id", None)
        if pid == planet_id:
            return p
        # fallback
        if getattr(p, "pNum", None) == planet_id and pid in (None, 0):
            return p
    return None


def _ship_by_id(rst, ship_id: int):
    if rst is None:
        return None
    for s in getattr(rst, "ships", []):
        if getattr(s, "ID", None) == ship_id:
            return s
    return None


def _base_by_id(rst, base_id: int):
    if rst is None:
        return None
    for b in getattr(rst, "bases", []):
        # baseID or pNum? usually baseID == planet id
        bid = getattr(b, "baseID", None)
        if bid == base_id:
            return b
        if getattr(b, "pNum", None) == base_id and bid in (None, 0):
            return b
    return None


# ---------------------------------------------------------------------------
# Chain / rule rendering
# ---------------------------------------------------------------------------
def _record_chain(record: dict) -> dict:
    inputs = record.get("inputs") or {}
    conv = inputs.get("convergence") or {}
    chain = {
        "assigned_role": inputs.get("assigned_role"),
        "task": inputs.get("task") or record.get("task") or {},
        "situation": inputs.get("situation") or {},
        "meet_node": conv.get("meet_node"),
        "top_path": conv.get("top_path") or [],
        "bottom_path": conv.get("bottom_path") or [],
        "violated": conv.get("violated") or [],
        "verdict": conv.get("verdict"),
        "conv_reason": conv.get("reason"),
        "rule_ref": record.get("rule_ref") or [],
        "summary": record.get("summary") or "",
        "reason": record.get("reason") or "",
        "confidence": record.get("confidence"),
    }
    return chain


def render_chain_text(record: dict) -> str:
    c = _record_chain(record)
    parts = []
    task = c["task"] or {}
    task_id = task.get("task_id") or task.get("id")
    role = c.get("assigned_role") or task.get("assigned_role") or task.get("owner_role")
    task_kind = task.get("kind") or task.get("task_kind")
    # leaf action is the command itself; caller adds it
    task_bits = []
    if role:
        task_bits.append(f"роль={role}")
    if task_kind:
        task_bits.append(f"задача={task_kind}")
    if task_id:
        task_bits.append(f"id={task_id}")
    if task_bits:
        parts.append("задача/роль (" + ", ".join(task_bits) + ")")
    refs = c.get("rule_ref") or []
    if refs:
        parts.append("правила: " + ", ".join(str(r) for r in refs))
    meet = c.get("meet_node")
    if meet:
        parts.append(f"обязательство/узел: {meet}")
    top = c.get("top_path") or []
    bottom = c.get("bottom_path") or []
    if top or bottom:
        # show ascending: bottom_path is usually leaf->...->G0; top_path G0->...->leaf
        asc = bottom if bottom else list(reversed(top))
        if asc:
            parts.append("ветка стратегии: " + " → ".join(str(x) for x in asc))
    verdict = c.get("verdict")
    violated = c.get("violated") or []
    if verdict:
        v = str(verdict)
        if violated:
            v += f", нарушения: {', '.join(str(x) for x in violated)}"
        parts.append(f"вердикт: {v}")
    if not parts:
        return "(нет доказательства сходимости)"
    return " → ".join(parts)


def render_chain_compact(record: dict) -> str:
    """One-line compact chain for inline display."""
    c = _record_chain(record)
    meet = c.get("meet_node") or "?"
    role = c.get("assigned_role") or (c.get("task") or {}).get("assigned_role") or "?"
    bottom = c.get("bottom_path") or []
    top = c.get("top_path") or []
    asc = bottom if bottom else list(reversed(top))
    branch = " → ".join(str(x) for x in asc) if asc else "?"
    refs = c.get("rule_ref") or []
    ref_str = ", ".join(str(r) for r in refs[:3])
    if len(refs) > 3:
        ref_str += f" +{len(refs)-3}"
    verdict = c.get("verdict") or "?"
    return f"роль={role} → правила: {ref_str} → узел: {meet} → ветка: {branch} → вердикт={verdict}"


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------
def _actor_key(record: dict) -> tuple[str, int]:
    a = record.get("actor") or {}
    return (str(a.get("kind") or "?"), _as_int(a.get("id"), 0))


def _actor_label(record: dict, rst=None) -> str:
    kind, aid = _actor_key(record)
    kind_ru = {"ship": "Корабль", "planet": "Планета", "base": "База", "empire": "Империя"}.get(kind, kind)
    label = f"{kind_ru} #{aid}"
    if kind == "ship" and rst is not None:
        ship = _ship_by_id(rst, aid)
        if ship is not None:
            hull_name = getattr(ship, "name_text", "") or ""
            # name_text is ship name; hull name not directly stored. show name
            if hull_name:
                label += f" \"{hull_name}\""
    return label


def _is_routine_noise(record: dict) -> bool:
    """Records hidden by default (bookkeeping noise)."""
    kind = record.get("kind")
    cmd = (record.get("command") or {})
    name = str(cmd.get("name") or "")
    code = _as_int(cmd.get("code"), -1)
    summary = str(record.get("summary") or "").lower()
    reason = str(record.get("reason") or "").lower()
    if kind in ("turn-summary", "turn_summary"):
        return True
    # fcode lines are pure bookkeeping in the story (shown with --all)
    if code == 0x01 or name == "fcode":
        return True
    # bookkeeping cargo reconciliation / final cargo snapshots
    if kind == "bookkeeping":
        if "reconcil" in summary or "reconcil" in reason:
            return True
        if code in (0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F) and (
            "final cargo" in reason or "cargo transfer" in reason
        ):
            return True
        return False
    # final-cargo snapshots are also logged as plain decisions
    if code in (0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F) and (
        "final cargo" in reason or "reconcil" in reason
    ):
        return True
    # turn-summary command
    if code == 0 and name == "summary":
        return True
    return False


def group_by_turn_actor(records: list[dict]) -> list[dict]:
    """Return list of blocks: {turn, actor, records} in chronological order.

    All records of one (turn, actor) pair are merged into one block, even when
    another actor's records are interleaved in the log.
    """
    indexed = list(enumerate(records))
    indexed.sort(key=lambda x: (_as_int(x[1].get("turn"), 0), x[0]))
    blocks: list[dict] = []
    by_key: dict[tuple, dict] = {}
    for _, record in indexed:
        turn = _as_int(record.get("turn"), 0)
        actor = _actor_key(record)
        key = (turn, actor)
        block = by_key.get(key)
        if block is None:
            block = {"key": key, "turn": turn, "actor": actor, "records": []}
            by_key[key] = block
            blocks.append(block)
        block["records"].append(record)
    return blocks


# ---------------------------------------------------------------------------
# Ship classification (for flag filtering)
# ---------------------------------------------------------------------------
#: Hull-name hints of cargo ships: never reported as scouts/followers.
CARGO_HULL_HINTS = ("FREIGHTER", "TRANSPORT", "TANKER", "FUEL CARRIER")
#: Role/summary words of a scout/first-wave mission.
SCOUT_WORDS = ("scout", "first wave", "first-wave", "colonizer", "explore")
#: Role/summary words of a cargo run.
CARGO_WORDS = ("freighter", "transport", "tanker", "logistics", "cargo")


def _hull_spec(hull_id):
    try:
        from vgap_bot.military import HULLS
        return HULLS.get(_as_int(hull_id, 0))
    except Exception:
        return None


def _hull_name(hull_id) -> str:
    spec = _hull_spec(hull_id)
    return (getattr(spec, "name", "") or "").upper()


def _ship_hull_info(rst, ship_id: int) -> dict:
    """Hull name/firepower of one own ship from RST (empty when unknown)."""
    ship = _ship_by_id(rst, ship_id)
    if ship is None:
        return {}
    hull_id = _as_int(getattr(ship, "hull", 0), 0)
    spec = _hull_spec(hull_id)
    # The RST name is truncated to 20 chars; the hull table has the full name.
    name = (_hull_name(hull_id) or getattr(ship, "name_text", "")).upper()
    return {
        "hull": hull_id,
        "name": name,
        "weapon": _as_int(getattr(spec, "weapon", 0), 0) if spec else 0,
        "firepower": _as_int(getattr(spec, "firepower", 0), 0) if spec else 0,
        "fuel": _as_int(getattr(spec, "fuel", 0), 0) if spec else 0,
    }


def _is_cargo_hull(name: str) -> bool:
    upper = (name or "").upper()
    return any(hint in upper for hint in CARGO_HULL_HINTS)


def _ship_text(role, summary, reason) -> str:
    return f"{role or ''} {summary or ''} {reason or ''}".lower()


def _is_scoutish(role, hull_name, summary, reason) -> bool:
    """True for first-wave/scout/colonizer ships, false for cargo hulls."""
    if _is_cargo_hull(hull_name or ""):
        return False
    text = _ship_text(role, summary, reason)
    if any(word in text for word in CARGO_WORDS) and not any(
        word in (hull_name or "").upper() for word in ("SCOUT", "SURVEY")
    ):
        return False
    return any(word in text for word in SCOUT_WORDS) or any(
        word in (hull_name or "").upper() for word in ("SCOUT", "SURVEY")
    )


def _is_armed_or_scout(hull_info, role, summary, reason) -> bool:
    """Own ships worth an enemy-contact flag: armed or scout/first-wave."""
    if _is_cargo_hull(hull_info.get("name", "")):
        return False
    if _as_int(hull_info.get("firepower", 0), 0) > 0:
        return True
    return _is_scoutish(role, hull_info.get("name", ""), summary, reason)


def _target_is_armed(target) -> bool:
    """An enemy contact worth reporting: an armed hull, not a freighter."""
    hull_id = _as_int(getattr(target, "hull", 0), 0)
    spec = _hull_spec(hull_id)
    if spec is not None:
        return _as_int(getattr(spec, "firepower", 0), 0) > 0
    name = (getattr(target, "name_text", "") or "").upper()
    return any(
        word in name
        for word in (
            "SCOUT", "DESTROYER", "FRIGATE", "CRUISER", "BATTLESHIP",
            "WARSHIP", "ESCORT",
        )
    )


def _target_is_home(rst, race: int, planet_id: int | None) -> bool:
    """True when the target planet is ours and has a base (a trip home)."""
    if rst is None or planet_id is None:
        return False
    planet = _planet_by_id(rst, planet_id)
    if planet is None:
        return False
    if _as_int(getattr(planet, "pNum", 0), 0) != int(race):
        return False
    return _base_by_id(rst, planet_id) is not None


def _fuel_tank_for_ship(rst, ship_id: int) -> int | None:
    """Fuel capacity of one ship, from its hull spec (None when unknown)."""
    ship = _ship_by_id(rst, ship_id)
    if ship is None:
        return None
    try:
        from vgap_bot.military import fuel_tank
        return int(fuel_tank(ship))
    except Exception:
        return None


def _extract_target_planet(record: dict) -> int | None:
    """Best-effort target planet id from the summary/reason text."""
    import re
    text = " ".join(str(record.get(key) or "") for key in ("summary", "reason"))
    match = re.search(
        r"(?:to|next planet|planet)\s*#(\d+)", text, re.IGNORECASE
    )
    if match:
        return int(match.group(1))
    match = re.search(r"#(\d+)", text)
    return int(match.group(1)) if match else None


def _extract_waypoint_xy(record: dict) -> tuple[int, int] | None:
    """Waypoint coordinates from the summary text, when present."""
    import re
    text = " ".join(str(record.get(key) or "") for key in ("summary", "reason"))
    match = re.search(r"waypoint\s*\((\d+)\s*,\s*(\d+)\)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------
#: Priority of a flag type: lower is more important.
FLAG_PRIORITY = {
    "mission11_own_planet_idle": 10,
    "enemy_contact_ignored": 20,
    "tailing_duplicate_route": 30,
    "duplicate_target_same_turn": 35,
    "native_tax_zero_streak": 40,
    "idle_at_own_base": 50,
    "full_tank_loaded": 60,
}

#: Human label of a flag type.
FLAG_LABEL = {
    "mission11_own_planet_idle": "mission 11 (beam up fuel) на своей планете при скорости 0",
    "enemy_contact_ignored": "враг рядом, нет перехвата/боевой миссии",
    "tailing_duplicate_route": "разведчик идёт хвостом за другим по тем же планетам",
    "duplicate_target_same_turn": "два разведчика идут к одной цели в один ход",
    "native_tax_zero_streak": "налог нативов 0 при богатых нативах",
    "idle_at_own_base": "простой на своей планете без полезного приказа",
    "full_tank_loaded": "загружен полный бак топлива",
}


def _flag_sort_key(flag: dict) -> tuple:
    return (
        FLAG_PRIORITY.get(flag.get("code"), 99),
        _as_int(flag.get("turn"), 0),
        str(flag.get("code")),
    )


def _streak_episodes(events: list[dict], gap: int = 3) -> list[list[dict]]:
    """Group turn events into episodes separated by more than *gap* turns."""
    if not events:
        return []
    events = sorted(events, key=lambda event: event["turn"])
    episodes = [[events[0]]]
    for event in events[1:]:
        if event["turn"] - episodes[-1][-1]["turn"] <= gap:
            episodes[-1].append(event)
        else:
            episodes.append([event])
    return episodes


def _turn_ranges(turns: list[int], gap: int = 2) -> list[tuple[int, int]]:
    """Consecutive turn numbers as (first, last) ranges."""
    if not turns:
        return []
    turns = sorted(set(turns))
    ranges = [[turns[0], turns[0]]]
    for turn in turns[1:]:
        if turn - ranges[-1][1] <= gap:
            ranges[-1][1] = turn
        else:
            ranges.append([turn, turn])
    return [(first, last) for first, last in ranges]


def _ranges_text(ranges: list[tuple[int, int]], limit: int = 4) -> str:
    parts = [
        f"T{first}" if first == last else f"T{first}–T{last}"
        for first, last in ranges[:limit]
    ]
    if len(ranges) > limit:
        parts.append(f"+{len(ranges) - limit}")
    return ", ".join(parts)


def detect_flags(
    records: list[dict],
    *,
    race: int,
    rst_store: RstStore | None = None,
    all_records: bool = False,
    allies: set[int] | list[int] | tuple[int, ...] | None = None,
) -> list[dict]:
    """Aggregated, filtered diagnostic episodes (no scoring).

    ``allies`` are friendly races of the same team: their ships/planets are
    never reported as ignored enemy contacts.
    """
    blocks = group_by_turn_actor(records)
    ally_races = {int(ally) for ally in (allies or ())}
    ally_races.discard(int(race))

    turn_ship_targets: dict[int, list[dict]] = defaultdict(list)
    planet_tax_history: dict[int, list[tuple[int, int]]] = defaultdict(list)
    enemy_hits: dict[tuple[int, int], list[dict]] = defaultdict(list)
    mission11_events: dict[int, list[dict]] = defaultdict(list)
    idle_events: dict[int, list[dict]] = defaultdict(list)
    full_tank_events: dict[int, list[dict]] = defaultdict(list)
    flags: list[dict] = []

    for block in blocks:
        turn = block["turn"]
        kind, aid = block["actor"]
        recs = block["records"]

        if kind == "planet":
            for record in recs:
                command = record.get("command") or {}
                if str(command.get("name")) == "native_tax":
                    planet_tax_history[aid].append(
                        (turn, _as_int(command.get("value"), 0))
                    )
            continue

        if kind != "ship":
            continue

        by_code: dict[int, list] = defaultdict(list)
        for record in recs:
            command = record.get("command") or {}
            by_code[_as_int(command.get("code"), -1)].append(command.get("value"))

        any_record = recs[0]
        situation = (any_record.get("inputs") or {}).get("situation") or {}
        at_own_planet = bool(situation.get("at_own_planet"))
        warp_values = by_code.get(0x02, [])
        mission_values = by_code.get(0x04, [])
        fuel_loads = [_as_int(value, 0) for value in by_code.get(0x0B, [])]
        fuel_loads += [_as_int(value, 0) for value in by_code.get(0x19, [])]
        has_intercept = 0x0A in by_code
        has_primary_enemy = 0x05 in by_code
        speed0 = any(_as_int(value, 0) == 0 for value in warp_values)
        mission11 = any(_as_int(value, -1) == 11 for value in mission_values)

        before_rst = rst_store.get(turn, race) if rst_store else None
        after_rst = rst_store.get(turn + 1, race) if rst_store else None
        before_ship = _ship_by_id(before_rst, aid) if before_rst else None
        after_ship = _ship_by_id(after_rst, aid) if after_rst else None
        tank = _fuel_tank_for_ship(before_rst or after_rst, aid)
        hull_info = _ship_hull_info(before_rst or after_rst, aid)

        role = None
        for record in recs:
            role = role or (record.get("inputs") or {}).get("assigned_role")
        summary_join = " ".join(str(record.get("summary") or "") for record in recs)
        reason_join = " ".join(str(record.get("reason") or "") for record in recs)
        scoutish = _is_scoutish(
            role, hull_info.get("name", ""), summary_join, reason_join
        )

        fuel_loaded = max(fuel_loads) if fuel_loads else None
        is_full_tank = bool(
            tank is not None and fuel_loaded is not None and fuel_loaded >= tank
        )
        new_ship = before_ship is None and after_ship is not None

        if at_own_planet and speed0 and mission11:
            mission11_events[aid].append(
                {
                    "turn": turn,
                    "fuel": fuel_loaded,
                    "tank": tank,
                    "full": is_full_tank,
                    "new_ship": new_ship,
                }
            )
        elif fuel_loads and is_full_tank:
            full_tank_events[aid].append(
                {"turn": turn, "fuel": fuel_loaded, "tank": tank}
            )

        if speed0 and at_own_planet and not mission11:
            productive = any(
                code in by_code
                for code in (0x08, 0x0A, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x22)
            )
            reason_text = reason_join.lower()
            if not productive and any(
                word in reason_text for word in ("hold position", "idle", "refuel")
            ):
                idle_events[aid].append(
                    {"turn": turn, "fuel": fuel_loaded, "new_ship": new_ship}
                )

        target_pid = None
        waypoint_xy = None
        for record in recs:
            planet = _extract_target_planet(record)
            if planet is not None:
                target_pid = planet
            coords = _extract_waypoint_xy(record)
            if coords is not None:
                waypoint_xy = coords
        if target_pid is not None or waypoint_xy is not None:
            turn_ship_targets[turn].append(
                {
                    "turn": turn,
                    "ship": aid,
                    "target_pid": target_pid,
                    "waypoint_xy": waypoint_xy,
                    "role": role,
                    "hull_name": hull_info.get("name", ""),
                    "scoutish": scoutish,
                    "home": _target_is_home(before_rst, race, target_pid),
                    "summary": summary_join[:140],
                }
            )

        if (
            before_rst is not None
            and before_ship is not None
            and _is_armed_or_scout(hull_info, role, summary_join, reason_join)
        ):
            nearby = []
            for target in getattr(before_rst, "targets", []):
                owner = _as_int(getattr(target, "owner", 0), 0)
                if owner == race or owner == 0 or owner in ally_races:
                    continue
                if not _target_is_armed(target):
                    continue
                dx = _as_int(getattr(target, "x", 0)) - _as_int(
                    getattr(before_ship, "xShip", 0)
                )
                dy = _as_int(getattr(target, "y", 0)) - _as_int(
                    getattr(before_ship, "yShip", 0)
                )
                distance = math.sqrt(dx * dx + dy * dy)
                if distance <= 100:
                    nearby.append((distance, target))
            nearby.sort(key=lambda pair: pair[0])
            has_combat_response = (
                has_intercept
                or has_primary_enemy
                or any(_as_int(value, -1) in (8, 4) for value in mission_values)
            )
            if nearby and not has_combat_response:
                for distance, target in nearby[:2]:
                    enemy_hits[
                        (aid, _as_int(getattr(target, "id", 0), 0))
                    ].append(
                        {
                            "turn": turn,
                            "dist": distance,
                            "owner": _as_int(getattr(target, "owner", 0), 0),
                            "name": getattr(target, "name_text", "") or "?",
                            "hull": _as_int(getattr(target, "hull", 0), 0),
                            "commands": [
                                str((record.get("command") or {}).get("name"))
                                for record in recs[:8]
                            ],
                        }
                    )

    # --- mission 11 on our planet while idle -------------------------------
    for ship_id, events in mission11_events.items():
        for episode in _streak_episodes(events):
            turns = [event["turn"] for event in episode]
            fuels = [event["fuel"] for event in episode if event["fuel"] is not None]
            full = any(event["full"] for event in episode)
            message = (
                f"Корабль #{ship_id}: mission 11 (beam up fuel) при скорости 0 "
                f"на своей планете, {len(episode)} ход(ов) (T{turns[0]}–T{turns[-1]})."
            )
            if full:
                tank = next((event["tank"] for event in episode if event["tank"]), None)
                fuel = max(fuels) if fuels else None
                tank_text = f"/{tank}" if tank else ""
                message += (
                    f" Загружен полный бак ({fuel}{tank_text} kt) — больше,"
                    " чем нужно на ближайший маршрут."
                )
            elif fuels:
                message += f" Максимальная загрузка топлива {max(fuels)} kt."
            if any(event["new_ship"] for event in episode):
                message += (
                    " Корабль только что построен и фактически простоял ход."
                )
            message += (
                " Beam-up топлива имеет смысл на нейтральной планете (не теряя"
                " ход); на своей базе лучше сенсоры/разминирование у границы"
                " или сразу вылет."
            )
            flags.append(
                {
                    "severity": "WARN",
                    "code": "mission11_own_planet_idle",
                    "turn": turns[0],
                    "turns": turns,
                    "actor": {"kind": "ship", "id": ship_id},
                    "message": message,
                }
            )

    # --- idle at own base ---------------------------------------------------
    for ship_id, events in idle_events.items():
        for episode in _streak_episodes(events):
            turns = [event["turn"] for event in episode]
            message = (
                f"Корабль #{ship_id}: простой на своей планете со скоростью 0 "
                f"без полезного приказа, {len(episode)} ход(ов) "
                f"(T{turns[0]}–T{turns[-1]})."
            )
            if any(event["new_ship"] for event in episode):
                message += " Похоже, только что построен и простоял ход."
            flags.append(
                {
                    "severity": "WARN",
                    "code": "idle_at_own_base",
                    "turn": turns[0],
                    "turns": turns,
                    "actor": {"kind": "ship", "id": ship_id},
                    "message": message,
                }
            )

    # --- full tank outside mission 11 --------------------------------------
    for ship_id, events in full_tank_events.items():
        for episode in _streak_episodes(events):
            turns = [event["turn"] for event in episode]
            first = episode[0]
            tank_text = f"/{first['tank']}" if first["tank"] else ""
            flags.append(
                {
                    "severity": "INFO",
                    "code": "full_tank_loaded",
                    "turn": turns[0],
                    "turns": turns,
                    "actor": {"kind": "ship", "id": ship_id},
                    "message": (
                        f"Корабль #{ship_id}: загружен полный бак топлива "
                        f"({first['fuel']}{tank_text} kt) на ходу {turns[0]}."
                        " Проверь, действительно ли нужен полный бак."
                    ),
                }
            )

    # --- enemy contact ignored ---------------------------------------------
    for (ship_id, target_id), hits in enemy_hits.items():
        hits.sort(key=lambda hit: hit["turn"])
        turns = [hit["turn"] for hit in hits]
        first = hits[0]
        min_dist = min(hit["dist"] for hit in hits)
        message = (
            f"Корабль #{ship_id} видит вражеский корабль #{target_id} "
            f"({first['name']}, владелец {first['owner']}, hull={first['hull']}) "
            f"на дистанции {min_dist:.1f} ly, но не ставит "
            "intercept/primary_enemy/боевую миссию."
        )
        if len(hits) > 1:
            message += f" Повторяется {len(hits)} ход(ов): T{turns[0]}–T{turns[-1]}."
        message += (
            f" Фактические команды: {', '.join(first['commands'])}."
        )
        flags.append(
            {
                "severity": "WARN",
                "code": "enemy_contact_ignored",
                "turn": turns[0],
                "turns": turns,
                "actor": {"kind": "ship", "id": ship_id},
                "message": message,
            }
        )

    # --- two scouts on one target in one turn -------------------------------
    duplicate_hits: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for turn, items in sorted(turn_ship_targets.items()):
        by_target: dict[str, list[dict]] = defaultdict(list)
        for item in items:
            if not item["scoutish"] or item["home"]:
                continue
            if item["target_pid"] is not None:
                key = f"планета #{item['target_pid']}"
            elif item["waypoint_xy"] is not None:
                key = f"координаты {item['waypoint_xy'][0]},{item['waypoint_xy'][1]}"
            else:
                continue
            by_target[key].append(item)
        for key, group in by_target.items():
            ships = sorted({item["ship"] for item in group})
            if len(ships) < 2:
                continue
            for index, first_ship in enumerate(ships):
                for second_ship in ships[index + 1:]:
                    duplicate_hits[(first_ship, second_ship)].append(
                        {"turn": turn, "target": key}
                    )
    for (first_ship, second_ship), hits in sorted(duplicate_hits.items()):
        hits.sort(key=lambda hit: hit["turn"])
        targets = list(dict.fromkeys(hit["target"] for hit in hits))
        flags.append(
            {
                "severity": "WARN",
                "code": "duplicate_target_same_turn",
                "turn": hits[0]["turn"],
                "turns": [hit["turn"] for hit in hits],
                "actor": {"kind": "ship", "id": first_ship},
                "message": (
                    f"Корабли #{first_ship} и #{second_ship} идут к одной цели "
                    f"одновременно: {len(hits)} раз(а) "
                    f"(T{hits[0]['turn']}–T{hits[-1]['turn']}), цели: "
                    f"{', '.join(targets[:10])}."
                ),
            }
        )

    # --- tailing scout: repeats another scout's planet sequence ------------
    recent_by_planet: dict[int, list[dict]] = defaultdict(list)
    tail_hits: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for item in sorted(
        (it for items in turn_ship_targets.values() for it in items),
        key=lambda it: (it["turn"], it["ship"]),
    ):
        planet = item["target_pid"]
        if planet is None or not item["scoutish"]:
            continue
        for prior in recent_by_planet.get(planet, []):
            if prior["ship"] == item["ship"] or not prior["scoutish"]:
                continue
            if not 0 <= item["turn"] - prior["turn"] <= 3:
                continue
            if prior["home"] and item["home"]:
                continue
            tail_hits[(prior["ship"], item["ship"])].append(
                {
                    "turn": item["turn"],
                    "leader_turn": prior["turn"],
                    "planet": planet,
                    "leader_summary": prior["summary"],
                    "follower_summary": item["summary"],
                }
            )
        recent_by_planet[planet].append(item)
    for (leader, follower), hits in sorted(tail_hits.items()):
        hits.sort(key=lambda hit: hit["turn"])
        planets = list(dict.fromkeys(hit["planet"] for hit in hits))
        if len(planets) < 2:
            # a single shared planet is not a repeated route
            continue
        first = hits[0]
        flags.append(
            {
                "severity": "WARN",
                "code": "tailing_duplicate_route",
                "turn": first["turn"],
                "turns": [hit["turn"] for hit in hits],
                "actor": {"kind": "ship", "id": follower},
                "message": (
                    f"Корабль #{follower} идёт хвостом за #{leader} по тем же "
                    f"планетам (повторов: {len(hits)}, планеты: "
                    f"{', '.join('#' + str(p) for p in planets[:12])}"
                    f"{'...' if len(planets) > 12 else ''}). Первый повтор: "
                    f"T{first['turn']} планета #{first['planet']} (лидер был там "
                    f"T{first['leader_turn']}). Пример: #{leader} "
                    f"T{first['leader_turn']}: {first['leader_summary'][:110]} "
                    f"|| #{follower} T{first['turn']}: "
                    f"{first['follower_summary'][:110]}"
                ),
            }
        )

    # --- native tax zero while the planet is ours and native-rich ----------
    for planet_id, history in planet_tax_history.items():
        by_turn: dict[int, int] = {}
        for turn, value in history:
            by_turn[turn] = value
        zero_turns = sorted(turn for turn, value in by_turn.items() if value == 0)
        if len(zero_turns) < 3:
            continue
        snapshot = None
        snapshot_turn = None
        if rst_store is not None:
            for turn in (zero_turns[0], zero_turns[len(zero_turns) // 2], zero_turns[-1]):
                rst = rst_store.get(turn, race)
                planet = _planet_by_id(rst, planet_id)
                if planet is not None:
                    snapshot = planet
                    snapshot_turn = turn
                    break
        if snapshot is None:
            # cannot verify owner/natives: stay silent instead of guessing
            continue
        natives = _as_int(getattr(snapshot, "natives", 0), 0)
        owner = _as_int(getattr(snapshot, "pNum", 0), 0)
        if natives <= 0 or owner != int(race):
            continue
        nhappy = _as_int(getattr(snapshot, "Nhappy", 0), 0)
        ntax = _as_int(getattr(snapshot, "Ntax", 0), 0)
        colonists = _as_int(getattr(snapshot, "colonists", 0), 0)
        ctax = _as_int(getattr(snapshot, "Ctax", 0), 0)
        nrace = _as_int(getattr(snapshot, "nrace", 0), 0)
        ngov = _as_int(getattr(snapshot, "Ngov", 0), 0)
        ranges = _turn_ranges(zero_turns)
        message = (
            f"Планета #{planet_id} (наша, нативы): налог нативов 0 в "
            f"{len(zero_turns)} ходах, диапазон T{zero_turns[0]}–T{zero_turns[-1]} "
            f"(эпизоды: {_ranges_text(ranges)}). RST T{snapshot_turn}: "
            f"natives={natives} (race={nrace}, gov={ngov}), Ntax={ntax}, "
            f"NHAPPY={nhappy}, colonists={colonists}, Ctax={ctax}."
        )
        if natives >= 10000 and nhappy > 20:
            message += (
                " Нативы многочисленны и счастливы, но налог 0 — потенциальный"
                " доход теряется."
            )
        if natives >= 10000 and colonists < 1000:
            message += (
                " Колонистов мало при богатых нативах — логистика не везёт"
                " колонистов на богатую нативную планету."
            )
        if _base_by_id(rst_store.get(snapshot_turn, race) if rst_store else None, planet_id) is not None:
            message += " Это домашний мир: эпизод суммирован, а не перечислен по ходам."
        flags.append(
            {
                "severity": "WARN",
                "code": "native_tax_zero_streak",
                "turn": zero_turns[0],
                "turns": zero_turns,
                "actor": {"kind": "planet", "id": planet_id},
                "message": message,
            }
        )

    # --- one episode per identical flag ------------------------------------
    seen = set()
    unique = []
    for flag in sorted(flags, key=_flag_sort_key):
        key = (
            flag["code"],
            flag["actor"]["kind"],
            flag["actor"]["id"],
            _as_int(flag["turn"], 0),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(flag)
    return unique


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def _fmt_actor_heading(kind: str, aid: int, rst) -> str:
    kind_ru = {
        "ship": "Корабль", "planet": "Планета", "base": "База",
        "empire": "Империя",
    }.get(kind, kind)
    extra = ""
    if kind == "ship" and rst is not None:
        ship = _ship_by_id(rst, aid)
        if ship is not None:
            hull_id = _as_int(getattr(ship, "hull", 0), 0)
            name = _hull_name(hull_id) or getattr(ship, "name_text", "") or ""
            hull = getattr(ship, "hull", None)
            bits = []
            if name:
                bits.append(f'"{name}"')
            if hull is not None:
                bits.append(f"hull={hull}")
            if bits:
                extra = " (" + ", ".join(bits) + ")"
    if kind == "planet" and rst is not None:
        planet = _planet_by_id(rst, aid)
        if planet is not None:
            owner = getattr(planet, "pNum", None)
            if owner is not None:
                extra = f" (owner={owner})"
    return f"{kind_ru} #{aid}{extra}"


def _short_command(command: dict) -> str:
    """One compact Russian action for the story line."""
    code = _as_int((command or {}).get("code"), -1)
    value = (command or {}).get("value")
    text = "" if value is None else str(value)
    if code == 0x01:
        return f"fcode {_fmt_code(value)}"
    if code == 0x02:
        return f"warp {text}"
    if code == 0x03:
        return f"курс {text}"
    if code == 0x04:
        mission = _as_int(value, -1)
        return f"миссия {text} ({MISSION_RU.get(mission, '?')})" if value is not None else "миссия"
    if code == 0x05:
        return f"главный враг {text}"
    if code == 0x08:
        return f"разгрузка → #{text}"
    if code == 0x0A:
        return f"перехват {text}"
    if code == 0x0B:
        return f"топливо +{text}"
    if code == 0x0C:
        return f"тритан +{text}"
    if code == 0x0D:
        return f"дюран +{text}"
    if code == 0x0E:
        return f"молибден +{text}"
    if code == 0x0F:
        return f"припасы +{text}"
    if code == 0x10:
        return f"колонисты +{text}"
    if code == 0x11:
        return f"кредиты +{text}"
    if code == 0x19:
        return f"нейтроний {text}"
    if code == 0x1A:
        return f"тритан {text}"
    if code == 0x1B:
        return f"дюран {text}"
    if code == 0x1C:
        return f"молибден {text}"
    if code == 0x1D:
        return f"колонисты {text}"
    if code == 0x1E:
        return f"припасы {text}"
    if code == 0x1F:
        return f"кредиты {text}"
    if code == 0x20:
        return f"налог колонистов {text}"
    if code == 0x21:
        return f"налог нативов {text}"
    if code == 0x16:
        return f"шахты {text}"
    if code == 0x17:
        return f"фабрики {text}"
    if code == 0x18:
        return f"оборона {text}"
    if code == 0x22:
        return f"строить базу {text}"
    if code == 0x28:
        return f"защита базы {text}"
    if code == 0x29:
        return f"тех E {text}"
    if code == 0x2A:
        return f"тех H {text}"
    if code == 0x2B:
        return f"тех W {text}"
    if code == 0x2C:
        return f"склад E {text}"
    if code == 0x2D:
        return f"склад H {text}"
    if code == 0x2E:
        return f"склад B {text}"
    if code == 0x2F:
        return f"склад T {text}"
    if code == 0x34:
        mission = _as_int(value, -1)
        return f"миссия базы {text} ({BASE_MISSION_RU.get(mission, '?')})" if value is not None else "миссия базы"
    if code == 0x35:
        return f"сборка {text}"
    if code == 0x36:
        return f"торпеды {text}"
    return translate_command(command)


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in items if item))


def _format_outcome_compact(
    kind: str,
    aid: int,
    turn: int,
    race: int,
    rst_store: RstStore | None,
    *,
    end_turn: int | None = None,
) -> str:
    """Only real before/after changes, one short line (empty when unchanged)."""
    if rst_store is None:
        return ""
    before = rst_store.get(turn, race)
    after = rst_store.get((end_turn if end_turn is not None else turn) + 1, race)
    if before is None and after is None:
        return ""
    changes: list[str] = []
    if kind == "ship":
        old = _ship_by_id(before, aid)
        new = _ship_by_id(after, aid)
        if old is None and new is not None:
            return (
                f"RST: новый корабль pos=({new.xShip},{new.yShip}) "
                f"warp={new.warp} mission={new.mission} fuel={new.eleN}"
            )
        if old is not None and new is not None:
            if (old.xShip, old.yShip) != (new.xShip, new.yShip):
                changes.append(
                    f"pos ({old.xShip},{old.yShip})→({new.xShip},{new.yShip})"
                )
            if old.warp != new.warp:
                changes.append(f"warp {old.warp}→{new.warp}")
            if old.mission != new.mission:
                changes.append(f"mission {old.mission}→{new.mission}")
            if old.eleN != new.eleN:
                changes.append(f"fuel {old.eleN}→{new.eleN}")
            if old.col != new.col:
                changes.append(f"clans {old.col}→{new.col}")
            if old.eleS != new.eleS:
                changes.append(f"sup {old.eleS}→{new.eleS}")
            if old.eleM != new.eleM:
                changes.append(f"mc {old.eleM}→{new.eleM}")
            if old.damage != new.damage:
                changes.append(f"damage {old.damage}→{new.damage}")
        elif old is not None and new is None:
            changes.append("корабль исчез")
    elif kind == "planet":
        old = _planet_by_id(before, aid)
        new = _planet_by_id(after, aid)
        if old is not None and new is not None:
            for attribute, label in (
                ("colonists", "col"), ("natives", "natives"), ("Ctax", "Ctax"),
                ("Ntax", "Ntax"), ("Chappy", "Chappy"), ("Nhappy", "Nhappy"),
                ("factories", "fact"), ("mines", "mines"), ("defposts", "def"),
                ("supplies", "sup"), ("credits", "mc"),
            ):
                old_value = getattr(old, attribute, None)
                new_value = getattr(new, attribute, None)
                if old_value != new_value:
                    changes.append(f"{label} {old_value}→{new_value}")
    elif kind == "base":
        old = _base_by_id(before, aid)
        new = _base_by_id(after, aid)
        if old is not None and new is not None:
            for attribute, label in (
                ("defense", "defense"), ("fighters", "fighters"),
                ("Etech", "Etech"), ("Htech", "Htech"), ("Wtech", "Wtech"),
                ("Ttech", "Ttech"), ("buildhull", "buildhull"),
                ("mission", "mission"),
            ):
                old_value = getattr(old, attribute, None)
                new_value = getattr(new, attribute, None)
                if old_value != new_value:
                    changes.append(f"{label} {old_value}→{new_value}")
        elif old is None and new is not None:
            changes.append("база появилась")
    return ("RST: " + ", ".join(changes)) if changes else ""


def _format_outcome_verbose(
    kind: str, aid: int, turn: int, race: int, rst_store: RstStore | None
) -> str:
    """Detailed before/after lines (used by --verbose/--all)."""
    if rst_store is None:
        return ""
    before = rst_store.get(turn, race)
    after = rst_store.get(turn + 1, race)
    if before is None and after is None:
        return ""
    lines = []
    if kind == "ship":
        old = _ship_by_id(before, aid)
        new = _ship_by_id(after, aid)
        if old is None and new is not None:
            lines.append(
                f"  - Итог: корабль появился в RST после хода (новый). "
                f"pos=({new.xShip},{new.yShip}) warp={new.warp} "
                f"миссия={new.mission} топливо={new.eleN} колонисты={new.col}"
            )
        elif old is not None and new is not None:
            changes = []
            if (old.xShip, old.yShip) != (new.xShip, new.yShip):
                changes.append(
                    f"pos ({old.xShip},{old.yShip})->({new.xShip},{new.yShip})"
                )
            else:
                changes.append(f"pos ({new.xShip},{new.yShip}) без движения")
            changes.append(
                f"warp {old.warp}->{new.warp}" if old.warp != new.warp else f"warp={new.warp}"
            )
            changes.append(
                f"mission {old.mission}->{new.mission}"
                if old.mission != new.mission
                else f"mission={new.mission}"
            )
            if old.eleN != new.eleN:
                changes.append(f"fuel {old.eleN}->{new.eleN}")
            if old.col != new.col:
                changes.append(f"clans {old.col}->{new.col}")
            if old.eleS != new.eleS:
                changes.append(f"sup {old.eleS}->{new.eleS}")
            if old.eleM != new.eleM:
                changes.append(f"mc {old.eleM}->{new.eleM}")
            if old.damage != new.damage:
                changes.append(f"damage {old.damage}->{new.damage}")
            lines.append("  - Итог RST: " + ", ".join(changes))
        elif old is not None and new is None:
            lines.append("  - Итог RST: корабль исчез из RST после хода.")
    elif kind == "planet":
        old = _planet_by_id(before, aid)
        new = _planet_by_id(after, aid)
        if old is not None and new is not None:
            changes = []
            for attribute, label in (
                ("colonists", "col"), ("natives", "natives"), ("Ctax", "Ctax"),
                ("Ntax", "Ntax"), ("Chappy", "Chappy"), ("Nhappy", "Nhappy"),
                ("factories", "fact"), ("mines", "mines"), ("defposts", "def"),
                ("supplies", "sup"), ("credits", "mc"),
            ):
                old_value = getattr(old, attribute, None)
                new_value = getattr(new, attribute, None)
                if old_value != new_value:
                    changes.append(f"{label} {old_value}->{new_value}")
            if changes:
                lines.append("  - Итог RST: " + ", ".join(changes))
            else:
                lines.append(
                    f"  - Итог RST: без изменений (col={new.colonists} "
                    f"natives={new.natives} Ctax={new.Ctax} Ntax={new.Ntax})"
                )
    elif kind == "base":
        old = _base_by_id(before, aid)
        new = _base_by_id(after, aid)
        if old is not None and new is not None:
            changes = []
            for attribute, label in (
                ("defense", "defense"), ("fighters", "fighters"),
                ("Etech", "Etech"), ("Htech", "Htech"), ("Wtech", "Wtech"),
                ("Ttech", "Ttech"), ("buildhull", "buildhull"),
                ("mission", "mission"),
            ):
                old_value = getattr(old, attribute, None)
                new_value = getattr(new, attribute, None)
                if old_value != new_value:
                    changes.append(f"{label} {old_value}->{new_value}")
            if changes:
                lines.append("  - Итог RST: " + ", ".join(changes))
        elif old is None and new is not None:
            lines.append("  - Итог RST: база появилась после хода.")
    return "\n".join(lines)


def _alternatives_text(record: dict, limit: int = 3) -> list[str]:
    """Rejected diagnostic candidates of one decision (never orders)."""
    parts = []
    decision_id = str(record.get("decision_id") or "")
    for alternative in (record.get("alternatives") or [])[:limit]:
        if not isinstance(alternative, dict):
            continue
        option = alternative.get("option") or alternative.get("name") or "?"
        why = _one_line(alternative.get("why_not") or alternative.get("reason"))
        if len(why) > 140:
            why = why[:137] + "..."
        prefix = f"[{decision_id}] " if decision_id else ""
        parts.append(
            f"{prefix}{option}"
            + (f" (не выбрано: {why})" if why else "")
        )
    return parts


def _show_alternatives_compact(record: dict) -> bool:
    """Only alternatives that explain a notable decision."""
    command = record.get("command") or {}
    name = str(command.get("name") or "")
    convergence = (record.get("inputs") or {}).get("convergence") or {}
    if convergence.get("violated"):
        return True
    return name in ("strategy", "base_build", "base_hulls", "base_engines", "intercept", "primary_enemy")


def _flag_at_turn(flags: list[dict], kind: str, aid: int, turn: int) -> list[dict]:
    result = []
    for flag in flags:
        actor = flag["actor"]
        if actor["kind"] != kind or actor["id"] != aid:
            continue
        if _as_int(flag.get("turn"), -1) == turn:
            result.append(flag)
    return result


def _inline_flag_text(flag: dict, limit: int = 340) -> str:
    message = _one_line(flag.get("message"))
    if len(message) > limit:
        message = message[: limit - 3] + "..."
    return f"⚠ {flag['code']}: {message}"


def _select_top_flags(
    flags: list[dict],
    limit: int = 25,
    per_type_min: int = 2,
    per_type_max: int = 6,
) -> list[dict]:
    """Top episodes by priority, balanced across flag types.

    Every type gets at least ``per_type_min`` entries (so a rare but real
    finding is not buried by 50 mission-11 episodes) and at most
    ``per_type_max`` (so one noisy type cannot fill the whole list).
    """
    ordered = sorted(flags, key=_flag_sort_key)
    selected: list[dict] = []
    counts: Counter = Counter()
    for flag in ordered:
        if len(selected) >= limit:
            break
        if counts[flag["code"]] < per_type_min:
            selected.append(flag)
            counts[flag["code"]] += 1
    for flag in ordered:
        if len(selected) >= limit:
            break
        if counts[flag["code"]] >= per_type_max:
            continue
        if flag not in selected:
            selected.append(flag)
            counts[flag["code"]] += 1
    selected.sort(key=_flag_sort_key)
    return selected


def _flags_section(flags: list[dict], *, verbose: bool, limit: int = 25) -> list[str]:
    lines = ["## Диагностика", ""]
    if not flags:
        lines += ["Подозрительных мест по встроенным правилам не найдено.", ""]
        return lines
    counts = Counter(flag["code"] for flag in flags)
    lines.append(f"Эпизодов после фильтрации: **{len(flags)}**")
    lines.append("")
    for code, count in sorted(
        counts.items(), key=lambda pair: (FLAG_PRIORITY.get(pair[0], 99), -pair[1])
    ):
        lines.append(
            f"- `{code}`: {count} — {FLAG_LABEL.get(code, code)}"
        )
    lines.append("")
    shown = flags if verbose else _select_top_flags(flags, limit=limit)
    title = (
        "Все подозрительные места"
        if verbose
        else f"Топ подозрительных мест ({len(shown)} из {len(flags)})"
    )
    lines += [f"### {title}", ""]
    for index, flag in enumerate(shown, 1):
        actor = flag["actor"]
        lines.append(
            f"{index}. ⚠ [{flag['severity']}] T{flag['turn']} "
            f"{actor['kind']}#{actor['id']} `{flag['code']}`: {flag['message']}"
        )
    remaining = len(flags) - len(shown)
    if remaining > 0:
        lines += [
            "",
            f"… ещё {remaining} эпизодов (полный список: `--verbose` или `--all`).",
        ]
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# Compact story: runs of identical routine actions
# ---------------------------------------------------------------------------
#: A run is broken after this many turns so the story still shows updates.
MAX_RUN_TURNS = 6


def _run_pattern(block: dict) -> tuple:
    """Pattern that decides whether consecutive turns continue one run.

    Ships: the set of command names plus the mission (volatile waypoint,
    warp and cargo amounts are ignored).  Planets: command names plus the
    tax values (so a real tax change breaks the run).  Bases: command names.
    """
    kind, _aid = block["actor"]
    names = set()
    mission = None
    taxes = []
    for record in block["records"]:
        if _is_routine_noise(record):
            continue
        command = record.get("command") or {}
        name = str(command.get("name"))
        if name == "fcode":
            continue
        names.add(name)
        if name in ("mission", "base_mission"):
            mission = _as_int(command.get("value"), -2)
        if name in ("colonist_tax", "native_tax"):
            taxes.append((name, _as_int(command.get("value"), 0)))
    if kind == "ship":
        return ("ship", tuple(sorted(names)), mission)
    if kind == "planet":
        return ("planet", tuple(sorted(names)), tuple(sorted(taxes)))
    return (kind, tuple(sorted(names)))


def _build_runs(blocks: list[dict], flags: list[dict]) -> list[dict]:
    """Merge consecutive identical routine blocks into runs.

    A flagged turn always starts a new run, so inline markers stay attached
    to the action they describe.
    """
    runs: list[dict] = []
    latest: dict[tuple[str, int], dict] = {}
    for order, block in enumerate(blocks):
        actor = block["actor"]
        kind, aid = actor
        flag_here = bool(_flag_at_turn(flags, kind, aid, block["turn"]))
        pattern = _run_pattern(block)
        run = latest.get(actor)
        if (
            run is not None
            and block["turn"] == run["end_turn"] + 1
            and run["pattern"] == pattern
            and not flag_here
            and not run["has_flag"]
            and len(run["blocks"]) < MAX_RUN_TURNS
        ):
            run["blocks"].append(block)
            run["end_turn"] = block["turn"]
        else:
            run = {
                "actor": actor,
                "pattern": pattern,
                "start_turn": block["turn"],
                "end_turn": block["turn"],
                "blocks": [block],
                "has_flag": flag_here,
                "order": order,
            }
            latest[actor] = run
            runs.append(run)
    runs.sort(key=lambda run: (run["start_turn"], run["order"]))
    return runs


def _run_command_changes(run: dict, limit: int = 6) -> str:
    """Numeric command values that changed across the run (first->last)."""
    first: dict[str, object] = {}
    last: dict[str, object] = {}
    for block in run["blocks"]:
        for record in block["records"]:
            command = record.get("command") or {}
            name = str(command.get("name"))
            if name in ("fcode", "waypoint"):
                continue
            value = command.get("value")
            if name not in first:
                first[name] = value
            last[name] = value
    changed = [
        f"{name} {value}→{last[name]}"
        for name, value in first.items()
        if last.get(name) != value
    ]
    return ", ".join(changed[:limit])


def _run_chain_text(run: dict, limit: int = 2) -> str:
    chains: Counter = Counter()
    for block in run["blocks"]:
        for record in block["records"]:
            if _is_routine_noise(record):
                continue
            chains[render_chain_compact(record)] += 1
    text = " | ".join(chain for chain, _ in chains.most_common(limit))
    if len(chains) > limit:
        text += f" | +{len(chains) - limit}"
    return text


def _run_is_notable(
    run: dict,
    flags: list[dict],
    race: int,
    rst_store: RstStore | None,
) -> bool:
    """Whether a run belongs in the compact story or in the routine bucket."""
    kind, aid = run["actor"]
    for flag in flags:
        actor = flag["actor"]
        if (
            actor["kind"] == kind
            and actor["id"] == aid
            and run["start_turn"] <= _as_int(flag.get("turn"), -1) <= run["end_turn"]
        ):
            return True
    if kind == "ship":
        if rst_store is not None:
            before = rst_store.get(run["start_turn"], race)
            after = rst_store.get(run["end_turn"] + 1, race)
            if (
                _ship_by_id(before, aid) is None
                and _ship_by_id(after, aid) is not None
            ):
                return True  # a ship just built deserves its line
        info = _ship_hull_info(
            rst_store.get(run["start_turn"], race) if rst_store else None, aid
        )
        if info.get("name") and _is_cargo_hull(info["name"]):
            return False  # routine freighter/transport cargo run
    return True


def _render_compact_runs(
    blocks: list[dict],
    flags: list[dict],
    *,
    race: int,
    rst_store: RstStore | None,
) -> list[str]:
    """The compact story: one line per actor run instead of per command."""
    runs = _build_runs(blocks, flags)
    runs_by_turn: dict[int, list[dict]] = defaultdict(list)
    for run in runs:
        runs_by_turn[run["start_turn"]].append(run)

    lines: list[str] = []
    for turn in sorted(runs_by_turn):
        turn_lines: list[str] = []
        notable: list[dict] = []
        routine: list[dict] = []
        for run in runs_by_turn[turn]:
            if _run_is_notable(run, flags, race, rst_store):
                notable.append(run)
            else:
                routine.append(run)
        for run in notable:
            kind, aid = run["actor"]
            first_block = run["blocks"][0]
            rst = rst_store.get(run["start_turn"], race) if rst_store else None
            actions = [
                _short_command(record.get("command") or {})
                for record in first_block["records"]
                if not _is_routine_noise(record)
            ]
            action_text = "; ".join(_unique(actions))
            if run["end_turn"] > run["start_turn"]:
                action_text += (
                    f" (T{run['start_turn']}–T{run['end_turn']},"
                    f" {len(run['blocks'])} ход.)"
                )
            changes = _run_command_changes(run)
            if changes:
                action_text += f" · изменения: {changes}"

            line = f"- **{_fmt_actor_heading(kind, aid, rst)}**: {action_text}"
            chain_text = _run_chain_text(run)
            if chain_text:
                line += f" → {chain_text}"
            outcome = _format_outcome_compact(
                kind, aid, run["start_turn"], race, rst_store,
                end_turn=run["end_turn"],
            )
            if outcome:
                line += f" | {outcome}"
            turn_lines.append(line)

            alternatives: list[str] = []
            for record in first_block["records"]:
                if _show_alternatives_compact(record):
                    alternatives.extend(_alternatives_text(record, limit=2))
            if alternatives:
                turn_lines.append(
                    "  - Отклонённые кандидаты (не приказ): "
                    + "; ".join(_unique(alternatives)[:2])
                )
            for flag in flags:
                actor = flag["actor"]
                if actor["kind"] != kind or actor["id"] != aid:
                    continue
                if not run["start_turn"] <= _as_int(flag.get("turn"), -1) <= run["end_turn"]:
                    continue
                turn_lines.append(f"  - {_inline_flag_text(flag)}")
        if routine:
            kinds = Counter(run["actor"][0] for run in routine)
            parts = ", ".join(f"{count}×{kind}" for kind, count in kinds.most_common())
            turn_lines.append(
                f"- Рутина (свернуто): {parts} без значимых событий;"
                " подробности: `--verbose` или `--all`."
            )
        if turn_lines:
            lines.append(f"### Ход {turn}")
            lines.append("")
            lines.extend(turn_lines)
    return lines


def render_race_story(
    source: Path,
    race: int,
    records: list[dict],
    *,
    rst_store: RstStore | None = None,
    errors: list[dict] | None = None,
    files: list[Path] | None = None,
    include_all: bool = False,
    verbose: bool = False,
    max_turn: int | None = None,
    allies: set[int] | list[int] | tuple[int, ...] | None = None,
) -> str:
    files = files or []
    errors = errors or []
    detail = bool(verbose or include_all)
    flags = detect_flags(
        records,
        race=race,
        rst_store=rst_store,
        all_records=include_all,
        allies=allies,
    )

    filtered = []
    for record in records:
        if max_turn is not None and _as_int(record.get("turn"), 0) > max_turn:
            continue
        if not include_all and _is_routine_noise(record):
            continue
        filtered.append(record)

    turns = sorted({_as_int(record.get("turn"), 0) for record in records})
    total = 0
    with_convergence = 0
    verdicts: Counter = Counter()
    meet_nodes: Counter = Counter()
    chains: Counter = Counter()
    no_convergence_examples = []
    for record in records:
        command = record.get("command") or {}
        if _as_int(command.get("code"), -1) == 0 and str(
            command.get("name")
        ) in ("summary", "strategy"):
            continue
        total += 1
        convergence = ((record.get("inputs") or {}).get("convergence")) or {}
        if convergence:
            with_convergence += 1
            verdicts[str(convergence.get("verdict") or "?")] += 1
            meet_nodes[str(convergence.get("meet_node") or "?")] += 1
            bottom = convergence.get("bottom_path") or []
            top = convergence.get("top_path") or []
            ascent = bottom if bottom else list(reversed(top))
            if ascent:
                chains[" → ".join(str(node) for node in ascent)] += 1
        elif len(no_convergence_examples) < 10:
            no_convergence_examples.append(record)

    lines: list[str] = []
    lines.append(f"# Хронологическая история решений: раса {race}")
    lines.append("")
    lines.append(f"Источник: `{source}`")
    lines.append(
        f"Записей решений: **{len(records)}** (показано: {len(filtered)}), "
        f"файлов: {len(files)}"
    )
    if turns:
        lines.append(f"Ходы: **{turns[0]}–{turns[-1]}** ({len(turns)} ходов)")
    lines.append("")
    lines.extend(_flags_section(flags, verbose=detail))
    if errors:
        lines.append(f"Ошибки чтения JSONL: {len(errors)} (показаны первые 5)")
        for error in errors[:5]:
            lines.append(
                f"- `{error.get('file')}`:{error.get('line')} {error.get('error')}"
            )
        lines.append("")
    lines += ["## Хронология по ходам", ""]

    blocks = group_by_turn_actor(filtered)
    if detail:
        blocks_by_turn: dict[int, list[dict]] = defaultdict(list)
        for block in blocks:
            blocks_by_turn[block["turn"]].append(block)
        for turn in sorted(blocks_by_turn):
            turn_lines: list[str] = []
            for block in blocks_by_turn[turn]:
                kind, aid = block["actor"]
                block_flags = _flag_at_turn(flags, kind, aid, turn)
                rst_before = rst_store.get(turn, race) if rst_store else None
                turn_lines.append(f"#### {_fmt_actor_heading(kind, aid, rst_before)}")
                turn_lines.append("")
                for record in block["records"]:
                    command = record.get("command") or {}
                    code = _as_int(command.get("code"), -1)
                    name = str(command.get("name") or "")
                    if not include_all and (code == 0x01 or name == "fcode"):
                        continue
                    human = translate_command(command)
                    summary = _one_line(record.get("summary"))
                    reason = _one_line(record.get("reason"))
                    decision_id = str(record.get("decision_id") or "")
                    turn_lines.append(
                        f"- Действие: **{human}**"
                        + (f" · `{decision_id}`" if decision_id else "")
                    )
                    if summary:
                        turn_lines.append(f"  - Что это: {summary}")
                    if reason:
                        turn_lines.append(f"  - Зачем (решение бота): {reason}")
                    turn_lines.append(
                        f"  - Цепочка: Действие → {render_chain_compact(record)}"
                    )
                    alternatives = _alternatives_text(record)
                    if alternatives:
                        turn_lines.append(
                            "  - Отклонённые кандидаты (не приказ): "
                            + "; ".join(alternatives)
                        )
                outcome = _format_outcome_verbose(kind, aid, turn, race, rst_store)
                if outcome:
                    turn_lines.append(outcome)
                for flag in block_flags:
                    turn_lines.append(f"  - {_inline_flag_text(flag)}")
                turn_lines.append("")
            if turn_lines:
                lines.append(f"### Ход {turn}")
                lines.append("")
                lines.extend(turn_lines)
    else:
        lines.extend(
            _render_compact_runs(blocks, flags, race=race, rst_store=rst_store)
        )

    # --- ascending-tree summary -------------------------------------------
    lines += ["## Сводка по дереву правил/стратегий", ""]
    lines.append(f"- Команд/записей всего: {total}")
    lines.append(f"- С доказательством сходимости (convergence): {with_convergence}")
    lines.append(f"- Без доказательства сходимости: {total - with_convergence}")
    if verdicts:
        lines.append(
            "- Вердикты convergence: "
            + ", ".join(f"`{key}`={value}" for key, value in verdicts.most_common())
        )
    lines += ["", "### Узлы meet_node (куда сошлись решения)", ""]
    if meet_nodes:
        for key, value in meet_nodes.most_common():
            lines.append(f"- `{key}`: {value}")
    else:
        lines.append("- нет данных")
    lines += ["", "### Топ веток стратегии (bottom->...->G0)", ""]
    if chains:
        for key, value in chains.most_common(20):
            lines.append(f"- {value}× `{key}`")
    else:
        lines.append("- нет данных")
    lines.append("")
    if no_convergence_examples:
        lines += ["### Примеры записей без convergence", ""]
        for record in no_convergence_examples[:10]:
            actor = record.get("actor") or {}
            command = record.get("command") or {}
            lines.append(
                f"- T{record.get('turn')} {actor.get('kind')}#{actor.get('id')} "
                f"{command.get('name')}={command.get('value')} — "
                f"{_one_line(record.get('summary'))[:140]}"
            )
        lines.append("")

    lines += ["## Индекс флагов", ""]
    if not flags:
        lines.append("Нет флагов.")
    else:
        counts = Counter(flag["code"] for flag in flags)
        for code, count in sorted(
            counts.items(), key=lambda pair: (FLAG_PRIORITY.get(pair[0], 99), -pair[1])
        ):
            lines.append(f"- `{code}`: {count}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI / build
# ---------------------------------------------------------------------------
def build_story(
    source: Path,
    *,
    out_dir: Path | None = None,
    races: list[int] | None = None,
    include_all: bool = False,
    verbose: bool = False,
    max_turn: int | None = None,
    tmp_root: Path | None = None,
    allies: dict[int, set[int]] | None = None,
) -> list[Path]:
    """Render stories for the given races.

    ``allies`` optionally overrides the teammate races loaded from
    ``match.json`` per race (``{race: {ally, ...}}``).
    """
    source = Path(source)
    tmp_root = (
        Path(tmp_root)
        if tmp_root
        else Path(tempfile.gettempdir()) / "opencode" / "decision_story"
    )
    if races is None:
        races = list(_played_races_safe(source, tmp_root))
    if not races:
        raise ValueError(f"no races found under {source}")

    if out_dir is not None:
        target = Path(out_dir)
    elif source.is_dir():
        target = source / "reports"
    else:
        target = Path.cwd() / "reports"
    target.mkdir(parents=True, exist_ok=True)

    rst_store = RstStore(source, tmp_root)

    written: list[Path] = []
    for race in races:
        records, errors, files, _root = load_records_for_race(
            source, race, tmp_root=tmp_root
        )
        if not records and not files:
            print(f"race {race}: no decision logs, skipped")
            continue
        race_allies = (allies or {}).get(race)
        if race_allies is None:
            race_allies = load_race_allies(source, race)
        text = render_race_story(
            source,
            race,
            records,
            rst_store=rst_store,
            errors=errors,
            files=files,
            include_all=include_all,
            verbose=verbose,
            max_turn=max_turn,
            allies=race_allies,
        )
        out = target / f"race{race}.story.md"
        out.write_text(text, encoding="utf-8")
        flags = detect_flags(
            records, race=race, rst_store=rst_store, allies=race_allies
        )
        counts = Counter(flag["code"] for flag in flags)
        top = ", ".join(
            f"{code}={count}"
            for code, count in sorted(
                counts.items(),
                key=lambda pair: (FLAG_PRIORITY.get(pair[0], 99), -pair[1]),
            )[:5]
        )
        print(
            f"race {race}: {len(records)} records, {len(flags)} flags "
            f"[{top}] -> {out}"
        )
        written.append(out)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render chronological natural-language story of bot decisions."
    )
    parser.add_argument(
        "source", help="Match archive dir, logs dir, decisions dir, or a race jsonl file"
    )
    parser.add_argument(
        "--race", "--races", dest="races", default=None,
        help="Race number(s), e.g. 1 or 1,2",
    )
    parser.add_argument(
        "--out-dir", default=None,
        help="Output directory (default: <source>/reports)",
    )
    parser.add_argument(
        "--format", default="markdown", choices=["markdown"],
        help="Output format",
    )
    parser.add_argument(
        "--all", action="store_true",
        help="Include routine/bookkeeping records and full detail",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Detailed per-command blocks instead of the compact story",
    )
    parser.add_argument(
        "--max-turn", type=int, default=None, help="Limit to turns <= N"
    )
    parser.add_argument(
        "--tmp-root", default=None,
        help="Temp root for extracted tar members",
    )
    args = parser.parse_args(argv)

    source = Path(args.source)
    races = parse_races(args.races) if args.races else None
    out_dir = Path(args.out_dir) if args.out_dir else None
    tmp_root = Path(args.tmp_root) if args.tmp_root else None
    try:
        written = build_story(
            source,
            out_dir=out_dir,
            races=races,
            include_all=args.all,
            verbose=args.verbose,
            max_turn=args.max_turn,
            tmp_root=tmp_root,
        )
    except Exception as error:  # noqa: BLE001 - CLI reports any failure
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not written:
        print("no reports written")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
