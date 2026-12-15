"""Sanity checks for the Stage 4G playbook v1 draft bundle.

The draft is a candidate bundle (not enforced).  This test only pins the
selection/formatting contract: it must validate cleanly, keep v0 intact as a
base, formalize NAT-102..105 via planet_native_type, and introduce no id
collisions with v0.
"""

from __future__ import annotations

import json
from pathlib import Path

from vgap_bot.model import Planet, RstFile
from vgap_bot.playbook import (
    load_playbooks,
    parse_feature_expression,
    validate_playbooks,
)
from vgap_bot.playbook_features import (
    FeatureContext,
    FeatureObject,
    FeatureProvider,
)
from vgap_bot.world import World

ROOT = Path(__file__).resolve().parents[1]
V0 = ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v0.json"
V1 = ROOT / "arena" / "analysis" / "strategy-sources" / "playbooks-v1-draft.json"

NAT_IDS = {
    "PB-GEN-NAT-102": "avian",
    "PB-GEN-NAT-103": "amorphous",
    "PB-GEN-NAT-104": "insectoid",
    "PB-GEN-NAT-105": "humanoid",  # one of the tech-native set
}
EXPECTED_NEW = {
    "PB-GEN-MIN-101",
    "PB-GEN-CLK-101",
    "PB-GEN-NAT-101",
    "PB-GEN-EXP-101",
    "PB-GEN-ECO-101",
    "PB-GEN-CLK-102",
    *NAT_IDS,
    "PB-BRG-ECO-101",
    "PB-BRG-MIL-101",
    "PB-CRY-DEF-101",
    "PB-CRY-MIL-101",
    "PB-ROB-ECO-101",
    "PB-ROB-MIL-101",
    "PB-EMP-ECO-101",
}
EXCLUDED = {"PB-GEN-LOG-101"}  # disputed; kept out of v1 draft


def test_v1_draft_validates_cleanly() -> None:
    bundle = load_playbooks(V1)
    report = validate_playbooks(bundle)
    assert report.ok, [str(item) for item in report.errors]


def test_v1_draft_contains_v0_plus_selected_rules() -> None:
    v0 = load_playbooks(V0)
    v1 = load_playbooks(V1)
    v0_ids = set(v0.rule_ids)
    v1_ids = set(v1.rule_ids)

    # v0 is the base: every v0 rule is still present unchanged by id.
    assert v0_ids.issubset(v1_ids)
    # no id collisions / duplicates inside v1
    assert len(v1.rule_ids) == len(v1_ids)
    # expected corpus selection is present
    assert EXPECTED_NEW.issubset(v1_ids)
    # explicitly excluded disputed rule is not pulled in
    assert EXCLUDED.isdisjoint(v1_ids)


def test_v1_draft_nat_rules_formalized_with_planet_native_type() -> None:
    v1 = load_playbooks(V1)
    for rule_id, token in NAT_IDS.items():
        rule = v1.find_rule(rule_id)
        assert rule is not None, rule_id
        assert "planet_native_type" in rule.when, (rule_id, rule.when)
        assert f'"{token}"' in rule.when, (rule_id, rule.when)
        assert "formalized-stage4g" in rule.tags, (rule_id, rule.tags)
        assert rule.provenance.extraction is not None
        assert "Stage 4G" in rule.provenance.extraction


def test_v1_draft_keeps_v0_playbook_ids_and_adds_race_playbooks() -> None:
    v1 = load_playbooks(V1)
    ids = [p.id for p in v1.playbooks]
    assert ids[:2] == ["gen-early-econ-v0", "fed-torp-refit-v0"]
    races = {p.race for p in v1.playbooks}
    assert {6, 7, 8, 9}.issubset(races)


def test_v1_draft_declares_native_type_feature() -> None:
    data = json.loads(V1.read_text(encoding="utf-8"))
    ext = data["feature_vocabulary"]["extended"]
    assert ext["planet_native_type"]["status"] == "implemented"
    # The constant-token workaround is gone: native names are string
    # literals in the expression, not declared features.
    for name in (
        "avian",
        "amorphous",
        "insectoid",
        "humanoid",
        "amphibian",
        "ghipsoldal",
        "silicoid",
        "bovinoid",
        "reptilian",
        "none",
    ):
        assert name not in ext, name


def _native_world(
    nrace: int, *, turn: int = 10, happiness: int = 0, **values
) -> World:
    planet = Planet(Id=42, pNum=1, nrace=nrace, Chappy=happiness, **values)
    rst = RstFile()
    rst.general.player = 1
    rst.general.turn = turn
    rst.planets = [planet]
    return World.from_rst(rst)


def _evaluate_nat(bundle, rule_id: str, nrace: int, **values):
    rule = bundle.find_rule(rule_id)
    assert rule is not None, rule_id
    world = _native_world(nrace, **values)
    provider = FeatureProvider(bundle, FeatureContext(world=world))
    obj = FeatureObject("planet", 42, world.planets[42])
    expr = parse_feature_expression(rule.when, bundle.feature_vocabulary)
    return provider.evaluate(expr, obj)


def test_v1_draft_nat_rules_resolve_in_runtime() -> None:
    bundle = load_playbooks(V1)
    cases = (
        ("PB-GEN-NAT-102", 4),  # avian
        ("PB-GEN-NAT-103", 5),  # amorphous
        ("PB-GEN-NAT-104", 6),  # insectoid
        ("PB-GEN-NAT-105", 1),  # humanoid (one of the tech-native set)
    )
    for rule_id, nrace in cases:
        value, missing = _evaluate_nat(
            bundle,
            rule_id,
            nrace,
            natives=100,
            happiness=80,
            colonists=1000,
        )
        assert missing == {}, (rule_id, missing)
        assert value is True, rule_id


def test_v1_draft_nat_rules_are_false_for_other_native_types() -> None:
    bundle = load_playbooks(V1)
    value, missing = _evaluate_nat(
        bundle, "PB-GEN-NAT-102", 6, natives=100, happiness=80
    )
    assert missing == {}
    assert value is False
    value, missing = _evaluate_nat(
        bundle, "PB-GEN-NAT-105", 4, natives=100, happiness=80
    )
    assert missing == {}
    assert value is False


def test_v1_draft_mine_target_uses_source_upper_bound() -> None:
    # A/B 07: a hard 50 throttled developed planets.  The v1 draft uses the
    # upper bound of the source range (50-100); v0 keeps its golden value.
    v0 = load_playbooks(V0)
    v1 = load_playbooks(V1)
    rule0 = v0.find_rule("PB-GEN-ECO-001")
    rule1 = v1.find_rule("PB-GEN-ECO-001")
    assert rule0 is not None and rule1 is not None
    assert rule0.then.set["economy.mine_target"] == 50
    assert rule1.then.set["economy.mine_target"] == 100
