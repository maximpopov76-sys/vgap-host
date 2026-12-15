"""Tests for the VPA database / UTIL stream reader (``bots.tools.vpadb``).

Synthetic files are built byte by byte from the documented layout.  The
optional integration test runs only when ``VPADB_BASES_DIR`` points at a
directory with real databases (for example an unpacked copy of the DOS_F
collection); no multi-megabyte data is committed.
"""

from __future__ import annotations

import os
import struct
import unittest
from pathlib import Path

from bots.tools import vpadb

MAGIC = b"VPA Database\r\n"
STAMP = b"01-02-200012:34:56"


# ---------------------------------------------------------------------------
# synthetic builders
# ---------------------------------------------------------------------------

def dblock(tag: bytes, number: int, payload: bytes) -> bytes:
    return tag + struct.pack("<IH", len(payload), number) + payload


def turn(number: int, blocks: tuple[bytes, ...] = (), stamp: bytes = STAMP,
         scores: list[int] | None = None) -> bytes:
    payload = b"".join(blocks)
    score = scores if scores is not None else [0] * 44
    return (b"TURN" + struct.pack("<IH", len(payload), number)
            + stamp.ljust(18, b"\x00") + struct.pack("<44h", *score)
            + payload)


def database(*turns: bytes, version: int = 6) -> bytes:
    return MAGIC + bytes([version]) + b"".join(turns)


def planet(pid: int, *, owner: int = 3, mines: int = 10,
           climate: int = 50, colonists: int = 1000) -> bytes:
    rec = bytearray(87)
    struct.pack_into("<h", rec, 0, 1)          # when0
    struct.pack_into("<h", rec, 2, 2)          # when
    struct.pack_into("<h", rec, 4, owner)
    rec[6:9] = b"123"                          # fcode
    struct.pack_into("<h", rec, 9, mines)
    struct.pack_into("<i", rec, 31, colonists)
    struct.pack_into("<h", rec, 83, climate)
    return struct.pack("<h", pid) + bytes(rec)


def base(pid: int, *, owner: int = 4, defense: int = 10) -> bytes:
    rec = bytearray(154)
    struct.pack_into("<h", rec, 0, owner)
    struct.pack_into("<h", rec, 2, defense)
    struct.pack_into("<h", rec, 132, 5)         # fighters
    return struct.pack("<h", pid) + bytes(rec)


def ship(sid: int, *, owner: int = 3, name: str = "Enterprise",
         warp: int = 5) -> bytes:
    rec = bytearray(121)
    struct.pack_into("<h", rec, 2, owner)
    rec[4:7] = b"123"
    struct.pack_into("<h", rec, 7, warp)
    rec[45:45 + len(name)] = name.encode("ascii")
    return struct.pack("<h", sid) + bytes(rec)


def pack_message(text: str) -> bytes:
    return bytes((ord(ch) + 13) & 0xFF if ch != "\n" else 26 for ch in text)


def imsg_block(messages: list[str]) -> bytes:
    headers = b""
    data = b""
    for text in messages:
        raw = pack_message(text)
        offset = 6 * len(messages) + len(data) + 3
        headers += struct.pack("<IH", offset, len(raw))
        data += raw
    return dblock(b"IMSG", len(messages), headers + data)


def omsg_block(slots: list[tuple[int, int] | None]) -> bytes:
    headers = b""
    data = b""
    for slot in slots:
        if slot is None:
            headers += struct.pack("<IHhh", 0, 0, 0, 0)
        else:
            sender, text = slot
            raw = pack_message(text)
            offset = 10 * len(slots) + len(data) + 3
            headers += struct.pack("<IHhh", offset, len(raw), sender, 1)
            data += raw
    return dblock(b"OMSG", len(slots), headers + data)


def util_record(rtype: int, payload: bytes) -> bytes:
    return struct.pack("<hH", rtype, len(payload)) + payload


def util_control(*, turn: int = 7, player: int = 3,
                 game: str = "TESTOK") -> bytes:
    payload = (b"05-06-200020:49:59" + struct.pack("<hhBB", turn, player, 3, 2)
               + struct.pack("<8i", *range(8))
               + game.encode("ascii").ljust(32, b"\x00") + b" ")
    assert len(payload) == 89
    return util_record(13, payload)


# ---------------------------------------------------------------------------
# container tests
# ---------------------------------------------------------------------------

class ContainerTests(unittest.TestCase):
    def test_minimal_database(self):
        db = vpadb.VpaDB(database(turn(1)))
        turns = db.parse()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].number, 1)
        self.assertEqual(turns[0].stamp, STAMP.decode())
        self.assertEqual(len(turns[0].scores), 11)
        self.assertEqual(db.version, 6)

    def test_scores_are_little_endian(self):
        scores = [0] * 44
        scores[0:4] = [11, 12, 13, 14]       # race 1: planets/combat/freight/bases
        scores[4:8] = [21, 22, 23, 24]       # race 2
        db = vpadb.VpaDB(database(turn(1, scores=scores)))
        t = db.parse()[0]
        self.assertEqual(t.scores[0], vpadb.Score(11, 12, 13, 14))
        self.assertEqual(t.scores[1], vpadb.Score(21, 22, 23, 24))

    def test_no_stamp(self):
        db = vpadb.VpaDB(database(turn(1, stamp=b"\x00")))
        self.assertEqual(db.parse()[0].stamp, "")

    def test_multiple_turns(self):
        db = vpadb.VpaDB(database(turn(1), turn(2), turn(5)))
        self.assertEqual([t.number for t in db.parse()], [1, 2, 5])

    def test_bad_magic(self):
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(b"not a vpa db" + b"\x00" * 8).parse()

    def test_bad_version(self):
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(database(turn(1), version=5)).parse()

    def test_truncated_turn_header(self):
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(MAGIC + b"\x06" + b"TURN\x01").parse()

    def test_turn_size_past_eof(self):
        bad = turn(1)[:0] + turn(1)[:4] + struct.pack("<IH", 9999, 1) + \
            turn(1)[10:]
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(database(bad)).parse()

    def test_block_size_past_turn_end(self):
        bad = dblock(b"PLAN", 1, b"\x00" * 89)
        bad = bad[:4] + struct.pack("<I", 1000) + bad[8:]
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(database(turn(1, (bad,)))).parse()

    def test_trailing_bytes(self):
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(database(turn(1)) + b"junk").parse()

    def test_unknown_tag_skipped_by_size(self):
        known = dblock(b"PLAN", 1, planet(1))
        unknown = dblock(b"ZZZZ", 3, b"abcde")
        after = dblock(b"BASE", 1, base(1))
        db = vpadb.VpaDB(database(turn(1, (known, unknown, after))))
        t = db.parse()[0]
        self.assertEqual([b.tag for b in t.blocks], ["PLAN", "ZZZZ", "BASE"])
        self.assertEqual(db.unknown_tags["ZZZZ"], 1)
        self.assertEqual(len(t.blocks[0].records), 1)

    def test_turn_not_increasing_is_warning_not_error(self):
        db = vpadb.VpaDB(database(turn(2), turn(1)))
        db.parse()
        self.assertEqual(db.warning_counts["turn-not-increasing"], 1)

    def test_recover_scans_past_corrupt_block(self):
        first = dblock(b"PLAN", 1, planet(1))
        garbage = b"\xde\xad\xbe\xef" * 16
        second = dblock(b"BASE", 1, base(1))
        data = database(turn(1, (first, garbage, second)))
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.VpaDB(data).parse()
        db = vpadb.VpaDB(data, recover=True)
        t = db.parse()[0]
        self.assertEqual([b.tag for b in t.blocks], ["PLAN", "BASE"])
        self.assertEqual(db.warning_counts["recovered-block-scan"], 1)


# ---------------------------------------------------------------------------
# entity / block tests
# ---------------------------------------------------------------------------

class EntityTests(unittest.TestCase):
    def _turn(self, *blocks: bytes) -> vpadb.Turn:
        return vpadb.VpaDB(database(turn(1, blocks))).parse()[0]

    def test_planet_fields(self):
        t = self._turn(dblock(b"PLAN", 1, planet(42, owner=5, mines=17,
                                                     climate=82,
                                                     colonists=12345)))
        rec = t.blocks[0].records[0]
        self.assertEqual(rec.id, 42)
        self.assertEqual(rec.fields["owner"], 5)
        self.assertEqual(rec.fields["mines"], 17)
        self.assertEqual(rec.fields["climate"], 82)
        self.assertEqual(rec.fields["colonists"], 12345)
        self.assertEqual(rec.fields["fcode"], "123")

    def test_base_fields(self):
        t = self._turn(dblock(b"BASE", 1, base(7, owner=9, defense=33)))
        rec = t.blocks[0].records[0]
        self.assertEqual(rec.id, 7)
        self.assertEqual(rec.fields["owner"], 9)
        self.assertEqual(rec.fields["defense"], 33)
        self.assertEqual(rec.fields["fighters"], 5)
        self.assertEqual(len(rec.fields["HH"]), 20)

    def test_ship_fields(self):
        t = self._turn(dblock(b"SHIP", 1, ship(99, owner=2, warp=7)))
        rec = t.blocks[0].records[0]
        self.assertEqual(rec.id, 99)
        self.assertEqual(rec.fields["owner"], 2)
        self.assertEqual(rec.fields["warp"], 7)
        self.assertEqual(rec.fields["name"], "Enterprise")

    def test_size_mismatch_warns_and_uses_size_over_count(self):
        payload = planet(1) + b"\x00"       # 90 bytes for one record
        db = vpadb.VpaDB(database(turn(1, (dblock(b"PLAN", 1, payload),))))
        t = db.parse()[0]
        self.assertEqual(db.warning_counts["size-mismatch"], 1)
        self.assertEqual(len(t.blocks[0].records), 1)

    def test_id_out_of_range_and_duplicate_warn(self):
        payload = planet(0) + planet(0)
        db = vpadb.VpaDB(database(turn(1, (dblock(b"PLAN", 2, payload),))))
        db.parse()
        self.assertEqual(db.warning_counts["id-out-of-range"], 2)
        self.assertEqual(db.warning_counts["duplicate-id"], 1)

    def test_epln(self):
        payload = b"".join(
            struct.pack("<hBB", i, 3 if i < 10 else 0, 128 if i == 0 else 1)
            for i in range(500))
        t = self._turn(dblock(b"EPLN", 500, payload))
        data = t.blocks[0].data
        self.assertEqual(data["count"], 500)
        self.assertEqual(data["bases"], 1)
        self.assertEqual(data["owners"][3], 10)
        self.assertNotIn("entries", data)

    def test_epln_full_arrays(self):
        payload = b"".join(struct.pack("<hBB", i, 0, 0) for i in range(500))
        db = vpadb.VpaDB(database(turn(1, (dblock(b"EPLN", 500, payload),))),
                         full_arrays=True)
        self.assertEqual(len(db.parse()[0].blocks[0].data["entries"]), 500)

    def test_npln_xypl_pexp_sexp_bldq(self):
        npln = bytes([1, 2, 0, 4]) + b"\x00" * 496
        xypl = b"".join(struct.pack("<2h", i, i + 1) for i in range(500))
        pexp = bytes([1, 255]) + b"\x00" * 498
        sexp = bytes([2]) + b"\x00" * 998
        bldq = struct.pack("<501h", *([0] * 500 + [7]))
        t = self._turn(
            dblock(b"NPLN", 500, npln),
            dblock(b"XYPL", 500, xypl),
            dblock(b"PEXP", 0, pexp),
            dblock(b"SEXP", 0, sexp),
            dblock(b"BLDQ", 0, bldq),
        )
        blocks = {bl.tag: bl for bl in t.blocks}
        self.assertEqual(blocks["NPLN"].data["nonzero"], 3)
        self.assertEqual(blocks["XYPL"].data["count"], 500)
        self.assertEqual(blocks["PEXP"].data["count"], 500)
        self.assertEqual(blocks["PEXP"].data["min"], -1)
        self.assertEqual(blocks["SEXP"].data["count"], 999)
        self.assertEqual(blocks["BLDQ"].data["nonzero"], 1)

    def test_mark(self):
        marks = b"\x00" * (2 * 12)
        t = self._turn(dblock(b"MARK", 2, marks + b"hello"))
        self.assertEqual(t.blocks[0].data["count"], 2)
        self.assertEqual(t.blocks[0].data["text"], "hello")

    def test_vers_phst_pass_pbps_vcrs_msgo(self):
        t = self._turn(
            dblock(b"VERS", 351, b""),
            dblock(b"PHST", 0, b"4.6"),
            dblock(b"PASS", 0, b"\x00" * 20),
            dblock(b"PBPS", 0, struct.pack("<11h", *range(11))),
            dblock(b"VCRS", 2, b"\x00" * 200),
            dblock(b"MSGO", 2, struct.pack("<2I", 5, 6)),
        )
        blocks = {bl.tag: bl for bl in t.blocks}
        self.assertEqual(blocks["VERS"].data["build"], 351)
        self.assertEqual(blocks["PHST"].data["version"], "4.6")
        self.assertEqual(blocks["PASS"].data["size"], 20)
        self.assertEqual(blocks["PBPS"].data["values"], list(range(11)))
        self.assertEqual(blocks["VCRS"].data["count"], 2)
        self.assertEqual(blocks["MSGO"].data["offsets"], [5, 6])


class MessageTests(unittest.TestCase):
    def test_incoming_message_text(self):
        db = vpadb.VpaDB(database(turn(1, (imsg_block(["Hello", "Second\nline"]),))))
        t = db.parse()[0]
        msgs = t.blocks[0].messages
        self.assertEqual(len(msgs), 2)
        self.assertTrue(all(m.valid for m in msgs))
        self.assertEqual(msgs[0].text, "Hello")
        self.assertEqual(msgs[1].text, "Second\nline")

    def test_incoming_message_headers_do_not_overlap_data(self):
        block = imsg_block(["abc"])
        payload = block[10:]
        offset, length = struct.unpack_from("<IH", payload, 0)
        self.assertEqual(offset, 6 + 3)

    def test_outgoing_invalid_slot_is_skipped(self):
        db = vpadb.VpaDB(database(turn(1, (
            omsg_block([None, (7, "Hi there")]),))))
        t = db.parse()[0]
        msgs = t.blocks[0].messages
        self.assertFalse(msgs[0].valid)
        self.assertTrue(msgs[1].valid)
        self.assertEqual(msgs[1].sender, 7)
        self.assertEqual(msgs[1].text, "Hi there")
        self.assertEqual(db.warning_counts["invalid-message-slot"], 1)


# ---------------------------------------------------------------------------
# UTIL stream tests
# ---------------------------------------------------------------------------

class UtilTests(unittest.TestCase):
    def test_control_and_end(self):
        data = util_control() + util_record(30, b"")
        stream = vpadb.parse_util(data)
        self.assertEqual(len(stream.records), 2)
        control = stream.records[0].data
        self.assertEqual(control["turn"], 7)
        self.assertEqual(control["player"], 3)
        self.assertEqual(control["game"], "TESTOK")
        self.assertEqual(control["major"], 3)
        self.assertEqual(stream.type_counts, {13: 1, 30: 1})
        self.assertEqual(stream.remainder, 0)

    def test_unknown_type_skipped_by_rsize(self):
        data = util_record(99, b"x" * 11) + util_record(0, b"\x00" * 22)
        stream = vpadb.parse_util(data)
        self.assertEqual([r.rtype for r in stream.records], [99, 0])
        self.assertEqual(stream.records[0].rsize, 11)

    def test_queue_entries(self):
        payload = b"".join(struct.pack("<hhhi", i, 20 + i, i, i * 100)
                           for i in range(3))
        stream = vpadb.parse_util(util_record(39, payload))
        self.assertEqual(len(stream.records[0].data["entries"]), 3)

    def test_truncated_record_strict(self):
        data = util_record(0, b"\x00" * 4)[:-2]
        with self.assertRaises(vpadb.VpaDbError):
            vpadb.parse_util(data)

    def test_truncated_record_lenient(self):
        data = util_record(0, b"\x00" * 4)[:-2]
        stream = vpadb.parse_util(data, strict=False)
        self.assertEqual(stream.records, [])
        self.assertTrue(stream.warnings)

    def test_trailing_bytes(self):
        stream = vpadb.parse_util(util_control() + b"\x01\x02",
                                  strict=False)
        self.assertEqual(stream.remainder, 2)


# ---------------------------------------------------------------------------
# optional integration test on real data
# ---------------------------------------------------------------------------

class RealDataTests(unittest.TestCase):
    """Runs only when VPADB_BASES_DIR points at real (unpacked) bases."""

    @unittest.skipUnless(os.environ.get("VPADB_BASES_DIR"),
                         "VPADB_BASES_DIR not set")
    def test_parse_collection(self):
        root = Path(os.environ["VPADB_BASES_DIR"])
        dbs = sorted(root.rglob("VPA*.DB"))
        self.assertTrue(dbs, f"no VPA*.DB under {root}")
        parsed = 0
        for path in dbs:
            # recover=True tolerates the few known-corrupt files in the
            # DOS_F collection while still checking every boundary.
            db = vpadb.VpaDB(path, recover=True)
            db.parse()
            self.assertTrue(db.turns, path)
            parsed += 1
        self.assertEqual(parsed, len(dbs))

        utils = sorted(root.rglob("UTIL*.DAT")) + sorted(root.rglob("util*.dat"))
        for path in utils:
            stream = vpadb.parse_util(path)
            self.assertEqual(stream.remainder, 0, path)


if __name__ == "__main__":
    unittest.main()
