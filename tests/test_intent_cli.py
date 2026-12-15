"""Tests for the ``--intent-mode`` CLI option (T6, spec §5).

No RST/PHost is needed: the tests cover the argparse surface and the way
the flag is exported to ``VGAP_INTENT_MODE``, with ``PlayerBot`` mocked.
"""

from __future__ import annotations

import contextlib
import io
import os
import unittest
from pathlib import Path
from unittest import mock

from vgap_bot.cli import _apply_intent_mode, _play, build_parser, main

MODES = ("off", "shadow", "enforce")


class IntentModeParserTests(unittest.TestCase):
    def test_default_is_none_so_the_env_is_not_overridden(self):
        args = build_parser().parse_args(["play", "player1.rst", "player1.trn"])
        self.assertIsNone(args.intent_mode)

    def test_each_mode_is_accepted_after_the_positional_arguments(self):
        # The arena appends options after ``play <rst> <trn>`` (bot_command).
        for mode in MODES:
            with self.subTest(mode=mode):
                args = build_parser().parse_args(
                    ["play", "player1.rst", "player1.trn", "--intent-mode", mode]
                )
                self.assertEqual(args.intent_mode, mode)

    def test_invalid_mode_is_rejected_by_argparse(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                build_parser().parse_args(
                    ["play", "player1.rst", "player1.trn", "--intent-mode", "bogus"]
                )


class IntentModeEnvironmentTests(unittest.TestCase):
    def test_flag_is_exported_to_the_environment(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("VGAP_INTENT_MODE", None)
            _apply_intent_mode("shadow")
            self.assertEqual(os.environ["VGAP_INTENT_MODE"], "shadow")

    def test_missing_flag_leaves_the_environment_alone(self):
        with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "enforce"}):
            _apply_intent_mode(None)
            self.assertEqual(os.environ["VGAP_INTENT_MODE"], "enforce")

    def test_cli_wins_over_the_environment(self):
        with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "shadow"}):
            _apply_intent_mode("enforce")
            self.assertEqual(os.environ["VGAP_INTENT_MODE"], "enforce")

    def test_play_exports_the_mode_before_planning(self):
        with mock.patch("vgap_bot.cli.PlayerBot") as bot:
            with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "shadow"}):
                with contextlib.redirect_stdout(io.StringIO()):
                    _play(
                        Path("player1.rst"),
                        Path("player1.trn"),
                        None,
                        intent_mode="enforce",
                    )
                self.assertEqual(os.environ["VGAP_INTENT_MODE"], "enforce")
        bot.return_value.play_file.assert_called_once()

    def test_play_keeps_the_environment_without_the_flag(self):
        with mock.patch("vgap_bot.cli.PlayerBot"):
            with mock.patch.dict(os.environ, {"VGAP_INTENT_MODE": "shadow"}):
                with contextlib.redirect_stdout(io.StringIO()):
                    _play(Path("player1.rst"), Path("player1.trn"), None)
                self.assertEqual(os.environ["VGAP_INTENT_MODE"], "shadow")


class IntentModeMainTests(unittest.TestCase):
    def test_main_forwards_the_flag(self):
        with mock.patch("vgap_bot.cli._play", return_value=0) as play:
            code = main(
                ["play", "player1.rst", "player1.trn", "--intent-mode", "shadow"]
            )
        self.assertEqual(code, 0)
        play.assert_called_once()
        self.assertEqual(play.call_args.kwargs["intent_mode"], "shadow")

    def test_main_forwards_none_without_the_flag(self):
        with mock.patch("vgap_bot.cli._play", return_value=0) as play:
            main(["play", "player1.rst", "player1.trn"])
        self.assertIsNone(play.call_args.kwargs["intent_mode"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
