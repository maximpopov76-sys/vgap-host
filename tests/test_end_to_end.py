"""End-to-end acceptance test: master a universe and run 10 turns."""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

from vgap_host.master import create_universe
from vgap_host.phost import PhostEngine
from vgap_host.validate import validate_game


class EndToEndTests(unittest.TestCase):
    def test_create_and_run_ten_turns(self):
        with tempfile.TemporaryDirectory(prefix="vgap_e2e_") as tmp:
            game = Path(tmp) / "game"
            info = create_universe(game, seed=123, force=True)
            self.assertEqual(info.races, 11)
            self.assertTrue((game / "pdata.hst").exists())

            engine = PhostEngine(game)
            self.assertEqual(engine.current_turn(), 0)
            results = engine.run_turns(10)
            self.assertEqual(len(results), 10)
            self.assertEqual(engine.current_turn(), 10)

            check = validate_game(game, expected_turn=10)
            self.assertTrue(check.ok, check.problems)
            self.assertEqual(check.turn, 10)
            for race in range(1, 12):
                self.assertGreater((game / f"player{race}.rst").stat().st_size, 0)
            self.assertGreater((game / "host.log").stat().st_size, 0)


class PhostTokenAlignmentTests(unittest.TestCase):
    """The engine itself aligns mixed tokens right before invoking PHost."""

    def test_run_turn_aligns_mixed_tokens_and_logs_at_info(self):
        from vgap_bot.rst import parse_rst
        from vgap_bot.trn import read_trn, trn_from_rst, write_trn

        with tempfile.TemporaryDirectory(prefix="vgap_e2e_align_") as tmp:
            game = Path(tmp) / "game"
            create_universe(game, seed=123, force=True)
            engine = PhostEngine(game)
            engine.run_turn()  # warm-up: writes the first RSTs, no TRNs yet

            paths = []
            for race, token in ((1, b"\x00" * 44), (2, b"\xdf\x33" + b"\x00" * 42)):
                rst = parse_rst(game / f"player{race}.rst")
                path = game / f"player{race}.trn"
                write_trn(
                    path,
                    trn_from_rst(rst, include_commands=False),
                    ids=token,
                    share_ids=False,
                )
                paths.append(path)

            with self.assertLogs("vgap_test_align", level="INFO") as logs:
                engine.run_turn(logger=logging.getLogger("vgap_test_align"))

            self.assertEqual(engine.current_turn(), 2)
            tokens = {read_trn(path).footer.ids for path in paths}
            self.assertEqual(len(tokens), 1)
            self.assertTrue(
                any("aligned footer tokens" in line for line in logs.output),
                logs.output,
            )


if __name__ == "__main__":
    unittest.main()
