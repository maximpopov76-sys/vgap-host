#!/usr/bin/env python3
"""Tests for qmodule_disasm (synthetic bytes, no game data)."""

import unittest

try:
    from . import qmodule_disasm as qd
except ImportError:  # direct execution
    import qmodule_disasm as qd


class TestOperands(unittest.TestCase):
    def test_word(self):
        self.assertEqual(qd.decode_operand(b"\x34\x12", 0, "w"), ("4660", 2))

    def test_dword_signed(self):
        self.assertEqual(qd.decode_operand(b"\xfe\xff\xff\xff", 0, "d"), ("-2", 4))

    def test_string(self):
        self.assertEqual(qd.decode_operand(b"\x03abc", 0, "s"), ('"abc"', 4))

    def test_string_nonprintable_hex(self):
        self.assertEqual(qd.decode_operand(b"\x02\x00\xff", 0, "s"), ("00ff", 3))

    def test_raw6(self):
        self.assertEqual(qd.decode_operand(b"\x00\x00\x15\x00\x00\x02", 0, "r6"),
                         ("000015000002", 6))

    def test_truncated(self):
        self.assertIsNone(qd.decode_operand(b"\x05", 0, "w"))


class TestLinear(unittest.TestCase):
    def test_expression(self):
        data = b"\x01\x03abc\x02\x34\x12\x0e\x07\x0f\x00"
        out = list(qd.decode_linear(data, 0))
        names = [e["name"] for e in out]
        self.assertEqual(names[:5], ["str", "int16", "ext", "add", "end"])
        self.assertEqual(out[0]["operand"], '"abc"')
        self.assertEqual(out[1]["operand"], "4660")
        self.assertIn("builtin 7", out[2]["operand"])
        self.assertEqual(out[-1]["name"] + out[-1].get("stop", "")[:0], "")
        self.assertIn("expression ended", out[-1]["stop"])

    def test_unknown_stops(self):
        out = list(qd.decode_linear(b"\x51\x00", 0))
        self.assertEqual(len(out), 1)
        self.assertIn("unknown opcode 0x51", out[0]["stop"])

    def test_truncated_stops(self):
        out = list(qd.decode_linear(b"\x02\x01", 0))
        self.assertEqual(len(out), 1)
        self.assertIn("truncated", out[0]["stop"])


class TestTrace(unittest.TestCase):
    def _rows(self):
        # pos is the "next unread" stream position (token offset + 1)
        return [
            (0x23, 0x0E, 0x13B7A),
            (0x25, 0x02, 0x13B7A),
            (0x28, 0x14, 0x13B7A),
            (0x28, 0x15, 0x13B7A),  # re-dispatch, same position
            (0x32, 0x00, 0x13B7A),
            (0x32, 0x00, 0x1385E),  # sub-dispatch marker is not a token
        ]

    def _data(self):
        data = bytearray(0x40)
        data[0x22] = 0x0E
        data[0x23] = 0x07
        data[0x24] = 0x02
        data[0x25] = 0x34
        data[0x26] = 0x12
        data[0x27] = 0x14
        data[0x28] = 0x15
        data[0x29] = 0xAA
        data[0x31] = 0x00
        return bytes(data)

    def test_merge(self):
        out = list(qd.merge_trace(self._data(), self._rows()))
        # only entries at 0x13b7a: 5
        self.assertEqual(len(out), 5)
        self.assertEqual(out[0]["off"], 0x22)
        self.assertEqual(out[0]["name"], "ext")
        self.assertIn("max32 -> 0x1000:11b6", out[0]["operand"])
        self.assertEqual(qd.builtin_name(0x01), "race_id")
        self.assertEqual(qd.builtin_name(0x00), "call_func")
        self.assertEqual(qd.builtin_name(0x09), "random_range")
        self.assertEqual(out[1]["operand"], "4660")
        self.assertEqual(out[2]["name"], "eq")
        self.assertTrue(out[2]["repeated"])
        self.assertEqual(out[4]["name"], "end")

    def test_decode_cmds(self):
        data = (b"\x03\xae\x00\x00\x00\x06"
                b"\x02\x01\x03abc"
                b"\x04\x01\x00\x07")
        out = qd.decode_cmds(data, 0, len(data))
        self.assertIsNotNone(out)
        texts = [t for _, t in out]
        self.assertEqual(texts[0], "cmd3(idx=174,fld=0,sub=0)")
        self.assertEqual(texts[1], "cmd6(assign)")
        self.assertIn("cmd2(str='abc')", texts)
        self.assertEqual(texts[-1], "cmd7(end)")
        self.assertIsNone(qd.decode_cmds(b"\x99\x99", 0, 2))

    def test_race_blocks(self):
        block = (b"\x0e\x01\x02\x02\x00\x14\x00\x03\x18\x00\x00\x00"
                 b"\x06\x02\x01\x00\x00\x04\x01\x00"
                 b"\x06\x02\xfa\x00\x00\x04\x02\x00"
                 b"\x07")
        data = b"QSCR" + b"\x00" * 0x20 + block
        blocks = qd.decode_race_blocks(data, 0)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["race"], 2)
        self.assertEqual(blocks[0]["u32"], 0x18)
        self.assertEqual(blocks[0]["pairs"], [(1, 1), (2, 250)])

    def test_entity_operand(self):
        parts, off = qd.decode_expr(b"\x07\x05\x00\x03\x02\x00", 0)
        self.assertEqual(parts, ["ship_field[5].f3.s2"])
        self.assertEqual(off, 6)

    def test_memo_nested(self):
        parts, off = qd.decode_expr(b"\x0d\x02\x00\x00\x00\x02\x5e\x00\x00\x00", 0)
        self.assertEqual(parts, ["memo[int16(0)][int16(94)]"])
        self.assertEqual(off, 10)

    def test_decode_statements(self):
        block = (b"\x0e\x01\x02\x02\x00\x14\x00\x03\x10\x00\x00\x00"
                 b"\x06\x02\x01\x00\x00\x04\x01\x00"
                 b"\x06\x02\xfa\x00\x00\x04\x02\x00"
                 b"\x07")
        stmts, off = qd.decode_statements(block, 0, len(block))
        self.assertEqual(stmts[0][0], "if")
        body = stmts[0][2]
        self.assertEqual([b[0] for b in body[:2]], ["assign", "assign"])
        self.assertEqual(body[0][1], 1)
        self.assertEqual(body[1][1], 2)
        pseudo = "\n".join(qd.format_pseudo(stmts))
        self.assertIn("if ext[1] int16(2) eq:", pseudo)
        self.assertIn("var2 := int16(250)", pseudo)

    def test_summary(self):
        rows = self._rows()
        tok, ext = qd.summarize(self._data(), rows)
        self.assertEqual(tok[0x0E], 1)
        self.assertEqual(tok[0x02], 1)
        self.assertEqual(ext[0x07], 1)

    def test_ext_table_size(self):
        self.assertEqual(len(qd.EXT_TABLE), 40)
        self.assertEqual(qd.EXT_TABLE[0x23], 0x3001)


if __name__ == "__main__":
    unittest.main()
