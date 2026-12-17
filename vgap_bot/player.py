"""Assemble a complete turn for one player: RST -> planning -> TRN.

:class:`PlayerBot` is the client-side player: it reads a result file, builds
the world model, lets the economy planner decide, then the military planner,
and writes the orders back as a turn file.  It only emits legal client
orders; it never touches host data files.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .decisions import (
    BOOKKEEPING_KIND,
    DECISION_KIND,
    TURN_SUMMARY_KIND,
    Decision,
    DecisionLog,
    RepeatBook,
    command_actor,
    decision_for_command,
    repeat_state_path,
)
from . import convergence as convergence_rules
from . import hull_roles, playbook_enforce, playbook_shadow
from .economy import (
    CARGO_CREDITS,
    CARGO_D,
    CARGO_M,
    CARGO_T,
    DEFENSE_COST,
    FACTORY_COST,
    MINE_COST,
    AlchemyGoal,
    EconomyPlan,
    EconomySettings,
    _tech_cost,
    fleet_fuel_state,
    planet_tax_income,
    plan_economy,
    tax_margin,
    world_income_limit,
)
from .expansion import (
    ROLE_ENGINE_TECH,
    ExpansionPlan,
    choose_engine,
    colonist_happiness_delta,
    dominant_engine_role,
    native_happiness_delta,
)
from .hullfunc import FUNC_ALCHEMY
from .military import (
    BEAMS,
    ENGINES,
    HULLS,
    TORPS,
    MISSION_GATHER_SUPPLIES,
    BuildCost,
    MilitaryPlan,
    MilitarySettings,
    TASK_RANK_CARGO,
    TASK_RANK_NAMES,
    alchemy_goal,
    classify_hull,
    classify_ship,
    hull_has_function,
    military_commands,
    plan_military,
    shiplist_from,
    task_rank,
)
from .model import RstFile, TrnCommand, TrnFile
from .rst import parse_rst
from .strategy import (
    StrategyEngine,
    StrategyProfile,
    StrategyState,
    load_profile,
    world_metrics,
)
from .task_ledger import EVENTS
from .trn import trn_from_rst, write_trn
from .world import World, read_xyplan_positions


@dataclass
class TurnPlan:
    """The world, the economic and military decisions and the orders."""

    world: World
    economy: EconomyPlan
    military: MilitaryPlan = field(default_factory=MilitaryPlan)
    commands: list[TrnCommand] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)
    decision_log: DecisionLog | None = None
    strategy: StrategyState | None = None
    expansion: ExpansionPlan | None = None
    #: Result of the opt-in playbook shadow run (``None`` when off): the same
    #: payload as the ``playbook-shadow`` bookkeeping decision.
    playbook_shadow: dict | None = None
    #: Result of the opt-in playbook enforce pass (``None`` when off/shadow):
    #: the same payload as the ``playbook-enforce`` bookkeeping decision.
    playbook_enforce: dict | None = None
    #: Independent two-tree audit of this turn (None when the gate is off).
    convergence: convergence_rules.TurnConvergence | None = None


def _record(
    decisions,
    command: TrnCommand,
    *,
    turn: int,
    race: int,
    summary: str,
    reason: str,
    rule_ref,
    inputs: dict | None = None,
    alternatives: list[dict] | None = None,
    confidence: float = 0.6,
    kind: str = DECISION_KIND,
) -> None:
    if decisions is None:
        return
    decisions.append(
        decision_for_command(
            command,
            turn=turn,
            race=race,
            summary=summary,
            reason=reason,
            rule_ref=rule_ref,
            inputs=inputs,
            alternatives=alternatives,
            confidence=confidence,
            kind=kind,
        )
    )


def _shortage(current, cost: tuple[int, int], noun: str) -> str | None:
    """Actual resource shortfall for one more *noun*, or ``None``.

    A "not enough resources" reason is only honest when the planet really
    cannot pay the build; otherwise the caller has to name the real
    constraint (cap, build slot, defence priority, alchemy freeze).
    """
    need_supplies, need_credits = cost
    missing: list[str] = []
    if current.supplies < need_supplies:
        missing.append(
            f"{current.supplies} supplies (needs {need_supplies})"
        )
    if current.credits < need_credits:
        missing.append(f"{current.credits} credits (needs {need_credits})")
    if not missing:
        return None
    return f"the planet is short for one more {noun}: " + " and ".join(missing)


def _factory_alternatives(current, target: int) -> list[dict]:
    """Rejected factory level for this planet, with the actual constraint."""
    if current is None:
        return [
            {
                "option": f"build fewer than {target} factories",
                "why_not": "industry comes first: factories are built "
                "before mines and defences while the planet can pay",
            }
        ]
    before = current.factories
    if target > before:
        return [
            {
                "option": f"keep factories at {before}",
                "why_not": (
                    f"holding at {before} leaves {current.colonists} "
                    f"colonists below the factory cap "
                    f"{current.factory_cap} unbuilt; factories raise "
                    "income before mines and defences"
                ),
            }
        ]
    if target < before:
        return [
            {
                "option": f"keep factories at {before}",
                "why_not": f"the plan only lowers factories to {target} "
                "to match the current colonist cap",
            }
        ]
    if before >= current.factory_cap:
        return [
            {
                "option": f"build factories beyond {before}",
                "why_not": f"already at the factory cap "
                f"{current.factory_cap} for {current.colonists} colonists",
            }
        ]
    shortage = _shortage(current, FACTORY_COST, "factory")
    if shortage is not None:
        return [
            {
                "option": f"build factories toward cap {current.factory_cap}",
                "why_not": shortage,
            }
        ]
    return [
        {
            "option": f"build factories toward cap {current.factory_cap}",
            "why_not": (
                f"the planet can pay for one more factory "
                f"({current.supplies} supplies / {current.credits} "
                "credits), but the stock is held for a higher priority: "
                "the alchemy hub keeps its industry frozen for the hull"
            ),
        }
    ]


def _mine_alternatives(current, target: int) -> list[dict]:
    """Rejected mine level for this planet, with the actual constraint."""
    if current is None:
        return [
            {
                "option": f"build fewer than {target} mines",
                "why_not": "mines come after factories; this planet's "
                "factories are done and its ground reserves are waiting",
            }
        ]
    before = current.mines
    if target > before:
        return [
            {
                "option": f"keep mines at {before}",
                "why_not": f"factories are at {current.factories} "
                f"(cap {current.factory_cap}), so holding mines at "
                f"{before} leaves ground reserves "
                f"({current.ground_total} kt) unmined",
            }
        ]
    if before >= current.mine_cap:
        return [
            {
                "option": f"build mines beyond {before}",
                "why_not": f"already at the mine cap {current.mine_cap} "
                f"for {current.colonists} colonists",
            }
        ]
    if current.factories < current.factory_cap:
        return [
            {
                "option": f"build mines toward cap {current.mine_cap}",
                "why_not": f"factories {current.factories}/"
                f"{current.factory_cap} are not finished yet: mines "
                "wait their turn in the build order",
            }
        ]
    shortage = _shortage(current, MINE_COST, "mine")
    if shortage is not None:
        return [
            {
                "option": f"build mines toward cap {current.mine_cap}",
                "why_not": shortage,
            }
        ]
    return [
        {
            "option": f"build mines toward cap {current.mine_cap}",
            "why_not": (
                f"the planet can pay for one more mine "
                f"({current.supplies} supplies / {current.credits} "
                "credits), but the stock is held for the alchemy hull"
            ),
        }
    ]


def _defense_alternatives(current, target: int, value: float) -> list[dict]:
    """Rejected defence-post level for this planet, with the constraint."""
    if current is None:
        return [
            {
                "option": f"build fewer than {target} defence posts",
                "why_not": "defence posts come last, after factories "
                "and mines, on planets valuable enough to protect",
            }
        ]
    before = current.defposts
    if target > before:
        return [
            {
                "option": f"keep defence posts at {before}",
                "why_not": f"factories and mines are finished and the "
                f"planet value {value:.0f} justifies raising posts "
                f"{before} -> {target}",
            }
        ]
    if before >= current.defense_cap:
        return [
            {
                "option": f"build defence posts beyond {before}",
                "why_not": f"already at the defence cap "
                f"{current.defense_cap} for {current.colonists} colonists",
            }
        ]
    shortage = _shortage(current, DEFENSE_COST, "defence post")
    if shortage is not None:
        return [
            {
                "option": f"build defence posts toward cap "
                f"{current.defense_cap}",
                "why_not": shortage,
            }
        ]
    if (
        current.factories < current.factory_cap
        or current.mines < current.mine_cap
    ):
        why = (
            f"industry first: factories {current.factories}/"
            f"{current.factory_cap}, mines {current.mines}/"
            f"{current.mine_cap} are not finished"
        )
    else:
        why = (
            f"planet value {value:.0f} does not justify more posts than "
            f"{before} yet; defence comes after industry"
        )
    return [
        {
            "option": f"build defence posts toward cap "
            f"{current.defense_cap}",
            "why_not": why,
        }
    ]


def _tax_alternatives(
    current,
    chosen: int,
    before: int | None,
    *,
    native: bool = False,
    other_tax: int = 0,
    income_limit: int | None = None,
    policy: str = "growth",
) -> list[dict]:
    """Rejected tax rate for this planet, priced by the happiness formulas."""
    label = "native" if native else "colonist"
    if current is None:
        alt = chosen + 1 if chosen < 100 else chosen - 1
        return [
            {
                "option": f"set {label} tax to {alt}",
                "why_not": f"the happiness policy picks {chosen}: one "
                "point the other way either loses happiness or leaves "
                "income unused",
            }
        ]
    delta = native_happiness_delta if native else colonist_happiness_delta
    if native and current.natives < 100:
        return [
            {
                "option": f"tax the {current.natives} natives anyway",
                "why_not": "fewer than 100 natives pay no native tax "
                "in PHost, so any rate collects nothing",
            }
        ]
    if native and current.species == 5:
        return [
            {
                "option": f"set native tax above {chosen}",
                "why_not": "amorphous natives pay no tax and eat "
                "colonists; the rate stays at 0",
            }
        ]
    if not native and current.colonists < 50:
        return [
            {
                "option": f"tax the {current.colonists} colonists anyway",
                "why_not": "below 50 colonists colonist tax collects "
                "nothing in PHost, so the rate stays at 0",
            }
        ]
    if before is not None and chosen < before:
        predicted = delta(current, before)
        margin = tax_margin(
            policy,
            current.native_happiness if native else current.happiness,
        )
        if predicted < 0:
            consequence = (
                "the colony would start losing happiness "
                f"(expected {predicted:.1f})"
            )
        else:
            consequence = (
                "the higher rate would leave less happiness than the "
                "policy aims for"
            )
        return [
            {
                "option": f"keep {label} tax at {before}",
                "why_not": (
                    f"at {before} the predicted happiness change is "
                    f"{predicted:.1f}, below the {policy} margin "
                    f"{margin:+.1f}: {consequence}; the rate drops to "
                    f"{chosen}"
                ),
            }
        ]
    if before is not None and chosen > before:
        return [
            {
                "option": f"keep {label} tax at {before}",
                "why_not": f"tax rises gradually toward the happiness "
                f"margin (predicted change {delta(current, chosen):.1f} "
                f"at {chosen}); holding at {before} forgoes the raise "
                "this turn",
            }
        ]
    higher = min(100, chosen + 1)
    if higher != chosen:
        why = (
            f"predicted happiness change falls from "
            f"{delta(current, chosen):.1f} at {chosen} to "
            f"{delta(current, higher):.1f} at {higher}"
        )
        if income_limit is not None:
            def income(tax: int) -> int:
                if native:
                    return planet_tax_income(
                        current, other_tax, tax, limit=income_limit
                    )
                return planet_tax_income(
                    current, tax, other_tax, limit=income_limit
                )

            if income(higher) <= income(chosen):
                why += (
                    f" and income would not rise (capped at "
                    f"{income_limit} mc by MaxPlanetaryIncome)"
                )
        return [
            {"option": f"raise {label} tax to {higher}", "why_not": why}
        ]
    return [
        {
            "option": f"lower {label} tax to {chosen - 1}",
            "why_not": f"at {chosen} the predicted happiness change "
            f"is already {delta(current, chosen):.1f}; lowering only "
            "gives up income",
        }
    ]


def planet_commands(
    plan: EconomyPlan,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
    world: World | None = None,
    military=None,
) -> list[TrnCommand]:
    """Translate planet and base plans into TRN orders."""
    commands: list[TrnCommand] = []
    income_limit = world_income_limit(world) if world is not None else None

    def record(command, **kwargs) -> None:
        commands.append(command)
        _record(decisions, command, turn=turn, race=race, **kwargs)

    def hold_kind(before, target) -> str:
        """Bookkeeping when an absolute order repeats the current value."""
        if before is not None and target == before:
            return BOOKKEEPING_KIND
        return DECISION_KIND

    for planet in plan.planets:
        pid = planet.planet_id
        current = world.planet(pid) if world is not None else None
        if planet.friendly_code:
            record(
                TrnCommand.chars(0x15, pid, planet.friendly_code),
                summary=f"planet {pid}: keep the friendly code",
                reason=(
                    "the friendly code lets own ships land and unload; "
                    "changing it would lock the fleet out"
                ),
                rule_ref=["mech:friendly-code", "heuristic:friendly-code"],
                inputs={"planet": pid},
                kind=BOOKKEEPING_KIND,
            )
        factories_before = current.factories if current is not None else None
        if factories_before is not None and planet.factories > factories_before:
            factory_reason = (
                f"grow industry: factories {factories_before} -> "
                f"{planet.factories}; factories are built before mines "
                "and defences"
            )
            factory_refs = ["expert:E0", "heuristic:factory-first"]
        elif factories_before is not None and planet.factories < factories_before:
            factory_reason = (
                f"reduce factories {factories_before} -> {planet.factories}"
            )
            factory_refs = ["heuristic:hold-production"]
        else:
            factory_reason = "hold factories at the current level"
            factory_refs = ["heuristic:hold-production"]
        record(
            TrnCommand.words(0x17, pid, planet.factories),
            summary=f"planet {pid}: factories = {planet.factories}",
            reason=factory_reason,
            rule_ref=factory_refs,
            inputs={"target": planet.factories, "current": factories_before},
            alternatives=_factory_alternatives(current, planet.factories),
            kind=hold_kind(factories_before, planet.factories),
        )

        mines_before = current.mines if current is not None else None
        if mines_before is not None and planet.mines > mines_before:
            mine_reason = (
                f"grow mining: mines {mines_before} -> {planet.mines}; "
                "mines come after factories"
            )
            mine_refs = ["heuristic:mine-second"]
        else:
            mine_reason = "hold mines at the current level"
            mine_refs = ["heuristic:hold-production"]
        record(
            TrnCommand.words(0x16, pid, planet.mines),
            summary=f"planet {pid}: mines = {planet.mines}",
            reason=mine_reason,
            rule_ref=mine_refs,
            inputs={"target": planet.mines, "current": mines_before},
            alternatives=_mine_alternatives(current, planet.mines),
            kind=hold_kind(mines_before, planet.mines),
        )

        defposts_before = current.defposts if current is not None else None
        if defposts_before is not None and planet.defposts > defposts_before:
            defense_reason = (
                f"raise defence posts {defposts_before} -> {planet.defposts} "
                "because the planet is valuable or already has a base"
            )
            defense_refs = ["heuristic:defense-value"]
        else:
            if "homeworld held" in (planet.reasons or []):
                defense_reason = (
                    "hold defence posts at the current level: homeworld held"
                )
            elif "phase3 only" in (planet.reasons or []):
                defense_reason = (
                    "hold defence posts at the current level: phase3 only"
                )
            else:
                defense_reason = "hold defence posts at the current level"
            defense_refs = ["heuristic:hold-production"]
        record(
            TrnCommand.words(0x18, pid, planet.defposts),
            summary=f"planet {pid}: defence = {planet.defposts}",
            reason=defense_reason,
            rule_ref=defense_refs,
            inputs={"target": planet.defposts, "current": defposts_before},
            alternatives=_defense_alternatives(
                current, planet.defposts, planet.value
            ),
            kind=hold_kind(defposts_before, planet.defposts),
        )

        colonist_tax_before = (
            current.planet.Ctax if current is not None else None
        )
        colonist_refs = ["mech:chappy", "heuristic:tax-policy"]
        if income_limit is not None:
            # E8: never tax past MaxPlanetaryIncome, the income cap below.
            colonist_refs.append("expert:E8")
        record(
            TrnCommand.words(0x20, pid, planet.colonist_tax),
            summary=f"planet {pid}: colonist tax = {planet.colonist_tax}",
            reason=(
                "set the tax that keeps the predicted happiness change at "
                "the policy margin; a higher tax would shrink the colony"
            ),
            rule_ref=colonist_refs,
            inputs={
                "target": planet.colonist_tax,
                "current": colonist_tax_before,
            },
            alternatives=_tax_alternatives(
                current,
                planet.colonist_tax,
                colonist_tax_before,
                other_tax=planet.native_tax,
                income_limit=income_limit,
                policy=plan.tax_policy,
            ),
        )

        native_tax_before = current.planet.Ntax if current is not None else None
        native_reason = (
            "no taxable natives: native tax stays 0"
            if current is not None and current.natives < 100
            else "set the native tax that keeps NHAPPY non-negative"
        )
        native_refs = ["mech:nhappy", "heuristic:native-tax"]
        if income_limit is not None:
            # E8: never tax past MaxPlanetaryIncome, the income cap below.
            native_refs.append("expert:E8")
        record(
            TrnCommand.words(0x21, pid, planet.native_tax),
            summary=f"planet {pid}: native tax = {planet.native_tax}",
            reason=native_reason,
            rule_ref=native_refs,
            inputs={"target": planet.native_tax, "current": native_tax_before},
            alternatives=_tax_alternatives(
                current,
                planet.native_tax,
                native_tax_before,
                native=True,
                other_tax=planet.colonist_tax,
                income_limit=income_limit,
                policy=plan.tax_policy,
            ),
        )

        for code, value in sorted(planet.cargo.items()):
            record(
                TrnCommand.long(code, pid, value),
                summary=f"planet {pid}: pay 0x{code:02X} = {value}",
                reason=(
                    "reduce the stored cargo so PHost can charge the "
                    "ordered construction; an unpaid build flags the turn RED"
                ),
                rule_ref=["mech:build-cost", "heuristic:pay-builds"],
                inputs={"planet": pid, "cargo": f"0x{code:02X}"},
            )
        if planet.build_base:
            record(
                TrnCommand(code=0x22, target_id=pid),
                summary=f"planet {pid}: start a starbase",
                reason=(
                    "the planet is valuable enough and can already pay the "
                    "starbase cost; a base adds production and defence"
                ),
                rule_ref=["expert:E2", "heuristic:base-site"],
                inputs={"planet": pid, "value": planet.value},
                confidence=0.7,
            )

    for base in plan.bases:
        base_refs = base.reason_refs or ["heuristic:base-defense"]
        if base.defense is not None:
            record(
                TrnCommand.words(0x28, base.base_id, base.defense),
                summary=(
                    f"base {base.base_id}: defence = {base.defense}"
                ),
                reason=(
                    "the planet is rich enough to raise base defence "
                    "without stopping its growth"
                ),
                rule_ref=base_refs,
                inputs={"base": base.base_id, "planet": base.planet_id},
            )
        # 0x31 is the fighter BUILD count, not the current count: emitting
        # the existing fighters makes PHost build that many every turn, so
        # keep it at 0 unless an explicit policy raises it.
        record(
            TrnCommand.words(0x31, base.base_id, 0),
            summary=f"base {base.base_id}: fighters to build = 0",
            reason=(
                "do not accumulate fighters: build count is 0 unless an "
                "explicit policy orders otherwise"
            ),
            rule_ref=["heuristic:hold-fighters"],
            inputs={"base": base.base_id, "build": 0},
            kind=BOOKKEEPING_KIND,
        )
        world_base = (
            world.base_at(base.planet_id) if world is not None else None
        )
        for code, level in sorted(base.tech.items()):
            if world_base is not None:
                requires = False
                for item in (military.builds if military is not None else []):
                    if item.base_id != base.base_id or not getattr(
                        item, "order_hull", True
                    ):
                        continue
                    need = _build_tech_targets(item, world_base).get(code, 0)
                    if need >= level:
                        requires = True
                        break
                if not requires:
                    # No real ordered build needs this level: emitting it would
                    # produce a tech-without-build (C_ATOMIC_TECH) and keep
                    # credits deducted for nothing.
                    continue
            build = next(
                (
                    item
                    for item in (military.builds if military is not None else [])
                    if item.base_id == base.base_id and item.order_hull
                ),
                None,
            )
            tech_info = dict(
                ((build.inputs or {}).get("tech") or {})
                if build is not None
                else {}
            )
            code_key = f"{code:#04x}"
            part = ""
            if build is not None:
                if code == 0x29:
                    spec = ENGINES.get(build.engine)
                    part = f"engine {build.engine}"
                elif code == 0x2A:
                    spec = HULLS.get(build.hull)
                    part = f"hull {build.hull}"
                elif code == 0x2B:
                    spec = BEAMS.get(build.beam)
                    part = f"beam {build.beam}"
                else:
                    spec = TORPS.get(build.torp)
                    part = f"torpedo {build.torp}"
                if spec is not None:
                    part = f"{part} ({spec.name})"
            tech_inputs = {"base": base.base_id, "level": level}
            if tech_info:
                tech_inputs.update(
                    {
                        "tech": tech_info,
                        "build": (
                            {
                                "hull": build.hull,
                                "role": build.role,
                                "engine": build.engine,
                                "beam": build.beam,
                            }
                            if build is not None
                            else None
                        ),
                        "constraints": ["C_ATOMIC_TECH"],
                    }
                )
            alternatives = [
                {
                    "option": f"buy {other} tech",
                    "why_not": why,
                }
                for other, why in (
                    tech_info.get("why_not_bought") or {}
                ).items()
                if other != code_key
            ]
            if tech_info:
                alternatives.append(
                    {
                        "option": "skip the tech and the hull",
                        "why_not": (
                            "the ordered hull needs this level; without it "
                            "the build is deferred instead of downgraded"
                        ),
                    }
                )
            record(
                TrnCommand.words(code, base.base_id, level),
                summary=(
                    f"base {base.base_id}: tech 0x{code:02X} -> {level}"
                ),
                reason=(
                    (
                        f"atomic tech: {part} of the ordered hull "
                        f"{build.hull if build is not None else '?'} needs "
                        f"{level}; tech cost "
                        f"{tech_info.get('tech_cost', 0)} mc + build "
                        f"{tech_info.get('build_cost', {}).get('credits', 0)} mc"
                        " paid from the base budget"
                    )
                    if tech_info
                    else (
                        "raise the cheapest useful technology level while "
                        "credits stay above the reserve"
                    )
                ),
                rule_ref=_unique(base_refs, "heuristic:cheapest-tech"),
                inputs=tech_inputs,
                alternatives=alternatives or None,
            )
    return commands


def _unique(*groups) -> list[str]:
    result: list[str] = []
    for group in groups:
        items = [group] if isinstance(group, str) else group
        for item in items:
            if item not in result:
                result.append(item)
    return result


#: Cargo unload fields: ship order, planet order, Ship attribute.
_UNLOAD_FIELDS = {
    "T": (0x0C, 0x1A, "eleT"),
    "D": (0x0D, 0x1B, "eleD"),
    "M": (0x0E, 0x1C, "eleM"),
    "Col": (0x10, 0x1D, "col"),
    "S": (0x0F, 0x1E, "eleS"),
}


def _has_cargo_to_beam(ship, entry) -> bool:
    """True when a planned unload field is really on board *ship*.

    The friendly-code order is only justified by an actual transfer: a
    scout or a stranger whose plan lists cargo it does not carry must not
    get the "cargo transfer" reason.
    """
    for key, amount in ship.unload.items():
        field = _UNLOAD_FIELDS.get(key)
        if field is None or amount <= 0:
            continue
        if getattr(entry.ship, field[2], 0) > 0:
            return True
    return False


def _planet_cargo_base(
    plan: EconomyPlan, planet, code: int
) -> int:
    """Planet cargo after the economy plan (build payments included)."""
    planet_plan = plan.planet(planet.id)
    if planet_plan is not None and code in planet_plan.cargo:
        return planet_plan.cargo[code]
    return _planet_cargo_rst(planet, code)


#: PHost alchemy friendly codes (hullfunc.html): the positive code produces
#: one mineral, the negative one skips a mineral and produces the other two.
_ALCHEMY_PRODUCE = {"T": b"alt", "D": b"ald", "M": b"alm"}
_ALCHEMY_SKIP = {"T": b"nat", "D": b"nad", "M": b"nam"}

_MINERAL_NAMES = {"T": "tritanium", "D": "duranium", "M": "molybdenum"}


def _alchemy_fcode(
    planet, economy: EconomyPlan, military: MilitaryPlan | None = None
) -> tuple[bytes | None, str]:
    """Best alchemy friendly code for *planet* and the reason for it.

    The positive code (``alt``/``ald``/``alm``) produces the one mineral
    that is short; the negative code (``nat``/``nad``/``nam``) skips the one
    mineral in surplus so PHost restores the other two evenly.  A shipyard
    build at the planet is part of the demand: its mineral cost is charged
    before the stock is compared with the economy's mineral reserve.
    """
    stock = {
        "T": int(_planet_cargo_base(economy, planet, 0x1A)),
        "D": int(_planet_cargo_base(economy, planet, 0x1B)),
        "M": int(_planet_cargo_base(economy, planet, 0x1C)),
    }
    spent = {"T": 0, "D": 0, "M": 0}
    builds: list[str] = []
    for build in getattr(military, "builds", ()) or ():
        if getattr(build, "planet_id", None) != planet.id:
            continue
        cost = getattr(build, "cost", None)
        if cost is None:
            continue
        spent["T"] += int(getattr(cost, "tritanium", 0) or 0)
        spent["D"] += int(getattr(cost, "duranium", 0) or 0)
        spent["M"] += int(getattr(cost, "molybdenum", 0) or 0)
        hull = HULLS.get(getattr(build, "hull", 0))
        builds.append(
            hull.name if hull is not None else f"hull {build.hull}"
        )
    left = {key: stock[key] - spent[key] for key in stock}
    reserve = int(getattr(economy, "mineral_reserve", 300) or 0)
    order = ("T", "D", "M")
    low = [key for key in order if left[key] < reserve]
    high = [key for key in order if left[key] > reserve]

    def produce(mineral: str) -> tuple[bytes, str]:
        name = _MINERAL_NAMES[mineral]
        if builds:
            return _ALCHEMY_PRODUCE[mineral], (
                f"the alchemy ship produces only {name}: the "
                f"{' and '.join(builds)} build at planet {planet.id} "
                f"spends {spent[mineral]} kt and leaves {left[mineral]} kt, "
                f"below the {reserve} kt reserve"
            )
        return _ALCHEMY_PRODUCE[mineral], (
            f"the alchemy ship produces only {name}: the planet holds "
            f"{left[mineral]} kt against a {reserve} kt reserve while the "
            "other minerals are at or above it"
        )

    def skip(mineral: str) -> tuple[bytes, str]:
        name = _MINERAL_NAMES[mineral]
        return _ALCHEMY_SKIP[mineral], (
            f"the alchemy ship skips {name}: the planet has "
            f"{left[mineral]} kt left, above the {reserve} kt reserve, so "
            "PHost restores the other two minerals evenly"
        )

    if len(low) == 1:
        return produce(low[0])
    if len(low) >= 2:
        if len(high) == 1:
            return skip(high[0])
        mineral = max(low, key=lambda key: (reserve - left[key], key))
        return produce(mineral)
    if len(high) == 1:
        return skip(high[0])
    return None, ""


def ship_commands(
    plan: EconomyPlan,
    *,
    decisions=None,
    turn: int = 0,
    race: int = 0,
    exclude_ships: set[int] | None = None,
    world: World | None = None,
    assignments: dict | None = None,
    situation=None,
    military: MilitaryPlan | None = None,
) -> list[TrnCommand]:
    """Translate ship plans into TRN orders.

    *exclude_ships* are handled by the expansion planner (cargo load and
    colony run), so the economy must not unload them first.  When *world* is
    given, cargo is unloaded with paired ship/planet orders (the plain 0x08
    order does not debit the ship and makes PHost flag the turn as
    materialized), and the ship gets the planet's friendly code first.
    *military* lets the alchemy pass see the shipyard build at the planet
    when it chooses the alchemy friendly code.
    """
    commands: list[TrnCommand] = []
    excluded = exclude_ships or set()
    planet_remaining: dict[tuple[int, int], int] = {}
    assignments = assignments or {}

    def decision_inputs(ship_id: int, base: dict) -> dict:
        """FIX-106: cite the allocator role and situation per ship."""
        data = dict(base)
        assignment = assignments.get(ship_id)
        if assignment is not None:
            data["assigned_role"] = assignment.role
        if situation is not None:
            data["situation"] = situation.ship_dict(ship_id)
        return data

    def record(command, **kwargs) -> None:
        commands.append(command)
        _record(decisions, command, turn=turn, race=race, **kwargs)

    for ship in plan.ships:
        if ship.ship_id in excluded:
            continue
        early_entry = (
            world.ships.get(ship.ship_id) if world is not None else None
        )
        if early_entry is not None and hull_has_function(
            early_entry.hull, FUNC_ALCHEMY
        ):
            # Alchemy hulls are handled by the dedicated pass below: they
            # must keep their supplies (that is what they convert) and only
            # give the produced minerals back.
            continue
        entry = world.ships.get(ship.ship_id) if world is not None else None
        planet = (
            world.planet(ship.unload_planet)
            if world is not None
            else None
        )
        if (
            entry is not None
            and planet is not None
            and _has_cargo_to_beam(ship, entry)
            and entry.ship.fcode != planet.planet.fcode
        ):
            record(
                TrnCommand.chars(
                    0x01, ship.ship_id, planet.planet.fcode
                ),
                summary=(
                    f"ship {ship.ship_id}: friendly code "
                    f"{planet.planet.fcode!r}"
                ),
                reason=(
                    "match the planet code so the cargo transfer is "
                    "accepted instead of being flagged as materialized"
                ),
                rule_ref=["mech:friendly-code", "heuristic:beam-transfer-code"],
                inputs=decision_inputs(
                    ship.ship_id,
                    {
                        "ship": ship.ship_id,
                        "planet": ship.unload_planet,
                        "fuel": entry.ship.eleN,
                    },
                ),
                alternatives=[
                    {
                        "option": "keep the ship code",
                        "why_not": "the planet code is needed for the transfer",
                    }
                ],
            )
        fuel = entry.ship.eleN if entry is not None else None
        if ship.hold:
            hold_inputs = decision_inputs(
                ship.ship_id,
                {"ship": ship.ship_id, "speed": 0, "waypoint": None},
            )
            if fuel is not None:
                hold_inputs["fuel"] = fuel
            record(
                TrnCommand.words(0x02, ship.ship_id, 0),
                summary=f"ship {ship.ship_id}: warp 0",
                reason="hold position: there is no profitable move this turn",
                rule_ref=["heuristic:hold-position"],
                inputs=hold_inputs,
                alternatives=[
                    {
                        "option": "keep flying",
                        "why_not": "the ship has no profitable destination this turn",
                    }
                ],
                kind=BOOKKEEPING_KIND,
            )
            if entry is not None and (entry.ship.xWay or entry.ship.yWay):
                # Warp 0 alone keeps the old target in the ship record: clear
                # it explicitly so the ship really holds position.
                record(
                    TrnCommand.words(0x03, ship.ship_id, 0, 0),
                    summary=f"ship {ship.ship_id}: clear waypoint",
                    reason=(
                        "the ship holds position, so the stale waypoint is "
                        "cleared instead of being left in the record"
                    ),
                    rule_ref=["heuristic:hold-position", "heuristic:clear-waypoint"],
                    inputs=hold_inputs,
                    alternatives=[
                        {
                            "option": "keep the old waypoint",
                            "why_not": "warp 0 can never reach it",
                        }
                    ],
                    kind=BOOKKEEPING_KIND,
                )
            record(
                TrnCommand.words(0x04, ship.ship_id, 0),
                summary=f"ship {ship.ship_id}: mission 0",
                reason=(
                    "mission 0 keeps the ship from flying off while its "
                    "cargo is unloaded"
                ),
                rule_ref=["heuristic:hold-position"],
                inputs=hold_inputs,
                alternatives=[
                    {
                        "option": "keep the old mission",
                        "why_not": "it could fly the ship away from the transfer",
                    }
                ],
                kind=BOOKKEEPING_KIND,
            )
        unload = dict(ship.unload)
        if entry is not None and planet is not None:
            # PHost's 0x08 unload is not debited against the ship's cargo
            # (it flags the turn as materialized).  Set both sides of the
            # transfer instead: the ship value goes down by exactly the
            # amount the planet value goes up.
            for key, (ship_code, planet_code, attr) in _UNLOAD_FIELDS.items():
                amount = unload.get(key, 0)
                if amount <= 0:
                    continue
                slot = (planet.id, planet_code)
                if slot not in planet_remaining:
                    planet_remaining[slot] = _planet_cargo_base(
                        plan, planet, planet_code
                    )
                ship_now = getattr(entry.ship, attr)
                granted = max(0, min(amount, ship_now))
                if granted <= 0:
                    continue
                planet_remaining[slot] += granted
                unload.pop(key, None)
                record(
                    TrnCommand.words(ship_code, ship.ship_id, ship_now - granted),
                    summary=(
                        f"ship {ship.ship_id}: cargo 0x{ship_code:02X} "
                        f"-> {ship_now - granted}"
                    ),
                    reason=(
                        "beam cargo down by setting both sides of the "
                        "transfer; the plain 0x08 unload is not debited"
                    ),
                    rule_ref=["heuristic:unload-cargo", "mech:cargo"],
                    inputs=decision_inputs(
                        ship.ship_id,
                        {
                            "ship": ship.ship_id,
                            "planet": planet.id,
                            **({"fuel": fuel} if fuel is not None else {}),
                        },
                    ),
                    alternatives=[
                        {
                            "option": "keep the cargo on board",
                            "why_not": "the planet can use it and the ship stays lighter",
                        }
                    ],
                )
                record(
                    TrnCommand.long(
                        planet_code, planet.id, planet_remaining[slot]
                    ),
                    summary=(
                        f"planet {planet.id}: cargo 0x{planet_code:02X} "
                        f"= {planet_remaining[slot]}"
                    ),
                    reason=(
                        "the planet receives exactly the cargo the ship "
                        "gives up, so nothing is materialized"
                    ),
                    rule_ref=["heuristic:unload-cargo", "mech:cargo"],
                    inputs=decision_inputs(
                        ship.ship_id,
                        {"ship": ship.ship_id, "planet": planet.id},
                    ),
                )
        if any(unload.values()):
            record(
                TrnCommand.words(
                    0x08,
                    ship.ship_id,
                    0,
                    unload.get("T", 0),
                    unload.get("D", 0),
                    unload.get("M", 0),
                    unload.get("Col", 0),
                    unload.get("S", 0),
                    ship.unload_planet,
                ),
                summary=(
                    f"ship {ship.ship_id}: unload at planet "
                    f"{ship.unload_planet}"
                ),
                reason=(
                    "the ship is in orbit of a known planet; dropping the "
                    "cargo there feeds its economy while the ship keeps fuel"
                ),
                rule_ref=["heuristic:unload-cargo", "mech:cargo"],
                inputs=decision_inputs(
                    ship.ship_id,
                    {
                        "ship": ship.ship_id,
                        "planet": ship.unload_planet,
                        **({"fuel": fuel} if fuel is not None else {}),
                    },
                ),
            )

    # Alchemy hulls (HULLFUNC): the conversion is permanent, so the ship
    # only needs to stay at a planet, keep its supplies (the input) and give
    # the produced minerals back.  Paired ship/planet orders keep PHost from
    # flagging the transfer as materialized.
    if world is not None:
        for entry in world.owned_ships:
            if not hull_has_function(entry.hull, FUNC_ALCHEMY):
                continue
            planet = world.own_planet_at(entry.position)
            if planet is None:
                continue
            ship_now = entry.ship
            for key, (ship_code, planet_code, attr) in _UNLOAD_FIELDS.items():
                if key == "S":
                    continue  # supplies are the alchemy input
                amount = getattr(ship_now, attr)
                if amount <= 0:
                    continue
                slot = (planet.id, planet_code)
                if slot not in planet_remaining:
                    planet_remaining[slot] = _planet_cargo_base(
                        plan, planet, planet_code
                    )
                planet_remaining[slot] += amount
                record(
                    TrnCommand.words(ship_code, entry.id, 0),
                    summary=(
                        f"alchemy {entry.id}: give {key} {amount} to "
                        f"planet {planet.id}"
                    ),
                    reason=(
                        "the alchemy ship returns the minerals it produced "
                        "so its hold stays free for supplies"
                    ),
                    rule_ref=["heuristic:alchemy-cargo", "mech:cargo"],
                    inputs=decision_inputs(
                        entry.id, {"ship": entry.id, "planet": planet.id}
                    ),
                )
                record(
                    TrnCommand.long(
                        planet_code, planet.id, planet_remaining[slot]
                    ),
                    summary=(
                        f"planet {planet.id}: cargo 0x{planet_code:02X} "
                        f"= {planet_remaining[slot]}"
                    ),
                    reason="the planet receives exactly the unloaded cargo",
                    rule_ref=["heuristic:alchemy-cargo", "mech:cargo"],
                )
            capacity = HULLS[entry.hull].cargo if entry.hull in HULLS else 0
            used = ship_now.eleS + ship_now.col
            room = max(0, capacity - used)
            slot = (planet.id, 0x1E)
            if slot not in planet_remaining:
                # Load from the stock the previous ships of this pass left
                # behind: two alchemy hulls at one planet used to ask for a
                # full hold each, so together they overdrew it and PHost
                # materialized the missing supplies (RED turn).
                planet_remaining[slot] = _planet_cargo_base(
                    plan, planet, 0x1E
                )
            supplies_left = planet_remaining[slot]
            amount = min(room, max(0, supplies_left - 200))
            if amount > 0:
                planet_remaining[slot] -= amount
                record(
                    TrnCommand.words(0x0F, entry.id, ship_now.eleS + amount),
                    summary=(
                        f"alchemy {entry.id}: load {amount} supplies at "
                        f"planet {planet.id}"
                    ),
                    reason=(
                        "alchemy converts supplies into minerals; keep the "
                        "hull supplied and parked"
                    ),
                    rule_ref=["heuristic:alchemy-cargo", "mech:hullfunc"],
                    inputs=decision_inputs(
                        entry.id,
                        {
                            "ship": entry.id,
                            "planet": planet.id,
                            "supplies": ship_now.eleS,
                        },
                    ),
                )
                record(
                    TrnCommand.long(0x1E, planet.id, planet_remaining[slot]),
                    summary=(
                        f"planet {planet.id}: supplies 0x1E = "
                        f"{planet_remaining[slot]}"
                    ),
                    reason="the planet gives exactly the loaded supplies",
                    rule_ref=["heuristic:alchemy-cargo", "mech:cargo"],
                )
            if entry.id in excluded:
                # FIX-05: expansion/military already writes this hull's
                # mission/speed/waypoint; the alchemy hold must not override
                # it as a second order.  The cargo conversion above stays.
                continue
            record(
                TrnCommand.words(0x02, entry.id, 0),
                summary=f"alchemy {entry.id}: warp 0",
                reason="the alchemy hull works while parked at the planet",
                rule_ref=["heuristic:alchemy-hold"],
                alternatives=[
                    {"option": "fly away", "why_not": "the conversion needs orbit"}
                ],
                kind=BOOKKEEPING_KIND,
            )
            if ship_now.xWay or ship_now.yWay:
                record(
                    TrnCommand.words(0x03, entry.id, 0, 0),
                    summary=f"alchemy {entry.id}: clear waypoint",
                    reason="a stale waypoint would fly the converter away",
                    rule_ref=["heuristic:alchemy-hold"],
                    kind=BOOKKEEPING_KIND,
                )
            fcode, fcode_reason = _alchemy_fcode(planet, plan, military)
            if fcode is not None and ship_now.fcode != fcode:
                record(
                    TrnCommand.chars(0x01, entry.id, fcode),
                    summary=(
                        f"alchemy {entry.id}: friendly code "
                        f"{fcode.decode('ascii')}"
                    ),
                    reason=fcode_reason,
                    rule_ref=[
                        "heuristic:alchemy-fcode",
                        "mech:friendly-code",
                        "mech:hullfunc",
                    ],
                    inputs=decision_inputs(
                        entry.id,
                        {
                            "ship": entry.id,
                            "planet": planet.id,
                            "tritanium": planet.mined("T"),
                            "duranium": planet.mined("D"),
                            "molybdenum": planet.mined("M"),
                        },
                    ),
                )
            record(
                TrnCommand.words(0x04, entry.id, MISSION_GATHER_SUPPLIES),
                summary=f"alchemy {entry.id}: gather supplies",
                reason=(
                    "the alchemy hull converts the supplies it beams up; "
                    "the gather mission keeps the hold fed instead of "
                    "holding in orbit"
                ),
                rule_ref=["heuristic:alchemy-gather", "mech:hullfunc"],
                alternatives=[
                    {
                        "option": "hold with mission 0",
                        "why_not": "nothing would refill the supplies the "
                        "conversion consumes",
                    }
                ],
            )
    return commands


#: Planet cargo order codes and the RST/planet attribute they set.
_PLANET_CARGO_ATTR = {
    0x19: "N",
    0x1A: "T",
    0x1B: "D",
    0x1C: "M",
    0x1D: "colonists",
    0x1E: "supplies",
    0x1F: "credits",
}

#: Ship cargo orders and the planet cargo code they move cargo into/out of.
_SHIP_CARGO_PLANET = {
    0x0B: (0x19, "eleN"),   # fuel
    0x0C: (0x1A, "eleT"),   # tritanium
    0x0D: (0x1B, "eleD"),   # duranium
    0x0E: (0x1C, "eleM"),   # molybdenum
    0x0F: (0x1E, "eleS"),   # supplies
    0x10: (0x1D, "col"),    # colonists
    0x12: (0x1F, "cash"),   # credits
}
_PLANET_CARGO_CODES = frozenset(_PLANET_CARGO_ATTR)


def _planet_cargo_rst(planet, code: int) -> int:
    """Cargo of one planet in the RST, by planet cargo order code."""
    attribute = _PLANET_CARGO_ATTR.get(code)
    if attribute is None or planet is None:
        return 0
    if attribute == "colonists":
        return int(planet.colonists)
    if attribute == "supplies":
        return int(planet.supplies)
    if attribute == "credits":
        return int(planet.credits)
    return int(planet.mined(attribute))


def _merge_planet_cargo(
    plan: TurnPlan, commands: list[TrnCommand], decisions=None
) -> list[TrnCommand]:
    """Collapse all planet cargo orders into one absolute value per planet.

    Every planner writes ``0x19..0x1F`` as "leave this much on the planet",
    each computed from the same starting stock: the economy plan already
    includes its own payments, the military plan starts from that value, and
    every ship transfer is a delta.  Because the orders are absolute and
    last-wins, a later planner used to erase an earlier transfer (PHost
    reported cargo "vanished"/"materialized" and ignored the turn with a Red
    Alert).  Here the final stock is rebuilt from the RST value plus every
    payment and transfer, and exactly one order per planet and code is sent.

    A planet order is a dump value, though: PHost can apply it before the
    ship transfers of the same turn.  Loads are therefore capped so the
    order never leaves less cargo on the planet than the ships take (see
    the trim below); the remainder is loaded on a later turn.
    """
    world = plan.world
    economy = plan.economy
    start: dict[tuple[int, int], int] = {}
    values: dict[tuple[int, int], int] = {}

    def ensure(planet_id: int, code: int) -> tuple[int, int]:
        key = (planet_id, code)
        if key not in start:
            planet = world.planet(planet_id)
            start[key] = _planet_cargo_rst(planet, code)
            values[key] = (
                _planet_cargo_base(economy, planet, code)
                if planet is not None
                else 0
            )
        return key

    for planet in world.owned_planets:
        for code in _PLANET_CARGO_CODES:
            ensure(planet.id, code)

    # Military builds pay from the economy plan's balance and keep a running
    # total, so the smallest absolute value per key is the final one.
    build_cargo: dict[tuple[int, int], int] = {}
    for build in getattr(plan.military, "builds", ()):
        for code, value in getattr(build, "cargo", {}).items():
            if code not in _PLANET_CARGO_CODES:
                continue
            key = ensure(build.planet_id, code)
            if key not in build_cargo or value < build_cargo[key]:
                build_cargo[key] = value
    for key, final in build_cargo.items():
        economy_value = values[key]
        values[key] = max(0, economy_value - max(0, economy_value - final))

    # Ship cargo orders carry the other half of every transfer.  A ship may
    # get several orders for one field, so only the net change from the RST
    # value counts.
    transfers: dict[tuple[int, str], list[int]] = {}
    for command in commands:
        mapping = _SHIP_CARGO_PLANET.get(command.code)
        if mapping is None:
            continue
        planet_code, attribute = mapping
        entry = world.ships.get(command.target_id)
        if entry is None:
            continue
        if len(command.payload) >= 4:
            new = int.from_bytes(command.payload[:4], "little")
        elif command.params:
            new = int(command.params[0])
        else:
            continue
        key = (command.target_id, attribute)
        if key not in transfers:
            transfers[key] = [
                int(getattr(entry.ship, attribute, 0) or 0),
                new,
                planet_code,
            ]
        else:
            transfers[key][1] = new

    # Resolve the planet of every transfer once.  Cargo transfers only happen
    # at own planets: a colony ship landing on a free world sets its hold to
    # zero too, but PHost consumes that cargo with the colonize mission and
    # no planet order is involved.
    planned: list[tuple[tuple[int, str], list[int], object]] = []
    for transfer_key, transfer in transfers.items():
        entry = world.ships.get(transfer_key[0])
        planet = (
            world.own_planet_at(entry.position) if entry is not None else None
        )
        planned.append((transfer_key, transfer, planet))

    # Two hulls can be told to load more than the planet holds (two alchemy
    # ships each filling their hold from one world).  PHost then creates the
    # missing cargo -- "kt supplies materialized on planet N" -- and drops
    # the whole turn as RED.  Trim the loads to the available stock and lower
    # the matching ship orders so the host never has to create cargo.
    #
    # The planet order is also a "dump" value: PHost may apply it before the
    # ship transfers (CargoDump runs before CargoTransfer for transfers that
    # were not resolved during turn processing).  When that happens the ship
    # can only take what the order leaves behind, so a load that consumes the
    # whole stock overdraws the planet ("kt neutronium vanished on planet N"
    # followed by "... materialized on ship S", Red Alert).  Keep at least as
    # much on the planet as the ships take: with ``order = stock - load`` the
    # safe maximum is half the stock.  Loads above that are delayed to the
    # next turn, never lost.
    ship_code_of = {
        attribute: code
        for code, (_planet_code, attribute) in _SHIP_CARGO_PLANET.items()
    }
    # C0+A1 (spec 3.7): in enforce a tanker/receiver pair keeps its fuel.
    # Shadow/off keep the old trim exactly.
    ledger = getattr(plan.military, "ledger", None)
    reserve_pair_fuel = (
        ledger is not None and getattr(ledger, "mode", "off") == "enforce"
    )
    # Only real ship-to-ship halves are set aside; a planet load that still
    # carries a pair tag (fuel_load_tasks) must go through the normal
    # aggregate and write its matching 0x19.
    balanced_halves = (
        _balanced_fuel_halves(plan, commands) if reserve_pair_fuel else set()
    )

    loads: dict[tuple[int, int], int] = {}
    for transfer_key, transfer, planet in planned:
        if planet is None:
            continue
        delta = transfer[1] - transfer[0]
        if delta > 0:
            if (
                reserve_pair_fuel
                and transfer_key[1] == "eleN"
                and transfer_key[0] in balanced_halves
            ):
                # The receiving half of a 0x0B transfer does not take fuel
                # from the planet: counting it would over-trim real loads.
                continue
            key = ensure(planet.id, transfer[2])
            loads[key] = loads.get(key, 0) + delta
    trimmed: list[tuple[int, int, int, int]] = []
    for key, total in sorted(loads.items()):
        safe = max(0, values[key]) // 2
        excess = total - safe
        if excess <= 0:
            continue
        candidates = [
            (transfer_key, transfer)
            for transfer_key, transfer, planet in planned
            if planet is not None
            and planet.id == key[0]
            and transfer[2] == key[1]
            and transfer[1] > transfer[0]
        ]
        for (ship_id, attribute), transfer in sorted(
            candidates, key=lambda item: item[0][0], reverse=True
        ):
            if excess <= 0:
                break
            old, new, _planet_code = transfer
            floor = old
            if (
                reserve_pair_fuel
                and attribute == "eleN"
                and ship_id in balanced_halves
            ):
                # Never trim a balanced ship-to-ship half: the tanker's
                # matching decrease is what balances the order.
                continue
            cut = min(new - floor, excess)
            if cut <= 0:
                continue
            transfer[1] = new - cut
            excess -= cut
            ship_code = ship_code_of.get(attribute)
            if ship_code is None:
                continue
            # The ship order value is absolute and last-wins: lowering the
            # last order is exactly the load the host will see.
            for command in reversed(commands):
                if (
                    command.code == ship_code
                    and command.target_id == ship_id
                ):
                    size = len(command.payload) or 2
                    command.payload = transfer[1].to_bytes(size, "little")
                    break
            trimmed.append((ship_id, ship_code, new, transfer[1]))

    if decisions is not None and trimmed:
        for decision in decisions:
            actor = decision.actor or {}
            if actor.get("kind") != "ship":
                continue
            for ship_id, ship_code, old_value, new_value in trimmed:
                if (
                    decision.command.get("code") == ship_code
                    and actor.get("id") == ship_id
                    and decision.command.get("value") == old_value
                ):
                    decision.command["value"] = new_value
                    decision.reason = (
                        (decision.reason + " ")
                        if decision.reason
                        else ""
                    ) + (
                        "the planet order can be applied before this load, "
                        "so it is capped to leave enough cargo on the planet "
                        "and keep the turn out of RED"
                    )

    # In enforce the transfers of one (planet, field) are applied at once:
    # applying them one by one is order-dependent (a load before its unload
    # clamps to zero and the later unload then dumps phantom cargo).  The
    # aggregate is the base plus the net delta, floored at zero, so an
    # absolute order can never exceed the planet stock plus what the ships
    # bring in -- exactly the cap that keeps PHost from materializing cargo.
    aggregate: dict[tuple[int, int], int] | None = (
        {} if reserve_pair_fuel else None
    )
    base: dict[tuple[int, int], int] = {}
    for (ship_id, attribute), (old, new, planet_code) in transfers.items():
        delta = new - old
        if not delta:
            continue
        if reserve_pair_fuel and attribute == "eleN":
            if ship_id in balanced_halves:
                # A same-race 0x0B transfer moves fuel ship -> ship: the
                # planet neither gives nor takes it.  Applying the halves
                # one by one is order-dependent (the clamp of the first one
                # can eat the other) and used to create a phantom 0x19 dump
                # larger than the planet stock (materialized neutronium,
                # RED turn).  Skip both halves, like the receiver above.
                continue
        entry = world.ships.get(ship_id)
        if entry is None:
            continue
        planet = world.own_planet_at(entry.position)
        if planet is None:
            continue
        key = ensure(planet.id, planet_code)
        if aggregate is not None:
            base.setdefault(key, values[key])
            aggregate[key] = aggregate.get(key, 0) - delta
        else:
            values[key] = max(0, values[key] - delta)
    if aggregate is not None:
        for key, net in aggregate.items():
            values[key] = max(0, base.get(key, 0) + net)

    merged: list[TrnCommand] = []
    for (planet_id, code), value in sorted(values.items()):
        value = max(0, value)
        if value == start.get((planet_id, code)):
            # Payments and transfers cancel out: no order is needed.
            continue
        merged.append(TrnCommand.long(code, planet_id, value))

    kept = [cmd for cmd in commands if cmd.code not in _PLANET_CARGO_CODES]
    kept.extend(merged)

    if decisions is not None:
        chosen: dict[tuple[int, int], object] = {}
        for decision in decisions:
            code = decision.command.get("code")
            if code not in _PLANET_CARGO_CODES:
                continue
            actor = decision.actor or {}
            if actor.get("kind") != "planet":
                continue
            chosen[(int(actor.get("id", 0)), int(code))] = decision
        decisions[:] = [
            decision
            for decision in decisions
            if decision.command.get("code") not in _PLANET_CARGO_CODES
            or (decision.actor or {}).get("kind") != "planet"
        ]
        for command in merged:
            key = (command.target_id, command.code)
            value = int.from_bytes(command.payload[:4], "little")
            previous = chosen.get(key)
            if previous is not None:
                previous.command["value"] = value
                previous.summary = (
                    f"planet {command.target_id}: cargo "
                    f"0x{command.code:02X} = {value}"
                )
                previous.reason = (
                    "final cargo after every build payment and cargo "
                    "transfer of this turn"
                )
                previous.kind = BOOKKEEPING_KIND
                decisions.append(previous)
            else:
                _record(
                    decisions,
                    command,
                    turn=world.turn,
                    race=world.player,
                    summary=(
                        f"planet {command.target_id}: cargo "
                        f"0x{command.code:02X} = {value}"
                    ),
                    reason=(
                        "final cargo after every build payment and cargo "
                        "transfer of this turn"
                    ),
                    rule_ref=["mech:cargo", "heuristic:pay-builds"],
                    kind=BOOKKEEPING_KIND,
                )
    return kept


def _word_value(command) -> int | None:
    """First little-endian word of a word order, or ``None``."""
    if not command.params:
        return None
    return int(command.params[0])


def _long_value(command) -> int | None:
    """32-bit value of a long order, or ``None``."""
    value = command.long_param
    return int(value) if value is not None else None


def _production_built(commands, world: World, code: int, attr: str) -> int:
    """How many structures of one kind the final orders really add."""
    built = 0
    for command in commands:
        if command.code != code:
            continue
        planet = world.planet(command.target_id)
        current = int(getattr(planet, attr)) if planet is not None else 0
        value = _word_value(command)
        if value is not None and value > current:
            built += value - current
    return built


def _final_planet_cargo(plan: TurnPlan) -> dict[tuple[int, int], int]:
    """Planet cargo after every order of the turn (absolute, last wins)."""
    values: dict[tuple[int, int], int] = {}
    for planet in plan.world.owned_planets:
        for code in _PLANET_CARGO_CODES:
            values[(planet.id, code)] = _planet_cargo_rst(planet, code)
    for command in plan.commands:
        if command.code not in _PLANET_CARGO_CODES:
            continue
        value = _long_value(command)
        if value is not None:
            values[(command.target_id, command.code)] = value
    return values


def _final_ship_fuel(plan: TurnPlan) -> dict[int, int]:
    """Fuel per owned ship after the planned loads (last order wins)."""
    fuel = {
        entry.id: int(entry.ship.eleN) for entry in plan.world.owned_ships
    }
    for command in plan.commands:
        if command.code != 0x0B:
            continue
        value = _word_value(command)
        if value is not None:
            fuel[command.target_id] = value
    return fuel


def _ships_built(plan: TurnPlan) -> dict[str, int]:
    """Hulls ordered this turn, by hull name."""
    built: dict[str, int] = {}
    for build in plan.military.builds:
        if not getattr(build, "order_hull", True):
            continue
        spec = HULLS.get(build.hull)
        name = spec.name if spec is not None else f"hull {build.hull}"
        built[name] = built.get(name, 0) + 1
    return dict(sorted(built.items()))


def _planets_colonized(plan: TurnPlan) -> int:
    """Free worlds the expansion plan sends colonists to this turn."""
    if plan.expansion is None:
        return 0
    targets: set[int] = set()
    for mission in plan.expansion.missions:
        planet = plan.world.planet(mission.target_planet_id)
        if (
            planet is not None
            and planet.owner == 0
            and mission.colonists > 0
        ):
            targets.add(mission.target_planet_id)
    return len(targets)


def _colonists_sent(plan: TurnPlan) -> int:
    """Colonists loaded onto ships this turn (final 0x10 orders vs the RST)."""
    loaded: dict[int, int] = {}
    for command in plan.commands:
        if command.code != 0x10:
            continue
        value = _word_value(command)
        if value is not None:
            loaded[command.target_id] = value
    sent = 0
    for ship_id, value in loaded.items():
        entry = plan.world.ships.get(ship_id)
        current = int(entry.ship.col) if entry is not None else 0
        if value > current:
            sent += value - current
    return sent


def _tech_levels(plan: TurnPlan) -> dict[str, dict[str, int]]:
    """Tech levels per owned base after the planned orders."""
    names = {
        0x29: "engines",
        0x2A: "hulls",
        0x2B: "weapons",
        0x36: "torpedoes",
    }
    levels = {
        str(base.baseID): {
            "hulls": int(base.Htech),
            "weapons": int(base.Wtech),
            "torpedoes": int(base.Ttech),
            "engines": int(base.Etech),
        }
        for base in plan.world.owned_bases
    }
    for command in plan.commands:
        name = names.get(command.code)
        if name is None:
            continue
        key = str(command.target_id)
        if key not in levels:
            continue
        value = _word_value(command)
        if value is not None:
            levels[key][name] = value
    return {base: levels[base] for base in sorted(levels, key=int)}


#: Roles counted as freighters in the turn summary.
_FREIGHTER_ROLES = frozenset({"freighter", "transport"})


def _ledger_summary(ledger) -> dict:
    """Census of the ledger plus this turn's violations, each counted once.

    ``census`` counts the ships whose current intent event is a violation;
    ``violations`` holds the transient problems of ``reconcile``/``verify``.
    Most reconcile hits appear in both, so an intent is only counted when
    the violation list does not already explain it (same ship and event).
    """
    summary = ledger.census()
    counts = dict(summary.get("violations") or {})
    transient = ledger.violations()
    explained = {
        (int(item.get("ship", 0)), str(item.get("event", "") or ""))
        for item in transient
    }
    for intent in ledger.ships.values():
        event = str(intent.event or "")
        if event in counts and (intent.ship_id, event) in explained:
            counts[event] = max(0, counts[event] - 1)
    for item in transient:
        event = str(item.get("event", "") or "")
        if event:
            counts[event] = counts.get(event, 0) + 1
    summary["violations"] = {
        event: count for event, count in sorted(counts.items()) if count
    }
    return summary


def turn_summary(plan: TurnPlan) -> Decision:
    """One record per turn and race: what the bot actually did.

    Every number is read back from the final orders and plans of the turn
    (never guessed), so the decision log is a metric source on its own:
    production, hulls ordered, colonies, colonists sent, fleet fuel and
    composition, remaining credits/supplies and base tech levels.
    """
    world = plan.world
    commands = plan.commands
    cargo = _final_planet_cargo(plan)
    credits = sum(
        cargo.get((planet.id, 0x1F), 0) for planet in world.owned_planets
    )
    supplies = sum(
        cargo.get((planet.id, 0x1E), 0) for planet in world.owned_planets
    )
    fuel_on_ships = sum(_final_ship_fuel(plan).values())
    dry_ships, _owned = fleet_fuel_state(world)
    warships = freighters = 0
    for entry in world.owned_ships:
        if classify_ship(entry.ship).role in _FREIGHTER_ROLES:
            freighters += 1
        else:
            warships += 1
    ships_built = _ships_built(plan)
    ships_ordered = sum(ships_built.values())
    base_builds = sum(1 for command in commands if command.code == 0x35)
    factories_built = _production_built(commands, world, 0x17, "factories")
    mines_built = _production_built(commands, world, 0x16, "mines")
    defense_built = _production_built(commands, world, 0x18, "defposts")
    planets_colonized = _planets_colonized(plan)
    colonists_sent = _colonists_sent(plan)
    tech_levels = _tech_levels(plan)
    tech_total = sum(
        level for base in tech_levels.values() for level in base.values()
    )
    contract_violations = (
        getattr(getattr(plan, "military", None), "contract_violations", []) or []
    )
    inputs = {
        "factories_built": factories_built,
        "mines_built": mines_built,
        "defense_built": defense_built,
        "ships_built": ships_built,
        "base_builds": base_builds,
        "planets_colonized": planets_colonized,
        "colonists_sent": colonists_sent,
        "dry_ships": dry_ships,
        "warships": warships,
        "freighters": freighters,
        "credits": credits,
        "supplies": supplies,
        "fuel_on_ships": fuel_on_ships,
        "tech_levels": tech_levels,
        "contract_violations": len(contract_violations),
        "contract_violation_details": [
            {
                "ship_id": int(item.get("ship_id", 0) or 0),
                "contract_role": str(item.get("contract_role", "") or ""),
                "task_role": str(item.get("task_role", "") or ""),
                "mission": int(item.get("mission", 0) or 0),
                "reason": str(item.get("reason", "") or ""),
            }
            for item in contract_violations
            if isinstance(item, dict)
        ],
    }
    # Convergence keys appear only when the audit ran (not in ``off`` mode),
    # so old and off-mode archives never show misleading zeroes.
    if plan.convergence is not None:
        payload = plan.convergence.to_dict()
        for key in (
            "commands_total",
            "commands_converged",
            "command_convergence_pct",
            "obligations_required",
            "obligations_fulfilled",
            "obligation_coverage_pct",
            "orphan_commands",
            "unmet_obligations",
        ):
            inputs[key] = payload[key]
    reason = (
        f"turn summary: {factories_built} factories, {mines_built} mines, "
        f"{defense_built} defence, {ships_ordered} ships, "
        f"{base_builds} base builds, {planets_colonized} colonies, "
        f"{colonists_sent} colonists, {dry_ships} dry, {warships} warships, "
        f"{freighters} freighters, {credits} credits, {supplies} supplies, "
        f"{fuel_on_ships} fuel, {tech_total} tech"
    )
    # C0+A1 (spec 6.2): per-turn census of the intent ledger, so probes get
    # owner/status counts even for ships without a command.  ``off`` has no
    # ledger and the summary keeps its old shape.  The violations are read,
    # not drained: ``_save_intent_ledger`` drains them once after the summary.
    ledger = getattr(getattr(plan, "military", None), "ledger", None)
    task: dict = {}
    if ledger is not None and getattr(ledger, "mode", "off") != "off":
        task = _ledger_summary(ledger)
    return Decision(
        turn=world.turn,
        race=world.player,
        actor={"kind": "empire", "id": world.player},
        command={"code": 0, "name": "turn-summary"},
        summary="turn summary",
        reason=reason,
        rule_ref=["mech:turn-summary"],
        inputs=inputs,
        confidence=1.0,
        kind=TURN_SUMMARY_KIND,
        task=task,
    )


def _economy_cargo(ship) -> bool:
    """True when an economy ship plan moves cargo instead of only holding."""
    unload = getattr(ship, "unload", None) or {}
    return any(int(amount) > 0 for amount in unload.values())


def _economy_summary(ship) -> str:
    """One-line description of an economy ship plan for the decision log."""
    amounts = ", ".join(
        f"{key} {int(amount)}"
        for key, amount in sorted(
            (getattr(ship, "unload", None) or {}).items()
        )
        if int(amount) > 0
    )
    planet = getattr(ship, "unload_planet", 0)
    if amounts:
        return f"unload {amounts} at planet {planet} and hold"
    return f"hold at planet {planet}"


def _append_alternative(decisions, ship_id: int, alternative: dict) -> None:
    """Attach a rejected order to the winning mission record of *ship_id*.

    The loser must not be written as a second TRN command (FIX-05); the
    decision log of the winner is the only place it may appear.
    """
    records = [
        decision
        for decision in decisions
        if (decision.actor or {}).get("kind") == "ship"
        and (decision.actor or {}).get("id") == ship_id
    ]
    if not records:
        return
    target = next(
        (record for record in records if record.command.get("code") == 0x04),
        records[-1],
    )
    target.alternatives.append(alternative)


#: TRN order codes that address a ship (same range as ``command_actor``).
_SHIP_COMMAND_CODES = frozenset(range(0x01, 0x13))


def _ship_command_ids(commands) -> set[int]:
    """Ship ids addressed by at least one ship order."""
    return {
        command.target_id
        for command in commands
        if command.code in _SHIP_COMMAND_CODES
    }


def _economy_intents(
    ledger,
    commands,
    *,
    turn: int,
    economy_by_ship: dict,
    excluded: set[int],
    military_tasks,
) -> None:
    """Keep ``owner=economy`` intents in sync with the final orders.

    Called after ``_merge_planet_cargo`` (spec 3.7): an economy hull that no
    longer has an order is released, and an economy order without a military
    task is claimed so idle cannot take the hull back next turn.  Only the
    ledger changes; the command list is never touched here.
    """
    commanded = _ship_command_ids(commands)
    economy_ids = {
        ship_id for ship_id in economy_by_ship if ship_id not in excluded
    } & commanded
    for ship_id in sorted(ledger.ships):
        intent = ledger.ships[ship_id]
        if intent.owner != "economy" or intent.status == "released":
            continue
        if ship_id not in economy_ids:
            ledger.release(
                ship_id,
                turn=turn,
                reason="economy no longer commands the hull",
            )
    military_ids = {task.ship_id for task in military_tasks}
    missions = {
        command.target_id: command.params[0]
        for command in commands
        if command.code == 0x04 and command.params
    }
    for ship_id in sorted(economy_ids - military_ids):
        intent = ledger.ships.get(ship_id)
        if intent is not None and intent.owner == "economy":
            # Already persisted by a previous claim/preempt; claiming again
            # would only flood the event ring with one entry per ship/turn.
            continue
        ship = economy_by_ship.get(ship_id)
        ledger.claim_economy(
            ship_id,
            turn=turn,
            mission=missions.get(ship_id, 0),
            target_id=int(getattr(ship, "unload_planet", 0) or 0),
            reason=_economy_summary(ship) if ship is not None else "",
        )


def _attach_economy_decisions(ledger, decisions) -> None:
    """Copy the economy intent record onto its mission/speed/waypoint decisions.

    Spec 6.2: the ledger event is written on the commands that change what a
    ship does, including the economy order that took the hull from a
    military task.  The command itself is never touched.
    """
    if decisions is None:
        return
    for decision in decisions:
        actor = decision.actor or {}
        if actor.get("kind") != "ship" or decision.task:
            continue
        if decision.command.get("code") not in (0x02, 0x03, 0x04):
            continue
        intent = ledger.ships.get(int(actor.get("id", 0) or 0))
        if intent is None or intent.owner != "economy":
            continue
        decision.task = intent.task_record()


def _pair_half(task, intent=None) -> tuple[str, str]:
    """``(pair_id, pair_role)`` of a task/intent; empties if not a pair half.

    The final task is authoritative (T3 writes pair_id/pair_role on both
    sides); the intent is the fallback for hulls without a task this turn.
    A bare ``fuel_give``/``fuel_target`` still marks the half when an old
    task predates the pair fields.
    """
    pair_id = str(getattr(task, "pair_id", "") or "")
    pair_role = str(getattr(task, "pair_role", "") or "")
    if not pair_role:
        if getattr(task, "fuel_give", None) is not None:
            pair_role = "giver"
        elif getattr(task, "fuel_target", None) is not None:
            pair_role = "receiver"
    if intent is not None:
        pair_id = pair_id or str(getattr(intent, "pair_id", "") or "")
        pair_role = pair_role or str(getattr(intent, "pair_role", "") or "")
    return pair_id, pair_role


def _pair_maps(plan: TurnPlan, ledger):
    """Per-ship pair info of the final tasks plus the ledger intents."""
    tasks = {
        task.ship_id: task for task in getattr(plan.military, "tasks", ()) or ()
    }
    intents = ledger.ships if ledger is not None else {}

    def pair_of(ship_id: int) -> tuple[str, str]:
        return _pair_half(tasks.get(ship_id), intents.get(ship_id))

    return tasks, pair_of


def _balanced_fuel_halves(plan: TurnPlan, commands) -> set[int]:
    """Ship ids whose 0x0B order is half of a balanced ship-to-ship transfer.

    A pair tag alone is not a transfer: ``fuel_load_tasks`` can load fuel
    from a planet on a hull that still carries its pair id/role.  Only a
    positive 0x0B (receiver) matched by a negative 0x0B (giver) of the same
    pair and the same amount counts; a lone planet load never does.
    """
    rst_fuel = {
        entry.id: int(entry.ship.eleN) for entry in plan.world.owned_ships
    }
    orders: dict[int, int] = {}
    for command in commands:
        if command.code == 0x0B and command.params:
            orders[command.target_id] = int(command.params[0])
    increases = {
        ship_id: value - rst_fuel.get(ship_id, 0)
        for ship_id, value in orders.items()
        if value > rst_fuel.get(ship_id, 0)
    }
    decreases = {
        ship_id: rst_fuel.get(ship_id, 0) - value
        for ship_id, value in orders.items()
        if value < rst_fuel.get(ship_id, 0)
    }
    if not increases or not decreases:
        return set()
    ledger = getattr(plan.military, "ledger", None)
    tasks, pair_of = _pair_maps(plan, ledger)
    intents = ledger.ships if ledger is not None else {}
    by_pair: dict[str, list[tuple[int, int]]] = {}
    by_target: dict[int, list[tuple[int, int]]] = {}
    for ship_id, amount in decreases.items():
        pair_id, _pair_role = pair_of(ship_id)
        if pair_id:
            by_pair.setdefault(pair_id, []).append((ship_id, amount))
        task = tasks.get(ship_id)
        target = int(getattr(task, "target_id", 0)) if task is not None else 0
        if not target and ship_id in intents:
            target = int(intents[ship_id].target_id)
        if target:
            by_target.setdefault(target, []).append((ship_id, amount))
    balanced: set[int] = set()
    for ship_id, amount in increases.items():
        pair_id, _pair_role = pair_of(ship_id)
        candidates = list(by_pair.get(pair_id, ())) if pair_id else []
        candidates += [
            item for item in by_target.get(ship_id, ())
            if item not in candidates
        ]
        for giver_id, gave in candidates:
            if giver_id == ship_id or gave != amount:
                continue
            balanced.update((ship_id, giver_id))
            break
    return balanced


def _enforce_paired_fuel(
    plan: TurnPlan, commands: list[TrnCommand], decisions=None
) -> list[TrnCommand]:
    """Put back a lone half of a same-race 0x0B transfer (enforce only).

    ``task_commands`` already drops a half without its partner on the task
    list and ``_merge_planet_cargo`` reserves pair fuel, so this is the last
    check on the actual orders.  A ship that announces ``fuel_target`` or
    ``fuel_give`` but whose counterpart has no balanced 0x0B order gets its
    tank restored to the RST value: PHost would otherwise materialize (or
    lose) the difference and drop the turn.  Plain planet loads are left
    alone -- the matching planet order is their source.
    """
    ledger = getattr(plan.military, "ledger", None)
    if ledger is None or getattr(ledger, "mode", "off") != "enforce":
        return commands
    tasks = list(getattr(plan.military, "tasks", ()) or ())
    by_ship = {task.ship_id: task for task in tasks}
    orders: dict[int, TrnCommand] = {}
    for command in commands:
        if command.code == 0x0B and command.params:
            orders[command.target_id] = command
    if not orders:
        return commands
    rst_fuel = {
        entry.id: int(entry.ship.eleN) for entry in plan.world.owned_ships
    }
    balanced_halves = _balanced_fuel_halves(plan, commands)
    planet_orders: dict[int, int] = {}
    for command in commands:
        if command.code == 0x19 and command.payload:
            planet_orders[command.target_id] = int.from_bytes(
                command.payload[:4], "little"
            )

    def covered(ship_id: int, amount: int) -> bool:
        """True when the planet at *ship_id* can source a load of *amount*."""
        entry = plan.world.ships.get(ship_id)
        if entry is None:
            return False
        planet = plan.world.own_planet_at(entry.position)
        if planet is None:
            return False
        stock = max(0, planet.mined("N"))
        order = planet_orders.get(planet.id)
        if order is None:
            # No planet order yet: _merge_planet_cargo builds one from the
            # stock, so the load is only possible while the stock lasts.
            return stock >= amount
        return order + amount <= stock

    def restore(task, command, reason: str) -> None:
        current = rst_fuel.get(task.ship_id, 0)
        size = len(command.payload) or 2
        command.payload = current.to_bytes(size, "little")
        for decision in decisions or ():
            actor = decision.actor or {}
            if (
                decision.command.get("code") != 0x0B
                or actor.get("id") != task.ship_id
            ):
                continue
            decision.command["value"] = current
            decision.reason = (
                (decision.reason + " ") if decision.reason else ""
            ) + f"ledger: {reason}"
        # A single unbalanced half is a pending split, not a dead pair: keep
        # both sides (no cancel_pair/release here) and give them a finite
        # deadline.  T1's pair grace cancels a really stuck pair, and a
        # reconcile that finds both halves back restores it.
        turn = plan.world.turn
        pair_id, _pair_role = _pair_half(task, ledger.ships.get(task.ship_id))
        if pair_id:
            grace = max(1, int(getattr(ledger, "pair_grace", 2) or 2))
            for ship_id in sorted(ledger.ships):
                if ledger.ships[ship_id].pair_id != pair_id:
                    continue
                ledger.mark(
                    ship_id,
                    "pair_split",
                    deadline_turn=turn + grace,
                    reason=reason,
                    turn=turn,
                )
        elif task.ship_id in ledger.ships:
            grace = max(1, int(getattr(ledger, "hold_grace", 3) or 3))
            ledger.mark(
                task.ship_id,
                "pair_split",
                deadline_turn=turn + grace,
                reason=reason,
                turn=turn,
            )

    for task in tasks:
        command = orders.get(task.ship_id)
        if command is None:
            continue
        value = int(command.params[0])
        current = rst_fuel.get(task.ship_id, 0)
        if getattr(task, "fuel_target", None) is not None and value > current:
            giver = next(
                (
                    other
                    for other in tasks
                    if other.ship_id != task.ship_id
                    and getattr(other, "fuel_give", None) is not None
                    and int(getattr(other, "target_id", 0)) == task.ship_id
                ),
                None,
            )
            giver_order = (
                orders.get(giver.ship_id) if giver is not None else None
            )
            is_balanced = False
            if giver_order is not None:
                gave = rst_fuel.get(giver.ship_id, 0) - int(
                    giver_order.params[0]
                )
                took = value - current
                is_balanced = gave > 0 and gave == took
            if not is_balanced:
                restore(task, command, "receiving half without a giving half")
        elif getattr(task, "fuel_give", None) is not None and value < current:
            receiver = by_ship.get(int(getattr(task, "target_id", 0)))
            receiver_order = (
                orders.get(receiver.ship_id) if receiver is not None else None
            )
            is_balanced = False
            if receiver_order is not None:
                took = int(receiver_order.params[0]) - rst_fuel.get(
                    receiver.ship_id, 0
                )
                gave = current - value
                is_balanced = took > 0 and took == gave
            if not is_balanced:
                restore(task, command, "giving half without a receiving half")
        value = int(command.params[0])
        pair_id, pair_role = _pair_half(task, ledger.ships.get(task.ship_id))
        if (
            (pair_id or pair_role)
            and value > current
            and task.ship_id not in balanced_halves
            and not covered(task.ship_id, value - current)
        ):
            # A pair tag is not a transfer: a planet load must have a
            # planet source, otherwise PHost materializes the fuel.
            restore(task, command, "pair load without a planet source")
    return commands


def build_commands(
    plan: TurnPlan, *, decisions=None
) -> list[TrnCommand]:
    """All orders of a turn: economy, military, then merged cargo."""
    turn = plan.world.turn
    race = plan.world.player
    expansion_ships = (
        {mission.ship_id for mission in plan.expansion.missions}
        if plan.expansion is not None
        else set()
    )
    # Ships whose military task already unloads with the 0x08 order plus
    # paired debits (colony arrival, FIX-107) must not also be unloaded by
    # the economy's paired mechanism in the same turn.
    expansion_ships |= {
        task.ship_id
        for task in plan.military.tasks
        if getattr(task, "unload", None)
    }
    # FIX-05: one ship gets one mission/speed/waypoint per turn.  The economy
    # and the military planner may both want the same hull; the higher rank
    # wins (combat > refuel > economy cargo > hold/idle) and the losing job
    # is only logged as an alternative, never written as a second order.
    military_tasks = list(plan.military.tasks)
    economy_by_ship = {ship.ship_id: ship for ship in plan.economy.ships}
    # An alchemy hull parked over its own planet is doing economy work
    # (gather supplies, convert them), so it outranks a plain hold/idle
    # task the same way a cargo transfer does.
    alchemy_parked = {
        entry.id
        for entry in plan.world.owned_ships
        if hull_has_function(entry.hull, FUNC_ALCHEMY)
        and plan.world.own_planet_at(entry.position) is not None
    }
    excluded = set(expansion_ships)
    overridden_economy: dict[int, tuple] = {}
    overridden_military: dict[int, tuple] = {}
    # C0+A1: economy arbitration is recorded in the intent ledger (spec
    # 3.7).  ``off`` has no ledger and keeps the old code path untouched.
    ledger = getattr(plan.military, "ledger", None)
    intents_on = ledger is not None and getattr(ledger, "mode", "off") != "off"
    for task in military_tasks:
        economy_ship = economy_by_ship.get(task.ship_id)
        if (
            economy_ship is not None
            and task_rank(task) < TASK_RANK_CARGO
            and (
                _economy_cargo(economy_ship)
                or task.ship_id in alchemy_parked
            )
        ):
            # An economy cargo transfer (or the alchemy gather at its own
            # planet) outranks a plain hold/idle task.
            pair_id, pair_role = _pair_half(
                task,
                ledger.ships.get(task.ship_id) if intents_on else None,
            )
            if (
                (pair_id or pair_role)
                and intents_on
                and getattr(ledger, "mode", "") == "enforce"
            ):
                # I5 in enforce: never take one half of a pair.  The
                # military keeps both sides (and emits their balanced
                # orders); the economy offer is only logged.
                excluded.add(task.ship_id)
                overridden_economy[task.ship_id] = (task, economy_ship)
                continue
            overridden_military[task.ship_id] = (task, economy_ship)
            if intents_on:
                # Shadow only records the event/history; the command list
                # below is built exactly as without a ledger.
                ledger.preempt(
                    task.ship_id,
                    by="economy",
                    turn=turn,
                    reason=(
                        "economy cargo transfer: "
                        f"{_economy_summary(economy_ship)}"
                    ),
                )
            continue
        excluded.add(task.ship_id)
        if economy_ship is not None:
            overridden_economy[task.ship_id] = (task, economy_ship)
    kept_tasks = [
        task
        for task in military_tasks
        if task.ship_id not in overridden_military
    ]
    commands = (
        planet_commands(
            plan.economy,
            decisions=decisions,
            turn=turn,
            race=race,
            world=plan.world,
            military=plan.military,
        )
        + ship_commands(
            plan.economy,
            decisions=decisions,
            turn=turn,
            race=race,
            exclude_ships=excluded,
            world=plan.world,
            assignments=getattr(plan.military, "assignments", None),
            situation=getattr(plan.military, "situation", None),
            military=plan.military,
        )
        + military_commands(
            plan.military,
            decisions=decisions,
            turn=turn,
            race=race,
            tasks=kept_tasks,
        )
    )
    commands = _enforce_paired_fuel(plan, commands, decisions)
    commands = _merge_planet_cargo(plan, commands, decisions)
    if intents_on:
        _economy_intents(
            ledger,
            commands,
            turn=turn,
            economy_by_ship=economy_by_ship,
            excluded=excluded,
            military_tasks=military_tasks,
        )
        _attach_economy_decisions(ledger, decisions)
    if decisions is not None:
        for ship_id, (task, economy_ship) in sorted(
            overridden_economy.items()
        ):
            _append_alternative(
                decisions,
                ship_id,
                {
                    "option": _economy_summary(economy_ship),
                    "why_not": (
                        f"the {TASK_RANK_NAMES[task_rank(task)]} task "
                        f"(mission {task.mission} at warp {task.speed}) has "
                        "priority and one ship gets one mission/speed/"
                        "waypoint per turn"
                    ),
                },
            )
        for ship_id, (task, economy_ship) in sorted(
            overridden_military.items()
        ):
            _append_alternative(
                decisions,
                ship_id,
                {
                    "option": (
                        f"{task.role} #{ship_id}: mission {task.mission} "
                        f"at warp {task.speed}"
                    ),
                    "why_not": (
                        "the economy cargo transfer "
                        f"({_economy_summary(economy_ship)}) outranks a "
                        "hold/idle task and one ship gets one mission/speed/"
                        "waypoint per turn"
                    ),
                },
            )
        alchemy_ships = {
            entry.id
            for entry in plan.world.owned_ships
            if hull_has_function(entry.hull, FUNC_ALCHEMY)
        }
        for ship_id in sorted(alchemy_ships & excluded):
            _append_alternative(
                decisions,
                ship_id,
                {
                    "option": (
                        "park at the alchemy planet and convert supplies"
                    ),
                    "why_not": (
                        "another planner already owns this hull's mission/"
                        "speed/waypoint this turn"
                    ),
                },
            )
    return commands


def ensure_command_decisions(turn: TurnPlan) -> None:
    """Guarantee that every TRN command has at least one decision.

    The planners record a decision for every order they emit.  This safety
    net is for orders added elsewhere (or by a future planner that forgot):
    an unexplained order still gets an honest ``heuristic`` entry instead of
    silently disappearing from the log.
    """
    available: dict[tuple[int, int], int] = {}
    for decision in turn.decisions:
        key = (decision.command.get("code"), decision.actor.get("id"))
        available[key] = available.get(key, 0) + 1
    # C0+A1: the safety net can attach the ledger record of a ship order, so
    # a forgotten planner decision still carries task_id/owner/status.  With
    # no ledger (or ``off``) the record stays empty and the old shape holds.
    ledger = getattr(getattr(turn, "military", None), "ledger", None)
    intents_on = ledger is not None and getattr(ledger, "mode", "off") != "off"
    for command in turn.commands:
        key = (command.code, command.target_id)
        if available.get(key, 0):
            available[key] -= 1
            continue
        inputs: dict = {}
        actor = command_actor(command.code, command.target_id)
        task: dict = {}
        if actor["kind"] == "ship":
            if intents_on:
                task = ledger.task_record(command.target_id)
            entry = turn.world.ships.get(command.target_id)
            if entry is not None:
                ship = entry.ship
                inputs = {
                    "fuel": ship.eleN,
                    "speed": ship.warp,
                    "waypoint": (
                        (ship.xWay, ship.yWay)
                        if ship.xWay or ship.yWay
                        else None
                    ),
                }
                assignment = getattr(
                    turn.military, "assignments", {}
                ).get(command.target_id)
                if assignment is not None:
                    inputs["assigned_role"] = assignment.role
                situation = getattr(turn.military, "situation", None)
                if situation is not None:
                    inputs["situation"] = situation.ship_dict(
                        command.target_id
                    )
        turn.decisions.append(
            decision_for_command(
                command,
                turn=turn.world.turn,
                race=turn.world.player,
                summary=(
                    f"order 0x{command.code:02X} for #{command.target_id}"
                ),
                reason=(
                    "no planner reason was attached to this order; recorded "
                    "by the safety net so every TRN command has an entry"
                ),
                rule_ref=["heuristic:unexplained-command"],
                inputs=inputs,
                confidence=0.2,
                task=task,
            )
        )


def _attach_convergence(turn: TurnPlan, convergence) -> None:
    """Attach the compact per-command proof to the matching decisions.

    ``convergence`` is a :class:`convergence.TurnConvergence`; every proof is
    matched to the first unused command-decision with the same actor and, when
    the proof names a code, the same command code.  A proof without a matching
    decision is simply skipped: the audit stays explanatory and never breaks
    the turn.
    """
    candidates = []
    for position, decision in enumerate(turn.decisions):
        command = decision.command if isinstance(decision.command, dict) else {}
        code = command.get("code")
        if not code or decision.kind == TURN_SUMMARY_KIND:
            continue
        candidates.append((position, decision))
    used: set[int] = set()
    for proof in convergence.proofs:
        actor = proof.actor if isinstance(proof.actor, dict) else {}
        proof_code = proof.code or None
        for position, decision in candidates:
            if position in used:
                continue
            decision_actor = (
                decision.actor if isinstance(decision.actor, dict) else {}
            )
            if (
                decision_actor.get("kind") != actor.get("kind")
                or decision_actor.get("id") != actor.get("id")
            ):
                continue
            command = (
                decision.command if isinstance(decision.command, dict) else {}
            )
            if proof_code is not None and command.get("code") != proof_code:
                continue
            # Decisions of one actor may share an ``inputs`` dict; copy it so
            # the proof stays per command instead of overwriting the others.
            if isinstance(decision.inputs, dict):
                decision.inputs = dict(decision.inputs)
            else:
                decision.inputs = {}
            decision.inputs["convergence"] = {
                "verdict": proof.verdict,
                "meet_node": proof.meet_node,
                "top_path": list(proof.top_path),
                "bottom_path": list(proof.bottom_path),
                "violated": list(proof.violated),
                "reason": proof.reason,
            }
            used.add(position)
            break


def _drain_ledger_violations(ledger) -> list[dict]:
    """Drain the violations once and keep each recorded problem once.

    ``reconcile`` already writes some of its events to the ring (an enforce
    hold is even written twice) and ``drain_violations(record=True)``
    appends every drained problem again.  After the drain the ring is
    normalized for the keys the drained problems name: at most
    ``max(1, count)`` entries per ``(turn, ship, event)`` are kept, so two
    distinct problems of the same kind still survive.  Keys not named by a
    problem are untouched.  ``task_ledger`` is not changed.
    """
    violations = ledger.drain_violations(record=True)
    demand: dict[tuple, int] = {}
    for item in violations:
        event = str(item.get("event", "") or "")
        if event not in EVENTS:
            continue
        turn_value = item.get("turn")
        if turn_value is None:
            # verify() problems carry no turn; _record_event stamps the
            # current one.
            turn_value = ledger.turn
        key = (turn_value, int(item.get("ship", 0) or 0), event)
        demand[key] = demand.get(key, 0) + 1
    if not demand:
        return violations
    kept: list[dict] = []
    seen: dict[tuple, int] = {}
    for entry in ledger.events:
        key = (entry.get("turn"), entry.get("ship"), entry.get("event"))
        if key in demand:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > max(1, demand[key]):
                continue
        kept.append(entry)
    ledger.events[:] = kept
    return violations


def _save_intent_ledger(ledger) -> Path | None:
    """Save the intent ledger after the final commands (spec 3.2).

    The books are written inside ``plan_military``, before the economy
    arbitration; the ledger is saved here so it explains what the TRN really
    contains.  ``off`` builds no ledger and must not create the intent file;
    a ledger without a path (synthetic world) is skipped instead of failing.
    Violations were already read by ``turn_summary`` and are drained exactly
    once here.
    """
    if ledger is None or getattr(ledger, "mode", "off") == "off":
        return None
    if getattr(ledger, "path", None) is None:
        return None
    _drain_ledger_violations(ledger)
    return ledger.save()


def _xyplan_near_rst(rst_path: Path) -> Path | None:
    """Client map ``xyplan.dat`` for an RST, wherever the caller staged it.

    A normal client directory holds the map next to the RST.  Staged
    sandboxes (the arena seat copies only ``playerN.rst`` into its input
    folder) do not, and without planet coordinates the expansion planner
    sees no targets at all: scouts got no routes and froze at home with
    full tanks (FIX-101, seed 101).  Search the RST directory, then a few
    ancestors and their ``game`` sub-directory -- the layouts those
    sandboxes actually use -- and return the first map found.
    """
    def find(directory: Path) -> Path | None:
        exact = directory / "xyplan.dat"
        if exact.exists():
            return exact
        try:
            for entry in directory.iterdir():
                if entry.is_file() and entry.name.lower() == "xyplan.dat":
                    return entry
        except OSError:
            return None
        return None

    parent = Path(rst_path).parent
    found = find(parent)
    if found is not None:
        return found
    for ancestor in list(parent.parents)[:4]:
        found = find(ancestor / "game") or find(ancestor)
        if found is not None:
            return found
    return None


# ---------------------------------------------------------------------------
# Build-order policy: never idle the alchemy hub, cheap scout drives
# ---------------------------------------------------------------------------
_ATOMIC_TECH_ATTR = {0x29: "Etech", 0x2A: "Htech", 0x2B: "Wtech", 0x36: "Ttech"}
_ATOMIC_FULL_TECH = 10


def _build_tech_targets(build, base) -> dict[int, int]:
    """Tech levels this build requires by order code (above the base).

    Mirrors ``military._build_tech_targets`` so player-side reconciliation can
    decide whether a planned tech order is still justified by a real build.
    """
    required: dict[int, int] = {}
    if not getattr(build, "order_hull", True) or base is None:
        return required
    for code, part_id, specs, native in (
        (0x29, build.engine, ENGINES, base.Etech),
        (0x2A, build.hull, HULLS, base.Htech),
        (0x2B, build.beam, BEAMS, base.Wtech),
        (0x36, build.torp, TORPS, base.Ttech),
    ):
        spec = specs.get(part_id) if part_id else None
        if spec is not None and spec.tech > native:
            required[code] = spec.tech
    return required


def _reconcile_orphan_tech(world: World, economy: EconomyPlan, military) -> None:
    """Drop/refund tech orders that no remaining ordered build needs.

    ``plan_military`` applies atomic tech (and deducts credits) before
    ``player`` may drop a build (e.g. ``_prefer_scout_engine`` defers a hull
    that cannot get a non-starting drive).  Without reconciliation the stale
    tech command would be emitted with no matching build (C_ATOMIC_TECH) and
    the credits would stay deducted.  Recompute required levels from the
    builds that still exist and refund/adjust the difference.
    """
    builds_by_base: dict[int, list] = {}
    for build in getattr(military, "builds", ()) or ():
        if getattr(build, "order_hull", True):
            builds_by_base.setdefault(build.base_id, []).append(build)
    for base_plan in economy.bases:
        base = world.base_at(base_plan.planet_id)
        if base is None:
            continue
        wanted: dict[int, int] = {}
        for build in builds_by_base.get(base_plan.base_id, ()):
            for code, target in _build_tech_targets(build, base).items():
                if target > wanted.get(code, 0):
                    wanted[code] = target
        planet_plan = economy.planet(base_plan.planet_id)
        planet = world.planet(base_plan.planet_id)
        for code, current in list(base_plan.tech.items()):
            attr = _ATOMIC_TECH_ATTR.get(code)
            if attr is None:
                continue
            native = int(getattr(base, attr, 1) or 1)
            need = max(native, min(int(wanted.get(code, native)), _ATOMIC_FULL_TECH))
            current = int(current)
            if need >= current:
                continue
            refund = _tech_cost(need, current)
            if planet_plan is not None and planet is not None and refund:
                budget = planet_plan.cargo.get(CARGO_CREDITS, planet.credits)
                planet_plan.cargo[CARGO_CREDITS] = budget + refund
            base_plan.tech_blocked.pop(code, None)
            base_plan.reasons = [
                reason
                for reason in base_plan.reasons
                if not reason.startswith(f"atomic tech {code:#04x}")
            ]
            if need <= native:
                base_plan.tech.pop(code, None)
            else:
                base_plan.tech[code] = need
                base_plan.reasons.append(
                    f"atomic tech {code:#04x} -> {need} paid with the build on "
                    f"base #{base.baseID}"
                )
def _planet_available(
    planet, economy: EconomyPlan | None, code: int, default: int
) -> int:
    """Cargo of *planet* left for a build after the economy plan."""
    plan = economy.planet(planet.id) if economy is not None else None
    if plan is not None and code in plan.cargo:
        return int(plan.cargo[code])
    return int(default)


def _effective_base_tech(
    economy: EconomyPlan | None,
    planet_id: int,
    current: int,
    code: int,
) -> int:
    """Base tech after this turn's economy upgrade (tech is bought first)."""
    level = int(current)
    if economy is None:
        return level
    for base_plan in economy.bases:
        if base_plan.planet_id == planet_id:
            level = max(level, int(base_plan.tech.get(code, level)))
    return level


def _engine_cost(engine: int, count: int) -> BuildCost:
    """Mineral and credit cost of *count* engines of one type."""
    spec = ENGINES.get(engine)
    if spec is None or count <= 0:
        return BuildCost()
    return BuildCost(
        tritanium=spec.t * count,
        duranium=spec.d * count,
        molybdenum=spec.m * count,
        credits=spec.cost * count,
    )


def _prefer_scout_engine(
    world: World,
    economy: EconomyPlan,
    build,
    profile: hull_roles.HullProfile | None = None,
):
    """Give a role build its engine target when the base can pay.

    Applies to scouts, colonizers, transports and logistics hulls.  Scouts
    and colonizers need engine tech 7; transports take the best drive the
    base can build.  The premium is only paid when the planet can still
    afford the whole hull: a lower drive above the starting one is tried
    next, and a hull that would only get engine tech 1 is deferred
    (``None``) -- a ship that cannot move is worse than no ship (user rule).
    """
    hull = HULLS.get(build.hull)
    if (
        hull is None
        or build.role not in ROLE_ENGINE_TECH
        or build.engine <= 0
        or not getattr(build, "order_hull", True)
    ):
        return build
    base = world.base_at(build.planet_id)
    planet = world.planet(build.planet_id)
    if base is None or planet is None:
        return build
    e_tech = _effective_base_tech(
        economy, build.planet_id, base.Etech, 0x29
    )

    def engine_tech(engine: int) -> int:
        spec = ENGINES.get(engine)
        return int(getattr(spec, "tech", 0) or 0) if spec else 0

    chosen = choose_engine(
        ENGINES,
        e_tech,
        hull_mass=hull.mass,
        hull_engines=hull.engines,
        scout=build.role == "scout",
        hull_id=build.hull,
        role=build.role,
        hull_cargo=int(getattr(hull, "cargo", 0) or 0),
        hull_class=classify_hull(build.hull),
        hull_firepower=int(getattr(hull, "firepower", 0) or 0),
        profile=profile,
    )
    effective = dominant_engine_role(
        build.role,
        cargo=int(getattr(hull, "cargo", 0) or 0),
        hull_class=classify_hull(build.hull),
        firepower=int(getattr(hull, "firepower", 0) or 0),
    )
    # Never leave a role hull on the starting drive.
    if chosen <= 0:
        if effective in ("transport", "logistics", "freighter", "tanker", "scout", "colonizer"):
            return None
        return build if engine_tech(build.engine) > 1 else None
    if chosen == build.engine:
        return build

    def stored(engine: int) -> int:
        return (
            int(base.Estore[engine - 1])
            if 0 < engine <= len(base.Estore)
            else 0
        )

    old_cost = _engine_cost(
        build.engine, max(0, hull.engines - stored(build.engine))
    )
    available = {
        CARGO_T: _planet_available(
            planet, economy, CARGO_T, planet.mined("T")
        ),
        CARGO_D: _planet_available(
            planet, economy, CARGO_D, planet.mined("D")
        ),
        CARGO_M: _planet_available(
            planet, economy, CARGO_M, planet.mined("M")
        ),
        CARGO_CREDITS: _planet_available(
            planet, economy, CARGO_CREDITS, planet.credits
        ),
    }
    fields = (
        (CARGO_T, "tritanium"),
        (CARGO_D, "duranium"),
        (CARGO_M, "molybdenum"),
        (CARGO_CREDITS, "credits"),
    )
    # Try the target and then every cheaper drive above the starting one.
    # P4: do not downgrade role builds below target drive.
    min_tech = engine_tech(chosen) if effective in ("transport", "logistics", "freighter", "tanker", "scout", "colonizer") else 2
    candidates = sorted(
        (
            engine
            for engine in ENGINES
            if min_tech <= engine_tech(engine) <= engine_tech(chosen)
        ),
        key=lambda engine: (engine_tech(engine), engine),
        reverse=True,
    )
    for engine in candidates:
        new_cost = _engine_cost(
            engine, max(0, hull.engines - stored(engine))
        )
        total = BuildCost(
            tritanium=build.cost.tritanium - old_cost.tritanium
            + new_cost.tritanium,
            duranium=build.cost.duranium - old_cost.duranium
            + new_cost.duranium,
            molybdenum=build.cost.molybdenum - old_cost.molybdenum
            + new_cost.molybdenum,
            credits=build.cost.credits - old_cost.credits + new_cost.credits,
        )
        if any(
            getattr(total, attr) > available[code] for code, attr in fields
        ):
            continue
        estore = list(base.Estore)
        if len(estore) < engine:
            estore.extend([0] * (engine - len(estore)))
        estore[engine - 1] += max(0, hull.engines - stored(engine))
        spec = ENGINES.get(engine)
        name = spec.name if spec is not None else f"engine {engine}"
        lowered = (
            f"; the preferred engine {chosen} is not payable this turn"
            if engine != chosen
            else ""
        )
        return replace(
            build,
            engine=engine,
            cost=total,
            cargo={
                code: available[code] - getattr(total, attr)
                for code, attr in fields
                if getattr(total, attr)
            },
            estore=estore,
            reason=(
                f"{build.reason}; {name} (engine tech {engine_tech(engine)}) "
                f"for the {effective} role instead of engine "
                f"{build.engine} (tech {engine_tech(build.engine)}): the "
                f"Etech drive keeps the hull's range at warp 9{lowered}"
            ),
            rule_refs=[
                *getattr(build, "rule_refs", []),
                "heuristic:scout-engine",
            ],
        )
    if effective in ("transport", "logistics", "freighter", "tanker", "scout", "colonizer"):
        return None
    if engine_tech(build.engine) > 1:
        return build
    return None


def _fill_alchemy_hub(
    world: "World",
    economy: "EconomyPlan | None",
    military: MilitaryPlan,
    alchemy: "AlchemyGoal | None",
    military_settings: MilitarySettings,
    profile: "hull_roles.HullProfile | None" = None,
) -> None:
    """No phase-driven fallback hull left for the alchemy hub here.

    P4: the hub no longer stamps a random cheap hull every turn when Merlin
    is unaffordable.  ``plan_builds`` serves the real phase needs -- an
    unfinished first wave (scout), a big terraformer need, or a concrete
    cargo mission with engine tech 10 -- and otherwise leaves the slot and
    the credits alone.  Kept as a hook so the decision log still records
    that the hub was checked.
    """
    if (
        alchemy is None
        or alchemy.past_deadline
        or not military_settings.build_ships
        or world.ship_slots_left <= 0
    ):
        return
    hub = world.planet(alchemy.hub_planet_id)
    if hub is None or not hub.has_base:
        return
    if any(build.planet_id == hub.id for build in military.builds):
        return
    build_limit = military_settings.max_builds
    if military_settings.build_all_bases and build_limit > 0:
        build_limit = max(build_limit, len(world.owned_bases))
    if build_limit <= 0 or len(military.builds) >= build_limit:
        return
    base = world.base_at(hub.id)
    return None if base is None or base.buildhull else None


class PlayerBot:
    """A dependency-free economic and military player for one race.

    With ``strategy`` enabled (the default) the bot loads the profile of the
    race stored in the RST (``GeneralData.player`` is the race/seat number)
    and lets it tune the economy and military settings.  Pass
    ``strategy=False`` (or an explicit ``profile``) to override that.

    ``decisions_dir`` is where the per-command explanations are written
    (``bot-logs`` by default, ``None`` disables the log).  The files are
    produced by :meth:`play_file`; :meth:`plan` already returns the
    decisions in :attr:`TurnPlan.decisions`.

    ``playbook_mode`` opts into the StrategyPlaybook layer (``off``/
    ``shadow``/``enforce``; ``None`` reads ``$VGAP_PLAYBOOK_MODE``, unknown
    values mean ``off``).  ``playbook_bundle`` is the corpus path (``None``
    reads ``$VGAP_PLAYBOOK_BUNDLE`` or the repository default),
    ``playbook_rules`` is the enforce rule-level allowlist (``None`` reads
    ``$VGAP_PLAYBOOK_RULES``; unset/blank allows every rule) and
    ``playbook_context`` supplies external feature values
    (``host_is_phost``, ``esb``, ``base_idle_turns``, ...).  Shadow mode only
    logs what the rules would do: it never changes an order.  Enforce mode
    applies the whitelisted policy targets to the planner settings before
    planning; on any error it falls back to the untouched settings.
    """

    def __init__(
        self,
        settings: EconomySettings | None = None,
        military_settings: MilitarySettings | None = None,
        *,
        strategy: bool = True,
        profile: StrategyProfile | None = None,
        profiles_dir: str | Path | None = None,
        decisions_dir: str | Path | None = "bot-logs",
        playbook_mode: str | None = None,
        playbook_bundle: str | Path | None = None,
        playbook_context: dict | None = None,
        playbook_rules: Any = None,
    ):
        self.settings = settings or EconomySettings()
        self.military_settings = military_settings or MilitarySettings()
        self.strategy_enabled = strategy
        self.profile = profile
        self.profiles_dir = profiles_dir
        self.decisions_dir = (
            Path(decisions_dir) if decisions_dir is not None else None
        )
        self.playbook_mode = playbook_mode
        self.playbook_bundle = playbook_bundle
        self.playbook_context = playbook_context
        self.playbook_rules = playbook_rules

    def profile_for(self, rst: RstFile) -> StrategyProfile | None:
        """Strategy profile for the race of *rst*, if strategies are on."""
        if not self.strategy_enabled:
            return None
        if self.profile is not None:
            return self.profile
        return load_profile(rst.general.player, self.profiles_dir)

    def strategy_state(self, rst: RstFile, world: World) -> StrategyState | None:
        """Merge the race profile with the metrics of *world*."""
        profile = self.profile_for(rst)
        if profile is None:
            return None
        return StrategyEngine(profile).effective(world_metrics(world))

    def plan(
        self,
        rst: RstFile,
        *,
        planet_positions: dict[int, tuple[int, int]] | None = None,
    ) -> TurnPlan:
        """Build the world model, run the economy, then the military.

        Planet coordinates are not part of the RST.  When the caller does
        not supply them, the client map ``xyplan.dat`` next to the RST is
        used if present: it is public map knowledge, not host state.

        The ship list is read from the game directory next to the RST (the
        same ``.DAT`` files PHost uses), falling back to the built-in
        standard list when they are not available.
        """
        directory = rst.path.parent if rst.path is not None else None
        with shiplist_from(directory):
            return self._plan(rst, planet_positions=planet_positions)

    def _plan(
        self,
        rst: RstFile,
        *,
        planet_positions: dict[int, tuple[int, int]] | None = None,
    ) -> TurnPlan:
        if planet_positions is None and rst.path is not None:
            xyplan = _xyplan_near_rst(Path(rst.path))
            if xyplan is not None:
                planet_positions = read_xyplan_positions(xyplan)
        world = World.from_rst(rst, planet_positions)
        # One profile per turn: the hull-role analysis is cached by ship-list
        # fingerprint, so turns after the first read it back from JSON.  A
        # game without the .DAT files keeps the built-in behaviour.
        hull_profile = hull_roles.try_load_profile(world)
        state = self.strategy_state(rst, world)
        settings = self.settings
        military_settings = self.military_settings
        if state is not None:
            settings = state.economy_settings(settings)
            military_settings = state.military_settings(military_settings)
        # Stage 4A: opt-in enforce pass.  It runs before every planner so the
        # whitelisted policy targets can really change the orders; it works
        # on copies and returns the untouched settings on any error.  ``off``
        # and ``shadow`` return ``None`` and change nothing.
        playbook_mode = playbook_shadow.resolve_mode(self.playbook_mode)
        enforce = playbook_enforce.run_enforce(
            world,
            rst=rst,
            strategy=state,
            settings=settings,
            military_settings=military_settings,
            mode=playbook_mode,
            bundle=self.playbook_bundle,
            context=self.playbook_context,
            rules=self.playbook_rules,
            # The post-plan pass below evaluates again with real tasks and
            # saves the final state book.
            save_state=False,
        )
        if enforce is not None:
            settings = enforce.economy
            military_settings = enforce.military
        alchemy = alchemy_goal(world, profile=hull_profile)
        # Immediate-threat signal for base defence (0x28) and phase3 flag
        # for defence posts (0x18): computed here and passed through.
        try:
            from .military import assess_threats, immediate_threats, is_alchemy_ship

            _threats = assess_threats(world)
            _immediate = bool(immediate_threats(_threats))
            _phase3 = any(
                is_alchemy_ship(ship.ship) for ship in world.owned_ships
            )
        except Exception:
            _immediate = False
            _phase3 = False
        economy = plan_economy(
            world, settings, alchemy, immediate_threat=_immediate, phase3=_phase3
        )
        military = plan_military(
            world, economy, military_settings, alchemy, profile=hull_profile
        )
        # Stage 4E: ship object targets need the real planned tasks; the
        # post-plan pass evaluates the playbook again with them, applies
        # the whitelisted ship logistics targets and commits the state book.
        if enforce is not None:
            military.tasks, post_decision = (
                playbook_enforce.run_enforce_post_plan(
                    world,
                    military.tasks,
                    rst=rst,
                    strategy=state,
                    mode=playbook_mode,
                    bundle=self.playbook_bundle,
                    context=self.playbook_context,
                    outcome=enforce,
                    rules=self.playbook_rules,
                )
            )
            if post_decision is not None:
                enforce = replace(enforce, decision=post_decision)
        # Build-order policy (user rule): an alchemy hub that can pay for
        # nothing builds the cheapest useful hull instead of idling, and a
        # light scout gets the fuel-efficient Quantum Drive 7.
        _fill_alchemy_hub(
            world,
            economy,
            military,
            alchemy,
            military_settings,
            profile=hull_profile,
        )
        military.builds = [
            upgraded
            for build in military.builds
            if (
                upgraded := _prefer_scout_engine(
                    world, economy, build, profile=hull_profile
                )
            )
            is not None
        ]
        _reconcile_orphan_tech(world, economy, military)
        turn = TurnPlan(
            world=world,
            economy=economy,
            military=military,
            strategy=state,
            expansion=military.expansion,
        )
        turn.commands = build_commands(turn, decisions=turn.decisions)
        if state is not None:
            turn.decisions.insert(0, state.decision(turn=world.turn))
        ensure_command_decisions(turn)
        # Two-tree convergence audit.  The default is ``warn``: the audit
        # collects the metrics and the per-command proofs but changes no
        # behaviour of the fleet; ``strict`` is opt-in
        # (``VGAP_CONVERGENCE_GATE=strict``) for probes/arena after the audit
        # has been validated.  Running before the summary lets it describe
        # the commands as strict left them.
        mode = convergence_rules.convergence_mode()
        if mode != "off":
            audit = convergence_rules.audit_turn(turn)
            convergence_rules.apply_gate(turn, audit, mode=mode)
            turn.convergence = audit
            _attach_convergence(turn, audit)
        # One aggregate record per turn and race: the numbers come back from
        # the final orders, so metrics never have to be re-derived from the
        # TRN database.
        turn.decisions.append(turn_summary(turn))
        # Stage 4A: the enforce pass already ran before the planners; its
        # trace becomes one bookkeeping record and the post-plan shadow run
        # is skipped (a second ``step`` for the same turn would be wrong).
        if enforce is not None:
            turn.playbook_enforce = enforce.payload
            turn.decisions.append(enforce.decision)
        else:
            # Stage 3C: opt-in shadow run of the StrategyPlaybook layer.  It
            # runs after the final orders and only appends a bookkeeping
            # record, so it cannot change the commands; ``off`` does nothing.
            turn.playbook_shadow = playbook_shadow.run_shadow(
                turn,
                rst=rst,
                strategy=state,
                mode=playbook_mode,
                bundle=self.playbook_bundle,
                context=self.playbook_context,
            )
        # C0+A1 (spec 3.2): the books are written inside plan_military, before
        # the economy arbitration; the intent ledger is saved here, after the
        # final commands, so it explains what the TRN really contains.
        _save_intent_ledger(getattr(military, "ledger", None))
        # E10 logistics: keep the freighter <-> colony assignments for the
        # next turn.  The book is loaded by the expansion planner, which
        # updates it; writing it here keeps planning free of file access
        # besides the load.
        if turn.expansion is not None and turn.expansion.route_book is not None:
            turn.expansion.route_book.save(turn.expansion.state_path)
        if self.decisions_dir is not None:
            game = (
                rst.path.parent.name if rst.path is not None else "game"
            )
            repeat_book = RepeatBook.load(
                repeat_state_path(rst.path, world.player)
            )
            log = DecisionLog(
                self.decisions_dir, game=game, repeat_book=repeat_book
            )
            log.extend(turn.decisions)
            turn.decision_log = log
        return turn

    def make_turn(
        self,
        rst: RstFile,
        *,
        planet_positions: dict[int, tuple[int, int]] | None = None,
    ) -> TrnFile:
        """Return a TRN for *rst* with the planned economy and military orders."""
        turn = self.plan(rst, planet_positions=planet_positions)
        trn = trn_from_rst(rst, include_commands=False)
        trn.commands = turn.commands
        return trn

    def write_decisions(self, turn: TurnPlan) -> list[Path]:
        """Write the buffered decisions of *turn* (no-op when disabled)."""
        if turn.decision_log is None:
            return []
        written = turn.decision_log.write()
        book = turn.decision_log.repeat_book
        if book is not None:
            book.prune(turn.world.turn)
            book.save()
        return written

    def play_file(
        self,
        rst_path: str | Path,
        trn_path: str | Path | None = None,
        *,
        fizz_path: str | Path | None = None,
    ) -> TrnFile:
        """Read an RST from disk, write the TRN and the decision log."""
        rst_path = Path(rst_path)
        trn_path = Path(trn_path) if trn_path else rst_path.with_suffix(".trn")
        rst = parse_rst(rst_path)
        turn = self.plan(rst)
        trn = trn_from_rst(rst, include_commands=False)
        trn.commands = turn.commands
        write_trn(trn_path, trn, fizz_path=fizz_path)
        self.write_decisions(turn)
        return trn


__all__ = [
    "PlayerBot",
    "TurnPlan",
    "build_commands",
    "planet_commands",
    "ship_commands",
    "turn_summary",
]
