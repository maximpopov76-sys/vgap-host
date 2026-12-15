"""Tests for host/client linking, TRN freshness and RST parsing."""

from __future__ import annotations

import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vgap_host import formats as F
from vgap_host import linking


def write_fake_rst(path: Path, race: int, planets: list[int]) -> None:
    header = bytearray(32)
    struct.pack_into("<I", header, 8, 33)  # section 3 is immediately after header
    body = bytearray(struct.pack("<H", len(planets)))
    for planet in planets:
        record = bytearray(F.PLANET_STRUCT.size)
        struct.pack_into("<HH", record, 0, race, planet)
        body += record
    path.write_bytes(bytes(header) + bytes(body))


def write_fake_trn(path: Path, race: int, date: str, time: str) -> None:
    payload = struct.pack("<HI", race, 1)
    payload += date.encode("ascii").ljust(10, b"\x00")
    payload += time.encode("ascii").ljust(8, b"\x00")
    payload += struct.pack("<HH", 0, 0)
    path.write_bytes(payload)


def write_stamped(path: Path, stamp: str, size: int = 64) -> None:
    """Write a file whose first 18 bytes are an ASCII turn stamp."""
    data = bytearray(size)
    data[:18] = stamp.encode("ascii").ljust(18, b"\x00")
    path.write_bytes(bytes(data))


def write_rst_with_tail_stamp(path: Path, stamp: str) -> None:
    """Write an RST shaped like PHost output: stamp 146 bytes before EOF."""
    data = bytearray(200)
    data[-146 : -146 + 18] = stamp.encode("ascii")
    path.write_bytes(bytes(data))


def write_password_rst(path: Path, a: bytes, b: bytes, base: int = 128) -> int:
    """Write a synthetic RST with a password block at ``base``.

    VPA decodes byte ``i`` as ``a[i] - b[9-i] + 32``, so an empty
    password with an empty mask decodes as ten spaces.
    """
    data = bytearray(base + 128)
    struct.pack_into("<I", data, 24, base + 1)  # generation pointer
    data[base + 108 : base + 118] = a
    data[base + 118 : base + 128] = b
    path.write_bytes(bytes(data))
    return base


def write_password_gen(
    path: Path,
    a: bytes,
    b: bytes,
    *,
    marker: int = 0,
    size: int = 160,
) -> None:
    """Write a synthetic ``GEN<race>.DAT`` with a password block."""
    data = bytearray(size)
    data[linking.GEN_PASSWORD_OFFSET : linking.GEN_PASSWORD_OFFSET + 10] = a
    data[linking.GEN_PASSWORD_OFFSET + 10 : linking.GEN_PASSWORD_OFFSET + 20] = b
    struct.pack_into("<H", data, linking.GEN_PASSWORD_MARKER, marker)
    path.write_bytes(bytes(data))


class MarkerTests(unittest.TestCase):
    def test_game_marker_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            first = linking.ensure_game_marker(game)
            second = linking.ensure_game_marker(game)
            self.assertEqual(first["game_id"], second["game_id"])
            self.assertTrue((game / linking.GAME_MARKER).exists())

    def test_client_link_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            game = Path(tmp) / "game"
            game.mkdir()
            link = linking.write_client_link(
                client, game_id="abc", host_dir=game, race=3
            )
            self.assertEqual(link["race"], 3)
            self.assertEqual(linking.read_client_link(client)["game_id"], "abc")
            self.assertTrue(linking.unlink_client(client))
            self.assertIsNone(linking.read_client_link(client))


class RstTests(unittest.TestCase):
    def test_read_rst_planets_and_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            write_fake_rst(client / "player3.rst", race=3, planets=[7, 8, 9])
            self.assertEqual(linking.detect_race(client), 3)
            self.assertEqual(
                linking.read_rst_planets(client / "player3.rst"),
                [(3, 7), (3, 8), (3, 9)],
            )
            self.assertEqual(linking.rst_owned_planets(client / "player3.rst"), {7, 8, 9})

    def test_race_from_rst_owner_when_filename_is_unusual(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            write_fake_rst(client / "turn.rst", race=5, planets=[10])
            self.assertEqual(linking.detect_race(client), 5)

    def test_ambiguous_race_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            write_fake_rst(client / "player1.rst", race=1, planets=[1])
            (client / "player2.trn").write_bytes(b"")
            with self.assertRaises(ValueError):
                linking.detect_race(client)


class RstPasswordTests(unittest.TestCase):
    def test_zero_password_is_normalized_to_nopassword(self):
        with tempfile.TemporaryDirectory() as tmp:
            rst = Path(tmp) / "player1.rst"
            base = write_password_rst(rst, b"\x00" * 10, b"\x00" * 10)
            self.assertEqual(
                linking._rst_password(rst.read_bytes()), (base, " " * 10)
            )
            self.assertTrue(linking._normalize_rst_password(rst))
            self.assertEqual(
                linking._rst_password(rst.read_bytes()), (base, "NOPASSWORD")
            )
            # Already normalized: nothing left to do.
            self.assertFalse(linking._normalize_rst_password(rst))

    def test_real_password_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            rst = Path(tmp) / "player1.rst"
            write_password_rst(rst, b"secret" + b"\x00" * 4, b" " * 10)
            before = rst.read_bytes()
            self.assertFalse(linking._normalize_rst_password(rst))
            self.assertEqual(rst.read_bytes(), before)

    def test_short_or_broken_rst_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            short = Path(tmp) / "short.rst"
            short.write_bytes(b"RST")
            self.assertIsNone(linking._rst_password(short.read_bytes()))
            self.assertFalse(linking._normalize_rst_password(short))
            self.assertEqual(short.read_bytes(), b"RST")

            broken = Path(tmp) / "broken.rst"
            broken.write_bytes(b"\x00" * 160)  # generation pointer 0
            self.assertIsNone(linking._rst_password(broken.read_bytes()))
            self.assertFalse(linking._normalize_rst_password(broken))
            self.assertEqual(broken.read_bytes(), b"\x00" * 160)

            missing = Path(tmp) / "missing.rst"
            self.assertFalse(linking._normalize_rst_password(missing))


class GenPasswordTests(unittest.TestCase):
    def test_zero_password_is_normalized_to_nopassword(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = Path(tmp) / "GEN1.DAT"
            write_password_gen(gen, b"\x00" * 10, b"\x00" * 10)
            self.assertTrue(linking._normalize_gen_password(gen))
            self.assertEqual(
                linking._decode_password(
                    gen.read_bytes(), linking.GEN_PASSWORD_OFFSET
                ),
                "NOPASSWORD",
            )
            # Already normalized: nothing left to do.
            self.assertFalse(linking._normalize_gen_password(gen))

    def test_marker_13_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = Path(tmp) / "GEN1.DAT"
            # Marker 13 means the password is stored as bytes minus 50.
            write_password_gen(gen, b"\x00" * 10, b"\x00" * 10, marker=13)
            before = gen.read_bytes()
            self.assertFalse(linking._normalize_gen_password(gen))
            self.assertEqual(gen.read_bytes(), before)

    def test_real_password_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = Path(tmp) / "GEN1.DAT"
            write_password_gen(gen, b"secret" + b"\x00" * 4, b" " * 10)
            before = gen.read_bytes()
            self.assertFalse(linking._normalize_gen_password(gen))
            self.assertEqual(gen.read_bytes(), before)

    def test_short_gen_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = Path(tmp) / "GEN1.DAT"
            gen.write_bytes(b"\x00" * 100)
            self.assertFalse(linking._normalize_gen_password(gen))
            self.assertEqual(gen.read_bytes(), b"\x00" * 100)

            missing = Path(tmp) / "GEN2.DAT"
            self.assertFalse(linking._normalize_gen_password(missing))


class FreshnessTests(unittest.TestCase):
    def test_fresh_and_stale_trn(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            F.write_turn_hst(
                game / F.FN_LASTTURN_HST,
                turn=4,
                timestamp=b"12-07-202613:00:00",
            )
            # A TRN made from the current RST carries exactly the lastturn
            # stamp (the RST inherits it), so equality is fresh.
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "13:00:00")
            self.assertTrue(linking.trn_is_fresh(game / "player1.trn", game))
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "12:59:59")
            self.assertFalse(linking.trn_is_fresh(game / "player1.trn", game))
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "13:00:01")
            self.assertTrue(linking.trn_is_fresh(game / "player1.trn", game))

    def test_zero_lastturn_accepts_any_valid_trn(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            F.write_turn_hst(game / F.FN_LASTTURN_HST, turn=0)
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "10:00:00")
            self.assertTrue(linking.trn_is_fresh(game / "player1.trn", game))


class ClientStatusTests(unittest.TestCase):
    def _client(self, root: Path, race: int = 1) -> Path:
        client = root / "client"
        client.mkdir()
        game = root / "game"
        game.mkdir()
        F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=5)
        linking.write_client_link(client, game_id="g", host_dir=game, race=race)
        return client

    def test_new_turn_when_rst_is_newer_than_gen(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self._client(Path(tmp))
            write_stamped(client / "player1.rst", "12-08-202613:40:58")
            write_stamped(client / "GEN1.DAT", "12-07-202613:40:58")
            status = linking.client_status(client)
            self.assertTrue(status["new_turn"])
            self.assertEqual(status["turn"], 5)
            self.assertEqual(status["host_turn"], 5)

    def test_no_new_turn_when_stamps_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self._client(Path(tmp))
            write_stamped(client / "player1.rst", "12-07-202613:40:58")
            write_stamped(client / "GEN1.DAT", "12-07-202613:40:58")
            self.assertFalse(linking.client_status(client)["new_turn"])

    def test_new_turn_when_gen_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self._client(Path(tmp))
            write_stamped(client / "player1.rst", "12-07-202613:40:58")
            self.assertTrue(linking.client_status(client)["new_turn"])

    def test_no_new_turn_without_rst(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self._client(Path(tmp))
            write_stamped(client / "GEN1.DAT", "12-07-202613:40:58")
            self.assertFalse(linking.client_status(client)["new_turn"])

    def test_real_rst_layout_reads_stamp_before_eof(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = self._client(Path(tmp))
            write_rst_with_tail_stamp(client / "player1.rst", "12-08-202612:00:00")
            write_stamped(client / "GEN1.DAT", "12-07-202613:40:58")
            self.assertTrue(linking.client_status(client)["new_turn"])
            write_stamped(client / "GEN1.DAT", "12-09-202600:00:00")
            self.assertFalse(linking.client_status(client)["new_turn"])


class PrepareAndDetectTests(unittest.TestCase):
    def _make_game(self, root: Path, name: str, owned: list[int]) -> Path:
        game = root / name
        game.mkdir(parents=True)
        planets = [F.Planet(Id=i) for i in range(1, F.MAX_PLANET_NUMBER + 1)]
        for planet_id in owned:
            planets[planet_id - 1].pNum = 1
        F.write_planet_file(game / "pdata.hst", planets)
        F.write_turn_hst(game / F.FN_LASTTURN_HST, turn=0)
        F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=0)
        linking.ensure_game_marker(game)
        return game

    def test_prepare_fresh_trn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._make_game(root / "games", "alpha", [1, 2, 3])
            clients = root / "clients"
            client = clients / "p1"
            client.mkdir(parents=True)
            marker = linking.read_game_marker(game)
            linking.write_client_link(client, game_id=marker["game_id"], host_dir=game, race=1)
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "10:00:00")

            report = linking.prepare_turn(game, clients)
            race1 = next(item for item in report["races"] if item["race"] == 1)
            self.assertEqual(race1["status"], "fresh")
            self.assertEqual(race1["client"], str(client.resolve()))
            self.assertEqual(report["counts"]["fresh"], 1)
            # The TRN already lives in the host directory: apply must skip it.
            installed = linking.apply_prepared_trns(game, report)
            self.assertEqual(installed, [])
            self.assertTrue((game / "player1.trn").exists())
            self.assertFalse((game / "trn").exists())

    def test_prepare_reports_every_race_from_host_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._make_game(root / "games", "alpha", [1, 2, 3])
            F.write_turn_hst(
                game / F.FN_LASTTURN_HST,
                turn=3,
                timestamp=b"12-07-202609:30:00",
            )
            clients = root / "clients"
            clients.mkdir()
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "10:00:00")
            write_fake_trn(game / "player2.trn", 2, "12-07-2026", "09:00:00")
            (game / "player3.trn").write_bytes(b"short")

            report = linking.prepare_turn(game, clients)
            races = {item["race"]: item for item in report["races"]}
            self.assertEqual(sorted(races), list(range(1, 12)))
            self.assertEqual(races[1]["status"], "fresh")
            self.assertEqual(races[2]["status"], "stale")
            self.assertEqual(races[3]["status"], "invalid")
            self.assertEqual(races[4]["status"], "missing")
            self.assertIsNone(races[4]["trn"])
            self.assertIsNone(races[4]["timestamp"])
            self.assertIsNone(races[4]["sha256"])
            self.assertIsNone(races[4]["client"])
            self.assertEqual(races[1]["timestamp"], "2026-12-07 10:00:00")
            self.assertEqual(
                report["counts"],
                {"fresh": 1, "missing": 8, "stale": 1, "invalid": 1},
            )
            self.assertFalse(report["ready"])
            self.assertEqual(report["lastturn"], "2026-12-07 09:30:00")

    def test_prepare_accepts_trn_stamped_exactly_like_lastturn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._make_game(root / "games", "alpha", [1])
            F.write_turn_hst(
                game / F.FN_LASTTURN_HST,
                turn=1,
                timestamp=b"12-07-202613:40:58",
            )
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "13:40:58")
            report = linking.prepare_turn(game, root / "clients")
            race1 = next(item for item in report["races"] if item["race"] == 1)
            self.assertEqual(race1["status"], "fresh")
            self.assertTrue(report["ready"])

    def test_apply_copies_foreign_trn_and_archives_host_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._make_game(root / "games", "alpha", [1])
            source = root / "client" / "player1.trn"
            source.parent.mkdir()
            write_fake_trn(source, 1, "12-07-2026", "11:00:00")
            write_fake_trn(game / "player1.trn", 1, "12-07-2026", "10:00:00")
            report = {
                "turn": 2,
                "races": [
                    {
                        "race": 1,
                        "status": "fresh",
                        "trn": str(source),
                        "client": str(source.parent),
                        "sha256": "x",
                    }
                ],
            }
            installed = linking.apply_prepared_trns(game, report)
            self.assertEqual(installed[0]["race"], 1)
            self.assertEqual((game / "player1.trn").read_bytes(), source.read_bytes())
            self.assertTrue((game / "trn" / "player1-turn2.trn").exists())

    def test_auto_detect_prefers_matching_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            games = root / "games"
            self._make_game(games, "alpha", [1, 2, 3, 4])
            self._make_game(games, "beta", [5, 6, 7, 8])
            client = root / "clients" / "p1"
            client.mkdir(parents=True)
            write_fake_rst(client / "player1.rst", race=1, planets=[1, 2, 3, 4])
            candidates = linking.auto_detect_game(client, games)
            self.assertTrue(candidates)
            self.assertEqual(candidates[0]["name"], "alpha")


class LaunchClientTests(unittest.TestCase):
    def _make_vpa(
        self, root: Path, required: tuple[str, ...] | None = None
    ) -> tuple[Path, Path]:
        vpa_dir = root / "vpa"
        vpa_dir.mkdir()
        for name in required if required is not None else linking.VPA_REQUIRED:
            (vpa_dir / name).write_text("x", encoding="ascii")
        vpa_bin = vpa_dir / "vpa"
        vpa_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        vpa_bin.chmod(0o755)
        return vpa_bin, vpa_dir

    def _make_client(self, root: Path, race: int = 3) -> Path:
        client = root / "client"
        client.mkdir()
        write_fake_rst(client / f"player{race}.rst", race=race, planets=[7])
        return client

    @staticmethod
    def _which_only(name: str):
        def which(candidate: str) -> str | None:
            return f"/usr/bin/{candidate}" if candidate == name else None

        return which

    def test_dry_run_reports_race_and_vpa_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(root)
            client = self._make_client(root, race=3)
            with mock.patch.object(
                linking.shutil, "which", side_effect=self._which_only("xterm")
            ):
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, dry_run=True
                )
            self.assertTrue(result["ok"])
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["race"], 3)
            self.assertEqual(
                result["command"],
                [str(vpa_bin.resolve()), "3", str(client.resolve())],
            )
            self.assertEqual(result["terminal_command"][:2], ["xterm", "-e"])
            joined = " ".join(result["terminal_command"])
            self.assertIn(str(vpa_bin.resolve()), joined)
            self.assertIn(" 3 ", joined)
            self.assertIn(str(vpa_dir.resolve()), joined)
            self.assertIn(str(client.resolve()), joined)

    def test_gnome_terminal_uses_double_dash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(root)
            client = self._make_client(root)
            with mock.patch.object(
                linking.shutil, "which", side_effect=self._which_only("gnome-terminal")
            ):
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, dry_run=True
                )
            self.assertEqual(
                result["terminal_command"][:3], ["gnome-terminal", "--", "bash"]
            )

    def test_real_launch_spawns_terminal_and_reaps_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(root)
            client = self._make_client(root, race=2)
            calls: dict[str, object] = {}

            class FakeProcess:
                pid = 4242

                def wait(self):
                    return 0

            process = FakeProcess()

            def fake_popen(command, **kwargs):
                calls["command"] = command
                calls["kwargs"] = kwargs
                return process

            with mock.patch.object(
                linking.shutil, "which", side_effect=self._which_only("konsole")
            ), mock.patch.object(
                linking.subprocess, "run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ), mock.patch.object(
                linking.subprocess, "Popen", side_effect=fake_popen
            ), mock.patch.object(linking.threading, "Thread") as thread_cls:
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir
                )

            self.assertFalse(result["dry_run"])
            self.assertEqual(result["pid"], 4242)
            self.assertEqual(result["race"], 2)
            self.assertEqual(calls["command"][:2], ["konsole", "-e"])
            joined = " ".join(calls["command"])
            self.assertIn(str(vpa_bin.resolve()), joined)
            self.assertIn(" 2 ", joined)
            self.assertIn(str(client.resolve()), joined)
            self.assertTrue(calls["kwargs"]["start_new_session"])
            self.assertEqual(calls["kwargs"]["stdout"], subprocess.DEVNULL)
            self.assertEqual(calls["kwargs"]["stderr"], subprocess.DEVNULL)

            thread_cls.assert_called_once()
            thread_kwargs = thread_cls.call_args.kwargs
            self.assertTrue(thread_kwargs["daemon"])
            self.assertEqual(thread_kwargs["target"], process.wait)
            thread_cls.return_value.start.assert_called_once()

    def test_real_launch_normalizes_existing_rst_and_gen(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(root)
            client = root / "client"
            client.mkdir()
            rst = client / "player1.rst"
            base = write_password_rst(rst, b"\x00" * 10, b"\x00" * 10)
            gen = client / "GEN1.DAT"
            write_password_gen(gen, b"\x00" * 10, b"\x00" * 10)

            class FakeProcess:
                pid = 1

                def wait(self):
                    return 0

            with mock.patch.object(
                linking.shutil, "which", side_effect=self._which_only("xterm")
            ), mock.patch.object(
                linking.subprocess, "run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ), mock.patch.object(
                linking.subprocess, "Popen", return_value=FakeProcess()
            ), mock.patch.object(linking.threading, "Thread"):
                linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, race=1
                )
            # The client RST is archived before /B and removed afterwards.
            archived = client / "RST-ARC" / "player1_1.DAT"
            self.assertFalse(rst.exists())
            self.assertTrue(archived.exists())
            self.assertEqual(
                linking._rst_password(archived.read_bytes()), (base, "NOPASSWORD")
            )
            self.assertEqual(
                linking._decode_password(
                    gen.read_bytes(), linking.GEN_PASSWORD_OFFSET
                ),
                "NOPASSWORD",
            )

    def test_missing_vpa_support_files_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(
                root, required=("VPA.HLP", "DISTTABL.DAT")
            )
            client = self._make_client(root)
            with mock.patch.object(
                linking.shutil, "which", side_effect=self._which_only("xterm")
            ):
                with self.assertRaises(FileNotFoundError) as raised:
                    linking.launch_client(
                        client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, dry_run=True
                    )
            message = str(raised.exception)
            self.assertIn("PLANETS.EXE", message)
            self.assertIn("RESOURCE.PLN", message)

    def test_missing_terminal_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vpa_bin, vpa_dir = self._make_vpa(root)
            client = self._make_client(root)
            with mock.patch.object(linking.shutil, "which", return_value=None):
                with self.assertRaises(FileNotFoundError) as raised:
                    linking.launch_client(
                        client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, dry_run=True
                    )
            self.assertIn("терминал", str(raised.exception))


class InstallTrnTests(unittest.TestCase):
    def _make(
        self, root: Path, *, linked: bool = True, game: bool = True
    ) -> tuple[Path, Path]:
        client = root / "client"
        client.mkdir()
        game_dir = root / "game"
        if game:
            game_dir.mkdir()
        if linked:
            linking.write_client_link(client, game_id="g", host_dir=game_dir, race=2)
        return client, game_dir

    def test_installs_trn_and_backs_up_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, game = self._make(Path(tmp))
            (game / "PLAYER2.TRN").write_bytes(b"old host trn")
            (game / "player2.rst").write_bytes(b"host rst")
            (client / "PLAYER2.TRN").write_bytes(b"new client trn")

            result = linking.install_client_trn(client)

            self.assertTrue(result["ok"])
            self.assertEqual(result["source"], str(client / "PLAYER2.TRN"))
            self.assertEqual(result["target"], str(game / "player2.trn"))
            self.assertEqual(result["size"], len(b"new client trn"))
            self.assertTrue(result["overwritten"])
            self.assertEqual((game / "player2.trn").read_bytes(), b"new client trn")
            self.assertEqual((game / "player2.trn.bak").read_bytes(), b"old host trn")
            # The old upper-case name is gone and other host files survive.
            self.assertFalse((game / "PLAYER2.TRN").exists())
            self.assertEqual((game / "player2.rst").read_bytes(), b"host rst")

    def test_without_existing_trn_nothing_is_backed_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, game = self._make(Path(tmp))
            (client / "player2.trn").write_bytes(b"client trn")

            result = linking.install_client_trn(client)

            self.assertFalse(result["overwritten"])
            self.assertFalse((game / "player2.trn.bak").exists())
            self.assertEqual((game / "player2.trn").read_bytes(), b"client trn")

    def test_missing_trn_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, _game = self._make(Path(tmp))
            with self.assertRaises(linking.TrnInstallError) as raised:
                linking.install_client_trn(client)
            self.assertEqual(raised.exception.reason, "no_trn")

    def test_unlinked_client_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, _game = self._make(Path(tmp), linked=False)
            (client / "player2.trn").write_bytes(b"x")
            with self.assertRaises(linking.TrnInstallError) as raised:
                linking.install_client_trn(client)
            self.assertEqual(raised.exception.reason, "not_linked")

    def test_missing_game_directory_is_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "client"
            client.mkdir()
            missing = root / "missing-game"
            linking.write_client_link(
                client, game_id="g", host_dir=missing, race=2
            )
            (client / "player2.trn").write_bytes(b"x")

            with self.assertRaises(linking.TrnInstallError) as raised:
                linking.install_client_trn(client)

            self.assertEqual(raised.exception.reason, "no_game")
            self.assertFalse(missing.exists())

    def test_invalid_size_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            client, _game = self._make(Path(tmp))
            trn = client / "player2.trn"

            trn.write_bytes(b"")
            with self.assertRaises(linking.TrnInstallError) as raised:
                linking.install_client_trn(client)
            self.assertEqual(raised.exception.reason, "size")

            trn.write_bytes(b"\x00" * (linking.TRN_MAX_SIZE + 1))
            with self.assertRaises(linking.TrnInstallError) as raised:
                linking.install_client_trn(client)
            self.assertEqual(raised.exception.reason, "size")


class DeployTests(unittest.TestCase):
    def test_deploy_normalizes_client_rst_and_gen_but_not_host_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            host_rst = game / "player1.rst"
            base = write_password_rst(host_rst, b"\x00" * 10, b"\x00" * 10)
            host_gen = game / "GEN1.DAT"
            write_password_gen(host_gen, b"\x00" * 10, b"\x00" * 10)
            host_rst_before = host_rst.read_bytes()
            host_gen_before = host_gen.read_bytes()

            # GEN is not part of SPEC_FILES: it is only there when the
            # client directory already existed (force deploy).
            client = root / "client"
            client.mkdir()
            write_password_gen(client / "GEN1.DAT", b"\x00" * 10, b"\x00" * 10)

            result = linking.deploy_client_directory(
                game, client, race=1, run=False, force=True
            )

            self.assertTrue(result["ok"])
            self.assertIn("player1.rst", result["copied"])
            self.assertEqual(
                linking._rst_password((client / "player1.rst").read_bytes()),
                (base, "NOPASSWORD"),
            )
            self.assertEqual(
                linking._decode_password(
                    (client / "GEN1.DAT").read_bytes(),
                    linking.GEN_PASSWORD_OFFSET,
                ),
                "NOPASSWORD",
            )
            self.assertEqual(host_rst.read_bytes(), host_rst_before)
            self.assertEqual(host_gen.read_bytes(), host_gen_before)

    def test_deploy_delivers_hullfunc_txt_with_uppercase_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            payload = b"Hull 1 Function 6 RacesAllowed - +\n"
            # The source in the game directory is lower case.
            (game / "hullfunc.txt").write_bytes(payload)

            client = root / "client"
            result = linking.deploy_client_directory(
                game, client, race=1, run=False
            )

            self.assertTrue(result["ok"])
            self.assertIn("HULLFUNC.TXT", result["copied"])
            self.assertNotIn("HULLFUNC.TXT", result["missing"])
            target = client / "HULLFUNC.TXT"
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), payload)

    def test_deploy_without_hullfunc_reports_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])

            client = root / "client"
            result = linking.deploy_client_directory(
                game, client, race=1, run=False
            )

            self.assertTrue(result["ok"])
            self.assertIn("HULLFUNC.TXT", result["missing"])
            self.assertNotIn("HULLFUNC.TXT", result["copied"])
            self.assertFalse((client / "HULLFUNC.TXT").exists())

    def test_deploy_normalizes_text_specs_but_copies_binary_specs_verbatim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            (game / "hullfunc.txt").write_bytes(
                b"Hull = *\r\nFunction = 14\r\nRacesAllowed = +\r\n"
            )
            # 3 hulls in HULLSPEC.DAT -> 3 expanded blocks.
            prefix = b"\x00\x01\r\n\xff\xfe binary\r\n"
            binary = prefix + b"\x00" * (3 * 60 - len(prefix))
            (game / "hullspec.dat").write_bytes(binary)
            (game / "XYPLAN.DAT").write_bytes(binary)

            client = root / "client"
            result = linking.deploy_client_directory(
                game, client, race=1, run=False
            )

            self.assertTrue(result["ok"])
            hullfunc = (client / "HULLFUNC.TXT").read_bytes()
            self.assertNotIn(b"\r", hullfunc)
            self.assertNotIn(b"*", hullfunc)
            self.assertEqual(hullfunc.count(b"Hull = "), 3)
            self.assertEqual(hullfunc.count(b"Function = 14"), 3)
            self.assertEqual(hullfunc.count(b"RacesAllowed = +"), 3)
            self.assertEqual((client / "hullspec.dat").read_bytes(), binary)
            self.assertEqual((client / "XYPLAN.DAT").read_bytes(), binary)

    def test_sync_normalizes_text_specs_but_copies_binary_specs_verbatim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=3)
            (game / "hullfunc.txt").write_bytes(
                b"Hull = *\r\nFunction = 14\r\n"
            )
            # 2 hulls in HULLSPEC.DAT -> 2 expanded blocks.
            binary = b"\x00\r\n\xff" + b"\x00" * (2 * 60 - 4)
            (game / "hullspec.dat").write_bytes(binary)

            client = root / "client"
            client.mkdir()
            linking.write_client_link(client, game_id="g", host_dir=game, race=1)

            linking.sync_client_from_host(client, game, race=1)

            hullfunc = (client / "HULLFUNC.TXT").read_bytes()
            self.assertNotIn(b"\r", hullfunc)
            self.assertNotIn(b"*", hullfunc)
            self.assertEqual(hullfunc.count(b"Hull = "), 2)
            self.assertEqual((client / "hullspec.dat").read_bytes(), binary)

    def test_hullfunc_wildcard_uses_hullspec_count_from_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            (game / "hullspec.dat").write_bytes(b"\x00" * (4 * 60))
            (game / "hullfunc.txt").write_bytes(
                b"  Hull = *\r\n    Function = 6\r\n    RacesAllowed = +\r\n"
            )

            client = root / "client"
            linking.deploy_client_directory(game, client, race=1, run=False)

            hullfunc = (client / "HULLFUNC.TXT").read_bytes()
            self.assertNotIn(b"*", hullfunc)
            for hull in range(1, 5):
                self.assertIn(f"  Hull = {hull}\n".encode(), hullfunc)
            self.assertEqual(hullfunc.count(b"Function = 6"), 4)

    def test_hullfunc_defaults_to_105_hulls_without_hullspec(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            (game / "hullfunc.txt").write_bytes(b"Hull = *\nFunction = 14\n")

            client = root / "client"
            linking.deploy_client_directory(game, client, race=1, run=False)

            hullfunc = (client / "HULLFUNC.TXT").read_bytes()
            self.assertEqual(hullfunc.count(b"Hull = "), 105)
            self.assertIn(b"Hull = 105\n", hullfunc)
            self.assertNotIn(b"*", hullfunc)

    def test_hullfunc_processing_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            (game / "hullspec.dat").write_bytes(b"\x00" * (3 * 60))
            (game / "hullfunc.txt").write_bytes(
                b"Hull = *\r\nFunction = 14\r\n"
            )

            client = root / "client"
            linking.deploy_client_directory(game, client, race=1, run=False)
            first = (client / "HULLFUNC.TXT").read_bytes()
            linking.deploy_client_directory(
                game, client, race=1, run=False, force=True
            )
            second = (client / "HULLFUNC.TXT").read_bytes()

            self.assertEqual(first, second)
            self.assertEqual(first.count(b"Hull = "), 3)
            # Feeding the already expanded file back through the writer is a
            # no-op as well: there is no wildcard left to expand.
            again = root / "again.txt"
            linking._write_spec_file(again, client / "HULLFUNC.TXT", "HULLFUNC.TXT")
            self.assertEqual(again.read_bytes(), first)

    def test_sync_delivers_hullfunc_txt_from_lowercase_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "game"
            game.mkdir()
            write_fake_rst(game / "player1.rst", race=1, planets=[1])
            F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=3)
            payload = b"Hull 2 Function 2\n"
            (game / "hullfunc.txt").write_bytes(payload)

            client = root / "client"
            client.mkdir()
            linking.write_client_link(client, game_id="g", host_dir=game, race=1)

            result = linking.sync_client_from_host(client, game, race=1)

            self.assertIn("HULLFUNC.TXT", result["copied"])
            self.assertEqual((client / "HULLFUNC.TXT").read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()


class VpaEnvOptionsTests(unittest.TestCase):
    def test_normalizes_values(self):
        env = linking.normalize_vpa_env_options({
            "vpa_scale": "2",
            "vpa_graph_backend": "wayland",
            "vpa_graph_debug": True,
            "vpa_graph_dump": "dump/prefix",
            "vpa_graph_plugin_dir": "/opt/vpa/plugins",
        })
        self.assertEqual(env, {
            "VPA_SCALE": "2",
            "VPA_GRAPH_BACKEND": "wayland",
            "VPA_GRAPH_PLUGIN_DIR": "/opt/vpa/plugins",
            "VPA_GRAPH_DEBUG": "1",
            "VPA_GRAPH_DUMP": "dump/prefix",
        })

    def test_fullscreen_wins_and_auto_backend_omitted(self):
        env = linking.normalize_vpa_env_options({
            "vpa_fullscreen": True,
            "vpa_scale": 200,
            "vpa_graph_backend": "auto",
        })
        self.assertEqual(env, {"VPA_SCALE": "fullscreen"})

    def test_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            linking.normalize_vpa_env_options({"vpa_scale": 0})
        with self.assertRaises(ValueError):
            linking.normalize_vpa_env_options({"vpa_scale": 999})
        with self.assertRaises(ValueError):
            linking.normalize_vpa_env_options({"vpa_graph_backend": "bogus"})
        with self.assertRaises(ValueError):
            linking.normalize_vpa_env_options({"vpa_graph_plugin_dir": "relative/dir"})


class LaunchClientEnvTests(unittest.TestCase):
    def _make_client(self, root: Path) -> tuple[Path, Path, Path]:
        client = root / "client"
        client.mkdir()
        vpa_dir = root / "vpa"
        vpa_dir.mkdir()
        vpa_bin = vpa_dir / "vpa"
        vpa_bin.write_text("#!/bin/sh\nexit 0\n")
        vpa_bin.chmod(0o755)
        for name in linking.VPA_REQUIRED:
            (vpa_dir / name).write_bytes(b"x")
        return client, vpa_bin, vpa_dir

    def _fake_popen(self, calls: list[str], pid: int = 12345):
        class FakeProcess:
            pass

        process = FakeProcess()
        process.pid = pid
        process.wait = mock.Mock(return_value=0)

        def popen(command, **kwargs):
            calls.append("popen")
            process.command = command
            process.kwargs = kwargs
            return process

        return popen, process

    def test_dry_run_reports_both_commands_and_runs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, vpa_bin, vpa_dir = self._make_client(root)
            write_stamped(client / "player1.rst", "12-08-202613:40:58")
            with (
                mock.patch("vgap_host.linking.shutil.which", return_value="/usr/bin/xterm"),
                mock.patch("vgap_host.linking.subprocess.run") as run_mock,
                mock.patch("vgap_host.linking.subprocess.Popen") as popen_mock,
            ):
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, race=1, dry_run=True
                )
            run_mock.assert_not_called()
            popen_mock.assert_not_called()
            self.assertTrue(result["needs_unpack"])
            self.assertEqual(
                result["command"], [str(vpa_bin), "1", str(client)]
            )
            self.assertEqual(result["prep_command"][-1], "/B")
            self.assertEqual(result["prep_command"][:-1], result["command"])
            self.assertEqual(result["prep"], {"exit_code": None, "log_tail": ""})

    def test_dry_run_without_new_turn_still_shows_prep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, vpa_bin, vpa_dir = self._make_client(root)
            write_stamped(client / "player1.rst", "12-07-202613:40:58")
            write_stamped(client / "GEN1.DAT", "12-07-202613:40:58")
            with mock.patch("vgap_host.linking.shutil.which", return_value="/usr/bin/xterm"):
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, race=1, dry_run=True
                )
            self.assertFalse(result["needs_unpack"])
            self.assertEqual(result["prep_command"][-1], "/B")

    def test_b_runs_first_with_env_then_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, vpa_bin, vpa_dir = self._make_client(root)
            write_stamped(client / "player1.rst", "12-08-202613:40:58")
            calls: list[str] = []
            popen, process = self._fake_popen(calls)

            def fake_run(command, **kwargs):
                calls.append("run")
                return mock.Mock(returncode=0, stdout="unpacked", stderr="")

            env = {
                "VPA_SCALE": "2",
                "VPA_GRAPH_BACKEND": "x11",
                "VPA_GRAPH_DEBUG": "1",
                "VPA_GRAPH_PLUGIN_DIR": "/opt/vpa/plugins",
                "VPA_GRAPH_DUMP": "dump/prefix",
            }
            with (
                mock.patch("vgap_host.linking.shutil.which", return_value="/usr/bin/xterm"),
                mock.patch("vgap_host.linking.subprocess.run", side_effect=fake_run) as run_mock,
                mock.patch("vgap_host.linking.subprocess.Popen", side_effect=popen) as popen_ctor,
                mock.patch("vgap_host.linking.threading.Thread"),
            ):
                result = linking.launch_client(
                    client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, race=1, env=env
                )

            # /B must run before the interactive terminal is opened.
            self.assertEqual(calls, ["run", "popen"])
            run_args, run_kwargs = run_mock.call_args
            self.assertEqual(run_args[0], [str(vpa_bin), "1", str(client), "/B"])
            self.assertEqual(run_kwargs["cwd"], str(vpa_dir))
            self.assertTrue(run_kwargs["capture_output"])
            self.assertTrue(run_kwargs["text"])
            self.assertEqual(run_kwargs["timeout"], 120)
            self.assertEqual(run_kwargs["env"]["VPA_SCALE"], "2")
            self.assertEqual(run_kwargs["env"]["VPA_GRAPH_BACKEND"], "x11")
            self.assertEqual(run_kwargs["env"]["VPA_GRAPH_DEBUG"], "1")
            self.assertEqual(run_kwargs["env"]["VPA_GRAPH_PLUGIN_DIR"], "/opt/vpa/plugins")
            self.assertEqual(run_kwargs["env"]["VPA_GRAPH_DUMP"], "dump/prefix")

            popen_ctor.assert_called_once()
            _t_args, t_kwargs = popen_ctor.call_args
            self.assertEqual(t_kwargs["env"]["VPA_SCALE"], "2")
            self.assertEqual(t_kwargs["env"]["VPA_GRAPH_DEBUG"], "1")
            script = process.command[-1]
            self.assertIn("export VPA_SCALE=2;", script)

            self.assertEqual(result["prep"]["exit_code"], 0)
            self.assertIn("unpacked", result["prep"]["log_tail"])
            self.assertEqual(result["pid"], 12345)

    def test_b_failure_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, vpa_bin, vpa_dir = self._make_client(root)
            write_stamped(client / "player1.rst", "12-08-202613:40:58")
            with (
                mock.patch("vgap_host.linking.shutil.which", return_value="/usr/bin/xterm"),
                mock.patch("vgap_host.linking.subprocess.run") as run_mock,
                mock.patch("vgap_host.linking.subprocess.Popen") as popen_mock,
            ):
                run_mock.return_value = mock.Mock(returncode=2, stdout="", stderr="boom")
                with self.assertRaises(ValueError) as ctx:
                    linking.launch_client(client, vpa_bin=vpa_bin, vpa_dir=vpa_dir, race=1)
            self.assertIn("VPA /B", str(ctx.exception))
            self.assertIn("кодом 2", str(ctx.exception))
            self.assertIn("boom", str(ctx.exception))
            popen_mock.assert_not_called()

    def test_legacy_env_options_still_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client, vpa_bin, vpa_dir = self._make_client(root)
            write_stamped(client / "player1.rst", "12-08-202613:40:58")
            calls: list[str] = []
            popen, _process = self._fake_popen(calls)
            with (
                mock.patch("vgap_host.linking.shutil.which", return_value="/usr/bin/xterm"),
                mock.patch(
                    "vgap_host.linking.subprocess.run",
                    return_value=mock.Mock(returncode=0, stdout="", stderr=""),
                ) as run_mock,
                mock.patch("vgap_host.linking.subprocess.Popen", side_effect=popen),
                mock.patch("vgap_host.linking.threading.Thread"),
            ):
                linking.launch_client(
                    client,
                    vpa_bin=vpa_bin,
                    vpa_dir=vpa_dir,
                    race=1,
                    env_options={"vpa_scale": "3", "vpa_graph_debug": True},
                    env={"VPA_SCALE": "2"},
                )
            env = run_mock.call_args.kwargs["env"]
            # Raw env wins over the legacy high-level option.
            self.assertEqual(env["VPA_SCALE"], "2")
            self.assertEqual(env["VPA_GRAPH_DEBUG"], "1")


class VpaEnvTests(unittest.TestCase):
    def test_accepts_all_allowed_keys(self):
        env = linking.normalize_vpa_env(
            {
                "VPA_SCALE": "Fullscreen",
                "VPA_GRAPH_BACKEND": "Wayland",
                "VPA_GRAPH_PLUGIN_DIR": "/opt/vpa/plugins",
                "VPA_GRAPH_DEBUG": "1",
                "VPA_GRAPH_DUMP": "dump/prefix",
            }
        )
        self.assertEqual(
            env,
            {
                "VPA_SCALE": "fullscreen",
                "VPA_GRAPH_BACKEND": "wayland",
                "VPA_GRAPH_PLUGIN_DIR": "/opt/vpa/plugins",
                "VPA_GRAPH_DEBUG": "1",
                "VPA_GRAPH_DUMP": "dump/prefix",
            },
        )

    def test_none_and_empty_are_empty(self):
        self.assertEqual(linking.normalize_vpa_env(None), {})
        self.assertEqual(linking.normalize_vpa_env({}), {})

    def test_rejects_unknown_key(self):
        with self.assertRaises(ValueError) as ctx:
            linking.normalize_vpa_env({"VPA_BOGUS": "1"})
        self.assertIn("VPA_BOGUS", str(ctx.exception))

    def test_rejects_invalid_values(self):
        for env in (
            {"VPA_SCALE": "huge"},
            {"VPA_GRAPH_BACKEND": "bogus"},
            {"VPA_GRAPH_DEBUG": "0"},
            {"VPA_GRAPH_PLUGIN_DIR": "  "},
            {"VPA_GRAPH_DUMP": "line\nbreak"},
        ):
            with self.subTest(env=env), self.assertRaises(ValueError):
                linking.normalize_vpa_env(env)


class GameClientRacesTests(unittest.TestCase):
    def _game(self, root: Path, name: str = "alpha") -> Path:
        game = root / "games" / name
        game.mkdir(parents=True)
        F.write_turn_hst(game / F.FN_NEXTTURN_HST, turn=7)
        write_stamped(game / F.FN_LASTTURN_HST, "12-09-202615:00:00")
        linking.ensure_game_marker(game)
        return game

    def _client(self, root: Path, game: Path, race: int = 1) -> Path:
        client = root / "clients" / f"p{race}"
        client.mkdir(parents=True)
        marker = linking.read_game_marker(game)
        linking.write_client_link(
            client, game_id=marker["game_id"], host_dir=game, race=race
        )
        return client

    def test_gray_when_no_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            payload = linking.game_client_races(game, root / "clients")
            self.assertTrue(all(item["state"] == "gray" for item in payload["races"]))
            self.assertEqual(payload["races"][0]["deploy_name"], "PL1_alpha")

    def test_yellow_when_new_rst_is_waiting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            write_stamped(client / "player1.rst", "12-09-202615:00:00")

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "yellow")
            self.assertTrue(race1["new_rst"])
            self.assertFalse(race1["has_trn"])

    def test_green_when_fresh_trn_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            write_stamped(client / "GEN1.DAT", "12-09-202615:00:00")
            (client / "PLAYER1.TRN").write_bytes(b"x" * 16)
            write_fake_trn(game / "player1.trn", 1, "12-09-2026", "15:00:00")

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "green")
            self.assertFalse(race1["has_rst"])
            self.assertEqual(race1["trn_status"], "fresh")

    def test_green_when_client_has_trn_without_host_trn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            write_stamped(client / "GEN1.DAT", "12-09-202616:00:00")
            (client / "PLAYER1.TRN").write_bytes(b"x" * 16)

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "green")
            self.assertFalse(race1["has_rst"])
            self.assertTrue(race1["has_trn"])
            self.assertEqual(race1["trn_status"], "missing")

    def test_yellow_when_rst_and_trn_are_both_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            write_stamped(client / "player1.rst", "12-09-202615:00:00")
            (client / "PLAYER1.TRN").write_bytes(b"x" * 16)
            write_fake_trn(game / "player1.trn", 1, "12-09-2026", "15:00:00")

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "yellow")
            self.assertTrue(race1["has_rst"])
            self.assertTrue(race1["has_trn"])

    def test_yellow_when_rst_arrives_and_client_trn_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            write_stamped(client / "player1.rst", "12-09-202615:00:00")
            # TRN made from the previous host turn.
            write_fake_trn(client / "PLAYER1.TRN", 1, "12-09-2026", "14:00:00")

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "yellow")

    def test_green_when_rst_present_but_client_trn_is_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = self._game(root)
            client = self._client(root, game)
            # VPA may leave the RST behind; a TRN for the current turn means
            # the turn is done and the button must be green.
            write_stamped(client / "player1.rst", "12-09-202615:00:00")
            write_fake_trn(client / "PLAYER1.TRN", 1, "12-09-2026", "15:00:00")

            payload = linking.game_client_races(game, root / "clients")
            race1 = next(item for item in payload["races"] if item["race"] == 1)
            self.assertEqual(race1["state"], "green")
            self.assertTrue(race1["has_rst"])
            self.assertTrue(race1["has_trn"])

    def test_archive_client_rst_uses_rst_arc(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            (client / "player1.rst").write_bytes(b"data")
            target = linking.archive_client_rst(client, 1, turn=7)
            self.assertIsNotNone(target)
            self.assertFalse((client / "player1.rst").exists())
            self.assertEqual(target.parent.name, "RST-ARC")
            self.assertEqual(target.name, "player1_1.DAT")
            self.assertEqual(target.read_bytes(), b"data")

    def test_copy_client_rst_to_archive_keeps_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp) / "client"
            client.mkdir()
            (client / "player1.rst").write_bytes(b"data")
            first = linking.copy_client_rst_to_archive(client, 1)
            self.assertIsNotNone(first)
            self.assertTrue((client / "player1.rst").exists())
            archived = client / "RST-ARC" / "player1_1.DAT"
            self.assertTrue(archived.exists())
            self.assertEqual(archived.read_bytes(), b"data")
            second = linking.copy_client_rst_to_archive(client, 1)
            self.assertIsNotNone(second)
            self.assertEqual(second.name, "player1_2.DAT")

    def test_delete_client_directory_stays_inside_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = root / "clients" / "one"
            client.mkdir(parents=True)
            self.assertTrue(linking.delete_client_directory(client, root / "clients"))
            self.assertFalse(client.exists())
            with self.assertRaises(ValueError):
                linking.delete_client_directory(root, root / "clients")
