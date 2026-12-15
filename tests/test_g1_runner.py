"""Unit tests for the G1 100-turn runner (``bots/tournament/run_g1_100.py``).

The runner is a plain script, not an installed module, so it is loaded from
its path.  The one integration test (a real dry-run turn) is skipped unless
``G1_RUNNER_DRYRUN=1`` is set, because it copies the game and runs PHost/VPA.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "bots" / "tournament" / "run_g1_100.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("run_g1_100", RUNNER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


runner = load_runner()

VPA_MAGIC = b"VPA Database\r\n"
VPA_STAMP = b"01-02-200012:34:56"


def vpa_turn(number: int, *blocks: bytes) -> bytes:
    """One ``TURN`` block in the documented VPA database layout."""
    payload = b"".join(blocks)
    return (
        b"TURN"
        + struct.pack("<IH", len(payload), number)
        + VPA_STAMP
        + struct.pack("<44h", *([0] * 44))
        + payload
    )


def vpa_plan_block(count: int) -> bytes:
    """A ``PLAN`` block with *count* minimal 89-byte planet records."""
    records = b"".join(
        struct.pack("<h", index + 1) + b"\x00" * (89 - 2)
        for index in range(count)
    )
    return b"PLAN" + struct.pack("<IH", len(records), count) + records


def write_vpa_db(path: Path, *turns) -> None:
    """Write a VPA DB from turn numbers or prebuilt ``vpa_turn`` blocks."""
    chunks = [vpa_turn(t) if isinstance(t, int) else t for t in turns]
    path.write_bytes(VPA_MAGIC + bytes([6]) + b"".join(chunks))


class TurnNumberTests(unittest.TestCase):
    def test_reads_the_word_at_offset_18(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nextturn.hst"
            path.write_bytes(b"12-10-202613:59:46" + (7).to_bytes(2, "little"))
            self.assertEqual(runner.read_turn_number(path), 7)

    def test_short_file_is_turn_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nextturn.hst"
            path.write_bytes(b"short")
            self.assertEqual(runner.read_turn_number(path), 0)


class RaceSelectionTests(unittest.TestCase):
    def test_rst_files_are_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "player1.rst").write_bytes(b"")
            (directory / "PLAYER10.RST").write_bytes(b"")
            (directory / "player2.trn").write_bytes(b"")
            (directory / "notes.txt").write_text("x")
            self.assertEqual(sorted(runner.rst_files(directory)), [1, 10])

    def test_bot_plays_2_to_11_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for race in (1, 2, 4, 11):
                (directory / f"player{race}.rst").write_bytes(b"")
            self.assertEqual(runner.bot_races(directory), [2, 4, 11])

    def test_vpa_covers_1_to_11(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for race in (1, 3, 11):
                (directory / f"player{race}.rst").write_bytes(b"")
            self.assertEqual(runner.vpa_races(directory), [1, 3, 11])

    def test_vpa_order_puts_race_1_last(self):
        self.assertEqual(
            runner.vpa_race_order(list(range(1, 12))),
            [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 1],
        )
        self.assertEqual(runner.vpa_race_order([5, 1, 3]), [3, 5, 1])
        self.assertEqual(runner.vpa_race_order([2, 4]), [2, 4])
        self.assertEqual(runner.vpa_race_order([]), [])

    def test_race_from_rst(self):
        self.assertEqual(runner.race_from_rst("player7.rst"), 7)
        self.assertEqual(runner.race_from_rst("PLAYER11.RST"), 11)
        self.assertIsNone(runner.race_from_rst("player7.trn"))


class CommandTests(unittest.TestCase):
    def test_bot_command_keeps_ship_builds_by_default(self):
        command = runner.bot_command("py", "p2.rst", "p2.trn", "FIZZ.BIN")
        self.assertEqual(command[:3], ["py", "-m", "vgap_bot"])
        self.assertIn("play", command)
        self.assertIn("--fizz", command)
        self.assertNotIn("--no-ship-builds", command)

    def test_bot_command_can_disable_builds(self):
        command = runner.bot_command(
            "py", "p2.rst", "p2.trn", "FIZZ.BIN", no_ship_builds=True
        )
        self.assertIn("--no-ship-builds", command)

    def test_phost_command(self):
        command = runner.phost_command("py", "games/G1")
        self.assertEqual(command[:3], ["py", "-m", "vgap_host"])
        self.assertIn("run-turns", command)
        self.assertEqual(command[command.index("--dir") + 1], "games/G1")
        self.assertEqual(command[command.index("--turns") + 1], "1")

    def test_phost_command_puts_the_global_log_option_first(self):
        command = runner.phost_command("py", "games/G1", log_file="host.log")
        self.assertLess(command.index("--log"), command.index("run-turns"))

    def test_vpa_command(self):
        self.assertEqual(
            runner.vpa_command(3, "/tmp/client"),
            ["./VPA", "3", "/tmp/client", "/B"],
        )


class HostLogTests(unittest.TestCase):
    def test_clean_log_has_no_findings(self):
        text = "This is Turn #5.\nGenerating result file for Player 1...\n"
        self.assertEqual(runner.scan_host_log(text), [])

    def test_finds_markers_and_the_race(self):
        text = (
            "Looking for player4.trn\n"
            "Processing 12 commands for player 4\n"
            "Red Alert! Turn ignored for player 4\n"
            "Ship build rejected: Invalid ship build\n"
        )
        findings = runner.scan_host_log(text)
        markers = [finding["marker"] for finding in findings]
        self.assertIn("Red Alert", markers)
        self.assertIn("Invalid ship build", markers)
        red = next(f for f in findings if f["marker"] == "Red Alert")
        self.assertEqual(red["race"], 4)
        self.assertIn("Turn ignored", red["snippet"])

    def test_case_insensitive_without_hulls(self):
        findings = runner.scan_host_log("Base 15 build aborted: WITHOUT HULLS\n")
        self.assertEqual(findings[0]["marker"], "without hulls")
        self.assertIsNone(findings[0]["race"])

    def test_read_log_since_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "host.log"
            path.write_bytes(b"old Red Alert\n")
            offset = path.stat().st_size
            path.write_bytes(b"old Red Alert\nnew line\n")
            text, new_offset = runner.read_log_since(path, offset)
            self.assertEqual(text, "new line\n")
            self.assertEqual(new_offset, path.stat().st_size)


class StateTests(unittest.TestCase):
    def test_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runner-state.json"
            state = runner.new_state(4)
            runner.save_state(path, state)
            loaded = runner.load_state(path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["last_turn"], 4)
            self.assertEqual(loaded["completed"], 0)
            self.assertEqual(
                loaded["counters"],
                {"bot_ok": 0, "bot_fail": 0, "vpa_ok": 0, "vpa_fail": 0, "errors": 0},
            )
            self.assertEqual(json.loads(path.read_text())["version"], 1)

    def test_missing_or_corrupt_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runner-state.json"
            self.assertIsNone(runner.load_state(path))
            path.write_text("{not json")
            self.assertIsNone(runner.load_state(path))

    def test_remaining_turns(self):
        self.assertEqual(runner.remaining_turns(None, 100), 100)
        state = runner.new_state(4)
        self.assertEqual(runner.remaining_turns(state, 100), 100)
        state["completed"] = 7
        self.assertEqual(runner.remaining_turns(state, 100), 93)
        state["completed"] = 120
        self.assertEqual(runner.remaining_turns(state, 100), 0)

    def test_record_error_counts_and_caps(self):
        state = runner.new_state(4)
        runner.record_error(state, 5, "boom")
        self.assertEqual(state["counters"]["errors"], 1)
        self.assertEqual(state["errors"][0]["message"], "boom")
        for index in range(510):
            runner.record_error(state, 5, f"e{index}")
        self.assertEqual(len(state["errors"]), 500)


class FileHelperTests(unittest.TestCase):
    def test_preserve_original_player1_only_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            snapshot = client / "TRN-SNAPSHOT"
            client.mkdir()
            (client / "PLAYER1.TRN").write_bytes(b"user orders")
            saved = runner.preserve_original_player1(client, snapshot)
            self.assertIsNotNone(saved)
            self.assertEqual(saved.read_bytes(), b"user orders")
            (client / "PLAYER1.TRN").write_bytes(b"new orders")
            self.assertIsNone(runner.preserve_original_player1(client, snapshot))
            self.assertEqual(saved.read_bytes(), b"user orders")

    def test_normalize_empty_password_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "GEN1.DAT"
            data = bytearray(200)
            data[108:118] = b"A" * 10  # value
            data[118:128] = b"A" * 10  # mask -> decodes to ten spaces
            path.write_bytes(bytes(data))
            self.assertTrue(runner._normalize_password_field(path, 0))
            self.assertEqual(path.read_bytes()[108:118], b"NOPASSWORD")

    def test_port_in_use(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            self.assertTrue(runner.port_in_use(port))
        self.assertFalse(runner.port_in_use(port))


class ResetTests(unittest.TestCase):
    def test_reset_archives_and_does_not_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "clients" / "PL1_G1"
            snapshot = client / "TRN-SNAPSHOT"
            (snapshot / "turn001").mkdir(parents=True)
            (snapshot / "runner-state.json").write_text("{}")
            (snapshot / "turn001" / "PLAYER1.TRN").write_bytes(b"orders")
            write_vpa_db(client / "VPA1.DB", 5)
            write_vpa_db(client / "vpa2.db", 3)  # case-insensitive name
            (client / "VPAHELP.INI").write_text("keep me")

            messages: list[str] = []
            archive = runner.reset_client(
                client,
                root / "backups",
                messages.append,
                timestamp="20260101-000000",
            )

            self.assertEqual(
                archive, root / "backups" / "PL1_G1-reset-20260101-000000"
            )
            # moved, not deleted: nothing is left in the client ...
            self.assertFalse(snapshot.exists())
            self.assertFalse((client / "VPA1.DB").exists())
            self.assertFalse((client / "vpa2.db").exists())
            # ... and unrelated files stay put.
            self.assertTrue((client / "VPAHELP.INI").exists())
            # the archived content is intact.
            self.assertEqual(
                (archive / "TRN-SNAPSHOT" / "turn001" / "PLAYER1.TRN").read_bytes(),
                b"orders",
            )
            self.assertEqual(
                (archive / "TRN-SNAPSHOT" / "runner-state.json").read_text(), "{}"
            )
            self.assertEqual((archive / "VPA1.DB").read_bytes()[:14], VPA_MAGIC)
            self.assertEqual((archive / "vpa2.db").read_bytes()[:14], VPA_MAGIC)
            self.assertTrue(any("archived 3 item(s)" in m for m in messages))

    def test_reset_without_old_files_is_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "client"
            client.mkdir()
            messages: list[str] = []
            archive = runner.reset_client(
                client, root / "backups", messages.append
            )
            self.assertIsNone(archive)
            self.assertFalse((root / "backups").exists())
            self.assertTrue(any("nothing to archive" in m for m in messages))

    def test_reset_does_not_merge_into_an_existing_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "client"
            client.mkdir()
            write_vpa_db(client / "VPA1.DB", 1)
            first = runner.reset_client(
                client, root / "backups", lambda _m: None,
                timestamp="20260101-000000",
            )
            write_vpa_db(client / "VPA1.DB", 2)
            second = runner.reset_client(
                client, root / "backups", lambda _m: None,
                timestamp="20260101-000000",
            )
            self.assertNotEqual(first, second)
            self.assertEqual(second.name, first.name + "-1")


class VerifyClientDbTests(unittest.TestCase):
    def test_matching_database_is_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(client / "vpa1.db", 3, 7)  # lowercase on purpose
            messages: list[str] = []
            errors = runner.verify_client_db(client, [1], 7, messages.append)
            self.assertEqual(errors, [])
            self.assertIn("VPA DB verified: 1/1 races at turn 7", messages)

    def test_mismatched_and_missing_databases_are_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(client / "VPA1.DB", 5)
            messages: list[str] = []
            errors = runner.verify_client_db(client, [1, 2], 7, messages.append)
            self.assertEqual(len(errors), 2)
            text = "\n".join(errors)
            self.assertIn("race 1", text)
            self.assertIn("last turn 5", text)
            self.assertIn("host turn 7", text)
            self.assertIn("race 2", text)
            self.assertIn("VPA2.DB missing", text)
            self.assertIn("VPA DB verified: 0/2 races at turn 7", messages)

    def test_empty_or_corrupt_database_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            (client / "VPA1.DB").write_bytes(b"not a database")
            messages: list[str] = []
            errors = runner.verify_client_db(client, [1], 4, messages.append)
            self.assertEqual(len(errors), 1)
            self.assertIn("race 1", errors[0])
            self.assertIn("unreadable", errors[0])
            self.assertIn("host turn 4", errors[0])


class MergedClientDbTests(unittest.TestCase):
    def test_full_merge_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(client / "VPA1.DB", vpa_turn(7, vpa_plan_block(11)))
            messages: list[str] = []
            errors = runner.verify_merged_client_db(
                client, list(range(1, 12)), 7, messages.append
            )
            self.assertEqual(errors, [])
            self.assertIn("VPA1.DB merged all races: 11/11", messages)

    def test_shortfall_is_an_error_with_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(client / "VPA1.DB", vpa_turn(7, vpa_plan_block(5)))
            messages: list[str] = []
            errors = runner.verify_merged_client_db(
                client, list(range(1, 12)), 7, messages.append
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("5/11", errors[0])
            self.assertIn("PLAN records", errors[0])
            self.assertIn("turn 7", errors[0])
            self.assertTrue(any("VPA DB ERROR" in message for message in messages))

    def test_stale_or_missing_database_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(client / "VPA1.DB", vpa_turn(6, vpa_plan_block(11)))
            errors = runner.verify_merged_client_db(
                client, list(range(1, 12)), 7, lambda _m: None
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("last turn 6", errors[0])
            self.assertIn("host turn 7", errors[0])
            (client / "VPA1.DB").unlink()
            errors = runner.verify_merged_client_db(
                client, list(range(1, 12)), 7, lambda _m: None
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("VPA1.DB missing", errors[0])

    def test_no_race_1_skips_the_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            messages: list[str] = []
            errors = runner.verify_merged_client_db(
                Path(tmp), [2, 3], 7, messages.append
            )
            self.assertEqual(errors, [])
            self.assertTrue(any("skipped" in message for message in messages))


class RefreshOrderTests(unittest.TestCase):
    def test_refresh_processes_race_1_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            for race in range(1, 12):
                (client / f"player{race}.rst").write_bytes(b"")
                write_vpa_db(
                    client / f"VPA{race}.DB", vpa_turn(7, vpa_plan_block(11))
                )
            calls: list[int] = []

            def fake_run(command, **_kwargs):
                calls.append(int(command[1]))
                return 0, "", 0.0

            messages: list[str] = []
            with mock.patch.object(runner, "run_command", fake_run):
                errors = runner.refresh_client_db(
                    client,
                    client,
                    client / "TRN-SNAPSHOT",
                    7,
                    messages.append,
                    runner.new_state(7),
                    continue_on_error=True,
                )
            self.assertEqual(calls, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 1])
            self.assertEqual(errors, [])
            self.assertTrue(any("race 1 last" in message for message in messages))


class AlignGameTokensTests(unittest.TestCase):
    """Mixed-producer TRNs must share one footer token before PHost runs."""

    def _write_trn(self, directory: Path, race: int, token: bytes) -> Path:
        from vgap_bot.model import TrnCommand, TrnFile, TrnHeader
        from vgap_bot.trn import write_trn

        trn = TrnFile(
            header=TrnHeader(player=race, timestamp=b"12-13-202602:54:37"),
            commands=[TrnCommand.words(0x02, 1, 0)],
        )
        path = directory / f"player{race}.trn"
        write_trn(path, trn, ids=token, share_ids=False)
        return path

    def test_mixed_tokens_are_aligned_and_logged(self):
        from vgap_bot.trn import read_trn

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self._write_trn(directory, 1, b"\xab" * 44)  # human VPA token
            self._write_trn(directory, 2, b"\x00" * 44)  # bot zero token
            messages: list[str] = []

            rewritten = runner.align_game_trn_tokens(directory, messages.append)

            self.assertEqual(rewritten, 1)
            tokens = {
                read_trn(directory / f"player{race}.trn").footer.ids
                for race in (1, 2)
            }
            self.assertEqual(tokens, {b"\xab" * 44})
            self.assertTrue(any("aligned footer tokens" in m for m in messages))

    def test_no_trn_and_single_trn_are_noops(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self.assertEqual(runner.align_game_trn_tokens(directory), 0)

            only = self._write_trn(directory, 1, b"\xab" * 44)
            before = only.read_bytes()
            self.assertEqual(runner.align_game_trn_tokens(directory), 0)
            self.assertEqual(only.read_bytes(), before)

    def test_corrupt_trn_is_skipped_not_fatal(self):
        from vgap_bot.trn import read_trn

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            self._write_trn(directory, 1, b"\x00" * 44)
            self._write_trn(directory, 2, b"\xcd" * 44)
            corrupt = directory / "player3.trn"
            corrupt.write_bytes(b"junk")
            messages: list[str] = []

            rewritten = runner.align_game_trn_tokens(directory, messages.append)

            self.assertEqual(rewritten, 1)
            self.assertEqual(corrupt.read_bytes(), b"junk")
            self.assertTrue(any("unparseable" in m for m in messages))
            tokens = {
                read_trn(directory / f"player{race}.trn").footer.ids
                for race in (1, 2)
            }
            self.assertEqual(len(tokens), 1)

    def test_run_host_aligns_before_the_phost_command(self):
        from vgap_bot.trn import read_trn

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            nextturn = directory / "nextturn.hst"
            stamp = b"12-10-202613:59:46"
            nextturn.write_bytes(stamp + (7).to_bytes(2, "little"))
            self._write_trn(directory, 1, b"\xab" * 44)
            self._write_trn(directory, 2, b"\x00" * 44)
            seen_at_run: dict[str, bytes] = {}

            def fake_run(command, **_kwargs):
                for race in (1, 2):
                    path = directory / f"player{race}.trn"
                    seen_at_run[path.name] = read_trn(path).footer.ids
                nextturn.write_bytes(stamp + (8).to_bytes(2, "little"))
                return 0, "", 0.0

            messages: list[str] = []
            with mock.patch.object(runner, "run_command", fake_run):
                _before, after, code, errors = runner.run_host(
                    directory, directory / "host_vgap.log", messages.append
                )

            self.assertEqual((code, after, errors), (0, 8, []))
            self.assertEqual(len(set(seen_at_run.values())), 1)
            self.assertTrue(any("aligned footer tokens" in m for m in messages))


class FlagTests(unittest.TestCase):
    def test_reset_flag_defaults_to_off(self):
        args = runner.build_parser().parse_args([])
        self.assertFalse(args.reset)

    def test_reset_flag_parses_with_turns(self):
        args = runner.build_parser().parse_args(["--reset", "--turns", "5"])
        self.assertTrue(args.reset)
        self.assertEqual(args.turns, 5)


@unittest.skipUnless(
    os.environ.get("G1_RUNNER_DRYRUN") == "1",
    "set G1_RUNNER_DRYRUN=1 to run a real dry-run turn",
)
class DryRunIntegrationTests(unittest.TestCase):
    def test_one_dry_run_turn(self):
        code = runner.main(
            [
                "--dry-run",
                "--turns",
                "1",
                "--log",
                str(runner.DRYRUN_ROOT / "dryrun-test.log"),
            ]
        )
        self.assertEqual(code, 0)
        state = runner.load_state(
            runner.DRYRUN_ROOT
            / "clients"
            / "PL1_G1"
            / "TRN-SNAPSHOT"
            / "runner-state.json"
        )
        self.assertIsNotNone(state)
        self.assertEqual(state["completed"], 1)


if __name__ == "__main__":
    unittest.main()
