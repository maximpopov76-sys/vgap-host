"""Tests for merging TRN bot orders into an aggregated VPA database."""

from __future__ import annotations

import struct
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bots.tools import vpa_actions  # noqa: E402
from bots.tools.vpadb import DB_HEAD_LEN, TURN_HEADER_SIZE, VpaDB  # noqa: E402
from vgap_bot.model import TrnCommand, TrnFile, TrnFooter, TrnHeader  # noqa: E402
from vgap_bot.trn import write_trn  # noqa: E402


def make_trn(path: Path, race: int = 1, turn: int = 1) -> Path:
    trn = TrnFile(
        header=TrnHeader(
            player=race,
            timestamp=b"12-13-202612:00:00",
            time_checksum=turn,
        ),
        commands=[
            TrnCommand.words(0x04, 5, 6),            # mission 6
            TrnCommand.words(0x03, 5, 1200, 1400),   # waypoint
            TrnCommand.words(0x02, 5, 7),            # speed 7
            TrnCommand.chars(0x15, 401, b"PB1"),     # planet friendly code
        ],
        footer=TrnFooter(),
    )
    write_trn(path, trn, fizz=b"\x00" * 204)
    return path


def minimal_db(path: Path, turns: tuple[int, ...] = (1, 2)) -> Path:
    data = bytearray(b"VPA Database\r\n\x06")
    for number in turns:
        header = (
            b"TURN"
            + struct.pack("<IH", 0, number)
            + b"\x00" * 18
            + b"\x00" * 88
        )
        assert len(header) == TURN_HEADER_SIZE
        data += header
    path.write_bytes(bytes(data))
    return path


class DecodeTests(unittest.TestCase):
    def test_decode_known_commands(self):
        mission = vpa_actions.decode_command(0x04, 5, (6).to_bytes(2, "little"))
        self.assertEqual(mission["command"], "mission")
        self.assertEqual(mission["kind"], "ship")
        self.assertEqual(mission["id"], 5)
        self.assertEqual(mission["value"], [6])

        fcode = vpa_actions.decode_command(0x15, 401, b"PB1")
        self.assertEqual(fcode["kind"], "planet")
        self.assertEqual(fcode["value"], "PB1")

        cargo = vpa_actions.decode_command(0x1A, 401, (99).to_bytes(4, "little"))
        self.assertEqual(cargo["command"], "cargo_tritanium")
        self.assertEqual(cargo["value"], 99)

    def test_trn_orders_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_trn(Path(tmp) / "player1.trn")
            orders = vpa_actions.trn_orders(path)
        self.assertEqual([order["command"] for order in orders],
                         ["mission", "waypoint", "speed", "planet_fcode"])
        self.assertEqual(orders[1]["value"], [1200, 1400])


class MergeTests(unittest.TestCase):
    def test_merge_appends_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = minimal_db(Path(tmp) / "VPA1.DB")
            actions = {
                1: {1: [{"kind": "ship", "id": 5, "code": 4,
                         "command": "mission", "value": [6]}]},
                2: {1: [{"kind": "ship", "id": 5, "code": 2,
                         "command": "speed", "value": [7]}]},
            }
            written = vpa_actions.merge_actions(db, actions)
            self.assertEqual(written, {1: 1, 2: 1})

            parsed = VpaDB(db)
            parsed.parse()
            self.assertEqual([turn.number for turn in parsed.turns], [1, 2])
            self.assertEqual(
                [block.tag for block in parsed.turns[0].blocks], ["ORDR"]
            )
            # The action block is the only payload, so the turn size grew.
            self.assertGreater(parsed.turns[0].size, 0)

            back = vpa_actions.read_actions(db)
            self.assertEqual(back[1]["races"]["1"][0]["command"], "mission")
            self.assertEqual(back[2]["races"]["1"][0]["value"], [7])

    def test_merge_is_idempotent_and_replace_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = minimal_db(Path(tmp) / "VPA1.DB", turns=(1,))
            first = {1: {1: [{"command": "speed", "value": [2]}]}}
            self.assertEqual(vpa_actions.merge_actions(db, first), {1: 1})
            size_once = db.stat().st_size

            self.assertEqual(vpa_actions.merge_actions(db, first), {})
            self.assertEqual(db.stat().st_size, size_once)

            second = {1: {1: [{"command": "speed", "value": [8]}]}}
            self.assertEqual(
                vpa_actions.merge_actions(db, second, replace=True), {1: 1}
            )
            parsed = VpaDB(db)
            parsed.parse()
            tags = [block.tag for block in parsed.turns[0].blocks]
            self.assertEqual(tags.count("ORDR"), 1)
            self.assertEqual(
                vpa_actions.read_actions(db)[1]["races"]["1"][0]["value"], [8]
            )

    def test_collect_from_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            turns = Path(tmp) / "turns"
            trn_dir = turns / "t001" / "trn"
            trn_dir.mkdir(parents=True)
            make_trn(trn_dir / "player1.trn", race=1, turn=1)
            make_trn(trn_dir / "player7.trn", race=7, turn=1)
            collected = vpa_actions.collect_from_directory(turns)
            self.assertEqual(set(collected), {1})
            self.assertEqual(set(collected[1]), {1, 7})
            self.assertEqual(len(collected[1][1]), 4)

    def test_collect_from_tarball(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            trn_dir = base / "turns" / "t003" / "trn"
            trn_dir.mkdir(parents=True)
            make_trn(trn_dir / "player1.trn", turn=3)
            archive = base / "turns.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(trn_dir, arcname="turns/t003/trn")
            collected = vpa_actions.collect_from_tarball(archive)
            self.assertEqual(set(collected), {3})
            self.assertEqual(set(collected[3]), {1})

    def test_read_actions_filter_by_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = minimal_db(Path(tmp) / "VPA1.DB", turns=(1,))
            vpa_actions.merge_actions(
                db,
                {1: {
                    1: [{"command": "speed", "value": [2]}],
                    7: [{"command": "speed", "value": [3]}],
                }},
            )
            only7 = vpa_actions.read_actions(db, race=7)
            self.assertEqual(set(only7[1]["races"]), {"7"})
            summary = vpa_actions.read_actions_summary(db)
            self.assertEqual(summary["turns"][0]["total"], 2)
            self.assertEqual(summary["turns"][0]["counts"], {"1": 1, "7": 1})


if __name__ == "__main__":
    unittest.main()
