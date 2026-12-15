"""Hull special abilities must come from the game's HULLFUNC.TXT.

The standard hull numbers are only a convention: a custom ship list can put
``Cloak`` on hull 4 and ``Alchemy`` on a transport.  These tests cover the
parser (wildcards, ranges, names, Initialize, race masks), the per-list
results for the ship lists in ``shiplists/`` and the integration with the
bot's ship classification.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_sandbox import FIZZ, prepare_sandbox  # noqa: E402

from vgap_bot.hullfunc import (  # noqa: E402
    FUNC_ADVANCED_CLOAK,
    FUNC_ADVANCED_REFINERY,
    FUNC_ALCHEMY,
    FUNC_ANTI_CLOAK,
    FUNC_BIOSCAN,
    FUNC_CHUNNELING,
    FUNC_CLOAK,
    FUNC_FULL_BIOSCAN,
    FUNC_GLORY_DEVICE_HIGH,
    FUNC_GLORY_DEVICE_LOW,
    FUNC_GRAVITONIC,
    FUNC_HEATS_TO_100,
    FUNC_HEATS_TO_50,
    FUNC_COOLS_TO_50,
    FUNC_HYPERDRIVE,
    FUNC_IMPERIAL_ASSAULT,
    FUNC_ION_SHIELD,
    FUNC_RAMSCOOP,
    FUNC_REFINERY,
    HullFunctions,
    default_hull_functions,
    find_hullfunc,
    load_hullfunc,
    parse_hullfunc,
)
from vgap_bot.military import (  # noqa: E402
    HULLS,
    HULL_FUNCS,
    classify_ship,
    counter_composition,
    hull_functions,
    hull_has_function,
    is_carrier,
    is_cloaker,
    is_fighter_factory,
    is_support_hull,
    is_terraformer,
    load_shiplist,
    reset_shiplist,
    shiplist_from,
)
from vgap_bot.model import Ship  # noqa: E402
from vgap_bot.trn import trn_from_rst, write_trn  # noqa: E402
from vgap_bot.player import PlayerBot  # noqa: E402
from vgap_bot.rst import parse_rst  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SHIPLISTS = ROOT / "shiplists"
G1 = ROOT / "games" / "G1"


def hull_names() -> dict[int, str]:
    return {hull: spec.name for hull, spec in HULLS.items()}


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
class HullfuncParserTests(unittest.TestCase):
    def parse(self, text: str, **kwargs) -> HullFunctions:
        kwargs.setdefault("hull_count", 105)
        kwargs.setdefault("hull_names", hull_names())
        return parse_hullfunc(text, **kwargs)

    def test_default_abilities(self):
        table = default_hull_functions()
        self.assertTrue(table.is_refinery(104))
        self.assertTrue(table.is_alchemy(105))
        self.assertTrue(table.is_advanced_refinery(97))
        self.assertTrue(table.is_cloaker(21))
        self.assertTrue(table.has_advanced_cloak(29))
        self.assertTrue(table.has_advanced_cloak(31))
        self.assertTrue(table.has(3, FUNC_HEATS_TO_50))
        self.assertTrue(table.has(8, FUNC_COOLS_TO_50))
        self.assertTrue(table.has(64, FUNC_HEATS_TO_100))
        self.assertTrue(table.has(69, FUNC_IMPERIAL_ASSAULT))
        self.assertTrue(table.has(84, FUNC_FULL_BIOSCAN))
        self.assertTrue(table.has(96, FUNC_RAMSCOOP))
        self.assertTrue(table.has(96, FUNC_BIOSCAN))
        self.assertTrue(table.has(56, FUNC_CHUNNELING))
        self.assertTrue(table.has(39, FUNC_GLORY_DEVICE_HIGH))
        self.assertTrue(table.has(41, FUNC_GLORY_DEVICE_LOW))
        self.assertTrue(table.has(44, FUNC_GRAVITONIC))
        self.assertTrue(table.has(51, FUNC_HYPERDRIVE))
        self.assertTrue(table.has(7, FUNC_ANTI_CLOAK))

    def test_wildcard_expands_to_every_hull(self):
        table = self.parse(
            "Initialize = Clear\n"
            "Function = 38\n"
            "Hull = *\n"
            "RacesAllowed = +1\n"
            "Hull = 4\n"
            "RacesAllowed = +\n"
        )
        for hull in range(1, 106):
            self.assertTrue(table.has(hull, FUNC_ION_SHIELD, 1), hull)
        self.assertTrue(table.has(4, FUNC_ION_SHIELD, 2))
        self.assertFalse(table.has(5, FUNC_ION_SHIELD, 2))

    def test_ranges_lists_and_names(self):
        table = self.parse(
            "Initialize = Clear\n"
            "Function = Ramscoop\n"
            "Hull = 1-3,5\n"
            "RacesAllowed = +\n"
            "Hull = MERLIN\n"
            "RacesAllowed = +\n"
        )
        self.assertEqual(
            table.hulls_with(FUNC_RAMSCOOP), {1, 2, 3, 5, 105}
        )

    def test_name_is_a_case_insensitive_prefix(self):
        table = self.parse(
            "Initialize = Clear\n"
            "Function = 0\n"
            "Hull = merlin class\n"
            "RacesAllowed = +\n"
        )
        self.assertTrue(table.is_alchemy(105))
        self.assertFalse(table.is_alchemy(104))

    def test_initialize_default_and_clear(self):
        table = self.parse("Initialize = Clear\n")
        self.assertEqual(len(table), 0)
        table = self.parse(
            "Initialize = Clear\n"
            "Function = 0\n"
            "Hull = 1\n"
            "Initialize = Default\n"
        )
        self.assertTrue(table.is_alchemy(105))
        self.assertTrue(table.is_refinery(104))
        self.assertFalse(table.is_alchemy(1))
        # 'Init' is accepted as a prefix, like 'init = default' in G1.
        table = self.parse("Init = Default\n")
        self.assertTrue(table.is_alchemy(105))
        # Default is a merge, not a reset: earlier assignments stay.
        table = self.parse(
            "Function = 0\n"
            "Hull = 1\n"
            "RacesAllowed = +\n"
            "Initialize = Default\n"
        )
        self.assertTrue(table.is_alchemy(1))
        self.assertTrue(table.is_alchemy(105))

    def test_races_allowed_adds_and_removes(self):
        table = self.parse(
            "Init = Default\n"
            "Hull = 21\n"
            "Function = 16\n"
            "RacesAllowed = - +3\n"
        )
        self.assertFalse(table.has(21, FUNC_CLOAK, 1))
        self.assertTrue(table.has(21, FUNC_CLOAK, 3))
        # Hull 22 still has the unrestricted default cloak.
        self.assertTrue(table.has(22, FUNC_CLOAK, 1))
        self.assertTrue(table.has(22, FUNC_CLOAK, 3))

    def test_players_allowed_is_the_same_mask(self):
        table = self.parse(
            "Initialize = Clear\n"
            "Function = 10\n"
            "Hull = 7\n"
            "PlayersAllowed = +5\n"
        )
        self.assertFalse(table.has(7, FUNC_ANTI_CLOAK, 1))
        self.assertTrue(table.has(7, FUNC_ANTI_CLOAK, 5))

    def test_unknown_and_out_of_range_lines_are_ignored(self):
        table = self.parse(
            "Initialize = Clear\n"
            "Hull = 999\n"
            "Function = 0\n"
            "Function = 999\n"
            "Hull = 1\n"
            "RacesAllowed = +\n"
            "Nonsense = 1\n"
        )
        self.assertEqual(len(table), 0)

    def test_comments_tabs_and_crlf(self):
        table = self.parse(
            "Initialize = Clear\r\n"
            "Function = 0\t# Alchemy\r\n"
            "Hull = 1, 2   # two hulls\r\n"
            "RacesAllowed = +\r\n"
        )
        self.assertTrue(table.is_alchemy(1))
        self.assertTrue(table.is_alchemy(2))

    def test_section_marker(self):
        text = (
            "% SHIPLIST\n"
            "Function = 0\n"
            "Hull = 1\n"
            "RacesAllowed = +\n"
            "% HULLFUNC\n"
            "Function = 1\n"
            "Hull = 2\n"
            "RacesAllowed = +\n"
        )
        table = parse_hullfunc(
            text, hull_count=105, hull_names=hull_names(), section="hullfunc"
        )
        self.assertFalse(table.is_alchemy(1))
        self.assertTrue(table.is_refinery(2))


# ---------------------------------------------------------------------------
# The real ship lists
# ---------------------------------------------------------------------------
class ShipListHullfuncTests(unittest.TestCase):
    def tearDown(self):
        reset_shiplist()

    def test_lists_without_hullfunc_use_p_host_defaults(self):
        for name in ("tlist-original", "glist", "plist-1"):
            directory = SHIPLISTS / name
            self.assertIsNone(find_hullfunc(directory), name)
            self.assertTrue(load_shiplist(directory), name)
            self.assertEqual(HULL_FUNCS, default_hull_functions(), name)
            self.assertTrue(is_support_hull(104), name)
            self.assertTrue(is_support_hull(105), name)
            self.assertTrue(is_cloaker(21), name)
            self.assertEqual(
                load_hullfunc(directory), default_hull_functions(), name
            )

    def test_plist_32_std_hullfunc_is_applied(self):
        directory = SHIPLISTS / "plist-32-std"
        self.assertIsNotNone(find_hullfunc(directory))
        self.assertTrue(load_shiplist(directory))
        # Explicit assignments from HULLFUNC.TXT.
        self.assertTrue(hull_has_function(100, FUNC_ALCHEMY))
        self.assertTrue(hull_has_function(105, FUNC_ALCHEMY))
        self.assertTrue(hull_has_function(104, FUNC_REFINERY))
        self.assertTrue(
            hull_has_function(104, FUNC_ADVANCED_REFINERY)
        )
        self.assertTrue(
            hull_has_function(97, FUNC_ADVANCED_REFINERY)
        )
        self.assertTrue(hull_has_function(3, FUNC_HEATS_TO_50))
        self.assertTrue(hull_has_function(8, FUNC_COOLS_TO_50))
        self.assertTrue(hull_has_function(89, FUNC_COOLS_TO_50))
        self.assertTrue(hull_has_function(64, FUNC_HEATS_TO_100))
        self.assertTrue(
            hull_has_function(38, FUNC_GLORY_DEVICE_HIGH)
        )
        self.assertTrue(
            hull_has_function(21, FUNC_ADVANCED_CLOAK)
        )
        # Init = Default keeps the standard abilities of unlisted hulls.
        self.assertTrue(is_cloaker(22))
        self.assertTrue(hull_has_function(51, FUNC_HYPERDRIVE))

    def test_plist_32_std_wildcard_is_race_restricted(self):
        self.assertTrue(load_shiplist(SHIPLISTS / "plist-32-std"))
        # Function 38 (IonShield), Hull = *, RacesAllowed = +1.
        self.assertTrue(HULL_FUNCS.has(1, FUNC_ION_SHIELD, 1))
        self.assertFalse(HULL_FUNCS.has(1, FUNC_ION_SHIELD, 2))
        # Hull 4 has its own unrestricted IonShield assignment.
        self.assertTrue(HULL_FUNCS.has(4, FUNC_ION_SHIELD, 2))

    def test_g1_init_default_keeps_defaults_and_applies_overrides(self):
        self.assertTrue(load_shiplist(G1))
        # Init = Default ...
        self.assertTrue(hull_has_function(105, FUNC_ALCHEMY))
        self.assertTrue(hull_has_function(104, FUNC_REFINERY))
        self.assertTrue(is_cloaker(21))
        # ... then the four G1 assignments.
        self.assertTrue(hull_has_function(93, FUNC_HYPERDRIVE))
        self.assertTrue(HULL_FUNCS.has(48, FUNC_CLOAK, 3))
        self.assertFalse(HULL_FUNCS.has(48, FUNC_CLOAK, 1))
        self.assertTrue(HULL_FUNCS.has(80, FUNC_ANTI_CLOAK, 9))
        self.assertFalse(HULL_FUNCS.has(80, FUNC_ANTI_CLOAK, 1))
        self.assertTrue(HULL_FUNCS.has(102, FUNC_RAMSCOOP, 11))
        self.assertFalse(HULL_FUNCS.has(102, FUNC_RAMSCOOP, 1))

    def test_tlist_11_overrides_a_default(self):
        self.assertTrue(load_shiplist(SHIPLISTS / "tlist-11"))
        # Init = Default, then hull 15 gets hyperdrive for race 10 only.
        self.assertTrue(HULL_FUNCS.has(15, FUNC_HYPERDRIVE, 10))
        self.assertFalse(HULL_FUNCS.has(15, FUNC_HYPERDRIVE, 1))
        self.assertTrue(hull_has_function(105, FUNC_ALCHEMY))

    def test_shiplist_context_restores_hull_functions(self):
        before = HULL_FUNCS.copy()
        with shiplist_from(SHIPLISTS / "plist-32-std") as loaded:
            self.assertTrue(loaded)
            self.assertTrue(hull_has_function(100, FUNC_ALCHEMY))
        self.assertEqual(HULL_FUNCS, before)

    def test_reset_restores_the_builtin_functions(self):
        self.assertTrue(load_shiplist(SHIPLISTS / "plist-32-std"))
        reset_shiplist()
        self.assertEqual(HULL_FUNCS, default_hull_functions())


# ---------------------------------------------------------------------------
# Integration: the bot classifies hulls with the parsed functions
# ---------------------------------------------------------------------------
class ShipRoleFunctionTests(unittest.TestCase):
    def tearDown(self):
        reset_shiplist()

    def role(self, hull: int):
        return classify_ship(Ship(ID=1, pNum=1, hull=hull))

    def test_standard_roles_carry_their_functions(self):
        self.assertEqual(hull_functions(105), frozenset({FUNC_ALCHEMY}))
        self.assertTrue(self.role(105).is_alchemy)
        self.assertTrue(self.role(104).is_refinery)
        self.assertTrue(self.role(21).cloaks)
        self.assertTrue(self.role(29).cloaks)
        self.assertTrue(self.role(96).has_ramscoop)
        self.assertTrue(self.role(96).bioscan)
        self.assertTrue(self.role(56).chunnels)
        self.assertTrue(self.role(39).has_glory_device)
        self.assertTrue(self.role(69).has_imperial_assault)
        self.assertTrue(self.role(7).anti_cloak)
        self.assertTrue(self.role(51).hyperdrive)
        self.assertTrue(self.role(3).terraforms)
        self.assertFalse(self.role(1).cloaks)

    def test_custom_hullfunc_moves_abilities_to_other_hulls(self):
        source = SHIPLISTS / "plist-32-std"
        with tempfile.TemporaryDirectory(prefix="vgap_hullfunc_") as tmp:
            game = Path(tmp)
            for name in (
                "hullspec.dat",
                "truehull.dat",
                "engspec.dat",
                "beamspec.dat",
                "torpspec.dat",
            ):
                (game / name).write_bytes((source / name.upper()).read_bytes())
            (game / "HULLFUNC.TXT").write_text(
                "Init = Default\n"
                "Hull = 1\n"
                "Function = Cloak\n"
                "RacesAllowed = +\n"
                "Hull = 2\n"
                "Function = Alchemy\n"
                "RacesAllowed = +\n",
                encoding="latin1",
            )
            self.assertTrue(load_shiplist(game))
            self.assertTrue(self.role(1).cloaks)
            self.assertTrue(self.role(2).is_alchemy)
            # And the defaults still apply to the standard hulls.
            self.assertTrue(self.role(105).is_alchemy)

    def test_support_hulls_are_recognised_by_function_not_number(self):
        self.assertTrue(is_support_hull(104))
        self.assertTrue(is_support_hull(105))
        self.assertFalse(is_support_hull(1))
        self.assertTrue(is_terraformer(3))
        self.assertFalse(is_terraformer(1))

    def test_fighter_bays_are_a_hullspec_property(self):
        self.assertTrue(is_carrier(19))
        self.assertTrue(is_fighter_factory(19))
        self.assertFalse(is_carrier(1))
        self.assertFalse(is_fighter_factory(1))

    def test_enemy_cloakers_change_the_counter_composition(self):
        mix = counter_composition(0, {"cloaker"}, "patrol")
        self.assertGreaterEqual(mix.wanted.get("escort", 0), 2)
        self.assertGreaterEqual(mix.wanted.get("scout", 0), 2)
        self.assertTrue(
            any("cloaker" in reason for reason in mix.reasons)
        )


# ---------------------------------------------------------------------------
# Sandbox: a game turn with a non-standard HULLFUNC.TXT
# ---------------------------------------------------------------------------
@unittest.skipUnless(FIZZ.exists(), "fizz fixture not available")
class SandboxHullfuncTests(unittest.TestCase):
    def test_bot_sees_custom_abilities_and_the_turn_is_accepted(self):
        with tempfile.TemporaryDirectory(prefix="vgap_bot_hf_") as tmp:
            sandbox = Path(tmp) / "game"
            engine = prepare_sandbox(sandbox)
            rst = parse_rst(sandbox / "player1.rst")
            owned = [ship for ship in rst.ships if ship.pNum == 1]
            self.assertTrue(owned, "sandbox player 1 has no ships")
            hull = owned[0].hull
            other = next(
                (ship.hull for ship in owned if ship.hull != hull), hull
            )
            (sandbox / "HULLFUNC.TXT").write_text(
                "Init = Default\n"
                f"Hull = {hull}\n"
                "Function = Cloak\n"
                "RacesAllowed = +\n"
                f"Hull = {other}\n"
                "Function = Alchemy\n"
                "RacesAllowed = +\n",
                encoding="latin1",
            )
            bot = PlayerBot()
            plan = bot.plan(rst)
            roles = {role.hull: role for role in plan.military.roles}
            self.assertTrue(roles[hull].cloaks)
            self.assertTrue(roles[other].is_alchemy)

            trn = trn_from_rst(rst, include_commands=False)
            trn.commands = plan.commands
            write_trn(
                sandbox / "player1.trn",
                trn,
                share_ids=False,
                fizz_path=FIZZ,
            )
            engine.run_turn()
            log = (sandbox / "host.log").read_text(errors="replace")
            self.assertNotIn("hacked", log.lower())
            self.assertNotIn("Red Alert", log)
            self.assertNotIn("Turn ignored", log)


if __name__ == "__main__":
    unittest.main()
