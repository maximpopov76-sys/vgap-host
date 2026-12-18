# Probe metrics

`bots/tools/probe_metrics.py` collects per-race, per-seat and per-turn
metrics from an arena match archive and reports them as deterministic JSON
and Markdown.  It is meant for the multi-bot probes (several bots in one
match, or one bot playing every race), but works on any arena archive,
including the older `mp` vs `opponent` ones.

```bash
python -m bots.tools.probe_metrics ARCHIVE \
    [--json-out PATH] [--md-out PATH] [--turns N] \
    [--trajectory] [--timings-json PATH] [--json]
```

* Without output flags the Markdown report is printed; `--json` prints the
  JSON document instead.
* `--json-out` / `--md-out` write files (parent directories are created).
  When a file is requested and `--json` is not given, nothing is printed.
* `--turns N` analyzes archive turns 1..N only (the final record is then
  turn N or the last available turn before it).
* `--trajectory` adds the full per-turn metric series of every race to the
  JSON (the trajectory summary is always present).
* `--timings-json` merges an external timing document (for example the
  post-analysis steps measured by a wrapper) into `timings.external`.

The same command works for all three planned probes because the seats come
from `match.json`:

```bash
# Probe 1: The Q (6 races) vs our bot (5 races) in one match
python -m bots.tools.probe_metrics arena/matches/<probe1> \
    --json-out /tmp/opencode/theq_metrics/probe1.json \
    --md-out /tmp/opencode/theq_metrics/probe1.md

# Probe 2: The Q (4) vs Romulus (4) vs mpBot (3)
python -m bots.tools.probe_metrics arena/matches/<probe2> \
    --json-out /tmp/opencode/theq_metrics/probe2.json \
    --md-out /tmp/opencode/theq_metrics/probe2.md

# Probe 3: mpBot alone in all 11 races (one seat, opponent "self")
python -m bots.tools.probe_metrics arena/matches/<probe3> \
    --json-out /tmp/opencode/theq_metrics/probe3.json \
    --md-out /tmp/opencode/theq_metrics/probe3.md
```

## Inputs

* `turns.tar.gz` (or a live `turns/` directory) with
  `turns/tNNN/rst/playerN.rst`; every available turn and race is parsed.
  Missing turns or races are reported in `warnings` / `missing_turns`, not
  treated as an error.
* `match.json` for `match_id`, `seed`, `opponent`, requested/completed
  turns, `races`, the upcoming `seats` list, official `scores` (per race
  and per seat), `stage_totals` and, when present, `history`.
* `state.json` / `progress.json` for elapsed time, completed turns and
  per-turn `history` (the state history wins when it carries `stages`).
* `logs.tar.gz` (`logs/run.log`) for the optional timing fallback.
* `vpa/HULLFUNC.TXT` when the archive ships one: hull functions for the
  alchemy/refinery classification.

## Seat mapping

`match.json` is read in this order:

1. `seats`: a list `[{"name", "driver", "races"}]` or a mapping
   `name -> {"driver", "races"}` (also nested under `{"seats": ...}`).
   `races` may be a list or a range string such as `"1-6,8"`.
2. `races`: the legacy `{"mp": [...], "opponent": [...]}` mapping, with
   the opponent name taken from `opponent` (`self`/`none` means a single
   seat).
3. `state.json` `config.bot_races` (seat `mp`).
4. `progress.json` `mp_races` / `opponent_races`.

Seats with the same name are merged; a race claimed by two different
seats stays with the first one and produces a warning.  Races covered by
no seat are collected in an `unassigned` seat.  A one-seat match (a bot
playing all eleven races) is just one seat with eleven races.

## Metric definitions

All values are per race and come from that race's RST at the given turn.
Sums over planets only include planets owned by the race (`pNum` equals
the RST player); ship cargo and base stores are not added to the planet
totals.

| Key | Definition |
|---|---|
| `planets` | owned planet records |
| `colonies` | owned planets with `colonists > 0` |
| `bases` | owned starbases |
| `factories`, `mines`, `defense_posts` | sums over owned planets |
| `supplies`, `credits` | sums over owned planets |
| `colonists`, `natives`, `population` | sums over owned planets; `population = colonists + natives` |
| `mined_T/D/M/N` | sum of `Tmined`/`Dmined`/`Mmined`/`Nmined` over owned planets |
| `mined_total` | `mined_T + mined_D + mined_M + mined_N` |
| `ground_T/D/M/N`, `ground_total` | remaining minerals in the ground (same sum) |
| `mineral_wealth` | `ground_total + mined_total` |
| `ships` | owned ship records |
| `warships` | owned ships whose hull has a weapon, torpedo tube or fighter bay |
| `freighters` | owned ships with no weapon, tube or bay |
| `alchemy_ships` | owned ships whose hull has the Alchemy function |
| `refinery_ships` | owned ships whose hull has Refinery/Advanced Refinery |
| `dry_ships` | owned ships with fuel (`eleN`) `< 1` (`fleet_fuel_state`) |
| `tech_E/H/W/T` | max `Etech`/`Htech`/`Wtech`/`Ttech` over owned bases (0 without a base) |
| `tech_total` | `tech_E + tech_H + tech_W + tech_T` |
| `base_defense` | sum of `defense` over owned bases |
| `score` | Tim's score of the race from the RST general section: `planets*10 + combat_ships*10 + freighters + bases*120` |
| `score_planets`, `score_combat_ships`, `score_freighters`, `score_bases` | the four score components stored in the RST |
| `hull_counts` | owned ships per hull id (`{"105": 2}`); nested, not averaged |
| `rst_turn` | turn number written inside the RST |

`warships + freighters + alchemy_ships + refinery_ships == ships`: the
classification is a partition, and support hulls (alchemy/refinery) win
over the warship test even when they carry weapons.

The final record also carries `<key>_start` and `<key>_growth` for
`planets`, `bases`, `ships`, `mined_total` and `score`, relative to the
first archived turn of that race.

### Milestones

| Key | Definition |
|---|---|
| `merlin_turn` | first turn with `alchemy_ships >= 1` |
| `ship_500_turn` | first turn with owned `ships >= 500` |
| `first_base_turn` | first turn with `bases >= 1` |
| `first_colony_turn` | first turn with `colonies >= 1` |

`null` means the milestone did not happen in the analyzed turns.  The
500-ship limit is counted per race (owned ships), not as the global number
of ship slots in the game.

### Averages

For every seat, `averages` is the arithmetic mean of every numeric final
metric over the seat's races that have a final RST (`turn` and `rst_turn`
are excluded), rounded to six decimals; there is no weighting by turns or
by races with missing RSTs.  `score_total` and `official_score_total` are
sums.  Milestone averages use only races where the milestone happened and
report `count`, `min`, `max` and `by_race`.

## Final RST vs official score

The last archived RST is normally the input of the final turn.  The
official `match.json` scores are from `scores.rst_turn` (usually one turn
later, after the final turn was resolved) and are reported separately in
`races[*].official` and `seats[*].official_score_*`; they are never mixed
into the RST metrics or averages.  The per-seat totals come from
`scores.races` when available and fall back to the `scores.seats` rows
(`official_score_source` says which).  `18_dec_003_50t_idlefix_romulus`,
for example, archives turns 1..50 while its official totals are from RST
turn 51 (mp 4950, opponent 9504).  The tool emits a warning for this
offset.

## JSON schema

```text
{
  "schema": 1,
  "meta": {
    "match_id", "seed", "opponent", "series", "finished",
    "turns_requested", "turns_completed", "turns_analyzed",
    "first_turn", "last_turn", "official_rst_turn",
    "durations": {"match_seconds", "seconds_per_turn",
                  "started", "finished_at"},
    "seats": [{"name", "driver", "races"}],
    "race_owner": {"1": "seat", ...}
  },
  "seats": [{
    "name", "driver", "races", "race_count", "races_with_metrics",
    "score_total", "score_mean",
    "official_score_total", "official_score_mean",
    "official_score_source": "races" | "seats" | null,
    "averages": {metric: mean, ...},
    "milestones": {
      "merlin_turn": {"by_race": {...}, "mean", "count", "min", "max"},
      ... first_base_turn, ship_500_turn, first_colony_turn
    }
  }],
  "races": {
    "1": {
      "race", "name", "seat", "first_turn", "last_turn",
      "turns_available", "missing_turns": [int, ...],
      "final": {metric: value, ..., "hull_counts": {...},
                "planets_start", "planets_growth", ...},
      "official": {"score", "planets", "combat_ships", "freighters",
                   "bases", "owner", "name"} | null,
      "milestones": {name: int | null, ...},
      "trajectory_summary": {
        "turns", "first_turn", "last_turn",
        "series": {metric: {"first", "last", "min", "max",
                            "delta", "samples"}}
      },
      "trajectory": [{"turn", "rst_turn", ...}]   // --trajectory only
    }
  },
  "timings": {
    "stages_source": "history.stages" | "stage_totals" | null,
    "stages": {name: {"total", "mean", "min", "max", "count"}},
    "stage_totals": {name: seconds},
    "per_turn": [{"turn", "seconds"?, "stages"?}],
    "totals": {"elapsed", "seconds_per_turn", "turn_seconds_total",
               "turn_seconds_mean", "turn_seconds_min",
               "turn_seconds_max", "turns"},
    "log_fallback": {"source", "stages": {...}} | null,
    "external": {...} | null,
    "external_stages": {name: {...}},
    "analysis": {"wall_seconds", "rst_parse_seconds",
                 "world_and_metrics_seconds", "archive_io_seconds",
                 "turns", "rst_files", "races"}
  },
  "warnings": [str, ...]
}
```

Race keys are strings of the race number; `hull_counts` keys are strings
of the hull id.  The metric key order is fixed by the implementation, so
two runs on the same archive produce the same document apart from the
timing values.

## Timing breakdown

* `timings.per_turn[*].seconds` comes from `history[*].seconds` of
  `state.json`/`match.json`; `turn_total` is its aggregate.
* `timings.stages` flattens every numeric leaf of `history[*].stages`
  (the new arena writes `seat_<name>`, `play_seconds`, `collect_seconds`,
  `align_seconds`, `save_seconds`, `host_seconds`, `snapshot_seconds` and
  `total_seconds`) into dotted names; each name gets total/mean/min/max and
  sample count.  When the history has no stages but `stage_totals` is
  present, the cumulative totals are used instead (`stages_source` is
  then `stage_totals`, mean over the analyzed turns) and the raw dict is
  kept in `timings.stage_totals`.
* `timings.log_fallback` parses `logs/run.log`: `<seat>: rc=0 (1.23s)`
  lines become seat stages, `| 0.4s/turn` becomes `turn_total_reported`
  and `VPA replay finished in 37.4s` becomes `vpa_replay`.  It is only a
  fallback; history stages take precedence.
* `timings.external` is the document given with `--timings-json`, stored
  verbatim; `external_stages` aggregates its `stages` mapping (or all its
  numeric leaves) the same way.  This is where a wrapper can put the
  post-processing times (for example `bot_metrics`, `decision_digest`,
  `decision_story`, pattern packing or tree-convergence counters).
* `timings.analysis` is measured by the tool itself: total wall time,
  RST parsing, world/metrics computation and the remaining archive/IO
  time, with the number of turns and RSTs.

## Tests

```bash
TMPDIR=/tmp/opencode/theq_metrics PYTHONDONTWRITEBYTECODE=1 \
    python -m unittest discover -s tests -p 'test_probe_metrics.py' -v
ruff check bots/tools/probe_metrics.py tests/test_probe_metrics.py
```

The archive test is skipped when
`arena/matches/18_dec_003_50t_idlefix_romulus` is absent; when present it
is read-only and cross-checks the final RST metrics against
`metrics.json` snapshot 50, the RST seat totals against that snapshot and
the official seat totals against `match.json`.
