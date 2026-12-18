"""Tests for the native The Q runner (``runner.py``) and its launcher."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bots.tournament.theq_native import runner
from vgap_bot.trn import read_trn

ROOT = Path(__file__).resolve().parents[3]
WRAPPER = ROOT / "bots" / "tournament" / "theq-native" / "run_theq_native.sh"
SCRIPT = Path(
    os.environ.get("THEQ_SCRIPT", "/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q")
)
GAME_CANDIDATES = (
    Path(
        "/mnt/vgap-arena-ram/vgap-arena/"
        "s1001-t50-romulus-r2,5,7,9-10-std/game"
    ),
    Path("/home/max/DOS_F/PHOST025/MH-001"),
)


class ParseTests(unittest.TestCase):
    def test_parse_races(self):
        self.assertEqual(runner.parse_races("1,2,10"), [1, 2, 10])
        self.assertEqual(runner.parse_races("3-5"), [3, 4, 5])
        self.assertEqual(runner.parse_races("1,1,2"), [1, 2])
        with self.assertRaises(runner.RunnerError):
            runner.parse_races("0")
        with self.assertRaises(runner.RunnerError):
            runner.parse_races("9-7")

    def test_parse_seed(self):
        self.assertEqual(runner.parse_seed(None), 0x0C00)
        self.assertEqual(runner.parse_seed("123"), 123)
        self.assertEqual(runner.parse_seed("0x10"), 16)
        self.assertEqual(runner.parse_seed("time"), "time")


class WrapperTests(unittest.TestCase):
    def test_wrapper_is_executable_and_prints_usage(self):
        self.assertTrue(WRAPPER.is_file())
        self.assertTrue(os.access(WRAPPER, os.X_OK))
        result = subprocess.run(
            [str(WRAPPER), "-h"], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("Usage:", result.stdout)
        self.assertIn("-r LIST", result.stdout)

    def test_wrapper_requires_arguments(self):
        result = subprocess.run(
            [str(WRAPPER)], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(result.returncode, 2)


class QNamesStagingTests(unittest.TestCase):
    """Builtin 0x0e needs QNAMES.TXT in the game directory."""

    def test_stages_qnames_next_to_script(self):
        source = SCRIPT.parent / "QNAMES.TXT"
        if not source.is_file():
            self.skipTest("QNAMES.TXT not available: %s" % source)
        with tempfile.TemporaryDirectory(prefix="theq_qnames_") as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            script_dir = Path(tmp) / "q"
            script_dir.mkdir()
            shutil.copy2(source, script_dir / "QNAMES.TXT")
            script = script_dir / "QPLAYER.Q"

            staged = runner._stage_qnames(game, script)
            self.assertEqual(staged, game / "QNAMES.TXT")
            self.assertEqual(
                (game / "QNAMES.TXT").read_bytes(), source.read_bytes()
            )

            # An existing file is never overwritten.
            (game / "QNAMES.TXT").write_bytes(b"keep me")
            self.assertIsNone(runner._stage_qnames(game, script))
            self.assertEqual((game / "QNAMES.TXT").read_bytes(), b"keep me")

            # A differently-cased existing name also counts as present.
            (game / "QNAMES.TXT").unlink()
            (game / "qnames.txt").write_bytes(b"lower")
            self.assertIsNone(runner._stage_qnames(game, script))
            self.assertEqual((game / "qnames.txt").read_bytes(), b"lower")

            # A missing source is ignored.
            (game / "qnames.txt").unlink()
            empty = Path(tmp) / "empty"
            empty.mkdir()
            self.assertIsNone(runner._stage_qnames(game, empty / "QPLAYER.Q"))
            self.assertFalse((game / "QNAMES.TXT").exists())


class CargoBalanceTests(unittest.TestCase):
    """Ship cargo loads must be paired with planet debits (PHost-safe)."""

    def test_balance_ship_cargo_pairs_owned_planet(self):
        from bots.tournament.theq_native import hostdata as H, trn_bridge as B

        if not any(p.is_dir() for p in GAME_CANDIDATES):
            self.skipTest("no sample game")
        base = H.HostData.load(GAME_CANDIDATES[0], allow_missing=True)
        after = H.HostData.load(GAME_CANDIDATES[0], allow_missing=True)
        # Race 3 home is planet 201; put ship 210 in orbit with fuel/col increase.
        ships = after.array('ship')
        idx = ships.find_by_id(210)
        self.assertIsNotNone(idx)
        # planet 201 coords from xyplan
        x = after.field('xyplan', 200, 'x')
        y = after.field('xyplan', 200, 'y')
        # mutate ship: at planet, owned by 3, give fuel/col/supplies increase
        def setf(arr, i, name, val):
            arr.set_field(i, name, val)
        setf(ships, idx, 'xShip', x)
        setf(ships, idx, 'yShip', y)
        setf(ships, idx, 'pNum', 3)
        setf(ships, idx, 'eleN', 100)
        setf(ships, idx, 'col', 200)
        setf(ships, idx, 'eleS', 50)
        # base ship had 0
        base_ships = base.array('ship')
        bidx = base_ships.find_by_id(210)
        setf(base_ships, bidx, 'xShip', x)
        setf(base_ships, bidx, 'yShip', y)
        setf(base_ships, bidx, 'pNum', 3)
        setf(base_ships, bidx, 'eleN', 0)
        setf(base_ships, bidx, 'col', 0)
        setf(base_ships, bidx, 'eleS', 0)

        trn, result = B.build_trn(base, after, 3,
                                  options=B.BridgeOptions(include_messages=False))
        runner._balance_ship_cargo(result, base, after, 3)
        codes = [(c.code, c.target_id) for c in result.commands]
        # ship cargo orders emitted
        self.assertIn((B.CMD_FUEL, 210), codes)
        self.assertIn((B.CMD_COLONISTS, 210), codes)
        # planet debits emitted
        self.assertTrue(any(c.code == B.CMD_PLANET_N and c.target_id == 201 for c in result.commands))
        self.assertTrue(any(c.code == B.CMD_PLANET_COLONISTS and c.target_id == 201 for c in result.commands))


class RunnerIntegrationTests(unittest.TestCase):
    """One real race on a copy of a real game directory."""

    def _game_source(self) -> Path:
        for candidate in GAME_CANDIDATES:
            if candidate.is_dir():
                return candidate
        self.skipTest("no real game directory available")

    def test_one_race_on_real_game_copy(self):
        if not SCRIPT.is_file():
            self.skipTest("QPLAYER.Q not available: %s" % SCRIPT)
        source = self._game_source()
        with tempfile.TemporaryDirectory(prefix="theq_runner_") as tmp:
            game = Path(tmp) / "game"
            shutil.copytree(source, game)
            sandbox = Path(tmp) / "work"
            sandbox.mkdir()
            before = {
                entry.name: entry.read_bytes()
                for entry in game.iterdir()
                if entry.is_file()
            }
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = runner.main([
                    "--game", str(game),
                    "--sandbox", str(sandbox),
                    "--races", "10",
                    "--script", str(SCRIPT),
                ])
            self.assertEqual(code, 0, output.getvalue()[-2000:])
            if (SCRIPT.parent / "QNAMES.TXT").is_file():
                self.assertNotIn(
                    "File QNAMES.TXT not found", output.getvalue()
                )

            trn_path = sandbox / "PLAYER10.TRN"
            self.assertTrue(trn_path.is_file(), "no TRN written")
            trn = read_trn(trn_path)
            self.assertEqual(trn.header.player, 10)
            self.assertTrue(trn.commands, "the TRN has no orders")

            changed = [
                name
                for name, data in before.items()
                if (game / name).is_file()
                and (game / name).read_bytes() != data
            ]
            self.assertTrue(changed, "The Q changed no HOST file")

            # The persistent MEMO is written back to the sandbox.
            self.assertTrue((sandbox / "PLAYER10.QM").is_file())


if __name__ == "__main__":
    unittest.main()
