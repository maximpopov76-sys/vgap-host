"""Unit tests for the binary VGA Planets record layouts."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from vgap_host import formats as F


class RecordSizeTests(unittest.TestCase):
    def test_record_sizes(self):
        self.assertEqual(F.PLANET_STRUCT.size, 85)
        self.assertEqual(F.BASE_STRUCT.size, 156)
        self.assertEqual(F.SHIP_STRUCT.size, 107)
        self.assertEqual(F.MINE_STRUCT.size, 12)
        self.assertEqual(F.XYPLAN_RECORD.size, 6)
        self.assertEqual(F.SHIPXY_RECORD.size, 8)
        self.assertEqual(F.STORM_STRUCT.size, 16)
        self.assertEqual(F.GEN_HST_STRUCT.size, 288)
        self.assertEqual(F.GREY_HST_SIZE, 1844)

    def test_file_sizes_match_original(self):
        self.assertEqual(2 + 500 * F.PLANET_STRUCT.size, 42502)
        self.assertEqual(2 + 500 * F.BASE_STRUCT.size + 2, 78004)
        self.assertEqual(2 + 500 * F.SHIP_STRUCT.size, 53502)
        self.assertEqual(500 * F.MINE_STRUCT.size, 6000)
        self.assertEqual(500 * F.XYPLAN_RECORD.size, 3000)
        self.assertEqual(500 * F.SHIPXY_RECORD.size, 4000)


class RoundTripTests(unittest.TestCase):
    def test_planet_roundtrip(self):
        planet = F.Planet(
            pNum=3, Id=42, fCode=b"123", mines=10, factories=20, SDI=5,
            eleN=1, eleT=2, eleD=3, eleM=4, eleC=5, eleS=6, money=7,
            resN=100, resT=200, resD=300, resM=400,
            easyN=20, easyT=30, easyD=40, easyM=50,
            taxC=6, taxN=1, happinessC=80, happinessN=90, SPI=2,
            native=1000, species=4, climate=55, bStarbase=1,
        )
        decoded = F.Planet.unpack(planet.pack())
        self.assertEqual(decoded.pack(), planet.pack())

    def test_ship_roundtrip(self):
        ship = F.Ship(
            ID=1, pNum=2, fCode=b"007", warp=9, xWay=100, yWay=200,
            xShip=1000, yShip=2000, eng=4, hull=7, weapon=3, wbanks=2,
            bays=1, tube=2, torp=5, tbanks=1, mission=6, enemy=0, tow=0,
            damage=3, crew=10, col=1, nm=b"Test", eleN=1, eleT=2,
            eleD=3, eleM=4, eleS=5, unN=0, unT=0, unD=0, unM=0, unCol=0,
            unS=0, unplanet=0, transN=0, transT=0, transD=0, transM=0,
            transC=0, transS=0, transtarget=0, iTarget=0, cash=0,
        )
        decoded = F.Ship.unpack(ship.pack())
        self.assertEqual(decoded.pack(), ship.pack())

    def test_base_roundtrip(self):
        base = F.Base(ID=5, pNum=2, defense=10, techE=3, techH=4,
                      techW=5, techT=6, storeE=[1] * 9, storeH=[2] * 20,
                      storeW=[3] * 10, storeT=[4] * 10,
                      storeTorps=[5] * 10, storeF=7)
        decoded = F.Base.unpack(base.pack())
        self.assertEqual(decoded.pack(), base.pack())

    def test_mine_roundtrip(self):
        mine = F.Mine(X=100, Y=200, R=50, Z=1, W=2)
        self.assertEqual(F.Mine.unpack(mine.pack()).pack(), mine.pack())


class FileCodecTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_gen_hst_size(self):
        path = self.dir / "gen.hst"
        F.write_gen_hst(path)
        self.assertEqual(path.stat().st_size, 288)
        raw = path.read_bytes()
        self.assertEqual(struct.unpack_from("<11H", raw, 46), (1,) * 11)

    def test_grey_hst_size(self):
        path = self.dir / "grey.hst"
        F.write_grey_hst(path)
        self.assertEqual(path.stat().st_size, 1844)

    def test_turn_hst_roundtrip(self):
        path = self.dir / "nextturn.hst"
        F.write_turn_hst(path, 42)
        self.assertEqual(path.stat().st_size, 20)
        self.assertEqual(F.read_turn_number(path), 42)

    def test_planet_file_size(self):
        path = self.dir / "pdata.hst"
        F.write_planet_file(path, [F.Planet() for _ in range(500)])
        self.assertEqual(path.stat().st_size, 42502)
        self.assertEqual(len(F.read_planet_file(path)), 500)

    def test_ship_file_size(self):
        path = self.dir / "ship.hst"
        F.write_ship_file(path, [F.Ship() for _ in range(500)])
        self.assertEqual(path.stat().st_size, 53502)
        self.assertEqual(len(F.read_ship_file(path)), 500)


if __name__ == "__main__":
    unittest.main()
