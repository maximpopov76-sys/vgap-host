#!/usr/bin/env python3
"""Token-level disassembler for The Q script modules (``*.Q``).

Two modes
=========

Static (default) - linear decode of the module body using the token table
recovered from Q.EXE 1.52 (see arena/analysis/DOS-RE-THEQ.md)::

    python3 qmodule_disasm.py /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q

The module body is a typed expression stream, not a flat bytecode: token 0x00
ends an expression and the enclosing record parser then consumes raw fields,
so a linear decode is only valid until the first such boundary.  The decoder
stops at the first opcode it cannot classify and reports the offset.

Trace mode - annotate the module with the token sequence actually dispatched by
Q.EXE during a run.  Produce the trace with ``run_q_trace.py`` (its token hook)
and feed it here::

    python3 qmodule_disasm.py QPLAYER.Q --trace tokens.tsv

Each dispatch entry is printed with its operand span (when the stream position
is monotonic) and decoded operands/strings.  This mode is accurate even where
the static grammar is unknown, and is the recommended way to inspect a phase.

The token table is version specific (The Q 1.52 / Q.EXE image base 0x1000).
"""

from __future__ import annotations

import argparse
import sys

# Token table recovered from the Q.EXE 1.52 token interpreter at
# 0x1000:0x3b59..0x41de.  ``fmt`` is the operand encoding:
#   ''      no operands
#   'b'     one byte
#   'w'     one little-endian word
#   'd'     one little-endian dword
#   's'     length-prefixed string (1-byte length)
#   'wb'    word + byte
#   'bwb'   byte + word + byte (observed for 0x05)
# Confidence: c=confirmed from handler, i=inferred from handler, u=unknown.
OPCODES = {
    0x00: ("end", "", "c", "terminates an expression / returns to the record parser"),
    0x01: ("str", "s", "c", "push string literal (len + chars)"),
    0x02: ("int16", "w", "c", "push signed 16-bit immediate (sign-extended to 32)"),
    0x03: ("int32", "d", "c", "push 32-bit immediate"),
    0x04: ("load", "w", "c", "load value by index from the variable table"),
    0x05: ("planet_field", "r6", "i", "entity accessor: planets, 500 x 85 (PDATA)"),
    0x06: ("base_field", "w", "i", "entity accessor: bases, 500 x 156"),
    0x07: ("ship_field", "w", "i", "entity accessor: ships, 500 x 107 (SHIP)"),
    0x08: ("mine_field", "", "u", "entity accessor: mines, 500 x 12"),
    0x09: ("hull_field", "w", "i", "entity accessor: hull specs, 105 x 60"),
    0x0A: ("engine_field", "", "u", "entity accessor: engine specs, 9 x 66"),
    0x0B: ("beam_field", "", "u", "entity accessor: beam specs, 10 x 36"),
    0x0C: ("torp_field", "", "u", "entity accessor: torp specs, 10 x 38"),
    0x0D: ("op0d", "", "c", "no operand; touches variable index"),
    0x0E: ("ext", "b", "c", "extended op: builtin id selects a far routine from the table at DGROUP:0x250"),
    0x0F: ("add", "", "c", "32-bit add"),
    0x10: ("sub", "", "c", "32-bit subtract"),
    0x11: ("mul", "", "i", "calls runtime helper 0x162d:0x3a20"),
    0x12: ("div", "", "i", "calls runtime helper 0x162d:0x3a5d"),
    0x13: ("op13", "", "u", "uses 8087-emulation interrupts"),
    0x14: ("eq", "", "i", "32-bit compare"),
    0x15: ("ne", "", "i", "32-bit compare"),
    0x16: ("cmp16", "", "i", "compare (string path when [0x7e0]==1)"),
    0x17: ("gt", "", "i", "greater-than (32-bit)"),
    0x18: ("le", "", "i", "less-or-equal (32-bit)"),
    0x19: ("lt", "", "i", "less-than (32-bit)"),
    0x1A: ("and", "", "i", "bitwise"),
    0x1B: ("or", "", "i", "bitwise"),
    0x21: ("special", "", "u", "handled inside the ext-op path"),
}

# Extended opcode table of Q.EXE 1.52 (DGROUP:0x250, 40 entries) - offsets in
# segment 0x1000.  Filled from the running process; kept for readable listings.
EXT_TABLE = {
    0x00: 0x0FA5, 0x01: 0x1059, 0x02: 0x1073, 0x03: 0x108A, 0x04: 0x10C2,
    0x05: 0x10FA, 0x06: 0x1141, 0x07: 0x11B6, 0x08: 0x122B, 0x09: 0x125F,
    0x0A: 0x12B9, 0x0B: 0x12F7, 0x0C: 0x133E, 0x0D: 0x13B6, 0x0E: 0x14B9,
    0x0F: 0x1A8F, 0x10: 0x1C3D, 0x11: 0x1CFE, 0x12: 0x1ED6, 0x13: 0x21F6,
    0x14: 0x2207, 0x15: 0x2218, 0x16: 0x222D, 0x17: 0x23A4, 0x18: 0x252C,
    0x19: 0x25F9, 0x1A: 0x2925, 0x1B: 0x2CF4, 0x1C: 0x2D50, 0x1D: 0x2D9E,
    0x1E: 0x2F20, 0x1F: 0x2F3A, 0x20: 0x2F60, 0x21: 0x2F89, 0x22: 0x2FE7,
    0x23: 0x3001, 0x24: 0x301B, 0x25: 0x3048, 0x26: 0x307D, 0x27: 0x319F,
}


# Names inferred in phase 4 from the builtin handlers (Q.EXE 1.52).  Only the
# entries marked here are reasonably confirmed; the rest are still "builtin N".
BUILTIN_NAMES = {
    0x00: "call_func",      # reads a function id from the module and calls it
    0x01: "race_id",        # returns DGROUP:0x6c2 (race being played)
    0x02: "turn_number",    # returns DGROUP:0x6dc
    0x03: "obj_x",          # X coordinate from the 500x6 XY array at DGROUP:0x6a
    0x04: "obj_y",          # Y coordinate from the same array
    0x07: "max32",          # 32-bit max of the two stack values (0x11b6)
    0x08: "abs32",          # 32-bit absolute value (0x122b)
    0x09: "random_range",   # uniform random in [lo,hi]: hi-lo+1 fed to the RNG (0x125f)
    0x0C: "shortstr4",      # int -> packed Pascal string, e.g. 399 -> 03 '3' '9' '9'
    0x10: "strfrag_10",     # 4-byte chunk of the message string buffer
    0x11: "strfrag_11",     # 4-byte chunk of the message string buffer
    0x12: "distance_x10",   # sqrt((x1-x2)^2+(y1-y2)^2)*10, verified numerically
    0x1B: "mission_group",  # maps a mission id to 0/1 for a set of id ranges (inferred)
    0x1C: "memo_read",      # MEMO page accessor (page index -> value)
    0x1E: "stream_pos",     # 32-bit count of module bytes consumed
    0x1F: "timer_ticks",    # BIOS 0040:006c
    0x20: "flag_dd",        # returns 0/1 from DGROUP:0xdd
    0x21: "strfrag_21",     # 4-byte chunk of the message string buffer
    0x22: "global_1ce",     # returns DGROUP:0x1ce
    0x23: "global_1cf",     # returns DGROUP:0x1cf
    0x24: "race_relation",  # bitmask table 0x1b6, indexed by current race
}


def builtin_name(sub: int) -> str:
    return BUILTIN_NAMES.get(sub, "builtin %d" % sub)


def op_name(tok: int) -> str:
    return OPCODES.get(tok, ("op%02x" % tok, "", "u", ""))[0]


def decode_operand(data: bytes, off: int, fmt: str):
    """Decode one operand at data[off:]. Return (text, new_off) or None."""
    if fmt == "":
        return "", off
    if fmt == "b":
        if off >= len(data):
            return None
        return "0x%02x" % data[off], off + 1
    if fmt == "w":
        if off + 2 > len(data):
            return None
        v = int.from_bytes(data[off:off + 2], "little", signed=True)
        return "%d" % v, off + 2
    if fmt == "d":
        if off + 4 > len(data):
            return None
        v = int.from_bytes(data[off:off + 4], "little", signed=True)
        return "%d" % v, off + 4
    if fmt == "s":
        if off + 1 > len(data):
            return None
        ln = data[off]
        if off + 1 + ln > len(data):
            return None
        raw = data[off + 1:off + 1 + ln]
        txt = raw.decode("latin1")
        if all(0x20 <= c <= 0x7E or c in (9, 10, 13) for c in raw):
            return '"%s"' % txt.replace("\\", "\\\\").replace('"', '\\"'), off + 1 + ln
        return raw.hex(), off + 1 + ln
    if fmt == "wb":
        r1 = decode_operand(data, off, "w")
        if r1 is None:
            return None
        r2 = decode_operand(data, r1[1], "b")
        if r2 is None:
            return None
        return r1[0] + " 0x%02x" % int(r2[0], 16), r2[1]
    if fmt == "r6":
        if off + 6 > len(data):
            return None
        return data[off:off + 6].hex(), off + 6
    if fmt == "bwb":
        r1 = decode_operand(data, off, "b")
        if r1 is None:
            return None
        r2 = decode_operand(data, r1[1], "w")
        if r2 is None:
            return None
        r3 = decode_operand(data, r2[1], "b")
        if r3 is None:
            return None
        return "%s %s %s" % (r1[0], r2[0], r3[0]), r3[1]
    return None


def decode_linear(data: bytes, start: int, limit: int | None = None):
    """Yield dicts for a linear decode; stops at an unknown opcode."""
    off = start
    n = 0
    while off < len(data):
        if limit is not None and n >= limit:
            return
        tok = data[off]
        spec = OPCODES.get(tok)
        if spec is None:
            yield {"off": off, "tok": tok, "name": "???", "operand": "",
                   "stop": "unknown opcode 0x%02x" % tok}
            return
        name, fmt, conf, desc = spec
        r = decode_operand(data, off + 1, fmt)
        if r is None:
            yield {"off": off, "tok": tok, "name": name, "operand": "",
                   "stop": "truncated operand for 0x%02x" % tok}
            return
        text, noff = r
        if tok == 0x0E and text.startswith("0x"):
            sub = int(text, 16)
            tgt = EXT_TABLE.get(sub)
            if tgt is not None:
                text += "  ; builtin %d -> 0x1000:%04x" % (sub, tgt)
        yield {"off": off, "tok": tok, "name": name, "operand": text,
               "raw": data[off:noff], "next": noff}
        off = noff
        n += 1
        if tok == 0x00:
            yield {"off": off, "tok": -1, "name": "", "operand": "",
                   "stop": "expression ended; the enclosing record grammar is not implemented "
                            "(use --trace for the real execution order)"}
            return


def decode_cmds(data: bytes, start: int, end: int):
    """Greedily decode the record commands between two VM dispatches.

    The model (from Q.EXE 0x3943) is ``<expr> 00 <cmd> [payload]``:
    cmd 3 = 5 bytes (index:u16, field:u8, sub:u8), cmd 4 = 3 bytes (var:u16),
    cmd 0xd/6/7 = 1 byte, cmd 2 subtype 1 = string (len + chars).
    Returns a list of (offset, text) or None when the stream desynchronises.
    """
    out = []
    off = start
    while off < end:
        c = data[off]
        if c == 3 and off + 5 <= end:
            idx = int.from_bytes(data[off + 1:off + 3], "little")
            out.append((off, "cmd3(idx=%d,fld=%d,sub=%d)" % (idx, data[off + 3], data[off + 4])))
            off += 5
        elif c == 4 and off + 3 <= end:
            var = int.from_bytes(data[off + 1:off + 3], "little")
            out.append((off, "cmd4(var=%d)" % var))
            off += 3
        elif c == 0x0D:
            out.append((off, "cmd13(memo)"))
            off += 1
        elif c == 6:
            out.append((off, "cmd6(assign)"))
            off += 1
        elif c == 7:
            out.append((off, "cmd7(end)"))
            off += 1
        elif c == 2 and off + 3 <= end and data[off + 1] == 1:
            ln = data[off + 2]
            if off + 3 + ln > end:
                return None
            txt = data[off + 3:off + 3 + ln].decode("latin1")
            out.append((off, "cmd2(str=%r)" % txt[:24]))
            off += 3 + ln
        elif c == 0:
            out.append((off, "cmd0"))
            off += 1
        else:
            return None
    return out


def read_trace(path: str):
    """Read a dispatch trace: lines 'pos<TAB>token<TAB>addr' (hex)."""
    rows = []
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        pos, tok, addr = (int(p, 16) for p in parts)
        rows.append((pos, tok, addr))
    return rows


def merge_trace(data: bytes, rows, limit: int | None = None):
    """Yield annotated dispatch entries.

    Operands are decoded from the module bytes with the token table; the
    distance to the next dispatch is reported as a note because the VM can
    jump, so it is not always the operand length.
    """
    disp = [(p, t) for p, t, a in rows if a == 0x13B7A]
    n = 0
    for i, (pos, tok) in enumerate(disp):
        if limit is not None and n >= limit:
            return
        n += 1
        off = pos - 1
        if off < 0 or off >= len(data):
            continue
        spec = OPCODES.get(tok)
        fmt = spec[1] if spec else ""
        name = spec[0] if spec else "op%02x" % tok
        end = pos
        operands = ""
        if fmt:
            r = decode_operand(data, pos, fmt)
            if r is not None:
                operands, end = r
        if tok == 0x0E and operands.startswith("0x"):
            sub = int(operands, 16)
            operands += "  ; %s -> 0x1000:%04x" % (builtin_name(sub), EXT_TABLE.get(sub, 0))
        nxt = disp[i + 1][0] if i + 1 < len(disp) else pos
        notes = []
        if nxt == pos:
            notes.append("re-dispatch")
        elif tok == 0x00 and nxt > end:
            cmds = decode_cmds(data, end, nxt - 1)
            if cmds:
                notes.append(" ".join(t for _, t in cmds))
            else:
                notes.append("%d raw bytes until next dispatch" % (nxt - 1 - end))
        yield {"off": off, "tok": tok, "name": name, "operand": operands,
               "raw": data[off:end], "repeated": nxt == pos, "note": "; ".join(notes)}


def format_entry(e: dict) -> str:
    if e.get("stop") and not e.get("name"):
        return "  %06x  %-14s %-8s  ; %s" % (e["off"], "", "", e["stop"])
    raw = e.get("raw", b"")
    shown = raw[:24]
    hexs = shown.hex(" ")
    if len(raw) > len(shown):
        hexs += " .. (%d bytes)" % len(raw)
    tail = e.get("operand", "")
    if e.get("note"):
        tail = (tail + "  ; " + e["note"]).strip()
    return "  %06x  %-14s %-8s  %s" % (e["off"], hexs, e["name"], tail)


RACE_BLOCK_MARK = b"\x0e\x01\x02"


def decode_race_blocks(data: bytes, start: int = 0x21):
    """Decode the per-race parameter blocks.

    Observed shape::

        0e 01 02 <race> 00 14 00 03 <u32>
        06 02 <i16> 00 04 <var> 00        (repeated)
        07

    Returns a list of dicts {race, u32, pairs=[(var, value)...]} for blocks that
    contain at least one assignment.  This is a pattern decoder, not the full
    record grammar.
    """
    out = []
    i = start
    n = len(data)
    while True:
        j = data.find(RACE_BLOCK_MARK, i)
        if j < 0 or j + 12 > n:
            break
        race = data[j + 3]
        if data[j + 4] != 0 or data[j + 5] != 0x14 or data[j + 6] != 0 or data[j + 7] != 3:
            i = j + 1
            continue
        u32 = int.from_bytes(data[j + 8:j + 12], "little")
        off = j + 12
        pairs = []
        while off < n and data[off] == 0x06:
            if data[off + 1] != 0x02 or off + 6 > n:
                break
            val = int.from_bytes(data[off + 2:off + 4], "little", signed=True)
            if data[off + 4] != 0 or data[off + 5] != 0x04:
                break
            var = int.from_bytes(data[off + 6:off + 8], "little")
            pairs.append((var, val))
            off += 8
        if pairs and off < n and data[off] == 0x07:
            out.append({"off": j, "race": race, "u32": u32, "pairs": pairs})
            i = off + 1
        else:
            i = j + 1
    return out


def summarize(data: bytes, rows):
    """Count dispatched tokens and ext sub-ops from a trace."""
    disp = [(p, t) for p, t, a in rows if a == 0x13B7A]
    tok = {}
    ext = {}
    for pos, t in disp:
        tok[t] = tok.get(t, 0) + 1
        if t == 0x0E and pos < len(data):
            sub = data[pos]
            ext[sub] = ext.get(sub, 0) + 1
    return tok, ext



class DecodeError(Exception):
    pass


def decode_expr(data: bytes, off: int, depth: int = 0):
    """Decode one VM expression up to and including its 0x00 terminator.

    Handles the constructs needed for the data/race tables: literals, strings,
    variables, extended ops (incl. call_func) and memo indexing (op0d reads two
    nested expressions).  Entity ops 0x05..0x0c raise DecodeError because their
    operands include further nested expressions that are not modelled yet.
    """
    if depth > 12:
        raise DecodeError("expression nesting too deep at 0x%x" % off)
    parts = []
    while True:
        if off >= len(data):
            raise DecodeError("truncated expression at 0x%x" % off)
        t = data[off]
        if t == 0:
            return parts, off + 1
        spec = OPCODES.get(t)
        if spec is None:
            raise DecodeError("unknown token 0x%02x at 0x%x" % (t, off))
        if t == 0x0D:
            e1, off = decode_expr(data, off + 1, depth + 1)
            e2, off = decode_expr(data, off, depth + 1)
            parts.append("memo[%s][%s]" % (" ".join(e1), " ".join(e2)))
            continue
        if 0x05 <= t <= 0x0C:
            # entity accessor: u16 index (nested if -1/0), u8 field, u8 sub
            # (nested expression when sub == 0xff); see Q.EXE 0x362f.
            if off + 4 > len(data):
                raise DecodeError("truncated %s at 0x%x" % (spec[0], off))
            idx = int.from_bytes(data[off + 1:off + 3], "little")
            off += 3
            limits = {0x05: 500, 0x06: 500, 0x07: 500, 0x08: 500,
                      0x09: 105, 0x0A: 9, 0x0B: 10, 0x0C: 10}
            if idx not in (0, 0xFFFF) and idx > limits.get(t, 0):
                raise DecodeError("%s index %d out of range at 0x%x" % (spec[0], idx, off - 3))
            idxs = "%d" % idx
            if idx == 0xFFFF:
                e, off = decode_expr(data, off, depth + 1)
                idxs = "(%s)" % " ".join(e)
            elif idx == 0:
                # index 0 = indirect: u16 variable index resolved by 0x3296
                if off + 2 > len(data):
                    raise DecodeError("truncated indirect index at 0x%x" % off)
                vi = int.from_bytes(data[off:off + 2], "little")
                off += 2
                idxs = "var[%d]" % vi
            if off + 2 > len(data):
                raise DecodeError("truncated %s operands at 0x%x" % (spec[0], off))
            field = data[off]
            sub = data[off + 1]
            off += 2
            subs = "%d" % sub
            if sub == 0xFF:
                e, off = decode_expr(data, off, depth + 1)
                subs = "(%s)" % " ".join(e)
            parts.append("%s[%s].f%d.s%s" % (spec[0], idxs, field, subs))
            continue
        if t == 0x0E:
            if off + 1 >= len(data):
                raise DecodeError("truncated ext at 0x%x" % off)
            sub = data[off + 1]
            if sub == 0:
                fid = int.from_bytes(data[off + 2:off + 6], "little")
                parts.append("call_func(%d)" % fid)
                off += 6
            else:
                parts.append("ext[%d]" % sub)
                off += 2
            continue
        r = decode_operand(data, off + 1, spec[1])
        if r is None:
            raise DecodeError("bad operand for %s at 0x%x" % (spec[0], off))
        txt, off = r
        parts.append("%s(%s)" % (spec[0], txt) if txt else spec[0])


def decode_statements(data: bytes, off: int, end: int, lenient: bool = True):
    """Decode a statement list. Returns (statements, off).

    Statement forms handled: ``06 <expr> 00 04 <var>`` assignments and
    ``<expr> 00 03 <jump>`` conditionals (the jump target delimits the body).
    In lenient mode an unsupported construct is recorded and the rest of the
    enclosing range is skipped.
    """
    stmts = []
    while off < end:
        try:
            if data[off] == 0x07:
                stmts.append(("end",))
                off += 1
                continue
            if data[off] == 0x06:
                e, off = decode_expr(data, off + 1)
                if data[off] != 0x04:
                    raise DecodeError("expected store after assignment at 0x%x" % off)
                idx = int.from_bytes(data[off + 1:off + 3], "little")
                off += 3
                stmts.append(("assign", idx, e))
                continue
            e, off2 = decode_expr(data, off)
            cmd = data[off2]
            off = off2 + 1
            if cmd == 0x03:
                v = int.from_bytes(data[off:off + 4], "little", signed=True)
                off += 4
                target = off + 1 + v if v > 0 else off + 4 + v
                body, _ = decode_statements(data, off, target, lenient)
                stmts.append(("if", e, body))
                off = target
            elif cmd == 0x04:
                idx = int.from_bytes(data[off:off + 2], "little")
                off += 2
                stmts.append(("assign", idx, e))
            else:
                stmts.append(("cmd", cmd, e))
                if not lenient:
                    return stmts, off
        except DecodeError as exc:
            stmts.append(("unsupported", off, str(exc)))
            return stmts, end
    return stmts, off


def format_pseudo(stmts, indent: int = 0) -> list[str]:
    out = []
    pad = "  " * indent
    for st in stmts:
        if st[0] == "assign":
            out.append("%svar%d := %s" % (pad, st[1], " ".join(st[2])))
        elif st[0] == "if":
            out.append("%sif %s:" % (pad, " ".join(st[1])))
            out.extend(format_pseudo(st[2], indent + 1))
        elif st[0] == "end":
            out.append("%s# end of block" % pad)
        elif st[0] == "cmd":
            out.append("%s# cmd %02x %s" % (pad, st[1], " ".join(st[2])))
        else:
            out.append("%s...  ; stopped: %s" % (pad, st[2]))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Token-level disassembler for The Q modules")
    ap.add_argument("module")
    ap.add_argument("--trace", default=None, help="dispatch trace from run_q_trace.py")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--start", default=None, help="start offset (hex) for static decode")
    ap.add_argument("--summary", action="store_true", help="with --trace: token/builtin counts")
    ap.add_argument("--race-table", action="store_true", help="decode per-race parameter blocks")
    ap.add_argument("--pseudo", action="store_true", help="print the per-race blocks as pseudocode")
    ap.add_argument("--pseudo-range", default="", help="START:END (hex) statement decode")
    args = ap.parse_args(argv)

    data = open(args.module, "rb").read()
    if data[:4] != b"QSCR":
        print("warning: no QSCR magic", file=sys.stderr)
    start = int(args.start, 16) if args.start else min(0x21, len(data))
    if args.pseudo:
        for blk in decode_race_blocks(data):
            print("if race_id == %d:            ; block at %#06x, jump field %#06x"
                  % (blk["race"], blk["off"], blk["u32"]))
            for var, val in blk["pairs"]:
                print("    var%-3d := %d" % (var, val))
        return 0
    if args.pseudo_range:
        a, b = (int(x, 16) for x in args.pseudo_range.split(":"))
        stmts, off = decode_statements(data, a, b)
        print("; statements 0x%x..0x%x, stopped at 0x%x" % (a, b, off))
        print("\n".join(format_pseudo(stmts)))
        return 0
    if args.race_table:
        for blk in decode_race_blocks(data):
            print("race %2d  u32=%#06x  off=%#06x" % (blk["race"], blk["u32"], blk["off"]))
            for var, val in blk["pairs"]:
                print("    var%-3d = %d" % (var, val))
        return 0
    if args.trace:
        rows = read_trace(args.trace)
        if args.summary:
            tok, ext = summarize(data, rows)
            print("; token counts")
            for t, n in sorted(tok.items(), key=lambda kv: -kv[1]):
                print("  %02x %-10s %d" % (t, op_name(t), n))
            print("; ext builtin counts")
            for sub, n in sorted(ext.items(), key=lambda kv: -kv[1]):
                print("  %02x %-14s %d" % (sub, builtin_name(sub), n))
            return 0
        print("; trace-driven listing: %s (%d entries)" % (args.trace, len(rows)))
        for e in merge_trace(data, rows, args.limit):
            print(format_entry(e))
    else:
        print("; static linear decode from 0x%x" % start)
        for e in decode_linear(data, start, args.limit):
            print(format_entry(e))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
