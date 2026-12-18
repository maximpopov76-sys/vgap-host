#!/usr/bin/env python3
"""Self-contained tests for qmodule_scan (synthetic bytes, no real game data)."""

import struct
import unittest

try:
    from . import qmodule_scan as qs
except ImportError:  # direct execution: python test_qmodule_scan.py
    import qmodule_scan as qs


def make_module() -> bytes:
    title = b"THE Q V1.52"
    body = bytearray()
    # two length-prefixed strings in the two observed shapes
    body += b"\x02\x01" + bytes([len(b"Hello Q")]) + b"Hello Q"
    body += b"\x0e\x10\x00\x18\x01" + bytes([len(b"second string")]) + b"second string"
    # a 14 00 03 <u32> record
    body += b"\x14\x00\x03" + struct.pack("<I", 0x83)
    blob = bytearray(b"QSCR" + bytes.fromhex("19729ed5ec") + bytes([len(title)]) + title)
    blob += b"\x01" * 11
    assert len(blob) == 0x20
    blob += b"\x32"  # memo count
    blob += body
    return bytes(blob)


class TestQModuleScan(unittest.TestCase):
    def test_header(self):
        h = qs.parse_header(make_module())
        self.assertEqual(h["magic"], "QSCR")
        self.assertEqual(h["title"], "THE Q V1.52")
        self.assertEqual(h["body_start"], 0x15)
        self.assertEqual(h["memo_count"], 0x32)

    def test_bad_magic(self):
        data = bytearray(make_module())
        data[0] = ord("X")
        with self.assertRaises(ValueError):
            qs.parse_header(bytes(data))

    def test_strings_and_prefixes(self):
        data = make_module()
        strings = qs.scan_strings(data, 0x15)
        texts = [t for _, _, t in strings]
        self.assertIn("Hello Q", texts)
        self.assertIn("second string", texts)
        prefix = {t: qs.classify_prefix(data, o) for o, _, t in strings}
        self.assertEqual(prefix["Hello Q"], "02 01 <len> str")
        self.assertEqual(prefix["second string"], "0e 10 00 18 01 <len> str")

    def test_u32_records(self):
        recs = qs.scan_u32_records(make_module(), b"\x14\x00\x03")
        self.assertEqual([v for _, v in recs], [0x83])

    def test_analyse(self):
        res = qs.analyse(make_module())
        self.assertEqual(res["header"]["title"], "THE Q V1.52")
        self.assertTrue(res["records_14_00_03"])
        self.assertIn("0x0", dict(res["byte_histogram_top"]))


if __name__ == "__main__":
    unittest.main()
