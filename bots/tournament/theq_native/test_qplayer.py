#!/usr/bin/env python3
"""Tests for the native The Q 1.52 script parser/VM (qplayer.py).

Synthetic modules exercise the grammar; the reference QPLAYER.Q module is
only read (never copied) and the full-module tests skip when it is absent.
"""

from __future__ import annotations

import os
import unittest

try:
    from . import qplayer as qp
except ImportError:  # direct execution
    import qplayer as qp


def make_module(body: bytes, *, memo: int = 50,
                title: bytes = b"TEST") -> bytes:
    """Build a minimal valid module image around ``body``."""
    head = b"QSCR" + qp.KNOWN_VERSION + bytes([len(title)]) + title
    head += b"\x01" * (0x20 - len(head))
    return head + bytes([memo]) + body


class Builder:
    """Byte-level module body builder with label patching."""

    def __init__(self) -> None:
        self.buf = bytearray()

    @property
    def pos(self) -> int:
        return qp.HEADER_SIZE + len(self.buf)

    def emit(self, data: bytes) -> int:
        at = self.pos
        self.buf.extend(data)
        return at

    def u32_placeholder(self) -> int:
        return self.emit(b"\x00\x00\x00\x00")

    def patch_u32(self, at: int, value: int) -> None:
        off = at - qp.HEADER_SIZE
        self.buf[off:off + 4] = int(value).to_bytes(4, "little", signed=True)

    def module(self, **kwargs) -> bytes:
        return make_module(bytes(self.buf), **kwargs)


class FakeHost(qp.HostAccess):
    """Deterministic HOST array stand-in: value = index*100 + field."""

    def __init__(self) -> None:
        self.reads = []
        self.writes = []

    def read_entity(self, kind, index, field, sub, length):
        self.reads.append((kind, index, field, sub, length))
        if sub == 1:
            return bytes([field]) * (length or 0)
        return index * 100 + field

    def write_entity(self, kind, index, field, sub, length, value):
        self.writes.append((kind, index, field, sub, length, value))

    def next_entity(self, kind, start):
        return start + 1


class FakeBuiltins(qp.BuiltinProvider):
    def __init__(self, table=None):
        self.table = table or {}
        self.calls = []

    def call_builtin(self, builtin_id, runtime):
        self.calls.append(builtin_id)
        if builtin_id in self.table:
            return self.table[builtin_id]
        raise qp.UnsupportedBuiltinError(builtin_id)


def run_body(body: bytes, **runtime_kwargs):
    module = qp.QPlayerModule.from_bytes(make_module(body))
    runtime = qp.Runtime(**runtime_kwargs)
    result = runtime.run(module.require_program())
    return module, runtime, result


#: One record-4 frame push, so that positive variable 1 becomes addressable.
PUSH1 = b"\x04"
PUSH2 = b"\x04\x04"


# ---------------------------------------------------------------------------


class TestHeader(unittest.TestCase):
    def test_header_fields(self):
        module = qp.QPlayerModule.from_bytes(make_module(b"\x00"), parse=False)
        self.assertEqual(module.title, "TEST")
        self.assertEqual(module.memo_pages, 50)
        self.assertEqual(module.header.version, qp.KNOWN_VERSION)
        self.assertEqual(module.header.size, 0x21)

    def test_real_header_shape(self):
        data = make_module(b"\x00", memo=17, title=b"THE Q V1.52")
        module = qp.QPlayerModule.from_bytes(data, parse=False)
        self.assertEqual(module.title, "THE Q V1.52")
        self.assertEqual(module.memo_pages, 17)
        self.assertEqual(module.header.reserved, b"\x01" * 11)

    def test_bad_version(self):
        data = bytearray(make_module(b"\x00"))
        data[4] ^= 0xFF
        with self.assertRaises(qp.ModuleFormatError):
            qp.QPlayerModule.from_bytes(bytes(data), parse=False)
        # Trailing version bytes are not checked (matches Q.EXE).
        data = bytearray(make_module(b"\x00"))
        data[8] ^= 0xFF
        qp.QPlayerModule.from_bytes(bytes(data), parse=False)

    def test_bad_magic(self):
        data = bytearray(make_module(b"\x00"))
        data[0] = ord("X")
        with self.assertRaises(qp.ModuleFormatError):
            qp.QPlayerModule.from_bytes(bytes(data), parse=False)

    def test_short_header(self):
        with self.assertRaises(qp.ModuleFormatError):
            qp.QPlayerModule.from_bytes(b"QSCR\x00\x00", parse=False)

    def test_illegal_memo_count(self):
        for memo in (0, 0xFF):
            with self.assertRaises(qp.ModuleFormatError):
                qp.QPlayerModule.from_bytes(
                    make_module(b"\x00", memo=memo), parse=False)

    def test_title_overrun(self):
        data = bytearray(make_module(b"\x00"))
        data[9] = 0x40
        with self.assertRaises(qp.ModuleFormatError):
            qp.QPlayerModule.from_bytes(bytes(data), parse=False)


class TestMemo(unittest.TestCase):
    def test_read_write_sign_extend(self):
        memo = qp.Memo(50)
        self.assertEqual(memo.read(0, 1), 0)
        memo.write(3, 500, 0xFFFF)
        self.assertEqual(memo.read(3, 500), -1)
        memo.write(3, 500, 0x7FFF)
        self.assertEqual(memo.read(3, 500), 0x7FFF)

    def test_bounds(self):
        memo = qp.Memo(2)
        with self.assertRaises(qp.VMError):
            memo.read(2, 1)
        with self.assertRaises(qp.VMError):
            memo.read(0, 0)
        with self.assertRaises(qp.VMError):
            memo.write(0, 501, 1)

    def test_qm_roundtrip(self):
        memo = qp.Memo(3)
        memo.write(0, 1, 123)
        memo.write(2, 500, -2)
        blob = memo.to_qm()
        self.assertTrue(blob.startswith(b"QMEM\x00"))
        self.assertEqual(len(blob), 5 + 3 * 1000)
        other = qp.Memo.from_qm(blob)
        self.assertEqual(other.read(0, 1), 123)
        self.assertEqual(other.read(2, 500), -2)


class TestArithmetic(unittest.TestCase):
    def test_wrap32(self):
        self.assertEqual(qp.wrap32(0x7FFFFFFF + 1), -0x80000000)
        self.assertEqual(qp.wrap32(-0x80000000 - 1), 0x7FFFFFFF)
        self.assertEqual(qp.wrap32(0x1_0000_0001), 1)

    def test_div_truncates(self):
        rt = qp.Runtime()
        self.assertEqual(rt._binary(0x12, 7, 2), 3)
        self.assertEqual(rt._binary(0x12, -7, 2), -3)
        self.assertEqual(rt._binary(0x12, 7, -2), -3)

    def test_div_round(self):
        rt = qp.Runtime()
        # 657 runtime operand pairs show round-to-nearest, half away from 0.
        self.assertEqual(rt._binary(0x13, 85, 4), 21)
        self.assertEqual(rt._binary(0x13, 7, 2), 4)
        self.assertEqual(rt._binary(0x13, -7, 2), -4)
        self.assertEqual(rt._binary(0x13, 3000, 2), 1500)

    def test_div_zero(self):
        rt = qp.Runtime()
        for op in (0x12, 0x13):
            with self.assertRaises(qp.VMError):
                rt._binary(op, 1, 0)

    def test_logical_ops(self):
        rt = qp.Runtime()
        self.assertEqual(rt._binary(0x1A, 3, 4), 1)
        self.assertEqual(rt._binary(0x1A, 3, 0), 0)
        self.assertEqual(rt._binary(0x1B, 0, 5), 1)
        self.assertEqual(rt._binary(0x1B, 0, 0), 0)


class TestVariables(unittest.TestCase):
    def test_resolver(self):
        rt = qp.Runtime()
        # With frame base 0 nothing is addressable: slot 0 is rejected.
        for index in (-1, 0, 1):
            with self.assertRaises(qp.VMError):
                rt.resolve_variable(index)
        rt.frame_base = 1
        self.assertEqual(rt.resolve_variable(-1), 1)
        self.assertEqual(rt.resolve_variable(1), 1)

    def test_resolver_with_frame(self):
        rt = qp.Runtime()
        rt.frame_base = 2
        self.assertEqual(rt.resolve_variable(-1), 2)
        self.assertEqual(rt.resolve_variable(-2), 1)
        self.assertEqual(rt.resolve_variable(2), 2)
        for index in (-3, 0, 3):
            with self.assertRaises(qp.VMError):
                rt.resolve_variable(index)

    def test_frame_push_pop_records(self):
        _, rt, _ = run_body(b"\x04\x04\x05\x02\x00\x00")
        self.assertEqual(rt.frame_base, 0)

    def test_frame_overflow(self):
        body = b"\x04" * (qp.MAX_FRAME_BASE + 1) + b"\x00"
        with self.assertRaises(qp.VMError):
            run_body(body)


class TestCommands(unittest.TestCase):
    def test_var_store(self):
        # var1 := 42
        _, rt, _ = run_body(PUSH1 + b"\x06\x02\x2a\x00\x00\x04\x01\x00\x00")
        self.assertEqual(rt.variables[1], 42)

    def test_var_store_wraps(self):
        # var1 := int32(0x7fffffff) + 1  -> wrapped -0x80000000
        body = (PUSH1 + b"\x06\x03\xff\xff\xff\x7f\x02\x01\x00\x0f\x00"
                b"\x04\x01\x00\x00")
        _, rt, _ = run_body(body)
        self.assertEqual(rt.variables[1], -0x80000000)

    def test_memo_write_and_read(self):
        # memo[1][2] := 7 ; var2 := memo[1][2]
        body = (PUSH2 + b"\x06\x02\x07\x00\x00\x0d\x02\x01\x00\x00\x02\x02\x00\x00"
                b"\x06\x0d\x02\x01\x00\x00\x02\x02\x00\x00\x00\x04\x02\x00\x00")
        _, rt, _ = run_body(body)
        self.assertEqual(rt.memo.read(1, 2), 7)
        self.assertEqual(rt.variables[2], 7)

    def test_entity_read(self):
        host = FakeHost()
        # var1 := ship[3].field 4 sub 2
        body = PUSH1 + b"\x06\x07\x03\x00\x04\x02\x00\x04\x01\x00\x00"
        _, rt, _ = run_body(body, host=host)
        self.assertEqual(rt.variables[1], 304)
        self.assertEqual(host.reads, [(7, 3, 4, 2, None)])

    def test_entity_read_indirect_index(self):
        host = FakeHost()
        # var2 := 5 ; var1 := ship[var2].field 0 sub 2
        body = (PUSH2 + b"\x06\x02\x05\x00\x00\x04\x02\x00"
                b"\x06\x07\x00\x00\x02\x00\x00\x02"
                b"\x00\x04\x01\x00\x00")
        _, rt, _ = run_body(body, host=host)
        self.assertEqual(rt.variables[1], 500)
        self.assertEqual(host.reads, [(7, 5, 0, 2, None)])

    def test_entity_read_string_length(self):
        host = FakeHost()
        # var1 := (planet[2].field 9 sub 1 len 4) == "\x09\x09\x09\x09"
        body = (PUSH1 + b"\x06\x05\x02\x00\x09\x01\x04"
                b"\x01\x04\x09\x09\x09\x09\x14\x00\x04\x01\x00\x00")
        _, rt, _ = run_body(body, host=host)
        self.assertEqual(rt.variables[1], 1)
        self.assertEqual(host.reads, [(5, 2, 9, 1, 4)])

    def test_entity_write(self):
        host = FakeHost()
        # ship[3].field 0 sub 2 := 42
        body = b"\x06\x02\x2a\x00\x00\x07\x03\x00\x00\x02\x00"
        _, _, _ = run_body(body, host=host)
        self.assertEqual(host.writes, [(7, 3, 0, 2, None, 42)])

    def test_entity_write_indirect_field(self):
        host = FakeHost()
        # var1 := 1 ; ship[3].field (2 + var1) sub 3 := 7
        body = (PUSH1 + b"\x06\x02\x01\x00\x00\x04\x01\x00"
                b"\x06\x02\x07\x00\x00\x07\x03\x00\x02\xff"
                b"\x04\x01\x00\x00\x03\x00")
        _, rt, _ = run_body(body, host=host)
        self.assertEqual(rt.variables[1], 1)
        self.assertEqual(host.writes, [(7, 3, 3, 3, None, 7)])

    def test_entity_write_string_length(self):
        host = FakeHost()
        # ship[1].field 0 sub 1 len 4 := "abcd"
        body = b"\x06\x01\x04abcd\x00\x07\x01\x00\x00\x01\x04\x00"
        _, _, _ = run_body(body, host=host)
        self.assertEqual(host.writes, [(7, 1, 0, 1, 4, b"abcd")])

    def test_null_host_raises_precise_error(self):
        body = b"\x06\x07\x01\x00\x00\x02\x00\x04\x01\x00\x00"
        with self.assertRaises(qp.HostAccessError) as cm:
            run_body(body)
        self.assertIn("ship", str(cm.exception))
        self.assertIn("index=1", str(cm.exception))

    def test_builtin_stub_raises(self):
        body = PUSH1 + b"\x06\x0e\x12\x00\x04\x01\x00\x00"
        with self.assertRaises(qp.UnsupportedBuiltinError) as cm:
            run_body(body)
        self.assertEqual(cm.exception.builtin_id, 0x12)
        self.assertIn("distance_x10", str(cm.exception))

    def test_builtin_provider(self):
        builtins = FakeBuiltins({0x01: 10})
        body = PUSH1 + b"\x06\x0e\x01\x00\x04\x01\x00\x00"
        _, rt, _ = run_body(body, builtins=builtins)
        self.assertEqual(rt.variables[1], 10)
        self.assertEqual(builtins.calls, [0x01])


class TestControlFlow(unittest.TestCase):
    @staticmethod
    def _if_module(condition_value: int) -> bytes:
        b = Builder()
        b.emit(PUSH2)
        # var1 := condition_value
        b.emit(b"\x06\x02" + condition_value.to_bytes(2, "little") + b"\x00")
        b.emit(b"\x04\x01\x00")
        # if var1: fallthrough else goto target
        b.emit(b"\x07\x04\x01\x00\x00\x03")
        jump_at = b.u32_placeholder()
        jump_base = b.pos
        # fallthrough: var2 := 1
        b.emit(b"\x06\x02\x01\x00\x00\x04\x02\x00")
        # skip over the else body
        b.emit(b"\x03")
        over_at = b.u32_placeholder()
        over_base = b.pos
        else_target = b.pos
        # else: var2 := 2
        b.emit(b"\x06\x02\x02\x00\x00\x04\x02\x00")
        end = b.pos
        b.emit(b"\x00")
        b.patch_u32(jump_at, else_target - jump_base)
        b.patch_u32(over_at, end - over_base)
        return b.module()

    def test_if_fallthrough(self):
        module = qp.QPlayerModule.from_bytes(self._if_module(1))
        rt = qp.Runtime()
        rt.run(module.require_program())
        self.assertEqual(rt.variables[2], 1)

    def test_if_jump(self):
        module = qp.QPlayerModule.from_bytes(self._if_module(0))
        rt = qp.Runtime()
        rt.run(module.require_program())
        self.assertEqual(rt.variables[2], 2)

    def test_loop(self):
        b = Builder()
        b.emit(PUSH1)
        b.emit(b"\x06\x02\x00\x00\x00\x04\x01\x00")  # var1 := 0
        loop = b.pos
        # if var1 < 3: fallthrough else goto exit
        b.emit(b"\x07\x04\x01\x00\x02\x03\x00\x16\x00\x03")
        jump_at = b.u32_placeholder()
        jump_base = b.pos
        b.emit(b"\x0f\x01\x00")                    # inc var1
        b.emit(b"\x03")                            # goto loop
        back_at = b.u32_placeholder()
        back_base = b.pos
        exit_at = b.pos
        b.emit(b"\x00")
        b.patch_u32(jump_at, exit_at - jump_base)
        b.patch_u32(back_at, loop - back_base)
        module = qp.QPlayerModule.from_bytes(b.module())
        rt = qp.Runtime()
        rt.run(module.require_program())
        self.assertEqual(rt.variables[1], 3)

    def test_message_record(self):
        # message "ab", 3
        body = b"\x02\x01\x02ab\x00\x02\x03\x00\x00\x00"
        _, rt, _ = run_body(body)
        self.assertEqual(rt.messages, ["ab3"])

    def test_discard_and_return(self):
        # discard 1+2; return 7
        body = b"\x18\x02\x01\x00\x02\x02\x00\x0f\x00\x19\x02\x07\x00\x00"
        _, _, result = run_body(body)
        self.assertEqual(result, 7)

    def test_function_call_with_argument(self):
        b = Builder()
        b.emit(PUSH1)
        # var1 := f(5)
        b.emit(b"\x06\x02\x05\x00\x0e\x00")
        fid_at = b.u32_placeholder()
        b.emit(b"\x00\x04\x01\x00")
        b.emit(b"\x00")  # end of main
        function = b.pos
        b.patch_u32(fid_at, function)
        # function: bind 1 arg; return -1 * 2
        b.emit(b"\x16\x01\x19\x04\xff\xff\x02\x02\x00\x11\x00")
        module = qp.QPlayerModule.from_bytes(b.module())
        program = module.require_program()
        self.assertIn(function, program.function_entries)
        rt = qp.Runtime()
        rt.run(program)
        self.assertEqual(rt.variables[1], 10)

    def test_var_next_uses_host(self):
        host = FakeHost()
        # var1 := ship scan starting at 4 -> host returns 5
        body = (PUSH1 + b"\x06\x02\x04\x00\x00\x04\x01\x00"
                b"\x11\x01\x00\x00")
        _, rt, _ = run_body(body, host=host)
        self.assertEqual(rt.variables[1], 5)


class TestExpressionSemantics(unittest.TestCase):
    def test_string_eq_prefix(self):
        rt = qp.Runtime()
        self.assertTrue(rt._string_prefix_equal(b"abc", b"ab"))
        self.assertFalse(rt._string_prefix_equal(b"abc", b"abd"))

    def test_string_comparisons_use_length(self):
        rt = qp.Runtime()
        self.assertEqual(rt._binary(0x17, b"abc", b"ab"), 1)  # len 3 > 2
        self.assertEqual(rt._binary(0x19, b"abc", b"ab"), 1)  # len 3 >= 2
        self.assertEqual(rt._binary(0x16, b"ab", b"abc"), 1)  # len 2 < 3

    def test_comparison_ops(self):
        rt = qp.Runtime()
        self.assertEqual(rt._binary(0x16, 1, 2), 1)  # lt
        self.assertEqual(rt._binary(0x19, 2, 1), 1)  # ge
        self.assertEqual(rt._binary(0x18, 1, 1), 1)  # le
        self.assertEqual(rt._binary(0x17, 1, 2), 0)  # gt

    def test_string_concat(self):
        # var1 := ("ab" + "cd") == "abcd"
        body = (PUSH1 + b"\x06\x01\x02ab\x01\x02cd\x0f"
                b"\x01\x04abcd\x14\x00\x04\x01\x00\x00")
        _, rt, _ = run_body(body)
        self.assertEqual(rt.variables[1], 1)

    def test_negative_int16(self):
        _, rt, _ = run_body(PUSH1 + b"\x06\x02\xfe\xff\x00\x04\x01\x00\x00")
        self.assertEqual(rt.variables[1], -2)


class TestFullModule(unittest.TestCase):
    """Whole-module checks against the original read-only QPLAYER.Q."""

    @classmethod
    def setUpClass(cls):
        if not os.path.exists(qp.REFERENCE_MODULE):
            raise unittest.SkipTest("reference QPLAYER.Q not available")
        cls.module = qp.QPlayerModule.load(qp.REFERENCE_MODULE)
        cls.program = cls.module.require_program()

    def test_header(self):
        self.assertEqual(self.module.title, "THE Q V1.52")
        self.assertEqual(self.module.memo_pages, 50)

    def test_full_parse_without_desync(self):
        report = self.program.report()
        self.assertTrue(report.ok, report.format())
        self.assertEqual(report.gaps, ())
        self.assertEqual(report.bytes_covered, report.bytes_total)
        self.assertGreater(report.instructions, 6000)
        self.assertEqual(report.functions, 82)
        self.assertEqual(report.max_end, len(self.module.data))

    def test_all_jump_targets_decoded(self):
        for inst in self.program.instructions.values():
            if isinstance(inst.stmt, (qp.JumpStmt, qp.IfStmt)):
                target = inst.stmt.target
                self.assertTrue(
                    target in self.program.instructions
                    or target == len(self.program.data),
                    "target of %s" % qp.instruction_to_text(inst))

    def test_all_call_targets_decoded(self):
        for inst in self.program.instructions.values():
            for target in self.program.call_targets(inst):
                self.assertIn(target, self.program.instructions)
                self.assertIn(target, self.program.function_entries)

    def test_race_table_first_block(self):
        inst = self.program.instructions[0x77]
        self.assertIsInstance(inst.stmt, qp.IfStmt)
        self.assertEqual(inst.stmt.target, 0x132)
        store = self.program.instructions[0x84]
        self.assertIsInstance(store.stmt, qp.ValueCommandStmt)
        self.assertIsInstance(store.stmt.command, qp.VarStore)
        self.assertEqual(store.stmt.command.variable, 1)
        self.assertEqual(store.stmt.value.ops, (qp.PushInt(600),))

    def test_race_table_chain_and_epilogue(self):
        race_ifs = {}
        for inst in self.program.instructions.values():
            if not (0x77 <= inst.offset <= 0x6CD):
                continue
            stmt = inst.stmt
            if not isinstance(stmt, qp.IfStmt):
                continue
            ops = stmt.cond.ops
            if (len(ops) == 3 and isinstance(ops[0], qp.BuiltinCall)
                    and ops[0].builtin_id == 0x01
                    and isinstance(ops[1], qp.PushInt)
                    and isinstance(ops[2], qp.BinaryOp)
                    and ops[2].opcode == 0x14):
                race_ifs[ops[1].value] = inst
        self.assertEqual(sorted(race_ifs), list(range(1, 12)))
        targets = {r: inst.stmt.target for r, inst in race_ifs.items()}
        self.assertEqual(targets[11], 0x6CD)  # epilogue record
        ordered = [targets[r] for r in range(1, 12)]
        self.assertEqual(ordered, sorted(ordered))
        for race in range(1, 12):
            self.assertGreater(targets[race], race_ifs[race].offset)

    def test_known_race_block_values(self):
        # Race 1 block: var1..var6 = 600,250,1000,4000,2000,3000.
        expected = [600, 250, 1000, 4000, 2000, 3000]
        block = []
        for inst in qp.iter_instructions(self.program):
            if inst.offset < 0x84:
                continue
            if len(block) == len(expected):
                break
            stmt = inst.stmt
            if isinstance(stmt, qp.ValueCommandStmt) and isinstance(
                    stmt.command, qp.VarStore):
                block.append((stmt.command.variable,
                              stmt.value.ops[0].value
                              if len(stmt.value.ops) == 1 else None))
        self.assertEqual([v for _, v in block], expected)
        self.assertEqual([i for i, _ in block],
                         list(range(1, len(expected) + 1)))

    def test_summary_is_deterministic(self):
        again = qp.QPlayerModule.load(qp.REFERENCE_MODULE).require_program()
        self.assertEqual(len(again.instructions), len(self.program.instructions))
        self.assertEqual(set(again.instructions), set(self.program.instructions))


class TestListingHelpers(unittest.TestCase):
    def test_instruction_text(self):
        module = qp.QPlayerModule.from_bytes(
            make_module(b"\x06\x02\x2a\x00\x00\x04\x01\x00\x00"))
        inst = module.require_program().instructions[0x21]
        text = qp.instruction_to_text(inst)
        self.assertIn("value 42", text)
        self.assertIn("store var1", text)

    def test_summary(self):
        module = qp.QPlayerModule.from_bytes(
            make_module(b"\x06\x02\x2a\x00\x00\x04\x01\x00\x00"))
        data = qp.summary(module.require_program())
        self.assertEqual(data["entry"], 0x21)
        self.assertEqual(data["instructions"], 2)
        self.assertEqual(data["gaps"], [])


if __name__ == "__main__":
    unittest.main()
