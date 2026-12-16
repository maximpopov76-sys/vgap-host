"""Tests for the named behaviour probes (``bots.tools.pattern_probes``).

Every fixture is built here from the record layouts: a minimal RST with a
few ships, a handful of decision records and a tiny TRN.  No arena match is
read and nothing runs the host.
"""

from __future__ import annotations

import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from bots.tools import pattern_probes as probes
from vgap_bot.model import TrnCommand, TrnFile, TrnHeader
from vgap_host.formats import Base as HostBase
from vgap_host.formats import Planet as HostPlanet
from vgap_host.formats import Ship as HostShip

GENERAL = struct.Struct("<18s44HH20s3iHH")
STAMP = b"01-02-200012:34:56"


def rst_bytes(
    ships: list[HostShip],
    *,
    planets: list[HostPlanet] | None = None,
    bases: list[HostBase] | None = None,
    turn: int = 1,
    player: int = 1,
) -> bytes:
    """A minimal parseable RST: ships, optional planets/bases, general data."""
    sections: dict[int, bytes] = {
        1: struct.pack("<H", len(ships)) + b"".join(ship.pack() for ship in ships)
    }
    if planets:
        sections[3] = struct.pack("<H", len(planets)) + b"".join(
            planet.pack() for planet in planets
        )
    if bases:
        sections[4] = struct.pack("<H", len(bases)) + b"".join(
            base.pack() for base in bases
        )
    general = GENERAL.pack(
        STAMP,
        *([0] * 44),
        player,
        b"",
        0,
        0,
        0,
        turn,
        0,
    )
    pointers = [0] * 8
    payload = b""
    offset = 32  # header
    for section in range(1, 9):
        if section == 7:
            pointers[6] = offset + 1
            payload += general
            offset += len(general)
        elif section in sections:
            pointers[section - 1] = offset + 1
            payload += sections[section]
            offset += len(sections[section])
    return struct.pack("<8I", *pointers) + payload


def decision(**values) -> dict:
    record = {
        "turn": 1,
        "race": 1,
        "actor": {"kind": "ship", "id": 1},
        "command": {"code": 2, "name": "speed", "value": 0},
        "summary": "scout #1: warp 0",
        "reason": "test reason",
        "rule_ref": ["heuristic:test"],
    }
    record.update(values)
    return record


def turn_summary(turn: int, **inputs) -> dict:
    """A turn-summary record carrying the convergence metrics in ``inputs``."""
    return decision(
        turn=turn,
        actor={"kind": "empire", "id": 1},
        command={"code": 0, "name": "turn-summary"},
        summary="turn summary",
        reason="turn summary",
        rule_ref=["mech:turn-summary"],
        kind="turn-summary",
        inputs=inputs,
    )


class MatchFixture:
    """Write a tiny match directory (turns/ and logs/) under a temp dir."""

    def __init__(self, root: Path):
        self.root = root
        self.match = root / "synthetic-match"
        (self.match / "turns").mkdir(parents=True)
        (self.match / "logs").mkdir(parents=True)

    def turn(
        self,
        number: int,
        ships: list[HostShip],
        *,
        race: int = 1,
        planets: list[HostPlanet] | None = None,
        bases: list[HostBase] | None = None,
    ) -> None:
        directory = self.match / "turns" / f"t{number:03d}" / "rst"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"player{race}.rst").write_bytes(
            rst_bytes(
                ships,
                planets=planets,
                bases=bases,
                turn=number,
                player=race,
            )
        )

    def trn(self, number: int, commands: list[TrnCommand], *, race: int = 1) -> None:
        from vgap_bot.trn import write_trn

        directory = self.match / "turns" / f"t{number:03d}" / "trn"
        directory.mkdir(parents=True, exist_ok=True)
        write_trn(
            directory / f"player{race}.trn",
            TrnFile(header=TrnHeader(player=race), commands=commands),
        )

    def decisions(self, records: list[dict], *, turn: int = 1, race: int = 1) -> None:
        directory = self.match / "logs" / "decisions" / f"turn{turn:03d}"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"race{race}.jsonl"
        path.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
            encoding="utf-8",
        )

    def host_log(self, text: str, *, turn: int = 1) -> None:
        (self.match / "logs" / f"host-turn{turn:03d}.log").write_text(
            text, encoding="cp1251"
        )


class ProbeDataTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fixture = MatchFixture(Path(self._tmp.name))

    def _probes(self, names: list[str]) -> dict[str, dict]:
        report = probes.probe_match(self.fixture.match, names)
        return {item["probe"]: item for item in report["probes"]}


class StreakTest(unittest.TestCase):
    def test_consecutive_turns_extend_only(self) -> None:
        runs = probes.streak_runs({1: True, 2: True, 4: True, 5: True, 6: True})
        self.assertEqual(runs, [(1, 2, 2), (4, 6, 3)])

    def test_false_and_empty(self) -> None:
        self.assertEqual(probes.streak_runs({}), [])
        self.assertEqual(probes.streak_runs({1: False, 2: False}), [])

    def test_longest_run_tie_keeps_first(self) -> None:
        length, first, last = probes._longest_run(
            {1: True, 2: True, 5: True, 6: True}
        )
        self.assertEqual((length, first, last), (2, 1, 2))


class RstProbeTest(ProbeDataTest):
    def _three_turns(self) -> None:
        self.fixture.turn(
            1,
            [
                HostShip(ID=1, pNum=1, warp=0, mission=9, eleN=0),
                HostShip(ID=2, pNum=1, warp=5, mission=1, eleN=100),
            ],
        )
        self.fixture.turn(
            2,
            [
                HostShip(ID=1, pNum=1, warp=0, mission=9, eleN=0),
                HostShip(ID=2, pNum=1, warp=0, mission=1, eleN=100),
            ],
        )
        self.fixture.turn(
            3,
            [
                HostShip(ID=1, pNum=1, warp=0, mission=9, eleN=0),
                HostShip(ID=2, pNum=1, warp=0, mission=1, eleN=0),
            ],
        )

    def test_dry_and_park_streaks(self) -> None:
        self._three_turns()
        got = self._probes(
            [
                "dry_fleet_pct",
                "max_dry_streak",
                "deep_parked_count",
                "max_park_streak",
                "zero_speed_with_fuel_pct",
            ]
        )
        self.assertEqual(got["dry_fleet_pct"]["value"], 100.0)
        self.assertEqual(got["dry_fleet_pct"]["details"]["dry"], 2)
        self.assertEqual(got["max_dry_streak"]["value"], 3)
        self.assertEqual(got["max_dry_streak"]["details"]["ship"], 1)
        self.assertEqual(got["deep_parked_count"]["value"], 0)
        self.assertEqual(got["max_park_streak"]["value"], 3)
        # fuel>=1 records: ship 2 on turns 1 and 2; one of them has speed 0.
        self.assertEqual(got["zero_speed_with_fuel_pct"]["value"], 50.0)
        self.assertEqual(
            got["zero_speed_with_fuel_pct"]["details"]["fuelled_records"], 2
        )

    def test_useful_mission(self) -> None:
        self._three_turns()
        got = self._probes(["useful_mission_pct"])
        # Ship 1 sits still on mission 9 (productive); ship 2 is parked on
        # mission 1 in the last turn: one of two is useful.
        self.assertEqual(got["useful_mission_pct"]["value"], 50.0)

    def test_combat_and_credit_probes_need_no_data(self) -> None:
        self._three_turns()
        got = self._probes(["combat_ship_count", "credit_concentration"])
        self.assertEqual(got["combat_ship_count"]["value"], 0)
        self.assertEqual(got["credit_concentration"]["source"], "missing")
        self.assertIsNone(got["credit_concentration"]["value"])

    def test_deep_park_threshold(self) -> None:
        for turn in range(1, 22):
            self.fixture.turn(
                turn, [HostShip(ID=7, pNum=1, warp=0, mission=1, eleN=50)]
            )
        got = self._probes(["deep_parked_count", "max_park_streak"])
        self.assertEqual(got["deep_parked_count"]["value"], 1)
        self.assertEqual(got["max_park_streak"]["value"], 21)


class TrnProbeTest(ProbeDataTest):
    def test_fuel_handed_away_is_negative_0x0b_delta(self) -> None:
        self.fixture.turn(1, [HostShip(ID=5, pNum=1, warp=3, mission=1, eleN=100)])
        self.fixture.trn(1, [TrnCommand.words(0x0B, 5, 70)])
        got = self._probes(["fuel_delivered_kt"])
        self.assertEqual(got["fuel_delivered_kt"]["value"], 30)
        self.assertEqual(got["fuel_delivered_kt"]["details"]["received_or_loaded_kt"], 0)

    def test_loading_is_not_a_delivery(self) -> None:
        self.fixture.turn(1, [HostShip(ID=5, pNum=1, warp=0, mission=1, eleN=0)])
        self.fixture.trn(1, [TrnCommand.words(0x0B, 5, 80)])
        got = self._probes(["fuel_delivered_kt"])
        self.assertEqual(got["fuel_delivered_kt"]["value"], 0)
        self.assertEqual(
            got["fuel_delivered_kt"]["details"]["received_or_loaded_kt"], 80
        )

    def test_no_trn_is_missing(self) -> None:
        self.fixture.turn(1, [HostShip(ID=5, pNum=1, warp=0, mission=1, eleN=0)])
        got = self._probes(["fuel_delivered_kt"])
        self.assertEqual(got["fuel_delivered_kt"]["source"], "missing")
        self.assertIsNone(got["fuel_delivered_kt"]["value"])


class DecisionProbeTest(ProbeDataTest):
    def test_plan_probes(self) -> None:
        records = []
        for turn in (1, 2, 3):
            records.append(
                decision(
                    turn=turn,
                    actor={"kind": "ship", "id": 11},
                    reason="dry 28 turns: no tanker: waiting for tanker #209",
                )
            )
        records += [
            decision(reason="waits >= limit: write the wait off"),
            decision(
                actor={"kind": "ship", "id": 12},
                reason="idle: support: alchemy hull (HULLFUNC): reserve for alchemy work",
            ),
            decision(
                actor={"kind": "ship", "id": 13},
                summary="Hiss planet",
                reason="Lizard Hissssss at planet #4: +0 credits/turn, capacity 1",
            ),
            decision(reason="first wave: carry 0 colonists to planet #13"),
            decision(reason="first wave: 0 colonists left"),
            decision(
                reason="grow mining: mines 100 -> 464; mines come after factories"
            ),
            decision(
                reason="hold factories at the current level",
                alternatives=[
                    {"option": "build", "why_not": "the planet can pay for one more factory"}
                ],
            ),
            decision(
                actor={"kind": "base", "id": 17},
                command={"code": 40, "name": "base_defense", "value": 100},
                reason="rich planet",
            ),
            decision(reason="hold position: there is no profitable move this turn"),
            decision(reason="hold garrison: target #1 still valid, role cooldown 1/3 turns"),
        ]
        self.fixture.decisions(records)
        got = self._probes(
            [
                "tanker_wait_max",
                "write_off_count",
                "support_hull_idle_count",
                "hiss_zero_yield_count",
                "first_wave_empty_cargo_count",
                "weak_heuristic_count",
                "base_defence_100_count",
                "idle_hold_no_reason_count",
                "role_cooldown_hold_count",
            ]
        )
        self.assertEqual(got["tanker_wait_max"]["value"], 3)
        self.assertEqual(got["write_off_count"]["value"], 1)
        self.assertEqual(got["support_hull_idle_count"]["value"], 1)
        self.assertEqual(got["hiss_zero_yield_count"]["value"], 1)
        self.assertEqual(got["first_wave_empty_cargo_count"]["value"], 2)
        self.assertEqual(got["weak_heuristic_count"]["value"], 2)
        self.assertEqual(got["base_defence_100_count"]["value"], 1)
        self.assertEqual(got["idle_hold_no_reason_count"]["value"], 1)
        self.assertEqual(got["role_cooldown_hold_count"]["value"], 1)

    def test_handoff_to_hold_uses_the_next_rst(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1, warp=5, mission=1, eleN=50)])
        self.fixture.turn(2, [HostShip(ID=1, pNum=1, warp=0, mission=1, eleN=50)])
        self.fixture.decisions(
            [
                decision(
                    turn=1,
                    reason="ping-pong exhausted: handing the task to the defender",
                )
            ]
        )
        got = self._probes(["handoff_to_hold_pct"])
        self.assertEqual(got["handoff_to_hold_pct"]["value"], 100.0)
        self.assertEqual(got["handoff_to_hold_pct"]["details"]["checked"], 1)

    def test_role_mismatch_only_compares_shared_vocabulary(self) -> None:
        self.fixture.decisions(
            [
                decision(summary="scout #1: warp 5", inputs={"assigned_role": "refuel"}),
                decision(summary="scout #2: warp 5", inputs={"assigned_role": "scout"}),
                decision(summary="freighter #3: load", inputs={"assigned_role": "logistics"}),
                decision(summary="no role here", inputs={}),
            ]
        )
        got = self._probes(["role_mismatch_pct"])
        self.assertEqual(got["role_mismatch_pct"]["details"]["comparable"], 2)
        self.assertEqual(got["role_mismatch_pct"]["value"], 50.0)


class ConvergenceSummaryProbeTest(ProbeDataTest):
    """The four convergence probes read turn-summary ``inputs`` only."""

    NAMES = [
        "command_convergence_pct",
        "obligation_coverage_pct",
        "orphan_command_count",
        "unmet_obligation_count",
    ]

    def test_registered_with_specs(self) -> None:
        for name in self.NAMES:
            with self.subTest(probe=name):
                self.assertIn(name, probes.PROBES)
                self.assertIn(name, probes.PROBE_SPECS)
                spec = probes.PROBE_SPECS[name]
                self.assertEqual(spec.probe, name)
                self.assertEqual(spec.source, "decisions")
                self.assertTrue(spec.unit)
                self.assertTrue(spec.description)

    def test_weighted_pct_sums_and_details(self) -> None:
        self.fixture.decisions(
            [
                turn_summary(
                    1,
                    commands_total=10,
                    commands_converged=8,
                    command_convergence_pct=80.0,
                    obligations_required=5,
                    obligations_fulfilled=4,
                    obligation_coverage_pct=80.0,
                    orphan_commands=2,
                    unmet_obligations=1,
                ),
                turn_summary(
                    2,
                    commands_total=30,
                    commands_converged=18,
                    command_convergence_pct=60.0,
                    obligations_required=5,
                    obligations_fulfilled=1,
                    obligation_coverage_pct=20.0,
                    orphan_commands=0,
                    unmet_obligations=4,
                ),
                # a zero-total turn does not change the weighted ratio
                turn_summary(
                    3,
                    commands_total=0,
                    commands_converged=0,
                    command_convergence_pct=100.0,
                    obligations_required=2,
                    obligations_fulfilled=2,
                    obligation_coverage_pct=100.0,
                    orphan_commands=3,
                    unmet_obligations=0,
                ),
            ]
        )
        got = self._probes(self.NAMES)
        convergence = got["command_convergence_pct"]
        self.assertEqual(convergence["value"], 65.0)  # 26 of 40
        self.assertEqual(convergence["source"], "decisions")
        self.assertEqual(
            convergence["details"],
            {"turns": 3, "commands_total": 40, "commands_converged": 26},
        )
        coverage = got["obligation_coverage_pct"]
        self.assertEqual(coverage["value"], 58.33)  # 7 of 12
        self.assertEqual(
            coverage["details"],
            {"turns": 3, "obligations_required": 12, "obligations_fulfilled": 7},
        )
        orphans = got["orphan_command_count"]
        self.assertEqual(orphans["value"], 5)
        self.assertEqual(orphans["unit"], "commands")
        self.assertEqual(
            orphans["details"], {"turns": 3, "orphans_by_turn": {"1": 2, "2": 0, "3": 3}}
        )
        unmet = got["unmet_obligation_count"]
        self.assertEqual(unmet["value"], 5)
        self.assertEqual(unmet["unit"], "obligations")
        self.assertEqual(
            unmet["details"], {"turns": 3, "unmet_by_turn": {"1": 1, "2": 4, "3": 0}}
        )

    def test_all_zero_totals_average_the_reported_pct(self) -> None:
        self.fixture.decisions(
            [
                turn_summary(
                    1,
                    commands_total=0,
                    commands_converged=0,
                    command_convergence_pct=100.0,
                    obligations_required=0,
                    obligations_fulfilled=0,
                    obligation_coverage_pct=100.0,
                ),
                turn_summary(
                    2,
                    commands_total=0,
                    commands_converged=0,
                    command_convergence_pct=50.0,
                    obligations_required=0,
                    obligations_fulfilled=0,
                    obligation_coverage_pct=0.0,
                ),
            ]
        )
        got = self._probes(["command_convergence_pct", "obligation_coverage_pct"])
        self.assertEqual(got["command_convergence_pct"]["value"], 75.0)
        self.assertEqual(got["obligation_coverage_pct"]["value"], 50.0)
        self.assertEqual(
            got["command_convergence_pct"]["details"]["commands_total"], 0
        )

    def test_old_archive_is_missing_not_zero(self) -> None:
        self.fixture.decisions([turn_summary(1, credits=500, ships=7)])
        got = self._probes(self.NAMES)
        for name in self.NAMES:
            with self.subTest(probe=name):
                self.assertIsNone(got[name]["value"])
                self.assertEqual(got[name]["source"], "missing")
                self.assertEqual(
                    got[name]["details"]["reason"],
                    "turn summary has no convergence metrics",
                )

    def test_non_numeric_values_are_ignored(self) -> None:
        self.fixture.decisions(
            [
                turn_summary(1, commands_total="12", commands_converged=5),
                turn_summary(2, commands_total=10, commands_converged=None),
                turn_summary(3, commands_total=True, commands_converged=3),
                turn_summary(
                    4,
                    orphan_commands="3",
                    unmet_obligations=False,
                    obligations_required=[1],
                ),
                turn_summary(
                    5,
                    commands_total=4,
                    commands_converged=1,
                    orphan_commands=2,
                    unmet_obligations=1,
                ),
            ]
        )
        got = self._probes(self.NAMES)
        self.assertEqual(got["command_convergence_pct"]["value"], 25.0)
        self.assertEqual(got["command_convergence_pct"]["details"]["turns"], 1)
        self.assertEqual(got["orphan_command_count"]["value"], 2)
        self.assertEqual(got["orphan_command_count"]["details"]["turns"], 1)
        self.assertEqual(got["unmet_obligation_count"]["value"], 1)
        self.assertEqual(got["unmet_obligation_count"]["details"]["turns"], 1)
        self.assertEqual(got["obligation_coverage_pct"]["source"], "missing")

    def test_only_broken_values_is_missing(self) -> None:
        self.fixture.decisions(
            [
                turn_summary(
                    1,
                    commands_total="x",
                    commands_converged=None,
                    obligations_required=False,
                    obligations_fulfilled="4",
                    orphan_commands=[],
                    unmet_obligations=True,
                )
            ]
        )
        got = self._probes(self.NAMES)
        for name in self.NAMES:
            with self.subTest(probe=name):
                self.assertIsNone(got[name]["value"])
                self.assertEqual(got[name]["source"], "missing")

    def test_non_summary_records_are_ignored(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    turn=1,
                    actor={"kind": "ship", "id": 1},
                    inputs={
                        "commands_total": 100,
                        "commands_converged": 0,
                        "orphan_commands": 9,
                    },
                )
            ]
        )
        got = self._probes(self.NAMES)
        for name in self.NAMES:
            with self.subTest(probe=name):
                self.assertIsNone(got[name]["value"])
                self.assertEqual(got[name]["source"], "missing")


class HostProbeTest(ProbeDataTest):
    def test_tow_warning_is_counted(self) -> None:
        self.fixture.host_log(
            "WARNING: Towing ship (408) and tow target (152) have different coordinates!\n"
            "WARNING: player7.trn : Yellow Alert\n"
            "WARNING: Towing ship (476) and tow target (399) have different coordinates!\n"
        )
        got = self._probes(["tow_without_rendezvous"])
        self.assertEqual(got["tow_without_rendezvous"]["value"], 2)
        self.assertEqual(
            len(got["tow_without_rendezvous"]["details"]["samples"]), 2
        )

    def test_tow_falls_back_to_the_rst_without_host_logs(self) -> None:
        self.fixture.turn(
            1,
            [
                HostShip(
                    ID=10, pNum=1, warp=3, mission=7, tow=20, xShip=100, yShip=100
                ),
                HostShip(ID=20, pNum=1, warp=0, mission=1, xShip=200, yShip=200),
                HostShip(
                    ID=30, pNum=1, warp=3, mission=7, tow=40, xShip=50, yShip=50
                ),
                HostShip(ID=40, pNum=1, warp=0, mission=1, xShip=50, yShip=50),
            ],
        )
        got = self._probes(["tow_without_rendezvous"])
        self.assertEqual(got["tow_without_rendezvous"]["value"], 1)
        self.assertEqual(got["tow_without_rendezvous"]["source"], "rst")
        self.assertEqual(
            got["tow_without_rendezvous"]["details"]["samples"][0]["ship"], 10
        )


class EmptyMatchTest(ProbeDataTest):
    def test_every_probe_survives_an_empty_directory(self) -> None:
        report = probes.probe_match(self.fixture.match)
        self.assertEqual(len(report["probes"]), len(probes.PROBES))
        for item in report["probes"]:
            self.assertEqual(set(item), {"probe", "value", "unit", "source", "details"})
            self.assertEqual(item["source"], "missing", item["probe"])
        self.assertEqual(report["errors"], [])

    def test_missing_directory(self) -> None:
        report = probes.probe_match(Path(self._tmp.name) / "nope")
        self.assertTrue(report["errors"])
        self.assertTrue(all(item["source"] == "missing" for item in report["probes"]))


def task_record(**values) -> dict:
    """A minimal ``Decision.task`` payload; override any field."""
    record = {
        "task_id": "T1-1-0001",
        "owner": "scout",
        "status": "active",
        "event": "",
    }
    record.update(values)
    return record


class TaskLifecycleProbeTest(ProbeDataTest):
    """The Decision.task probes: structured path, boundaries, legacy fallback."""

    # -- intent owner churn --------------------------------------------
    def test_owner_churn_counts_three_distinct_owners(self) -> None:
        records = []
        for ship, owners in (
            (1, ["scout", "tanker", "idle"]),
            (2, ["scout", "tanker"]),
            (3, ["scout"]),
        ):
            records += [
                decision(actor={"kind": "ship", "id": ship}, task=task_record(owner=owner))
                for owner in owners
            ]
        self.fixture.decisions(records)
        got = self._probes(["intent_owner_churn_pct"])["intent_owner_churn_pct"]
        self.assertEqual(got["value"], 33.3)
        self.assertEqual(got["details"]["owners_3plus"], 1)
        self.assertEqual(got["details"]["ships"], 3)

    def test_owner_churn_falls_back_to_summary_roles(self) -> None:
        self.fixture.decisions(
            [
                decision(actor={"kind": "ship", "id": 1}, summary="scout #1: warp 5"),
                decision(actor={"kind": "ship", "id": 1}, summary="freighter #1: load"),
                decision(actor={"kind": "ship", "id": 1}, summary="defender #1: guard"),
                decision(actor={"kind": "ship", "id": 2}, summary="scout #2: warp 5"),
                decision(actor={"kind": "ship", "id": 2}, summary="freighter #2: load"),
            ]
        )
        got = self._probes(["intent_owner_churn_pct"])["intent_owner_churn_pct"]
        self.assertEqual(got["value"], 50.0)
        self.assertIn("fallback", got["details"])

    # -- tanker/idle overlap -------------------------------------------
    def test_tanker_idle_overlap(self) -> None:
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                turn=1,
                task=task_record(owner="tanker", pair_role="giver"),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=2,
                task=task_record(owner="idle"),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=1,
                task=task_record(owner="tanker", pair_role="giver"),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=2,
                task=task_record(owner="parking"),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                turn=1,
                task=task_record(owner="tanker", pair_role="giver"),
            ),
            decision(
                actor={"kind": "ship", "id": 4},
                turn=1,
                task=task_record(owner="idle"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["tanker_idle_overlap_pct"])["tanker_idle_overlap_pct"]
        self.assertEqual(got["value"], 50.0)
        self.assertEqual(got["details"]["overlap"], 2)
        self.assertEqual(got["details"]["tanker_ships"], 3)

    def test_tanker_idle_overlap_uses_owner_and_idle_reason(self) -> None:
        # No idle owner, but an idle reason: the idle half comes from the
        # reason while the tanker half stays owner-based.
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    task=task_record(owner="tanker", pair_role="giver"),
                    reason="tanker #9: bring 40 kt fuel to dry #3",
                ),
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=2,
                    task=task_record(owner="scout"),
                    reason="idle: reserve in place (no reachable destination)",
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    turn=1,
                    task=task_record(owner="scout"),
                    reason="idle: garrison planet #4",
                ),
            ]
        )
        got = self._probes(["tanker_idle_overlap_pct"])["tanker_idle_overlap_pct"]
        self.assertEqual(got["value"], 50.0)
        self.assertEqual(got["details"]["tanker_ships"], 1)
        self.assertEqual(got["details"]["idle_ships"], 2)

    def test_tanker_idle_overlap_falls_back_to_reasons(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    reason="tanker #9: bring 40 kt fuel to dry #3",
                ),
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=2,
                    reason="idle: reserve in place (no reachable destination)",
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    turn=1,
                    reason="idle: garrison planet #4",
                ),
                # a recipient waiting for a tanker is not a tanker itself
                decision(
                    actor={"kind": "ship", "id": 3},
                    turn=1,
                    reason="dry: waiting for tanker #9",
                ),
                decision(
                    actor={"kind": "ship", "id": 3},
                    turn=2,
                    reason="idle: hold until the tanker arrives",
                ),
            ]
        )
        got = self._probes(["tanker_idle_overlap_pct"])["tanker_idle_overlap_pct"]
        self.assertEqual(got["value"], 33.3)
        self.assertIn("fallback", got["details"])

    # -- hold with fuel, no justification -------------------------------
    def test_hold_with_fuel_needs_a_deadline_or_reason(self) -> None:
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                reason="hold position: there is no profitable move this turn",
                task=task_record(fuel_budget={"on_board": 50, "load": 0, "required": 10}),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                reason="hold position: there is no profitable move this turn",
                task=task_record(
                    deadline_turn=9,
                    fuel_budget={"on_board": 50, "load": 0, "required": 10},
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                reason="dry: waiting for tanker #4",
                task=task_record(fuel_budget={"on_board": 50, "load": 0, "required": 10}),
            ),
            decision(
                actor={"kind": "ship", "id": 4},
                reason="hold position: there is no profitable move this turn",
                task=task_record(fuel_budget={"on_board": 0, "load": 0, "required": 10}),
            ),
            decision(
                actor={"kind": "ship", "id": 5},
                reason="hold position: there is no profitable move this turn",
                task=task_record(
                    status="blocked",
                    fuel_budget={"on_board": 50, "load": 0, "required": 10},
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 6},
                reason="hold position",
                task=task_record(fuel_budget={"on_board": 1, "load": 0, "required": 10}),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["hold_with_fuel_unjustified_pct"])[
            "hold_with_fuel_unjustified_pct"
        ]
        # fuelled holds: ships 1, 2, 3, 5, 6 (ship 4 has no fuel); unjustified: 1 and 6.
        self.assertEqual(got["details"]["fuelled_holds"], 5)
        self.assertEqual(got["details"]["unjustified"], 2)
        self.assertEqual(got["value"], 40.0)

    def test_hold_with_fuel_uses_the_rst_when_task_is_absent(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1, warp=0, mission=1, eleN=100)])
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    reason="hold position: there is no profitable move this turn",
                )
            ]
        )
        got = self._probes(["hold_with_fuel_unjustified_pct"])[
            "hold_with_fuel_unjustified_pct"
        ]
        self.assertEqual(got["value"], 100.0)
        self.assertEqual(got["details"]["fuel_sources"], {"rst": 1})

    def test_hold_events_follow_the_ledger_verdict(self) -> None:
        self.fixture.decisions(
            [
                # an explicit unjustified event beats a reassuring reason
                decision(
                    actor={"kind": "ship", "id": 1},
                    command={"code": 2, "name": "speed", "value": 0},
                    reason="waiting for tanker #3",
                    task=task_record(
                        event="hold_unjustified",
                        fuel_budget={"on_board": 50, "load": 0, "required": 10},
                    ),
                ),
                # a blocked event is not an unexplained hold
                decision(
                    actor={"kind": "ship", "id": 2},
                    command={"code": 2, "name": "speed", "value": 0},
                    reason="blocked: no fuel for the leg",
                    task=task_record(
                        event="blocked",
                        fuel_budget={"on_board": 50, "load": 0, "required": 10},
                    ),
                ),
            ]
        )
        got = self._probes(["hold_with_fuel_unjustified_pct"])[
            "hold_with_fuel_unjustified_pct"
        ]
        self.assertEqual(got["details"]["fuelled_holds"], 2)
        self.assertEqual(got["details"]["unjustified"], 1)
        self.assertEqual(got["value"], 50.0)

    def test_blocked_without_deadline_ignores_a_log_only_event(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    task=task_record(event="blocked", status="active"),
                )
            ]
        )
        got = self._probes(["blocked_without_deadline_count"])[
            "blocked_without_deadline_count"
        ]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["source"], "decisions")

    def test_hold_without_fuel_data_is_not_zero(self) -> None:
        self.fixture.decisions([decision(actor={"kind": "ship", "id": 1})])
        got = self._probes(["hold_with_fuel_unjustified_pct"])[
            "hold_with_fuel_unjustified_pct"
        ]
        self.assertIsNone(got["value"])
        self.assertEqual(got["details"]["fuelled_holds"], 0)

    # -- preempt to hold -------------------------------------------------
    def test_preempt_to_hold(self) -> None:
        records = [
            # speed 0, no waypoint: a real hold
            decision(
                actor={"kind": "ship", "id": 1},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted"),
            ),
            # moving: not a hold
            decision(
                actor={"kind": "ship", "id": 2},
                command={"code": 2, "name": "speed", "value": 5},
                task=task_record(event="preempted"),
            ),
            # speed 0 and blocked: still a hold
            decision(
                actor={"kind": "ship", "id": 3},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted", status="blocked"),
            ),
            # speed 0 but a waypoint is set: not a hold
            decision(
                actor={"kind": "ship", "id": 4},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted"),
            ),
            decision(
                actor={"kind": "ship", "id": 4},
                command={"code": 3, "name": "waypoint", "value": 123},
                task=task_record(event="preempted"),
            ),
            # speed 0 but loading fuel (mission 11): not a hold
            decision(
                actor={"kind": "ship", "id": 5},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted"),
            ),
            decision(
                actor={"kind": "ship", "id": 5},
                command={"code": 4, "name": "mission", "value": 11},
                task=task_record(event="preempted"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["preempt_to_hold_pct"])["preempt_to_hold_pct"]
        self.assertEqual(got["details"]["events"], 5)
        self.assertEqual(got["details"]["to_hold"], 2)
        self.assertEqual(got["value"], 40.0)

    def test_preempt_to_hold_falls_back_to_handoff_reason(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    reason="ping-pong: handing the task to the defender",
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    command={"code": 2, "name": "speed", "value": 5},
                    reason="ping-pong: handing the task to the defender",
                ),
            ]
        )
        got = self._probes(["preempt_to_hold_pct"])["preempt_to_hold_pct"]
        self.assertEqual(got["value"], 50.0)
        self.assertIn("fallback", got["details"])

    def test_task_mission_field_excludes_loading_from_preempt_hold(self) -> None:
        records = [
            # mission 11 = beam up fuel: standing still is useful work
            decision(
                actor={"kind": "ship", "id": 1},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted", mission=11, waypoint=None),
            ),
            # mission 1 with no waypoint: a real hold
            decision(
                actor={"kind": "ship", "id": 2},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(event="preempted", mission=1, waypoint=None),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["preempt_to_hold_pct"])["preempt_to_hold_pct"]
        self.assertEqual(got["value"], 50.0)

    def test_task_waypoint_none_is_authoritative(self) -> None:
        # The extended task record always has ``waypoint``: None means the
        # ledger cleared it, even when a waypoint command is still logged.
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(
                    mission=1,
                    waypoint=None,
                    fuel_budget={"on_board": 50, "load": 0, "required": 10},
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                command={"code": 3, "name": "waypoint", "value": 123},
                task=task_record(
                    mission=1,
                    waypoint=None,
                    fuel_budget={"on_board": 50, "load": 0, "required": 10},
                ),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["hold_with_fuel_unjustified_pct"])[
            "hold_with_fuel_unjustified_pct"
        ]
        self.assertEqual(got["value"], 100.0)
        self.assertEqual(got["details"]["unjustified"], 1)

    # -- rotation keeps the point ---------------------------------------
    def test_rotation_same_point_from_task_and_prior(self) -> None:
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                turn=1,
                task=task_record(waypoint=[10, 10]),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=2,
                task=task_record(event="rotated", waypoint=[10, 10]),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=1,
                task=task_record(waypoint=[10, 10]),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=2,
                task=task_record(event="rotated", waypoint=[20, 20]),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                turn=2,
                task=task_record(
                    event="rotated", prior_waypoint=[5, 5], waypoint=[5, 5]
                ),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["rotation_same_point_pct"])["rotation_same_point_pct"]
        self.assertEqual(got["details"]["checked"], 3)
        self.assertEqual(got["details"]["same_point"], 2)
        self.assertEqual(got["value"], 66.7)

    def test_rotation_same_point_falls_back_to_rst_positions(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1, warp=3, mission=1, xShip=40, yShip=50)])
        self.fixture.turn(2, [HostShip(ID=1, pNum=1, warp=0, mission=1, xShip=40, yShip=50)])
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    reason="parked 4 turns: rotate to scout planet #7",
                )
            ]
        )
        got = self._probes(["rotation_same_point_pct"])["rotation_same_point_pct"]
        self.assertEqual(got["value"], 100.0)
        self.assertEqual(got["details"]["point_sources"], {"rst": 1})

    def test_rotation_counts_no_exit_attempts_too(self) -> None:
        self.fixture.turn(
            1,
            [
                HostShip(ID=2, pNum=1, warp=0, mission=1, xShip=10, yShip=10),
                HostShip(ID=3, pNum=1, warp=3, mission=1, xShip=5, yShip=5),
            ],
        )
        self.fixture.turn(
            2,
            [
                HostShip(ID=2, pNum=1, warp=0, mission=1, xShip=20, yShip=20),
                HostShip(ID=3, pNum=1, warp=3, mission=1, xShip=5, yShip=5),
            ],
        )
        self.fixture.decisions(
            [
                # no RST evidence: the event itself says there was no exit
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    task=task_record(event="rotation_no_exit"),
                ),
                # RST evidence wins over the event: the ship did move
                decision(
                    actor={"kind": "ship", "id": 2},
                    turn=1,
                    task=task_record(event="rotation_no_exit"),
                ),
                # a plain rotation that kept the ship in place
                decision(
                    actor={"kind": "ship", "id": 3},
                    turn=1,
                    task=task_record(event="rotated"),
                ),
            ]
        )
        got = self._probes(["rotation_same_point_pct"])["rotation_same_point_pct"]
        # The spec metric counts only rotated; no_exit is informational.
        self.assertEqual(got["details"]["attempts"], 1)
        self.assertEqual(got["details"]["checked"], 1)
        self.assertEqual(got["details"]["same_point"], 1)
        self.assertEqual(got["details"]["point_sources"], {"rst": 1})
        self.assertEqual(got["details"]["rotation_no_exit"]["attempts"], 2)
        self.assertEqual(got["details"]["rotation_no_exit"]["same_point"], 1)
        self.assertEqual(
            got["details"]["rotation_no_exit"]["point_sources"],
            {"event": 1, "rst": 1},
        )
        self.assertEqual(got["details"]["all_attempts"]["same_point"], 2)
        self.assertEqual(got["value"], 100.0)

    def test_rotation_without_rotated_attempts_is_missing(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    task=task_record(event="rotation_no_exit"),
                )
            ]
        )
        got = self._probes(["rotation_same_point_pct"])["rotation_same_point_pct"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")
        self.assertEqual(got["details"]["attempts"], 0)
        self.assertEqual(got["details"]["rotation_no_exit"]["attempts"], 1)

    # -- task_id reuse ---------------------------------------------------
    def test_task_id_reuse(self) -> None:
        records = [
            decision(actor={"kind": "ship", "id": 1}, turn=1, task=task_record(task_id="A")),
            decision(actor={"kind": "ship", "id": 1}, turn=2, task=task_record(task_id="B")),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=3,
                task=task_record(task_id="C", prior_task_id="B"),
            ),
            decision(actor={"kind": "ship", "id": 2}, turn=1, task=task_record(task_id="D")),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=2,
                task=task_record(task_id="E", prior_task_id="D"),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=3,
                task=task_record(task_id="D", prior_task_id="E"),
            ),
            decision(actor={"kind": "ship", "id": 3}, turn=1, task=task_record(task_id="F")),
            decision(actor={"kind": "ship", "id": 3}, turn=2, task=task_record(task_id="F")),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 2)
        problems = [item["problems"] for item in got["details"]["samples"]]
        self.assertIn(["no prior_task_id"], problems)
        self.assertIn(["reused task_id"], problems)

    def test_task_id_reuse_ignores_reset_release_and_economy(self) -> None:
        records = []
        # A ledger reset: three ships get fresh, lower-sequence ids at once.
        for ship_id in (1, 2, 3):
            records += [
                decision(
                    actor={"kind": "ship", "id": ship_id},
                    turn=1,
                    task=task_record(task_id=f"T1-{ship_id}-0010"),
                ),
                decision(
                    actor={"kind": "ship", "id": ship_id},
                    turn=2,
                    task=task_record(task_id=f"T2-{ship_id}-0001"),
                ),
            ]
        # A new segment after the old one was released.
        records += [
            decision(
                actor={"kind": "ship", "id": 4},
                turn=5,
                task=task_record(task_id="T5-4-0010", status="released"),
            ),
            decision(
                actor={"kind": "ship", "id": 4},
                turn=6,
                task=task_record(task_id="T6-4-0011"),
            ),
            # Economy takes the ship: its new segment is not a reuse.
            decision(
                actor={"kind": "ship", "id": 5},
                turn=7,
                task=task_record(task_id="T7-5-0010", owner="combat"),
            ),
            decision(
                actor={"kind": "ship", "id": 5},
                turn=8,
                task=task_record(task_id="T8-5-0011", owner="economy"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 0)
        self.assertGreater(got["details"]["reset_race_turns"], 0)

    def test_task_id_reuse_detects_event_and_other_ship(self) -> None:
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                turn=1,
                task=task_record(task_id="T1-1-0005", owner="scout"),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=2,
                task=task_record(
                    task_id="T1-1-0005", owner="combat", event="task_id_reuse"
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=1,
                task=task_record(task_id="T1-2-0001", owner="scout"),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                turn=1,
                task=task_record(task_id="T1-3-0002", owner="scout"),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                turn=2,
                task=task_record(task_id="T1-2-0001", owner="scout"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 2)
        problems = {
            problem for item in got["details"]["samples"] for problem in item["problems"]
        }
        self.assertIn("ledger task_id_reuse event", problems)
        self.assertIn("task_id used by another ship", problems)

    def test_task_id_reuse_after_an_unobserved_gap_is_not_a_violation(self) -> None:
        records = [
            # consecutive turns, fresh id, no prior: a real continuity break
            decision(
                actor={"kind": "ship", "id": 1},
                turn=1,
                task=task_record(task_id="T1-1-0010"),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=2,
                task=task_record(task_id="T2-1-0011"),
            ),
            # one unlogged turn in between: a segment could have lived unseen
            decision(
                actor={"kind": "ship", "id": 2},
                turn=1,
                task=task_record(task_id="T1-2-0010"),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=3,
                task=task_record(task_id="T3-2-0011"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["samples"][0]["ship"], 1)

    def test_task_id_reuse_accepts_an_unobserved_gap_and_rejects_a_bad_prior(self) -> None:
        records = [
            # prior points at a segment between the two observed ones
            decision(
                actor={"kind": "ship", "id": 1},
                turn=1,
                task=task_record(task_id="T1-1-0010"),
            ),
            decision(
                actor={"kind": "ship", "id": 1},
                turn=3,
                task=task_record(task_id="T3-1-0030", prior_task_id="T2-1-0020"),
            ),
            # prior points at another ship
            decision(
                actor={"kind": "ship", "id": 2},
                turn=1,
                task=task_record(task_id="T1-2-0010"),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                turn=3,
                task=task_record(task_id="T3-2-0030", prior_task_id="T2-9-0020"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(
            got["details"]["samples"][0]["problems"], ["prior_task_id mismatch"]
        )

    def test_task_id_reuse_is_zero_but_missing_in_an_old_log(self) -> None:
        self.fixture.decisions([decision(actor={"kind": "ship", "id": 1})])
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["source"], "missing")
        self.assertFalse(got["details"]["observed"])

    def test_task_id_reuse_incident_is_counted_once(self) -> None:
        # One tow chain stays visible for several turns: one incident, not
        # one violation per turn.
        records = [
            decision(
                actor={"kind": "ship", "id": 208},
                turn=48,
                task=task_record(
                    task_id="T48-208-0623",
                    prior_task_id="T48-208-0609",
                    event="task_id_reuse",
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 208},
                turn=49,
                task=task_record(
                    task_id="T49-208-0635",
                    prior_task_id="T48-208-0623",
                    event="task_id_reuse",
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 208},
                turn=50,
                task=task_record(
                    task_id="T49-208-0635",
                    prior_task_id="T48-208-0623",
                    event="task_id_reuse",
                ),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["task_id_reuse_violations"])["task_id_reuse_violations"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["raw_flags"], 2)
        self.assertEqual(got["details"]["samples"][0]["ship"], 208)
        self.assertEqual(
            got["details"]["samples"][0]["task_ids"], ["T49-208-0635"]
        )
        self.assertEqual(
            got["details"]["samples"][0]["prior_task_ids"], ["T48-208-0623"]
        )

    # -- tanker pair split ----------------------------------------------
    def test_tanker_pair_split(self) -> None:
        records = [
            # one side only
            decision(actor={"kind": "ship", "id": 1}, task=task_record(pair_id="P1")),
            # complete tanker pair
            decision(
                actor={"kind": "ship", "id": 2},
                task=task_record(pair_id="P2", pair_role="giver"),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                task=task_record(pair_id="P2", pair_role="receiver"),
            ),
            # giver without receiver
            decision(
                actor={"kind": "ship", "id": 4},
                task=task_record(pair_id="P3", pair_role="giver"),
            ),
            # explicit split event
            decision(
                actor={"kind": "ship", "id": 5},
                task=task_record(pair_id="P4", pair_role="giver", event="pair_split"),
            ),
            # proper cancellation of a lonely pair is not a split
            decision(
                actor={"kind": "ship", "id": 6},
                task=task_record(pair_id="P5", event="pair_cancelled"),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 3)
        self.assertEqual(got["details"]["pairs"], 5)

    def test_tanker_pair_split_grace_is_config_not_pending(self) -> None:
        records = [
            # a tow pair is a different mechanism, even with a split event
            decision(
                actor={"kind": "ship", "id": 1},
                task=task_record(pair_id="P0-1-2", pair_role="tug", event="pair_split"),
            ),
            # split event, but a later 0x0B delivery means the pair worked on
            decision(
                actor={"kind": "ship", "id": 3},
                task=task_record(pair_id="P1", event="pair_split"),
            ),
            decision(actor={"kind": "ship", "id": 4}, task=task_record(pair_id="P1")),
            # split followed by a proper cancellation
            decision(
                actor={"kind": "ship", "id": 5},
                task=task_record(pair_id="P2", event="pair_split"),
            ),
            decision(
                actor={"kind": "ship", "id": 5},
                task=task_record(pair_id="P2", event="pair_cancelled"),
            ),
            # pair_grace is the configured grace length, not a pending marker:
            # the split still counts.
            decision(
                actor={"kind": "ship", "id": 6},
                task=task_record(
                    pair_id="P3", event="pair_split", pair_grace=2
                ),
            ),
            # real pending state is excluded
            decision(
                actor={"kind": "ship", "id": 9},
                task=task_record(
                    pair_id="P5", event="pair_split", pending_split=True
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 10},
                task=task_record(pair_id="P6", event="pair_split", pair_strikes=2),
            ),
            # a real split: event, both sides, no later fuel order
            decision(
                actor={"kind": "ship", "id": 7},
                task=task_record(pair_id="P4", event="pair_split"),
            ),
            decision(actor={"kind": "ship", "id": 8}, task=task_record(pair_id="P4")),
        ]
        self.fixture.turn(
            6, [HostShip(ID=3, pNum=1, warp=3, mission=11, eleN=10)]
        )
        self.fixture.trn(6, [TrnCommand.words(0x0B, 3, 0)])
        self.fixture.decisions(records)
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 2)
        self.assertEqual(got["details"]["tow_pairs_excluded"], 1)
        self.assertEqual(got["details"]["continued_after_split"], 1)
        self.assertEqual(got["details"]["cancelled"], 1)
        self.assertEqual(got["details"]["pending_split"], 2)
        self.assertEqual(got["details"]["pair_grace_config"], 2)
        self.assertEqual(
            [item["pair_id"] for item in got["details"]["split"]], ["P3", "P4"]
        )

    def test_tanker_pair_split_uses_fuel_give_and_target(self) -> None:
        records = [
            # complete pair: both halves point at each other
            decision(
                actor={"kind": "ship", "id": 1},
                task=task_record(
                    pair_id="P1", pair_role="giver", fuel_give=1, fuel_target=2
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                task=task_record(
                    pair_id="P1", pair_role="receiver", fuel_give=2, fuel_target=1
                ),
            ),
            # the target never appears: one half is lost
            decision(
                actor={"kind": "ship", "id": 3},
                task=task_record(
                    pair_id="P2", pair_role="giver", fuel_give=3, fuel_target=4
                ),
            ),
            # the target is active in another pair
            decision(
                actor={"kind": "ship", "id": 5},
                task=task_record(
                    pair_id="P3", pair_role="giver", fuel_give=5, fuel_target=6
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 6},
                task=task_record(
                    pair_id="P4", pair_role="giver", fuel_give=6, fuel_target=7
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 7},
                task=task_record(
                    pair_id="P4", pair_role="receiver", fuel_give=7, fuel_target=6
                ),
            ),
            # a cancelled pair with a missing half is not a split
            decision(
                actor={"kind": "ship", "id": 8},
                task=task_record(
                    pair_id="P5", event="pair_cancelled", fuel_give=8
                ),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 2)
        reasons = {reason for item in got["details"]["split"] for reason in item["reasons"]}
        self.assertIn("fuel target never appears", reasons)
        self.assertIn("fuel target in another pair", reasons)

    def test_tanker_pair_split_does_not_trust_the_turn_summary_alone(self) -> None:
        # The turn summary repeats a pending split every turn, so it is not a
        # pair count; a task log without pair fields is unmeasurable.
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    task=task_record(),
                ),
                decision(
                    actor={"kind": "empire", "id": 1},
                    task={"violations": {"pair_split": 2}},
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")
        self.assertEqual(got["details"]["turn_summary_pair_split"], 2)

    def test_pair_pending_split_is_not_counted(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    task=task_record(
                        pair_id="P1-2",
                        pair_role="giver",
                        pair_strikes=2,
                        pending_split=True,
                        event="pair_split",
                    ),
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    task=task_record(pair_id="P1-2", pair_role="receiver"),
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["pending_split"], 1)

    def test_pair_delivered_is_not_a_split(self) -> None:
        self.fixture.turn(
            5,
            [
                HostShip(ID=1, pNum=1, warp=3, mission=11, eleN=10),
                HostShip(ID=2, pNum=1, warp=0, mission=1, eleN=0),
            ],
        )
        self.fixture.trn(
            5,
            [TrnCommand.words(0x0B, 1, 0), TrnCommand.words(0x0B, 2, 10)],
        )
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    turn=1,
                    task=task_record(pair_id="P1-2", pair_role="giver", event="pair_split"),
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    turn=1,
                    task=task_record(pair_id="P1-2", pair_role="receiver"),
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["delivered"], 1)

    def test_pair_last_pair_event_cancelled_or_restored(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    task=task_record(
                        pair_id="P1-2",
                        event="pair_split",
                        last_pair_event="pair_cancelled",
                    ),
                ),
                decision(
                    actor={"kind": "ship", "id": 3},
                    task=task_record(
                        pair_id="P3-4",
                        event="pair_split",
                        last_pair_event="pair_restored",
                    ),
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["cancelled"], 2)

    def test_pair_delivery_is_excluded_wherever_the_split_is(self) -> None:
        # Only the receiver half is logged, but pair_id names both sides and
        # the 0x0B order shows the 37 kt transfer.
        self.fixture.turn(
            50,
            [
                HostShip(ID=251, pNum=1, warp=0, mission=1, eleN=37),
                HostShip(ID=261, pNum=1, warp=0, mission=11, eleN=0),
            ],
        )
        self.fixture.trn(
            50,
            [TrnCommand.words(0x0B, 251, 0), TrnCommand.words(0x0B, 261, 37)],
        )
        for split_turn in (45, 50, 55):
            with self.subTest(split_turn=split_turn):
                self.fixture.decisions(
                    [
                        decision(
                            actor={"kind": "ship", "id": 261},
                            turn=split_turn,
                            task=task_record(pair_id="P251-261", event="pair_split"),
                        )
                    ]
                )
                got = self._probes(["tanker_pair_split_count"])[
                    "tanker_pair_split_count"
                ]
                self.assertEqual(got["value"], 0)
                self.assertEqual(got["details"]["delivered"], 1)

    def test_tanker_pair_split_without_pair_data_is_missing(self) -> None:
        self.fixture.decisions(
            [decision(actor={"kind": "ship", "id": 1}, task=task_record())]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    def test_tanker_pair_split_falls_back_to_trn_targets(self) -> None:
        self.fixture.turn(1, [HostShip(ID=5, pNum=1, warp=0, mission=1, eleN=10)])
        self.fixture.trn(
            1,
            [
                TrnCommand.words(0x0B, 5, 10),
                TrnCommand.words(0x0B, 6, 10),
            ],
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["source"], "trn")

    # -- fuel budget -----------------------------------------------------
    def test_fuel_budget_short_only_for_moving_tasks(self) -> None:
        records = [
            decision(
                actor={"kind": "ship", "id": 1},
                command={"code": 2, "name": "speed", "value": 5},
                task=task_record(
                    fuel_budget={"on_board": 40, "load": 30, "required": 100}
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 2},
                command={"code": 2, "name": "speed", "value": 7},
                task=task_record(
                    fuel_budget={"on_board": 70, "load": 30, "required": 100}
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 3},
                command={"code": 2, "name": "speed", "value": 0},
                task=task_record(
                    fuel_budget={"on_board": 1, "load": 0, "required": 100}
                ),
            ),
            decision(
                actor={"kind": "ship", "id": 4},
                command={"code": 2, "name": "speed", "value": 5},
                task=task_record(),
            ),
        ]
        self.fixture.decisions(records)
        got = self._probes(["fuel_budget_short_pct"])["fuel_budget_short_pct"]
        self.assertEqual(got["details"]["checked"], 2)
        self.assertEqual(got["details"]["short"], 1)
        self.assertEqual(got["value"], 50.0)
        self.assertEqual(got["details"]["without_budget"], 1)

    def test_fuel_budget_without_task_is_missing(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    command={"code": 2, "name": "speed", "value": 5},
                )
            ]
        )
        got = self._probes(["fuel_budget_short_pct"])["fuel_budget_short_pct"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- blocked without deadline ---------------------------------------
    def test_blocked_without_deadline(self) -> None:
        records = [
            decision(actor={"kind": "ship", "id": 1}, task=task_record(status="blocked")),
            decision(
                actor={"kind": "ship", "id": 2},
                task=task_record(status="blocked", deadline_turn=7),
            ),
            decision(actor={"kind": "ship", "id": 3}, task=task_record(status="active")),
        ]
        self.fixture.decisions(records)
        got = self._probes(["blocked_without_deadline_count"])[
            "blocked_without_deadline_count"
        ]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["with_deadline"], 1)

    def test_blocked_without_deadline_is_zero_with_task_metadata(self) -> None:
        self.fixture.decisions(
            [decision(actor={"kind": "ship", "id": 1}, task=task_record())]
        )
        got = self._probes(["blocked_without_deadline_count"])[
            "blocked_without_deadline_count"
        ]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["source"], "decisions")

    def test_blocked_without_deadline_falls_back_to_reason(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    reason="blocked: no fuel for the leg",
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    reason="blocked: no fuel; deadline turn 8",
                ),
            ]
        )
        got = self._probes(["blocked_without_deadline_count"])[
            "blocked_without_deadline_count"
        ]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["fallback"], "reason wording (old log)")

    def test_blocked_without_deadline_is_missing_in_an_old_log(self) -> None:
        self.fixture.decisions(
            [decision(actor={"kind": "ship", "id": 1}, reason="explore sector 3")]
        )
        got = self._probes(["blocked_without_deadline_count"])[
            "blocked_without_deadline_count"
        ]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    def test_pair_id_formats_and_tow_exclusion(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    task=task_record(pair_id="P12-34", event="pair_split"),
                ),
                decision(
                    actor={"kind": "ship", "id": 12},
                    task=task_record(pair_id="P12-34"),
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    task=task_record(pair_id="P0-10-392", event="pair_split"),
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["tow_pairs_excluded"], 1)
        self.assertEqual(got["details"]["split"][0]["pair_id"], "P12-34")

    def test_tow_fields_and_keys_do_not_create_pairs(self) -> None:
        # ``tow_id`` is written into every production record (0 included):
        # it must not synthesize a ``tow:<ship>-0`` pair and inflate splits.
        self.fixture.decisions(
            [
                decision(actor={"kind": "ship", "id": 1}, task=task_record(tow_id=0)),
                decision(actor={"kind": "ship", "id": 2}, task=task_record(tow_id=7)),
                decision(
                    actor={"kind": "ship", "id": 3},
                    task=task_record(pair_id="tow:3-0", event="pair_split"),
                ),
                decision(
                    actor={"kind": "ship", "id": 4},
                    task=task_record(pair_id="P10-20", event="pair_split"),
                ),
                decision(
                    actor={"kind": "ship", "id": 10},
                    task=task_record(pair_id="P10-20"),
                ),
            ]
        )
        got = self._probes(["tanker_pair_split_count"])["tanker_pair_split_count"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["pairs"], 1)
        self.assertEqual(got["details"]["tow_pairs_excluded"], 1)
        self.assertEqual(got["details"]["split"][0]["pair_id"], "P10-20")

    def test_non_dict_task_is_ignored(self) -> None:
        # pattern_probes reads raw JSONL: a malformed task must not crash it.
        self.fixture.decisions(
            [
                decision(actor={"kind": "ship", "id": 1}, task=["not", "a", "dict"]),
                decision(actor={"kind": "ship", "id": 1}, task="also not a dict"),
            ]
        )
        got = self._probes(
            [
                "task_id_reuse_violations",
                "tanker_pair_split_count",
                "rotation_same_point_pct",
                "fuel_budget_short_pct",
            ]
        )
        self.assertEqual(got["task_id_reuse_violations"]["value"], 0)
        self.assertEqual(got["task_id_reuse_violations"]["source"], "missing")
        self.assertIsNone(got["tanker_pair_split_count"]["value"])
        self.assertIsNone(got["rotation_same_point_pct"]["value"])
        self.assertIsNone(got["fuel_budget_short_pct"]["value"])

    # -- missing data ----------------------------------------------------
    def test_new_probes_survive_an_empty_log(self) -> None:
        names = [
            "intent_owner_churn_pct",
            "tanker_idle_overlap_pct",
            "hold_with_fuel_unjustified_pct",
            "preempt_to_hold_pct",
            "rotation_same_point_pct",
            "task_id_reuse_violations",
            "tanker_pair_split_count",
            "fuel_budget_short_pct",
            "blocked_without_deadline_count",
        ]
        got = self._probes(names)
        for name in names:
            self.assertIn(name, got)
            self.assertIn("source", got[name])


class PlaybookProbeTest(ProbeDataTest):
    """The ten planned playbook probes: value, boundary and n/a."""

    # -- planet_factories_avg -------------------------------------------
    def test_planet_factories_avg_only_counts_own_planets(self) -> None:
        self.fixture.turn(
            1,
            [],
            planets=[
                HostPlanet(Id=1, pNum=1, factories=10),
                HostPlanet(Id=2, pNum=1, factories=20),
                HostPlanet(Id=3, pNum=2, factories=99),
            ],
        )
        got = self._probes(["planet_factories_avg"])["planet_factories_avg"]
        self.assertEqual(got["value"], 15.0)
        self.assertEqual(got["details"]["planets"], 2)
        self.assertEqual(got["details"]["max"]["planet"], 2)

    def test_planet_factories_avg_without_planets_is_missing(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1)])
        got = self._probes(["planet_factories_avg"])["planet_factories_avg"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- tax_happiness_margin -------------------------------------------
    def test_tax_happiness_margin_reports_the_worst_planet(self) -> None:
        self.fixture.turn(
            1,
            [],
            planets=[
                HostPlanet(Id=1, pNum=1, eleC=1000, happinessC=80, taxC=10),
                HostPlanet(Id=2, pNum=1, eleC=1000, happinessC=25, taxC=20),
                HostPlanet(Id=3, pNum=1, eleC=0, happinessC=0),
            ],
        )
        got = self._probes(["tax_happiness_margin"])["tax_happiness_margin"]
        self.assertEqual(got["value"], -5)
        self.assertEqual(got["details"]["worst"]["planet"], 2)
        self.assertEqual(got["details"]["populated_planets"], 2)
        self.assertEqual(got["details"]["below_tax_cutoff"], 1)
        self.assertEqual(got["details"]["below_growth_threshold"], 1)

    def test_tax_happiness_margin_counts_natives(self) -> None:
        self.fixture.turn(
            1,
            [],
            planets=[
                HostPlanet(Id=1, pNum=1, native=100, happinessN=60, taxN=5)
            ],
        )
        got = self._probes(["tax_happiness_margin"])["tax_happiness_margin"]
        self.assertEqual(got["value"], 30)
        self.assertEqual(got["details"]["worst"]["kind"], "natives")

    def test_tax_happiness_margin_without_population_is_missing(self) -> None:
        self.fixture.turn(1, [], planets=[HostPlanet(Id=1, pNum=1)])
        got = self._probes(["tax_happiness_margin"])["tax_happiness_margin"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- dp_breakpoint_waste --------------------------------------------
    def test_dp_breakpoint_waste(self) -> None:
        self.fixture.turn(
            1,
            [],
            planets=[
                HostPlanet(Id=1, pNum=1, SDI=2),  # breakpoints 1, 3 ...: 2 wastes 1
                HostPlanet(Id=2, pNum=1, SDI=3),  # exactly on a breakpoint
                HostPlanet(Id=3, pNum=1, SDI=0),
            ],
        )
        got = self._probes(["dp_breakpoint_waste"])["dp_breakpoint_waste"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["max_waste"], 1)
        self.assertEqual(got["details"]["top"][0]["planet"], 1)
        self.assertEqual(got["details"]["top"][0]["last_breakpoint"], 1)

    def test_dp_over_the_population_cap_is_reported(self) -> None:
        self.fixture.turn(
            1, [], planets=[HostPlanet(Id=1, pNum=1, eleC=10, SDI=20)]
        )
        got = self._probes(["dp_breakpoint_waste"])["dp_breakpoint_waste"]
        self.assertEqual(got["details"]["over_cap"], 10)
        self.assertEqual(got["details"]["top"][0]["population_cap"], 10)

    def test_dp_breakpoint_waste_without_rst_is_missing(self) -> None:
        got = self._probes(["dp_breakpoint_waste"])["dp_breakpoint_waste"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- minefield_coverage_pct -----------------------------------------
    def test_minefield_coverage_needs_minefield_data(self) -> None:
        self.fixture.turn(
            1,
            [HostShip(ID=1, pNum=1, tube=2, torp=5, mission=3)],
            planets=[HostPlanet(Id=1, pNum=1, eleC=100)],
        )
        got = self._probes(["minefield_coverage_pct"])["minefield_coverage_pct"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")
        self.assertEqual(got["details"]["minelayer_ships"], 1)
        self.assertEqual(got["details"]["key_planets"], 1)
        self.assertIn("minefields", got["details"]["reason"])

    # -- terraform_climate_avg ------------------------------------------
    def test_terraform_climate_avg(self) -> None:
        self.fixture.turn(
            1,
            [],
            planets=[
                HostPlanet(Id=1, pNum=1, climate=50),
                HostPlanet(Id=2, pNum=1, climate=30),
            ],
        )
        got = self._probes(["terraform_climate_avg"])["terraform_climate_avg"]
        self.assertEqual(got["value"], 10.0)
        self.assertEqual(got["details"]["target"], 50)
        self.assertEqual(got["details"]["worst"]["planet"], 2)

    def test_terraform_climate_without_planets_is_missing(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1)])
        got = self._probes(["terraform_climate_avg"])["terraform_climate_avg"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- ship_limit_refit_queue -----------------------------------------
    def test_ship_limit_refit_queue_from_dock_and_decisions(self) -> None:
        self.fixture.turn(
            1,
            [
                HostShip(ID=5, pNum=1),
                HostShip(ID=6, pNum=1, mission=9),
            ],
            planets=[HostPlanet(Id=1, pNum=1, bStarbase=1)],
            bases=[HostBase(ID=1, pNum=1, workonshipID=5, workonshipAction=1)],
        )
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 7},
                    reason="super refit: upgrade the torpedoes at the base",
                )
            ]
        )
        got = self._probes(["ship_limit_refit_queue"])["ship_limit_refit_queue"]
        self.assertEqual(got["value"], 2)
        self.assertEqual(got["details"]["docked_fix"], 1)
        self.assertEqual(got["details"]["refit_decisions"], 1)
        self.assertEqual(got["details"]["special_mission_candidates"], 1)
        self.assertEqual(got["details"]["ship_limit"], {"1": 500})

    def test_ship_limit_refit_queue_without_data_is_missing(self) -> None:
        got = self._probes(["ship_limit_refit_queue"])["ship_limit_refit_queue"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- fuel_margin_violations -----------------------------------------
    def test_fuel_margin_violations_from_budget(self) -> None:
        self.fixture.decisions(
            [
                decision(
                    actor={"kind": "ship", "id": 1},
                    command={"code": 2, "name": "speed", "value": 5},
                    task=task_record(
                        fuel_budget={"on_board": 40, "load": 10, "required": 100}
                    ),
                ),
                decision(
                    actor={"kind": "ship", "id": 2},
                    command={"code": 2, "name": "speed", "value": 5},
                    task=task_record(
                        fuel_budget={"on_board": 70, "load": 30, "required": 100}
                    ),
                ),
                decision(
                    actor={"kind": "ship", "id": 3},
                    command={"code": 2, "name": "speed", "value": 0},
                    task=task_record(
                        fuel_budget={"on_board": 1, "load": 0, "required": 100}
                    ),
                ),
            ]
        )
        got = self._probes(["fuel_margin_violations"])["fuel_margin_violations"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["details"]["checked"], 2)
        self.assertEqual(got["details"]["min_margin"], -50)

    def test_fuel_margin_falls_back_to_a_moving_dry_ship(self) -> None:
        self.fixture.turn(
            1,
            [
                HostShip(ID=1, pNum=1, warp=5, eleN=0),
                HostShip(ID=2, pNum=1, warp=0, eleN=0),
            ],
        )
        got = self._probes(["fuel_margin_violations"])["fuel_margin_violations"]
        self.assertEqual(got["value"], 1)
        self.assertEqual(got["source"], "rst")
        self.assertIn("fallback", got["details"])

    # -- loki_escort_pct ------------------------------------------------
    def test_loki_escort_needs_planet_coordinates(self) -> None:
        self.fixture.turn(
            1,
            [HostShip(ID=1, pNum=1, hull=7, eleN=20)],
            planets=[HostPlanet(Id=1, pNum=1, eleC=100)],
        )
        got = self._probes(["loki_escort_pct"])["loki_escort_pct"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")
        self.assertEqual(got["details"]["loki_hulls"], 1)
        self.assertEqual(got["details"]["operational"], 1)
        self.assertEqual(got["details"]["key_planets"], 1)

    # -- base_idle_turns ------------------------------------------------
    def test_base_idle_turns_counts_the_longest_run(self) -> None:
        for turn in (1, 2, 3):
            self.fixture.turn(
                turn, [], bases=[HostBase(ID=1, pNum=1)]
            )
        self.fixture.turn(4, [], bases=[HostBase(ID=1, pNum=1, makeshipH=1)])
        got = self._probes(["base_idle_turns"])["base_idle_turns"]
        # Turns 1-2 idle; the turn-3 build only shows in the turn-4 RST.
        self.assertEqual(got["value"], 2)
        self.assertEqual(got["details"]["max_streak"], 2)
        self.assertEqual(got["details"]["top"][0]["first_turn"], 1)

    def test_base_decision_clears_idle(self) -> None:
        for turn in (1, 2):
            self.fixture.turn(turn, [], bases=[HostBase(ID=1, pNum=1)])
        self.fixture.decisions(
            [
                decision(
                    turn=1,
                    actor={"kind": "base", "id": 1},
                    command={"code": 0x17, "name": "factories", "value": 3},
                )
            ]
        )
        got = self._probes(["base_idle_turns"])["base_idle_turns"]
        self.assertEqual(got["value"], 1)

    def test_base_idle_without_bases_is_missing(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1)])
        got = self._probes(["base_idle_turns"])["base_idle_turns"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")

    # -- colony_kit_shortfall -------------------------------------------
    def test_colony_kit_shortfall(self) -> None:
        self.fixture.turn(5, [], planets=[HostPlanet(Id=10, pNum=0)])
        self.fixture.trn(
            5,
            [
                TrnCommand.words(0x08, 1, 0, 0, 0, 0, 20, 10, 10),
                TrnCommand.long(0x1F, 10, 60),
            ],
        )
        got = self._probes(["colony_kit_shortfall"])["colony_kit_shortfall"]
        self.assertEqual(got["value"], 10)
        self.assertEqual(got["details"]["deliveries"], 1)
        self.assertEqual(got["details"]["worst"]["money"], 60)
        self.assertEqual(got["details"]["worst"]["supplies_short"], 10)

    def test_colony_kit_complete_is_zero(self) -> None:
        self.fixture.turn(5, [], planets=[HostPlanet(Id=10, pNum=0)])
        self.fixture.trn(
            5,
            [
                TrnCommand.words(0x08, 1, 0, 0, 0, 0, 20, 20, 10),
                TrnCommand.long(0x1F, 10, 60),
            ],
        )
        got = self._probes(["colony_kit_shortfall"])["colony_kit_shortfall"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["short"], 0)

    def test_colony_kit_money_without_a_credit_order_is_unobserved(self) -> None:
        self.fixture.turn(5, [], planets=[HostPlanet(Id=10, pNum=0)])
        self.fixture.trn(
            5, [TrnCommand.words(0x08, 1, 0, 0, 0, 0, 20, 20, 10)]
        )
        got = self._probes(["colony_kit_shortfall"])["colony_kit_shortfall"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["money_unobserved"], 1)

    def test_colony_kit_ignores_an_existing_colony(self) -> None:
        self.fixture.turn(
            5, [], planets=[HostPlanet(Id=10, pNum=1, eleC=500)]
        )
        self.fixture.trn(
            5, [TrnCommand.words(0x08, 1, 0, 0, 0, 0, 5, 5, 10)]
        )
        got = self._probes(["colony_kit_shortfall"])["colony_kit_shortfall"]
        self.assertEqual(got["value"], 0)
        self.assertEqual(got["details"]["deliveries"], 0)

    def test_colony_kit_without_trn_is_missing(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1)])
        got = self._probes(["colony_kit_shortfall"])["colony_kit_shortfall"]
        self.assertIsNone(got["value"])
        self.assertEqual(got["source"], "missing")


class PlaybookSpecTest(unittest.TestCase):
    """Every planned probe is registered with a complete, stable spec."""

    NEW = {
        "colony_kit_shortfall",
        "tax_happiness_margin",
        "dp_breakpoint_waste",
        "minefield_coverage_pct",
        "terraform_climate_avg",
        "ship_limit_refit_queue",
        "fuel_margin_violations",
        "loki_escort_pct",
        "base_idle_turns",
        "planet_factories_avg",
    }

    def test_new_probes_are_registered_with_specs(self) -> None:
        for name in self.NEW:
            with self.subTest(probe=name):
                self.assertIn(name, probes.PROBES)
                spec = probes.PROBE_SPECS[name]
                self.assertEqual(spec.probe, name)
                self.assertTrue(spec.unit)
                self.assertTrue(spec.source)
                self.assertTrue(spec.description)

    def test_report_is_json_serialisable(self) -> None:
        data = probes.ProbeData()
        report = probes.probe_match("unused", sorted(self.NEW), data=data)
        json.dumps(report)
        self.assertEqual(
            [item["probe"] for item in report["probes"]], sorted(self.NEW)
        )
        self.assertTrue(all(item["source"] == "missing" for item in report["probes"]))


class PatternRegistryTest(unittest.TestCase):
    """patterns.json must point at real probes and real statuses."""

    REQUIRED = {
        "fuel-dead-end",
        "tanker-pair-terminal",
        "rotation-no-exit",
        "pingpong-handoff-hold",
        "intent-churn",
        "credit-hoard",
        "freighter-combat-role",
        "role-cooldown-hold",
        "weak-heuristic-justification",
        "first-wave-empty-cargo",
        "support-hull-idle",
        "base-defence-sink",
        "idle-hold-no-reason",
        "hiss-zero-yield",
        "tow-without-rendezvous",
    }

    NEW_PROBES = {
        "intent_owner_churn_pct",
        "tanker_idle_overlap_pct",
        "hold_with_fuel_unjustified_pct",
        "preempt_to_hold_pct",
        "rotation_same_point_pct",
        "task_id_reuse_violations",
        "tanker_pair_split_count",
        "fuel_budget_short_pct",
        "blocked_without_deadline_count",
    }

    def test_registry_is_consistent(self) -> None:
        path = (
            Path(__file__).resolve().parents[1]
            / "arena"
            / "analysis"
            / "patterns.json"
        )
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = [item["id"] for item in data["patterns"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(self.REQUIRED - set(ids), set())
        statuses = set(data["status_values"])
        aliases: list[str] = []
        for item in data["patterns"]:
            self.assertIn(item["status"], statuses)
            self.assertTrue(item["root_mechanism"])
            for probe in item["probes"]:
                self.assertIn(probe, probes.PROBES, item["id"])
            for threshold in item["threshold"]:
                self.assertIn(threshold["probe"], probes.PROBES, item["id"])
            aliases.extend(item["aliases"])
        self.assertEqual(len(aliases), len(set(aliases)))

    def test_new_probes_are_attached_to_a_pattern(self) -> None:
        path = (
            Path(__file__).resolve().parents[1]
            / "arena"
            / "analysis"
            / "patterns.json"
        )
        data = json.loads(path.read_text(encoding="utf-8"))
        used = {
            probe for item in data["patterns"] for probe in item["probes"]
        }
        self.assertEqual(self.NEW_PROBES - used, set())
        intent = next(item for item in data["patterns"] if item["id"] == "intent-churn")
        self.assertEqual(intent["status"], "open")
        self.assertIsNone(intent["first_seen"])
        self.assertIsNone(intent["last_verified"])
        for threshold in intent["threshold"]:
            self.assertIn(threshold["probe"], intent["probes"])


class CliTest(ProbeDataTest):
    def test_json_output_has_the_stable_schema(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1, warp=0, mission=1, eleN=0)])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = probes.main([str(self.fixture.match), "--json"])
        self.assertEqual(code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["format"], 1)
        self.assertEqual(
            [item["probe"] for item in report["probes"]], list(probes.PROBES)
        )
        for item in report["probes"]:
            self.assertEqual(set(item), {"probe", "value", "unit", "source", "details"})

    def test_out_writes_json_and_list_prints_registry(self) -> None:
        self.fixture.turn(1, [HostShip(ID=1, pNum=1, warp=0, mission=1, eleN=0)])
        target = Path(self._tmp.name) / "report.json"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            probes.main([str(self.fixture.match), "--out", str(target)])
        self.assertTrue(target.exists())
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["format"], 1)
        listing = io.StringIO()
        with contextlib.redirect_stdout(listing):
            probes.main(["--list"])
        self.assertIn("dry_fleet_pct", listing.getvalue())


if __name__ == "__main__":
    unittest.main()
