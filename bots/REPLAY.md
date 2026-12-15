# Replaying archived bot turns

`bots/tools/bot_replay.py` feeds the RSTs of an archived arena match back to
`vgap_bot` and records what it decides, without PHost and without touching
the archive.  It answers "did this patch change the bot's behaviour?" on
identical inputs, not just "did the log text change?".

## Why this works

The bot is a pure function of one RST, the static game files next to it and
the `.mp_player-*` books written by earlier turns (fuel-wait, parking,
primary enemy, roles, routes, scouts, waypoints, phase, decision repeats,
intent ledger).
It uses no randomness, so replaying the archived RSTs in order reproduces
the decision chain.  PHost is not replayed: the archive already contains
every turn's RST exactly as the bot saw it, and the bot never reads the
host's TRN or the next turn's state.

## Running a replay

```sh
# all races, every turn
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --match arena/matches/s6004-t50-self-r1-11-std \
    --race all --from-turn 1 --to-turn 50 \
    --out /tmp/opencode/replay-s6004

# one race and a turn window (state is warmed up from turn 1)
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --match arena/matches/s6004-t50-self-r1-11-std \
    --race 9 --from-turn 43 --to-turn 50 \
    --out /tmp/opencode/replay-r9
```

`--race` accepts one number, a comma list (`4,7,9`) or `all`.  `--race all`
uses the races of the bot seat from `match.json` (all 11 for a self-play
match).

`--from-turn`/`--to-turn` select what is *recorded*.  By default the state
books are still replayed from turn 1 (`--warmup`), because parking, roles,
waypoints, the repeat book and the intent ledger carry decisions across
turns; a cold start at turn 43 would not reproduce the same behaviour.
`--no-warmup` starts cold at `--from-turn` and is only meant for quick smoke
runs.

`--intent-mode off|shadow|enforce` selects the TaskLedger rollout mode (see
below).  Without it the golden manifest's `intent_mode` is used, then
`$VGAP_INTENT_MODE`, then `off`.

The output directory is recreated on every run (an existing non-replay
directory needs `--force`).  The tool refuses to write inside the match
archive.  A full 50-turn, 11-race replay takes roughly a minute and a half
(about 0.15 s per bot process); one race and eight recorded turns with
warm-up takes a few seconds.

## What lands in `--out`

```
replay.json                 metadata, input hashes, bot hash, per-turn digests
replay.md                   the same as a small table
decisions/turnNNN/raceN.jsonl    normalised decisions (timestamp and
                                decision_id removed)
commands/turnNNN/raceN.json     normalised TRN commands
trn/turnNNN/playerN.trn         the raw TRN the bot wrote
raw-decisions/turnNNN/...       the bot's own jsonl/md decision log
state/in/                       the isolated books (in shadow/enforce also
                                .mp_player-intents-N.json), hull-profile
                                cache, RST
```

`replay.json` holds the match id, races, turn window, the content hash of
the `vgap_bot` package, the sha256 of `turns.tar.gz` and of every static
input, the decision/command counts and one record per turn and race:

```json
{"turn": 43, "race": 9, "decisions": 133, "commands": 253,
 "decisions_sha256": "...", "commands_sha256": "..."}
```

Two runs on the same range produce byte-identical `replay.json` and
identical normalised records.  (`raw-decisions/` still carries the wall
clock timestamps of the bot log; they are not part of the result.)

## Intent ledger and rollout modes

`vgap_bot` keeps a per-ship intent ledger in
`.mp_player-intents-<race>.json` next to the RST (`.bak` and a short-lived
`.tmp` appear during the atomic write).  The replay stages the RST in
`state/in/`, so the ledger lives there too: it is written after every turn
and read back by the next one exactly like the other `.mp_player-*` books.
`--out` is recreated for every run, so a replay never inherits a ledger from
an earlier one, and the match archive is never written.

The mode comes from `VGAP_INTENT_MODE` (the bot also accepts
`--intent-mode`; the replay sets the environment of the child processes):

| Mode | What the bot does | Expected replay effect |
|---|---|---|
| `off` (default) | no ledger is built, the old planner runs unchanged | no `.mp_player-intents-*.json` in `state/in` |
| `shadow` | ledger and `Decision.task` are written, tasks/commands are not changed | `commands_sha256` equal to `off`; decisions differ only by the `task` field |
| `enforce` | ledger invariants may change tasks and commands | both hashes may change; re-baseline the golden only after acceptance |

Precedence: `--intent-mode` > golden manifest `intent_mode` >
`$VGAP_INTENT_MODE` > `off`.  The resolved mode is pinned in the child
environment and recorded in `replay.json` (`"intent_mode"`), so a replay
cannot silently inherit a mode from the shell; `--diff` reports a mode
change as metadata.

`Decision.task` is kept in the normalised records (it is real ledger
metadata, not volatile like `timestamp`).  In shadow, the diff against an
off replay is therefore expected to show changed decisions whose only field
is `task`; `bots.tools.bot_replay.task_only_diff(report)` returns True for
exactly that shape and False for command changes, added/removed decisions,
other metadata or any other decision field.

## Comparing replays

```sh
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --diff /tmp/opencode/replay-before /tmp/opencode/replay-after
```

Exit code `0` means equal, `1` means differences.  The report lists added,
removed and changed decisions and TRN commands per turn and race, for
example:

```
turn 43 race 9:
  decisions: +1 -0 ~2
    ~ [ship 160 $04 mission]
        command.value: 1 -> 5
  commands: +0 -0 ~1
    ~ [target 160 $04 mission] (1,) -> (5,)
```

Normalisation:

* decision `timestamp` and `decision_id` are dropped (wall clock, sequence
  label); everything else, including `inputs`, `alternatives`, `rule_ref`
  and `task`, is compared;
* decisions are matched by turn, race, actor, command code/name and
  occurrence, so one inserted record does not renumber every later one;
* TRN commands are grouped per target (ship/planet/base).  Commands of
  *different* targets are independent and their order is ignored; commands
  of the *same* target keep their order, because PHost applies them
  sequentially.  A reordering inside one target is reported through the
  sequence diff instead of being silently accepted.

Limitation: two records with the same identity that swap their order (for
example two waypoint orders of the same ship) can pair differently and show
up as changed rather than moved.  The diff is a behaviour signal, not a
semantic proof of equivalence.

## Golden scenarios

A golden scenario is a directory under `arena/golden/` with a small
`manifest.json` and `expected.json` (hashes and counts only, never the match
data):

```json
{
  "format": 1,
  "name": "s6004-r9-t43-50",
  "match": "arena/matches/s6004-t50-self-r1-11-std",
  "race": [9],
  "from_turn": 43,
  "to_turn": 50,
  "warmup": true,
  "intent_mode": "off",
  "expected": "expected.json"
}
```

`intent_mode` is optional: an old manifest without it is read as
`$VGAP_INTENT_MODE` or `off`.  Pin it in the manifest when the golden should
not depend on the shell that runs the check.

Run it with:

```sh
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --match arena/matches/s6004-t50-self-r1-11-std \
    --check arena/golden/s6004-r9-t43-50
```

Exit code `0` = matches, `1` = mismatch (the differing turns and fields are
printed), `2` = error.  `--out` is optional with `--check`: without it the
replay goes to a temporary directory that is removed afterwards.  If the
referenced archive is absent the command prints `skip:` and returns `0`, so
a checkout without the arena data does not fail.

Create or refresh the expectations after an *intended* behaviour change:

```sh
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --match arena/matches/s6004-t50-self-r1-11-std \
    --check arena/golden/s6004-r9-t43-50 --update
```

A golden is a **regression baseline, not an oracle**: it pins what the bot
does today so a patch cannot change it unnoticed.  Passing it says
"behaviour is unchanged", not "the behaviour is correct".  When a check
fails, use `--diff` between a replay of the old build and the new one to
see what actually changed before deciding whether to update the baseline.

For a shadow golden (acceptance of the ledger) the expectation is the
added `task` field only, with identical commands.  An enforce golden is
only created *after* enforce is accepted: change the manifest's
`intent_mode` to `enforce` first, then refresh, so later checks use the
same mode as the stored hashes.  Refreshing with `--intent-mode enforce`
while the manifest still pins `off` stores enforce hashes but keeps checking
in off mode, which fails on the next run.

## Limitations

* The static inputs come from the archive's `vpa/` directory (the final
  client).  An archive without it (or without `xyplan.dat`) cannot be
  replayed; `bots.tools.vpa_replay` can rebuild `vpa/` from `turns.tar.gz`.
* Team information (`--allies`) comes from `races.mp` in `match.json`.
  Without `match.json` the tool assumes every race belongs to one seat.
* The bot build that played the match is not recorded in the archive.  With
  the current build a replay can legitimately differ from the archived TRNs;
  that is why the golden captures the current build, and why archived TRNs
  are unpacked for inspection but not used as an oracle.
* The replay writes its own books under `--out`; the archive and `games/`
  are only read.  The ledger is never deleted automatically (like the other
  `.mp_player-*` books): a fresh replay starts from an empty `--out`, and a
  manual cleanup is just deleting `.mp_player-intents-<race>.json*` from the
  state directory.
* In shadow the per-turn `decisions_sha256` of a golden changes by design;
  only `commands_sha256` is a regression gate.  In enforce both change and
  the golden has to be re-baselined deliberately.
