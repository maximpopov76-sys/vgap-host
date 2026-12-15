"""Extract readable strategy rules from normalized ``(State, Action)`` JSONL.

Input is the per-turn JSONL produced by :mod:`bots.tools.vpa_normalize`
(``meta``/``state``/``actions`` records).  The methodology is described in
``bots/research/RULE-DISTILLATION.md``: cluster games by playing style first,
then mine frequent action patterns per race, phase and cluster, and finally
emit draft StrategyProfile cards (schema: ``bots/STRATEGY-PROFILE.md``).

The module is deliberately dependency-free (standard library only):

* **features per turn** -- action-type counts, build actions, expansion,
  fleet/planet/base sizes, credits, contacts, tax level, phase;
* **features per game** -- rates, build priorities, expansion pace, fleet
  growth, combat/loss counts and four style signals
  (``aggressive`` / ``economic`` / ``defensive`` / ``capture``);
* **style clustering** -- deterministic k-means (farthest-first init) or
  plain thresholds, both implemented in pure Python;
* **frequent patterns** -- action n-grams and associations
  "A within N turns -> B", mined separately overall, by race, by phase and
  by cluster;
* **output** -- a JSON report, a Markdown digest and draft
  ``StrategyProfile`` cards (JSON).

Outcomes are not actions
------------------------
``lose_*`` records are *not* player decisions: they are structures that
shrank (famine, combat, stale/corrected client data).  The same holds for
``foreign_owner_change`` (an observation), ``*_lost`` and ``base_tech_down``.
They are counted as features/outcomes but excluded from the action sequences
used for n-grams and associations (see :func:`is_player_action`).

CLI examples::

    # one or more JSONL files
    python -m bots.tools.rule_extract /tmp/opencode/vpanorm/out/*.jsonl \\
        --out-dir /tmp/opencode/rule-extract

    # a directory of JSONL files, threshold clustering, top 10 rules per group
    python -m bots.tools.rule_extract /tmp/opencode/vpanorm/out \\
        --cluster-method thresholds --top 10
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

__all__ = [
    "RACE_NAMES",
    "STYLE_DIMENSIONS",
    "NON_ACTION_TYPES",
    "is_player_action",
    "race_label",
    "load_jsonl",
    "load_records",
    "Game",
    "group_games",
    "TurnFeatures",
    "GameFeatures",
    "assign_turn_phases",
    "extract_turn_features",
    "extract_game_features",
    "classify_style",
    "kmeans",
    "cluster_games",
    "ngram_events",
    "association_events",
    "mine_patterns",
    "build_cards",
    "build_report",
    "render_markdown",
    "write_outputs",
    "extract_rules",
    "ExtractConfig",
    "main",
]

#: Short labels for the eleven VGA Planets races (used only for grouping).
RACE_NAMES: dict[int, str] = {
    1: "Federation",
    2: "Lizards",
    3: "Birds",
    4: "Fascists",
    5: "Privateers",
    6: "Cyborg",
    7: "Crystals",
    8: "Empire",
    9: "Robots",
    10: "Rebels",
    11: "Colonies",
}

#: Style dimensions, also the tie-break order for cluster labels.
STYLE_DIMENSIONS: tuple[str, ...] = ("aggressive", "economic", "defensive", "capture")

PHASES: tuple[str, ...] = ("early", "mid", "late")

#: Types that are observations/outcomes rather than player decisions.
NON_ACTION_TYPES: frozenset[str] = frozenset({
    "foreign_owner_change",   # observed third-party owner change
    "planet_lost",            # outcome
    "ship_lost",              # outcome
    "base_lost",              # outcome
    "base_tech_down",         # impossible delta (data correction/rebuild)
})

#: Semantic buckets used by the per-game features.
BUILD_ACTIONS: frozenset[str] = frozenset({
    "build_mines", "build_factories", "build_defense",
    "build_base", "build_base_defense", "build_fighters", "build_ship",
    "base_tech_up", "set_build_queue", "set_base_order",
})
EXPANSION_ACTIONS: frozenset[str] = frozenset({
    "colonize", "colonize_unconfirmed",
})
COMBAT_ACTIONS: frozenset[str] = frozenset({
    "ship_acquired", "ship_acquired_unconfirmed",
    "base_captured", "base_captured_unconfirmed",
})
LOGISTICS_ACTIONS: frozenset[str] = frozenset({
    "load_cargo", "unload_cargo", "transfer_cargo", "set_transfer_order",
})
TAX_ACTIONS: frozenset[str] = frozenset({"set_tax", "set_native_tax"})


def is_player_action(action_type: str) -> bool:
    """True when ``action_type`` is a decision, not an outcome/observation."""
    return (not action_type.startswith("lose_")
            and action_type not in NON_ACTION_TYPES)


def race_label(race: int) -> str:
    """``1`` -> ``"1:Federation"`` (stable grouping key)."""
    return f"{race}:{RACE_NAMES.get(race, 'Unknown')}"


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Read a JSONL file, skipping blank lines, with line-numbered errors."""
    path = Path(path)
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{lineno}: expected a JSON object")
            records.append(obj)
    return records


def _input_files(paths: Iterable[str | Path]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(path.glob("*.jsonl")))
        else:
            files.append(path)
    # de-duplicate while keeping order
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def load_records(paths: Iterable[str | Path], *,
                 strip_report: bool = True) -> list[dict[str, Any]]:
    """Load records from files/directories.

    ``report_raw`` (the full ``otchet`` text repeated on every turn) is dropped
    by default: rule extraction never needs it and it dominates memory use.
    """
    records: list[dict[str, Any]] = []
    for path in _input_files(paths):
        for record in load_jsonl(path):
            if strip_report:
                record.pop("report_raw", None)
            record.setdefault("_source_file", str(path))
            records.append(record)
    return records


# ---------------------------------------------------------------------------
# games
# ---------------------------------------------------------------------------

@dataclass
class Game:
    """One player's turns in one database, sorted by turn number."""

    key: str
    source: str
    race: int
    records: list[dict[str, Any]] = field(repr=False)

    @property
    def turns(self) -> list[int]:
        return [int(r.get("meta", {}).get("turn", 0)) for r in self.records]


def group_games(records: Iterable[dict[str, Any]]) -> list[Game]:
    """Group flat JSONL records into games by ``(source_db, race)``."""
    grouped: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for record in records:
        meta = record.get("meta") or {}
        source = meta.get("source_db") or record.get("_source_file") or "unknown"
        race = int(meta.get("race", 0) or 0)
        key = f"{source}#race{race}"
        if key not in grouped:
            grouped[key] = {"source": str(source), "race": race, "records": []}
            order.append(key)
        grouped[key]["records"].append(record)

    games: list[Game] = []
    for key in order:
        item = grouped[key]
        recs = sorted(item["records"],
                      key=lambda r: int(r.get("meta", {}).get("turn", 0)))
        games.append(Game(key=key, source=item["source"],
                          race=item["race"], records=recs))
    return games


def _state(record: dict[str, Any]) -> dict[str, Any]:
    return record.get("state") or {}


def _actions(record: dict[str, Any]) -> list[dict[str, Any]]:
    return record.get("actions") or []


# ---------------------------------------------------------------------------
# phases
# ---------------------------------------------------------------------------

def _phase_by_fraction(fraction: float) -> str:
    if fraction < 1.0 / 3.0:
        return "early"
    if fraction < 2.0 / 3.0:
        return "mid"
    return "late"


def assign_turn_phases(game: Game, mode: str = "turn") -> dict[int, str]:
    """Map every turn of ``game`` to ``early``/``mid``/``late``.

    ``mode="turn"`` uses thirds of the observed turn range.
    ``mode="state"`` uses a development score built from owned planets and
    bases (relative to the game's own maxima), which handles games whose turns
    are unevenly spaced or truncated.
    """
    turns = game.turns
    if not turns:
        return {}
    first, last = min(turns), max(turns)
    if mode == "state":
        planets = {t: len(_state(r).get("planets") or [])
                   for t, r in zip(turns, game.records)}
        bases = {t: len(_state(r).get("bases") or [])
                 for t, r in zip(turns, game.records)}
        max_planets = max(planets.values()) or 0
        max_bases = max(bases.values()) or 0
        return {
            t: _phase_by_fraction(
                0.6 * (planets[t] / max_planets if max_planets else 0.0)
                + 0.4 * (bases[t] / max_bases if max_bases else 0.0))
            for t in turns
        }
    span = last - first
    return {t: _phase_by_fraction((t - first) / span if span else 0.0)
            for t in turns}


# ---------------------------------------------------------------------------
# features per turn
# ---------------------------------------------------------------------------

@dataclass
class TurnFeatures:
    turn: int
    phase: str
    action_counts: dict[str, int]
    n_actions: int          # player actions only
    n_outcomes: int         # lose_* / observations / losses
    build_actions: int
    colonize: int
    combat: int
    losses: int
    planets: int
    ships: int
    bases: int
    credits: int | None
    contact_ships: int
    contact_planets: int
    mean_tax: float | None
    score: dict[str, int] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn": self.turn, "phase": self.phase,
            "action_counts": self.action_counts,
            "n_actions": self.n_actions, "n_outcomes": self.n_outcomes,
            "build_actions": self.build_actions, "colonize": self.colonize,
            "combat": self.combat, "losses": self.losses,
            "planets": self.planets, "ships": self.ships, "bases": self.bases,
            "credits": self.credits, "contact_ships": self.contact_ships,
            "contact_planets": self.contact_planets,
            "mean_tax": self.mean_tax, "score": self.score,
        }


def extract_turn_features(game: Game, *,
                          phase_mode: str = "turn") -> list[TurnFeatures]:
    """Per-turn feature vector for one game."""
    phases = assign_turn_phases(game, phase_mode)
    out: list[TurnFeatures] = []
    for record in game.records:
        turn = int(record.get("meta", {}).get("turn", 0))
        state = _state(record)
        actions = _actions(record)
        counts = Counter(str(a.get("type", "?")) for a in actions)
        n_actions = sum(n for typ, n in counts.items()
                        if is_player_action(typ))
        n_outcomes = sum(n for typ, n in counts.items()
                         if not is_player_action(typ))
        planets = state.get("planets") or []
        taxes = [p.get("Ctax") for p in planets
                 if isinstance(p.get("Ctax"), int) and p.get("Ctax") >= 0]
        contacts = state.get("contacts") or {}
        out.append(TurnFeatures(
            turn=turn,
            phase=phases.get(turn, "late"),
            action_counts=dict(sorted(counts.items())),
            n_actions=n_actions,
            n_outcomes=n_outcomes,
            build_actions=sum(n for typ, n in counts.items()
                              if typ in BUILD_ACTIONS),
            colonize=sum(n for typ, n in counts.items()
                         if typ in EXPANSION_ACTIONS),
            combat=sum(n for typ, n in counts.items()
                       if typ in COMBAT_ACTIONS),
            losses=sum(n for typ, n in counts.items()
                       if typ.endswith("_lost") or typ.startswith("lose_")),
            planets=len(planets),
            ships=len(state.get("ships") or []),
            bases=len(state.get("bases") or []),
            credits=state.get("credits"),
            contact_ships=sum((contacts.get("ships") or {}).values()),
            contact_planets=sum((contacts.get("planets") or {}).values()),
            mean_tax=(sum(taxes) / len(taxes)) if taxes else None,
            score=state.get("score"),
        ))
    return out


# ---------------------------------------------------------------------------
# features per game
# ---------------------------------------------------------------------------

@dataclass
class GameFeatures:
    key: str
    source: str
    race: int
    turns: int
    first_turn: int
    last_turn: int
    action_counts: dict[str, int]
    player_actions: int
    outcomes: int
    turns_with_actions: int
    build_counts: dict[str, int]
    build_priority: dict[str, float]
    expansion: int
    combat: int
    losses: int
    movement: int
    logistics: int
    tax_changes: int
    planets_start: int
    planets_end: int
    ships_start: int
    ships_end: int
    bases_start: int
    bases_end: int
    ships_built: int
    ships_lost: int
    fleet_growth: int
    expansion_pace: float
    actions_per_turn: float
    mean_credits: float | None
    mean_tax: float | None
    tax_policy: str
    style_raw: dict[str, float]
    phase_action_counts: dict[str, dict[str, int]]

    def summary(self) -> dict[str, Any]:
        return {
            "key": self.key, "source": self.source, "race": self.race,
            "turns": self.turns, "turn_range": [self.first_turn, self.last_turn],
            "player_actions": self.player_actions,
            "outcomes": self.outcomes,
            "expansion": self.expansion,
            "combat": self.combat, "losses": self.losses,
            "fleet_growth": self.fleet_growth,
            "expansion_pace": round(self.expansion_pace, 3),
            "actions_per_turn": round(self.actions_per_turn, 3),
            "tax_policy": self.tax_policy,
            "style_raw": {k: round(v, 3) for k, v in self.style_raw.items()},
            "build_priority": {k: round(v, 3)
                               for k, v in list(self.build_priority.items())[:6]},
        }


def _tax_policy(mean_tax: float | None) -> str:
    if mean_tax is None:
        return "unknown"
    if mean_tax < 4.0:
        return "growth"
    if mean_tax < 8.0:
        return "balanced"
    return "max"


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def extract_game_features(game: Game, *,
                          phase_mode: str = "turn") -> GameFeatures:
    """Aggregate one game into rates, priorities and style signals."""
    turn_features = extract_turn_features(game, phase_mode=phase_mode)
    counts: Counter[str] = Counter()
    for tf in turn_features:
        counts.update(tf.action_counts)

    player_actions = sum(tf.n_actions for tf in turn_features)
    outcomes = sum(tf.n_outcomes for tf in turn_features)
    build_counts = {typ: n for typ, n in counts.items()
                    if typ in BUILD_ACTIONS}
    total_builds = sum(build_counts.values()) or 0
    build_priority = {
        typ: n / total_builds
        for typ, n in sorted(build_counts.items(),
                             key=lambda kv: (-kv[1], kv[0]))
    }
    first = turn_features[0] if turn_features else None
    last = turn_features[-1] if turn_features else None
    turns = len(turn_features)

    phase_counts: dict[str, Counter[str]] = {p: Counter() for p in PHASES}
    for tf in turn_features:
        phase_counts[tf.phase].update(tf.action_counts)

    credits = [float(tf.credits) for tf in turn_features
               if isinstance(tf.credits, int)]
    taxes = [tf.mean_tax for tf in turn_features
             if tf.mean_tax is not None]
    mean_tax = _mean(taxes)

    ships_start = first.ships if first else 0
    ships_end = last.ships if last else 0
    fleet_growth = ships_end - ships_start
    ships_built = counts.get("build_ship", 0)
    ships_lost = counts.get("ship_lost", 0)

    gf = GameFeatures(
        key=game.key, source=game.source, race=game.race, turns=turns,
        first_turn=first.turn if first else 0,
        last_turn=last.turn if last else 0,
        action_counts=dict(sorted(counts.items())),
        player_actions=player_actions, outcomes=outcomes,
        turns_with_actions=sum(1 for tf in turn_features if tf.n_actions),
        build_counts=dict(sorted(build_counts.items())),
        build_priority=build_priority,
        expansion=sum(n for typ, n in counts.items()
                      if typ in EXPANSION_ACTIONS),
        combat=sum(n for typ, n in counts.items() if typ in COMBAT_ACTIONS),
        losses=sum(n for typ, n in counts.items()
                   if typ.endswith("_lost") or typ.startswith("lose_")),
        movement=counts.get("move_ship", 0),
        logistics=sum(n for typ, n in counts.items()
                      if typ in LOGISTICS_ACTIONS),
        tax_changes=sum(n for typ, n in counts.items() if typ in TAX_ACTIONS),
        planets_start=first.planets if first else 0,
        planets_end=last.planets if last else 0,
        ships_start=ships_start, ships_end=ships_end,
        bases_start=first.bases if first else 0,
        bases_end=last.bases if last else 0,
        ships_built=ships_built, ships_lost=ships_lost,
        fleet_growth=fleet_growth,
        expansion_pace=(sum(n for typ, n in counts.items()
                            if typ in EXPANSION_ACTIONS) / turns
                        if turns else 0.0),
        actions_per_turn=(player_actions / turns if turns else 0.0),
        mean_credits=_mean(credits),
        mean_tax=mean_tax,
        tax_policy=_tax_policy(mean_tax),
        style_raw={},
        phase_action_counts={p: dict(sorted(c.items()))
                             for p, c in phase_counts.items()},
    )
    gf.style_raw = _style_raw(gf)
    return gf


def _style_raw(gf: GameFeatures) -> dict[str, float]:
    """Unnormalized style signals (per-turn rates, then min-max normalized)."""
    turns = max(gf.turns, 1)
    builds = gf.build_counts
    aggressive = (gf.movement + 2 * gf.combat
                  + builds.get("build_ship", 0)
                  + builds.get("build_fighters", 0)) / turns
    economic = (builds.get("build_mines", 0)
                + builds.get("build_factories", 0)
                + builds.get("set_build_queue", 0)
                + builds.get("base_tech_up", 0)
                + gf.logistics) / turns
    defensive = (builds.get("build_defense", 0)
                 + builds.get("build_base_defense", 0)
                 + builds.get("build_base", 0)
                 + builds.get("build_fighters", 0)
                 + gf.action_counts.get("set_tax", 0)) / turns
    capture = (gf.combat + gf.expansion
               + gf.action_counts.get("ship_acquired_unconfirmed", 0)) / turns
    return {
        "aggressive": aggressive,
        "economic": economic,
        "defensive": defensive,
        "capture": capture,
    }


def _normalize_signals(raw: dict[str, dict[str, float]]
                       ) -> dict[str, dict[str, float]]:
    """Turn raw style rates into a per-game style mix (shares summing to 1).

    A share vector describes *what kind* of play dominates a game, independent
    of its absolute intensity (a quiet game and a busy game with the same mix
    land in the same place).  Games with no actions get equal shares.
    """
    out: dict[str, dict[str, float]] = {}
    for key, values in raw.items():
        total = sum(max(0.0, values.get(dim, 0.0))
                    for dim in STYLE_DIMENSIONS)
        out[key] = {
            dim: (max(0.0, values.get(dim, 0.0)) / total if total
                  else 1.0 / len(STYLE_DIMENSIONS))
            for dim in STYLE_DIMENSIONS
        }
    return out


# ---------------------------------------------------------------------------
# clustering
# ---------------------------------------------------------------------------

def classify_style(signals: dict[str, float],
                   threshold: float = 0.5) -> str:
    """Pick the dominant style when it clears ``threshold``, else balanced."""
    best = max(STYLE_DIMENSIONS,
               key=lambda d: (signals.get(d, 0.0),
                              -STYLE_DIMENSIONS.index(d)))
    return best if signals.get(best, 0.0) >= threshold else "balanced"


def _dist2(a: Sequence[float], b: Sequence[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b))


def kmeans(points: Sequence[Sequence[float]], k: int, *,
           max_iter: int = 100) -> tuple[list[int], list[list[float]]]:
    """Deterministic k-means with farthest-first initialization.

    Returns ``(assignments, centroids)``.  If fewer than ``k`` distinct points
    exist, the effective ``k`` is smaller (duplicate centroids are dropped).
    """
    if not points:
        return [], []
    k = max(1, min(k, len(points)))
    centroids: list[list[float]] = [list(points[0])]
    while len(centroids) < k:
        best: tuple[float, Sequence[float]] | None = None
        for point in points:
            d = min(_dist2(point, c) for c in centroids)
            if best is None or d > best[0]:
                best = (d, point)
        if best is None or best[0] == 0.0:
            break  # no distinct point left
        centroids.append(list(best[1]))

    assignments = [-1] * len(points)
    for _ in range(max_iter):
        new = [min(range(len(centroids)),
                   key=lambda c: _dist2(point, centroids[c]))
               for point in points]
        if new == assignments:
            break
        assignments = new
        for c in range(len(centroids)):
            members = [points[i] for i, a in enumerate(assignments) if a == c]
            if members:
                centroids[c] = [sum(v) / len(members)
                                for v in zip(*members)]
    return assignments, centroids


def _label_clusters(centroids: Sequence[Sequence[float]]) -> list[str]:
    labels: list[str] = []
    used: Counter[str] = Counter()
    for centroid in centroids:
        signals = {dim: centroid[i] if i < len(centroid) else 0.0
                   for i, dim in enumerate(STYLE_DIMENSIONS)}
        label = classify_style(signals, threshold=0.0)
        used[label] += 1
        labels.append(label if used[label] == 1 else f"{label}-{used[label]}")
    return labels


def cluster_games(features: Sequence[GameFeatures],
                  signals: dict[str, dict[str, float]], *,
                  method: str = "kmeans", k: int = 4,
                  threshold: float = 0.5) -> tuple[dict[str, str], dict[str, Any]]:
    """Assign a style label to every game.

    Returns ``(labels_by_game_key, info)``; ``info`` is JSON-ready and
    contains the method, centroids/members and mean signals per cluster.
    """
    keys = [f.key for f in features]
    if method == "thresholds":
        labels = {key: classify_style(signals[key], threshold) for key in keys}
        info: dict[str, Any] = {"method": "thresholds", "threshold": threshold,
                                "clusters": []}
        for label in sorted(set(labels.values())):
            members = [key for key in keys if labels[key] == label]
            info["clusters"].append({
                "label": label, "games": members,
                "races": sorted({f.race for f in features
                                 if f.key in members}),
                "mean_signals": _mean_signals(signals, members),
            })
        return labels, info

    points = [[signals[key][dim] for dim in STYLE_DIMENSIONS] for key in keys]
    assignments, centroids = kmeans(points, k)
    centroid_labels = _label_clusters(centroids)
    labels = {key: centroid_labels[assignments[i]]
              for i, key in enumerate(keys)}
    clusters: list[dict[str, Any]] = []
    for index, label in enumerate(centroid_labels):
        members = [key for key, a in zip(keys, assignments) if a == index]
        if not members:
            continue
        clusters.append({
            "label": label,
            "games": members,
            "races": sorted({f.race for f in features if f.key in members}),
            "centroid": {dim: round(centroids[index][i], 4)
                         for i, dim in enumerate(STYLE_DIMENSIONS)},
            "mean_signals": _mean_signals(signals, members),
        })
    clusters.sort(key=lambda c: c["label"])
    return labels, {"method": "kmeans", "k": len(centroids),
                    "clusters": clusters}


def _mean_signals(signals: dict[str, dict[str, float]],
                  keys: Sequence[str]) -> dict[str, float]:
    if not keys:
        return {}
    return {dim: round(sum(signals[k][dim] for k in keys) / len(keys), 4)
            for dim in STYLE_DIMENSIONS}


# ---------------------------------------------------------------------------
# action sequences and pattern mining
# ---------------------------------------------------------------------------

def action_sequence(game: Game) -> list[tuple[int, str]]:
    """``(turn, action_type)`` for player actions only, in file order."""
    sequence: list[tuple[int, str]] = []
    for record in game.records:
        turn = int(record.get("meta", {}).get("turn", 0))
        for action in _actions(record):
            typ = str(action.get("type", "?"))
            if is_player_action(typ):
                sequence.append((turn, typ))
    return sequence


def ngram_events(sequence: Sequence[tuple[int, str]], n: int,
                 max_gap: int = 1) -> Iterator[tuple[tuple[str, ...], int]]:
    """Yield ``(n-gram, turn_of_first_action)``.

    Consecutive actions must be at most ``max_gap`` turns apart (0 = same
    turn), which prevents n-grams from spanning unrelated parts of the game.
    """
    if n < 1:
        return
    for i in range(len(sequence) - n + 1):
        window = sequence[i:i + n]
        if all(window[j + 1][0] - window[j][0] <= max_gap
               for j in range(n - 1)):
            yield tuple(typ for _, typ in window), window[0][0]


def association_events(sequence: Sequence[tuple[int, str]], window: int = 5,
                       allow_self: bool = False
                       ) -> tuple[list[tuple[tuple[str, str], int]],
                                  list[tuple[str, int]]]:
    """Return ``(pairs, starts)`` for "A in a turn -> B within ``window`` turns".

    Associations are evaluated per turn, not per action: all actions of a turn
    are collapsed into a set, so a busy turn with 100 actions does not inflate
    the evidence for every pair.  ``pairs`` holds ``((A, B), turn_of_A)`` once
    per A occurrence and B type; ``starts`` holds ``(A, turn_of_A)`` when at
    least one successor exists, so ``confidence = pairs / starts`` stays in
    ``0..1``.
    """
    turns: dict[int, set[str]] = {}
    order: list[int] = []
    for turn, typ in sequence:
        if turn not in turns:
            turns[turn] = set()
            order.append(turn)
        turns[turn].add(typ)

    pairs: list[tuple[tuple[str, str], int]] = []
    starts: list[tuple[str, int]] = []
    for index, turn in enumerate(order):
        for first in sorted(turns[turn]):
            seen: set[str] = set()
            has_successor = False
            for later_turn in order[index:]:
                if later_turn - turn > window:
                    break
                for later in sorted(turns[later_turn]):
                    if later_turn == turn and later == first:
                        continue
                    if not allow_self and later == first:
                        continue
                    has_successor = True
                    if later in seen:
                        continue
                    seen.add(later)
                    pairs.append(((first, later), turn))
            if has_successor:
                starts.append((first, turn))
    return pairs, starts


@dataclass
class Pattern:
    kind: str                 # "ngram" | "association"
    items: tuple[str, ...]
    phase: str | None
    occurrences: int
    games: int
    confidence: float | None = None
    lift: float | None = None
    antecedent_rate: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "items": list(self.items),
            "phase": self.phase,
            "occurrences": self.occurrences,
            "games": self.games,
        }
        if self.confidence is not None:
            data["confidence"] = round(self.confidence, 4)
        if self.lift is not None:
            data["lift"] = round(self.lift, 4)
        if self.antecedent_rate is not None:
            data["antecedent_rate"] = round(self.antecedent_rate, 4)
        return data

    def sort_key(self) -> tuple[Any, ...]:
        return (-self.games, -self.occurrences,
                -(self.lift or 0.0), -(self.confidence or 0.0), self.items)


@dataclass
class _PatternStats:
    occurrences: int = 0
    games: set[str] = field(default_factory=set)

    def add(self, game_key: str) -> None:
        self.occurrences += 1
        self.games.add(game_key)


def mine_patterns(games: Sequence[Game],
                  clusters: dict[str, str], *,
                  max_n: int = 3, window: int = 5, max_gap: int = 1,
                  min_occurrences: int = 2, min_confidence: float = 0.4,
                  min_lift: float = 1.5, max_antecedent_rate: float = 0.8,
                  allow_self: bool = False,
                  phase_mode: str = "turn") -> dict[str, Any]:
    """Mine n-grams and associations, grouped by race, phase and cluster.

    Associations are pruned by confidence, lift (``P(B | A) / P(B)``) and an
    antecedent-rate cap: an action present in most turns ("move_ship" fires
    every turn) is not an informative trigger, so its associations are
    dropped.  The cap is configurable; set it to 1.0 to keep everything.

    Returns ``{"overall": [...], "by_race": {...}, "by_phase": {...},
    "by_cluster": {...}}`` where each leaf is a sorted list of
    :class:`Pattern` dictionaries.
    """
    stats: dict[tuple[Any, ...], _PatternStats] = defaultdict(_PatternStats)
    starts: Counter[tuple[Any, ...]] = Counter()
    start_totals: Counter[tuple[Any, ...]] = Counter()
    group_turns: Counter[tuple[Any, ...]] = Counter()

    for game in games:
        sequence = action_sequence(game)
        if not sequence:
            continue
        phases = assign_turn_phases(game, phase_mode)
        cluster = clusters.get(game.key, "unclustered")
        race = race_label(game.race)

        def contexts(turn: int) -> list[tuple[str, str, str]]:
            phase = phases.get(turn, "late")
            return [
                ("overall", "all", phase),
                ("race", race, phase),
                ("phase", phase, phase),
                ("cluster", cluster, phase),
            ]

        for turn in sorted({t for t, _ in sequence}):
            for dim, value, phase in contexts(turn):
                group_turns[(dim, value, phase)] += 1

        for n in range(1, max_n + 1):
            for gram, turn in ngram_events(sequence, n, max_gap):
                for dim, value, phase in contexts(turn):
                    stats[(dim, value, phase, "ngram", gram)].add(game.key)

        pair_events, start_events = association_events(
            sequence, window, allow_self)
        for (first, second), turn in pair_events:
            for dim, value, phase in contexts(turn):
                stats[(dim, value, phase, "association",
                       (first, second))].add(game.key)
        for first, turn in start_events:
            for dim, value, phase in contexts(turn):
                starts[(dim, value, phase, first)] += 1
                start_totals[(dim, value, phase)] += 1

    result: dict[str, Any] = {
        "overall": [],
        "by_race": defaultdict(list),
        "by_phase": defaultdict(list),
        "by_cluster": defaultdict(list),
    }
    for (dim, value, phase, kind, items), st in stats.items():
        if st.occurrences < min_occurrences:
            continue
        confidence = None
        lift = None
        antecedent_rate = None
        if kind == "association":
            denominator = starts[(dim, value, phase, items[0])]
            confidence = st.occurrences / denominator if denominator else 0.0
            total = start_totals[(dim, value, phase)]
            base_rate = (starts[(dim, value, phase, items[1])] / total
                         if total else 0.0)
            lift = confidence / base_rate if base_rate else 0.0
            turns_in_group = group_turns[(dim, value, phase)]
            antecedent_rate = (denominator / turns_in_group
                               if turns_in_group else 0.0)
            if (confidence < min_confidence or lift < min_lift
                    or antecedent_rate > max_antecedent_rate):
                continue
        pattern = Pattern(kind=kind, items=tuple(items), phase=phase,
                          occurrences=st.occurrences, games=len(st.games),
                          confidence=confidence, lift=lift,
                          antecedent_rate=antecedent_rate)
        if dim == "overall":
            result["overall"].append(pattern)
        elif dim == "race":
            result["by_race"][value].append(pattern)
        elif dim == "phase":
            result["by_phase"][value].append(pattern)
        else:
            result["by_cluster"][value].append(pattern)

    def _sorted(value: Any) -> Any:
        if isinstance(value, list):
            return [p.to_dict() for p in sorted(value, key=Pattern.sort_key)]
        return {key: [p.to_dict() for p in sorted(items,
                                                key=Pattern.sort_key)]
                for key, items in sorted(value.items())}

    return {
        "overall": _sorted(result["overall"]),
        "by_race": _sorted(result["by_race"]),
        "by_phase": _sorted(result["by_phase"]),
        "by_cluster": _sorted(result["by_cluster"]),
    }


def _pattern_counts(patterns: dict[str, Any]) -> dict[str, Any]:
    def count(items: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "total": len(items),
            "ngrams": sum(1 for p in items if p["kind"] == "ngram"),
            "associations": sum(1 for p in items
                                if p["kind"] == "association"),
        }

    return {
        "overall": count(patterns["overall"]),
        "by_race": {key: count(value)
                    for key, value in patterns["by_race"].items()},
        "by_phase": {key: count(value)
                     for key, value in patterns["by_phase"].items()},
        "by_cluster": {key: count(value)
                       for key, value in patterns["by_cluster"].items()},
    }


# ---------------------------------------------------------------------------
# report and cards
# ---------------------------------------------------------------------------

@dataclass
class ExtractConfig:
    max_n: int = 3
    window: int = 5
    max_gap: int = 1
    min_occurrences: int = 2
    min_confidence: float = 0.4
    min_lift: float = 1.5
    max_antecedent_rate: float = 0.8
    k: int = 4
    cluster_method: str = "kmeans"
    threshold: float = 0.4
    phase_mode: str = "turn"
    top: int = 20
    card_top: int = 5
    allow_self: bool = False
    cards_scope: tuple[str, ...] = ("cluster", "race")

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_n": self.max_n, "window": self.window,
            "max_gap": self.max_gap,
            "min_occurrences": self.min_occurrences,
            "min_confidence": self.min_confidence,
            "min_lift": self.min_lift,
            "max_antecedent_rate": self.max_antecedent_rate,
            "k": self.k, "cluster_method": self.cluster_method,
            "threshold": self.threshold, "phase_mode": self.phase_mode,
            "top": self.top, "card_top": self.card_top,
            "allow_self": self.allow_self,
            "cards_scope": list(self.cards_scope),
        }


def _split_top(patterns: Sequence[dict[str, Any]], top: int,
               *, min_n: int = 1) -> dict[str, list[dict[str, Any]]]:
    """Split a pattern list into top n-grams and top associations."""
    selected = [p for p in patterns
                if p["kind"] == "association" or len(p["items"]) >= min_n]
    ngrams = [p for p in selected if p["kind"] == "ngram"][:top]
    associations = [p for p in selected
                    if p["kind"] == "association"][:top]
    return {"ngrams": ngrams, "associations": associations}


def build_report(games: Sequence[Game],
                 features: Sequence[GameFeatures],
                 signals: dict[str, dict[str, float]],
                 clusters: dict[str, str],
                 cluster_info: dict[str, Any],
                 patterns: dict[str, Any],
                 config: ExtractConfig,
                 *, inputs: Sequence[str] = ()) -> dict[str, Any]:
    """Assemble the machine-readable extraction report."""
    action_counts: Counter[str] = Counter()
    for feature in features:
        action_counts.update(feature.action_counts)
    player_actions = sum(f.player_actions for f in features)
    outcomes = sum(f.outcomes for f in features)

    return {
        "schema": "rule-extraction-report/v0",
        "inputs": list(inputs),
        "dataset": {
            "games": len(games),
            "races": sorted({g.race for g in games}),
            "turns": sum(f.turns for f in features),
            "actions": sum(action_counts.values()),
            "player_actions": player_actions,
            "outcomes": outcomes,
            "turns_with_actions": sum(f.turns_with_actions for f in features),
        },
        "config": config.to_dict(),
        "action_counts": dict(sorted(action_counts.items())),
        "action_classes": {
            "player_actions": [t for t in sorted(action_counts)
                               if is_player_action(t)],
            "outcomes": [t for t in sorted(action_counts)
                         if not is_player_action(t)],
        },
        "clustering": cluster_info,
        "games": [
            {**feature.summary(),
             "cluster": clusters.get(feature.key, "unclustered"),
             "signals": {dim: round(signals[feature.key][dim], 4)
                         for dim in STYLE_DIMENSIONS}}
            for feature in features
        ],
        "pattern_counts": _pattern_counts(patterns),
        "patterns": {
            "overall": _split_top(patterns["overall"], config.top, min_n=2),
            "by_phase": {phase: _split_top(items, config.top // 2, min_n=2)
                         for phase, items in patterns["by_phase"].items()},
            "by_race": {race: _split_top(items, config.top // 2, min_n=2)
                        for race, items in patterns["by_race"].items()},
            "by_cluster": {cluster: _split_top(items, config.top // 2,
                                               min_n=2)
                           for cluster, items
                           in patterns["by_cluster"].items()},
        },
    }


def _objectives(signals: dict[str, float]) -> dict[str, int]:
    """Map style signals to 0..10 objective weights of a StrategyProfile."""
    def weight(value: float) -> int:
        return max(0, min(10, round(10 * value)))

    return {
        "expand": weight(max(signals.get("economic", 0.0),
                             signals.get("capture", 0.0))),
        "economy": weight(signals.get("economic", 0.0)),
        "fleet": weight(signals.get("aggressive", 0.0)),
        "defend": weight(signals.get("defensive", 0.0)),
        "capture": weight(signals.get("capture", 0.0)),
        "tech": weight(0.5 * (signals.get("economic", 0.0)
                              + signals.get("defensive", 0.0))),
    }


def _card_rules(items: Sequence[dict[str, Any]], phase: str,
                context: str, top: int) -> list[dict[str, Any]]:
    candidates = [
        pattern for pattern in items
        if pattern["phase"] == phase
        and (pattern["kind"] == "association" or len(pattern["items"]) >= 2)
    ]
    # Associations (with measured confidence/lift) are more rule-like than
    # raw n-gram frequencies, so they come first.
    candidates.sort(key=lambda p: (
        0 if p["kind"] == "association" else 1,
        -p["games"], -(p.get("lift") or 0.0),
        -(p.get("confidence") or 0.0), -p["occurrences"], p["items"]))

    rules: list[dict[str, Any]] = []
    for pattern in candidates:
        rule: dict[str, Any] = {
            "phase": phase,
            "context": context,
            "kind": pattern["kind"],
            "support_games": pattern["games"],
            "occurrences": pattern["occurrences"],
        }
        if pattern["kind"] == "association":
            rule["when"] = pattern["items"][0]
            rule["then"] = pattern["items"][1]
            rule["confidence"] = pattern.get("confidence")
            rule["lift"] = pattern.get("lift")
        else:
            rule["then"] = pattern["items"]
        rules.append(rule)
        if len(rules) >= top:
            break
    return rules


def build_cards(features: Sequence[GameFeatures],
                signals: dict[str, dict[str, float]],
                clusters: dict[str, str],
                patterns: dict[str, Any], *,
                top: int = 5,
                scopes: Sequence[str] = ("cluster", "race")) -> list[dict[str, Any]]:
    """Draft StrategyProfile cards for clusters and/or races."""
    cards: list[dict[str, Any]] = []

    def make_card(card_id: str, scope: dict[str, Any], members: Sequence[GameFeatures],
                  patterns_for_scope: Sequence[dict[str, Any]],
                  archetype: str) -> dict[str, Any]:
        mean_signals = _mean_signals(signals, [f.key for f in members])
        member_actions: Counter[str] = Counter()
        for feature in members:
            member_actions.update(feature.action_counts)
        build: Counter[str] = Counter()
        for feature in members:
            build.update(feature.build_counts)
        total_builds = sum(build.values()) or 0
        phase_counts: dict[str, Counter[str]] = {p: Counter() for p in PHASES}
        for feature in members:
            for phase, counts in feature.phase_action_counts.items():
                phase_counts[phase].update(counts)
        turns = sum(f.turns for f in members)
        phases: dict[str, Any] = {}
        for phase in PHASES:
            action_mix = Counter(phase_counts[phase])
            player_mix = {t: n for t, n in action_mix.most_common(8)
                          if is_player_action(t)}
            phases[phase] = {
                "rules": _card_rules(patterns_for_scope, phase,
                                     f"{scope.get('type')}:{archetype}", top),
                "action_mix": player_mix,
            }
        return {
            "id": card_id,
            "version": 0,
            "draft": True,
            "race": scope.get("race"),
            "archetype": archetype,
            "description": (f"Draft profile mined from {len(members)} game(s), "
                            f"{turns} turns. Verify in a PHost tournament "
                            f"before use."),
            "scope": scope,
            "support": {
                "games": len(members),
                "turns": turns,
                "player_actions": sum(f.player_actions for f in members),
            },
            "signals": mean_signals,
            "objectives": _objectives(mean_signals),
            "priorities": {
                "build": {typ: round(n / total_builds, 3)
                          for typ, n in sorted(build.items(),
                                               key=lambda kv: (-kv[1], kv[0]))[:8]}
                if total_builds else {},
                "expansion_per_turn": round(
                    sum(f.expansion for f in members) / turns, 4)
                if turns else 0.0,
                "fleet_growth_per_turn": round(
                    sum(f.fleet_growth for f in members) / turns, 4)
                if turns else 0.0,
                "tax_policy": Counter(f.tax_policy for f in members
                                      ).most_common(1)[0][0],
                "combat_actions": sum(f.combat for f in members),
                "losses": sum(f.losses for f in members),
            },
            "phases": phases,
            "evidence": {
                "sources": sorted({f.source for f in members}),
                "races": sorted({f.race for f in members}),
                "top_actions": dict(member_actions.most_common(10)),
            },
        }

    if "cluster" in scopes:
        for cluster in cluster_info_clusters(clusters):
            members = [f for f in features if clusters.get(f.key) == cluster]
            if not members:
                continue
            archetype = cluster.split("-")[0]
            cards.append(make_card(
                f"cluster-{cluster}-v0",
                {"type": "cluster", "cluster": cluster,
                 "races": sorted({f.race for f in members})},
                members,
                patterns["by_cluster"].get(cluster, []),
                archetype))

    if "race" in scopes:
        by_race: dict[int, list[GameFeatures]] = defaultdict(list)
        for feature in features:
            by_race[feature.race].append(feature)
        for race, members in sorted(by_race.items()):
            archetype = Counter(clusters.get(f.key, "balanced")
                                for f in members).most_common(1)[0][0]
            cards.append(make_card(
                f"race-{race}-{archetype}-v0",
                {"type": "race", "race": race,
                 "cluster": archetype,
                 "races": [race]},
                members,
                patterns["by_race"].get(race_label(race), []),
                archetype.split("-")[0]))
    return cards


def cluster_info_clusters(clusters: dict[str, str]) -> list[str]:
    """Unique cluster labels in first-seen order."""
    seen: list[str] = []
    for label in clusters.values():
        if label not in seen:
            seen.append(label)
    return seen


# ---------------------------------------------------------------------------
# markdown digest
# ---------------------------------------------------------------------------

def _md_pattern(pattern: dict[str, Any]) -> str:
    items = " -> ".join(f"`{item}`" for item in pattern["items"])
    extra = f" [{pattern['phase']}]" if pattern.get("phase") else ""
    if pattern.get("confidence") is not None:
        extra += f", conf {pattern['confidence']:.2f}"
        if pattern.get("lift") is not None:
            extra += f", lift {pattern['lift']:.2f}"
    return (f"{items} — games {pattern['games']}, "
            f"occ {pattern['occurrences']}{extra}")


def _md_pattern_group(group: dict[str, list[dict[str, Any]]]) -> list[str]:
    lines: list[str] = []
    for label, items in (("n-grams", group.get("ngrams", [])),
                        ("associations", group.get("associations", []))):
        if not items:
            continue
        lines.append(f"**{label}**")
        lines.append("")
        for pattern in items[:5]:
            lines.append(f"- {_md_pattern(pattern)}")
        lines.append("")
    if not group.get("ngrams") and not group.get("associations"):
        lines += ["_none_", ""]
    return lines


def render_markdown(report: dict[str, Any], cards: Sequence[dict[str, Any]]) -> str:
    """Human-readable digest of an extraction report."""
    data = report["dataset"]
    lines: list[str] = [
        "# Rule extraction digest",
        "",
        f"Games: **{data['games']}**, turns: **{data['turns']}**, "
        f"actions: **{data['actions']}** "
        f"(player actions: {data['player_actions']}, "
        f"outcomes: {data['outcomes']}).",
        "",
        "## Clusters",
        "",
        "| cluster | games | races | centroid |",
        "|---|---:|---|---|",
    ]
    for cluster in report["clustering"]["clusters"]:
        centroid = cluster.get("centroid") or cluster.get("mean_signals", {})
        lines.append(
            f"| {cluster['label']} | {len(cluster['games'])} | "
            f"{', '.join(str(r) for r in cluster['races'])} | "
            f"{', '.join(f'{k}={v:.2f}' for k, v in centroid.items())} |")

    lines += ["", "## Games", "",
              "| game | race | turns | cluster | actions | expand | combat | "
              "fleet growth | tax |",
              "|---|---:|---:|---|---:|---:|---:|---:|---|"]
    for game in report["games"]:
        source = Path(game["source"]).name
        lines.append(
            f"| {source} | {game['race']} | {game['turns']} | "
            f"{game['cluster']} | {game['player_actions']} | "
            f"{game['expansion']} | {game['combat']} | "
            f"{game['fleet_growth']} | {game['tax_policy']} |")

    lines += ["", "## Top patterns", ""]
    lines += _md_pattern_group(report["patterns"]["overall"])

    for section, title in (("by_phase", "By phase"),
                          ("by_race", "By race"),
                          ("by_cluster", "By cluster")):
        lines += ["", f"## {title}", ""]
        for group, patterns in report["patterns"][section].items():
            lines.append(f"### {group}")
            lines.append("")
            lines += _md_pattern_group(patterns)

    lines += ["## Cards", ""]
    for card in cards:
        archetype = card["archetype"]
        rules = sum(len(p["rules"]) for p in card["phases"].values())
        lines.append(f"- `{card['id']}` ({archetype}, "
                     f"{card['support']['games']} games, {rules} rules)")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# end-to-end extraction
# ---------------------------------------------------------------------------

def extract_rules(records: Sequence[dict[str, Any]], *,
                  config: ExtractConfig | None = None,
                  inputs: Sequence[str] = ()) -> tuple[dict[str, Any],
                                                      list[dict[str, Any]]]:
    """Run the full pipeline on loaded records, returning ``(report, cards)``."""
    config = config or ExtractConfig()
    games = group_games(records)
    features = [extract_game_features(g, phase_mode=config.phase_mode)
                for g in games]
    signals = _normalize_signals({f.key: f.style_raw for f in features})
    clusters, cluster_info = cluster_games(
        features, signals, method=config.cluster_method, k=config.k,
        threshold=config.threshold)
    patterns = mine_patterns(
        games, clusters, max_n=config.max_n, window=config.window,
        max_gap=config.max_gap, min_occurrences=config.min_occurrences,
        min_confidence=config.min_confidence, min_lift=config.min_lift,
        max_antecedent_rate=config.max_antecedent_rate,
        allow_self=config.allow_self, phase_mode=config.phase_mode)
    report = build_report(games, features, signals, clusters, cluster_info,
                          patterns, config, inputs=inputs)
    cards = build_cards(features, signals, clusters, patterns,
                        top=config.card_top, scopes=config.cards_scope)
    return report, cards


def write_outputs(report: dict[str, Any], cards: Sequence[dict[str, Any]],
                  out_dir: str | Path, *,
                  report_name: str = "report.json",
                  cards_name: str = "cards.json",
                  markdown_name: str | None = "report.md"
                  ) -> dict[str, Path]:
    """Write report/cards (and Markdown) into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "report": out / report_name,
        "cards": out / cards_name,
    }
    paths["report"].write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    paths["cards"].write_text(
        json.dumps(list(cards), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    if markdown_name:
        paths["markdown"] = out / markdown_name
        paths["markdown"].write_text(render_markdown(report, cards),
                                     encoding="utf-8")
    return paths


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rule_extract",
        description="Extract strategy rules from normalized (State, Action) "
                    "JSONL")
    p.add_argument("inputs", nargs="+",
                   help="JSONL files or directories with *.jsonl")
    p.add_argument("--out-dir", default=None,
                   help="write report.json/cards.json/report.md here "
                        "(default: print combined JSON to stdout)")
    p.add_argument("--top", type=int, default=20,
                   help="patterns per group in the report (default 20)")
    p.add_argument("--card-top", type=int, default=5,
                   help="rules per phase in a draft card (default 5)")
    p.add_argument("--max-n", type=int, default=3,
                   help="maximum action n-gram length (default 3)")
    p.add_argument("--window", type=int, default=5,
                   help="association window in turns (default 5)")
    p.add_argument("--max-gap", type=int, default=1,
                   help="max turn gap inside an n-gram (default 1)")
    p.add_argument("--min-occurrences", type=int, default=2,
                   help="minimum pattern occurrences (default 2)")
    p.add_argument("--min-confidence", type=float, default=0.4,
                   help="minimum association confidence (default 0.4)")
    p.add_argument("--min-lift", type=float, default=1.5,
                   help="minimum association lift over the base rate "
                        "(default 1.5)")
    p.add_argument("--max-antecedent-rate", type=float, default=0.8,
                   help="drop associations whose trigger appears in more "
                        "than this share of turns (default 0.8; 1.0 keeps all)")
    p.add_argument("--k", type=int, default=4,
                   help="k for k-means clustering (default 4)")
    p.add_argument("--cluster-method", choices=("kmeans", "thresholds"),
                   default="kmeans",
                   help="style clustering method (default kmeans)")
    p.add_argument("--threshold", type=float, default=0.5,
                   help="style threshold for --cluster-method thresholds")
    p.add_argument("--phase-mode", choices=("turn", "state"), default="turn",
                   help="phase assignment: turn thirds or state development")
    p.add_argument("--allow-self", action="store_true",
                   help="keep A -> A associations")
    p.add_argument("--cards-scope", choices=("cluster", "race", "both"),
                   default="both",
                   help="which draft cards to emit (default both)")
    p.add_argument("--quiet", action="store_true",
                   help="do not print output paths")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = ExtractConfig(
        max_n=args.max_n, window=args.window, max_gap=args.max_gap,
        min_occurrences=args.min_occurrences,
        min_confidence=args.min_confidence, min_lift=args.min_lift, k=args.k,
        max_antecedent_rate=args.max_antecedent_rate,
        cluster_method=args.cluster_method, threshold=args.threshold,
        phase_mode=args.phase_mode, top=args.top,
        card_top=args.card_top, allow_self=args.allow_self,
        cards_scope=(("cluster",) if args.cards_scope == "cluster"
                     else ("race",) if args.cards_scope == "race"
                     else ("cluster", "race")))
    records = load_records(args.inputs)
    report, cards = extract_rules(records, config=config, inputs=args.inputs)

    if args.out_dir:
        paths = write_outputs(report, cards, args.out_dir)
        if not args.quiet:
            for name, path in paths.items():
                print(f"{name}: {path}", file=sys.stderr)
    else:
        json.dump({"report": report, "cards": cards}, sys.stdout,
                  ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
