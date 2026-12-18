"""The Q 1.52 runtime environment: DGROUP globals, HOST arrays and MEMO.

``Q.EXE`` keeps its whole mutable state in one DGROUP segment plus a handful
of heap blocks whose far pointers live in that segment.  This module models
exactly that state so the native VM (``qplayer``) and the builtins can run
against real data::

    QEnvironment
      globals    bytearray(DGROUP_SIZE)   # DGROUP:0..0x1fff
      memo       bytearray(65000)         # [0x82], page 0 = HCONFIG.HST
      planets    bytearray(42500)         # [0x56]  500 x 85
      bases1     bytearray(39000)         # [0x5a]  250 x 156
      bases2     bytearray(39000)         # [0x5e]  250 x 156
      ships      bytearray(53500)         # [0x62]  500 x 107
      mines      bytearray(6000)          # [0x66]  500 x 12
      xyplan     bytearray(3000)          # [0x6a]  500 x 6
      hullspec   bytearray(6300)          # [0x6e]  105 x 60
      engspec    bytearray(594)           # [0x72]  9 x 66
      beamspec   bytearray(360)           # [0x76]  10 x 36
      torpspec   bytearray(380)           # [0x7a]  10 x 38
      truehull   bytearray(440)           # [0x7e]  40-byte records
      grey       bytearray(file size)     # relations at 0x71e

Everything is a raw ``bytearray`` in The Q's own memory layout: the VM
addresses records by byte offset, so the builtin provider can read and write
these buffers directly (or through :meth:`read_entity` / :meth:`write_entity`).

DGROUP offsets (from Q.EXE 1.52)
================================

==========================  =====  ==========================================
offset                      size   meaning
==========================  =====  ==========================================
``0x56``                    2+2    far ptr planets
``0x5a`` / ``0x5e``          2+2    far ptr base halves (1..250 / 251..500)
``0x62``                    2+2    far ptr ships
``0x66``                    2+2    far ptr mines
``0x6a``                    2+2    far ptr XYPLAN
``0x6e``                    2+2    far ptr hull specs
``0x72``                    2+2    far ptr engine specs
``0x76``                    2+2    far ptr beam specs
``0x7a``                    2+2    far ptr torpedo specs
``0x7e``                    2+2    far ptr TRUEHULL
``0x82``                    2+2    far ptr MEMO (65000 bytes)
``0x86``                    67     Pascal string: game directory + separator
``0xdc``                    2      registration flag ``[0xdd]`` (byte)
``0xd0..0xd3``              4      HOST dirty flags (PDATA/BDATA/SHIP/MINES)
``0xd8``                    1      MEMO (``.QM``) dirty flag
``0x1b6``                   2      relation word of the current race
``0x1b8..0x1cd``            22     race relation table (11 words)
``0x1ce``                   1      1 = aggressive list, 0 after ``-``
``0x1cf``                   1      ``S`` command line flag
``0x220``                   11     ``"123456789AB"`` race characters
``0x22b..0x235``            11     allowed-race mask from the module header
``0x236..0x240``            11     selected race counts
``0x350``                   4      ``"QSCR"`` module magic
``0x354``                   1      MEMO page count; valid pages are 0..count inclusive
``0x355``                   4      entity subscript size table ``0,1,2,4``
``0x39c`` / ``0x39e``        2+2    RNG state (low/high word)
``0x6c2``                   1      current race
``0x6c3``                   21     Pascal string: race argument
``0x6d8``                   4      module body offset (title length + 0x16)
``0x6dc``                   2      turn number
``0x197c``                  330     race name table (30 bytes per race)
``0x199a``                  330     RACE.NM long names as loaded
==========================  =====  ==========================================

Startup sequence modelled here (Q.EXE ``0x15465``..``0x161xx``)
===============================================================

1. The clock seeds the RNG (``Randomize`` at image ``0xa1ac``): ``CX`` (hour,
   minute) goes to ``0x39c`` and ``DX`` (second, hundredths) to ``0x39e``.
   :class:`QEnvironment` defaults to the deterministic ``12:00:00`` seed
   (``0x00000c00``); pass ``seed="time"`` for the DOS behaviour.
2. Argument 2 is uppercased, a leading ``/`` is dropped, and every character
   is scanned: ``-`` switches to the defensive list (``[0x1ce] = 0``), ``S``
   sets ``[0x1cf]``, race characters ``1..9A B`` increment the per-race count
   at ``0x236 + race - 1``.
3. The module (``QPLAYER.Q`` by default) is validated (``QSCR`` magic, version
   1st byte ``0x17..0x19``, title), its 11-byte allowed-race mask is copied to
   ``0x22b``, its MEMO page count to ``0x354`` (max ``0x40``) and the body
   offset ``title_length + 0x16`` to ``0x6d8``.
4. HCONFIG.HST is read into MEMO page 0, NEXTTURN.HST's word at offset 18 into
   ``0x6dc``, then the HOST files are read into the arrays listed above and
   GREY.HST's 22 relation bytes at offset ``0x71e`` into ``0x1b8``.
5. Per race, ``PLAYER<race>.QM`` is loaded into MEMO pages 1..``[0x354]``,
   the module runs, and the dirty MEMO is written back as ``QMEM\\0`` plus
   those pages.

File semantics
==============

* ``.QM`` = ``b"QMEM\\0"`` + ``[0x354]`` pages of 1000 bytes (page 0 is *not*
  in the file; it is HCONFIG.HST and is never saved).  MEMO pages
  ``0..[0x354]`` are valid (inclusive), so the 50 pages of QPLAYER's file
  occupy pages 1..50.
* HOST saves rewrite only the record bodies at the same offsets The Q uses
  (PDATA/BDATA/SHIP at 2, MINES at 0) and keep the original header/trailer,
  so an unchanged load/save cycle is byte identical.
* Missing files never crash the environment: the buffer stays zero-filled,
  a warning is recorded in :attr:`warnings`, and ``save_host`` does not create
  files that were not loaded.  ``allow_missing=False`` turns that into an
  error.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

try:  # package import (tests) and direct execution both work
    from . import hostdata as H
except ImportError:  # pragma: no cover - direct execution
    import hostdata as H  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_RACES = 11
RACE_CHARS = b"123456789AB"
SHAREWARE_RACES = frozenset((1, 2, 10, 11))

DGROUP_SIZE = 0x2000
MEMO_PAGE_BYTES = 1000
MEMO_PAGES_MAX = 0x40
MEMO_TOTAL_BYTES = 65000
MEMO_ITEMS = 500
QM_MAGIC = b"QMEM\x00"

#: DGROUP offsets used by the environment (see the module docstring).
G_REGISTERED = 0x00DD
G_DIRTY_PLANETS = 0x00D0
G_DIRTY_BASES = 0x00D1
G_DIRTY_SHIPS = 0x00D2
G_DIRTY_MINES = 0x00D3
G_MEMO_DIRTY = 0x00D8
G_RELATION_WORDS = 0x01B6
G_RELATIONS = 0x01B8
G_AGGRESSIVE = 0x01CE
G_S_FLAG = 0x01CF
G_RACE_CHARS = 0x0220
G_ALLOWED_RACES = 0x022B
G_RACE_COUNTS = 0x0236
G_MODULE_MAGIC = 0x0350
G_MEMO_PAGES = 0x0354
G_SUB_SIZES = 0x0355
G_RNG_LO = 0x039C
G_RNG_HI = 0x039E
G_RACE = 0x06C2
G_RACE_ARG = 0x06C3
G_BODY_OFFSET = 0x06D8
G_TURN = 0x06DC
G_RACE_NAME_TABLE = 0x197C
G_RACE_NAMES = 0x199A

#: Static DGROUP defaults The Q's image already contains.
DEFAULT_SUB_SIZES = bytes((0x00, 0x01, 0x02, 0x04))

#: Race name record length in DGROUP and RACE.NM.
RACE_NAME_SIZE = 30

#: GREY.HST layout: 500 planet->race words, then the 22-byte relation table.
RELATION_FILE_OFFSET = 0x71E
RELATION_BYTES = 0x16
GREY_MIN_SIZE = RELATION_FILE_OFFSET + RELATION_BYTES

#: Default deterministic RNG seed: DOS clock 12:00:00 -> CX=0x0c00, DX=0.
DEFAULT_SEED = 0x00000C00

#: HOST arrays copied into the Q memory layout, in the order Q reads them.
HOST_ARRAY_KEYS = ("planets", "bases", "ships", "mines", "xyplan")

#: HOST arrays The Q writes back at shutdown (XYPLAN/specs are read-only).
HOST_SAVE_KEYS = ("planets", "bases", "ships", "mines")

#: Spec files: name -> (attribute, bytes The Q copies).
SPEC_ARRAYS: dict[str, tuple[str, int]] = {
    "HULLSPEC.DAT": ("hullspec", 6300),
    "ENGSPEC.DAT": ("engspec", 594),
    "BEAMSPEC.DAT": ("beamspec", 360),
    "TORPSPEC.DAT": ("torpspec", 380),
}

TRUEHULL_BYTES = 440
RACE_NM_BYTES = 330
HCONFIG_BYTES = 1000


class QEnvironmentError(Exception):
    """Base error for the native Q environment."""


class ModuleFormatError(QEnvironmentError):
    """The Q script module header is malformed."""


class RaceArgumentError(QEnvironmentError):
    """The race argument string is inconsistent with the requested race."""


class RaceNotSupported(QEnvironmentError):
    """The shareware build does not support the requested race."""


class ScriptNotForRace(QEnvironmentError):
    """The module's allowed-race mask excludes the requested race."""


# ---------------------------------------------------------------------------
# Small integer helpers
# ---------------------------------------------------------------------------


def _u16(buffer, offset: int) -> int:
    return struct.unpack_from("<H", buffer, offset)[0]


def _s16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _s32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


# ---------------------------------------------------------------------------
# Entity kinds
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EntityKind:
    """One HOST entity array as The Q addresses it (builtin operands 5..12)."""

    kind: int
    name: str
    count: int
    record_size: int
    array: str
    split_at: int = 0

    @property
    def size(self) -> int:
        return self.count * self.record_size


ENTITY_KINDS: dict[int, EntityKind] = {
    5: EntityKind(5, "planet", 500, 85, "planets"),
    6: EntityKind(6, "base", 500, 156, "bases", split_at=250),
    7: EntityKind(7, "ship", 500, 107, "ships"),
    8: EntityKind(8, "mine", 500, 12, "mines"),
    9: EntityKind(9, "hullspec", 105, 60, "hullspec"),
    10: EntityKind(10, "engspec", 9, 66, "engspec"),
    11: EntityKind(11, "beamspec", 10, 36, "beamspec"),
    12: EntityKind(12, "torpspec", 10, 38, "torpspec"),
}

ENTITY_NAMES = {kind: info.name for kind, info in ENTITY_KINDS.items()}


# ---------------------------------------------------------------------------
# Race argument parsing
# ---------------------------------------------------------------------------


@dataclass
class RaceSelection:
    """Result of scanning the race argument exactly like Q.EXE does.

    ``counts`` has 11 entries (race 1 at index 0).  ``plan`` keeps the scan
    order with the aggressive/defensive mode that is active *at that point*
    (``[0x1ce]``): races before ``-`` run aggressive, races after it run
    defensive.  ``aggressive_flag``/``s_flag`` are the final global values
    after the scan.
    """

    spec: str
    counts: list[int]
    plan: list[tuple[int, int]]
    invalid: list[str]
    aggressive_flag: int = 1
    s_flag: int = 0

    def mode(self, race: int) -> int:
        """Aggressive flag active when *race* first appears (default 1)."""
        for planned, mode in self.plan:
            if planned == race:
                return mode
        return 1

    @property
    def races(self) -> list[int]:
        return [race for race in range(1, MAX_RACES + 1) if self.counts[race - 1]]


def parse_race_arguments(spec: str) -> RaceSelection:
    """Scan ``[/][s]aggressive[-defensive]`` like the Q startup code.

    A leading ``/`` is dropped, letters are uppercased, ``-`` switches to the
    defensive list, ``S`` sets ``[0x1cf]`` and ``1..9``/``A``/``B`` increment
    the race count.  Unknown characters are reported in ``invalid`` (The Q
    logs them and continues).
    """
    text = spec.upper()
    if text.startswith("/"):
        text = text[1:]
    counts = [0] * MAX_RACES
    plan: list[tuple[int, int]] = []
    invalid: list[str] = []
    mode = 1
    s_flag = 0
    for char in text:
        if char == "-":
            mode = 0
            continue
        if char == "S":
            s_flag = 1
            continue
        position = RACE_CHARS.find(char.encode("latin-1"))
        if position < 0:
            invalid.append(char)
            continue
        race = position + 1
        counts[race - 1] += 1
        plan.append((race, mode))
    return RaceSelection(
        spec=spec,
        counts=counts,
        plan=plan,
        invalid=invalid,
        aggressive_flag=mode,
        s_flag=s_flag,
    )


# ---------------------------------------------------------------------------
# Module header
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModuleHeader:
    """``QSCR`` module header (The Q reads it before any HOST data)."""

    magic: bytes
    version: bytes
    title: bytes
    allowed_races: tuple[int, ...]
    memo_pages: int
    body_offset: int
    size: int

    @property
    def title_text(self) -> str:
        return self.title.decode("cp1251", errors="replace")


def parse_module_header(data: bytes) -> ModuleHeader:
    """Validate and split a Q script module header.

    Raises :class:`ModuleFormatError` for a bad magic, an unsupported first
    version byte (Q accepts ``0x17..0x19``) or a truncated title.
    """
    data = bytes(data)
    if len(data) < 10 or data[:4] != b"QSCR":
        raise ModuleFormatError("not a Q module (missing QSCR magic)")
    version = data[4:9]
    if len(version) < 5:
        raise ModuleFormatError("truncated Q module version")
    if not 0x17 <= version[0] <= 0x19:
        raise ModuleFormatError(
            "incompatible Q module version %d" % version[0]
        )
    title_length = data[9]
    title = data[10:10 + title_length]
    if len(title) != title_length:
        raise ModuleFormatError("truncated Q module title")
    position = 10 + title_length
    allowed = data[position:position + MAX_RACES]
    allowed = allowed.ljust(MAX_RACES, b"\x00")
    pages = data[position + MAX_RACES] if len(data) > position + MAX_RACES else 0
    return ModuleHeader(
        magic=data[:4],
        version=version,
        title=title,
        allowed_races=tuple(allowed),
        memo_pages=pages,
        body_offset=title_length + 0x16,
        size=position + MAX_RACES + 1,
    )


# ---------------------------------------------------------------------------
# HOST save framing
# ---------------------------------------------------------------------------


@dataclass
class _HostFrame:
    """Original on-disk framing of one HOST array."""

    header: bytes = b""
    trailer: bytes = b""
    source_name: str = ""
    present: bool = False


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


class QEnvironment:
    """The Q's runtime memory and file environment for one race.

    Parameters
    ----------
    game_dir:
        Directory holding PDATA/BDATA/SHIP/MINES/... (read and written).
    host:
        An already loaded :class:`hostdata.HostData`; overrides ``game_dir``
        for the initial data while ``game_dir`` (or ``host.directory``)
        still selects where files are saved.
    module_path / module_data:
        ``QPLAYER.Q`` (or another ``.Q`` module).  Without one, the default
        header values of ``QPLAYER.Q`` 1.52 are assumed (50 MEMO pages,
        all races allowed, body offset 0x21).
    race:
        The single race to run (1..11).  ``race_spec`` is the Q command line
        race argument; when given it must select ``race``.
    aggressive / s_flag:
        Override ``[0x1ce]`` / ``[0x1cf]`` derived from ``race_spec``.
    registered:
        Whether ``Q.REG`` was accepted.  The shareware build only supports
        races 1, 2, 10, 11.
    seed:
        32-bit RNG seed, ``(cx, dx)`` tuple, or ``"time"`` for the DOS clock.
    memo_pages:
        Override the module header's MEMO page count (max 0x40).
    allow_missing:
        Keep going when HOST files are absent (default).  ``False`` raises
        :class:`hostdata.HostDataError` instead.
    warn:
        Optional callback for non-fatal warnings (they are always recorded
        in :attr:`warnings`).
    """

    def __init__(
        self,
        game_dir: str | Path | None = None,
        *,
        host: H.HostData | None = None,
        module_path: str | Path | None = None,
        module_data: bytes | None = None,
        race: int = 1,
        race_spec: str = "",
        aggressive: bool | int | None = None,
        s_flag: bool | int | None = None,
        registered: bool = False,
        seed: int | tuple[int, int] | str = DEFAULT_SEED,
        memo_pages: int | None = None,
        allow_missing: bool = True,
        warn: Callable[[str], None] | None = None,
    ):
        if not 1 <= race <= MAX_RACES:
            raise RaceArgumentError("race must be 1..11, got %r" % (race,))
        self.game_dir = Path(game_dir) if game_dir is not None else None
        self.race = race
        self.registered = bool(registered)
        self.warnings: list[str] = []
        self._warn_sink = warn
        self._frames: dict[str, _HostFrame] = {}
        self.module_header: ModuleHeader | None = None
        self.module_path: Path | None = None
        self._grey_present = False
        self.nextturn = bytearray()

        self._init_buffers()
        self._init_globals()

        if game_dir is not None:
            self._store_pascal(G_DIR_STRING, str(game_dir) + "/", 0x43)

        if module_data is None and module_path is not None:
            module_data = Path(module_path).read_bytes()
            self.module_path = Path(module_path)
        if module_data is not None:
            self.load_module(module_data)

        self.apply_race_spec(race_spec)
        if aggressive is not None:
            self.globals[G_AGGRESSIVE] = 1 if aggressive else 0
        if s_flag is not None:
            self.globals[G_S_FLAG] = 1 if s_flag else 0

        if host is not None:
            if self.game_dir is None:
                self.game_dir = Path(host.directory) if host.directory else None
            self._apply_host_data(host)
        elif game_dir is not None:
            self.load_host(game_dir, allow_missing=allow_missing)

        if memo_pages is not None:
            if not 0 <= memo_pages <= MEMO_PAGES_MAX:
                raise QEnvironmentError(
                    "memo_pages must be 0..%d, got %r"
                    % (MEMO_PAGES_MAX, memo_pages)
                )
            self.globals[G_MEMO_PAGES] = memo_pages

        self._mask_counts()
        self.select_race(race)
        self.set_seed(seed)

    # -- construction ---------------------------------------------------
    def _init_buffers(self) -> None:
        self.planets = bytearray(500 * 85)
        self.bases1 = bytearray(250 * 156)
        self.bases2 = bytearray(250 * 156)
        self.ships = bytearray(500 * 107)
        self.mines = bytearray(500 * 12)
        self.xyplan = bytearray(500 * 6)
        self.hullspec = bytearray(105 * 60)
        self.engspec = bytearray(9 * 66)
        self.beamspec = bytearray(10 * 36)
        self.torpspec = bytearray(10 * 38)
        self.truehull = bytearray(TRUEHULL_BYTES)
        self.memo = bytearray(MEMO_TOTAL_BYTES)
        self.grey = bytearray()

    def _init_globals(self) -> None:
        self.globals = bytearray(DGROUP_SIZE)
        self.globals[G_MODULE_MAGIC:G_MODULE_MAGIC + 4] = b"QSCR"
        self.globals[G_SUB_SIZES:G_SUB_SIZES + 4] = DEFAULT_SUB_SIZES
        self.globals[G_RACE_CHARS:G_RACE_CHARS + MAX_RACES] = RACE_CHARS
        self.globals[G_ALLOWED_RACES:G_ALLOWED_RACES + MAX_RACES] = (
            b"\x01" * MAX_RACES
        )
        self.globals[G_AGGRESSIVE] = 1
        self.globals[G_S_FLAG] = 0
        self.globals[G_MEMO_PAGES] = 0x32
        self.globals[G_REGISTERED] = 1 if self.registered else 0
        # Default QPLAYER.Q 1.52 header: title length 11 -> body 0x21.
        self.set_global_u32(G_BODY_OFFSET, 0x21)

    # -- warnings -------------------------------------------------------
    def warn(self, message: str) -> None:
        self.warnings.append(message)
        if self._warn_sink is not None:
            self._warn_sink(message)

    # -- raw DGROUP access ---------------------------------------------
    def global_u8(self, offset: int) -> int:
        return self.globals[offset]

    def global_u16(self, offset: int) -> int:
        return _u16(self.globals, offset)

    def global_u32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.globals, offset)[0]

    def set_global_u8(self, offset: int, value: int) -> None:
        self.globals[offset] = value & 0xFF

    def set_global_u16(self, offset: int, value: int) -> None:
        struct.pack_into("<H", self.globals, offset, value & 0xFFFF)

    def set_global_u32(self, offset: int, value: int) -> None:
        struct.pack_into("<I", self.globals, offset, value & 0xFFFFFFFF)

    def global_bytes(self, offset: int, length: int) -> bytes:
        return bytes(self.globals[offset:offset + length])

    def set_global_bytes(self, offset: int, value: bytes) -> None:
        self.globals[offset:offset + len(value)] = value

    def _store_pascal(self, offset: int, text: str, limit: int) -> None:
        raw = text.encode("cp1251", errors="replace")[:limit]
        self.globals[offset] = len(raw)
        self.globals[offset + 1:offset + 1 + len(raw)] = raw

    # -- module ---------------------------------------------------------
    def load_module(self, data: bytes) -> ModuleHeader:
        """Validate a module header and install its globals."""
        header = parse_module_header(data)
        if header.memo_pages > MEMO_PAGES_MAX:
            self.warn(
                "Illegal number of MEMO pages: %d (clamped to %d)"
                % (header.memo_pages, MEMO_PAGES_MAX)
            )
        pages = min(header.memo_pages, MEMO_PAGES_MAX)
        self.module_header = header
        self.globals[G_MEMO_PAGES] = pages
        self.globals[G_ALLOWED_RACES:G_ALLOWED_RACES + MAX_RACES] = bytes(
            header.allowed_races
        )
        self.set_global_u32(G_BODY_OFFSET, header.body_offset)
        return header

    @property
    def memo_pages(self) -> int:
        return self.globals[G_MEMO_PAGES]

    @property
    def body_offset(self) -> int:
        return self.global_u32(G_BODY_OFFSET)

    @property
    def turn(self) -> int:
        return self.global_u16(G_TURN)

    @property
    def allowed_races(self) -> tuple[int, ...]:
        return tuple(self.globals[G_ALLOWED_RACES:G_ALLOWED_RACES + MAX_RACES])

    @property
    def selected_counts(self) -> tuple[int, ...]:
        return tuple(self.globals[G_RACE_COUNTS:G_RACE_COUNTS + MAX_RACES])

    @property
    def dirty_flags(self) -> dict[str, bool]:
        return {
            "planets": bool(self.globals[G_DIRTY_PLANETS]),
            "bases": bool(self.globals[G_DIRTY_BASES]),
            "ships": bool(self.globals[G_DIRTY_SHIPS]),
            "mines": bool(self.globals[G_DIRTY_MINES]),
            "memo": bool(self.globals[G_MEMO_DIRTY]),
        }

    # -- race arguments -------------------------------------------------
    def apply_race_spec(self, spec: str) -> RaceSelection | None:
        """Scan the Q race argument and store counts/flag globals."""
        self._store_pascal(G_RACE_ARG, spec.upper().lstrip("/"), 0x14)
        if not spec:
            self.globals[G_RACE_COUNTS + self.race - 1] += 1
            return None
        selection = parse_race_arguments(spec)
        for char in selection.invalid:
            self.warn("Invalid race character %r ignored" % char)
        for race, count in enumerate(selection.counts, start=1):
            if count:
                self.globals[G_RACE_COUNTS + race - 1] = count
        if selection.plan and self.race not in [race for race, _ in selection.plan]:
            raise RaceArgumentError(
                "race %d is not selected by %r" % (self.race, spec)
            )
        self.globals[G_AGGRESSIVE] = selection.mode(self.race)
        self.globals[G_S_FLAG] = selection.s_flag
        return selection

    def _mask_counts(self) -> None:
        for index in range(MAX_RACES):
            position = G_RACE_COUNTS + index
            self.globals[position] &= self.globals[G_ALLOWED_RACES + index]

    def race_plan(self) -> list[int]:
        """Races Q would run: selected counts minus existing TRN files.

        The startup loop clears a count of exactly 1 when
        ``PLAYER<race>.TRN`` already exists in the game directory (the turn
        was already processed).  This environment never auto-skips an
        explicitly requested race; callers can consult this method.
        """
        plan: list[int] = []
        for race in range(1, MAX_RACES + 1):
            count = self.globals[G_RACE_COUNTS + race - 1]
            if not count:
                continue
            if (
                count == 1
                and self.game_dir is not None
                and (self.game_dir / ("PLAYER%d.TRN" % race)).exists()
            ):
                continue
            plan.append(race)
        return plan

    def select_race(self, race: int) -> None:
        """Apply the allowed-race and shareware guards for *race*."""
        if not 1 <= race <= MAX_RACES:
            raise RaceArgumentError("race must be 1..11, got %r" % (race,))
        self.race = race
        self.globals[G_RACE] = race
        if self.globals[G_ALLOWED_RACES + race - 1] != 1:
            raise ScriptNotForRace(
                "The script is not for race %d" % race
            )
        if not self.registered and race not in SHAREWARE_RACES:
            raise RaceNotSupported(
                "Race %d is not supported in the shareware version of The Q"
                % race
            )

    def begin_race(self) -> None:
        """Reset the per-race VM state and load ``PLAYER<race>.QM``."""
        self.select_race(self.race)
        self.globals[0x1805:0x1807] = b"\x00\x00"  # frame base
        self.globals[0x1997] = 0  # VStack pointer
        self.globals[0x1998] = 0
        self.globals[0x1AE4] = 0
        self.globals[0x00D9:0x00DC] = b"\x00\x00\x00"
        self.globals[0x00CB] = 0
        self.load_memo()

    # -- RNG ------------------------------------------------------------
    def set_seed(self, seed: int | tuple[int, int] | str) -> None:
        """Store the 32-bit Randomize seed (``CX`` low, ``DX`` high)."""
        if seed == "time":
            now = time.localtime()
            hundredths = int((time.time() % 1) * 100)
            cx = (now.tm_hour << 8) | now.tm_min
            dx = (now.tm_sec << 8) | hundredths
            value = (dx << 16) | cx
        elif isinstance(seed, tuple):
            if len(seed) != 2:
                raise QEnvironmentError("seed tuple must be (cx, dx)")
            value = ((seed[1] & 0xFFFF) << 16) | (seed[0] & 0xFFFF)
        elif isinstance(seed, int):
            value = seed & 0xFFFFFFFF
        else:
            raise QEnvironmentError("unsupported seed %r" % (seed,))
        self.set_global_u16(G_RNG_LO, value & 0xFFFF)
        self.set_global_u16(G_RNG_HI, value >> 16)

    @property
    def seed_value(self) -> int:
        return self.global_u16(G_RNG_LO) | (self.global_u16(G_RNG_HI) << 16)

    def next_random32(self) -> int:
        """The 32-bit LCG step of ``FUN_1000_a174`` (image ``0xa174``).

        The original is deliberately obfuscated; the operations below are a
        direct 16-bit transliteration (multiplicand ``0xb002`` at image
        ``0x3eda``).  Returns the new 32-bit state.
        """
        lo = self.global_u16(G_RNG_LO)
        hi = self.global_u16(G_RNG_HI)
        # The original multiplies only the low word: 16 x 16 -> 32 bits.
        product = (lo * 0xB002) & 0xFFFFFFFF
        prod_lo = product & 0xFFFF
        prod_hi = product >> 16
        shifted = (lo << 3) & 0xFFFF
        low_byte = shifted & 0xFF
        term2 = ((((shifted >> 8) + low_byte) & 0xFF) << 8) | low_byte
        mixed = (prod_hi + term2 + hi * 5) & 0xFFFF
        new_lo = (prod_lo + 1) & 0xFFFF
        high_byte = (
            (mixed >> 8) + ((hi * 4) & 0xFF) + ((hi << 7) & 0xFF)
        ) & 0xFF
        new_hi = ((high_byte << 8) | (mixed & 0xFF)) & 0xFFFF
        if prod_lo == 0xFFFF:
            new_hi = (new_hi + 1) & 0xFFFF
        self.set_global_u16(G_RNG_LO, new_lo)
        self.set_global_u16(G_RNG_HI, new_hi)
        return new_lo | (new_hi << 16)

    def random_range(self, low: int, high: int) -> int:
        """Builtin 9: uniform ``low..high`` (16-bit span, 32-bit result)."""
        span = (high - low + 1) & 0xFFFF
        value = self.next_random32()
        offset = (value * span) >> 32
        return _s32(_s16(low) + offset)

    # -- memo -----------------------------------------------------------
    def _memo_offset(self, page: int, item: int) -> int:
        # Q's validator at image 0x333c rejects only page < 0 or
        # page > [0x354], so the declared count is an inclusive last page:
        # pages 0..memo_pages are valid (page 0 = HCONFIG, .QM pages
        # 1..memo_pages).  The 65000-byte allocation holds 65 pages, so
        # memo_pages == 0x40 still fits page 64.
        if not 0 <= page <= self.memo_pages:
            raise QEnvironmentError(
                "Reference to non-existent memo page (%d)" % page
            )
        if not 1 <= item <= MEMO_ITEMS:
            raise QEnvironmentError("memo item out of range: %d" % item)
        return page * MEMO_PAGE_BYTES + (item - 1) * 2

    def read_memo(self, page: int, item: int) -> int:
        """Read a MEMO word, sign-extended to 32 bits."""
        offset = self._memo_offset(page, item)
        return _s16(_u16(self.memo, offset))

    def write_memo(self, page: int, item: int, value: int) -> None:
        """Write a MEMO word (low 16 bits) and set the dirty flag."""
        offset = self._memo_offset(page, item)
        struct.pack_into("<H", self.memo, offset, value & 0xFFFF)
        self.globals[G_MEMO_DIRTY] = 1

    def memo_page(self, page: int) -> memoryview:
        """Return one 1000-byte MEMO page; ``0..memo_pages`` inclusive."""
        if not 0 <= page <= self.memo_pages:
            raise QEnvironmentError(
                "Reference to non-existent memo page (%d)" % page
            )
        return memoryview(self.memo)[
            page * MEMO_PAGE_BYTES:(page + 1) * MEMO_PAGE_BYTES
        ]

    @property
    def hconfig(self) -> memoryview:
        """MEMO page 0: the HCONFIG.HST bytes."""
        return memoryview(self.memo)[:HCONFIG_BYTES]

    def _player_file(self, suffix: str) -> Path:
        if self.game_dir is None:
            raise QEnvironmentError(
                "no game directory configured for %s" % suffix
            )
        return self.game_dir / ("PLAYER%d%s" % (self.race, suffix))

    def load_memo(self, path: str | Path | None = None) -> bool:
        """Load ``PLAYER<race>.QM`` into MEMO pages 1..``[0x354]``.

        Pages 1..64 are zeroed first, exactly like Q.EXE ``0x10598``.  An
        absent file leaves the pages zeroed and records a warning; an
        invalid magic also leaves them zeroed (The Q logs
        "Q Memo file is invalid. Q memory destroyed!").  Returns ``True``
        when a valid memo was loaded.
        """
        self.memo[1000:1000 + MEMO_PAGES_MAX * MEMO_PAGE_BYTES] = (
            b"\x00" * (MEMO_PAGES_MAX * MEMO_PAGE_BYTES)
        )
        if self.memo_pages == 0:
            return False
        target = Path(path) if path is not None else self._player_file(".QM")
        if not target.exists():
            self.warn("Q memo file %s not found" % target)
            return False
        raw = target.read_bytes()
        if len(raw) <= 5:
            self.warn("Q memo file %s is too short" % target)
            return False
        if raw[:4] != QM_MAGIC[:4] or raw[4] != 0:
            self.warn("Q Memo file is invalid. Q memory destroyed!")
            return False
        length = self.memo_pages * MEMO_PAGE_BYTES
        body = raw[5:5 + length]
        self.memo[1000:1000 + len(body)] = body
        return True

    def save_memo(
        self, path: str | Path | None = None, *, force: bool = False
    ) -> Path | None:
        """Write ``QMEM\\0`` + MEMO pages 1..N when MEMO is dirty.

        Returns the written path, or ``None`` when nothing was written.
        """
        if not force and not self.globals[G_MEMO_DIRTY]:
            return None
        target = Path(path) if path is not None else self._player_file(".QM")
        length = self.memo_pages * MEMO_PAGE_BYTES
        target.write_bytes(QM_MAGIC + bytes(self.memo[1000:1000 + length]))
        self.globals[G_MEMO_DIRTY] = 0
        return target

    # -- HOST data ------------------------------------------------------
    def load_host(
        self, directory: str | Path | None = None, *, allow_missing: bool = True
    ) -> H.HostData | None:
        """Read a game directory into the Q memory layout."""
        directory = Path(directory) if directory is not None else self.game_dir
        if directory is None:
            raise QEnvironmentError("no game directory given")
        self.game_dir = directory
        if not directory.is_dir():
            if not allow_missing:
                raise H.HostDataError("not a directory: %s" % directory)
            self.warn("game directory %s not found" % directory)
            return None
        data = H.HostData.load(
            directory,
            extras=("specs", "race_names", "grey", "hconfig", "nextturn"),
            allow_missing=allow_missing,
        )
        # Q.EXE always opens XYPLAN.HST, while HostData prefers the .DAT
        # alias.  Honour Q's choice when both exist.
        xy_hst = H.find_file(directory, "XYPLAN.HST")
        if xy_hst is not None:
            data.xyplan = H.RecordArray.load(
                xy_hst, H.FILE_LAYOUTS["xyplan"]
            )
            data.source_names["xyplan"] = xy_hst.name
        self._apply_host_data(data)
        return data

    def _apply_host_data(self, data: H.HostData) -> None:
        # Core record arrays: copy the bodies into the Q memory layout.
        for key, file_layout in H.FILE_LAYOUTS.items():
            array = getattr(data, key, None)
            if array is None:
                self.warn("%s not loaded" % file_layout.filename)
                self._frames[key] = _HostFrame(
                    source_name=file_layout.filename, present=False
                )
                continue
            raw = array.to_bytes()
            body = raw[
                file_layout.header_size:
                file_layout.header_size + file_layout.body_size
            ]
            self._frames[key] = _HostFrame(
                header=bytes(array.header),
                trailer=bytes(array.trailer),
                source_name=data.source_names.get(key, file_layout.filename),
                present=True,
            )
            if key == "bases":
                half = 250 * 156
                self.bases1[:] = body[:half]
                self.bases2[:] = body[half:]
            elif key == "planets":
                self.planets[:] = body
            elif key == "ships":
                self.ships[:] = body
            elif key == "mines":
                self.mines[:] = body
            elif key == "xyplan":
                self.xyplan[:] = body

        # Spec files: Q copies a fixed prefix of each file verbatim.
        for name, (attribute, size) in SPEC_ARRAYS.items():
            raw = data.specs.get(name, b"")
            if not raw:
                self.warn("%s not loaded" % name)
            buffer = getattr(self, attribute)
            buffer[:] = b"\x00" * size
            buffer[:min(size, len(raw))] = raw[:size]

        raw = data.raw_files.get(H.TRUEHULL_DAT, b"")
        self.truehull[:] = b"\x00" * TRUEHULL_BYTES
        self.truehull[:min(TRUEHULL_BYTES, len(raw))] = raw[:TRUEHULL_BYTES]

        # Race names: 330 bytes of RACE.NM at 0x199a.
        names = data.raw_files.get(H.RACE_NM, b"")[:RACE_NM_BYTES]
        self.globals[G_RACE_NAMES:G_RACE_NAMES + len(names)] = names

        # HCONFIG.HST: MEMO page 0.
        hconfig = data.raw_files.get(H.HCONFIG_HST, b"")
        self.memo[:HCONFIG_BYTES] = b"\x00" * HCONFIG_BYTES
        if len(hconfig) > HCONFIG_BYTES:
            self.warn(
                "HCONFIG.HST is %d bytes; only the first %d fit MEMO page 0"
                % (len(hconfig), HCONFIG_BYTES)
            )
        self.memo[:min(HCONFIG_BYTES, len(hconfig))] = hconfig[:HCONFIG_BYTES]

        # NEXTTURN.HST: word at offset 18 (Q zero-extends a short file).
        nextturn = data.raw_files.get(H.NEXTTURN_HST, b"")
        self.nextturn = bytearray(nextturn)
        if not nextturn:
            self.warn("NEXTTURN.HST not loaded (turn 0)")
        chunk = nextturn[0x12:0x14]
        turn = chunk[0] if chunk else 0
        if len(chunk) > 1:
            turn |= chunk[1] << 8
        self.set_global_u16(G_TURN, turn)

        # GREY.HST: 22 relation bytes at 0x71e (zero padding past EOF).
        grey = data.raw_files.get(H.GREY_HST, b"")
        self.grey = bytearray(grey)
        self._grey_present = bool(grey)
        if not grey:
            self.warn("GREY.HST not loaded (relations zero)")
        padded = bytes(self.grey).ljust(GREY_MIN_SIZE, b"\x00")
        self.globals[G_RELATIONS:G_RELATIONS + RELATION_BYTES] = (
            padded[RELATION_FILE_OFFSET:RELATION_FILE_OFFSET + RELATION_BYTES]
        )

    # -- entity access (builtins 5..12) ---------------------------------
    def _entity_slot(self, kind: int, index: int) -> tuple[bytearray, int]:
        info = ENTITY_KINDS.get(kind)
        if info is None:
            raise QEnvironmentError("unknown HOST entity kind %r" % (kind,))
        if not 1 <= index <= info.count:
            raise QEnvironmentError(
                "%s index out of range: %d" % (info.name, index)
            )
        if kind == 6 and index > info.split_at:
            return self.bases2, index - info.split_at
        if kind == 6:
            return self.bases1, index
        return getattr(self, info.array), index

    def entity_record(self, kind: int, index: int) -> bytes:
        """One raw HOST record (e.g. base 251 comes from ``bases2``)."""
        info = ENTITY_KINDS[kind]
        buffer, local = self._entity_slot(kind, index)
        start = (local - 1) * info.record_size
        return bytes(buffer[start:start + info.record_size])

    def read_entity(
        self, kind: int, index: int, field: int, sub: int = 2,
        length: int | None = None,
    ) -> int | bytes:
        """Read a HOST field exactly like the Q entity operands.

        ``index`` is 1-based, ``field`` is the raw byte offset inside the
        record.  ``sub``: 1 = string of ``length`` bytes, 2 = signed word,
        3 = signed dword, 0/4 = no data (returns 0).  Record boundaries are
        not enforced (The Q uses plain pointer arithmetic); the whole
        half-array is bounds checked instead.
        """
        info = ENTITY_KINDS.get(kind)
        if info is None:
            raise QEnvironmentError("unknown HOST entity kind %r" % (kind,))
        buffer, local = self._entity_slot(kind, index)
        if field < 0:
            raise QEnvironmentError("negative field offset %d" % field)
        offset = (local - 1) * info.record_size + field
        if sub == 1:
            count = length or 0
            self._check_span(buffer, offset, count, info)
            return bytes(buffer[offset:offset + count])
        if sub == 2:
            self._check_span(buffer, offset, 2, info)
            return struct.unpack_from("<h", buffer, offset)[0]
        if sub == 3:
            self._check_span(buffer, offset, 4, info)
            return struct.unpack_from("<i", buffer, offset)[0]
        return 0

    def write_entity(
        self, kind: int, index: int, field: int, sub: int,
        length: int | None, value,
    ) -> None:
        """Write a HOST field and set the matching HOST dirty flag."""
        info = ENTITY_KINDS.get(kind)
        if info is None:
            raise QEnvironmentError("unknown HOST entity kind %r" % (kind,))
        buffer, local = self._entity_slot(kind, index)
        if field < 0:
            raise QEnvironmentError("negative field offset %d" % field)
        offset = (local - 1) * info.record_size + field
        if sub == 1:
            count = length or 0
            self._check_span(buffer, offset, count, info)
            if isinstance(value, str):
                raw = value.encode("latin-1", errors="replace")
            elif isinstance(value, (bytes, bytearray, memoryview)):
                raw = bytes(value)
            else:
                raw = (int(value) & 0xFFFFFFFF).to_bytes(4, "little")
            buffer[offset:offset + count] = raw[:count].ljust(count, b"\x00")
        elif sub == 2:
            self._check_span(buffer, offset, 2, info)
            struct.pack_into("<h", buffer, offset, _s16(int(value)))
        elif sub == 3:
            self._check_span(buffer, offset, 4, info)
            struct.pack_into("<i", buffer, offset, _s32(int(value)))
        else:
            return  # sub 0/4: no data
        self._mark_entity_dirty(kind)

    def _check_span(
        self, buffer: bytearray, offset: int, width: int, info: EntityKind
    ) -> None:
        if offset + width > len(buffer):
            raise QEnvironmentError(
                "%s access outside the array: offset %d width %d (size %d)"
                % (info.name, offset, width, len(buffer))
            )

    def _mark_entity_dirty(self, kind: int) -> None:
        flag = {
            5: G_DIRTY_PLANETS,
            6: G_DIRTY_BASES,
            7: G_DIRTY_SHIPS,
            8: G_DIRTY_MINES,
        }.get(kind)
        if flag is not None:
            self.globals[flag] = 1

    def next_entity(self, kind: int, start: int) -> int:
        """Scan for the next non-empty base/ship/mine (Q 0x142cd/0x14342/0x1438f).

        Empty means owner word (``pNum`` at record offset 2) zero for bases
        and ships, radius word (offset 4) zero for mines.  Starts at
        ``start + 1`` and returns 501 when nothing is found.  Values outside
        ``0..500`` are clamped for safety.
        """
        if kind not in (6, 7, 8):
            raise QEnvironmentError(
                "next_entity only supports base/ship/mine, got %r" % (kind,)
            )
        info = ENTITY_KINDS[kind]
        index = max(int(start), 0) + 1
        field = 2 if kind in (6, 7) else 4
        while index <= info.count:
            buffer, local = self._entity_slot(kind, index)
            offset = (local - 1) * info.record_size + field
            if _u16(buffer, offset) != 0:
                break
            index += 1
        return index

    # -- races / relations ---------------------------------------------
    def race_name(self, race: int) -> str:
        """The 30-byte race name (builtin 21), trimmed and decoded."""
        if not 0 <= race <= MAX_RACES:
            raise QEnvironmentError("race out of range: %d" % race)
        offset = G_RACE_NAME_TABLE + race * RACE_NAME_SIZE
        raw = self.globals[offset:offset + RACE_NAME_SIZE]
        raw = raw.split(b"\x00", 1)[0].rstrip(b" ")
        return raw.decode("cp1251", errors="replace")

    def race_relation(self, race: int) -> int:
        """Builtin 24: 1 for own race/neutral/allied, 0 for a stranger."""
        if race == 0 or race == self.race:
            return 1
        word = self.global_u16(G_RELATION_WORDS + self.race * 2)
        return (word >> ((race - 1) & 31)) & 1

    def set_race_relation(
        self, race: int, flag: int, *, save: bool = True
    ) -> None:
        """Builtin 27: set one relation bit and (by default) write GREY.HST."""
        if not 1 <= race <= MAX_RACES:
            return
        offset = G_RELATION_WORDS + self.race * 2
        mask = 1 << ((race - 1) & 31)
        word = self.global_u16(offset)
        word = (word & ~mask) | ((flag & 1) << ((race - 1) & 31))
        self.set_global_u16(offset, word)
        if save:
            self.save_relations()

    def save_relations(
        self, path: str | Path | None = None, *, create: bool = False
    ) -> Path | None:
        """Write the 22-byte relation table to GREY.HST offset 0x71e."""
        target = Path(path) if path is not None else (
            self.game_dir / H.GREY_HST if self.game_dir is not None else None
        )
        if target is None:
            raise QEnvironmentError("no GREY.HST path configured")
        if target.exists() and not self.grey:
            self.grey = bytearray(target.read_bytes())
        elif not target.exists() and not create and not self._grey_present:
            self.warn("GREY.HST not present; relations kept in memory only")
            return None
        if len(self.grey) < GREY_MIN_SIZE:
            self.grey.extend(b"\x00" * (GREY_MIN_SIZE - len(self.grey)))
        self.grey[
            RELATION_FILE_OFFSET:RELATION_FILE_OFFSET + RELATION_BYTES
        ] = self.globals[G_RELATIONS:G_RELATIONS + RELATION_BYTES]
        target.write_bytes(bytes(self.grey))
        self._grey_present = True
        return target

    @property
    def relations(self) -> bytes:
        return bytes(self.globals[G_RELATIONS:G_RELATIONS + RELATION_BYTES])

    # -- HOST saving ----------------------------------------------------
    def _host_body(self, key: str) -> bytes:
        if key == "planets":
            return bytes(self.planets)
        if key == "bases":
            return bytes(self.bases1) + bytes(self.bases2)
        if key == "ships":
            return bytes(self.ships)
        if key == "mines":
            return bytes(self.mines)
        raise QEnvironmentError("unsupported HOST array %r" % (key,))

    def save_host(
        self,
        directory: str | Path | None = None,
        *,
        force: bool = False,
        keys: Iterable[str] | None = None,
    ) -> list[str]:
        """Write dirty HOST arrays back, preserving headers/trailers.

        With ``force=False`` (The Q's behaviour) only arrays whose dirty flag
        is set are written; with ``force=True`` every loaded array is written.
        An unchanged array serialises to the original file byte for byte.
        Returns the file names written.
        """
        target_dir = Path(directory) if directory is not None else self.game_dir
        if target_dir is None:
            raise QEnvironmentError("no game directory configured for saving")
        written: list[str] = []
        for key in keys if keys is not None else HOST_SAVE_KEYS:
            if key not in H.FILE_LAYOUTS:
                raise QEnvironmentError("unknown HOST array %r" % (key,))
            if not force and not self.globals[_DIRTY_OFFSET[key]]:
                continue
            frame = self._frames.get(key)
            if frame is None or not frame.present:
                continue
            file_layout = H.FILE_LAYOUTS[key]
            body = self._host_body(key)
            records = [
                file_layout.record.unpack(body, index * file_layout.record.size)
                for index in range(file_layout.count)
            ]
            array = H.RecordArray(
                layout=file_layout.record,
                records=records,
                header=frame.header,
                trailer=frame.trailer,
            )
            array.save(target_dir / frame.source_name)
            written.append(frame.source_name)
        return written


#: Dirty flag used by each saved HOST array.
_DIRTY_OFFSET = {
    "planets": G_DIRTY_PLANETS,
    "bases": G_DIRTY_BASES,
    "ships": G_DIRTY_SHIPS,
    "mines": G_DIRTY_MINES,
}

#: The game directory's Pascal string buffer (only mirrored for parity).
G_DIR_STRING = 0x86


__all__ = [
    "DEFAULT_SEED",
    "DGROUP_SIZE",
    "ENTITY_KINDS",
    "ENTITY_NAMES",
    "EntityKind",
    "G_AGGRESSIVE",
    "G_ALLOWED_RACES",
    "G_BODY_OFFSET",
    "G_MEMO_DIRTY",
    "G_MEMO_PAGES",
    "G_RACE",
    "G_RACE_ARG",
    "G_RACE_CHARS",
    "G_RACE_COUNTS",
    "G_RACE_NAMES",
    "G_REGISTERED",
    "G_RELATIONS",
    "G_RELATION_WORDS",
    "G_RNG_HI",
    "G_RNG_LO",
    "G_S_FLAG",
    "G_TURN",
    "GREY_MIN_SIZE",
    "MAX_RACES",
    "MEMO_ITEMS",
    "MEMO_PAGES_MAX",
    "MEMO_PAGE_BYTES",
    "MEMO_TOTAL_BYTES",
    "ModuleFormatError",
    "ModuleHeader",
    "QM_MAGIC",
    "QEnvironment",
    "QEnvironmentError",
    "RACE_CHARS",
    "RaceArgumentError",
    "RaceNotSupported",
    "RaceSelection",
    "RELATION_BYTES",
    "RELATION_FILE_OFFSET",
    "SHAREWARE_RACES",
    "ScriptNotForRace",
    "parse_module_header",
    "parse_race_arguments",
]
