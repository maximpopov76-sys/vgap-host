"""Tests for the multi-seat arena: The Q seat, extra seats and stage timing.

Hermetic: no universe is mastered and no real Romulus/The Q/DOSBox is
started.  The seat runners are exercised through ``run_command_fn`` fakes or
tiny Python launchers; PHost is replaced by a fake engine.
"""

from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bots.arena import run_match as arena
from bots.arena.score import RaceScore
from vgap_bot.model import TrnFile, TrnHeader
from vgap_bot.trn import write_trn


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def context(self, **config) -> arena.MatchContext:
        work = self.tmp / "work"
        defaults = dict(
            seed=5,
            turns=3,
            bot_races=(1, 2),
            work_dir=work,
            out_dir=self.tmp / "out",
        )
        defaults.update(config)
        return arena.MatchContext(
            config=arena.MatchConfig(**defaults),
            match_id="m",
            work=work,
            archive=self.tmp / "out" / "m",
            game=work / "game",
            turns_dir=work / "turns",
            logs_dir=work / "logs",
            sandboxes=work / "sandboxes",
            state_path=work / "state.json",
            progress_path=work / "progress.json",
            fizz=self.tmp / "fizz.bin",
            client_template=None,
            vpa_dir=self.tmp / "vpa",
        )


def write_trn_file(
    path: Path, race: int, *, token: bytes = b"\x00" * 44
) -> Path:
    """A minimal valid TRN (align_turn_tokens can read and rewrite it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_trn(
        path,
        TrnFile(header=TrnHeader(player=race), commands=[]),
        fizz=b"\x00" * 204,
        ids=token,
        share_ids=False,
    )
    return path


def make_game(root: Path, races=range(1, 12)) -> Path:
    game = root / "game"
    game.mkdir(parents=True)
    for race in races:
        (game / f"player{race}.rst").write_bytes(f"rst-{race}".encode())
    (game / "xyplan.dat").write_bytes(b"map")
    return game


# ---------------------------------------------------------------------------
# seat model
# ---------------------------------------------------------------------------

class SeatPlanTests(unittest.TestCase):
    def seats(self, **config) -> list[arena.Seat]:
        defaults = dict(bot_races=(1, 2, 3, 4, 5, 6), opponent="romulus")
        defaults.update(config)
        return list(arena.seat_plan(arena.MatchConfig(**defaults)))

    def assert_partition(self, seats: list[arena.Seat]) -> None:
        races = [race for seat in seats for race in seat.races]
        self.assertEqual(sorted(races), list(range(1, 12)))
        self.assertEqual(len(races), len(set(races)))

    def test_legacy_two_seat_split_is_unchanged(self):
        seats = self.seats()
        self.assertEqual([seat.name for seat in seats], ["mp", "romulus"])
        self.assertEqual([seat.driver for seat in seats], ["mp", "romulus"])
        self.assertEqual(seats[0].races, (1, 2, 3, 4, 5, 6))
        self.assertEqual(seats[1].races, (7, 8, 9, 10, 11))
        self.assert_partition(seats)

    def test_theq_gets_the_remaining_races(self):
        seats = self.seats(bot_races=(1, 2, 3, 4, 5), opponent="theq")
        self.assertEqual(seats[1].name, "theq")
        self.assertEqual(seats[1].driver, "theq")
        self.assertEqual(seats[1].races, (6, 7, 8, 9, 10, 11))
        self.assert_partition(seats)

    def test_self_play_keeps_the_opp_label(self):
        seats = self.seats(bot_races=(1, 2), opponent="self")
        self.assertEqual(seats[1].name, "opp")
        self.assertEqual(seats[1].driver, "mp")
        self.assertEqual(seats[1].races, (3, 4, 5, 6, 7, 8, 9, 10, 11))

    def test_all_race_self_play_has_a_single_seat(self):
        seats = self.seats(bot_races=tuple(range(1, 12)), opponent="self")
        self.assertEqual(seats[0].races, tuple(range(1, 12)))
        self.assertEqual(seats[1].races, ())

    def test_three_way_partition_with_duplicate_driver_names(self):
        seats = self.seats(
            bot_races=(1, 2),
            opponent="romulus",
            extra_seats=("mp:3,4", "theq:5-7"),
        )
        self.assertEqual(
            [seat.name for seat in seats], ["mp", "romulus", "mp2", "theq"]
        )
        self.assertEqual(
            [seat.driver for seat in seats], ["mp", "romulus", "mp", "theq"]
        )
        self.assertEqual(seats[1].races, (8, 9, 10, 11))
        self.assert_partition(seats)

    def test_seat_aliases_and_order(self):
        driver, races = arena.parse_extra_seat("self:6-9")
        self.assertEqual((driver, races), ("mp", (6, 7, 8, 9)))
        parsed = arena.parse_extra_seats(["romulus:2,4", "theq:9"])
        self.assertEqual(
            parsed, (("romulus", (2, 4)), ("theq", (9,)))
        )

    def test_rejections(self):
        cases = [
            dict(extra_seats=("nobody:3",)),          # unknown driver
            dict(extra_seats=("romulus",)),           # no colon
            dict(extra_seats=("romulus:0",)),         # out of range
            dict(extra_seats=("romulus:1",)),         # overlaps mp
            dict(extra_seats=("romulus:3,4", "theq:4,5")),  # seats overlap
            dict(extra_seats=("romulus:3-11",)),      # primary seat empty
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(arena.MatchError):
                    self.seats(bot_races=(1, 2), **case)

    def test_split_races_accepts_theq_and_still_rejects_junk(self):
        mp, other = arena.split_races((1, 2, 3), "theq")
        self.assertEqual((mp, other), ((1, 2, 3), (4, 5, 6, 7, 8, 9, 10, 11)))
        with self.assertRaises(arena.MatchError):
            arena.split_races((1, 2), "the-q")
        with self.assertRaises(arena.MatchError):
            arena.split_races(tuple(range(1, 12)), "theq")


# ---------------------------------------------------------------------------
# configuration / identity
# ---------------------------------------------------------------------------

class ConfigTests(TempDirTest):
    def config(self, **kwargs) -> arena.MatchConfig:
        defaults = dict(
            seed=5,
            turns=10,
            bot_races=(1, 2, 3),
            work_dir=self.tmp / "work",
            out_dir=self.tmp / "out",
        )
        defaults.update(kwargs)
        return arena.MatchConfig(**defaults)

    def test_cli_accepts_theq_and_repeated_extra_seats(self):
        args = arena.build_parser().parse_args(
            [
                "--opponent", "theq",
                "--extra-seat", "romulus:2,4",
                "--extra-seat", "theq:6-9",
                "--theq-cmd", "mock {game}",
                "--theq-timeout", "42",
            ]
        )
        config = arena.config_from_args(args)
        self.assertEqual(config.opponent, "theq")
        self.assertEqual(config.extra_seats, ("romulus:2,4", "theq:6-9"))
        self.assertEqual(config.theq_cmd, "mock {game}")
        self.assertEqual(config.theq_timeout, 42.0)

    def test_validate_normalizes_extra_seats(self):
        config = arena.validate_config(
            self.config(extra_seats=("romulus:4,5", "theq:6-7"))
        )
        self.assertEqual(config.extra_seats, ("romulus:4-5", "theq:6-7"))

    def test_validate_rejects_bad_seat_configurations(self):
        cases = [
            dict(opponent="nobody"),
            dict(extra_seats=("romulus:3", "theq:3")),
            dict(theq_timeout=0),
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(arena.MatchError):
                    arena.validate_config(self.config(**case))

    def test_match_id_is_unchanged_without_extra_seats(self):
        self.assertEqual(
            arena.match_id(self.config()), "s5-t10-romulus-r1-3-std"
        )
        self.assertNotIn("extra_seats", self.config().as_dict())

    def test_match_id_names_extra_seats_only_when_used(self):
        one = self.config(extra_seats=("romulus:4,5", "theq:6-9"))
        two = self.config(extra_seats=("romulus:4-5", "theq:6,7,8,9"))
        self.assertEqual(arena.match_id(one), arena.match_id(two))
        self.assertTrue(arena.match_id(one).endswith("-xromulus-4-5+theq-6-9"))
        self.assertEqual(
            one.as_dict()["extra_seats"], ["romulus:4,5", "theq:6-9"]
        )


# ---------------------------------------------------------------------------
# The Q command / staging
# ---------------------------------------------------------------------------

class TheqCommandTests(unittest.TestCase):
    def test_default_command_uses_the_native_launcher(self):
        command = arena.theq_command(
            arena.MatchConfig(), Path("/g"), Path("/s")
        )
        self.assertEqual(command[0], str(arena.DEFAULT_THEQ))
        self.assertEqual(command[1:], ["-g", "/g", "-s", "/s", "-k", "-r", ""])

    def test_default_command_passes_the_seat_races(self):
        command = arena.theq_command(
            arena.MatchConfig(), Path("/g"), Path("/s"),
            races=(3, 4, 6, 8, 10, 11),
        )
        self.assertEqual(command[command.index("-r") + 1], "3,4,6,8,10,11")
        self.assertEqual(
            command,
            [str(arena.DEFAULT_THEQ), "-g", "/g", "-s", "/s", "-k",
             "-r", "3,4,6,8,10,11"],
        )

    def test_default_command_passes_the_fizz_to_sign_trns(self):
        command = arena.theq_command(
            arena.MatchConfig(), Path("/g"), Path("/s"),
            fizz=Path("/f/FIZZ.BIN"), races=(2, 5),
        )
        self.assertEqual(
            command,
            [str(arena.DEFAULT_THEQ), "-g", "/g", "-s", "/s", "-k",
             "-r", "2,5", "-f", "/f/FIZZ.BIN"],
        )

    def test_default_command_omits_fizz_when_unknown(self):
        command = arena.theq_command(
            arena.MatchConfig(), Path("/g"), Path("/s"), None, races=(2,)
        )
        self.assertNotIn("-f", command)

    def test_placeholders_are_substituted(self):
        config = arena.MatchConfig(
            theq_cmd="{python} {game}/x {sandbox}/y {fizz} {races}"
        )
        command = arena.theq_command(
            config, Path("/g"), Path("/s"), Path("/f"), races=(2, 5, 9)
        )
        self.assertEqual(
            command, ["{python}", "/g/x", "/s/y", "/f", "2,5,9"]
        )


class StageTheqGameTests(TempDirTest):
    def test_fresh_copy_with_canonical_names(self):
        game = make_game(self.tmp, races=(1, 2))
        (game / "PDATA.HST").write_bytes(b"pdata")
        (game / "hullspec.dat").write_bytes(b"hulls")
        (game / "player1.TRN").write_bytes(b"trn-1")
        (game / "phost").write_bytes(b"binary")
        (game / "config").mkdir()
        (game / "config" / "settings.cfg").write_text("x")
        staging = self.tmp / "seat" / "game"
        staging.mkdir(parents=True)
        (staging / "stale.txt").write_text("old")

        staged = arena.stage_theq_game(game, staging)

        names = {entry.name for entry in staging.iterdir()}
        self.assertIn("player1.rst", names)
        self.assertIn("player2.rst", names)
        self.assertIn("player1.trn", names)
        self.assertIn("pdata.hst", names)
        self.assertIn("hullspec.dat", names)
        self.assertIn("config", names)
        self.assertNotIn("stale.txt", names)
        self.assertNotIn("phost", names)
        self.assertEqual(staged["trn"], [1])
        self.assertIn("race.nm", staged["missing"])


# ---------------------------------------------------------------------------
# play_theq_seat with a mock runner
# ---------------------------------------------------------------------------

class PlayTheqSeatTests(TempDirTest):
    def _launcher(self, body: str) -> Path:
        script = self.tmp / "mock_theq.py"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            "game, sandbox = Path(sys.argv[1]), Path(sys.argv[2])\n"
            + textwrap.dedent(body),
            encoding="utf-8",
        )
        return script

    def _context(self, script: Path, **config) -> arena.MatchContext:
        defaults = dict(
            theq_cmd=(
                f"{sys.executable} {script} {{game}} {{sandbox}} {{races}}"
            ),
            theq_timeout=12.5,
        )
        defaults.update(config)
        context = self.context(**defaults)
        make_game(context.work, races=(1, 2))
        return context

    def test_runner_writes_trns_and_is_logged(self):
        script = self._launcher(
            """
assert sys.argv[3] == "1,2", f"wrong races: {sys.argv[3:]!r}"
assert (game / "player1.rst").exists(), "staged RST missing"
assert not (game / "stale.txt").exists(), "staging was not refreshed"
(sandbox / "player1.trn").write_bytes(b"new-1")
(sandbox / "player2.trn").write_bytes(b"new-2")
print("mock theq ok")
"""
        )
        context = self._context(script)
        staging = context.sandboxes / "theq" / "game"
        staging.mkdir(parents=True)
        (staging / "stale.txt").write_text("old")
        workdir = context.sandboxes / "theq" / "work"
        workdir.mkdir(parents=True)
        (workdir / "player1.trn").write_bytes(b"stale")
        logs: list[str] = []

        seconds = arena.play_theq_seat(
            context, "theq", (1, 2), 1, logs.append
        )

        self.assertGreaterEqual(seconds, 0.0)
        self.assertEqual((workdir / "player1.trn").read_bytes(), b"new-1")
        self.assertEqual((workdir / "player2.trn").read_bytes(), b"new-2")
        log_text = (context.logs_dir / "theq-turn001.log").read_text()
        self.assertIn("mock theq ok", log_text)
        self.assertTrue(any("rc=0" in line for line in logs))

    def test_seat_races_reach_the_default_command(self):
        context = self._context(Path("unused"))
        context.config.theq_cmd = None
        seen: list[list[str]] = []

        def fake(command, **kwargs):
            seen.append(command)
            return 0, "", 0.0

        arena.play_theq_seat(
            context, "theq2", (5, 6, 10), 1, lambda message: None,
            run_command_fn=fake,
        )
        command = seen[0]
        self.assertEqual(command[0], str(arena.DEFAULT_THEQ))
        self.assertEqual(command[command.index("-r") + 1], "5,6,10")
        self.assertEqual(
            command[command.index("-s") + 1],
            str(context.sandboxes / "theq2" / "work"),
        )
        self.assertEqual(
            command[command.index("-f") + 1], str(context.fizz)
        )
        self.assertTrue(
            (context.logs_dir / "theq2-turn001.log").exists()
        )

    def test_timeout_is_passed_to_the_command(self):
        context = self._context(Path("unused"))
        seen: dict = {}

        def fake(command, **kwargs):
            seen.update(kwargs)
            return 0, "", 0.0

        arena.play_theq_seat(
            context, "theq", (1,), 1, lambda message: None,
            run_command_fn=fake,
        )
        self.assertEqual(seen["timeout"], 12.5)

    def test_nonzero_exit_is_a_match_error(self):
        script = self._launcher(
            """
print("boom")
raise SystemExit(3)
"""
        )
        context = self._context(script)
        with self.assertRaises(arena.MatchError) as caught:
            arena.play_theq_seat(
                context, "theq", (1,), 1, lambda message: None
            )
        message = str(caught.exception)
        self.assertIn("rc=3", message)
        self.assertIn("boom", message)


# ---------------------------------------------------------------------------
# generic seat execution + stage timing
# ---------------------------------------------------------------------------

class FakeEngine:
    def __init__(self, game: Path):
        self.game = game
        self.turn = 1

    def current_turn(self) -> int:
        return self.turn

    def run_turn(self):
        self.turn += 1
        return SimpleNamespace(duration=0.25)


class RunOneTurnTests(TempDirTest):
    def _context(self) -> arena.MatchContext:
        context = self.context(
            bot_races=(1, 2),
            opponent="theq",
            extra_seats=("romulus:3,4",),
        )
        make_game(context.work)
        return context

    def _fake_run(self, calls: list[list[str]]):
        from bots.arena.run_match import parse_races

        def fake(command, **kwargs):
            calls.append(command)
            if "play-many" in command:
                races = parse_races(command[command.index("--races") + 1])
                target = Path(command[command.index("--out-dir") + 1])
                token = b"\x11" * 44
            elif "romulus" in Path(command[1]).name:
                races = parse_races(command[-1])
                target = Path(command[-2])
                token = b"\x22" * 44
            else:
                races = parse_races(command[-1])
                target = Path(command[-2])
                token = b"\x33" * 44
            for race in races:
                write_trn_file(target / f"player{race}.trn", race, token=token)
            return 0, "played", 0.1

        return fake

    def test_all_seats_play_and_every_stage_is_timed(self):
        context = self._context()
        context.config.romulus_cmd = (
            f"{sys.executable} romulus-mock {{game}} {{sandbox}} 3,4"
        )
        context.config.theq_cmd = (
            f"{sys.executable} theq-mock {{game}} {{sandbox}} 5-11"
        )
        state = arena.new_state(context)
        calls: list[list[str]] = []

        with mock.patch.object(arena, "snapshot_from_game", return_value=([], 2)), \
             mock.patch.object(arena, "race_names_from_game", return_value=None), \
             mock.patch.object(arena, "_update_arena_sidebar", return_value=None):
            state = arena._run_one_turn(
                context,
                state,
                1,
                lambda message: None,
                run_command_fn=self._fake_run(calls),
                phost_factory=FakeEngine,
            )

        entry = state["history"][-1]
        stages = entry["stages"]
        expected = {
            "seat_mp", "seat_theq", "seat_romulus", "play_seconds",
            "collect_seconds", "align_seconds", "save_seconds",
            "host_seconds", "snapshot_seconds", "total_seconds",
        }
        self.assertEqual(set(stages), expected)
        self.assertEqual(stages["host_seconds"], 0.25)
        self.assertEqual(state["stage_totals"], stages)
        self.assertEqual(
            [seat["name"] for seat in entry["seats"]],
            ["mp", "theq", "romulus"],
        )
        # Every race of every seat produced a TRN and was archived.
        saved = {
            path.name for path in (context.turns_dir / "t001" / "trn").iterdir()
        }
        self.assertEqual(saved, {f"player{race}.trn" for race in range(1, 12)})

    def test_a_seat_without_trn_fails_the_turn(self):
        context = self._context()
        context.config.romulus_cmd = (
            f"{sys.executable} romulus-mock {{game}} {{sandbox}} 3,4"
        )
        context.config.theq_cmd = (
            f"{sys.executable} theq-mock {{game}} {{sandbox}} 5-11"
        )
        state = arena.new_state(context)

        def fake(command, **kwargs):
            if "play-many" in command:
                races = (1, 2)
                target = Path(command[command.index("--out-dir") + 1])
            elif "romulus" in Path(command[1]).name:
                races = (3, 4)
                target = Path(command[-2])
            else:
                # The Q "forgot" to write its TRNs.
                return 0, "", 0.0
            for race in races:
                write_trn_file(target / f"player{race}.trn", race)
            return 0, "", 0.0

        with mock.patch.object(arena, "snapshot_from_game", return_value=([], 2)), \
             mock.patch.object(arena, "race_names_from_game", return_value=None), \
             mock.patch.object(arena, "_update_arena_sidebar", return_value=None):
            with self.assertRaises(arena.MatchError) as caught:
                arena._run_one_turn(
                    context, state, 1, lambda message: None,
                    run_command_fn=fake, phost_factory=FakeEngine,
                )
        self.assertIn("theq", str(caught.exception))


# ---------------------------------------------------------------------------
# match.json / REPORT.md with extra seats
# ---------------------------------------------------------------------------

class MatchDocumentTests(TempDirTest):
    def _context(self, **config) -> arena.MatchContext:
        defaults = dict(
            bot_races=(1, 2),
            opponent="theq",
            extra_seats=("romulus:3,4",),
        )
        defaults.update(config)
        return self.context(**defaults)

    def _scores(self) -> list[RaceScore]:
        return [RaceScore(race, planets=1, combat_ships=1, bases=1) for race in range(1, 12)]

    def test_scores_carry_every_seat(self):
        context = self._context()
        match = arena.build_match_json(
            context, {"completed": 1}, self._scores(), finished=False
        )
        seats = {row["name"]: row for row in match["scores"]["seats"]}
        self.assertEqual(set(seats), {"mp", "theq", "romulus"})
        self.assertEqual(seats["romulus"]["races"], [3, 4])
        self.assertEqual(seats["romulus"]["driver"], "romulus")
        # planets*10 + warships*10 + starbases*120 = 140 per race.
        self.assertEqual(seats["romulus"]["score"], 280)
        self.assertEqual(seats["romulus"]["per_race"], 140.0)
        owners = {item["race"]: item["owner"] for item in match["scores"]["races"]}
        self.assertEqual(owners[3], "romulus")
        self.assertEqual(owners[1], "mp")
        self.assertEqual([seat["name"] for seat in match["seats"]],
                         ["mp", "theq", "romulus"])
        self.assertIn("stage_totals", match)

    def test_two_seat_owners_keep_the_historical_labels(self):
        context = self._context(opponent="romulus", extra_seats=())
        match = arena.build_match_json(
            context, {"completed": 1}, self._scores(), finished=False
        )
        owners = {item["race"]: item["owner"] for item in match["scores"]["races"]}
        self.assertEqual(owners[1], "mp")
        self.assertEqual(owners[7], "opponent")

    def test_report_names_the_extra_seat_and_reproduces_it(self):
        context = self._context()
        match = arena.build_match_json(
            context, {"completed": 1}, self._scores(), finished=False
        )
        report = arena.build_report(context, match)
        self.assertIn("--extra-seat romulus:3-4", report)
        self.assertIn("romulus (romulus) [3, 4]", report)
        self.assertIn("| 3 | romulus |", report)


if __name__ == "__main__":
    unittest.main()
