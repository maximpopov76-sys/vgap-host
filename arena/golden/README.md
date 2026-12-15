# Golden replay scenarios

Golden scenarios pin the *behaviour* of `vgap_bot` on archived arena turns:
the decisions it explains and the TRN commands it writes.  They are
regression baselines, not references for correct play -- passing means "the
behaviour did not change", not "the behaviour is right".

The tool is `bots/tools/bot_replay.py`; see `bots/REPLAY.md` for the full
workflow.

## Layout

```
arena/golden/<name>/
    manifest.json    match, race(s), turn window, warm-up, intent mode,
                     expected file
    expected.json    per-turn decision/command counts and sha256 hashes
```

`manifest.json` may pin the TaskLedger rollout mode with
`"intent_mode": "off" | "shadow" | "enforce"`.  The field is optional: an
old manifest without it runs with `$VGAP_INTENT_MODE` or `off`.

`expected.json` only stores hashes and counts, never RSTs, decisions or
other match data: the archive stays the single source of the inputs.

## Current scenarios

| Name | Match | Race | Turns | Mode | Why |
|---|---|---|---|---|---|
| `s6004-r9-t43-50` | `s6004-t50-self-r1-11-std` | 9 | 43-50 (warm-up from 1) | `off` | dry fleet / tanker refuelling in the late game |

The mode column is the manifest `intent_mode`.  A golden in `off` is the
baseline for the old planner; in `shadow` only the decision hashes may
change (the added `task` field), commands must stay identical; in `enforce`
both may change and the scenario is only re-baselined after acceptance.

## Baseline history

| Date | Scenario | Mode | `expected.json` sha256 | Totals (commands/decisions) | Why |
|---|---|---|---|---|---|
| 2026-12-15 | `s6004-r9-t43-50` | `off` | `ef6c7294…` → `7c62feaa…` | 2129/1188 → 2129/1188 | intended Plan B fuel logic (one-way / `waive_reserve` for tankers, loads-only) |

The 2026-12-15 refresh is **not a regression**.  T3 deliberately changed the
fuel planning (Plan B: one-way legs and a waived reserve for tankers,
loads-only fuel handling).  On this range:

* the per-turn and total command/decision counts are unchanged
  (2129 commands, 1188 decisions, 8 turn records);
* `errors` is empty, the `turns.tar.gz` and static-input hashes are
  unchanged, and the off and shadow command streams are byte-identical;
* only the hashes moved, because 56 orders changed their parameters
  (speed, waypoint, `0x0B` load, mission/cargo on tanker/fuel ships).

Refresh a golden only after checking those points and reading the order
diff (`--diff` between a replay of the old and the new build).  The old
`expected.json` (sha `ef6c7294…`) is kept in this history, not in the tree.
The update command is the one in "Adding a scenario" step 3.

## Running

```sh
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
    --check arena/golden/s6004-r9-t43-50
```

Exit codes: `0` match, `1` mismatch, `2` error.  When the referenced match
archive is not present the command prints `skip:` and exits `0`; the unit
tests skip the archive-backed cases the same way.

The run uses the manifest `intent_mode`; `--intent-mode` overrides it (and
`$VGAP_INTENT_MODE` is only the fallback for a manifest without the field).
The resolved mode is written to `replay.json` and shown in `replay.md`.

## Adding a scenario

1. Run a replay of the interesting range first (see `bots/REPLAY.md`) and
   look at `replay.md`/`--diff` to make sure it covers what you want.
2. Create `arena/golden/<name>/manifest.json`:

   ```json
   {
     "format": 1,
     "name": "<name>",
     "description": "what this range is about",
     "match": "arena/matches/<match-id>",
     "race": [9],
     "from_turn": 43,
     "to_turn": 50,
     "warmup": true,
     "intent_mode": "off",
     "expected": "expected.json"
   }
   ```

3. Generate the expectations from the current build:

   ```sh
   PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
       --check arena/golden/<name> --update
   ```

4. After an intended behaviour change, re-read the diff and refresh with
   `--update`.  A golden that is updated without looking at the diff only
   hides the change it was meant to catch.

5. For an `enforce` golden: accept enforce first, set
   `"intent_mode": "enforce"` in the manifest, then `--update`.  Switching
   the mode after the update leaves the hashes and the manifest
   inconsistent.
