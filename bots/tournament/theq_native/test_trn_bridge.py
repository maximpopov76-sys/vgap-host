#!/usr/bin/env python3
"""Tests for the HOST-edit -> TRN bridge (trn_bridge.py).

The PHost integration test runs one real turn on a copy of the legacy
MH-001 game under ``/tmp/opencode/theq_bridge`` and is skipped when the
arena PHost binary or the Q sample is not available.
"""

from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from . import hostdata as H
    from . import trn_bridge as B
except ImportError:  # direct execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hostdata as H  # type: ignore[no-redef]
    import trn_bridge as B  # type: ignore[no-redef]

from vgap_bot.rst import parse_rst  # noqa: E402
from vgap_bot.trn import read_trn, write_trn  # noqa: E402

SCRATCH = Path("/tmp/opencode/theq_bridge")

ARENA_GAME = Path(
    "/mnt/vgap-arena-ram/vgap-arena/"
    "s1001-t50-romulus-r2,5,7,9-10-std/game"
)
LEGACY_GAME = Path("/home/max/DOS_F/PHOST025/MH-001")
Q_OUTPUT = Path("/tmp/opencode/theq_work/vroot/GAME2")
PHOST = ARENA_GAME / "phost"
REF_TRN = ARENA_GAME / "player10.trn"

HAVE_REAL = (
    ARENA_GAME.is_dir() and LEGACY_GAME.is_dir() and Q_OUTPUT.is_dir()
)


def scratch_dir(name: str) -> Path:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=name + "-", dir=SCRATCH))


def load_pair() -> tuple[H.HostData, H.HostData]:
    return H.HostData.load(LEGACY_GAME), H.HostData.load(Q_OUTPUT)


def command_for(result: B.BridgeResult, code: int, target: int):
    for command in result.commands:
        if command.code == code and command.target_id == target:
            return command
    return None


def make_game_copy(destination: Path) -> Path:
    """A runnable PHost copy of MH-001 (static files from the arena)."""
    shutil.copytree(LEGACY_GAME, destination)
    shutil.copy2(PHOST, destination / "phost")
    (destination / "phost").chmod(0o755)
    shutil.copy2(ARENA_GAME / "plang4.hst", destination / "plang4.hst")
    shutil.copy2(ARENA_GAME / "planet.nm", destination / "planet.nm")
    external = H.find_file(destination, "XTERNCMD.EXT")
    if external is not None:
        external.unlink()
    return destination


@unittest.skipUnless(HAVE_REAL, "real HOST/Q samples missing")
class ConvertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.q = load_pair()

    def test_default_orders(self):
        result = B.convert(self.base, self.q, 10)
        # PHost charges 63 supplies + 357 mc for the structure targets and
        # 1300 mc for techH 6 -> 8; the declarations are old - charged.
        expected = [
            (B.CMD_FCODE, 39, b"398"),
            (B.CMD_WAYPOINT, 39, (61, 54)),
            (B.CMD_MISSION, 39, (2,)),
            (B.CMD_PRIMARY_ENEMY, 188, (6,)),
            (B.CMD_PLANET_FCODE, 195, b"ATT"),
            (B.CMD_PLANET_MINES, 195, (409,)),
            (B.CMD_PLANET_FACTORIES, 195, (309,)),
            (B.CMD_PLANET_DEFENCE, 195, (259,)),
            (B.CMD_BASE_TECH_H, 195, (8,)),
            (B.CMD_PLANET_SUPPLIES, 195, (2547, 0)),
            (B.CMD_PLANET_MONEY, 195, (1211, 0)),
        ]
        for code, target, payload in expected:
            command = command_for(result, code, target)
            self.assertIsNotNone(command, f"missing 0x{code:02X} for {target}")
            if isinstance(payload, bytes):
                self.assertEqual(command.payload, payload)
            else:
                self.assertEqual(tuple(command.params), payload)

        # Cargo declarations are PHost's payment, not Q's own numbers.
        self.assertNotEqual(
            command_for(result, B.CMD_PLANET_SUPPLIES, 195).params[0], 947
        )
        self.assertNotEqual(
            command_for(result, B.CMD_PLANET_MONEY, 195).params[0], 0
        )
        # Q's full store/build plan costs more than the planet has left
        # (Q prices the tech jump below PHost), so it is dropped with a note.
        self.assertIsNone(command_for(result, B.CMD_BASE_BUILD, 195))
        self.assertIsNone(command_for(result, B.CMD_BASE_STORE_H, 195))
        self.assertTrue(
            any("store/ship build plan dropped" in note for note in result.notes)
        )
        # Unload to a planet the ship does not orbit is dropped.
        self.assertIsNone(command_for(result, B.CMD_UNLOAD, 105))
        # Unowned planets are filtered even though Q zeroed their factories.
        for command in result.commands:
            self.assertNotEqual(command.target_id, 61)

    def test_no_noop_commands(self):
        result = B.convert(self.base, self.q, 10)
        planets = self.base.array("planet")
        ships = self.base.array("ship")
        bases = self.base.array("base")
        for command in result.commands:
            code, target = command.code, command.target_id
            planet_index = planets.find_by_id(target)
            ship_index = ships.find_by_id(target)
            base_index = bases.find_by_id(target)
            if code == B.CMD_PLANET_FACTORIES:
                self.assertNotEqual(
                    command.params[0], planets.field(planet_index, "factories")
                )
            elif code == B.CMD_PLANET_MINES:
                self.assertNotEqual(
                    command.params[0], planets.field(planet_index, "mines")
                )
            elif code == B.CMD_PLANET_DEFENCE:
                self.assertNotEqual(
                    command.params[0], planets.field(planet_index, "SDI")
                )
            elif code == B.CMD_FCODE:
                self.assertNotEqual(
                    command.payload, ships.field(ship_index, "fCode")
                )
            elif code == B.CMD_WAYPOINT:
                self.assertNotEqual(
                    tuple(command.params),
                    (
                        ships.field(ship_index, "xWay"),
                        ships.field(ship_index, "yWay"),
                    ),
                )
            elif code == B.CMD_BASE_TECH_H:
                self.assertNotEqual(
                    command.params[0], bases.field(base_index, "techH")
                )
            elif code == B.CMD_MESSAGE:
                self.assertGreater(command.target_id, 0)

    def test_full_conversion(self):
        result = B.convert(
            self.base, self.q, 10, options=B.BridgeOptions.full()
        )
        self.assertEqual(
            command_for(result, B.CMD_BASE_TECH_H, 195).params, [8]
        )
        store = command_for(result, B.CMD_BASE_STORE_E, 195)
        self.assertEqual(store.params[:3], [4, 0, 2])
        self.assertEqual(store.params[8], 1)
        build = command_for(result, B.CMD_BASE_BUILD, 195)
        self.assertEqual(build.params, [8, 9, 6, 3, 10, 6, 0])
        self.assertEqual(
            command_for(result, B.CMD_FUEL, 39).params, [140]
        )
        unload = command_for(result, B.CMD_UNLOAD, 105)
        self.assertEqual(unload.params, [0, 0, 0, 0, 0, 0, 480])

    def test_unbudgeted_keeps_unpayable_base_plan(self):
        # budget=False is the fidelity experiment: emit Q's orders even
        # though PHost will report a 448-credit shortfall as materialized.
        result = B.convert(
            self.base, self.q, 10, options=B.BridgeOptions(budget=False)
        )
        self.assertIsNotNone(command_for(result, B.CMD_BASE_BUILD, 195))
        self.assertIsNotNone(command_for(result, B.CMD_BASE_STORE_H, 195))
        self.assertIsNotNone(command_for(result, B.CMD_BASE_TECH_H, 195))

    def test_safe_conversion_has_no_economy(self):
        result = B.convert(
            self.base, self.q, 10, options=B.BridgeOptions.safe()
        )
        codes = {command.code for command in result.commands}
        for code in (
            B.CMD_PLANET_MINES,
            B.CMD_PLANET_FACTORIES,
            B.CMD_PLANET_DEFENCE,
            B.CMD_BASE_TECH_H,
            B.CMD_BASE_BUILD,
        ):
            self.assertNotIn(code, codes)

    def test_messages(self):
        result = B.convert(self.base, self.q, 10)
        messages = result.commands_of(B.CMD_MESSAGE)
        self.assertEqual(len(messages), 10)
        self.assertEqual(
            [command.params[1] for command in messages],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 11],
        )
        for command in messages:
            self.assertEqual(command.params[0], 10)
            self.assertEqual(command.target_id, len(command.payload) - 4)
            self.assertTrue(
                command.message_text.startswith("In the interests")
            )

    def test_no_messages_option(self):
        result = B.convert(
            self.base, self.q, 10,
            options=B.BridgeOptions(include_messages=False),
        )
        self.assertEqual(result.commands_of(B.CMD_MESSAGE), [])

    def test_identical_snapshots_produce_no_commands(self):
        result = B.convert(self.base, self.base.copy(), 10)
        self.assertEqual(result.commands, [])
        self.assertEqual(result.skipped, [])

    def test_ship_field_map(self):
        owned = next(
            index for index in range(500)
            if self.base.ships.owner(index) == 10
        )
        cases = {
            "fCode": (b"ZZZ", B.CMD_FCODE),
            "warp": (1, B.CMD_SPEED),
            "xWay": (1, B.CMD_WAYPOINT),
            "mission": (1, B.CMD_MISSION),
            "enemy": (1, B.CMD_PRIMARY_ENEMY),
            "tow": (1, B.CMD_TOW),
            "iTarget": (1, B.CMD_INTERCEPT),
            "eleN": (1, B.CMD_FUEL),
            "col": (1, B.CMD_COLONISTS),
            "cash": (1, B.CMD_CASH),
            "eleT": (1, B.CMD_CARGO_T),
            "eleD": (1, B.CMD_CARGO_D),
            "eleM": (1, B.CMD_CARGO_M),
            "eleS": (1, B.CMD_CARGO_S),
        }
        options = B.BridgeOptions.full()
        for name, (value, code) in cases.items():
            with self.subTest(field=name):
                new = self.base.copy()
                new.set_field("ship", owned, name, value)
                result = B.convert(self.base, new, 10, options=options)
                ship_id = self.base.ships.record_id(owned)
                self.assertIsNotNone(
                    command_for(result, code, ship_id),
                    f"{name} did not map to 0x{code:02X}",
                )

    def test_planet_field_map(self):
        owned = next(
            index for index in range(500)
            if self.base.planets.owner(index) == 10
        )
        planet_id = self.base.planets.record_id(owned)
        cases = {
            "fCode": (b"ZZZ", B.CMD_PLANET_FCODE),
            "mines": (self.base.planets.field(owned, "mines") + 1,
                      B.CMD_PLANET_MINES),
            "factories": (self.base.planets.field(owned, "factories") + 1,
                          B.CMD_PLANET_FACTORIES),
            "SDI": (self.base.planets.field(owned, "SDI") + 1,
                    B.CMD_PLANET_DEFENCE),
            "taxC": (1, B.CMD_PLANET_CTAX),
            "taxN": (1, B.CMD_PLANET_NTAX),
            "eleT": (1, B.CMD_PLANET_T),
        }
        options = B.BridgeOptions(include_cargo=True)
        for name, (value, code) in cases.items():
            with self.subTest(field=name):
                new = self.base.copy()
                new.set_field("planet", owned, name, value)
                result = B.convert(self.base, new, 10, options=options)
                self.assertIsNotNone(
                    command_for(result, code, planet_id),
                    f"{name} did not map to 0x{code:02X}",
                )

    def test_base_field_map(self):
        owned = next(
            index for index in range(500)
            if self.base.bases.owner(index) == 10
        )
        base = self.base.bases
        base_id = base.record_id(owned)
        cases = {
            "defense": (base.field(owned, "defense") + 1, B.CMD_BASE_DEFENCE),
            "techH": (base.field(owned, "techH") + 1, B.CMD_BASE_TECH_H),
            "mission": (1, B.CMD_BASE_MISSION),
            "workonshipID": (1, B.CMD_BASE_SHIPYARD_SHIP),
            "workonshipAction": (1, B.CMD_BASE_SHIPYARD_ACTION),
        }
        options = B.BridgeOptions(include_base_economy=True)
        for name, (value, code) in cases.items():
            with self.subTest(field=name):
                new = self.base.copy()
                new.set_field("base", owned, name, value)
                result = B.convert(self.base, new, 10, options=options)
                self.assertIsNotNone(
                    command_for(result, code, base_id),
                    f"{name} did not map to 0x{code:02X}",
                )

    def test_fighter_increase_is_dropped(self):
        owned = next(
            index for index in range(500)
            if self.base.bases.owner(index) == 10
        )
        new = self.base.copy()
        new.set_field(
            "base", owned, "storeF",
            self.base.bases.field(owned, "storeF") + 1,
        )
        result = B.convert(self.base, new, 10)
        self.assertIsNone(
            command_for(result, B.CMD_BASE_FIGHTERS, self.base.bases.record_id(owned))
        )
        self.assertTrue(any("fighter build" in note for note in result.notes))

    def test_trn_write_read_roundtrip(self):
        result = B.convert(self.base, self.q, 10)
        rst = parse_rst(LEGACY_GAME / "player10.rst")
        trn = result.trn(
            timestamp=rst.general.timestamp,
            time_checksum=rst.general.time_checksum,
        )
        directory = scratch_dir("trn")
        try:
            path = directory / "player10.trn"
            reference = read_trn(REF_TRN)
            write_trn(
                path, trn,
                fizz=reference.footer.fizz,
                ids=reference.footer.ids,
                signature=reference.footer.signature,
            )
            parsed = read_trn(path)
            self.assertEqual(parsed.header.player, 10)
            self.assertEqual(
                [
                    (command.code, command.target_id, command.payload)
                    for command in parsed.commands
                ],
                [
                    (command.code, command.target_id, command.payload)
                    for command in result.commands
                ],
            )
        finally:
            shutil.rmtree(directory, ignore_errors=True)


@unittest.skipUnless(HAVE_REAL, "real HOST/Q samples missing")
class CliTests(unittest.TestCase):
    def test_dry_run(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = B.main(
                [
                    "--base", str(LEGACY_GAME),
                    "--new", str(Q_OUTPUT),
                    "--race", "10",
                    "--no-messages",
                    "--dry-run",
                ]
            )
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("0x17 SetPFacs", text)
        self.assertIn("skipped field change", text)

    def test_write_out(self):
        directory = scratch_dir("cli")
        try:
            out = directory / "player10.trn"
            with contextlib.redirect_stdout(io.StringIO()):
                code = B.main(
                    [
                        "--base", str(LEGACY_GAME),
                        "--new", str(Q_OUTPUT),
                        "--race", "10",
                        "--out", str(out),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out.is_file())
            parsed = read_trn(out)
            self.assertEqual(parsed.header.player, 10)
            self.assertGreater(len(parsed.commands), 0)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_json(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = B.main(
                [
                    "--base", str(LEGACY_GAME),
                    "--new", str(Q_OUTPUT),
                    "--race", "10",
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn('"race": 10', output.getvalue())


@unittest.skipUnless(
    HAVE_REAL and PHOST.is_file(),
    "PHost binary or samples missing",
)
class PhostIntegrationTests(unittest.TestCase):
    def test_default_bridge_turn_is_clean(self):
        directory = scratch_dir("phost")
        try:
            game = make_game_copy(directory / "game")
            base, q = load_pair()
            result = B.convert(base, q, 10)
            rst = parse_rst(LEGACY_GAME / "player10.rst")
            reference = read_trn(REF_TRN)
            write_trn(
                game / "player10.trn",
                result.trn(
                    timestamp=rst.general.timestamp,
                    time_checksum=rst.general.time_checksum,
                ),
                fizz=reference.footer.fizz,
                ids=reference.footer.ids,
                signature=reference.footer.signature,
            )
            proc = subprocess.run(
                ["./phost", "-k", "-Q", "-S", ".", "."],
                cwd=game,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="cp1251",
                errors="replace",
                timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout)
            log = (game / "host.log").read_text(
                encoding="cp1251", errors="replace"
            )
            for marker in ("Alert", "Turn ignored"):
                self.assertNotIn(marker, log, marker)

            new_rst = parse_rst(game / "player10.rst")
            ship = next(ship for ship in new_rst.ships if ship.ID == 39)
            self.assertEqual(ship.fcode, b"398")
            self.assertEqual((ship.xWay, ship.yWay), (61, 54))
            self.assertEqual(ship.mission, 2)
            planet = next(
                planet for planet in new_rst.planets if planet.Id == 195
            )
            self.assertEqual(planet.factories, 309)
            self.assertEqual(planet.mines, 409)
            self.assertEqual(planet.defposts, 259)
            base = next(base for base in new_rst.bases if base.baseID == 195)
            self.assertEqual(base.Htech, 8)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_unbudgeted_economy_raises_red_alert(self):
        """Regression for the Red Alert the budget exists to prevent.

        Q's full base plan costs 3316 credits under PHost's cost model but
        the planet only has 2868 (Q prices the same tech jump 448 lower and
        spends supplies PHost does not charge).  PHost must reject that
        turn, which is exactly why ``budget`` is the default.
        """
        directory = scratch_dir("phost-red")
        try:
            game = make_game_copy(directory / "game")
            base, q = load_pair()
            result = B.convert(
                base, q, 10, options=B.BridgeOptions(budget=False)
            )
            rst = parse_rst(LEGACY_GAME / "player10.rst")
            reference = read_trn(REF_TRN)
            write_trn(
                game / "player10.trn",
                result.trn(
                    timestamp=rst.general.timestamp,
                    time_checksum=rst.general.time_checksum,
                ),
                fizz=reference.footer.fizz,
                ids=reference.footer.ids,
                signature=reference.footer.signature,
            )
            subprocess.run(
                ["./phost", "-k", "-Q", "-S", ".", "."],
                cwd=game,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="cp1251",
                errors="replace",
                timeout=180,
            )
            log = (game / "host.log").read_text(
                encoding="cp1251", errors="replace"
            )
            self.assertIn("Red Alert", log)
            self.assertIn("Turn ignored", log)
            self.assertIn("credits materialized on planet 195", log)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
