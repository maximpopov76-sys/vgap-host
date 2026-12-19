"""Tests for the arena match runner (``bots.arena.run_match``).

The unit tests are hermetic: no universe is mastered, no DOSBox and no VPA is
started.  The integration test masters a real 2-turn universe in a temporary
directory and mocks Romulus with a tiny launcher; it only runs when
``ARENA_INTEGRATION=1`` is set (PHost is fast, DOSBox is not).
"""

from __future__ import annotations

import io
import json
import os
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bots.arena import run_match as arena
from bots.arena.score import RaceScore

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIZZ = FIXTURES / "FIZZ.BIN"


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


# ---------------------------------------------------------------------------
# race selection / distribution
# ---------------------------------------------------------------------------

class RaceSelectionTests(unittest.TestCase):
    def test_parse_range_and_list(self):
        self.assertEqual(arena.parse_races("1-6,9"), (1, 2, 3, 4, 5, 6, 9))
        self.assertEqual(arena.parse_races("2, 2, 4"), (2, 4))
        self.assertEqual(arena.parse_races(7), (7,))
        self.assertEqual(arena.parse_races([11, 1]), (1, 11))

    def test_parse_rejects_bad_values(self):
        for text in ("", "0", "12", "6-3", "a-b", "1,x"):
            with self.subTest(text=text):
                with self.assertRaises(arena.MatchError):
                    arena.parse_races(text)

    def test_compress_round_trip(self):
        self.assertEqual(arena.compress_races([1, 2, 3, 5, 6]), "1-3,5-6")
        self.assertEqual(arena.compress_races([4]), "4")
        races = (1, 2, 4, 5, 6, 9, 10, 11)
        self.assertEqual(arena.parse_races(arena.compress_races(races)), races)

    def test_split_is_disjoint_and_covers_all_races(self):
        mp, opponent = arena.split_races((1, 2, 3, 4, 5, 6))
        self.assertEqual(mp, (1, 2, 3, 4, 5, 6))
        self.assertEqual(opponent, (7, 8, 9, 10, 11))
        self.assertFalse(set(mp) & set(opponent))
        self.assertEqual(set(mp) | set(opponent), set(range(1, 12)))

    def test_split_5_6_is_also_supported(self):
        mp, opponent = arena.split_races((1, 3, 5, 7, 9))
        self.assertEqual(len(mp), 5)
        self.assertEqual(len(opponent), 6)

    def test_split_rejects_empty_all_or_bad_opponent(self):
        for races in ((), tuple(range(1, 12))):
            with self.subTest(races=races):
                with self.assertRaises(arena.MatchError):
                    arena.split_races(races)
        with self.assertRaises(arena.MatchError):
            arena.split_races((1, 2), opponent="the-q")
        with self.assertRaises(arena.MatchError):
            arena.split_races((0, 2))


# ---------------------------------------------------------------------------
# progress / ETA
# ---------------------------------------------------------------------------

class ProgressTests(unittest.TestCase):
    def test_progress_line_matches_the_documented_format(self):
        line = arena.format_progress(
            turn=42,
            turns=100,
            mp_score=1234,
            opponent_score=1100,
            mp_ships=120,
            opponent_ships=100,
            seconds_per_turn=6.7,
            eta=390,
        )
        self.assertEqual(
            line,
            "[turn 042/100] mp=1234 rom=1100 Δ=+134 | ships 120/100 | "
            "6.7s/turn ETA 06:30",
        )

    def test_progress_line_negative_delta_and_self_label(self):
        line = arena.format_progress(
            turn=7, turns=7, mp_score=10, opponent_score=30,
            mp_ships=1, opponent_ships=2, seconds_per_turn=1.25,
            eta=0, opponent_label="opp",
        )
        self.assertIn("Δ=-20", line)
        self.assertIn("opp=30", line)
        self.assertTrue(line.startswith("[turn 007/7]"))

    def test_format_duration(self):
        self.assertEqual(arena.format_duration(None), "--:--")
        self.assertEqual(arena.format_duration(0), "00:00")
        self.assertEqual(arena.format_duration(390), "06:30")
        self.assertEqual(arena.format_duration(3661), "1:01:01")
        self.assertEqual(arena.format_duration(-5), "00:00")

    def test_estimate_eta(self):
        self.assertIsNone(arena.estimate_eta(10, 0, 100))
        self.assertAlmostEqual(arena.estimate_eta(20, 2, 10), 80)
        self.assertAlmostEqual(arena.estimate_eta(20, 2, 2), 0)

    def test_build_progress_scores_ships_and_eta(self):
        scores = [
            RaceScore(1, planets=1, combat_ships=2, freighters=3, bases=4),
            RaceScore(2),
        ]
        progress = arena.build_progress(
            turn=1, turns=4, scores=scores,
            mp_races=(1,), opponent_races=(2,), elapsed=10.0,
        )
        self.assertEqual(progress["mp"], 513)
        self.assertEqual(progress["opponent"], 0)
        self.assertEqual(progress["delta"], 513)
        self.assertEqual(progress["mp_ships"], 5)
        self.assertEqual(progress["opponent_ships"], 0)
        self.assertAlmostEqual(progress["seconds_per_turn"], 10.0)
        self.assertAlmostEqual(progress["eta"], 30.0)
        self.assertEqual(len(progress["races"]), 2)

    def test_progress_keeps_score_and_engine_apart(self):
        progress = arena.build_progress(
            turn=1, turns=2, scores=[RaceScore(1)], mp_races=(1,),
            opponent_races=(2,), elapsed=1.0, opponent="self",
        )
        self.assertEqual(progress["opponent"], 0)
        self.assertEqual(progress["opponent_name"], "self")


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------

class ConfigTests(TempDirTest):
    def _config(self, **kwargs) -> arena.MatchConfig:
        defaults = dict(
            seed=5, turns=10, bot_races=(1, 2, 3),
            work_dir=self.tmp / "work", out_dir=self.tmp / "out",
        )
        defaults.update(kwargs)
        return arena.MatchConfig(**defaults)

    def test_match_id_is_stable_and_specific(self):
        one = self._config()
        two = self._config()
        self.assertEqual(arena.match_id(one), arena.match_id(two))
        self.assertEqual(arena.match_id(one), "s5-t10-romulus-r1-3-std")
        self.assertNotEqual(
            arena.match_id(one), arena.match_id(self._config(seed=6))
        )
        self.assertIn(
            "plist-22", arena.match_id(self._config(shiplist="PLIST 22"))
        )

    def test_archive_id_defaults_to_match_id_and_accepts_a_probe_name(self):
        config = self._config()
        self.assertEqual(arena.archive_id(config), arena.match_id(config))
        probe = self._config(archive_name="17_dec_001_50t_early_romulus")
        self.assertEqual(
            arena.archive_id(probe), "17_dec_001_50t_early_romulus"
        )
        # A probe name renames the archive, not the configuration identity.
        self.assertEqual(arena.match_id(probe), arena.match_id(config))

    def test_archive_name_is_one_safe_path_component(self):
        for name in ("", "   ", ".", "..", "a/b", "a\\b", " a", "a\nb"):
            with self.subTest(name=name):
                with self.assertRaises(arena.MatchError):
                    arena.validate_config(self._config(archive_name=name))
        validated = arena.validate_config(
            self._config(archive_name="17_dec_001_50t_early_romulus")
        )
        self.assertEqual(
            validated.archive_name, "17_dec_001_50t_early_romulus"
        )

    def test_context_work_keeps_match_id_and_archive_uses_probe_name(self):
        config = arena.validate_config(
            self._config(
                archive_name="17_dec_001_50t_early_romulus", vpa_replay=False
            )
        )
        with mock.patch.object(arena, "fizz_path", return_value=FIZZ):
            context = arena._create_context(config)
        self.assertEqual(context.match_id, "17_dec_001_50t_early_romulus")
        self.assertEqual(
            context.archive,
            config.out_dir / "17_dec_001_50t_early_romulus",
        )
        self.assertEqual(
            context.work, config.work_dir / arena.match_id(config)
        )

    def test_validate_resolves_paths_and_races(self):
        config = arena.validate_config(self._config(bot_races="1-3"))
        self.assertEqual(config.bot_races, (1, 2, 3))
        self.assertTrue(config.work_dir.is_absolute())

    def test_validate_rejects_bad_values(self):
        cases = [
            dict(turns=0),
            dict(turns=-1),
            dict(seed=-1),
            dict(opponent="nobody"),
            dict(bot_races=tuple(range(1, 12))),
            dict(bot_races=()),
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(arena.MatchError):
                    arena.validate_config(self._config(**case))

    def test_validate_refuses_games_and_clients(self):
        for name in ("games", "clients"):
            with self.subTest(name=name):
                with self.assertRaises(arena.MatchError):
                    arena.validate_config(
                        self._config(work_dir=arena.ROOT / name / "scratch")
                    )
                with self.assertRaises(arena.MatchError):
                    arena.validate_config(
                        self._config(out_dir=arena.ROOT / name / "scratch")
                    )

    def test_default_work_dir_is_the_dedicated_ram_disk(self):
        expected = os.environ.get(
            "VGAP_ARENA_WORK", "/mnt/vgap-arena-ram/vgap-arena"
        )
        self.assertEqual(arena.DEFAULT_WORK_DIR, Path(expected))
        self.assertFalse(self._config().require_ram_work)

    def test_ram_guard_rejects_a_disk_directory(self):
        fstype, options = arena._mount_info(self.tmp)
        if fstype == "tmpfs" and "noswap" in options:
            self.skipTest(f"{self.tmp} is itself a noswap tmpfs")
        with self.assertRaises(arena.MatchError) as caught:
            arena._require_noswap_tmpfs(self.tmp)
        message = str(caught.exception)
        self.assertTrue(
            "not on tmpfs" in message or "without noswap" in message
        )

    def test_ram_guard_mentions_the_setup_script(self):
        with self.assertRaises(arena.MatchError) as caught:
            arena._require_noswap_tmpfs(self.tmp)
        self.assertIn("setup_vgap_ram.sh", str(caught.exception))


# ---------------------------------------------------------------------------
# state and resume
# ---------------------------------------------------------------------------

class StateTests(TempDirTest):
    def _context(self) -> arena.MatchContext:
        work = self.tmp / "work"
        return arena.MatchContext(
            config=arena.MatchConfig(
                work_dir=work, out_dir=self.tmp / "out", turns=5
            ),
            match_id="m",
            work=work,
            archive=self.tmp / "out" / "m",
            game=work / "game",
            turns_dir=work / "turns",
            logs_dir=work / "logs",
            sandboxes=work / "sandboxes",
            state_path=work / "state.json",
            progress_path=work / "progress.json",
            fizz=FIZZ,
            client_template=None,
            vpa_dir=self.tmp / "vpa",
        )

    def test_new_state_shape(self):
        state = arena.new_state(self._context())
        self.assertEqual(state["version"], arena.STATE_VERSION)
        self.assertEqual(state["completed"], 0)
        self.assertEqual(state["errors"], [])

    def test_series_name_reaches_state_config_and_match_json(self):
        context = self._context()
        context.config.series_name = "run-0004"
        state = arena.new_state(context)
        self.assertEqual(state["config"]["series_name"], "run-0004")
        match = arena.build_match_json(context, state, [], finished=False)
        self.assertEqual(match["series"], "run-0004")

    def test_probe_name_is_the_match_identity_in_json_and_report(self):
        context = self._context()
        context.config.archive_name = "17_dec_001_50t_early_romulus"
        context.match_id = "17_dec_001_50t_early_romulus"
        context.archive = self.tmp / "out" / "17_dec_001_50t_early_romulus"
        state = arena.new_state(context)
        match = arena.build_match_json(context, state, [], finished=False)
        self.assertEqual(match["match_id"], "17_dec_001_50t_early_romulus")
        self.assertEqual(match["archive_dir"], str(context.archive))
        report = arena.build_report(context, match)
        self.assertIn("17_dec_001_50t_early_romulus", report)
        self.assertIn("--archive-name 17_dec_001_50t_early_romulus", report)

    def test_reconcile_equal_turn(self):
        state = {"completed": 3}
        result, warnings = arena.reconcile_state(state, 4, 10)
        self.assertEqual(result["completed"], 3)
        self.assertEqual(warnings, [])

    def test_reconcile_game_ahead_warns(self):
        state = {"completed": 3}
        result, warnings = arena.reconcile_state(state, 5, 10)
        self.assertEqual(result["completed"], 4)
        self.assertEqual(len(warnings), 1)
        self.assertIn("ahead", warnings[0])

    def test_reconcile_game_behind_raises(self):
        with self.assertRaises(arena.MatchError):
            arena.reconcile_state({"completed": 3}, 2, 10)

    def test_reconcile_never_exceeds_requested_turns(self):
        result, _ = arena.reconcile_state({"completed": 1}, 9, 5)
        self.assertEqual(result["completed"], 5)

    def test_json_round_trip_and_errors_are_capped(self):
        path = self.tmp / "state.json"
        state = {"completed": 1, "errors": [], "warnings": []}
        for index in range(505):
            arena.append_error(state, f"e{index}")
            arena.append_warning(state, f"w{index}")
        self.assertEqual(len(state["errors"]), 500)
        self.assertEqual(len(state["warnings"]), 500)
        arena.write_json(path, state)
        self.assertEqual(arena.read_json(path), state)

    def test_read_json_of_missing_or_broken_file(self):
        self.assertIsNone(arena.read_json(self.tmp / "nope.json"))
        broken = self.tmp / "broken.json"
        broken.write_text("{", encoding="utf-8")
        self.assertIsNone(arena.read_json(broken))


# ---------------------------------------------------------------------------
# turn archive / client preparation
# ---------------------------------------------------------------------------

def _context(root: Path, turns: int = 2) -> arena.MatchContext:
    work = root / "work"
    return arena.MatchContext(
        config=arena.MatchConfig(
            work_dir=work, out_dir=root / "out", turns=turns
        ),
        match_id="m",
        work=work,
        archive=root / "out" / "m",
        game=work / "game",
        turns_dir=work / "turns",
        logs_dir=work / "logs",
        sandboxes=work / "sandboxes",
        state_path=work / "state.json",
        progress_path=work / "progress.json",
        fizz=FIZZ,
        client_template=None,
        vpa_dir=root / "vpa",
    )


class TurnArchiveTests(TempDirTest):
    def test_save_turn_inputs_and_never_overwrite(self):
        context = _context(self.tmp)
        context.game.mkdir(parents=True)
        (context.game / "player1.rst").write_bytes(b"first")
        (context.game / "player2.rst").write_bytes(b"second")
        (context.game / "player1.trn").write_bytes(b"turn-one")

        turn_dir = arena.save_turn_inputs(context, 1, (1, 2))
        self.assertEqual((turn_dir / "rst" / "player1.rst").read_bytes(), b"first")
        self.assertEqual((turn_dir / "trn" / "player1.trn").read_bytes(), b"turn-one")

        (context.game / "player1.rst").write_bytes(b"changed")
        arena.save_turn_inputs(context, 1, (1, 2))
        self.assertEqual((turn_dir / "rst" / "player1.rst").read_bytes(), b"first")

    def test_save_turn_inputs_overwrites_stale_attempt(self):
        context = _context(self.tmp)
        context.game.mkdir(parents=True)
        (context.game / "player1.rst").write_bytes(b"first")
        arena.save_turn_inputs(context, 1, (1,))
        (context.game / "player1.rst").write_bytes(b"retry")
        turn_dir = arena.save_turn_inputs(
            context, 1, (1,), overwrite_stale=True
        )
        self.assertEqual((turn_dir / "rst" / "player1.rst").read_bytes(), b"retry")

    def test_archive_contains_turns_without_a_final_rst_copy(self):
        turns = self.tmp / "turns"
        (turns / "t001" / "rst").mkdir(parents=True)
        (turns / "t001" / "rst" / "player1.rst").write_bytes(b"rst")
        destination = self.tmp / "out" / "turns.tar.gz"
        arena.create_turns_archive(turns, destination)
        with tarfile.open(destination, "r:gz") as archive:
            names = archive.getnames()
        self.assertIn("turns/t001/rst/player1.rst", names)
        # The final turn is the last tNNN/rst entry: no separate copy.
        self.assertFalse(any(name.startswith("final-rst") for name in names))


class SyncClientGameDataTests(TempDirTest):
    """The replay client must use this universe's map, names and ship list."""

    def test_game_files_replace_template_copies_case_insensitively(self):
        game = self.tmp / "game"
        client = self.tmp / "client"
        game.mkdir()
        client.mkdir()
        (game / "xyplan.dat").write_bytes(b"arena-map")
        (game / "planet.nm").write_bytes(b"arena-names")
        (game / "hullspec.dat").write_bytes(b"arena-hulls")
        (client / "XYPLAN.DAT").write_bytes(b"template-map")
        (client / "PLANET.NM").write_bytes(b"template-names")
        copied = arena.sync_client_game_data(game, client)
        self.assertIn("xyplan.dat", copied)
        # Overwritten under the client's existing (upper-case) name.
        self.assertEqual((client / "XYPLAN.DAT").read_bytes(), b"arena-map")
        self.assertEqual((client / "PLANET.NM").read_bytes(), b"arena-names")
        # A file the client does not have yet is added.
        self.assertEqual((client / "hullspec.dat").read_bytes(), b"arena-hulls")
        self.assertFalse((client / "xyplan.dat").exists())


class ArchiveVpaClientTests(TempDirTest):
    """The archived ``vpa/`` directory must be runnable on its own."""

    def _client(self) -> Path:
        client = self.tmp / "client"
        client.mkdir()
        for name in ("VPA1.DB", "VPA2.DB", "PLANET.NM", "GEN1.DAT",
                     "HULLFUNC.TXT", "UTIL1.DAT", "VPACLR1.INI"):
            (client / name).write_bytes(name.encode())
        (client / "player1.trn").write_bytes(b"turn")
        return client

    def test_copies_one_merged_db_and_the_final_rst(self):
        final = self.tmp / "final-rst"
        final.mkdir()
        (final / "player1.rst").write_bytes(b"final-1")
        (final / "player2.rst").write_bytes(b"final-2")
        target = arena.archive_vpa_client(
            self._client(), self.tmp / "vpa", final_rst=final
        )
        names = {entry.name for entry in target.iterdir()}
        self.assertTrue(
            {"PLANET.NM", "GEN1.DAT", "HULLFUNC.TXT",
             "UTIL1.DAT", "VPACLR1.INI", "PLAYER1.RST", "PLAYER2.RST"}
            <= names
        )
        # One merged master database for the whole galaxy, not 11 copies.
        self.assertIn("VPA1.DB", names)
        self.assertNotIn("VPA2.DB", names)
        self.assertEqual((target / "PLAYER1.RST").read_bytes(), b"final-1")
        self.assertEqual((target / "PLAYER2.RST").read_bytes(), b"final-2")
        # TRNs live in turns.tar.gz; a stale one must not shadow them.
        self.assertNotIn("player1.trn", {name.lower() for name in names})

    def test_rerun_removes_stale_files(self):
        target = self.tmp / "vpa"
        target.mkdir()
        (target / "stale.db").write_bytes(b"old")
        arena.archive_vpa_client(self._client(), target)
        self.assertFalse((target / "stale.db").exists())
        self.assertTrue((target / "VPA1.DB").exists())

    def test_normalizes_rst_password_and_aligns_stamp_to_gen(self):
        client = self._client()
        # GEN carries the replay's (patched) stamp and normalized password.
        gen_stamp = b"12-19-202611:33:48"
        gen = bytearray(200)
        gen[: len(gen_stamp)] = gen_stamp
        gen[108:128] = b"NOPASSWORD" + b" " * 10
        (client / "GEN1.DAT").write_bytes(gen)

        # Final RST has a different (raw) stamp and an empty password field.
        final = self.tmp / "final-rst"
        final.mkdir()
        rst_stamp = b"12-19-202611:33:13"
        rst = bytearray(_rst_bytes(rst_stamp, size=200))
        # password block at base(32)+108 = 140: zeros decode to spaces
        (final / "player1.rst").write_bytes(rst)

        target = arena.archive_vpa_client(client, self.tmp / "vpa", final_rst=final)

        archived = target / "PLAYER1.RST"
        self.assertEqual(arena._rst_stamp(archived), gen_stamp)
        data = archived.read_bytes()
        # Password was normalized to NOPASSWORD.
        self.assertEqual(data[140:150], b"NOPASSWORD")
        # GEN in archive stays normalized/untouched in meaning.
        archived_gen = (target / "GEN1.DAT").read_bytes()
        self.assertEqual(archived_gen[:18], gen_stamp)
        self.assertEqual(archived_gen[108:118], b"NOPASSWORD")

    def test_malformed_final_rst_does_not_crash(self):
        client = self._client()
        final = self.tmp / "final-rst"
        final.mkdir()
        # Too short / invalid pointer - should be copied as-is, no crash.
        (final / "player1.rst").write_bytes(b"tiny")
        target = arena.archive_vpa_client(client, self.tmp / "vpa", final_rst=final)
        self.assertEqual((target / "PLAYER1.RST").read_bytes(), b"tiny")


class PrepareVpaDirTests(TempDirTest):
    """Old archive copies must open in VPA without unpack/password prompts."""

    def _make_pair(self, directory: Path, race: int = 1) -> tuple[Path, Path]:
        directory.mkdir(parents=True, exist_ok=True)
        gen_stamp = b"12-19-202611:33:48"
        rst_stamp = b"12-19-202611:33:13"
        gen = bytearray(200)
        gen[: len(gen_stamp)] = gen_stamp
        gen[108:128] = b"NOPASSWORD" + b" " * 10
        gen_path = directory / f"GEN{race}.DAT"
        gen_path.write_bytes(gen)

        rst = bytearray(_rst_bytes(rst_stamp, size=200))
        # password block at base(32)+108 = 140: zeros decode to spaces
        rst_path = directory / f"PLAYER{race}.RST"
        rst_path.write_bytes(rst)
        return rst_path, gen_path

    def test_prepare_vpa_dir_fixes_stamp_and_password(self):
        rst_path, gen_path = self._make_pair(self.tmp / "view")
        before_gen = gen_path.read_bytes()

        summary = arena.prepare_vpa_dir(self.tmp / "view")

        self.assertIn(1, summary)
        self.assertTrue(summary[1]["rst_stamp"])
        self.assertTrue(summary[1]["password"])
        self.assertEqual(arena._rst_stamp(rst_path), b"12-19-202611:33:48")
        self.assertEqual(rst_path.read_bytes()[140:150], b"NOPASSWORD")
        # Normalized GEN stays normalized (idempotent/no semantic change).
        self.assertEqual(gen_path.read_bytes(), before_gen)

    def test_prepare_vpa_dir_is_idempotent(self):
        rst_path, _gen_path = self._make_pair(self.tmp / "view")
        arena.prepare_vpa_dir(self.tmp / "view")
        after_first = rst_path.read_bytes()
        summary = arena.prepare_vpa_dir(self.tmp / "view")
        self.assertEqual(rst_path.read_bytes(), after_first)
        self.assertFalse(summary[1]["rst_stamp"])
        self.assertFalse(summary[1]["password"])

    def test_prepare_vpa_dir_does_not_touch_archive_source(self):
        source = self.tmp / "archive-vpa"
        self._make_pair(source)
        source_rst_before = (source / "PLAYER1.RST").read_bytes()
        view = self.tmp / "view"
        shutil.copytree(source, view)

        arena.prepare_vpa_dir(view)

        # Source archive is untouched; only the copy is prepared.
        self.assertEqual((source / "PLAYER1.RST").read_bytes(), source_rst_before)
        self.assertEqual(arena._rst_stamp(view / "PLAYER1.RST"), b"12-19-202611:33:48")

    def test_prepare_vpa_dir_malformed_files_do_not_crash(self):
        view = self.tmp / "view"
        view.mkdir()
        (view / "PLAYER1.RST").write_bytes(b"tiny")
        (view / "GEN1.DAT").write_bytes(b"bad")
        summary = arena.prepare_vpa_dir(view)
        self.assertEqual((view / "PLAYER1.RST").read_bytes(), b"tiny")
        self.assertEqual((view / "GEN1.DAT").read_bytes(), b"bad")
        self.assertIn(1, summary)

    def test_vpa_prepare_cli(self):
        import subprocess
        import sys

        view = self.tmp / "view"
        self._make_pair(view)
        cmd = [sys.executable, "-m", "bots.tools.vpa_prepare", str(view)]
        proc = subprocess.run(
            cmd,
            cwd=str(Path(__file__).resolve().parents[1]),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(arena._rst_stamp(view / "PLAYER1.RST"), b"12-19-202611:33:48")
        self.assertEqual((view / "PLAYER1.RST").read_bytes()[140:150], b"NOPASSWORD")


# ---------------------------------------------------------------------------
# bot seat staging (RST + xyplan.dat + the bot's other game-dir inputs)
# ---------------------------------------------------------------------------

class StageRstTests(TempDirTest):
    """``stage_rst`` must hand the bot the same inputs as a proper seat.

    The bot reads planet coordinates from ``xyplan.dat`` next to the RST
    (FIX-101: without it the arena seat played blind), the ship list from the
    spec DATs and MaxPlanetaryIncome from ``pconfig.src``.
    """

    def _game(self, *, xyplan: bool = True, inputs: bool = True) -> Path:
        game = self.tmp / "game"
        game.mkdir(parents=True, exist_ok=True)
        (game / "player1.rst").write_bytes(b"rst-1")
        (game / "player2.rst").write_bytes(b"rst-2")
        if xyplan:
            (game / "xyplan.dat").write_bytes(b"map-v1")
        if inputs:
            for name in arena.BOT_SEAT_INPUT_FILES:
                (game / name).write_bytes(f"input:{name}".encode())
        # Files the bot never reads from the RST directory must not be staged.
        (game / "race.nm").write_bytes(b"names")
        (game / "shiplist.txt").write_bytes(b"list")
        return game

    def _staged_names(self, target: Path) -> set[str]:
        return {entry.name for entry in target.iterdir() if entry.is_file()}

    def test_staging_contains_xyplan_and_bot_inputs(self):
        game = self._game()
        target = self.tmp / "seat" / "in"

        staged = arena.stage_rst(game, target, (1, 2))

        self.assertEqual(staged, [1, 2])
        self.assertEqual((target / "player1.rst").read_bytes(), b"rst-1")
        self.assertEqual((target / "xyplan.dat").read_bytes(), b"map-v1")
        for name in arena.BOT_SEAT_INPUT_FILES:
            self.assertEqual(
                (target / name).read_bytes(),
                f"input:{name}".encode(),
                name,
            )
        self.assertEqual(
            self._staged_names(target),
            {"player1.rst", "player2.rst", "xyplan.dat",
             *arena.BOT_SEAT_INPUT_FILES},
        )

    def test_uppercase_xyplan_is_staged_under_the_canonical_name(self):
        game = self._game(xyplan=False)
        (game / "XYPLAN.DAT").write_bytes(b"map-upper")
        target = self.tmp / "in"

        arena.stage_rst(game, target, (1,))

        self.assertEqual((target / "xyplan.dat").read_bytes(), b"map-upper")

    def test_missing_xyplan_is_a_clear_error(self):
        game = self._game(xyplan=False)

        with self.assertRaises(arena.MatchError) as caught:
            arena.stage_rst(game, self.tmp / "in", (1,))

        message = str(caught.exception)
        self.assertIn("xyplan.dat", message)
        self.assertIn(str(game), message)

    def test_missing_xyplan_stops_the_bot_seat_before_any_bot_call(self):
        context = _context(self.tmp)
        context.game.mkdir(parents=True)
        (context.game / "player1.rst").write_bytes(b"rst-1")
        calls: list[list[str]] = []

        def fake(command, **kwargs):
            calls.append(command)
            return 0, "", 0.0

        with self.assertRaises(arena.MatchError):
            arena.play_bot_seat(
                context, (1,), self.tmp / "mp", 1, lambda message: None,
                run_command_fn=fake,
            )
        self.assertEqual(calls, [])

    def test_optional_inputs_are_copied_only_when_present(self):
        game = self._game(inputs=False)
        target = self.tmp / "in"

        arena.stage_rst(game, target, (1,))

        self.assertEqual(
            self._staged_names(target), {"player1.rst", "xyplan.dat"}
        )

    def test_bot_seat_plays_all_races_with_one_play_many_call(self):
        context = _context(self.tmp)
        context.config.bot_races = (1, 2)
        context.game = self._game()
        calls: list[list[str]] = []

        def fake(command, **kwargs):
            calls.append(command)
            return 0, "played player1.rst\nplayed player2.rst", 0.0

        arena.play_bot_seat(
            context,
            context.mp_races,
            self.tmp / "mp",
            1,
            lambda message: None,
            run_command_fn=fake,
        )
        # One process per seat/turn, not one per race.
        self.assertEqual(len(calls), 1)
        command = calls[0]
        self.assertIn("play-many", command)
        self.assertEqual(command[command.index("--races") + 1], "1,2")
        self.assertEqual(
            command[command.index("--in-dir") + 1],
            str(self.tmp / "mp" / "in"),
        )
        self.assertEqual(
            command[command.index("--out-dir") + 1],
            str(self.tmp / "mp" / "out"),
        )
        self.assertEqual(command[command.index("--fizz") + 1], str(FIZZ))
        self.assertEqual(
            command[command.index("--decisions-dir") + 1],
            str(self.tmp / "mp" / "decisions" / "turn001"),
        )
        self.assertEqual(command[command.index("--allies") + 1], "1,2")
        # 0 is the CLI default (auto): no need to spell it out.
        self.assertNotIn("--workers", command)

    def test_bot_seat_passes_the_configured_worker_count(self):
        context = _context(self.tmp)
        context.config.bot_races = (1, 2)
        context.config.bot_workers = 3
        context.game = self._game()
        calls: list[list[str]] = []

        def fake(command, **kwargs):
            calls.append(command)
            return 0, "", 0.0

        arena.play_bot_seat(
            context, context.mp_races, self.tmp / "mp", 1,
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(len(calls), 1)
        command = calls[0]
        self.assertEqual(command[command.index("--workers") + 1], "3")

    def test_bot_seat_failure_reports_the_play_many_tail(self):
        context = _context(self.tmp)
        context.config.bot_races = (1, 2)
        context.game = self._game()

        def fake(command, **kwargs):
            return 1, "first race ok\nrace 2: boom", 0.5

        with self.assertRaises(arena.MatchError) as caught:
            arena.play_bot_seat(
                context, context.mp_races, self.tmp / "mp", 1,
                lambda message: None, run_command_fn=fake,
            )
        message = str(caught.exception)
        self.assertIn("play-many", message)
        self.assertIn("boom", message)

    def test_restaging_updates_copies_and_keeps_bot_state(self):
        game = self._game()
        target = self.tmp / "in"
        arena.stage_rst(game, target, (1,))
        # Bot state written next to the RST (expansion route book) belongs to
        # the seat, not to the staging step: it must survive the next turn.
        route_book = target / ".mp_player-routes-1.json"
        route_book.write_text("{}", encoding="utf-8")

        (game / "xyplan.dat").write_bytes(b"map-v2")
        (game / "pconfig.src").write_bytes(b"pconfig-v2")
        (game / "player1.rst").write_bytes(b"rst-1-turn2")
        arena.stage_rst(game, target, (1,))

        self.assertEqual((target / "xyplan.dat").read_bytes(), b"map-v2")
        self.assertEqual((target / "pconfig.src").read_bytes(), b"pconfig-v2")
        self.assertEqual((target / "player1.rst").read_bytes(), b"rst-1-turn2")
        self.assertTrue(route_book.exists())


class PrepareClientTests(TempDirTest):
    def _template(self) -> Path:
        template = self.tmp / "template"
        template.mkdir()
        for name in ("FIZZ.BIN", "beamspec.dat", "hullspec.dat", "race.nm"):
            (template / name).write_bytes(b"static")
        for name in ("VPA1.DB", "VPA2.DB", "PLAYER1.RST", "PLAYER2.TRN",
                     "GEN1.DAT", "PDATA3.DIS", "CONTROL.DAT", "VPACLR1.INI"):
            (template / name).write_bytes(b"state")
        (template / "TRN-SNAPSHOT").mkdir()
        (template / "TRN-SNAPSHOT" / "PLAYER1.TRN").write_bytes(b"old")
        return template

    def test_copy_strips_state_and_keeps_static_files(self):
        template = self._template()
        client = arena.prepare_client(template, self.tmp / "client")
        names = {entry.name for entry in client.iterdir()}
        self.assertTrue({"FIZZ.BIN", "beamspec.dat", "hullspec.dat",
                         "race.nm", "VPACLR1.INI"} <= names)
        self.assertFalse(
            {"VPA1.DB", "VPA2.DB", "PLAYER1.RST", "PLAYER2.TRN", "GEN1.DAT",
             "PDATA3.DIS", "CONTROL.DAT", "TRN-SNAPSHOT"} & names
        )
        # the template itself is untouched
        self.assertTrue((template / "VPA1.DB").exists())

    def test_existing_destination_is_replaced(self):
        template = self._template()
        destination = self.tmp / "client"
        destination.mkdir()
        (destination / "stale").write_text("x")
        client = arena.prepare_client(template, destination)
        self.assertFalse((client / "stale").exists())


class AlignCollectedTokensTests(TempDirTest):
    """Seed 201: mixed seat tokens froze all ship movement in PHost."""

    def _trn(self, game: Path, race: int, token: bytes) -> Path:
        from vgap_bot.model import TrnCommand, TrnFile, TrnHeader
        from vgap_bot.trn import write_trn

        trn = TrnFile(
            header=TrnHeader(player=race, timestamp=b"12-13-202602:54:37"),
            commands=[TrnCommand.words(0x02, 1, 5)],
        )
        path = game / f"player{race}.trn"
        write_trn(path, trn, ids=token, share_ids=False)
        return path

    def test_mismatched_seat_tokens_are_aligned(self):
        from vgap_bot.trn import read_trn

        game = self.tmp / "game"
        game.mkdir()
        self._trn(game, 9, b"\x00" * 44)  # bot seat: zero token
        self._trn(game, 1, b"\xdf\x33" + b"\x00" * 42)  # Romulus seat
        logs: list[str] = []

        rewritten = arena.align_collected_tokens(game, (9, 1), logs.append)

        self.assertEqual(rewritten, 1)
        self.assertTrue(any("aligned" in message for message in logs))
        tokens = {read_trn(game / f"player{race}.trn").footer.ids
                  for race in (9, 1)}
        self.assertEqual(len(tokens), 1)

    def test_already_aligned_tokens_are_left_alone(self):
        game = self.tmp / "game"
        game.mkdir()
        self._trn(game, 9, b"\x00" * 44)
        self._trn(game, 1, b"\x00" * 44)
        before = (game / "player1.trn").read_bytes()

        rewritten = arena.align_collected_tokens(
            game, (9, 1), lambda message: None
        )

        self.assertEqual(rewritten, 0)
        self.assertEqual((game / "player1.trn").read_bytes(), before)


# ---------------------------------------------------------------------------
# VPA replay command order
# ---------------------------------------------------------------------------

class HostLogGuardTests(unittest.TestCase):
    def test_abyss_and_shared_copy_are_scanned(self):
        text = (
            "This is Turn #5.\n"
            "WARNING: Player 1 and player 7 are using the same registered "
            "copy of PLANETS!\n"
            "    They will be plunged into the PHP Abyss!\n"
        )
        findings = arena.scan_host_log(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(any("same registered copy" in item for item in findings))
        self.assertTrue(any("PHP Abyss" in item for item in findings))

    def test_abyss_is_fatal_but_red_alert_is_not(self):
        self.assertTrue(arena.fatal_host_finding(
            "WARNING: Player 1 and player 7 are using the same registered "
            "copy of PLANETS!"
        ))
        self.assertTrue(arena.fatal_host_finding(
            "    They will be plunged into the PHP Abyss!"
        ))
        self.assertFalse(arena.fatal_host_finding(
            "Red Alert! Turn ignored for player 4"
        ))

    def test_clean_log_has_no_findings(self):
        self.assertEqual(
            arena.scan_host_log("Turn #5 resolved, 11 races.\n"), []
        )

    def test_towing_and_yellow_alert_are_scanned(self):
        # The series brief said "0 host-warnings" because these lines were
        # not in the marker list: a Yellow Alert deletes the commands too.
        text = (
            "WARNING: Towing ship (70) and tow target (385) have "
            "different coordinates!\n"
            "WARNING: Status of player7.trn is YELLOW !\n"
            "player7.trn : Yellow Alert\n"
            "All commands that could cause this alert have been deleted.\n"
        )
        findings = arena.scan_host_log(text)
        self.assertTrue(
            any("Towing ship" in item for item in findings), findings
        )
        self.assertTrue(
            any("Yellow Alert" in item for item in findings), findings
        )
        # A deleted command set is a warning, not an invalid match.
        for finding in findings:
            self.assertFalse(arena.fatal_host_finding(finding))


class StoreTrnActionsTests(TempDirTest):
    """The replay keeps the bot orders next to the RST state."""

    def test_replay_appends_orders_to_the_aggregated_database(self):
        from bots.tools.vpa_actions import read_actions
        from bots.tools.vpadb import TURN_HEADER_SIZE
        from vgap_bot.model import TrnCommand, TrnFile, TrnHeader
        from vgap_bot.trn import write_trn

        db = self.tmp / "VPA1.DB"
        header = (
            b"TURN"
            + struct.pack("<IH", 0, 1)
            + b"\x00" * 18
            + b"\x00" * 88
        )
        self.assertEqual(len(header), TURN_HEADER_SIZE)
        db.write_bytes(b"VPA Database\r\n\x06" + header)

        trn_dir = self.tmp / "turns" / "t001" / "trn"
        trn_dir.mkdir(parents=True)
        write_trn(
            trn_dir / "player1.trn",
            TrnFile(
                header=TrnHeader(player=1, timestamp=b"12-13-202612:00:00"),
                commands=[TrnCommand.words(0x02, 5, 7)],
            ),
            fizz=b"\x00" * 204,
        )

        logs: list[str] = []
        errors = arena._store_trn_actions(
            self.tmp / "turns", db, logs.append
        )
        self.assertEqual(errors, [])
        self.assertTrue(any("stored bot orders" in line for line in logs))
        actions = read_actions(db)
        self.assertEqual(actions[1]["races"]["1"][0]["command"], "speed")
        self.assertEqual(actions[1]["races"]["1"][0]["value"], [7])


class ReplayTests(TempDirTest):
    def _turns(self, completed: int = 1) -> Path:
        turns = self.tmp / "turns"
        for turn in range(1, completed + 1):
            rst = turns / f"t{turn:03d}" / "rst"
            rst.mkdir(parents=True)
            for race in range(1, 12):
                (rst / f"player{race}.rst").write_bytes(b"\x00" * 8)
        return turns

    def _trn(self, turns: Path, turn: int, race: int,
             commands: list) -> Path:
        from vgap_bot.model import TrnFile, TrnHeader
        from vgap_bot.trn import write_trn

        trn_dir = turns / f"t{turn:03d}" / "trn"
        trn_dir.mkdir(parents=True, exist_ok=True)
        path = trn_dir / f"player{race}.trn"
        write_trn(
            path,
            TrnFile(
                header=TrnHeader(
                    player=race, timestamp=b"12-13-202612:00:00"
                ),
                commands=commands,
            ),
            fizz=b"\x00" * 204,
        )
        return path

    def test_race_one_runs_last_and_missing_db_is_reported(self):
        client = self.tmp / "client"
        client.mkdir()
        calls: list[list[str]] = []

        def fake(command, **kwargs):
            calls.append(command)
            return 0, "", 0.0

        errors = arena.replay_turns(
            self._turns(1), 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual([call[1] for call in calls],
                         ["2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "1"])
        self.assertTrue(any("VPA database missing" in error for error in errors))

    def test_orders_are_applied_before_the_second_vpa_run(self):
        from vgap_host.formats import Planet
        from vgap_bot.model import TrnCommand

        turns = self._turns(1)
        self._trn(turns, 1, 1, [TrnCommand.words(0x16, 17, 42)])
        self._trn(turns, 1, 2, [TrnCommand.words(0x16, 48, 77)])
        client = self.tmp / "client"
        client.mkdir()
        for race, planet, mines in ((1, 17, 10), (2, 48, 20)):
            record = Planet(pNum=race, Id=planet, mines=mines).pack()
            (client / f"PDATA{race}.DAT").write_bytes(
                struct.pack("<h", 1) + record + b"\x00" * 10
            )
        seen: list[tuple[str, int | None, int | None]] = []

        def mines(race: int, planet: int) -> int | None:
            path = client / f"PDATA{race}.DAT"
            if not path.exists():
                return None
            record = path.read_bytes()[2:2 + 85]
            if struct.unpack_from("<h", record, 2)[0] != planet:
                return None
            return struct.unpack_from("<h", record, 7)[0]

        def fake(command, **kwargs):
            if command[1] == "1":
                # VPA regenerates the TRN; the replay must clean it up.
                (client / "player1.trn").write_bytes(b"generated")
            seen.append((command[1], mines(1, 17), mines(2, 48)))
            return 0, "", 0.0

        arena.replay_turns(
            turns, 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        # 11 races in the first pass, then race 1 once more for the orders.
        self.assertEqual([race for race, _p1, _p2 in seen],
                         ["2", "3", "4", "5", "6", "7", "8", "9", "10",
                          "11", "1", "1"])
        # Every race's TRN is applied, not only race 1's, and only after
        # the RST pass: the first 11 runs still see the RST state.
        self.assertEqual({(p1, p2) for _race, p1, p2 in seen[:11]},
                         {(10, 20)})
        self.assertEqual((seen[-1][1], seen[-1][2]), (42, 77))
        self.assertFalse((client / "player1.trn").exists())

    def test_second_vpa_run_happens_every_turn(self):
        from vgap_bot.model import TrnCommand
        from vgap_host.formats import Planet

        turns = self._turns(2)
        for turn in (1, 2):
            self._trn(turns, turn, 1, [TrnCommand.words(0x16, 17, 42)])
        client = self.tmp / "client"
        client.mkdir()
        (client / "PDATA1.DAT").write_bytes(
            struct.pack("<h", 1) + Planet(pNum=1, Id=17).pack() + b"\x00" * 10
        )
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            return 0, "", 0.0

        arena.replay_turns(
            turns, 2, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        # 12 runs in each of the 2 turns, not only in the last one.
        self.assertEqual(len(calls), 24)
        self.assertEqual(calls[-2:], ["1", "1"])

    def test_second_vpa_run_is_skipped_without_trn(self):
        client = self.tmp / "client"
        client.mkdir()
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            return 0, "", 0.0

        arena.replay_turns(
            self._turns(1), 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(calls, ["2", "3", "4", "5", "6", "7", "8", "9",
                                 "10", "11", "1"])

    def test_second_vpa_run_failure_is_reported(self):
        from vgap_bot.model import TrnCommand
        from vgap_host.formats import Planet

        turns = self._turns(1)
        self._trn(turns, 1, 1, [TrnCommand.words(0x16, 17, 42)])
        client = self.tmp / "client"
        client.mkdir()
        (client / "PDATA1.DAT").write_bytes(
            struct.pack("<h", 1) + Planet(pNum=1, Id=17).pack() + b"\x00" * 10
        )
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            if len(calls) == 12:
                return 1, "boom", 0.1
            return 0, "", 0.1

        errors = arena.replay_turns(
            turns, 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(len(calls), 12)
        self.assertTrue(any("VPA race 1" in error for error in errors))

    def test_vpa_failure_stops_the_turn(self):
        client = self.tmp / "client"
        client.mkdir()
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            return (1, "boom", 0.1) if command[1] == "5" else (0, "", 0.1)

        errors = arena.replay_turns(
            self._turns(1), 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(calls, ["2", "3", "4", "5"])
        self.assertTrue(any("VPA race 5" in error for error in errors))

    def test_missing_turn_directory_is_reported(self):
        client = self.tmp / "client"
        client.mkdir()
        errors = arena.replay_turns(
            self.tmp / "nothing", 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=lambda *a, **k: (0, "", 0.0),
        )
        self.assertTrue(any("no saved RST" in error for error in errors))

    def test_vpa_path_too_long_is_reported(self):
        # VPA exits 0 and writes nothing when the game path is too long, so
        # the replay must inspect its output instead of trusting the code.
        client = self.tmp / "client"
        client.mkdir()
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            return 0, "Game directory path too long (70 chars, max 66)", 0.0

        errors = arena.replay_turns(
            self._turns(1), 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(calls, ["2"])
        self.assertTrue(
            any("rejected the game directory" in error for error in errors)
        )

    def test_vpa_crash_is_reported_despite_exit_code_zero(self):
        # VPA exits 0 after an EAccessViolation and stores nothing for the
        # turn (s1003, turns 51-52); the replay must not treat that as success.
        client = self.tmp / "client"
        client.mkdir()
        calls: list[str] = []

        def fake(command, **kwargs):
            calls.append(command[1])
            return (
                0,
                "An unhandled exception occurred at $0000000000519AB9:\n"
                "EAccessViolation: Access violation",
                0.0,
            )

        errors = arena.replay_turns(
            self._turns(1), 1, client, self.tmp / "vpa",
            lambda message: None, run_command_fn=fake,
        )
        self.assertEqual(calls, ["2"])
        self.assertTrue(any("crashed" in error for error in errors))

    def test_replay_client_path_is_short_and_unique(self):
        work = Path("/mnt/vgap-arena-ram/vgap-arena")
        identifier = "s1001-t100-romulus-r2,6-7,9,11-std"
        path = arena.replay_client_dir(work, identifier)
        self.assertLess(len(str(path)), arena.VPA_MAX_GAME_PATH)
        self.assertEqual(path.parent, work)
        self.assertNotEqual(path, arena.replay_client_dir(work, identifier + "x"))
        self.assertEqual(path, arena.replay_client_dir(work, identifier))


# ---------------------------------------------------------------------------
# VPA host stamps (two turns in the same second)
# ---------------------------------------------------------------------------

def _rst_bytes(stamp: bytes, size: int = 200) -> bytes:
    """A minimal RST whose general-section pointer points at byte 32."""
    data = bytearray(size)
    struct.pack_into("<I", data, arena._RST_GENERAL_POINTER, 33)
    data[32 : 32 + len(stamp)] = stamp
    return bytes(data)


class StampTests(TempDirTest):
    def test_read_and_write_stamp(self):
        path = self.tmp / "player1.rst"
        path.write_bytes(_rst_bytes(b"12-12-202623:37:27"))
        self.assertEqual(arena._rst_stamp(path), b"12-12-202623:37:27")
        self.assertTrue(arena._set_rst_stamp(path, b"12-12-202623:37:28"))
        self.assertEqual(arena._rst_stamp(path), b"12-12-202623:37:28")
        self.assertFalse(arena._set_rst_stamp(path, b"12-12-202623:37:28"))

    def test_bump_stamp(self):
        self.assertEqual(
            arena._bump_stamp(b"12-12-202623:37:27"),
            b"12-12-202623:37:28",
        )
        self.assertEqual(
            arena._bump_stamp(b"12-31-202623:59:59"),
            b"01-01-202700:00:00",
        )
        self.assertNotEqual(
            arena._bump_stamp(b"not-a-timestamp!!!"), b"not-a-timestamp!!!"
        )

    def test_repeated_stamp_is_patched_before_vpa(self):
        turns = self.tmp / "turns"
        stamp = b"12-12-202623:37:27"
        for turn in (1, 2):
            rst = turns / f"t{turn:03d}" / "rst"
            rst.mkdir(parents=True)
            for race in range(1, 12):
                (rst / f"player{race}.rst").write_bytes(_rst_bytes(stamp))
        client = self.tmp / "client"
        client.mkdir()
        seen: list[bytes] = []

        def fake(command, **kwargs):
            race = command[1]
            path = client / f"player{race}.rst"
            seen.append(arena._rst_stamp(path))
            return 0, "", 0.0

        arena.replay_turns(
            turns, 2, client, self.tmp / "vpa", lambda message: None,
            run_command_fn=fake,
        )
        first_turn = seen[:11]
        second_turn = seen[11:]
        self.assertEqual(set(first_turn), {stamp})
        self.assertEqual(set(second_turn), {b"12-12-202623:37:28"})

    def test_missing_turns_lists_gaps(self):
        self.assertEqual(arena.missing_turns([1, 2, 4], 4), [3])
        self.assertEqual(arena.missing_turns([1, 2, 3], 3), [])
        self.assertEqual(arena.missing_turns([], 2), [1, 2])


# ---------------------------------------------------------------------------
# Romulus command
# ---------------------------------------------------------------------------

class RomulusCommandTests(unittest.TestCase):
    def test_default_command_uses_the_launcher(self):
        command = arena.romulus_command(
            arena.MatchConfig(), Path("/g"), Path("/s")
        )
        self.assertEqual(command[0], str(arena.DEFAULT_ROMULUS))
        self.assertEqual(command[1:], ["-g", "/g", "-s", "/s", "-k"])

    def test_placeholders_are_substituted(self):
        config = arena.MatchConfig(
            romulus_cmd="{python} {game}/x {sandbox}/y {fizz}"
        )
        command = arena.romulus_command(
            config, Path("/g"), Path("/s"), Path("/f")
        )
        self.assertEqual(command, ["{python}", "/g/x", "/s/y", "/f"])


# ---------------------------------------------------------------------------
# lock
# ---------------------------------------------------------------------------

class LockTests(TempDirTest):
    def test_second_lock_fails_until_released(self):
        directory = self.tmp / "match"
        with arena.match_lock(directory):
            with self.assertRaises(arena.MatchError):
                with arena.match_lock(directory):
                    pass
        with arena.match_lock(directory):
            self.assertTrue((directory / ".lock").exists())


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

class CliTests(TempDirTest):
    def test_parser_defaults(self):
        args = arena.build_parser().parse_args([])
        self.assertEqual(args.turns, 100)
        self.assertEqual(args.bot_races, "1-6")
        self.assertEqual(args.opponent, "romulus")
        self.assertIsNone(args.archive_name)
        self.assertTrue(args.vpa_replay)

    def test_archive_name_flag_reaches_the_config(self):
        args = arena.build_parser().parse_args(
            ["--archive-name", "17_dec_001_50t_early_romulus"]
        )
        self.assertEqual(
            arena.config_from_args(args).archive_name,
            "17_dec_001_50t_early_romulus",
        )

    def test_config_from_args_flags(self):
        args = arena.build_parser().parse_args(
            [
                "--resume", "--force", "--no-vpa-replay",
                "--romulus-cmd", "native-romulus {game}",
                "--shiplist", "plist-22",
            ]
        )
        config = arena.config_from_args(args)
        self.assertTrue(config.resume)
        self.assertTrue(config.force)
        self.assertFalse(config.vpa_replay)
        self.assertEqual(config.romulus_cmd, "native-romulus {game}")
        self.assertEqual(config.shiplist, "plist-22")

    def test_invalid_turns_exit_code_2(self):
        code = arena.main(
            [
                "--turns", "0",
                "--work-dir", str(self.tmp / "work"),
                "--out", str(self.tmp / "out"),
                "--no-vpa-replay",
            ]
        )
        self.assertEqual(code, 2)
        self.assertFalse((self.tmp / "work").exists())

    def test_help_is_available(self):
        with self.assertRaises(SystemExit) as caught:
            with redirect_stdout(io.StringIO()):
                arena.main(["--help"])
        self.assertEqual(caught.exception.code, 0)


# ---------------------------------------------------------------------------
# integration: a real 2-turn universe, Romulus mocked, no games/G1
# ---------------------------------------------------------------------------

@unittest.skipUnless(
    os.environ.get("ARENA_INTEGRATION"),
    "set ARENA_INTEGRATION=1 to run the PHost integration match",
)
class IntegrationTests(TempDirTest):
    def _fake_romulus(self) -> Path:
        script = self.tmp / "fake_romulus.py"
        script.write_text(
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            "game, sandbox, fizz = map(Path, sys.argv[1:4])\n"
            "for rst in sorted(game.glob('player*.rst')):\n"
            "    race = int(rst.stem.replace('player', ''))\n"
            "    subprocess.run(\n"
            "        [sys.executable, '-m', 'vgap_bot', 'make-trn', str(rst),\n"
            "         str(sandbox / f'player{race}.trn'), '--fizz', str(fizz)],\n"
            "        check=True,\n"
            "    )\n",
            encoding="utf-8",
        )
        return script

    def test_two_turn_match_with_mocked_romulus(self):
        script = self._fake_romulus()
        command = (
            f"{sys.executable} {script} {{game}} {{sandbox}} {{fizz}}"
        )
        config = arena.MatchConfig(
            seed=5,
            turns=2,
            bot_races=(1, 2, 3, 4, 5, 6),
            opponent="romulus",
            work_dir=self.tmp / "work",
            out_dir=self.tmp / "out",
            romulus_cmd=command,
            vpa_replay=False,
        )
        with mock.patch.dict(os.environ, {"VGAP_ARENA_FIZZ": str(FIZZ)}):
            code = arena.run_match(config)
        self.assertEqual(code, 0)

        archive = self.tmp / "out" / arena.match_id(config)
        self.assertTrue((archive / "match.json").exists())
        self.assertTrue((archive / "REPORT.md").exists())
        self.assertTrue((archive / "turns.tar.gz").exists())
        self.assertTrue((archive / "logs.tar.gz").exists())
        self.assertFalse((archive / "turns").exists())
        self.assertFalse((archive / "final-rst").exists())
        self.assertTrue((archive / "metrics.json").exists())
        self.assertTrue((archive / "ANALYSIS.md").exists())
        self.assertFalse((archive / "vpa").exists())

        match = json.loads((archive / "match.json").read_text(encoding="utf-8"))
        self.assertTrue(match["finished"])
        self.assertEqual(match["turns_completed"], 2)
        self.assertEqual(match["races"]["mp"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(match["races"]["opponent"], [7, 8, 9, 10, 11])
        self.assertEqual(match["errors"], [])
        self.assertEqual(match["vpa_replay_errors"], [])

        with tarfile.open(archive / "turns.tar.gz", "r:gz") as turns:
            names = turns.getnames()
        self.assertIn("turns/t001/rst/player1.rst", names)
        self.assertIn("turns/t002/trn/player11.trn", names)
        self.assertFalse(any(name.startswith("final-rst") for name in names))


if __name__ == "__main__":
    unittest.main()
