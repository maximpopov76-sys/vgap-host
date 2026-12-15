"""Tests for applying TRN orders to the client ``.DAT`` files."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bots.tools import vpa_dat_orders  # noqa: E402
from vgap_bot.model import TrnCommand, TrnFile, TrnFooter, TrnHeader  # noqa: E402
from vgap_bot.trn import write_trn  # noqa: E402
from vgap_host.formats import Base, Planet, Ship  # noqa: E402

TAIL = bytes(range(10))


def write_dat(path: Path, records: list[bytes]) -> Path:
    data = struct.pack("<h", len(records)) + b"".join(records) + TAIL
    path.write_bytes(data)
    return path


def read_dat(path: Path, record_size: int, id_offset: int) -> dict[int, bytes]:
    raw = path.read_bytes()
    count = struct.unpack_from("<h", raw, 0)[0]
    out = {}
    for index in range(count):
        start = 2 + index * record_size
        record = raw[start:start + record_size]
        out[struct.unpack_from("<h", record, id_offset)[0]] = record
    return out


def make_trn(race: int = 1, commands: list[TrnCommand] | None = None) -> TrnFile:
    return TrnFile(
        header=TrnHeader(
            player=race,
            timestamp=b"12-13-202612:00:00",
            time_checksum=1,
        ),
        commands=commands or [],
        footer=TrnFooter(),
    )


class DatRoundTripTests(unittest.TestCase):
    def test_read_write_preserves_records_and_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            planet = Planet(pNum=1, Id=17, mines=10, factories=20)
            path = write_dat(Path(tmp) / "PDATA1.DAT", [planet.pack()])
            dat = vpa_dat_orders.DatFile.read(path, "planet")
            self.assertEqual(dat.order, [17])
            self.assertEqual(dat.tail, TAIL)
            dat.records[17][9:11] = (99).to_bytes(2, "little")  # factories
            dat.write()
            again = vpa_dat_orders.DatFile.read(path, "planet")
            self.assertEqual(again.tail, TAIL)
            self.assertEqual(Planet.unpack(again.records[17]).factories, 99)

    def test_truncated_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "PDATA1.DAT"
            path.write_bytes(struct.pack("<h", 2) + b"\x00" * 10)
            with self.assertRaises(vpa_dat_orders.DatError):
                vpa_dat_orders.DatFile.read(path, "planet")


class ApplyTests(unittest.TestCase):
    def test_planet_orders_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_dat(client / "PDATA1.DAT", [Planet(pNum=1, Id=17).pack()])
            trn = make_trn(commands=[
                TrnCommand.chars(0x15, 17, b"AB1"),      # friendly code
                TrnCommand.words(0x16, 17, 42),          # mines
                TrnCommand.long(0x1D, 17, 1234),         # colonists
                TrnCommand(code=0x22, target_id=17),     # build starbase flag
            ])
            counters = vpa_dat_orders.apply_trn(trn, client)
            self.assertEqual(counters["planet"], 4)
            record = read_dat(client / "PDATA1.DAT", 85, 2)[17]
            planet = Planet.unpack(record)
            self.assertEqual(planet.fCode, b"AB1")
            self.assertEqual(planet.mines, 42)
            self.assertEqual(planet.eleC, 1234)
            self.assertEqual(planet.bStarbase, 1)

    def test_base_and_ship_orders_are_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            base = Base(ID=17, pNum=1)
            write_dat(client / "BDATA1.DAT", [base.pack()])
            ship = Ship(ID=5, pNum=1)
            write_dat(client / "SHIP1.DAT", [ship.pack()])
            trn = make_trn(commands=[
                TrnCommand.words(0x28, 17, 77),                    # base defense
                TrnCommand.words(0x35, 17, 3, 4, 5, 6, 7, 8, 9),   # build queue
                TrnCommand.words(0x02, 5, 9),                      # ship warp
                TrnCommand.words(0x03, 5, 1200, 1400),             # waypoint
                TrnCommand.words(0x08, 5, 1, 2, 3, 4, 5, 6, 17),   # unload to planet
            ])
            counters = vpa_dat_orders.apply_trn(trn, client)
            self.assertEqual((counters["base"], counters["ship"]), (2, 3))
            stored_base = Base.unpack(read_dat(client / "BDATA1.DAT", 156, 0)[17])
            self.assertEqual(stored_base.defense, 77)
            self.assertEqual(
                (stored_base.makeshipH, stored_base.makeshipE,
                 stored_base.makeshipW, stored_base.makeshipWc,
                 stored_base.makeshipT, stored_base.makeshipTc,
                 stored_base.makeshipFc),
                (3, 4, 5, 6, 7, 8, 9),
            )
            stored_ship = Ship.unpack(read_dat(client / "SHIP1.DAT", 107, 0)[5])
            self.assertEqual(stored_ship.warp, 9)
            self.assertEqual((stored_ship.xWay, stored_ship.yWay), (1200, 1400))
            self.assertEqual(
                (stored_ship.unN, stored_ship.unT, stored_ship.unD,
                 stored_ship.unM, stored_ship.unCol, stored_ship.unS,
                 stored_ship.unplanet),
                (1, 2, 3, 4, 5, 6, 17),
            )

    def test_missing_target_and_ignored_orders_are_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_dat(client / "SHIP1.DAT", [Ship(ID=5, pNum=1).pack()])
            trn = make_trn(commands=[
                TrnCommand.words(0x02, 999, 5),       # no such ship
                TrnCommand.words(0x3C, 0, 1, 2),      # message
                TrnCommand.words(0x3D, 0, 1, 2),      # password
            ])
            counters = vpa_dat_orders.apply_trn(trn, client)
            self.assertEqual(counters["missing"], 1)
            self.assertEqual(counters["ignored"], 2)
            self.assertEqual(counters["ship"], 0)

    def test_short_payload_writes_only_complete_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_dat(client / "SHIP1.DAT", [Ship(ID=5, pNum=1).pack()])
            trn = make_trn(commands=[
                TrnCommand(code=0x03, target_id=5,
                           payload=(1200).to_bytes(2, "little")),
            ])
            counters = vpa_dat_orders.apply_trn(trn, client)
            self.assertEqual(counters["ship"], 1)
            stored = Ship.unpack(read_dat(client / "SHIP1.DAT", 107, 0)[5])
            self.assertEqual((stored.xWay, stored.yWay), (1200, 0))

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            path = write_dat(client / "PDATA1.DAT", [Planet(pNum=1, Id=17).pack()])
            before = path.read_bytes()
            trn = make_trn(commands=[TrnCommand.words(0x16, 17, 42)])
            counters = vpa_dat_orders.apply_trn(trn, client, dry_run=True)
            self.assertEqual(counters["planet"], 1)
            self.assertEqual(path.read_bytes(), before)

    def test_apply_turn_reads_every_trn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "client"
            client.mkdir()
            write_dat(client / "PDATA1.DAT", [Planet(pNum=1, Id=17).pack()])
            write_dat(client / "PDATA2.DAT", [Planet(pNum=2, Id=48).pack()])
            trn_dir = root / "turns" / "t001" / "trn"
            trn_dir.mkdir(parents=True)
            for race, planet_id in ((1, 17), (2, 48)):
                write_trn(
                    trn_dir / f"player{race}.trn",
                    make_trn(race, [TrnCommand.words(0x16, planet_id, race * 10)]),
                    fizz=b"\x00" * 204,
                )
            result = vpa_dat_orders.apply_turn(client, root / "turns", 1)
            self.assertEqual(sorted(result), [1, 2])
            self.assertEqual(
                Planet.unpack(read_dat(client / "PDATA1.DAT", 85, 2)[17]).mines, 10)
            self.assertEqual(
                Planet.unpack(read_dat(client / "PDATA2.DAT", 85, 2)[48]).mines, 20)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
