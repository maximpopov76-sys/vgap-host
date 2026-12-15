"""Unit tests for the turn-chain diagnostics log."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from vgap_host import formats as F
from vgap_host import turnlog


def _hullspec_record(name: bytes, *, tech: int, cost: int, t: int, d: int, m: int) -> bytes:
    values = [0] * 15
    values[2] = t
    values[3] = d
    values[4] = m
    values[9] = tech
    values[14] = cost
    return name.ljust(30, b"\x00") + struct.pack("<15H", *values)


def _engspec_record(name: bytes, *, tech: int, cost: int, t: int, d: int, m: int) -> bytes:
    return (
        name.ljust(20, b"\x00")
        + struct.pack("<5H", cost, t, d, m, tech)
        + b"\x00" * 36
    )


def _truehull(row: list[int]) -> bytes:
    padded = (row + [0] * 20)[:20]
    races = [padded] + [[0] * 20 for _ in range(10)]
    return b"".join(struct.pack("<20H", *entry) for entry in races)


def _write_specs(directory: Path) -> None:
    (directory / "hullspec.dat").write_bytes(
        _hullspec_record(b"HANSA", tech=7, cost=400, t=60, d=120, m=20)
    )
    engines = [_engspec_record(b"DUMMY", tech=1, cost=10, t=1, d=1, m=1) for _ in range(6)]
    engines.append(_engspec_record(b"ENGINE7", tech=8, cost=250, t=15, d=15, m=26))
    (directory / "engspec.dat").write_bytes(b"".join(engines))
    (directory / "truehull.dat").write_bytes(_truehull([1]))


def _build_trn(path: Path) -> None:
    stamp = b"12-09-202615:41:54"
    header = struct.pack("<hI18sBBh", 1, 1, stamp, 1, 0, 0)
    command = struct.pack("<HH", turnlog.BUILD_OP, 18) + struct.pack(
        "<7h", 1, 7, 0, 0, 0, 0, 0
    )
    offset = 28 + 1 + 4
    path.write_bytes(header + b"\x00" + struct.pack("<I", offset + 1) + command)


def _ship_rst(path: Path, *, hull: int = 1, engine: int = 1) -> None:
    ship = F.Ship(
        ID=55, pNum=1, fCode=b"000", eng=engine, hull=hull,
        xShip=100, yShip=200, nm=b"HANSA",
    )
    raw = bytearray(96)
    struct.pack_into("<I", raw, 0, 97)
    body = struct.pack("<H", 1) + ship.pack()
    path.write_bytes(bytes(raw) + body + b"12-09-202615:41:54")


class DescribeBuildTests(unittest.TestCase):
    def test_build_is_resolved_through_truehull(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            _write_specs(tmpdir)
            trn = tmpdir / "player1.trn"
            _build_trn(trn)

            info = turnlog.describe_trn(trn, tmpdir)

            self.assertEqual(info["timestamp"], "12-09-202615:41:54")
            self.assertEqual(info["nc"], 1)
            self.assertEqual(len(info["builds"]), 1)
            description = info["build_descriptions"][0]
            self.assertIn("HANSA", description)
            self.assertIn("hull slot 1 -> #1", description)
            self.assertIn("engine 7", description)
            self.assertIn("T75 D135 M46 mc650", description)

    def test_trn_without_build_reports_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            _write_specs(tmpdir)
            trn = tmpdir / "player1.trn"
            stamp = b"12-09-202615:41:54"
            header = struct.pack("<hI18sBBh", 1, 1, stamp, 1, 0, 0)
            command = struct.pack("<HH", 0x3C, 0) + b"hi"
            trn.write_bytes(header + b"\x00" + struct.pack("<I", 34) + command)

            info = turnlog.describe_trn(trn, tmpdir)

            self.assertEqual(info["builds"], [])
            self.assertEqual(info["commands"][0]["name"], "Send_Msg")


class RstTests(unittest.TestCase):
    def test_rst_ships_and_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            _write_specs(tmpdir)
            rst = tmpdir / "player1.rst"
            _ship_rst(rst, hull=1, engine=7)

            ships = turnlog.read_rst_ships(rst)

            self.assertEqual(len(ships), 1)
            self.assertEqual(ships[0]["id"], 55)
            self.assertEqual(ships[0]["engine"], 7)
            self.assertEqual(turnlog.rst_timestamp(rst), "12-09-202615:41:54")

            info = turnlog.describe_rst(rst, tmpdir)
            self.assertIn("HANSA", info["descriptions"][0])


class EmitTests(unittest.TestCase):
    def test_log_trn_and_rst_append_to_chain_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            _write_specs(tmpdir)
            trn = tmpdir / "player1.trn"
            rst = tmpdir / "player1.rst"
            _build_trn(trn)
            _ship_rst(rst)

            original = turnlog.CHAIN_LOG
            turnlog.CHAIN_LOG = tmpdir / "turn_chain.log"
            try:
                turnlog.log_rst(rst, "входящий RST")
                turnlog.log_trn(trn, "исходящий TRN", spec_dir=tmpdir, race=1)
            finally:
                turnlog.CHAIN_LOG = original

            text = (tmpdir / "turn_chain.log").read_text(encoding="utf-8")
            self.assertIn("входящий RST", text)
            self.assertIn("исходящий TRN", text)
            self.assertIn("HANSA", text)
            self.assertIn("T75 D135 M46 mc650", text)


if __name__ == "__main__":
    unittest.main()
