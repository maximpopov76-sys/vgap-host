"""Static strategy tree: L0 goal -> L1 phases -> L2/L3 obligations.

This module is the single source of truth for the upper strategy tree that
the convergence auditor (:mod:`vgap_bot.convergence`) checks the bot's
behaviour against.  It is pure data plus structural validation: nothing here
reads the game state.

Node kinds
----------
``goal``
    L0 root, the single objective of the bot.
``phase``
    L1 strategic phase hanging directly under the root.
``obligation``
    L2/L3 concrete duty under a phase: what must be true or done.
``constraint``
    Global rule hanging directly under the root; always active.
``transition``
    Explicit allowed move between phases (reserved, none defined yet).

The tree is validated by :func:`validate_tree` (returns errors, never
raises), :func:`tree_conflicts` (validate plus extra conflict checks) and
:func:`assert_valid_tree` (raises ``ValueError``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Node model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """One node of the upper strategy tree."""

    id: str
    parent: str | None
    kind: str  # "goal"|"phase"|"obligation"|"constraint"|"transition"
    phase: str | None
    priority: int
    title: str
    description: str
    rule_refs: tuple[str, ...]


# ---------------------------------------------------------------------------
# Node ids
# ---------------------------------------------------------------------------
ROOT_ID = "G0"

# L1 phases
P1_RECON = "P1_recon"
P2_COLONIZATION = "P2_colonization"
P3_LOGISTICS = "P3_logistics"
P4_DEFENSE_FLEET = "P4_defense_fleet"
X_EMERGENCY_EVAC = "X_emergency_evac"
E_HOUSEKEEPING = "E_housekeeping"

# L2/L3 obligations
O_P1_BUILD_FIRST_WAVE = "P1.build_first_wave"
O_P1_SCOUT_CYCLE = "P1.scout_cycle"
O_P1_HOME_ECONOMY = "P1.home_economy"
O_P2_COLONIZATION_CARGO = "P2.colonization_cargo"
O_P2_TERRAFORMER_BIG_NEED = "P2.terraformer_big_need"
O_P3_LOGISTICS_ROUTES = "P3.logistics_routes"
O_P4_FLEET_DEFENSE = "P4.fleet_defense"
O_E_BOOKKEEPING = "E.bookkeeping"

# Global constraints
C_ENGINE_ROLE = "C_ENGINE_ROLE"
C_FUEL_MARGIN = "C_FUEL_MARGIN"
C_ATOMIC_TECH = "C_ATOMIC_TECH"
C_TERRAFORMER_BIG_NEED = "C_TERRAFORMER_BIG_NEED"
C_ROLE_CONTRACT = "C_ROLE_CONTRACT"
C_FIRST_WAVE_HULL = "C_FIRST_WAVE_HULL"
C_NO_EMPTY_FREIGHTER_SCOUT = "C_NO_EMPTY_FREIGHTER_SCOUT"
C_EMERGENCY_EVIDENCE = "C_EMERGENCY_EVIDENCE"

_VALID_KINDS = frozenset({"goal", "phase", "obligation", "constraint", "transition"})
_PARENTED_KINDS = frozenset({"phase", "obligation", "transition"})


def _node(
    node_id: str,
    parent: str | None,
    kind: str,
    *,
    phase: str | None = None,
    priority: int,
    title: str,
    description: str,
    rule_refs: tuple[str, ...] = (),
) -> Node:
    return Node(
        id=node_id,
        parent=parent,
        kind=kind,
        phase=phase,
        priority=priority,
        title=title,
        description=description,
        rule_refs=rule_refs,
    )


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------
NODES: dict[str, Node] = {
    # -- L0 root ------------------------------------------------------------
    ROOT_ID: _node(
        ROOT_ID,
        None,
        "goal",
        priority=0,
        title="Preserve and grow forces and economy until the contact turn",
        description=(
            "L0 goal: keep the fleet, the bases and the economy alive and "
            "compounding until the contact turn, then convert the accumulated "
            "strength into a win."
        ),
        rule_refs=("expert:strategy-root", "bot:strategy"),
    ),
    # -- L1 phases ----------------------------------------------------------
    X_EMERGENCY_EVAC: _node(
        X_EMERGENCY_EVAC,
        ROOT_ID,
        "phase",
        phase=X_EMERGENCY_EVAC,
        priority=5,
        title="Emergency evacuation",
        description=(
            "Pre-empts the normal phases: evacuate ships, colonists and fuel "
            "only while an active threat is evidenced; return to the normal "
            "phase once the evidence clears."
        ),
        rule_refs=("expert:emergency-evac", "mech:threat-evidence"),
    ),
    P1_RECON: _node(
        P1_RECON,
        ROOT_ID,
        "phase",
        phase=P1_RECON,
        priority=10,
        title="Recon",
        description=(
            "First wave and scout cycle: map the neighbourhood, find the home "
            "cluster and the first colony targets while the home economy keeps "
            "running."
        ),
        rule_refs=("expert:phase-recon", "bot:playbook"),
    ),
    P2_COLONIZATION: _node(
        P2_COLONIZATION,
        ROOT_ID,
        "phase",
        phase=P2_COLONIZATION,
        priority=20,
        title="Colonization",
        description=(
            "Claim and develop colonies: cargo exactly to the target, "
            "terraform only where the big need is proven."
        ),
        rule_refs=("expert:phase-colonization", "bot:expansion"),
    ),
    P3_LOGISTICS: _node(
        P3_LOGISTICS,
        ROOT_ID,
        "phase",
        phase=P3_LOGISTICS,
        priority=30,
        title="Logistics",
        description=(
            "Move supplies between bases, colonies and the front: freighters, "
            "transports, tankers, tows and garrisons on planned routes."
        ),
        rule_refs=("expert:phase-logistics", "bot:trn"),
    ),
    P4_DEFENSE_FLEET: _node(
        P4_DEFENSE_FLEET,
        ROOT_ID,
        "phase",
        phase=P4_DEFENSE_FLEET,
        priority=40,
        title="Defense and fleet",
        description=(
            "Build and fight the fleet: defend owned assets, answer threats "
            "and take fights only when the odds and the fuel are there."
        ),
        rule_refs=("expert:phase-defense", "bot:military"),
    ),
    E_HOUSEKEEPING: _node(
        E_HOUSEKEEPING,
        ROOT_ID,
        "phase",
        phase=E_HOUSEKEEPING,
        priority=90,
        title="Housekeeping",
        description=(
            "Bookkeeping that must match reality: fcodes, paired cargo "
            "loads/unloads, base missions and final transfers tied to a task, "
            "a build or a plan."
        ),
        rule_refs=("expert:bookkeeping", "bot:task-ledger"),
    ),
    # -- L2/L3 obligations --------------------------------------------------
    O_P1_BUILD_FIRST_WAVE: _node(
        O_P1_BUILD_FIRST_WAVE,
        P1_RECON,
        "obligation",
        phase=P1_RECON,
        priority=10,
        title="Build the first wave",
        description=(
            "First wave is hull 1 Outrider with X-Ray and engine 7, 4-6 "
            "ships, never support/terraformer/transport; tech orders are "
            "atomic (only for a real build in the same turn)."
        ),
        rule_refs=("expert:first-wave", "mech:hull", "bot:first-wave-scout"),
    ),
    O_P1_SCOUT_CYCLE: _node(
        O_P1_SCOUT_CYCLE,
        P1_RECON,
        "obligation",
        phase=P1_RECON,
        priority=20,
        title="Run the scout cycle",
        description=(
            "first_wave_scout/scout contract: a legal scout cycle is explore, "
            "colonize, load, beam-up or refuel; a scout never acts as another "
            "ship's role."
        ),
        rule_refs=("bot:ship-contracts", "expert:scout-cycle"),
    ),
    O_P1_HOME_ECONOMY: _node(
        O_P1_HOME_ECONOMY,
        P1_RECON,
        "obligation",
        phase=P1_RECON,
        priority=30,
        title="Keep the home economy",
        description=(
            "Factories, mines, defense, taxes, cargo moves and base "
            "operations follow the economy plan; tech is ordered only "
            "atomically for a real build."
        ),
        rule_refs=("expert:home-economy", "bot:economy", "mech:atomic-tech"),
    ),
    O_P2_COLONIZATION_CARGO: _node(
        O_P2_COLONIZATION_CARGO,
        P2_COLONIZATION,
        "obligation",
        phase=P2_COLONIZATION,
        priority=10,
        title="Colonization cargo",
        description=(
            "Send colonists and cargo to a colony target in the amounts the "
            "target needs; no empty or speculative freighter runs."
        ),
        rule_refs=("expert:colonization-cargo", "bot:expansion"),
    ),
    O_P2_TERRAFORMER_BIG_NEED: _node(
        O_P2_TERRAFORMER_BIG_NEED,
        P2_COLONIZATION,
        "obligation",
        phase=P2_COLONIZATION,
        priority=20,
        title="Terraform only for a big need",
        description=(
            "A terraformer is justified only for natives >= 10000, species "
            "!= 5, and temperature < 15 or > 84; otherwise the need is not "
            "proven."
        ),
        rule_refs=("expert:terraformer", "mech:big-need"),
    ),
    O_P3_LOGISTICS_ROUTES: _node(
        O_P3_LOGISTICS_ROUTES,
        P3_LOGISTICS,
        "obligation",
        phase=P3_LOGISTICS,
        priority=10,
        title="Run logistics routes",
        description=(
            "Freighters, transports, tankers, tows and garrisons follow "
            "planned routes; transport work needs engine 9 and Etech 10; an "
            "empty freighter never explores."
        ),
        rule_refs=("expert:logistics-routes", "bot:trn", "mech:engine-role"),
    ),
    O_P4_FLEET_DEFENSE: _node(
        O_P4_FLEET_DEFENSE,
        P4_DEFENSE_FLEET,
        "obligation",
        phase=P4_DEFENSE_FLEET,
        priority=10,
        title="Defend and fight",
        description=(
            "Fight threats and defend owned assets; in recon an unrequested "
            "fleet is an orphan unless a threat is evidenced."
        ),
        rule_refs=("expert:fleet-defense", "bot:military"),
    ),
    O_E_BOOKKEEPING: _node(
        O_E_BOOKKEEPING,
        E_HOUSEKEEPING,
        "obligation",
        phase=E_HOUSEKEEPING,
        priority=10,
        title="Close the books",
        description=(
            "Every fcode, paired cargo load/unload, base mission and final "
            "transfer is tied to a task, a build or a plan; nothing floats."
        ),
        rule_refs=("expert:bookkeeping", "bot:task-ledger"),
    ),
    # -- Global constraints -------------------------------------------------
    C_ENGINE_ROLE: _node(
        C_ENGINE_ROLE,
        ROOT_ID,
        "constraint",
        priority=100,
        title="Engine matches the role for new builds",
        description=(
            "Hard requirement for new builds: scout hulls use engine 7; "
            "transport/logistics hulls (cargo >= 200) use engine 9 and "
            "Etech 10. Existing legacy/trophy hulls cannot be refitted in "
            "PHost and are not treated as violations."
        ),
        rule_refs=("expert:engine-role", "bot:ship-contracts"),
    ),
    C_FUEL_MARGIN: _node(
        C_FUEL_MARGIN,
        ROOT_ID,
        "constraint",
        priority=110,
        title="Keep the fuel margin",
        description=(
            "Plan with mass +20%; speed, reason and fuel must agree, and a "
            "trip that cannot refuel is not planned."
        ),
        rule_refs=("mech:fuel-margin",),
    ),
    C_ATOMIC_TECH: _node(
        C_ATOMIC_TECH,
        ROOT_ID,
        "constraint",
        priority=120,
        title="Tech is atomic",
        description=(
            "A tech order is allowed only for a real build ordered in the "
            "same turn on the same base; never pre-research."
        ),
        rule_refs=("expert:atomic-tech", "mech:tech-order"),
    ),
    C_TERRAFORMER_BIG_NEED: _node(
        C_TERRAFORMER_BIG_NEED,
        ROOT_ID,
        "constraint",
        priority=130,
        title="Terraformer needs a big need",
        description=(
            "Terraforming is allowed only for natives >= 10000, species != 5 "
            "and temperature < 15 or > 84."
        ),
        rule_refs=("mech:big-need", "expert:terraformer"),
    ),
    C_ROLE_CONTRACT: _node(
        C_ROLE_CONTRACT,
        ROOT_ID,
        "constraint",
        priority=140,
        title="Respect the role contract",
        description=(
            "A ship acts only within its contract; changing a role is an "
            "explicit, logged transition."
        ),
        rule_refs=("bot:ship-contracts", "expert:role-contract"),
    ),
    C_FIRST_WAVE_HULL: _node(
        C_FIRST_WAVE_HULL,
        ROOT_ID,
        "constraint",
        priority=150,
        title="First wave hull",
        description=(
            "First wave: hull 1 Outrider, X-Ray, engine 7, 4-6 ships, never "
            "support/terraformer/transport."
        ),
        rule_refs=("expert:first-wave", "mech:hull"),
    ),
    C_NO_EMPTY_FREIGHTER_SCOUT: _node(
        C_NO_EMPTY_FREIGHTER_SCOUT,
        ROOT_ID,
        "constraint",
        priority=160,
        title="No empty freighter scouting",
        description=(
            "An empty freighter never explores or scouts a sector; "
            "exploration is a scout job."
        ),
        rule_refs=("expert:freighter-scout", "bot:ship-contracts"),
    ),
    C_EMERGENCY_EVIDENCE: _node(
        C_EMERGENCY_EVIDENCE,
        ROOT_ID,
        "constraint",
        priority=170,
        title="Evacuate only on evidence",
        description=(
            "Emergency evacuation runs only while an active threat is "
            "evidenced; no evidence means no evacuation."
        ),
        rule_refs=("expert:emergency-evac", "mech:threat-evidence"),
    ),
}

#: Stable iteration order: root, phases (emergency first), obligations by
#: phase, then global constraints.
NODE_ORDER: tuple[str, ...] = (
    ROOT_ID,
    X_EMERGENCY_EVAC,
    P1_RECON,
    P2_COLONIZATION,
    P3_LOGISTICS,
    P4_DEFENSE_FLEET,
    E_HOUSEKEEPING,
    O_P1_BUILD_FIRST_WAVE,
    O_P1_SCOUT_CYCLE,
    O_P1_HOME_ECONOMY,
    O_P2_COLONIZATION_CARGO,
    O_P2_TERRAFORMER_BIG_NEED,
    O_P3_LOGISTICS_ROUTES,
    O_P4_FLEET_DEFENSE,
    O_E_BOOKKEEPING,
    C_ENGINE_ROLE,
    C_FUEL_MARGIN,
    C_ATOMIC_TECH,
    C_TERRAFORMER_BIG_NEED,
    C_ROLE_CONTRACT,
    C_FIRST_WAVE_HULL,
    C_NO_EMPTY_FREIGHTER_SCOUT,
    C_EMERGENCY_EVIDENCE,
)


# ---------------------------------------------------------------------------
# Lookup helpers
# ---------------------------------------------------------------------------


def get_node(node_id: str) -> Node:
    """Return the node with ``node_id``; raise ``KeyError`` when absent."""
    return NODES[node_id]


def path_to_root(node_id: str) -> tuple[str, ...]:
    """Path from ``node_id`` up to and including ``G0``.

    For example ``path_to_root("P1.scout_cycle")`` is
    ``("P1.scout_cycle", "P1_recon", "G0")``.
    """
    current = get_node(node_id)
    path: list[str] = [current.id]
    seen: set[str] = {current.id}
    while current.parent is not None:
        parent_id = current.parent
        if parent_id in seen:
            cycle = " -> ".join([*path, parent_id])
            raise ValueError(f"cycle while walking to root: {cycle}")
        parent = get_node(parent_id)
        path.append(parent_id)
        seen.add(parent_id)
        current = parent
    return tuple(path)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _tree(nodes: Mapping[str, Node] | None) -> Mapping[str, Node]:
    return NODES if nodes is None else nodes


def validate_tree(nodes: Mapping[str, Node] | None = None) -> list[str]:
    """Return structural errors for the tree (empty list means valid).

    Checks: exactly one root (``G0``), duplicate ids in ``NODE_ORDER``,
    catalog key == ``node.id``, known kinds, root/parent rules, existing
    parents, cycles, orphans outside the root, obligation phase matching its
    parent phase, and priority conflicts between sibling obligations.

    Never raises: every problem is reported as a string.
    """
    tree = _tree(nodes)
    errors: list[str] = []

    # NODE_ORDER integrity: duplicates and, for the built-in catalog,
    # exact agreement with NODES.
    seen_order: set[str] = set()
    duplicate_order: set[str] = set()
    for node_id in NODE_ORDER:
        if node_id in seen_order:
            duplicate_order.add(node_id)
        seen_order.add(node_id)
    for node_id in sorted(duplicate_order):
        errors.append(f"NODE_ORDER: duplicate id {node_id!r}")
    if tree is NODES:
        for node_id in sorted(set(tree) - seen_order):
            errors.append(f"NODE_ORDER: missing node {node_id!r}")
        for node_id in sorted(seen_order - set(tree)):
            errors.append(f"NODE_ORDER: unknown node {node_id!r}")

    if not tree:
        errors.append("tree is empty")
        return errors

    # Catalog key and node id must agree.
    for key, node in tree.items():
        if key != node.id:
            errors.append(f"catalog key {key!r} != node.id {node.id!r}")

    # Exactly one root, and it is G0.
    roots = sorted(node.id for node in tree.values() if node.parent is None)
    if roots != [ROOT_ID]:
        errors.append(f"expected exactly one root {ROOT_ID!r}, got {roots!r}")

    # Kinds and root/parent rules.
    for node in tree.values():
        if node.kind not in _VALID_KINDS:
            errors.append(f"{node.id}: invalid kind {node.kind!r}")
        if node.id == ROOT_ID:
            if node.parent is not None:
                errors.append(f"{ROOT_ID}: root must have parent=None")
            if node.kind != "goal":
                errors.append(
                    f"{ROOT_ID}: root kind must be 'goal', got {node.kind!r}"
                )
        elif node.parent is None:
            errors.append(
                f"{node.id}: orphan {node.kind!r} node with parent=None "
                f"(only {ROOT_ID} may be a root)"
            )
        elif node.kind in _PARENTED_KINDS and node.parent not in tree:
            # A missing parent is reported below as well; keep the message
            # specific for the kinds that must always hang under something.
            errors.append(
                f"{node.id}: {node.kind} requires an existing parent, "
                f"got {node.parent!r}"
            )

    # Parent existence, cycles and paths ending outside G0.
    for node in tree.values():
        chain: list[str] = [node.id]
        current = node
        while current.parent is not None:
            parent_id = current.parent
            if parent_id in chain:
                errors.append(
                    "cycle: " + " -> ".join([*chain, parent_id])
                )
                break
            parent = tree.get(parent_id)
            if parent is None:
                errors.append(f"{node.id}: missing parent {parent_id!r}")
                break
            chain.append(parent_id)
            current = parent
        else:
            if chain[-1] != ROOT_ID:
                errors.append(
                    f"{node.id}: path ends at {chain[-1]!r}, not {ROOT_ID}"
                )

    # Obligations: phase must match the parent phase; sibling priorities
    # must be unique.
    sibling_priorities: dict[tuple[str | None, str | None, int], list[str]] = {}
    for node in tree.values():
        if node.kind != "obligation":
            continue
        parent = tree.get(node.parent) if node.parent is not None else None
        if parent is not None and parent.kind == "phase":
            expected_phase = parent.phase if parent.phase is not None else parent.id
            if node.phase != expected_phase:
                errors.append(
                    f"{node.id}: phase {node.phase!r} != parent phase "
                    f"{expected_phase!r}"
                )
        key = (node.parent, node.phase, node.priority)
        sibling_priorities.setdefault(key, []).append(node.id)
    for (parent_id, phase, priority), ids in sibling_priorities.items():
        if len(ids) > 1:
            errors.append(
                f"priority conflict: obligations {sorted(ids)!r} share "
                f"priority {priority} under parent {parent_id!r} "
                f"(phase {phase!r})"
            )

    return errors


def tree_conflicts(nodes: Mapping[str, Node] | None = None) -> list[str]:
    """Return tree errors plus extra conflict checks (never raises).

    Extends :func:`validate_tree` with unique-priority checks for
    constraints (and phases) and placement rules: an obligation hangs under
    a phase, a global constraint hangs under the root with ``phase=None``.
    """
    tree = _tree(nodes)
    errors = validate_tree(nodes)

    priorities: dict[int, list[str]] = {}
    for node in tree.values():
        if node.kind in {"constraint", "phase"}:
            priorities.setdefault(node.priority, []).append(node.id)
    for priority, ids in sorted(priorities.items()):
        if len(ids) > 1:
            errors.append(
                f"priority conflict: {sorted(ids)!r} share priority "
                f"{priority}"
            )

    for node in tree.values():
        if node.kind == "obligation" and node.parent is not None:
            parent = tree.get(node.parent)
            if parent is not None and parent.kind != "phase":
                errors.append(
                    f"{node.id}: obligation parent {node.parent!r} is not "
                    "a phase"
                )
        if node.kind == "constraint":
            if node.parent not in (None, ROOT_ID):
                errors.append(
                    f"{node.id}: global constraint must hang under {ROOT_ID}"
                )
            if node.phase is not None:
                errors.append(
                    f"{node.id}: global constraint must have phase=None, "
                    f"got {node.phase!r}"
                )

    return errors


def assert_valid_tree(nodes: Mapping[str, Node] | None = None) -> None:
    """Raise ``ValueError`` listing every problem when the tree is invalid."""
    errors = validate_tree(nodes)
    if errors:
        details = "\n".join(f"- {error}" for error in errors)
        raise ValueError(f"invalid strategy tree:\n{details}")
