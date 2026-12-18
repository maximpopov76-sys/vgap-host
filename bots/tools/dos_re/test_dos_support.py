#!/usr/bin/env python3
"""Tests for dos_support (synthetic data; no game files required)."""

import struct
import unittest

try:
    from . import dos_support as ds
except ImportError:  # direct execution: python test_dos_support.py
    import dos_support as ds


class TestParseDosTime(unittest.TestCase):
    def test_full(self):
        self.assertEqual(ds.parse_dos_time('01:02:03.04'), (1, 2, 3, 4))

    def test_hundredths_padding_and_case(self):
        self.assertEqual(ds.parse_dos_time('23:59:59.9'), (23, 59, 59, 90))

    def test_hh_mm_defaults_seconds(self):
        self.assertEqual(ds.parse_dos_time('07:08'), (7, 8, 0, 0))

    def test_seconds_since_midnight(self):
        self.assertEqual(ds.parse_dos_time('3661'), (1, 1, 1, 0))
        self.assertEqual(ds.parse_dos_time('3661.25'), (1, 1, 1, 25))

    def test_default_clock(self):
        # run_q_trace defaults to 12:00:00 for backward compatibility
        self.assertEqual(ds.dos_time_regs('12:00:00'), (0x0C00, 0x0000))

    def test_randomize_seed_registers(self):
        # Q.EXE's Randomize stores CX at DGROUP:0x39c and DX at 0x39e
        self.assertEqual(ds.dos_time_regs('01:02:03.04'), (0x0102, 0x0304))

    def test_invalid(self):
        for bad in ('', '24:00:00', '12:60:00', '12:00:60', '12:00:00.123',
                    'aa:bb', '12:00:00:00', '-1', '86400'):
            with self.assertRaises(ValueError, msg=bad):
                ds.parse_dos_time(bad)


class TestBuildEnvironment(unittest.TestCase):
    def test_layout(self):
        env = ds.build_environment(['COMSPEC=C:\\COMMAND.COM', 'PATH=C:\\'], 'Q.EXE')
        self.assertTrue(env.startswith(b'COMSPEC=C:\\COMMAND.COM\x00PATH=C:\\\x00'))
        # final NUL of the variable area, then count word and ASCIIZ path
        self.assertIn(b'\x00\x00', env)
        tail = struct.pack('<H', len('Q.EXE') + 1) + b'Q.EXE\x00'
        self.assertTrue(env.endswith(tail))
        self.assertEqual(env[-(len(tail) + 1):-(len(tail))], b'\x00')

    def test_no_variables(self):
        env = ds.build_environment([], 'A.EXE')
        self.assertEqual(env, b'\x00' + struct.pack('<H', 6) + b'A.EXE\x00')

    def test_program_path_is_asciiz(self):
        env = ds.build_environment(['X=1'], 'SUB\\Q.EXE')
        self.assertTrue(env.endswith(struct.pack('<H', 10) + b'SUB\\Q.EXE\x00'))


if __name__ == '__main__':
    unittest.main()
