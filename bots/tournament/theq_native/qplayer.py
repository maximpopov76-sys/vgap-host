"""Parser and native interpreter core for The Q 1.52 script modules.

The module format
=================

``QPLAYER.Q`` is a 0x21-byte header (``QSCR`` magic, 5 version bytes, a
length-prefixed title, 11 reserved bytes and the MEMO page count) followed by a
record stream.  The stream is *not* a flat bytecode: it mixes statements,
postfix expressions and inline data, and control flow is expressed with
relative jumps.  This module reproduces the grammar implemented by Q.EXE
1.52 (image offsets in ``Q.EXE`` are quoted in the comments below).

Two interpreters cooperate in Q.EXE:

* the statement interpreter at ``0x1000:0x4461`` reads one record-type byte
  and dispatches it (jumps, frame pushes, variable helpers, messages, ...);
* the expression VM at ``0x1000:0x3b59`` evaluates a postfix token stream up
  to a ``0x00`` terminator, and the record executor at ``0x1000:0x3943``
  consumes the command byte that follows an expression (variable store,
  MEMO store, HOST entity field store).

The parser below follows every branch (and every ``call_func`` target), so a
whole module is decoded without desync.  The interpreter executes the decoded
instruction graph with an explicit program counter, which keeps the original
``goto``/loop structure intact.

Usage::

    python3 -m bots.tournament.theq_native.qplayer QPLAYER.Q --summary
    python3 -m bots.tournament.theq_native.qplayer QPLAYER.Q --listing 0x78
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Protocol, Sequence

# ---------------------------------------------------------------------------
# Constants recovered from Q.EXE 1.52 / QPLAYER.Q
# ---------------------------------------------------------------------------

MODULE_MAGIC = b"QSCR"
HEADER_SIZE = 0x21
DEFAULT_ENTRY = HEADER_SIZE
VERSION_SIZE = 5
KNOWN_VERSION = bytes([0x19, 0x72, 0x9E, 0xD5, 0xEC])
TITLE_RESERVED = 11  # bytes 0x15..0x1f, all 0x01 in QPLAYER.Q 1.52

#: MEMO storage: ``[DGROUP:0x354]`` pages of 500 words (1000 bytes).
MEMO_ITEMS = 500
MEMO_PAGE_BYTES = 1000

#: Variable table ``DGROUP:0x861``; frame base ``DGROUP:0x1805``.
MAX_FRAME_BASE = 1000
VARIABLE_SLOTS = MAX_FRAME_BASE + 1

#: Value stack ``DGROUP:0x1803`` with a byte stack pointer ``DGROUP:0x1997``.
MAX_STACK = 255

#: HOST entity arrays addressed by tokens/commands 5..0xc.  Record sizes are
#: taken from the far pointers and ``imul`` constants in Q.EXE.
ENTITY_INFO: dict[int, tuple[str, int, int]] = {
    5: ("planet", 500, 85),
    6: ("base", 500, 156),
    7: ("ship", 500, 107),
    8: ("mine", 500, 12),
    9: ("hullspec", 105, 60),
    10: ("engspec", 9, 66),
    11: ("beamspec", 10, 36),
    12: ("torpspec", 10, 38),
}

ENTITY_NAMES = {k: v[0] for k, v in ENTITY_INFO.items()}

#: Names inferred from the Q.EXE builtin handlers (DGROUP:0x250 table).
BUILTIN_NAMES: dict[int, str] = {
    0x00: "call_func",
    0x01: "race_id",
    0x02: "turn_number",
    0x03: "obj_x",
    0x04: "obj_y",
    0x07: "max32",
    0x08: "abs32",
    0x09: "random_range",
    0x0C: "shortstr4",
    0x10: "strfrag_10",
    0x11: "strfrag_11",
    0x12: "distance_x10",
    0x1B: "mission_group",
    0x1C: "memo_read",
    0x1E: "stream_pos",
    0x1F: "timer_ticks",
    0x20: "flag_dd",
    0x21: "strfrag_21",
    0x22: "global_1ce",
    0x23: "global_1cf",
    0x24: "race_relation",
}

#: Token names (expression VM).
TOKEN_NAMES: dict[int, str] = {
    0x00: "end",
    0x01: "str",
    0x02: "int16",
    0x03: "int32",
    0x04: "load",
    0x05: "planet_field",
    0x06: "base_field",
    0x07: "ship_field",
    0x08: "mine_field",
    0x09: "hull_field",
    0x0A: "engine_field",
    0x0B: "beam_field",
    0x0C: "torp_field",
    0x0D: "memo",
    0x0E: "ext",
    0x0F: "add",
    0x10: "sub",
    0x11: "mul",
    0x12: "div",
    0x13: "div_round",
    0x14: "eq",
    0x15: "ne",
    0x16: "lt",
    0x17: "gt",
    0x18: "le",
    0x19: "ge",
    0x1A: "and",
    0x1B: "or",
}

#: Statement record types handled by Q.EXE 0x4461.
RECORD_NAMES: dict[int, str] = {
    0x00: "eof",
    0x02: "message",
    0x03: "jump",
    0x04: "frame_push",
    0x05: "frame_pop",
    0x06: "value_command",
    0x07: "if",
    0x09: "if9",
    0x0A: "frame_push_a",
    0x0B: "frame_push_b",
    0x0C: "frame_push_c",
    0x0D: "frame_push_d",
    0x0E: "frame_push_e",
    0x0F: "var_inc",
    0x10: "var_next_base",
    0x11: "var_next_ship",
    0x12: "var_next_mine",
    0x13: "var_dec",
    0x16: "bind_args",
    0x18: "discard",
    0x19: "return",
    0x1F: "string_def",
    0x20: "number_def",
}

FRAME_PUSH_RECORDS = frozenset({0x04, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E})
VAR_NEXT_RECORDS = {0x10: 6, 0x11: 7, 0x12: 8}  # record -> entity kind


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class QPlayerError(Exception):
    """Base class for all native Q errors."""


class ModuleFormatError(QPlayerError):
    """The module bytes do not follow the Q 1.52 record grammar."""

    def __init__(self, message: str, offset: int | None = None):
        self.offset = offset
        if offset is not None:
            message = "%s at 0x%x" % (message, offset)
        super().__init__(message)


class VMError(QPlayerError):
    """A runtime error raised by the native interpreter."""


class VStackError(VMError):
    """Value-stack underflow/overflow (original: ``VStack underflow``)."""


class UnsupportedBuiltinError(VMError):
    """A builtin was called but no provider implements it."""

    def __init__(self, builtin_id: int):
        self.builtin_id = builtin_id
        name = BUILTIN_NAMES.get(builtin_id, "builtin %d" % builtin_id)
        super().__init__(
            "builtin 0x%02x (%s) is not implemented by the configured provider"
            % (builtin_id, name)
        )


class HostAccessError(VMError):
    """A HOST entity access was attempted without a HOST accessor."""


# ---------------------------------------------------------------------------
# 32-bit helpers (the original VM uses 16-bit word pairs = signed longint)
# ---------------------------------------------------------------------------


def wrap32(value: int) -> int:
    """Wrap an integer to a signed 32-bit value (the VM's longint domain)."""
    return ((int(value) + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def word16(value: int) -> int:
    return int(value) & 0xFFFF


def sign_extend16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Expr:
    """One postfix expression, terminated by 0x00.

    ``ops`` are applied in order to the value stack.  A well-formed expression
    leaves exactly one value above the entry depth (checked by the runtime).
    """

    offset: int
    end: int
    ops: tuple["ExprOp", ...]


class ExprOp:
    """Base class for postfix expression operations."""


@dataclass(frozen=True)
class PushInt(ExprOp):
    value: int


@dataclass(frozen=True)
class PushStr(ExprOp):
    value: bytes


@dataclass(frozen=True)
class LoadVar(ExprOp):
    index: int


@dataclass(frozen=True)
class EntityRead(ExprOp):
    kind: int
    index: "EntityIndex"
    field: int
    sub: "Subscript"
    length: int | None


@dataclass(frozen=True)
class MemoRead(ExprOp):
    page: Expr
    item: Expr


@dataclass(frozen=True)
class BuiltinCall(ExprOp):
    builtin_id: int


@dataclass(frozen=True)
class FunctionCall(ExprOp):
    function_offset: int


@dataclass(frozen=True)
class BinaryOp(ExprOp):
    opcode: int


# Operand forms shared by entity reads and stores.


class EntityIndex:
    """Index operand of an entity access (Q.EXE 0x362f)."""


@dataclass(frozen=True)
class LiteralIndex(EntityIndex):
    value: int


@dataclass(frozen=True)
class ExpressionIndex(EntityIndex):
    expr: Expr


@dataclass(frozen=True)
class IndirectIndex(EntityIndex):
    """Index taken from a variable slot (``index == 0`` form)."""

    variable: int


class Subscript:
    """Field sub-operand; Q.EXE 0x362f treats 0xff as an indirect field."""


@dataclass(frozen=True)
class LiteralSub(Subscript):
    value: int


@dataclass(frozen=True)
class IndirectSub(Subscript):
    delta: Expr
    final: int


# ---------------------------------------------------------------------------
# Statements and commands
# ---------------------------------------------------------------------------


class Stmt:
    """Base class for a statement record."""


@dataclass(frozen=True)
class EofStmt(Stmt):
    pass


@dataclass(frozen=True)
class MessageStmt(Stmt):
    parts: tuple[Expr, ...]


@dataclass(frozen=True)
class JumpStmt(Stmt):
    target: int


@dataclass(frozen=True)
class IfStmt(Stmt):
    record: int
    cond: Expr
    target: int


@dataclass(frozen=True)
class FramePushStmt(Stmt):
    record: int


@dataclass(frozen=True)
class FramePopStmt(Stmt):
    count: int


@dataclass(frozen=True)
class ValueCommandStmt(Stmt):
    value: Expr
    command: "Command"


@dataclass(frozen=True)
class VarIncStmt(Stmt):
    variable: int


@dataclass(frozen=True)
class VarDecStmt(Stmt):
    variable: int


@dataclass(frozen=True)
class VarNextStmt(Stmt):
    record: int
    variable: int


@dataclass(frozen=True)
class BindArgsStmt(Stmt):
    count: int


@dataclass(frozen=True)
class DiscardStmt(Stmt):
    expr: Expr


@dataclass(frozen=True)
class ReturnStmt(Stmt):
    expr: Expr


@dataclass(frozen=True)
class StringDefStmt(Stmt):
    value: bytes


@dataclass(frozen=True)
class NumberDefStmt(Stmt):
    value: int


class Command:
    """Payload of a record-6 command (the byte after the expression)."""


@dataclass(frozen=True)
class VarStore(Command):
    variable: int


@dataclass(frozen=True)
class MemoStore(Command):
    page: Expr
    item: Expr


@dataclass(frozen=True)
class EntityStore(Command):
    kind: int
    index: EntityIndex
    field: int
    sub: Subscript
    length: int | None


@dataclass(frozen=True)
class AuxStore(Command):
    """Command 3: operand shape like an entity store, destination unresolved."""

    kind: int
    index: EntityIndex
    field: int
    sub: Subscript
    length: int | None


# ---------------------------------------------------------------------------
# Instructions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Instruction:
    """One decoded statement record occupying ``[offset, end)``."""

    offset: int
    end: int
    record: int
    stmt: Stmt

    @property
    def length(self) -> int:
        return self.end - self.offset


@dataclass(frozen=True)
class FunctionRange:
    entry: int
    start: int
    end: int
    instructions: int


@dataclass(frozen=True)
class ParseReport:
    ok: bool
    entry: int
    bytes_total: int
    bytes_covered: int
    gaps: tuple[tuple[int, int], ...]
    instructions: int
    functions: int
    records: dict[int, int]
    commands: dict[int, int]
    max_end: int

    def format(self) -> str:
        lines = [
            "parse: %s" % ("ok" if self.ok else "FAILED"),
            "entry 0x%x, instructions %d, functions %d" % (
                self.entry, self.instructions, self.functions),
            "bytes covered %d/%d (%.2f%%), max end 0x%x" % (
                self.bytes_covered, self.bytes_total,
                100.0 * self.bytes_covered / self.bytes_total
                if self.bytes_total else 100.0,
                self.max_end),
        ]
        if self.gaps:
            lines.append("gaps: %s" % ", ".join(
                "0x%x..0x%x" % g for g in self.gaps))
        lines.append("records: %s" % ", ".join(
            "0x%02x=%d" % kv for kv in sorted(self.records.items())))
        lines.append("commands: %s" % ", ".join(
            "0x%02x=%d" % kv for kv in sorted(self.commands.items())))
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Header / module
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModuleHeader:
    magic: bytes
    version: bytes
    title: str
    reserved: bytes
    memo_pages: int

    @property
    def size(self) -> int:
        return HEADER_SIZE


def parse_header(data: bytes) -> ModuleHeader:
    if len(data) < HEADER_SIZE:
        raise ModuleFormatError(
            "module is shorter than the 0x21-byte header (%d bytes)" % len(data))
    magic = data[:4]
    if magic != MODULE_MAGIC:
        raise ModuleFormatError("bad module magic %r (expected %r)" % (
            magic, MODULE_MAGIC), 0)
    version = data[4:4 + VERSION_SIZE]
    if version[0] != KNOWN_VERSION[0]:
        # Q.EXE prints "Incompatible Q-module version [5]" when byte 0x04 is
        # changed; bytes 0x05..0x08 do not affect that check.
        raise ModuleFormatError(
            "incompatible Q-module version %s" % version.hex(), 4)
    title_len = data[9]
    if 10 + title_len > HEADER_SIZE:
        raise ModuleFormatError(
            "title length %d overruns the header" % title_len, 9)
    title = data[10:10 + title_len].decode("latin-1")
    reserved = data[0x15:0x20]
    memo_pages = data[0x20]
    if memo_pages == 0:
        raise ModuleFormatError("illegal number of MEMO pages: 0", 0x20)
    if memo_pages == 0xFF:
        # Q.EXE prints "Illegal number of MEMO pages: 255" for this value.
        raise ModuleFormatError("illegal number of MEMO pages: 255", 0x20)
    return ModuleHeader(magic, version, title, reserved, memo_pages)


@dataclass
class QPlayerModule:
    """A loaded Q script module plus its decoded program."""

    data: bytes
    header: ModuleHeader
    program: "Program | None" = None

    @classmethod
    def from_bytes(cls, data: bytes, *, parse: bool = True,
                   entry: int = DEFAULT_ENTRY) -> "QPlayerModule":
        header = parse_header(data)
        module = cls(data=data, header=header)
        if parse:
            module.program = ModuleParser(data, entry=entry).parse()
        return module

    @classmethod
    def load(cls, path: str | Path, *, parse: bool = True,
             entry: int = DEFAULT_ENTRY) -> "QPlayerModule":
        return cls.from_bytes(Path(path).read_bytes(), parse=parse, entry=entry)

    @property
    def memo_pages(self) -> int:
        return self.header.memo_pages

    @property
    def title(self) -> str:
        return self.header.title

    def require_program(self) -> "Program":
        if self.program is None:
            self.program = ModuleParser(self.data).parse()
        return self.program


# ---------------------------------------------------------------------------
# Program
# ---------------------------------------------------------------------------


@dataclass
class Program:
    """Decoded instruction graph of a whole module."""

    data: bytes
    header: ModuleHeader
    entry: int
    instructions: dict[int, Instruction] = field(default_factory=dict)
    function_entries: frozenset[int] = frozenset()

    @property
    def end(self) -> int:
        return len(self.data)

    def instruction_at(self, offset: int) -> Instruction:
        try:
            return self.instructions[offset]
        except KeyError:
            raise ModuleFormatError("no instruction at offset", offset) from None

    def successors(self, inst: Instruction) -> tuple[int, ...]:
        stmt = inst.stmt
        if isinstance(stmt, (EofStmt, ReturnStmt)):
            return ()
        if isinstance(stmt, JumpStmt):
            return (stmt.target,)
        if isinstance(stmt, IfStmt):
            return (inst.end, stmt.target)
        return (inst.end,)

    def call_targets(self, inst: Instruction) -> tuple[int, ...]:
        out = []

        def walk(expr: Expr) -> None:
            for op in expr.ops:
                if isinstance(op, FunctionCall):
                    out.append(op.function_offset)
                elif isinstance(op, EntityRead):
                    walk_index(op.index)
                    if isinstance(op.sub, IndirectSub):
                        walk(op.sub.delta)
                elif isinstance(op, MemoRead):
                    walk(op.page)
                    walk(op.item)
                elif isinstance(op, BuiltinCall):
                    pass

        def walk_index(index: EntityIndex) -> None:
            if isinstance(index, ExpressionIndex):
                walk(index.expr)

        stmt = inst.stmt
        if isinstance(stmt, MessageStmt):
            for part in stmt.parts:
                walk(part)
        elif isinstance(stmt, ValueCommandStmt):
            walk(stmt.value)
            cmd = stmt.command
            if isinstance(cmd, MemoStore):
                walk(cmd.page)
                walk(cmd.item)
            elif isinstance(cmd, (EntityStore, AuxStore)):
                walk_index(cmd.index)
                if isinstance(cmd.sub, IndirectSub):
                    walk(cmd.sub.delta)
        elif isinstance(stmt, (DiscardStmt, ReturnStmt)):
            walk(stmt.expr)
        elif isinstance(stmt, IfStmt):
            walk(stmt.cond)
        return tuple(out)

    def reachable(self) -> set[int]:
        """Instruction offsets reachable from the entry or a called function."""
        reachable: set[int] = set()
        work = [self.entry]
        while work:
            off = work.pop()
            if off in reachable or off not in self.instructions:
                continue
            reachable.add(off)
            inst = self.instructions[off]
            work.extend(self.successors(inst))
            work.extend(self.call_targets(inst))
        return reachable

    def function_ranges(self) -> dict[int, FunctionRange]:
        out: dict[int, FunctionRange] = {}
        for entry in sorted(self.function_entries):
            seen: set[int] = set()
            work = [entry]
            offsets: list[int] = []
            ends: list[int] = []
            while work:
                off = work.pop()
                if off in seen or off not in self.instructions:
                    continue
                seen.add(off)
                inst = self.instructions[off]
                offsets.append(off)
                ends.append(inst.end)
                work.extend(self.successors(inst))
            if offsets:
                out[entry] = FunctionRange(entry, min(offsets), max(ends),
                                           len(offsets))
        return out

    def report(self) -> ParseReport:
        spans = sorted((i.offset, i.end) for i in self.instructions.values())
        merged: list[list[int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        gaps: list[tuple[int, int]] = []
        prev = self.entry
        for start, end in merged:
            if start > prev:
                gaps.append((prev, start))
            prev = max(prev, end)
        if prev < len(self.data):
            gaps.append((prev, len(self.data)))
        covered = sum(end - start for start, end in merged)
        records = Counter(i.record for i in self.instructions.values())
        commands: Counter[int] = Counter()
        for inst in self.instructions.values():
            if isinstance(inst.stmt, ValueCommandStmt):
                cmd = inst.stmt.command
                if isinstance(cmd, VarStore):
                    commands[4] += 1
                elif isinstance(cmd, MemoStore):
                    commands[0x0D] += 1
                elif isinstance(cmd, EntityStore):
                    commands[cmd.kind] += 1
                elif isinstance(cmd, AuxStore):
                    commands[cmd.kind] += 1
        return ParseReport(
            ok=not gaps and bool(self.instructions),
            entry=self.entry,
            bytes_total=len(self.data) - self.entry,
            bytes_covered=covered,
            gaps=tuple(gaps),
            instructions=len(self.instructions),
            functions=len(self.function_entries),
            records=dict(records),
            commands=dict(commands),
            max_end=max((i.end for i in self.instructions.values()), default=self.entry),
        )


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _u16(data: bytes, p: int) -> int:
    return int.from_bytes(data[p:p + 2], "little")


def _i16(data: bytes, p: int) -> int:
    return int.from_bytes(data[p:p + 2], "little", signed=True)


def _u32(data: bytes, p: int) -> int:
    return int.from_bytes(data[p:p + 4], "little")


def _i32(data: bytes, p: int) -> int:
    return int.from_bytes(data[p:p + 4], "little", signed=True)


class ModuleParser:
    """Decode a module body into a complete instruction graph.

    The parser starts at ``entry`` and follows every branch.  Positions after
    an unconditional jump or a return are parsed as separate dead-code blocks
    as well, so the whole body is classified; reachability is a separate
    query on :class:`Program`.
    """

    def __init__(self, data: bytes, entry: int = DEFAULT_ENTRY):
        self.data = data
        self.entry = entry
        self.instructions: dict[int, Instruction] = {}
        self.functions: set[int] = set()
        self._work: list[int] = []

    # -- driver ---------------------------------------------------------

    def parse(self) -> Program:
        if not (self.entry < len(self.data)):
            raise ModuleFormatError("entry point outside the module", self.entry)
        self._queue(self.entry)
        while self._work:
            start = self._work.pop()
            if start in self.instructions:
                continue
            self._parse_block(start)
        header = parse_header(self.data)
        return Program(
            data=self.data,
            header=header,
            entry=self.entry,
            instructions=self.instructions,
            function_entries=frozenset(self.functions),
        )

    def _queue(self, offset: int) -> None:
        if self.entry <= offset < len(self.data):
            self._work.append(offset)

    def _parse_block(self, pos: int) -> None:
        while pos not in self.instructions and pos < len(self.data):
            inst = self._parse_instruction(pos)
            self.instructions[pos] = inst
            stmt = inst.stmt
            if isinstance(stmt, IfStmt):
                self._queue(stmt.target)
                pos = inst.end
                continue
            if isinstance(stmt, JumpStmt):
                self._queue(stmt.target)
                self._queue(inst.end)  # dead fall-through, classified as code
                break
            if isinstance(stmt, (ReturnStmt, EofStmt)):
                self._queue(inst.end)
                break
            pos = inst.end

    # -- records --------------------------------------------------------

    def _parse_instruction(self, pos: int) -> Instruction:
        data = self.data
        if pos >= len(data):
            raise ModuleFormatError("truncated record", pos)
        rec = data[pos]
        if rec == 0x00:
            return Instruction(pos, pos + 1, rec, EofStmt())
        if rec == 0x02:
            parts = []
            p = pos + 1
            while True:
                expr, p = self._parse_expr(p)
                if not expr.ops:
                    break
                parts.append(expr)
            return Instruction(pos, p, rec, MessageStmt(tuple(parts)))
        if rec == 0x03:
            if pos + 5 > len(data):
                raise ModuleFormatError("truncated jump", pos)
            value = _i32(data, pos + 1)
            end = pos + 5
            return Instruction(pos, end, rec, JumpStmt(end + value))
        if rec in FRAME_PUSH_RECORDS:
            return Instruction(pos, pos + 1, rec, FramePushStmt(rec))
        if rec == 0x05:
            if pos + 3 > len(data):
                raise ModuleFormatError("truncated frame pop", pos)
            return Instruction(pos, pos + 3, rec, FramePopStmt(_u16(data, pos + 1)))
        if rec == 0x06:
            value, p = self._parse_expr(pos + 1)
            if p >= len(data):
                raise ModuleFormatError("truncated value command", pos)
            cmd_byte = data[p]
            command, p = self._parse_command(p + 1, cmd_byte)
            return Instruction(pos, p, rec, ValueCommandStmt(value, command))
        if rec in (0x07, 0x09):
            cond, p = self._parse_expr(pos + 1)
            if p + 5 > len(data):
                raise ModuleFormatError("truncated conditional", pos)
            if data[p] != 0x03:
                raise ModuleFormatError(
                    "conditional at 0x%x is not followed by a jump record "
                    "(got 0x%02x)" % (pos, data[p]), p)
            value = _i32(data, p + 1)
            end = p + 5
            return Instruction(pos, end, rec, IfStmt(rec, cond, end + value))
        if rec == 0x0F:
            self._need(pos, 3)
            return Instruction(pos, pos + 3, rec, VarIncStmt(_u16(data, pos + 1)))
        if rec in VAR_NEXT_RECORDS:
            self._need(pos, 3)
            return Instruction(pos, pos + 3, rec,
                               VarNextStmt(rec, _u16(data, pos + 1)))
        if rec == 0x13:
            self._need(pos, 3)
            return Instruction(pos, pos + 3, rec, VarDecStmt(_u16(data, pos + 1)))
        if rec == 0x16:
            self._need(pos, 2)
            return Instruction(pos, pos + 2, rec, BindArgsStmt(data[pos + 1]))
        if rec == 0x18:
            expr, p = self._parse_expr(pos + 1)
            return Instruction(pos, p, rec, DiscardStmt(expr))
        if rec == 0x19:
            expr, p = self._parse_expr(pos + 1)
            return Instruction(pos, p, rec, ReturnStmt(expr))
        if rec == 0x1F:
            self._need(pos, 2)
            length = data[pos + 1]
            self._need(pos, 2 + length)
            return Instruction(pos, pos + 2 + length, rec,
                               StringDefStmt(data[pos + 2:pos + 2 + length]))
        if rec == 0x20:
            self._need(pos, 3)
            return Instruction(pos, pos + 3, rec, NumberDefStmt(_u16(data, pos + 1)))
        raise ModuleFormatError("unknown record type 0x%02x" % rec, pos)

    def _need(self, pos: int, length: int) -> None:
        if pos + length > len(self.data):
            raise ModuleFormatError("truncated record", pos)

    # -- record-6 commands ---------------------------------------------

    def _parse_command(self, p: int, cmd: int) -> tuple[Command, int]:
        if cmd == 0x04:
            self._need(p, 2)
            return VarStore(_u16(self.data, p)), p + 2
        if cmd == 0x0D:
            page, p = self._parse_expr(p)
            item, p = self._parse_expr(p)
            return MemoStore(page, item), p
        index, field, sub, length, p = self._parse_entity_operands(p)
        if 0x05 <= cmd <= 0x0C:
            return EntityStore(cmd, index, field, sub, length), p
        return AuxStore(cmd, index, field, sub, length), p

    def _parse_entity_operands(
            self, p: int) -> tuple[EntityIndex, int, Subscript, int | None, int]:
        data = self.data
        self._need(p, 2)
        raw = _u16(data, p)
        p += 2
        if raw == 0xFFFF:
            expr, p = self._parse_expr(p)
            index: EntityIndex = ExpressionIndex(expr)
        elif raw == 0:
            self._need(p, 2)
            index = IndirectIndex(_u16(data, p))
            p += 2
        else:
            index = LiteralIndex(raw)
        self._need(p, 2)
        fld = data[p]
        sub = data[p + 1]
        p += 2
        effective = sub
        sub_node: Subscript
        if sub == 0xFF:
            delta, p = self._parse_expr(p)
            self._need(p, 1)
            effective = data[p]
            p += 1
            sub_node = IndirectSub(delta, effective)
        else:
            sub_node = LiteralSub(sub)
        length = None
        if effective == 1:
            self._need(p, 1)
            length = data[p]
            p += 1
        return index, fld, sub_node, length, p

    # -- expression VM --------------------------------------------------

    def _parse_expr(self, p: int, depth: int = 0) -> tuple[Expr, int]:
        if depth > 60:
            raise ModuleFormatError("expression nesting too deep", p)
        data = self.data
        start = p
        ops: list[ExprOp] = []
        while True:
            if p >= len(data):
                raise ModuleFormatError("truncated expression", start)
            tok = data[p]
            p += 1
            if tok == 0x00:
                return Expr(start, p, tuple(ops)), p
            if tok == 0x01:
                if p >= len(data):
                    raise ModuleFormatError("truncated string", p)
                length = data[p]
                if p + 1 + length > len(data):
                    raise ModuleFormatError("truncated string", p)
                ops.append(PushStr(data[p + 1:p + 1 + length]))
                p += 1 + length
            elif tok == 0x02:
                self._need(p, 2)
                ops.append(PushInt(_i16(data, p)))
                p += 2
            elif tok == 0x03:
                self._need(p, 4)
                ops.append(PushInt(_i32(data, p)))
                p += 4
            elif tok == 0x04:
                self._need(p, 2)
                ops.append(LoadVar(_u16(data, p)))
                p += 2
            elif 0x05 <= tok <= 0x0C:
                index, fld, sub, length, p = self._parse_entity_operands(p)
                ops.append(EntityRead(tok, index, fld, sub, length))
            elif tok == 0x0D:
                page, p = self._parse_expr(p, depth + 1)
                item, p = self._parse_expr(p, depth + 1)
                ops.append(MemoRead(page, item))
            elif tok == 0x0E:
                self._need(p, 1)
                sub = data[p]
                p += 1
                if sub == 0x00:
                    self._need(p, 4)
                    fid = _u32(data, p)
                    p += 4
                    ops.append(FunctionCall(fid))
                    self.functions.add(fid)
                    self._queue(fid)
                else:
                    ops.append(BuiltinCall(sub))
            elif 0x0F <= tok <= 0x1B:
                ops.append(BinaryOp(tok))
            else:
                raise ModuleFormatError(
                    "unknown expression token 0x%02x" % tok, p - 1)


# ---------------------------------------------------------------------------
# MEMO storage
# ---------------------------------------------------------------------------


class Memo:
    """MEMO work memory: ``pages`` x 500 16-bit words.

    Address model (Q.EXE 0x38db): ``page*1000 + (item-1)*2``.  Page bounds are
    ``0 <= page < page_count`` and item bounds ``1 <= item <= 500``
    (validators 0x333c / 0x33cc).
    """

    QM_MAGIC = b"QMEM\x00"

    def __init__(self, pages: int = 50):
        if not 1 <= pages <= 0xFE:
            raise ValueError("memo page count out of range: %r" % (pages,))
        self.pages = pages
        self.words: list[list[int]] = [[0] * MEMO_ITEMS for _ in range(pages)]

    def _check(self, page: int, item: int) -> None:
        if not 0 <= page < self.pages:
            raise VMError("Reference to non-existent memo page (%d)" % page)
        if not 1 <= item <= MEMO_ITEMS:
            raise VMError("memo item out of range: %d" % item)

    def read(self, page: int, item: int) -> int:
        self._check(page, item)
        return sign_extend16(self.words[page][item - 1])

    def write(self, page: int, item: int, value: int) -> None:
        self._check(page, item)
        self.words[page][item - 1] = word16(value)

    def to_bytes(self) -> bytes:
        return bytes(b for page in self.words for w in page
                     for b in (w & 0xFF, (w >> 8) & 0xFF))

    def to_qm(self) -> bytes:
        return self.QM_MAGIC + self.to_bytes()

    @classmethod
    def from_qm(cls, data: bytes, pages: int | None = None) -> "Memo":
        if data[:5] != cls.QM_MAGIC:
            raise ValueError("not a Q MEMO file")
        body = data[5:]
        count = pages if pages is not None else len(body) // MEMO_PAGE_BYTES
        memo = cls(count)
        for page in range(count):
            base = page * MEMO_PAGE_BYTES
            for item in range(MEMO_ITEMS):
                off = base + item * 2
                memo.words[page][item] = int.from_bytes(
                    body[off:off + 2], "little")
        return memo


# ---------------------------------------------------------------------------
# Extension points: HOST data and builtins
# ---------------------------------------------------------------------------


class HostAccess(Protocol):
    """Interface to the HOST entity arrays used by the script.

    Entity kinds are 5..12 (planet, base, ship, mine, hullspec, engspec,
    beamspec, torpspec).  Indices are 1-based; fields are byte offsets inside
    the record.  ``sub`` mirrors the module operand: 2 = word, 3 = dword,
    1 = string of ``length`` bytes, 0 = no data.
    """

    def read_entity(self, kind: int, index: int, field: int, sub: int,
                    length: int | None) -> int | bytes:
        ...

    def write_entity(self, kind: int, index: int, field: int, sub: int,
                     length: int | None, value: int | bytes) -> None:
        ...

    def next_entity(self, kind: int, start: int) -> int:
        ...


class NullHost:
    """Default HOST accessor: every access raises a precise error."""

    def read_entity(self, kind: int, index: int, field: int, sub: int,
                    length: int | None) -> int | bytes:
        raise HostAccessError(
            "no HOST accessor configured for %s read (index=%d field=%d "
            "sub=%d length=%r)" % (
                ENTITY_NAMES.get(kind, "entity %d" % kind), index, field, sub,
                length))

    def write_entity(self, kind: int, index: int, field: int, sub: int,
                     length: int | None, value: int | bytes) -> None:
        raise HostAccessError(
            "no HOST accessor configured for %s write (index=%d field=%d "
            "sub=%d length=%r value=%r)" % (
                ENTITY_NAMES.get(kind, "entity %d" % kind), index, field, sub,
                length, value))

    def next_entity(self, kind: int, start: int) -> int:
        raise HostAccessError(
            "no HOST accessor configured for %s scan from %d" % (
                ENTITY_NAMES.get(kind, "entity %d" % kind), start))


class BuiltinProvider(Protocol):
    """Interface for the extended operations (``0e <id>`` in expressions)."""

    def call_builtin(self, builtin_id: int, runtime: "Runtime") -> int | bytes:
        ...


class StubBuiltins:
    """Default builtin provider: raises for every builtin."""

    def call_builtin(self, builtin_id: int, runtime: "Runtime") -> int | bytes:
        raise UnsupportedBuiltinError(builtin_id)


# ---------------------------------------------------------------------------
# Runtime / interpreter
# ---------------------------------------------------------------------------

Value = int | bytes


def _as_int(value: Value) -> int:
    if isinstance(value, int):
        return value
    raise VMError("expected an integer value, got string %r" % (value,))


def _truthy(value: Value) -> bool:
    if isinstance(value, int):
        return value != 0
    return len(value) > 0


def _format_value(value: Value) -> str:
    if isinstance(value, int):
        return str(value)
    return value.decode("latin-1")


class Runtime:
    """Native execution core for one decoded module.

    The class mirrors the Q.EXE VM state: the 1001-slot variable table
    (``DGROUP:0x861``), the frame base (``DGROUP:0x1805``), the 32-bit value
    stack (``DGROUP:0x1803``/``0x1997``) and MEMO storage (``DGROUP:0x82``).
    HOST arrays and builtins are delegated to pluggable providers.
    """

    def __init__(
        self,
        *,
        memo: Memo | None = None,
        host: HostAccess | None = None,
        builtins: BuiltinProvider | None = None,
        message_sink: Callable[[str], None] | None = None,
        max_steps: int = 10_000_000,
        max_call_depth: int = 512,
    ):
        self.memo = memo if memo is not None else Memo()
        self.host = host if host is not None else NullHost()
        self.builtins = builtins if builtins is not None else StubBuiltins()
        self.messages: list[str] = []
        self.message_sink = message_sink if message_sink is not None else self.messages.append
        self.max_steps = max_steps
        self.max_call_depth = max_call_depth

        self.variables: list[int] = [0] * VARIABLE_SLOTS
        self.frame_base = 0
        self.stack: list[Value] = []
        self.last_string = b""      # DGROUP:0x1d0 buffer (record 0x1f)
        self.last_number = 0       # DGROUP:0x1998 (record 0x20)

        self._program: Program | None = None
        self._steps = 0
        self._call_depth = 0

    # -- variable table -------------------------------------------------

    def resolve_variable(self, index: int) -> int:
        """Q.EXE 0x3296: locals are negative indices below the frame base.

        The operand is a *signed* 16-bit word (the original uses ``jge``/
        ``jle``): negative values are rebased to ``index + frame_base + 1``.
        The resolved slot must satisfy ``0 < slot <= frame_base`` - slot 0 is
        rejected by the original as well.
        """
        slot = sign_extend16(index)
        if slot < 0:
            slot += self.frame_base + 1
        if slot <= 0 or slot > self.frame_base:
            raise VMError("Reference to non-existent variable (%d)" % slot)
        return slot

    def get_variable(self, index: int) -> int:
        return self.variables[self.resolve_variable(index)]

    def set_variable(self, index: int, value: int) -> None:
        self.variables[self.resolve_variable(index)] = wrap32(value)

    # -- value stack ----------------------------------------------------

    def push(self, value: Value) -> None:
        if len(self.stack) >= MAX_STACK:
            raise VStackError("VStack overflow")
        self.stack.append(value)

    def pop(self) -> Value:
        if not self.stack:
            raise VStackError("VStack underflow")
        return self.stack.pop()

    # -- public execution ----------------------------------------------

    def run(self, program: Program, entry: int | None = None) -> Value | None:
        """Execute a statement block; returns the block's return value."""
        self._program = program
        self._steps = 0
        return self._execute(program, program.entry if entry is None else entry)

    def call_function(self, offset: int) -> Value:
        """Execute a script function (``ext 0x00 call_func``)."""
        program = self._program
        if program is None:
            raise VMError("call_function outside of a run")
        if offset not in program.instructions:
            raise VMError("Missing function at module offset 0x%x" % offset)
        if self._call_depth >= self.max_call_depth:
            raise VMError("script call depth exceeded at 0x%x" % offset)
        saved_base = self.frame_base
        self._call_depth += 1
        try:
            value = self._execute(program, offset)
        finally:
            self.frame_base = saved_base
            self._call_depth -= 1
        return 0 if value is None else value

    # -- statement loop -------------------------------------------------

    def _execute(self, program: Program, entry: int) -> Value | None:
        pc = entry
        while True:
            self._steps += 1
            if self._steps > self.max_steps:
                raise VMError("step limit exceeded at 0x%x" % pc)
            if pc >= len(program.data):
                return None  # implicit EOF: the module window is zero-filled
            inst = program.instructions.get(pc)
            if inst is None:
                raise VMError("no instruction at 0x%x" % pc)
            stmt = inst.stmt
            if isinstance(stmt, EofStmt):
                return None
            if isinstance(stmt, ReturnStmt):
                return self.eval_expr(stmt.expr)
            if isinstance(stmt, JumpStmt):
                pc = stmt.target
                continue
            if isinstance(stmt, IfStmt):
                cond = self.eval_expr(stmt.cond)
                pc = inst.end if _truthy(cond) else stmt.target
                continue
            if isinstance(stmt, FramePushStmt):
                self.frame_base += 1
                if self.frame_base > MAX_FRAME_BASE:
                    raise VMError("Variable space exhausted")
                self.variables[self.frame_base] = 0
            elif isinstance(stmt, FramePopStmt):
                self.frame_base -= stmt.count
                if self.frame_base < 0:
                    raise VMError("frame underflow")
            elif isinstance(stmt, BindArgsStmt):
                self._bind_args(stmt.count)
            elif isinstance(stmt, ValueCommandStmt):
                self._execute_command(stmt)
            elif isinstance(stmt, VarIncStmt):
                slot = self.resolve_variable(stmt.variable)
                self.variables[slot] = wrap32(self.variables[slot] + 1)
            elif isinstance(stmt, VarDecStmt):
                slot = self.resolve_variable(stmt.variable)
                self.variables[slot] = wrap32(self.variables[slot] - 1)
            elif isinstance(stmt, VarNextStmt):
                slot = self.resolve_variable(stmt.variable)
                kind = VAR_NEXT_RECORDS[stmt.record]
                self.variables[slot] = self.host.next_entity(
                    kind, self.variables[slot])
            elif isinstance(stmt, DiscardStmt):
                self.eval_expr(stmt.expr)
            elif isinstance(stmt, MessageStmt):
                text = "".join(_format_value(self.eval_expr(p))
                               for p in stmt.parts)
                self.message_sink(text)
            elif isinstance(stmt, StringDefStmt):
                self.last_string = stmt.value
            elif isinstance(stmt, NumberDefStmt):
                self.last_number = stmt.value
            else:  # pragma: no cover - exhaustive by construction
                raise VMError("unhandled statement %r" % (stmt,))
            pc = inst.end

    def _bind_args(self, count: int) -> None:
        if count > len(self.stack):
            raise VStackError("VStack underflow")
        if count:
            args = self.stack[-count:]
            del self.stack[-count:]
        else:
            args = []
        for value in args:
            self.frame_base += 1
            if self.frame_base > MAX_FRAME_BASE:
                raise VMError("Variable space exhausted")
            self.variables[self.frame_base] = _as_int(value)

    # -- record-6 commands ---------------------------------------------

    def _execute_command(self, stmt: ValueCommandStmt) -> None:
        value = self.eval_expr(stmt.value)
        command = stmt.command
        if isinstance(command, VarStore):
            slot = self.resolve_variable(command.variable)
            self.variables[slot] = wrap32(_as_int(value))
        elif isinstance(command, MemoStore):
            page = _as_int(self.eval_expr(command.page))
            item = _as_int(self.eval_expr(command.item))
            self.memo.write(page, item, _as_int(value))
        elif isinstance(command, EntityStore):
            self._store_entity(command.kind, command.index, command.field,
                               command.sub, command.length, value)
        elif isinstance(command, AuxStore):
            index = self._entity_index(command.index)
            fld, sub = self._field_and_sub(command.field, command.sub)
            raise VMError(
                "record command 3 is not executed by the native VM "
                "(index=%d field=%d sub=%d length=%r at 0x%x)" % (
                    index, fld, sub, command.length, stmt_value_offset(stmt)))
        else:  # pragma: no cover
            raise VMError("unhandled command %r" % (command,))

    def _store_entity(self, kind: int, index_node: EntityIndex, field: int,
                      sub_node: Subscript, length: int | None,
                      value: Value) -> None:
        index = self._entity_index(index_node)
        fld, sub = self._field_and_sub(field, sub_node)
        self.host.write_entity(kind, index, fld, sub, length, value)

    def _entity_index(self, index: EntityIndex) -> int:
        if isinstance(index, LiteralIndex):
            return index.value
        if isinstance(index, ExpressionIndex):
            return _as_int(self.eval_expr(index.expr))
        if isinstance(index, IndirectIndex):
            return word16(self.variables[self.resolve_variable(index.variable)])
        raise VMError("unknown entity index %r" % (index,))

    def _field_and_sub(self, field: int, sub: Subscript) -> tuple[int, int]:
        if isinstance(sub, LiteralSub):
            return field, sub.value
        delta = _as_int(self.eval_expr(sub.delta))
        return (field + delta) & 0xFF, sub.final

    # -- expressions ----------------------------------------------------

    def eval_expr(self, expr: Expr) -> Value:
        entry = len(self.stack)
        for op in expr.ops:
            self._eval_op(op)
        if len(self.stack) != entry + 1:
            raise VStackError(
                "expression at 0x%x left %d values above the entry depth, "
                "expected 1" % (expr.offset, len(self.stack) - entry))
        return self.stack.pop()

    def _eval_op(self, op: ExprOp) -> None:
        if isinstance(op, PushInt):
            self.push(wrap32(op.value))
        elif isinstance(op, PushStr):
            self.push(op.value)
        elif isinstance(op, LoadVar):
            self.push(self.variables[self.resolve_variable(op.index)])
        elif isinstance(op, BinaryOp):
            right = self.pop()
            left = self.pop()
            self.push(self._binary(op.opcode, left, right))
        elif isinstance(op, MemoRead):
            page = _as_int(self.eval_expr(op.page))
            item = _as_int(self.eval_expr(op.item))
            self.push(self.memo.read(page, item))
        elif isinstance(op, EntityRead):
            index = self._entity_index(op.index)
            fld, sub = self._field_and_sub(op.field, op.sub)
            self.push(self.host.read_entity(op.kind, index, fld, sub,
                                            op.length))
        elif isinstance(op, BuiltinCall):
            self.push(self.builtins.call_builtin(op.builtin_id, self))
        elif isinstance(op, FunctionCall):
            self.push(self.call_function(op.function_offset))
        else:  # pragma: no cover
            raise VMError("unhandled expression op %r" % (op,))

    def _binary(self, opcode: int, left: Value, right: Value) -> Value:
        if opcode == 0x0F:  # add: string concatenation for string operands
            if isinstance(left, bytes) or isinstance(right, bytes):
                return _format_value(left).encode("latin-1") + \
                    _format_value(right).encode("latin-1")
            return wrap32(_as_int(left) + _as_int(right))
        if opcode in (0x14, 0x15):  # eq / ne
            if isinstance(left, bytes) or isinstance(right, bytes):
                equal = self._string_prefix_equal(left, right)
            else:
                equal = _as_int(left) == _as_int(right)
            return int(equal if opcode == 0x14 else not equal)
        if opcode in (0x16, 0x17, 0x18, 0x19):
            if isinstance(left, bytes) or isinstance(right, bytes):
                a = len(_format_value(left))
                b = len(_format_value(right))
            else:
                a = _as_int(left)
                b = _as_int(right)
            result = {
                0x16: a < b,
                0x17: a > b,
                0x18: a <= b,
                0x19: a >= b,
            }[opcode]
            return int(result)
        if opcode == 0x1A:  # and: logical
            return int(_truthy(left) and _truthy(right))
        if opcode == 0x1B:  # or: logical
            return int(_truthy(left) or _truthy(right))
        a = _as_int(left)
        b = _as_int(right)
        if opcode == 0x10:
            return wrap32(a - b)
        if opcode == 0x11:
            return wrap32(a * b)
        if opcode in (0x12, 0x13):
            if b == 0:
                raise VMError("division by zero")
            quotient, remainder = divmod(abs(a), abs(b))
            if opcode == 0x13 and 2 * remainder >= abs(b):
                # 8087-emulated division rounds to nearest, half away from
                # zero - measured over 657 runtime operand pairs.
                quotient += 1
            if (a < 0) != (b < 0):
                quotient = -quotient
            return wrap32(quotient)
        raise VMError("unknown binary opcode 0x%02x" % opcode)

    @staticmethod
    def _string_prefix_equal(left: Value, right: Value) -> bool:
        """Q.EXE 0x3ab6 compares the common prefix only."""
        a = _format_value(left).encode("latin-1")
        b = _format_value(right).encode("latin-1")
        n = min(len(a), len(b))
        return a[:n] == b[:n]


def stmt_value_offset(stmt: ValueCommandStmt) -> int:
    return stmt.value.offset


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------


def decode_module(data: bytes, entry: int = DEFAULT_ENTRY) -> Program:
    """Parse a raw module image into a :class:`Program`."""
    return ModuleParser(data, entry=entry).parse()


def load_module(path: str | Path) -> QPlayerModule:
    return QPlayerModule.load(path)


def iter_instructions(program: Program) -> Iterator[Instruction]:
    for offset in sorted(program.instructions):
        yield program.instructions[offset]


def expression_to_text(expr: Expr) -> str:
    """Render an expression in a compact, human-readable form."""
    parts = []
    for op in expr.ops:
        if isinstance(op, PushInt):
            parts.append(str(op.value))
        elif isinstance(op, PushStr):
            parts.append(repr(op.value.decode("latin-1")))
        elif isinstance(op, LoadVar):
            parts.append("var%d" % op.index)
        elif isinstance(op, BinaryOp):
            parts.append(TOKEN_NAMES.get(op.opcode, "op%02x" % op.opcode))
        elif isinstance(op, BuiltinCall):
            parts.append("builtin%d(%s)" % (
                op.builtin_id, BUILTIN_NAMES.get(op.builtin_id, "?")))
        elif isinstance(op, FunctionCall):
            parts.append("call(0x%x)" % op.function_offset)
        elif isinstance(op, MemoRead):
            parts.append("memo[%s][%s]" % (expression_to_text(op.page),
                                          expression_to_text(op.item)))
        elif isinstance(op, EntityRead):
            parts.append("%s[%s].%d.%s" % (
                ENTITY_NAMES.get(op.kind, "e%d" % op.kind),
                _index_to_text(op.index), op.field, _sub_to_text(op.sub)))
        else:  # pragma: no cover
            parts.append(repr(op))
    return " ".join(parts)


def _index_to_text(index: EntityIndex) -> str:
    if isinstance(index, LiteralIndex):
        return str(index.value)
    if isinstance(index, ExpressionIndex):
        return "(%s)" % expression_to_text(index.expr)
    return "var[%d]" % index.variable


def _sub_to_text(sub: Subscript) -> str:
    if isinstance(sub, LiteralSub):
        return str(sub.value)
    return "(%s)+%d" % (expression_to_text(sub.delta), sub.final)


def instruction_to_text(inst: Instruction) -> str:
    stmt = inst.stmt
    if isinstance(stmt, EofStmt):
        body = "eof"
    elif isinstance(stmt, MessageStmt):
        body = "message " + ", ".join(expression_to_text(p) for p in stmt.parts)
    elif isinstance(stmt, JumpStmt):
        body = "goto 0x%x" % stmt.target
    elif isinstance(stmt, IfStmt):
        body = "if %s then fallthrough else goto 0x%x" % (
            expression_to_text(stmt.cond), stmt.target)
    elif isinstance(stmt, FramePushStmt):
        body = "frame_push (record 0x%02x)" % stmt.record
    elif isinstance(stmt, FramePopStmt):
        body = "frame_pop %d" % stmt.count
    elif isinstance(stmt, ValueCommandStmt):
        cmd = stmt.command
        if isinstance(cmd, VarStore):
            ctext = "store var%d" % cmd.variable
        elif isinstance(cmd, MemoStore):
            ctext = "store memo[%s][%s]" % (
                expression_to_text(cmd.page), expression_to_text(cmd.item))
        elif isinstance(cmd, EntityStore):
            ctext = "store %s[%s].%d.%s len=%r" % (
                ENTITY_NAMES.get(cmd.kind, "e%d" % cmd.kind),
                _index_to_text(cmd.index), cmd.field, _sub_to_text(cmd.sub),
                cmd.length)
        else:
            ctext = "store aux%d[%s].%d.%s len=%r" % (
                cmd.kind, _index_to_text(cmd.index), cmd.field,
                _sub_to_text(cmd.sub), cmd.length)
        body = "value %s -> %s" % (expression_to_text(stmt.value), ctext)
    elif isinstance(stmt, VarIncStmt):
        body = "inc var%d" % stmt.variable
    elif isinstance(stmt, VarDecStmt):
        body = "dec var%d" % stmt.variable
    elif isinstance(stmt, VarNextStmt):
        body = "next %s from var%d" % (
            ENTITY_NAMES.get(VAR_NEXT_RECORDS[stmt.record], "?"),
            stmt.variable)
    elif isinstance(stmt, BindArgsStmt):
        body = "bind %d args" % stmt.count
    elif isinstance(stmt, DiscardStmt):
        body = "discard %s" % expression_to_text(stmt.expr)
    elif isinstance(stmt, ReturnStmt):
        body = "return %s" % expression_to_text(stmt.expr)
    elif isinstance(stmt, StringDefStmt):
        body = "string_def %r" % stmt.value
    elif isinstance(stmt, NumberDefStmt):
        body = "number_def %d" % stmt.value
    else:  # pragma: no cover
        body = repr(stmt)
    return "%06x  %-3d %-4s %s" % (
        inst.offset, inst.length,
        RECORD_NAMES.get(inst.record, "0x%02x" % inst.record), body)


#: The original module used for the reference parse, when present.  Tests and
#: the CLI never require it.
REFERENCE_MODULE = "/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q"


def summary(program: Program) -> dict:
    report = program.report()
    ranges = program.function_ranges()
    reachable = program.reachable()
    return {
        "entry": program.entry,
        "size": len(program.data),
        "memo_pages": program.header.memo_pages,
        "title": program.header.title,
        "instructions": len(program.instructions),
        "functions": len(program.function_entries),
        "reachable_instructions": len(reachable),
        "bytes_covered": report.bytes_covered,
        "bytes_total": report.bytes_total,
        "gaps": [list(g) for g in report.gaps],
        "records": {("%02x" % k): v for k, v in sorted(report.records.items())},
        "commands": {("%02x" % k): v for k, v in sorted(report.commands.items())},
        "function_ranges": {
            "0x%x" % e: [r.start, r.end, r.instructions]
            for e, r in sorted(ranges.items())
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Parse a The Q 1.52 script module with the native grammar")
    ap.add_argument("module", help="path to a .Q module")
    ap.add_argument("--summary", action="store_true",
                    help="print the parse summary as JSON")
    ap.add_argument("--report", action="store_true",
                    help="print the human-readable parse report")
    ap.add_argument("--listing", default=None, metavar="START[:COUNT]",
                    help="list instructions from a hex offset")
    ap.add_argument("--entry", default=None, help="entry offset (hex), default 0x21")
    args = ap.parse_args(argv)

    entry = int(args.entry, 16) if args.entry else DEFAULT_ENTRY
    module = QPlayerModule.load(args.module, entry=entry)
    program = module.require_program()
    if args.summary:
        print(json.dumps(summary(program), indent=2, default=list))
    if args.report or not (args.summary or args.listing):
        print(program.report().format())
    if args.listing:
        start_s, _, count_s = args.listing.partition(":")
        start = int(start_s, 16)
        count = int(count_s) if count_s else 40
        shown = 0
        for inst in iter_instructions(program):
            if inst.offset < start:
                continue
            if shown >= count:
                break
            print(instruction_to_text(inst))
            shown += 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
