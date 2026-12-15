"""Tests for the bot / combined-universe turn batch of the web panel.

The VPA binary is mocked: a fake ``run_command`` writes the same
``VPA<n>.DB`` turns a real ``VPA N <client> /B`` would, so the order of the
races and the database verification are tested without the DOS binary.

All games and clients are temporary copies under ``/tmp``; the real
``games/G1`` and ``clients/PL1_G1`` are never touched.
"""

from __future__ import annotations

import importlib
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient

    from web.backend import app as web_app
    from vgap_host import linking
    from vgap_host.master import create_universe
    from vgap_host.phost import PhostEngine
    from vgap_bot import batch as bot_batch
    from vgap_bot.batch import read_turn_number
    from vgap_bot.trn import read_trn
except ModuleNotFoundError:  # pragma: no cover - depends on the environment
    TestClient = None
    web_app = None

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


#: (record size including the id, offset of the owner field in the record)
OWNER_LAYOUT = {
    "PLAN": (89, 6),
    "SHIP": (123, 4),
    "BASE": (156, 2),
}


def vpa_owner_block(tag: str, owners) -> bytes:
    """One entity block with a single minimal record per owner race."""
    size, owner_offset = OWNER_LAYOUT[tag]
    records = []
    for index, owner in enumerate(owners, start=1):
        record = bytearray(size)
        struct.pack_into("<h", record, 0, index)
        struct.pack_into("<h", record, owner_offset, owner)
        records.append(bytes(record))
    payload = b"".join(records)
    return (
        tag.encode("ascii")
        + struct.pack("<IH", len(payload), len(records))
        + payload
    )


def write_vpa_db(path: Path, *turns) -> None:
    chunks = [vpa_turn(t) if isinstance(t, int) else t for t in turns]
    path.write_bytes(VPA_MAGIC + bytes([6]) + b"".join(chunks))


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class BotBatchApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="vgap_web_bot_")
        base = Path(cls._tmp.name)
        cls.games_root = base / "games"
        cls.clients_root = base / "clients"
        cls.clients_root.mkdir(parents=True)
        cls.vpa_dir = base / "vpa"
        cls.vpa_dir.mkdir()
        fake_vpa = base / "fake_vpa.sh"
        fake_vpa.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_vpa.chmod(0o755)
        os.environ["VGAP_GAMES_DIR"] = str(cls.games_root)
        os.environ["VGAP_CLIENTS_DIR"] = str(cls.clients_root)
        os.environ["VGAP_WORKSPACE_FILE"] = str(base / "workspace.json")
        os.environ["VGAP_LOG_FILE"] = str(base / "test.log")
        os.environ["VPA_BIN"] = str(fake_vpa)
        os.environ["VPA_DIR"] = str(cls.vpa_dir)
        cls.base = base
        cls.module = importlib.reload(web_app)
        cls.client = TestClient(cls.module.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        for name in (
            "VGAP_GAMES_DIR",
            "VGAP_CLIENTS_DIR",
            "VGAP_WORKSPACE_FILE",
            "VGAP_LOG_FILE",
            "VPA_BIN",
            "VPA_DIR",
        ):
            os.environ.pop(name, None)

    # ------------------------------------------------------------------
    def make_game(self, name: str, *, link_race: int | None = 1) -> Path:
        """A game at turn 1 (all RST present) with an optional linked client."""
        game = self.games_root / name
        create_universe(game, seed=11, force=True)
        PhostEngine(game).run_turns(1)
        if link_race is not None:
            self.link_client(game, link_race, f"PL{link_race}_{name}")
        return game

    def link_client(self, game: Path, race: int, name: str) -> Path:
        """Create a client directory linked to *game* for *race*."""
        client_dir = self.clients_root / name
        client_dir.mkdir()
        marker = linking.ensure_game_marker(game)
        linking.write_client_link(
            client_dir,
            game_id=marker["game_id"],
            host_dir=game,
            race=race,
        )
        return client_dir

    def write_game_trn(
        self, game: Path, race: int, token: bytes, *, bump_seconds: int = 0
    ) -> Path:
        """Write a valid fresh TRN for *race* directly into the game."""
        from datetime import datetime, timedelta

        from vgap_bot.rst import parse_rst
        from vgap_bot.trn import trn_from_rst, write_trn

        rst = parse_rst(game / f"player{race}.rst")
        trn = trn_from_rst(rst)
        if bump_seconds:
            # A stamp past the bot's RST stamp keeps write_trn's peer-token
            # sharing out of the picture, so the tokens really do differ.
            moment = datetime.strptime(
                rst.general.timestamp.decode("ascii").strip("\x00"),
                "%m-%d-%Y%H:%M:%S",
            ) + timedelta(seconds=bump_seconds)
            trn.header.timestamp = moment.strftime(
                "%m-%d-%Y%H:%M:%S"
            ).encode("ascii")
        path = game / f"player{race}.trn"
        write_trn(path, trn, ids=token, share_ids=False)
        return path

    def fake_vpa(self, calls: list[int], *, stale: int | None = None):
        """A ``run_command`` replacement that writes real-looking VPA DBs.

        Every database gets PLAN/SHIP/BASE records owned by the races VPA has
        processed so far; race 1 (always last) therefore mirrors what a real
        merged ``VPA1.DB`` contains.
        """
        seen: set[int] = set()

        def run(command, **_kwargs):
            race = int(command[1])
            calls.append(race)
            client_dir = Path(command[2])
            turn = read_turn_number(self.games_root / self._current_game / "nextturn.hst")
            if race == stale:
                turn -= 1
            if race == 1:
                owners = sorted(seen | {1})
            else:
                owners = [race]
                seen.add(race)
            write_vpa_db(
                client_dir / f"VPA{race}.DB",
                vpa_turn(
                    turn,
                    vpa_owner_block("PLAN", owners),
                    vpa_owner_block("SHIP", owners),
                    vpa_owner_block("BASE", owners),
                ),
            )
            (client_dir / f"PLAYER{race}.TRN").write_bytes(b"generated")
            return 0, "", 0.01

        return run

    def run_game(self, name: str, payload: dict, *, calls=None, stale=None):
        self._current_game = name
        calls = calls if calls is not None else []
        with mock.patch.object(
            self.module.bot_batch, "run_command", self.fake_vpa(calls, stale=stale)
        ):
            response = self.client.post(f"/api/games/{name}/run", json=payload)
        return response, calls

    # ------------------------------------------------------------------
    def test_old_contract_without_new_fields(self) -> None:
        self.make_game("old-contract", link_race=None)
        response = self.client.post(
            "/api/games/old-contract/run", json={"turns": 1}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["before"], body["after"]), (1, 2))
        self.assertNotIn("bot", body)
        self.assertNotIn("vpa", body)

    def test_bot_races_write_trn(self) -> None:
        game = self.make_game("bot-game", link_race=None)
        response, _calls = self.run_game(
            "bot-game", {"turns": 1, "bot_races": [2, 3], "confirm_missing": True}
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["after"], 2)
        bot = body["bot"][0]
        self.assertEqual(bot["races"], [2, 3])
        self.assertEqual([item["race"] for item in bot["played"]], [2, 3])
        self.assertEqual(bot["errors"], [])
        self.assertTrue(all(item["commands"] > 0 for item in bot["played"]))
        # The bot TRN was consumed by PHost and archived before the next turn.
        for race in (2, 3):
            archived = game / "trn" / f"player{race}-turn1.trn"
            self.assertTrue(archived.exists(), archived)
            self.assertGreater(len(read_trn(archived).commands), 0)

    def test_bot_batch_aligns_bot_and_human_tokens(self) -> None:
        """Bot zero token + human VPA token: PHost must see one token."""
        game = self.make_game("bot-align", link_race=None)
        human_token = b"\xab" * 44
        human = self.write_game_trn(game, 1, human_token, bump_seconds=3600)
        self.assertEqual(read_trn(human).footer.ids, human_token)

        response, _calls = self.run_game(
            "bot-align",
            {"turns": 1, "bot_races": [2], "confirm_missing": True},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["after"], 2)
        archived_human = read_trn(game / "trn" / "player1-turn1.trn")
        archived_bot = read_trn(game / "trn" / "player2-turn1.trn")
        # The lowest race's token wins; the bot TRN was rewritten to it and
        # kept its orders.
        self.assertEqual(archived_bot.footer.ids, human_token)
        self.assertEqual(archived_human.footer.ids, human_token)
        self.assertGreater(len(archived_bot.commands), 0)

    def test_plain_run_aligns_mixed_client_tokens(self) -> None:
        """Plain run_turns: two client TRNs with different tokens align."""
        game = self.make_game("plain-align", link_race=None)
        self.write_game_trn(game, 1, b"\x00" * 44)
        self.write_game_trn(game, 2, b"\xcd" * 44)

        response = self.client.post(
            "/api/games/plain-align/run",
            json={"turns": 1, "confirm_missing": True},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["after"], 2)
        archived = game / "trn"
        tokens = {
            read_trn(archived / f"player{race}-turn1.trn").footer.ids
            for race in (1, 2)
        }
        self.assertEqual(tokens, {b"\x00" * 44})

    def test_bot_error_is_reported_and_turn_is_not_run(self) -> None:
        game = self.make_game("bot-error", link_race=None)
        (game / "player2.rst").unlink()
        response, _calls = self.run_game(
            "bot-error", {"turns": 1, "bot_races": [2], "confirm_missing": True}
        )
        self.assertEqual(response.status_code, 409, response.text)
        body = response.json()
        self.assertEqual(body["bot"]["errors"][0]["race"], 2)
        self.assertIn("player2.rst", body["bot"]["errors"][0]["error"])
        self.assertEqual(read_turn_number(game / "nextturn.hst"), 1)

    def test_invalid_bot_race_is_rejected(self) -> None:
        self.make_game("bad-race", link_race=None)
        for race in (0, 12):
            response = self.client.post(
                "/api/games/bad-race/run",
                json={"turns": 1, "bot_races": [race]},
            )
            self.assertEqual(response.status_code, 400, response.text)
            self.assertIn(str(race), response.json()["detail"])

    def test_combined_universe_runs_vpa_race_1_last(self) -> None:
        game = self.make_game("combined", link_race=1)
        client_dir = self.clients_root / "PL1_combined"
        calls: list[int] = []
        response, calls = self.run_game(
            "combined",
            {"turns": 1, "combined_universe": True, "confirm_missing": True},
            calls=calls,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["after"], 2)
        self.assertEqual(calls, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 1])
        vpa = body["vpa"][0]
        self.assertTrue(vpa["ok"], vpa["errors"])
        self.assertEqual(vpa["errors"], [])
        self.assertEqual(vpa["races"], list(range(1, 12)))
        self.assertEqual(vpa["counters"], {"vpa_ok": 11, "vpa_fail": 0})
        # Every race's RST reached the client ...
        self.assertEqual(len(list(client_dir.glob("player*.rst"))), 0)
        # ... and the TRNs VPA produced are snapshotted, not left behind.
        snapshot = client_dir / "TRN-SNAPSHOT" / "turn002"
        self.assertEqual(
            sorted(path.name for path in snapshot.iterdir()),
            sorted(f"PLAYER{race}.TRN" for race in range(1, 12)),
        )
        self.assertFalse(list(client_dir.glob("PLAYER*.TRN")))
        self.assertTrue((client_dir / "VPA1.DB").exists())
        # The host RSTs themselves are untouched.
        self.assertEqual(len(list(game.glob("player*.rst"))), 11)

    def test_bot_races_without_combined_do_not_run_vpa(self) -> None:
        """Normal mode: bots play, but nothing is unpacked and no RST is copied."""
        self.make_game("bot-no-vpa", link_race=1)
        client_dir = self.clients_root / "PL1_bot-no-vpa"
        calls: list[int] = []
        response, calls = self.run_game(
            "bot-no-vpa",
            {
                "turns": 1,
                "bot_races": list(range(2, 12)),
                "confirm_missing": True,
            },
            calls=calls,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["after"], 2)
        self.assertEqual(body["vpa"], [])
        self.assertEqual(calls, [])
        # Only the client's own race 1 RST arrived; no VPA database was built.
        self.assertEqual(
            sorted(path.name for path in client_dir.glob("player*.rst")),
            ["player1.rst"],
        )
        self.assertFalse(list(client_dir.glob("VPA*.DB")))
        self.assertFalse((client_dir / "TRN-SNAPSHOT").exists())
        # Every bot race still wrote a TRN that PHost consumed.
        for race in range(2, 12):
            archived = (
                self.games_root / "bot-no-vpa" / "trn" / f"player{race}-turn1.trn"
            )
            self.assertTrue(archived.exists(), archived)

    def test_human_client_selection(self) -> None:
        """The merged universe goes to an unchecked race, else to race 1/smallest."""
        pick = self.module._pick_human_client

        def candidate(race: int, name: str):
            return Path(name), {"race": race}

        # Exactly one linked race is not played by the bot: it wins.
        self.assertEqual(
            pick([candidate(2, "two"), candidate(3, "three")], [2])[0], Path("three")
        )
        # Several unchecked races: race 1 when linked, else the smallest.
        self.assertEqual(
            pick([candidate(1, "one"), candidate(2, "two")], [])[0], Path("one")
        )
        self.assertEqual(
            pick([candidate(2, "two"), candidate(3, "three")], [])[0], Path("two")
        )
        # Every linked race is a bot: fall back to race 1 / the smallest linked.
        self.assertEqual(
            pick([candidate(2, "two"), candidate(3, "three")], [2, 3])[0],
            Path("two"),
        )
        self.assertIsNone(pick([], [2]))

    def test_combined_universe_uses_unchecked_client(self) -> None:
        """Debug mode copies all RSTs into the client of the non-bot race."""
        game = self.make_game("combined-human", link_race=2)
        human_dir = self.link_client(game, 3, "PL3_combined-human")
        bot_dir = self.clients_root / "PL2_combined-human"
        calls: list[int] = []
        response, calls = self.run_game(
            "combined-human",
            {
                "turns": 1,
                "bot_races": [2],
                "combined_universe": True,
                "confirm_missing": True,
            },
            calls=calls,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(calls, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 1])
        vpa = body["vpa"][0]
        self.assertTrue(vpa["ok"], vpa["errors"])
        self.assertEqual(vpa["client"], str(human_dir))
        self.assertEqual(vpa["races"], list(range(1, 12)))
        self.assertEqual(vpa["counters"], {"vpa_ok": 11, "vpa_fail": 0})
        self.assertTrue((human_dir / "VPA1.DB").exists())
        # The bot's own client only got its own RST from the normal sync.
        self.assertEqual(
            sorted(path.name for path in bot_dir.glob("player*.rst")),
            ["player2.rst"],
        )
        self.assertFalse(list(bot_dir.glob("VPA*.DB")))

    def test_merge_check_catches_missing_base_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp)
            write_vpa_db(
                client / "VPA1.DB",
                vpa_turn(
                    7,
                    vpa_owner_block("PLAN", range(1, 12)),
                    vpa_owner_block("SHIP", range(1, 12)),
                    vpa_owner_block("BASE", [1]),
                ),
            )
            messages: list[str] = []
            errors = bot_batch.verify_merged_client_db(
                client, list(range(1, 12)), 7, messages.append
            )
            self.assertEqual(len(errors), 1)
            self.assertIn("BASE", errors[0])
            self.assertIn("1/11", errors[0])
            self.assertIn("missing owners [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]", errors[0])
            self.assertTrue(
                any(
                    "PLAN 11/11, SHIP 11/11, BASE 1/11" in message
                    for message in messages
                ),
                messages,
            )

    def test_combined_universe_reports_stale_vpa_db(self) -> None:
        self.make_game("combined-stale", link_race=1)
        response, calls = self.run_game(
            "combined-stale",
            {"turns": 1, "combined_universe": True, "confirm_missing": True},
            stale=3,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(calls[-1], 1)
        vpa = body["vpa"][0]
        self.assertFalse(vpa["ok"])
        self.assertFalse(body["ok"])
        text = "\n".join(vpa["errors"])
        self.assertIn("race 3", text)
        self.assertIn("host turn 2", text)

    def test_multiple_turns_repeat_bot_host_vpa(self) -> None:
        self.make_game("multi", link_race=1)
        calls: list[int] = []
        response, calls = self.run_game(
            "multi",
            {
                "turns": 3,
                "bot_races": [2],
                "combined_universe": True,
                "confirm_missing": True,
            },
            calls=calls,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["before"], body["after"]), (1, 4))
        self.assertEqual(len(body["turns"]), 3)
        self.assertEqual(len(body["bot"]), 3)
        self.assertEqual(
            [[item["race"] for item in report["played"]] for report in body["bot"]],
            [[2], [2], [2]],
        )
        self.assertEqual(len(body["vpa"]), 3)
        self.assertTrue(all(item["ok"] for item in body["vpa"]), body["vpa"])
        # VPA runs once per turn: 11 races x 3 turns, race 1 always last.
        self.assertEqual(len(calls), 33)
        for index in range(3):
            chunk = calls[index * 11 : (index + 1) * 11]
            self.assertEqual(chunk, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 1])
        for turn in (2, 3, 4):
            self.assertTrue(
                (self.clients_root / "PL1_multi" / "TRN-SNAPSHOT" / f"turn{turn:03d}").is_dir()
            )

    def test_combined_universe_requires_vpa(self) -> None:
        self.make_game("no-vpa", link_race=1)
        saved = self.module.WORKSPACE.vpa_bin
        self.module.WORKSPACE.vpa_bin = None
        try:
            response = self.client.post(
                "/api/games/no-vpa/run",
                json={"turns": 1, "combined_universe": True},
            )
        finally:
            self.module.WORKSPACE.vpa_bin = saved
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("VPA", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
