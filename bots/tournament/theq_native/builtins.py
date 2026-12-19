"""The Q 1.52 builtin provider: VStack operations ``0x00..0x27``.

The Q script calls 40 "extended" operations through token ``0x0e``.  Their
exact semantics were reverse engineered in ``arena/analysis/THEQ-BUILTINS.md``;
this module implements all of them on top of :class:`QEnvironment` (HOST
arrays, DGROUP globals, MEMO) and :class:`qplayer.Runtime` (the value stack).

Argument order
==============
The original pops nothing itself in the dispatcher: arguments are already on
the VStack, first argument deepest, last on top.  ``argc`` is per builtin and
``call_builtin`` pops exactly that many values, returning the 32-bit result
the dispatcher would push.

Strings and ``qplayer``
=======================
In the original, strings live in the 127-byte shortstring buffer at
``DGROUP:0x6e0``, *not* on the VStack; builtins ``0x0c`` and ``0x21`` set the
``0x7e0`` flag so the dispatcher does not push anything, while ``0x0e`` and
``0x10`` read the buffer and push a (stale) dword.  :mod:`qplayer` models
strings as ordinary stack values instead, and its ``BuiltinCall`` always
pushes the returned value.  To stay compatible with that VM contract this
provider:

* returns the string *characters* (``bytes``, no length prefix) for string
  results, so a following entity store of a string field writes the text
  (the original stores from the character area, not the length byte);
* keeps the full shortstring in :attr:`TheQBuiltins.string_buffer` (and in
  ``DGROUP:0x6e0``) so ``0x0d`` and later string operations see it;
* consumes the stack values that ``qplayer`` pushed for ``0x0e``/``0x10``
  arguments even though the original reads them from the string buffer.

The observable text and the returned numbers therefore match the original;
only the internal stack bookkeeping is adapted to ``qplayer``'s model.
"""

from __future__ import annotations

import math
import struct
from bisect import bisect_right
from pathlib import Path

from . import environment as E
from . import hostdata as H
from . import qplayer as Q

#: x87 "integer indefinite" result for NaN/out-of-range conversions.
INDEF = -0x80000000

#: pi with more digits than an x87 tbyte constant.
PI = 3.14159265358979323846264338327950288

# DGROUP offsets used directly by the builtins (THEQ-BUILTINS.md section 4).
G_MSG_ADDR = 0x1AE4
G_MSG_SLOT = 0x1AE5
G_MSG_LINE = 0x1AE6
G_MSG_HEADER1 = 0x1B10
G_MSG_HEADER2 = 0x1B3A
G_MSG_HEADER3 = 0x1B64
G_MSG_BODY = 0x1B8E
G_RESULT = 0x6E0
G_TYPE_FLAG = 0x7E0
#: The 12-byte race character table: '0' at 0x241, "123456789AB" at 0x242.
G_RACE_CHAR_TABLE = 0x241
RACE_CHAR_TABLE = b"0123456789AB"

#: One message header/body slot (a 42-byte Pascal string, max 41 chars).
MSG_SLOT_SIZE = 0x2A

#: Bound used by The Q's MEMO validator (page count is inclusive).
MEMO_PAGE_BYTES = E.MEMO_PAGE_BYTES


# ---------------------------------------------------------------------------
# 32-bit primitives (mirror of the 8086/x87 operations)
# ---------------------------------------------------------------------------
def u32(value: int) -> int:
    return value & 0xFFFFFFFF


def s32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def u16(value: int) -> int:
    return value & 0xFFFF


def s16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def f32(value: float) -> float:
    """Round a Python float to IEEE-754 single (``fstp dword``)."""
    try:
        return struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return math.copysign(float("inf"), value)


def trunc_div(a: int, b: int) -> int:
    """Signed idiv: truncate toward zero."""
    quotient = abs(a) // abs(b)
    return -quotient if (a < 0) != (b < 0) else quotient


def round_x87(value: float) -> int:
    """``fistp dword`` with the default round-to-nearest-even control word."""
    if math.isnan(value) or math.isinf(value):
        return INDEF
    if value >= 2147483648.0 or value < -2147483648.0:
        return INDEF
    rounded = round(value)
    if rounded > 2147483647 or rounded < -2147483648:
        return INDEF
    return int(rounded)


def mul_low32(a: int, b: int) -> int:
    """32x32 -> low 32 bits of the product."""
    return u32(a * b)


def div_s32(a: int, b: int) -> int:
    """Signed 32-bit idiv (truncating); returns INDEF on division by zero."""
    a, b = s32(a), s32(b)
    if b == 0:
        return INDEF
    return s32(trunc_div(a, b))


def sqdist(x1: int, y1: int, x2: int, y2: int) -> int:
    """32-bit modular ``(x2-x1)^2 + (y2-y1)^2`` (helper ``0x10cde``)."""
    dx = s32(x2 - x1)
    dy = s32(y2 - y1)
    return s32(u32(dx * dx) + u32(dy * dy))


def _fdiv(a: float, b: float) -> float:
    """IEEE double division (x87 semantics: no Python exception on /0)."""
    if b == 0.0:
        if a == 0.0 or math.isnan(a):
            return math.nan
        sign = math.copysign(1.0, a) * math.copysign(1.0, b)
        return math.copysign(math.inf, sign)
    return a / b


def solve_quadratic(
    a, b, c, stale_plus: float, stale_minus: float
) -> tuple[int, float, float]:
    """Helper ``0x10d4a``: solve ``a*z^2 + b*z + c = 0`` into two f32 slots.

    Returns ``(ok, out_minus, out_plus)``; on a negative/NaN discriminant the
    output slots are left untouched (the caller's stale values).
    """
    a, b, c = float(a), float(b), float(c)
    disc = f32(b * b - 4.0 * a * c)
    if math.isnan(disc) or disc < 0.0:
        return 0, stale_minus, stale_plus
    root = f32(math.sqrt(disc))
    out_minus = f32(_fdiv(-b - root, 2.0 * a))
    out_plus = f32(_fdiv(-b + root, 2.0 * a))
    return 1, out_minus, out_plus


# ---------------------------------------------------------------------------
# MEMO adapter
# ---------------------------------------------------------------------------
class EnvMemoAdapter:
    """``qplayer.Memo`` interface backed by :class:`QEnvironment`.

    The environment validates pages against ``[0x354]`` (inclusive, page 0 is
    HCONFIG.HST) and words against 1..500, and marks the MEMO dirty on write.
    """

    def __init__(self, env: E.QEnvironment):
        self.env = env

    def read(self, page: int, item: int) -> int:
        if item < 1 or item > 500:
            # Q.EXE's memo_item_validator (0x33cc) prints an error and clamps
            # an out-of-range item to 1 instead of aborting the script.
            item = 1
        return self.env.read_memo(page, item)

    def write(self, page: int, item: int, value: int) -> None:
        if item < 1 or item > 500:
            item = 1
        self.env.write_memo(page, item, value)


# ---------------------------------------------------------------------------
# Builtin provider
# ---------------------------------------------------------------------------
class TheQBuiltins:
    """Implement The Q's 40 builtins against a :class:`QEnvironment`."""

    def __init__(
        self,
        env: E.QEnvironment,
        *,
        players_dir: str | Path | None = None,
        message_sink=None,
        clock_ticks=None,
    ):
        self.env = env
        #: Directory searched first for ``PLAYER<n>.QM`` (builtin ``0x1d``).
        self.players_dir = Path(players_dir) if players_dir is not None else None
        #: Console sink for the messages the original prints (errors etc.).
        self.message_sink = message_sink or (lambda text: None)
        #: Optional provider for builtin ``0x1f`` (BIOS timer ticks).
        self.clock_ticks = clock_ticks
        #: Last 32-bit value in ``DGROUP:0x6e0`` (the "stale" pushed result).
        self.result = 0
        #: Shortstring content of ``DGROUP:0x6e0`` (without the length byte).
        self.string_buffer = b""
        #: Message state (builtins ``0x0f/0x10/0x11``).
        self._msg_active = 0
        self._msg_headers: list[bytes] = [b"", b"", b""]
        self._msg_body: list[bytes] = []
        self._msg_current = bytearray()
        self._msg_slot = 1
        #: Nearest-entity query caches (one per kind), invalidated when the
        #: relevant bytes of the source array change (see ``_nearest``).
        self._nearest_planet_snapshot = b""
        self._nearest_planet_state = None
        self._nearest_planet_cache: dict = {}
        self._nearest_ship_snapshot = b""
        self._nearest_ship_state = None
        self._nearest_ship_cache: dict = {}
        self._nearest_mine_snapshot = b""
        self._nearest_mine_state = None
        self._nearest_mine_cache: dict = {}
        #: Cache statistics (for benchmarks/tests).
        self.nearest_cache_hits = 0
        self.nearest_cache_misses = 0

    # -- dispatch --------------------------------------------------------
    def call_builtin(self, builtin_id: int, runtime: Q.Runtime):
        """Run one builtin by id (the qplayer ``BuiltinProvider`` entry)."""
        handler = _HANDLERS.get(builtin_id)
        if handler is None:
            raise Q.UnsupportedBuiltinError(builtin_id)
        return handler(self, runtime)

    # -- stack / result helpers -----------------------------------------
    @staticmethod
    def _pop(runtime: Q.Runtime, count: int) -> list:
        if count > len(runtime.stack):
            raise Q.VStackError(
                "builtin stack underflow: need %d value(s), have %d"
                % (count, len(runtime.stack))
            )
        if count == 0:
            return []
        args = runtime.stack[-count:]
        del runtime.stack[-count:]
        return args

    @staticmethod
    def _int_arg(value) -> int:
        if isinstance(value, int):
            return value
        raise Q.VMError("builtin expected an integer argument, got %r" % (value,))

    @staticmethod
    def _text_arg(value) -> bytes:
        if isinstance(value, bytes):
            return value
        return str(s32(value)).encode("latin-1")

    def _set_result(self, value: int) -> int:
        self.result = s32(value)
        self.env.set_global_u32(G_RESULT, u32(value))
        return self.result

    def _set_string(self, raw: bytes) -> bytes:
        raw = bytes(raw)[:0x7F]
        self.string_buffer = raw
        self.env.globals[G_RESULT] = len(raw)
        self.env.globals[G_RESULT + 1:G_RESULT + 1 + len(raw)] = raw
        return raw

    def _stale(self) -> int:
        """The dispatcher's pushed value when the result buffer is unchanged."""
        return self.result

    # -- race helpers ---------------------------------------------------
    def _race_bit(self, race: int) -> int:
        """Helper ``0x1008``: 1 for neutral/own/allied, else relation bit."""
        race &= 0xFF
        env = self.env
        current = env.race
        if race == 0 or race == current:
            return 1
        offset = E.G_RELATION_WORDS + current * 2
        globals_ = env.globals
        word = globals_[offset] | globals_[offset + 1] << 8
        return (word >> ((race - 1) & 0x1F)) & 1

    def _race_name(self, race: int) -> bytes:
        if 0 <= race <= E.MAX_RACES:
            return self.env.race_name(race).encode("cp1251", errors="replace")
        return b""

    @staticmethod
    def _race_char(race: int) -> bytes:
        if 0 <= race < len(RACE_CHAR_TABLE):
            return RACE_CHAR_TABLE[race:race + 1]
        return b"?"

    # -- 0x00 call_func --------------------------------------------------
    def _call_func(self, runtime: Q.Runtime) -> int:
        (offset,) = self._pop(runtime, 1)
        value = runtime.call_function(s32(self._int_arg(offset)))
        return value if isinstance(value, (int, bytes)) else 0

    # -- 0x01..0x05 HOST accessors ---------------------------------------
    def _race_id(self, runtime: Q.Runtime) -> int:
        return self.env.globals[E.G_RACE]

    def _turn_number(self, runtime: Q.Runtime) -> int:
        return s16(self.env.global_u16(E.G_TURN))

    def _obj_x(self, runtime: Q.Runtime) -> int:
        (index,) = self._pop(runtime, 1)
        index = self._int_arg(index)
        if not 1 <= index <= 500:
            return 0
        return struct.unpack_from("<h", self.env.xyplan, (index - 1) * 6)[0]

    def _obj_y(self, runtime: Q.Runtime) -> int:
        (index,) = self._pop(runtime, 1)
        index = self._int_arg(index)
        if not 1 <= index <= 500:
            return 0
        return struct.unpack_from("<h", self.env.xyplan, (index - 1) * 6 + 2)[0]

    def _rec40(self, runtime: Q.Runtime) -> int:
        index, field = self._pop(runtime, 2)
        offset = (self._int_arg(index) - 1) * 40 + (self._int_arg(field) - 1) * 2
        if 0 <= offset <= len(self.env.truehull) - 2:
            return struct.unpack_from("<h", self.env.truehull, offset)[0]
        return 0

    # -- 0x06..0x0b arithmetic -------------------------------------------
    def _min_s32(self, runtime: Q.Runtime) -> int:
        a, b = self._pop(runtime, 2)
        return s32(a if s32(a) < s32(b) else b)

    def _max_s32(self, runtime: Q.Runtime) -> int:
        a, b = self._pop(runtime, 2)
        return s32(a if s32(b) < s32(a) else b)

    def _abs_s32(self, runtime: Q.Runtime) -> int:
        (value,) = self._pop(runtime, 1)
        value = s32(value)
        return s32(u32(-value)) if value < 0 else value

    def _random_range(self, runtime: Q.Runtime) -> int:
        low, high = self._pop(runtime, 2)
        return s32(self.env.random_range(low, high))

    def _sqrt(self, runtime: Q.Runtime) -> int:
        (value,) = self._pop(runtime, 1)
        value = s32(value)
        if value < 0:
            return INDEF
        return round_x87(math.sqrt(float(value)))

    def _sin100(self, runtime: Q.Runtime) -> int:
        (value,) = self._pop(runtime, 1)
        return round_x87(
            100.0 * math.sin(float(s32(value)) * PI / 100.0)
        )

    # -- 0x0c/0x0d strings ------------------------------------------------
    def _int_to_str(self, runtime: Q.Runtime) -> bytes:
        value, width = self._pop(runtime, 2)
        value = s32(self._int_arg(value))
        width = self._int_arg(width) & 0xFF
        text = str(value)
        if len(text) > 127:
            text = text[:127]
        # The original loops forever for width > 127 (the buffer is capped at
        # 127 chars); cap instead of hanging and document the difference.
        while len(text) < width:
            text = "0" + text
            if len(text) > 127:
                text = text[:127]
                break
        return self._set_string(text.encode("latin-1"))

    def _str_to_int(self, runtime: Q.Runtime) -> int:
        # argc = 0 in the original: it parses the shortstring at 0x6e0.
        return self._set_result(_val(self.string_buffer))

    # -- 0x0e message text file ------------------------------------------
    def _read_message_line(self, runtime: Q.Runtime) -> bytes:
        # qplayer adaptation: the original reads both names from 0x6e0/0x760.
        file_value, section_value = self._pop(runtime, 2)
        filename = self._text_arg(file_value)
        section = self._text_arg(section_value)
        return self._set_string(self._section_line(filename, section))

    def _section_line(self, filename: bytes, section: bytes) -> bytes:
        game_dir = self.env.game_dir
        name = filename.decode("latin-1", errors="replace")
        path = H.find_file(game_dir, name) if game_dir is not None else None
        if path is None:
            self.message_sink("!!! ERROR -- File %s not found" % name)
            return b"***"
        try:
            data = path.read_bytes()
        except OSError:
            self.message_sink("!!! ERROR -- File %s not found" % name)
            return b"***"
        sections: dict[bytes, list[bytes]] = {}
        current: bytes | None = None
        for line in data.splitlines():
            stripped = line.strip()
            if stripped.startswith(b"[") and stripped.endswith(b"]"):
                current = stripped[1:-1]
                sections.setdefault(current, [])
            elif stripped and not stripped.startswith(b";") and current is not None:
                sections[current].append(line.rstrip(b"\r"))
        lines = sections.get(section)
        if lines is None:  # section names are compared case-insensitively
            wanted = section.upper()
            for key, values in sections.items():
                if key.upper() == wanted:
                    lines = values
                    break
        if not lines:
            self.message_sink(
                '!!! ERROR -- Section "%s" in file %s'
                % (section.decode("latin-1", errors="replace"), name)
            )
            return b"***"
        # The original caches the parsed index in <file>.QT; reading the text
        # file directly yields the same lines without writing to the game dir.
        pick = self.env.random_range(1, len(lines))
        return lines[pick - 1]

    # -- 0x0f/0x10/0x11 host messages -------------------------------------
    def _msg_begin(self, runtime: Q.Runtime) -> int:
        (arg,) = self._pop(runtime, 1)
        arg = self._int_arg(arg) & 0xFF
        self.env.globals[G_MSG_ADDR] = arg
        if 0xF3 <= arg <= 0xFE:
            # The original does not pop on the error path; qplayer has no
            # separate string buffer, so the value was consumed above to keep
            # the VM balanced.  The error path never resumes normally.
            self.message_sink(
                "\r\n!!! ERROR -- Bad message address (%d)" % s32(arg)
            )
            self.env.globals[G_MSG_ADDR] = 0
            self._msg_active = 0
            return self._stale()
        self._msg_active = arg
        self._msg_slot = 1
        self._msg_body = []
        self._msg_current = bytearray()
        self.env.globals[G_MSG_SLOT] = 1
        self.env.globals[G_MSG_LINE] = 0
        self.env.globals[G_MSG_BODY] = 0
        header1 = (
            b"(-r" + self._race_char(arg)
            + b"000)<<< Sub Space Message >>>"
        )
        header2 = b"FROM: " + self._race_name(self.env.race)
        header3 = b"TO: " + self._race_name(arg)
        self._msg_headers = [header1, header2, header3]
        self._write_slot(G_MSG_HEADER1, header1)
        self._write_slot(G_MSG_HEADER2, header2)
        self._write_slot(G_MSG_HEADER3, header3)
        return self._stale()

    def _write_slot(self, offset: int, raw: bytes) -> None:
        count = min(len(raw), MSG_SLOT_SIZE - 1)
        self.env.globals[offset] = count
        self.env.globals[offset + 1:offset + 1 + count] = raw[:count]

    def _msg_append(self, runtime: Q.Runtime) -> int:
        # qplayer adaptation: the original reads 0x6e0 (argc = 0).
        (value,) = self._pop(runtime, 1)
        text = self._text_arg(value)
        if self._msg_active == 0:
            return self._stale()
        for char in text:
            if len(self._msg_current) >= 0x28 or char == 0x7E:
                if self._msg_slot > 0x0E:
                    return self._stale()
                self._msg_body.append(bytes(self._msg_current[:0x29]))
                self._msg_slot += 1
                self._msg_current = bytearray()
            if self._msg_slot <= 0x0F and char != 0x7E:
                self._msg_current.append(char)
        self.env.globals[G_MSG_SLOT] = self._msg_slot & 0xFF
        self.env.globals[G_MSG_LINE] = len(self._msg_current)
        return self._stale()

    def _msg_flush(self, runtime: Q.Runtime) -> int:
        if self._msg_active == 0:
            return self._stale()
        lines = (
            list(self._msg_headers)
            + [b""]
            + list(self._msg_body)
            + [bytes(self._msg_current)]
        )
        game_dir = self.env.game_dir
        if game_dir is None:
            raise E.QEnvironmentError("msg_flush without a game directory")
        mess_path = game_dir / "MESS.TMP"
        pointer_path = game_dir / "MESSPNT.TMP"
        size = mess_path.stat().st_size if mess_path.exists() else 0
        with open(mess_path, "ab") as stream:
            stream.seek(size)
            position = size + 1  # 1-based offset stored in MESSPNT
            written = 0
            for line in lines:
                encoded = bytes(
                    (byte + 0x0D) & 0xFF for byte in line + b"\r"
                )
                stream.write(encoded)
                written += len(encoded)
        raw = pointer_path.read_bytes() if pointer_path.exists() else b""
        count = struct.unpack_from("<H", raw, 0)[0] if len(raw) >= 2 else 0
        if count & 0x8000:  # a "negative" count is treated as zero
            count = 0
        new_count = (count + 1) & 0xFFFF
        mode = "r+b" if pointer_path.exists() else "w+b"
        with open(pointer_path, mode) as stream:
            stream.seek(0)
            stream.write(struct.pack("<H", new_count))
            stream.seek(2 + (new_count - 1) * 8)
            # On-disk order (verified on real MESSPNT.TMP): size, addr, offset.
            stream.write(struct.pack(
                "<HHI", written & 0xFFFF, self._msg_active & 0xFFFF,
                position & 0xFFFFFFFF,
            ))
        self._msg_active = 0
        self.env.globals[G_MSG_ADDR] = 0
        return self._stale()

    # -- 0x12..0x1a geometry ----------------------------------------------
    def _distance_x10(self, runtime: Q.Runtime) -> int:
        x1, y1, x2, y2 = self._pop(runtime, 4)
        dx = (x2 - x1) & 0xFFFFFFFF
        if dx & 0x80000000:
            dx -= 0x100000000
        dy = (y2 - y1) & 0xFFFFFFFF
        if dy & 0x80000000:
            dy -= 0x100000000
        d2 = (dx * dx + dy * dy) & 0xFFFFFFFF
        if d2 & 0x80000000:
            d2 -= 0x100000000
        if d2 < 0:
            return INDEF
        return round_x87(math.sqrt(float(d2)) * 10.0)

    @staticmethod
    def _nearest_planet_state_of(xyplan) -> tuple:
        state = []
        append = state.append
        for index in range(1, 501):
            base = (index - 1) * 6
            lo = xyplan[base] | xyplan[base + 1] << 8
            ex = lo - 0x10000 if lo & 0x8000 else lo
            lo = xyplan[base + 2] | xyplan[base + 3] << 8
            ey = lo - 0x10000 if lo & 0x8000 else lo
            append((ex, ey, index))
        return tuple(state)

    @staticmethod
    def _nearest_ship_state_of(ships) -> tuple:
        state = []
        append = state.append
        for index in range(1, 501):
            base = (index - 1) * 107
            owner = ships[base + 2] | ships[base + 3] << 8
            lo = ships[base + 13] | ships[base + 14] << 8
            xs = lo - 0x10000 if lo & 0x8000 else lo
            lo = ships[base + 15] | ships[base + 16] << 8
            ys = lo - 0x10000 if lo & 0x8000 else lo
            append((owner, xs, ys, index))
        return tuple(state)

    @staticmethod
    def _nearest_mine_state_of(mines) -> tuple:
        state = []
        append = state.append
        for index in range(1, 501):
            base = (index - 1) * 12
            lo = mines[base] | mines[base + 1] << 8
            mx = lo - 0x10000 if lo & 0x8000 else lo
            lo = mines[base + 2] | mines[base + 3] << 8
            my = lo - 0x10000 if lo & 0x8000 else lo
            owner = mines[base + 4] | mines[base + 5] << 8
            append((owner, mx, my, index))
        return tuple(state)

    @staticmethod
    def _sorted_nearest_planets(state, x: int, y: int) -> tuple:
        found = []
        append = found.append
        mask = 0xFFFFFFFF
        sign = 0x80000000
        for ex, ey, index in state:
            dx = (x - ex) & mask
            if dx & sign:
                dx -= 0x100000000
            dy = (y - ey) & mask
            if dy & sign:
                dy -= 0x100000000
            d2 = (dx * dx + dy * dy) & mask
            d = (d2 * 100) & mask
            append((d - 0x100000000 if d & sign else d, index))
        found.sort()
        return [item[0] for item in found], [item[1] for item in found]

    @staticmethod
    def _sorted_nearest_ships(state, x: int, y: int) -> tuple:
        found = []
        append = found.append
        mask = 0xFFFFFFFF
        sign = 0x80000000
        sentinel = 0x35A4E964
        for owner, xs, ys, index in state:
            if owner == 0:
                append((sentinel, index))
                continue
            dx = (x - xs) & mask
            if dx & sign:
                dx -= 0x100000000
            dy = (y - ys) & mask
            if dy & sign:
                dy -= 0x100000000
            d2 = (dx * dx + dy * dy) & mask
            d = (d2 * 100) & mask
            append((d - 0x100000000 if d & sign else d, index))
        found.sort()
        return [item[0] for item in found], [item[1] for item in found]

    @staticmethod
    def _sorted_nearest_mines(state, x: int, y: int) -> tuple:
        found = []
        append = found.append
        mask = 0xFFFFFFFF
        sign = 0x80000000
        sentinel = 0x35A4E964
        for owner, mx, my, index in state:
            if owner == 0:
                append((sentinel, index))
                continue
            dx = (x - mx) & mask
            if dx & sign:
                dx -= 0x100000000
            dy = (y - my) & mask
            if dy & sign:
                dy -= 0x100000000
            d2 = (dx * dx + dy * dy) & mask
            d = (d2 * 100) & mask
            append((d - 0x100000000 if d & sign else d, index))
        found.sort()
        return [item[0] for item in found], [item[1] for item in found]

    def _nearest(self, runtime: Q.Runtime, kind: int) -> int:
        x, y, maxdist, n = self._pop(runtime, 4)
        n = s32(n)
        if not 0 < n < 0x1F5:
            return 0
        maxdist = s32(maxdist)
        high = maxdist >> 16
        if not (high < 1 and (high < 0 or (maxdist & 0xFFFF) < 0x7531)):
            return 0
        md2 = (maxdist * maxdist) & 0xFFFFFFFF
        if md2 & 0x80000000:
            md2 -= 0x100000000
        # Normalize the query point to signed 32-bit: all arithmetic below is
        # modulo 2^32, so this is equivalent and gives stable cache keys.
        x = s32(x)
        y = s32(y)
        key = (x, y)
        if kind == 7:
            source = self.env.ships
            if source != self._nearest_ship_snapshot:
                state = self._nearest_ship_state_of(source)
                if state != self._nearest_ship_state:
                    self._nearest_ship_state = state
                    self._nearest_ship_cache.clear()
                self._nearest_ship_snapshot = bytes(source)
            cache = self._nearest_ship_cache
            entry = cache.get(key)
            if entry is None:
                if len(cache) >= 512:
                    cache.pop(next(iter(cache)))
                entry = self._sorted_nearest_ships(
                    self._nearest_ship_state, x, y
                )
                cache[key] = entry
                self.nearest_cache_misses += 1
            else:
                self.nearest_cache_hits += 1
        elif kind == 5:
            source = self.env.xyplan
            if source != self._nearest_planet_snapshot:
                state = self._nearest_planet_state_of(source)
                if state != self._nearest_planet_state:
                    self._nearest_planet_state = state
                    self._nearest_planet_cache.clear()
                self._nearest_planet_snapshot = bytes(source)
            cache = self._nearest_planet_cache
            entry = cache.get(key)
            if entry is None:
                if len(cache) >= 512:
                    cache.pop(next(iter(cache)))
                entry = self._sorted_nearest_planets(
                    self._nearest_planet_state, x, y
                )
                cache[key] = entry
                self.nearest_cache_misses += 1
            else:
                self.nearest_cache_hits += 1
        else:
            source = self.env.mines
            if source != self._nearest_mine_snapshot:
                state = self._nearest_mine_state_of(source)
                if state != self._nearest_mine_state:
                    self._nearest_mine_state = state
                    self._nearest_mine_cache.clear()
                self._nearest_mine_snapshot = bytes(source)
            cache = self._nearest_mine_cache
            entry = cache.get(key)
            if entry is None:
                if len(cache) >= 512:
                    cache.pop(next(iter(cache)))
                entry = self._sorted_nearest_mines(
                    self._nearest_mine_state, x, y
                )
                cache[key] = entry
                self.nearest_cache_misses += 1
            else:
                self.nearest_cache_hits += 1
        distances, indices = entry
        count = bisect_right(distances, md2)
        return indices[n - 1] if n <= count else 0

    def _nearest_planet(self, runtime: Q.Runtime) -> int:
        return self._nearest(runtime, 5)

    def _nearest_ship(self, runtime: Q.Runtime) -> int:
        return self._nearest(runtime, 7)

    def _nearest_mine(self, runtime: Q.Runtime) -> int:
        return self._nearest(runtime, 8)

    def _min_dist_x10(self, runtime: Q.Runtime) -> int:
        x, y = self._pop(runtime, 2)
        best = 0x895441
        for index in range(500):
            if self._race_bit(self.env.planets[index * 85]) != 0:
                continue
            base = index * 6
            ex = struct.unpack_from("<h", self.env.xyplan, base)[0]
            ey = struct.unpack_from("<h", self.env.xyplan, base + 2)[0]
            distance = sqdist(ey, ex, y, x)
            if s32(distance) < s32(best):
                best = distance
        for index in range(500):
            base = index * 107
            if self._race_bit(
                struct.unpack_from("<H", self.env.ships, base + 2)[0]
            ) != 0:
                continue
            xs = struct.unpack_from("<h", self.env.ships, base + 13)[0]
            ys = struct.unpack_from("<h", self.env.ships, base + 15)[0]
            distance = sqdist(ys, xs, y, x)
            if s32(distance) < s32(best):
                best = distance
        if s32(best) < 0:
            return INDEF
        return round_x87(math.sqrt(float(s32(best))) * 10.0)

    def _triangle(self, runtime: Q.Runtime) -> int:
        x1, y1, x2, y2, x3, y3 = self._pop(runtime, 6)
        d12 = sqdist(x1, y1, x2, y2)
        d13 = sqdist(x1, y1, x3, y3)
        d23 = sqdist(x2, y2, x3, y3)
        half = trunc_div(d23, 2)
        if d12 > d23 or d13 > d23:
            return 0
        if d12 <= half or d13 <= half:
            return 1
        return 0

    def _mine_radius(self, runtime: Q.Runtime) -> int:
        x, y = self._pop(runtime, 2)
        for index in range(500):
            base = index * 12
            owner = struct.unpack_from("<H", self.env.mines, base + 4)[0]
            if self._race_bit(owner) != 0:
                continue
            mx = s16(struct.unpack_from("<h", self.env.mines, base)[0])
            my = s16(struct.unpack_from("<h", self.env.mines, base + 2)[0])
            z = struct.unpack_from("<i", self.env.mines, base + 6)[0]
            dx = u32(x - mx)
            dy = u32(y - my)
            d2 = u32(dx * dx + dy * dy)
            if d2 <= u32(z):
                return 1
        return 0

    def _line_mines(self, runtime: Q.Runtime) -> int:
        x1, y1, x2, y2 = self._pop(runtime, 4)
        if x1 == x2 and y1 == y2:
            return 0
        vertical = x1 == x2
        # The two x87 output slots are not cleared between mines; their
        # initial contents are unknown, modelled as 0.0.
        stale_plus = 0.0
        stale_minus = 0.0
        if not vertical:
            m = f32(float(s32(y2 - y1)) / float(s32(x2 - x1)))
            b = f32(float(y1) - float(x1) * float(m))
        lo, hi = (y1, y2) if vertical else (x1, x2)
        for index in range(1, 501):
            base = (index - 1) * 12
            owner = struct.unpack_from("<H", self.env.mines, base + 4)[0]
            if self._race_bit(owner) != 0:
                continue
            mine_x = s16(struct.unpack_from("<h", self.env.mines, base)[0])
            mine_y = s16(struct.unpack_from("<h", self.env.mines, base + 2)[0])
            mine_z = struct.unpack_from("<i", self.env.mines, base + 6)[0]
            x, y, z = mine_x, mine_y, mine_z
            if vertical:
                acoef = f32(1.0)
                bcoef = f32(float(s16((-2 * y) & 0xFFFF)))
                ssum = s16((u16(x) * u16(x) + u16(y) * u16(y)) & 0xFFFF)
                zsq = s32(u32(z * z))
                ccoef = f32(float(s32(ssum - zsq)))
            else:
                t = f32(2.0 * (float(x) + float(m) * (float(b) - float(y))))
                acoef = f32(float(m) * float(m) + 1.0)
                bcoef = t
                usq = s16(u16(x) * u16(x) & 0xFFFF)
                zsq = s32(u32(z * z))
                ccoef = f32(
                    (float(usq) + (float(b) - float(t)) ** 2) - float(zsq)
                )
            ok, root_minus, root_plus = solve_quadratic(
                acoef, bcoef, ccoef, stale_plus, stale_minus
            )
            if ok:
                stale_plus, stale_minus = root_plus, root_minus
            if ok:
                if (
                    not math.isnan(root_minus)
                    and not (float(lo) > root_minus)
                    and float(hi) >= root_minus
                ):
                    return index
            candidate = root_plus if ok else stale_plus
            if (
                not math.isnan(candidate)
                and not (float(lo) > candidate)
                and float(hi) >= candidate
            ):
                return index
        return 0

    def _waypoint(self, runtime: Q.Runtime) -> int:
        args = self._pop(runtime, 9)
        n, x1, y1, x2, y2, radius10, tx, ty, maxd10 = args
        radius = div_s32(s32(radius10), 10)
        max_distance = div_s32(s32(maxd10), 10)
        n = s16(n)
        if not 0 < n <= 500:
            return 0
        x1, y1, x2, y2 = s32(x1), s32(y1), s32(x2), s32(y2)
        tx, ty = s32(tx), s32(ty)
        if y1 == y2:
            y2 = s32(y2 - 1)
        m = f32(float(s32(x1 - x2)) / float(s32(y2 - y1)))
        num = s32(
            u32(u32(x2 * x2) - u32(x1 * x1) + u32(y2 * y2) - u32(y1 * y1))
        )
        den = s32(u32(2 * s32(y2 - y1)))
        c0 = f32(_fdiv(float(num), float(den)))
        q = f32(float(m) * float(m) + 1.0)
        bb = f32(2.0 * (float(m) * (float(c0) - float(y1)) - float(x1)))
        cc = f32(
            float(s32(u32(x1 * x1)))
            + (float(c0) - float(y1)) ** 2
            - float(s32(u32(radius * radius)))
        )
        ok, root_minus, root_plus = solve_quadratic(q, bb, cc, 0.0, 0.0)
        if not ok:
            return 0
        p1 = round_x87(root_minus)
        p2 = round_x87(float(m) * float(root_minus) + float(c0))
        p3 = round_x87(root_plus)
        p4 = round_x87(float(m) * float(root_plus) + float(c0))
        d1 = sqdist(p4, p3, ty, tx)
        d2 = sqdist(p2, p1, ty, tx)
        if d2 > d1:  # signed compare, a tie keeps the minus root
            p1, p2 = p3, p4
        distance = sqdist(p2, p1, ty, tx)
        threshold = s32(u32(max_distance * max_distance))
        if distance <= threshold:
            base = (n - 1) * 107
            xs = s16(struct.unpack_from("<h", self.env.ships, base + 13)[0])
            ys = s16(struct.unpack_from("<h", self.env.ships, base + 15)[0])
            struct.pack_into("<H", self.env.ships, base + 9, u16(p1 - xs))
            struct.pack_into("<H", self.env.ships, base + 11, u16(p2 - ys))
            self.env.globals[E.G_DIRTY_SHIPS] = 1
            return 1
        return 0

    # -- 0x1b..0x27 misc ---------------------------------------------------
    def _mission_group(self, runtime: Q.Runtime) -> int:
        (mission,) = self._pop(runtime, 1)
        mission = self._int_arg(mission) & 0xFF
        if (
            0x15 <= mission <= 0x16
            or 0x19 <= mission <= 0x1D
            or 0x1F <= mission <= 0x21
            or mission in (0x24, 0x26)
            or 0x2B <= mission <= 0x2F
        ):
            return 1
        return 0

    def _memo_clear(self, runtime: Q.Runtime) -> int:
        (page,) = self._pop(runtime, 1)
        page = s32(page)
        if 0 <= page <= self.env.memo_pages:
            self.env.memo_page(page)[:] = b"\x00" * MEMO_PAGE_BYTES
            self.env.globals[E.G_MEMO_DIRTY] = 1
        return self._stale()

    def _find_player_qm(self, player: int) -> Path | None:
        name = "PLAYER%d.QM" % (player & 0xFFFF)
        for directory in (self.players_dir, self.env.game_dir):
            if directory is None:
                continue
            found = H.find_file(directory, name)
            if found is not None:
                return found
        return None

    def _memo_load(self, runtime: Q.Runtime) -> int:
        dest_page, player, source_page = self._pop(runtime, 3)
        dest_page = s32(dest_page)
        source_page = s32(source_page)
        player = s32(player)
        if not 0 <= dest_page <= self.env.memo_pages:
            return 0
        page = self.env.memo_page(dest_page)
        page[:] = b"\x00" * MEMO_PAGE_BYTES
        path = self._find_player_qm(player)
        if path is None or source_page < 1:
            return 0
        try:
            data = path.read_bytes()
        except OSError:
            return 0
        if len(data) < 5 or data[:5] != E.QM_MAGIC:
            return 0
        start = 5 + (source_page - 1) * MEMO_PAGE_BYTES
        chunk = data[start:start + MEMO_PAGE_BYTES]
        if not chunk:
            return 0
        page[:len(chunk)] = chunk
        self.env.globals[E.G_MEMO_DIRTY] = 1
        return 1

    def _stream_pos(self, runtime: Q.Runtime) -> int:
        # The module stream cursor is not exposed by qplayer; the original
        # returns the 32-bit count of bytes read.  0 is the best available
        # deterministic stand-in (not used by QPLAYER.Q).
        return 0

    def _timer_ticks(self, runtime: Q.Runtime) -> int:
        if self.clock_ticks is None:
            return 0
        return s32(
            self.clock_ticks() if callable(self.clock_ticks)
            else int(self.clock_ticks)
        )

    def _flag_dd(self, runtime: Q.Runtime) -> int:
        return 1 if self.env.globals[E.G_REGISTERED] else 0

    def _race_name_builtin(self, runtime: Q.Runtime) -> bytes:
        (race,) = self._pop(runtime, 1)
        return self._set_string(self._race_name(s32(race) & 0xFF))

    def _aggressive_flag(self, runtime: Q.Runtime) -> int:
        return self.env.globals[E.G_AGGRESSIVE]

    def _s_flag(self, runtime: Q.Runtime) -> int:
        return self.env.globals[E.G_S_FLAG]

    def _race_relation(self, runtime: Q.Runtime) -> int:
        (race,) = self._pop(runtime, 1)
        race = s32(race) & 0xFF
        env = self.env
        current = env.race
        if race == 0 or race == current:
            return 1
        offset = E.G_RELATION_WORDS + current * 2
        globals_ = env.globals
        word = globals_[offset] | globals_[offset + 1] << 8
        return (word >> ((race - 1) & 0x1F)) & 1

    def _table_235(self, runtime: Q.Runtime) -> int:
        (index,) = self._pop(runtime, 1)
        address = (0x235 + s16(self._int_arg(index))) & 0xFFFF
        if address < len(self.env.globals):
            return self.env.globals[address]
        # DGROUP is 64 KiB in the original; only the first 0x2000 bytes are
        # modelled here.  Out-of-range reads return 0.
        return 0

    def _vcr_read(self, runtime: Q.Runtime) -> int:
        record_index, memo_page = self._pop(runtime, 2)
        record_index = s32(record_index)
        memo_page = s32(memo_page)
        if not 0 <= memo_page <= self.env.memo_pages:
            return 0
        path = None
        if self.env.game_dir is not None:
            path = H.find_file(self.env.game_dir, "VCR.HST")
        data = path.read_bytes() if path is not None else b""
        if len(data) < 2:
            data += b"\x00\x00"
        count = s16(data[0] | data[1] << 8)
        if record_index > s32(count):
            return 0
        position = u32((record_index - 1) * 100 + 2)
        record = data[position:position + 100] if position < len(data) else b""
        page = self.env.memo_page(memo_page)
        page[:len(record)] = record
        self.env.globals[E.G_MEMO_DIRTY] = 1
        return 1

    def _set_relation(self, runtime: Q.Runtime) -> int:
        race, flag = self._pop(runtime, 2)
        race = s32(race)
        if not 1 <= race <= E.MAX_RACES:
            return self._stale()
        self.env.set_race_relation(race, s32(flag), save=True)
        return s32(self.env.global_u16(E.G_RELATION_WORDS + self.env.race * 2))


# ---------------------------------------------------------------------------
# Turbo Pascal ``Val`` (helper 0x162d:0x4017), used by builtin 0x0d
# ---------------------------------------------------------------------------
def _val(pstr: bytes) -> int:
    """Parse a Pascal shortstring exactly like Turbo Pascal's ``Val``."""
    index, length = 0, len(pstr)
    while index < length and pstr[index] == 0x20:
        index += 1
    negative = False
    if index < length and pstr[index] in (0x2B, 0x2D):
        negative = pstr[index] == 0x2D
        index += 1
        if index >= length:
            return 0
    if index < length and pstr[index] == 0x24:  # '$' hex
        index += 1
        start, value = index, 0
        while index < length:
            char = pstr[index]
            if 0x30 <= char <= 0x39:
                digit = char - 0x30
            elif 0x61 <= char <= 0x66:
                digit = char - 0x61 + 10
            elif 0x41 <= char <= 0x46:
                digit = char - 0x41 + 10
            else:
                break
            for _ in range(4):
                if value & 0x80000000:
                    return 0
                value = u32(value << 1)
            value = u32(value | digit)
            index += 1
        if index == start or index != length:
            return 0
        return s32(u32(-value)) if negative else s32(value)
    start, value = index, 0
    while index < length and 0x30 <= pstr[index] <= 0x39:
        if (u32(value) >> 24) & 0xF0:
            return 0
        value = u32(value * 10 + (pstr[index] - 0x30))
        index += 1
    if index == start or index != length:
        return 0
    if negative:
        value = u32(-value)
        return 0 if not ((u32(value) >> 16) & 0x8000) else s32(value)
    return 0 if (u32(value) >> 16) & 0x8000 else s32(value)


#: builtin id -> unbound handler ``(provider, runtime)``.
_HANDLERS = {
    0x00: TheQBuiltins._call_func,
    0x01: TheQBuiltins._race_id,
    0x02: TheQBuiltins._turn_number,
    0x03: TheQBuiltins._obj_x,
    0x04: TheQBuiltins._obj_y,
    0x05: TheQBuiltins._rec40,
    0x06: TheQBuiltins._min_s32,
    0x07: TheQBuiltins._max_s32,
    0x08: TheQBuiltins._abs_s32,
    0x09: TheQBuiltins._random_range,
    0x0A: TheQBuiltins._sqrt,
    0x0B: TheQBuiltins._sin100,
    0x0C: TheQBuiltins._int_to_str,
    0x0D: TheQBuiltins._str_to_int,
    0x0E: TheQBuiltins._read_message_line,
    0x0F: TheQBuiltins._msg_begin,
    0x10: TheQBuiltins._msg_append,
    0x11: TheQBuiltins._msg_flush,
    0x12: TheQBuiltins._distance_x10,
    0x13: TheQBuiltins._nearest_planet,
    0x14: TheQBuiltins._nearest_ship,
    0x15: TheQBuiltins._nearest_mine,
    0x16: TheQBuiltins._min_dist_x10,
    0x17: TheQBuiltins._triangle,
    0x18: TheQBuiltins._mine_radius,
    0x19: TheQBuiltins._line_mines,
    0x1A: TheQBuiltins._waypoint,
    0x1B: TheQBuiltins._mission_group,
    0x1C: TheQBuiltins._memo_clear,
    0x1D: TheQBuiltins._memo_load,
    0x1E: TheQBuiltins._stream_pos,
    0x1F: TheQBuiltins._timer_ticks,
    0x20: TheQBuiltins._flag_dd,
    0x21: TheQBuiltins._race_name_builtin,
    0x22: TheQBuiltins._aggressive_flag,
    0x23: TheQBuiltins._s_flag,
    0x24: TheQBuiltins._race_relation,
    0x25: TheQBuiltins._table_235,
    0x26: TheQBuiltins._vcr_read,
    0x27: TheQBuiltins._set_relation,
}


def dispatch_builtin(
    provider: TheQBuiltins, builtin_id: int, runtime: Q.Runtime
):
    """Dispatch one builtin call outside of the provider instance."""
    handler = _HANDLERS.get(builtin_id)
    if handler is None:
        raise Q.UnsupportedBuiltinError(builtin_id)
    return handler(provider, runtime)


__all__ = [
    "EnvMemoAdapter",
    "INDEF",
    "TheQBuiltins",
    "dispatch_builtin",
    "div_s32",
    "f32",
    "mul_low32",
    "round_x87",
    "s16",
    "s32",
    "solve_quadratic",
    "sqdist",
    "trunc_div",
    "u16",
    "u32",
]
