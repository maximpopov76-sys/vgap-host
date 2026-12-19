"""Tests for RomQ/native-mp arena support and mirror start snapshots.

Hermetic: no real Romulus/RomQ/PHost/VPA is executed. Native wrappers are
mocked scripts; PHost is replaced by a fake engine.
"""

from __future__ import annotations

import stat
import tempfile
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
        root = Path("/tmp/opencode/romq_arena/pytest")
        root.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=root)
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


def write_trn_file(path: Path, race: int, *, token: bytes = b"\x00" * 44) -> Path:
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
    game.mkdir(parents=True, exist_ok=True)
    for race in races:
        (game / f"player{race}.rst").write_bytes(f"rst-{race}".encode())
    (game / "xyplan.dat").write_bytes(b"map")
    return game


def make_native_mock_script(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    script = """#!/usr/bin/env python3
import argparse, pathlib
parser = argparse.ArgumentParser()
parser.add_argument('-g', required=True)
parser.add_argument('-s', required=True)
parser.add_argument('-k', action='store_true')
parser.add_argument('-p')
parser.add_argument('-c')
args = parser.parse_args()
game = pathlib.Path(args.g)
sandbox = pathlib.Path(args.s)
sandbox.mkdir(parents=True, exist_ok=True)
for p in sorted(game.glob('player*.rst')):
    n = p.stem.replace('player','')
    (sandbox / f'player{n}.trn').write_bytes(b'trn-' + n.encode())
"""
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class SeatPlanRomqTests(unittest.TestCase):
    def test_mp_driver_romulus_with_romq_opponent(self):
        cfg = arena.MatchConfig(bot_races=(1, 2, 3, 4, 5, 6), opponent="romq", mp_driver="romulus")
        seats = arena.seat_plan(cfg)
        self.assertEqual([s.name for s in seats], ["mp", "romq"])
        self.assertEqual([s.driver for s in seats], ["romulus", "romq"])
        self.assertEqual(seats[0].races, (1, 2, 3, 4, 5, 6))
        self.assertEqual(seats[1].races, (7, 8, 9, 10, 11))

    def test_mp_driver_romq_primary_romulus_extra_mp(self):
        cfg = arena.MatchConfig(bot_races=(1, 2), opponent="romulus", mp_driver="romq", extra_seats=("mp:3,4",))
        seats = arena.seat_plan(cfg)
        self.assertEqual([(s.name, s.driver, s.races) for s in seats], [
            ("mp", "romq", (1, 2)),
            ("romulus", "romulus", (5, 6, 7, 8, 9, 10, 11)),
            ("mp2", "mp", (3, 4)),
        ])

    def test_unknown_mp_driver_rejected(self):
        with self.assertRaises(arena.MatchError):
            arena.validate_config(arena.MatchConfig(mp_driver="bogus", work_dir=Path("/tmp/w"), out_dir=Path("/tmp/o")))

    def test_self_with_non_mp_driver_rejected(self):
        with self.assertRaises(arena.MatchError):
            arena.validate_config(arena.MatchConfig(opponent="self", mp_driver="romq", bot_races=tuple(range(1, 12)), work_dir=Path("/tmp/w"), out_dir=Path("/tmp/o")))

    def test_opponent_romq_accepted(self):
        cfg = arena.validate_config(arena.MatchConfig(opponent="romq", bot_races=(1, 2, 3), work_dir=Path("/tmp/w"), out_dir=Path("/tmp/o")))
        self.assertEqual(cfg.opponent, "romq")


class MatchIdRomqTests(TempDirTest):
    def test_match_id_unchanged_for_default_mp_driver(self):
        cfg = arena.MatchConfig(seed=5, turns=10, bot_races=(1, 2, 3), opponent="romq", work_dir=self.tmp / "w", out_dir=self.tmp / "o")
        self.assertEqual(arena.match_id(cfg), "s5-t10-romq-r1-3-std")

    def test_match_id_includes_non_default_mp_driver(self):
        cfg = arena.MatchConfig(seed=5, turns=10, bot_races=(1, 2, 3), opponent="romq", mp_driver="romulus", work_dir=self.tmp / "w", out_dir=self.tmp / "o")
        self.assertIn("-mpdromulus", arena.match_id(cfg))

    def test_as_dict_includes_mp_driver_only_when_non_default(self):
        self.assertNotIn("mp_driver", arena.MatchConfig().as_dict())
        self.assertEqual(arena.MatchConfig(mp_driver="romq").as_dict()["mp_driver"], "romq")


class NativeSeatTests(TempDirTest):
    def test_play_native_bot_seat_stages_and_calls_wrapper(self):
        ctx = self.context(bot_races=(2, 4), opponent="romq")
        make_game(ctx.work, races=range(1, 12))
        seen = {}

        def fake_run(command, cwd, timeout=None, env=None):
            seen['command'] = command
            seen['cwd'] = cwd
            seen['timeout'] = timeout
            g = Path(command[command.index('-g') + 1])
            s = Path(command[command.index('-s') + 1])
            seen['game_files'] = sorted(p.name for p in g.iterdir())
            seen['sandbox'] = s
            for r in (2, 4):
                write_trn_file(s / f"player{r}.trn", r)
            (s / "marker.txt").write_text("keep", encoding="utf-8")
            return 0, "ok\n", 0.1

        ctx.config.romq_cmd = "mockromq -g {game} -s {sandbox} -k"
        sec = arena.play_native_bot_seat(ctx, "mp", "romq", (2, 4), 1, lambda m: None, run_command_fn=fake_run)
        self.assertGreaterEqual(sec, 0.0)
        self.assertEqual(seen['game_files'], ['player2.rst', 'player4.rst', 'xyplan.dat'])
        self.assertEqual(seen['sandbox'], ctx.sandboxes / "mp" / "work")
        self.assertIn('-k', seen['command'])
        self.assertTrue((ctx.logs_dir / "mp-turn001.log").exists())
        self.assertTrue((ctx.sandboxes / "mp" / "work" / "marker.txt").exists())
        self.assertTrue((ctx.sandboxes / "mp" / "work" / "player2.trn").exists())

    def test_play_native_bot_seat_nonzero_raises(self):
        ctx = self.context(bot_races=(1,), opponent="romq")
        make_game(ctx.work, races=range(1, 12))

        def fake_run(command, cwd, timeout=None, env=None):
            return 7, "boom", 0.1

        ctx.config.romq_cmd = "mockromq -g {game} -s {sandbox} -k"
        with self.assertRaises(arena.MatchError) as cm:
            arena.play_native_bot_seat(ctx, "romq", "romq", (1,), 2, lambda m: None, run_command_fn=fake_run)
        self.assertIn("RomQ", str(cm.exception))

    def test_play_native_bot_seat_uses_romulus_timeout(self):
        ctx = self.context(bot_races=(1,), opponent="romq", romulus_timeout=123.0)
        make_game(ctx.work, races=range(1, 12))
        seen = {}

        def fake_run(command, cwd, timeout=None, env=None):
            seen['timeout'] = timeout
            s = Path(command[command.index('-s') + 1])
            write_trn_file(s / "player1.trn", 1)
            return 0, "", 0.0

        ctx.config.romq_cmd = "mockromq -g {game} -s {sandbox} -k"
        arena.play_native_bot_seat(ctx, "romq", "romq", (1,), 1, lambda m: None, run_command_fn=fake_run)
        self.assertEqual(seen['timeout'], 123.0)


class InitSaveTests(TempDirTest):
    def _make_turn1_template(self, path: Path) -> Path:
        game = path
        game.mkdir(parents=True, exist_ok=True)
        for race in range(1, 12):
            (game / f"player{race}.rst").write_bytes(b"rst")
        (game / "xyplan.dat").write_bytes(b"xy")
        (game / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))
        return game

    def test_init_game_from_template_copies_and_skips_warmup(self):
        ctx = self.context(bot_races=(1, 2), opponent="romq")
        src = self._make_turn1_template(self.tmp / "tmpl")
        arena.init_game_from_template(ctx, src, lambda m: None)
        self.assertTrue((ctx.game / "player1.rst").exists())
        self.assertEqual((ctx.game / "nextturn.hst").read_bytes()[18:20], (1).to_bytes(2, "little"))

    def test_init_game_from_template_rejects_wrong_turn(self):
        ctx = self.context(bot_races=(1, 2), opponent="romq")
        src = self._make_turn1_template(self.tmp / "tmpl2")
        (src / "nextturn.hst").write_bytes(b"\x00" * 18 + (2).to_bytes(2, "little"))
        with self.assertRaises(arena.MatchError):
            arena.init_game_from_template(ctx, src, lambda m: None)

    def test_save_initial_game_snapshot_copies_game(self):
        ctx = self.context(bot_races=(1, 2), opponent="romq")
        make_game(ctx.work, races=range(1, 12))
        (ctx.game / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))
        dst = self.tmp / "snap"
        arena.save_initial_game_snapshot(ctx, dst, lambda m: None)
        self.assertTrue((dst / "player1.rst").exists())
        self.assertTrue((dst / "xyplan.dat").exists())


class RunMatchIntegrationFakeEngineTests(TempDirTest):
    def test_native_romq_and_romulus_seats_run_with_fake_engine(self):
        work = self.tmp / "w"
        out = self.tmp / "o"
        script = make_native_mock_script(self.tmp / "mock_native.py")
        cmd = f"python3 {script} -g {{game}} -s {{sandbox}} -k"
        cfg = arena.MatchConfig(
            seed=1, turns=1, bot_races=(1, 2), opponent="romq", mp_driver="romulus",
            romulus_cmd=cmd, romq_cmd=cmd, work_dir=work, out_dir=out,
            vpa_replay=False, require_ram_work=False,
        )

        class FakeEngine:
            def __init__(self, game_dir):
                self.game_dir = Path(game_dir)
                self.turn = 1
                (self.game_dir / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))
            def current_turn(self):
                return self.turn
            def run_turn(self):
                self.turn += 1
                (self.game_dir / "nextturn.hst").write_bytes(b"\x00" * 18 + (self.turn).to_bytes(2, "little"))
                for r in range(1, 12):
                    (self.game_dir / f"player{r}.rst").write_bytes(b"rst")
                return SimpleNamespace(duration=0.01)

        def fake_create(context, log):
            make_game(context.work, races=range(1, 12))
            (context.game / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))

        with mock.patch.object(arena, "_create_universe", side_effect=fake_create):
            with mock.patch.object(arena, "snapshot_from_game", return_value=([RaceScore(r, 1, 0, 0, 0) for r in range(1, 12)], 1)):
                with mock.patch.object(arena, "align_collected_tokens", return_value=0) as align:
                    code = arena.run_match(cfg, phost_factory=FakeEngine)
        self.assertEqual(code, 0)
        self.assertTrue(align.called)
        arc = out / arena.archive_id(arena.validate_config(cfg))
        self.assertTrue((arc / "match.json").exists() or (arc / "state.json").exists())

    def test_save_initial_and_init_from_roundtrip_with_fake_engine(self):
        work = self.tmp / "w2"
        out = self.tmp / "o2"
        script = make_native_mock_script(self.tmp / "mock_native2.py")
        cmd = f"python3 {script} -g {{game}} -s {{sandbox}} -k"
        snap = self.tmp / "initial_game"
        common = dict(
            seed=1, turns=1, bot_races=(1, 2), opponent="romq", mp_driver="romulus",
            romulus_cmd=cmd, romq_cmd=cmd, vpa_replay=False, require_ram_work=False,
        )

        class FakeEngine:
            def __init__(self, game_dir):
                self.game_dir = Path(game_dir)
                self.turn = 1
                (self.game_dir / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))
            def current_turn(self):
                return self.turn
            def run_turn(self):
                self.turn += 1
                (self.game_dir / "nextturn.hst").write_bytes(b"\x00" * 18 + (self.turn).to_bytes(2, "little"))
                for r in range(1, 12):
                    (self.game_dir / f"player{r}.rst").write_bytes(b"rst")
                return SimpleNamespace(duration=0.01)

        def fake_create(context, log):
            make_game(context.work, races=range(1, 12))
            (context.game / "nextturn.hst").write_bytes(b"\x00" * 18 + (1).to_bytes(2, "little"))
            (context.game / "marker.txt").write_text("original", encoding="utf-8")

        cfg1 = arena.MatchConfig(work_dir=work, out_dir=out, save_initial_game=snap, **common)
        with mock.patch.object(arena, "_create_universe", side_effect=fake_create) as create_mock:
            with mock.patch.object(arena, "snapshot_from_game", return_value=([RaceScore(r, 1, 0, 0, 0) for r in range(1, 12)], 1)):
                with mock.patch.object(arena, "align_collected_tokens", return_value=0):
                    code = arena.run_match(cfg1, phost_factory=FakeEngine)
        self.assertEqual(code, 0)
        self.assertEqual(create_mock.call_count, 1)
        self.assertTrue((snap / "marker.txt").exists())
        self.assertEqual((snap / "nextturn.hst").read_bytes()[18:20], (1).to_bytes(2, "little"))

        cfg2 = arena.MatchConfig(work_dir=self.tmp / "w3", out_dir=self.tmp / "o3", init_from=snap, **common)
        with mock.patch.object(arena, "_create_universe", side_effect=AssertionError("should not create")):
            with mock.patch.object(arena, "snapshot_from_game", return_value=([RaceScore(r, 1, 0, 0, 0) for r in range(1, 12)], 1)):
                with mock.patch.object(arena, "align_collected_tokens", return_value=0):
                    code2 = arena.run_match(cfg2, phost_factory=FakeEngine)
        self.assertEqual(code2, 0)


if __name__ == "__main__":
    unittest.main()
