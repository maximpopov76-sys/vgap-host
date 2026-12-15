"""Tests for the arena Tim's score module (``bots.arena.score``).

All data is synthetic or an inline fixture, so the tests do not depend on
the mutable game databases under ``clients/`` or ``games/``.
"""

from __future__ import annotations

import contextlib
import io
import struct
import tempfile
import unittest
from pathlib import Path

from bots.arena import score as arena
from vgap_bot.rst import parse_rst_bytes


# ---------------------------------------------------------------------------
# fixture builders
# ---------------------------------------------------------------------------

MAGIC = b"VPA Database\r\n"
STAMP = b"01-02-200012:34:56"

#: One real turn (G1, turn 63) as (planets, combat_ships, freighters, bases).
FIXTURE_RACES = [
    (4, 2, 2, 1), (1, 62, 0, 1), (3, 2, 57, 1), (4, 1, 52, 1),
    (5, 49, 6, 3), (6, 20, 5, 2), (2, 28, 1, 2), (2, 38, 9, 1),
    (4, 42, 1, 2), (1, 60, 0, 1), (4, 49, 1, 1),
]
FIXTURE_TOTALS = [182, 750, 227, 222, 906, 505, 541, 529, 701, 730, 651]

#: PHost score.log for the same turn (race order is by score).
SCORE_LOG_FIXTURE = """\
                              STAR      CAPITAL
  RACE       SCORE    PLANETS  BASES     SHIPS     FREIGHTERS
 Privateer    906      5        3         49        6
 Lizard       750      1        1         62        0
 Rebel        730      1        1         60        0
 Robotic      701      4        2         42        1
 Colonial     651      4        1         49        1
 Crystalline  541      2        2         28        1
 Empire       529      2        1         38        9
 Cyborg       505      6        2         20        5
 Bird Man     227      3        1         2         57
 Fascist      222      4        1         1         52
 Fed          182      4        1         2         2
"""


def flat(races: list[tuple[int, int, int, int]]) -> list[int]:
    return [value for race in races for value in race]


def turn_bytes(number: int, races: list[tuple[int, int, int, int]]) -> bytes:
    payload = b""
    return (
        b"TURN"
        + struct.pack("<IH", len(payload), number)
        + STAMP.ljust(18, b"\x00")
        + struct.pack("<44h", *flat(races))
        + payload
    )


def database(*turns: bytes) -> bytes:
    return MAGIC + bytes([6]) + b"".join(turns)


def rst_bytes(
    races: list[tuple[int, int, int, int]], *, turn: int = 7, player: int = 3
) -> bytes:
    """Build a minimal RST: 32-byte header + general-data section only."""
    general = struct.pack(
        "<18s44HH20s3iHH",
        STAMP, *flat(races), player, b"", 0, 0, 0, turn, 0,
    )
    header = struct.pack("<8I", 0, 0, 0, 0, 0, 0, 33, 0)
    return header + general


def race_names_bytes(names: list[str]) -> bytes:
    assert len(names) == 11
    head = b"".join(name.encode("cp866").ljust(30, b"\x00") for name in names)
    tail = b"".join(name.encode("cp866").ljust(20, b"\x00") for name in names)
    return head + tail


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


# ---------------------------------------------------------------------------
# the formula
# ---------------------------------------------------------------------------

class TimScoreTests(unittest.TestCase):
    def test_weights_match_documentation(self):
        self.assertEqual(arena.WEIGHT_PLANETS, 10)
        self.assertEqual(arena.WEIGHT_COMBAT_SHIPS, 10)
        self.assertEqual(arena.WEIGHT_FREIGHTERS, 1)
        self.assertEqual(arena.WEIGHT_BASES, 120)

    def test_zero(self):
        self.assertEqual(arena.tim_score(), 0)
        self.assertEqual(arena.tim_score(0, 0, 0, 0), 0)

    def test_each_component(self):
        self.assertEqual(arena.tim_score(planets=1), 10)
        self.assertEqual(arena.tim_score(combat_ships=1), 10)
        self.assertEqual(arena.tim_score(freighters=1), 1)
        self.assertEqual(arena.tim_score(bases=1), 120)

    def test_combined_example_matches_score_log(self):
        # Privateer, G1 turn 63: 906 in score.log.
        self.assertEqual(arena.tim_score(5, 49, 6, 3), 906)
        self.assertEqual(arena.tim_score(4, 2, 2, 1), 182)

    def test_negative_components_rejected(self):
        for kwargs in (
            {"planets": -1}, {"combat_ships": -1},
            {"freighters": -1}, {"bases": -1},
        ):
            with self.subTest(**kwargs):
                with self.assertRaises(ValueError):
                    arena.tim_score(**kwargs)

    def test_non_integer_components_rejected(self):
        with self.assertRaises(TypeError):
            arena.tim_score(planets="1")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            arena.tim_score(bases=1.5)  # type: ignore[arg-type]

    def test_race_score_total(self):
        race = arena.RaceScore(5, 5, 49, 6, 3, "The Privateers")
        self.assertEqual(race.components, (5, 49, 6, 3))
        self.assertEqual(race.total, 906)
        self.assertEqual(race.as_dict()["score"], 906)

    def test_eliminated_race_scores_zero(self):
        race = arena.RaceScore(4)
        self.assertEqual(race.total, 0)
        self.assertEqual(arena.total_score([arena.RaceScore(4)]), 0)

    def test_base_zero_means_no_base_points(self):
        self.assertEqual(arena.tim_score(2, 3, 4, 0), 54)

    def test_team_total_sums_only_given_races(self):
        scores = [arena.RaceScore(i, 1, 0, 0, 0) for i in range(1, 12)]
        self.assertEqual(arena.team_total(scores, [1, 2, 3]), 30)
        self.assertEqual(arena.team_total(scores, []), 0)

    def test_from_components_requires_four_values(self):
        with self.assertRaises(ValueError):
            arena.RaceScore.from_components(1, [1, 2, 3])


# ---------------------------------------------------------------------------
# VPA database and RST readers
# ---------------------------------------------------------------------------

class VpaDbReaderTests(TempDirTest):
    def _write_db(self, *turns: bytes) -> Path:
        path = self.tmp / "VPA1.DB"
        path.write_bytes(database(*turns))
        return path

    def test_reads_turn_scores(self):
        path = self._write_db(turn_bytes(10, FIXTURE_RACES))
        number, races = arena.scores_from_vpadb(path)
        self.assertEqual(number, 10)
        self.assertEqual(len(races), 11)
        self.assertEqual([race.total for race in races], FIXTURE_TOTALS)
        self.assertEqual(races[4].components, (5, 49, 6, 3))

    def test_selects_requested_turn(self):
        path = self._write_db(
            turn_bytes(10, [(1, 0, 0, 0)] * 11),
            turn_bytes(11, FIXTURE_RACES),
        )
        number, races = arena.scores_from_vpadb(path, turn=10)
        self.assertEqual(number, 10)
        self.assertEqual(races[0].total, 10)
        number, races = arena.scores_from_vpadb(path)
        self.assertEqual(number, 11)
        self.assertEqual(races[4].total, 906)

    def test_missing_turn_raises(self):
        path = self._write_db(turn_bytes(10, FIXTURE_RACES))
        with self.assertRaises(ValueError):
            arena.scores_from_vpadb(path, turn=99)

    def test_names_attached(self):
        path = self._write_db(turn_bytes(10, FIXTURE_RACES))
        _, races = arena.scores_from_vpadb(path, names=["R1", "R2"])
        self.assertEqual(races[0].name, "R1")
        self.assertEqual(races[1].name, "R2")
        self.assertEqual(races[2].name, "")


class RstReaderTests(unittest.TestCase):
    def test_reads_general_scores(self):
        rst = parse_rst_bytes(rst_bytes(FIXTURE_RACES, turn=7, player=3))
        races = arena.scores_from_rst(rst)
        self.assertEqual(len(races), 11)
        self.assertEqual([race.total for race in races], FIXTURE_TOTALS)
        self.assertEqual(races[0].race, 1)

    def test_short_score_array_raises(self):
        class FakeGeneral:
            scores = [0] * 8

        class FakeRst:
            general = FakeGeneral()

        with self.assertRaises(ValueError):
            arena.scores_from_rst(FakeRst())  # type: ignore[arg-type]


class RaceNamesTests(TempDirTest):
    def test_reads_vpa_race_names(self):
        names = [f"Race {i}" for i in range(1, 12)]
        path = self.tmp / "RACE.NM"
        path.write_bytes(race_names_bytes(names))
        self.assertEqual(arena.read_race_names(path), names)

    def test_short_file_returns_what_is_available(self):
        path = self.tmp / "RACE.NM"
        path.write_bytes(b"\x00" * (11 * 30 + 20))
        self.assertEqual(arena.read_race_names(path), [""])


# ---------------------------------------------------------------------------
# score.log cross-check
# ---------------------------------------------------------------------------

class ScoreLogTests(TempDirTest):
    def _write_log(self, text: str = SCORE_LOG_FIXTURE) -> Path:
        path = self.tmp / "score.log"
        path.write_text(text, encoding="latin-1")
        return path

    def test_parse_rows(self):
        rows = arena.parse_score_log(self._write_log())
        self.assertEqual(len(rows), 11)
        privateer = next(row for row in rows if row.name == "Privateer")
        self.assertEqual(
            (privateer.score, privateer.planets, privateer.bases,
             privateer.capital_ships, privateer.freighters),
            (906, 5, 3, 49, 6),
        )
        self.assertEqual(privateer.components, (5, 49, 6, 3))
        self.assertEqual(privateer.computed, 906)

    def test_every_logged_score_matches_formula(self):
        rows = arena.parse_score_log(self._write_log())
        self.assertTrue(all(row.score == row.computed for row in rows))

    def test_check_matches_database_fixture(self):
        path = self.tmp / "VPA1.DB"
        path.write_bytes(database(turn_bytes(63, FIXTURE_RACES)))
        _, races = arena.scores_from_vpadb(path)
        rows = arena.parse_score_log(self._write_log())
        result = arena.check_against_score_log(races, rows)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["matched"]), 11)
        self.assertEqual(result["unmatched_races"], [])
        self.assertEqual(result["unmatched_log_rows"], [])

    def test_check_reports_mismatch(self):
        races = [arena.RaceScore(1, 1, 0, 0, 0)]
        rows = [arena.ScoreLogRow("Other", 120, 0, 1, 0, 0)]
        result = arena.check_against_score_log(races, rows)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["unmatched_races"]), 1)
        self.assertEqual(len(result["unmatched_log_rows"]), 1)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class CliTests(TempDirTest):
    def _run(self, argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = arena.main(argv)
        return code, out.getvalue()

    def test_db_report(self):
        path = self.tmp / "VPA1.DB"
        path.write_bytes(database(turn_bytes(10, FIXTURE_RACES)))
        code, text = self._run(["db", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("turn 10", text)
        self.assertIn("906", text)
        self.assertIn("5944", text)  # grand total

    def test_db_json(self):
        path = self.tmp / "VPA1.DB"
        path.write_bytes(database(turn_bytes(10, FIXTURE_RACES)))
        code, text = self._run(["db", str(path), "--json"])
        self.assertEqual(code, 0)
        self.assertIn('"total": 5944', text)
        self.assertIn('"kind": "vpadb"', text)

    def test_check_ok_and_mismatch_exit_codes(self):
        path = self.tmp / "VPA1.DB"
        path.write_bytes(database(turn_bytes(63, FIXTURE_RACES)))
        log = self.tmp / "score.log"
        log.write_text(SCORE_LOG_FIXTURE, encoding="latin-1")
        code, text = self._run(
            ["check", str(path), "--score-log", str(log)])
        self.assertEqual(code, 0)
        self.assertIn("OK", text)

        log.write_text(
            "  RACE       SCORE    PLANETS  BASES     SHIPS     FREIGHTERS\n"
            " Nobody       1        9        9         9         9\n",
            encoding="latin-1",
        )
        code, text = self._run(
            ["check", str(path), "--score-log", str(log)])
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH", text)

    def test_missing_file_exits_2(self):
        code, _ = self._run(["db", str(self.tmp / "nope.DB")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
