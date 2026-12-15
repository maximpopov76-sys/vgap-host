# Intent modes: `off`, `shadow`, `enforce`

The TaskLedger rollout (spec: `arena/analysis/TASK-LEDGER-SPEC.md` §5) has
three modes. They control what the per-ship intent ledger does inside
`plan_military`; nothing else in the bot changes.

| Mode | What runs | Commands (TRN) | Ledger / `Decision.task` |
|---|---|---|---|
| `off` (default) | the old planner, unchanged | unchanged | no ledger is built, no file is written |
| `shadow` | planner + ledger as an observer | **unchanged** (must match `off` byte for byte) | ledger and `Decision.task` are written |
| `enforce` | planner + ledger as an arbiter | may change (invariants I1-I3, I5-I6 and the hard fuel check of I4) | ledger and `Decision.task` are written |

`off` is the default: behaviour and logs are exactly the pre-ledger bot.
`shadow` is the acceptance stage: the ledger records every task, owner,
status and event (and bootstraps from the old books on the first turn) but
never vetoes a task, so a command diff against `off` is a bug.
`enforce` lets `reconcile` restore a deliberate baseline task, cancel a
split tanker/tow pair, turn an unjustified hold into `blocked` with a
deadline, and downgrade a leg that needs more fuel than the ship can burn.

## Priority

```
--intent-mode <mode>   (CLI flag, only for `vgap_bot play`)
        >
VGAP_INTENT_MODE       (environment, read by military._intent_mode)
        >
MilitarySettings.intent_mode   (default "off")
```

- The CLI flag is exported as `VGAP_INTENT_MODE` before `PlayerBot` is
  created, so it wins over an inherited environment value.
- An unknown value in the environment is treated as `off` (a typo must not
  stop a match); an unknown CLI value is rejected by argparse (`choices`).
- `--intent-mode` is not passed through: it only changes the current
  process. `bot_command` (`vgap_bot/batch.py`) does not add it, so the arena
  and replay switch modes through the environment.

## Switching a tool

The arena, panel and replay all start the bot through `bot_command` and
copy `os.environ` into the bot process (`_bot_env` in
`bots/arena/run_match.py`, `bot_replay._bot_env`), so the environment
variable reaches every seat.

Manual turn (the exact entrypoint the arena uses):

```bash
python -m vgap_bot play player3.rst player3.trn --intent-mode shadow
VGAP_INTENT_MODE=enforce python -m vgap_bot play player3.rst player3.trn
# CLI wins over the env:
VGAP_INTENT_MODE=enforce python -m vgap_bot play player3.rst player3.trn --intent-mode off
```

Arena match:

```bash
VGAP_INTENT_MODE=shadow python -m bots.arena.run_match --seed 6004 ...
```

Panel (runs its matches in-process, so the variable is inherited):

```bash
VGAP_INTENT_MODE=shadow python -m bots.arena.run_panel --seeds 6001-6003 --turns 50
```

Replay / golden check:

```bash
VGAP_INTENT_MODE=shadow python -m bots.tools.bot_replay --match <archive> --race 9 --from-turn 43 --to-turn 50
VGAP_INTENT_MODE=shadow python -m bots.tools.bot_replay --check arena/golden/s6004-r9-t43-50
```

In `shadow` the replay `commands_sha256` must equal the baseline and only
`decisions_sha256` may change (the extra `task` field). In `enforce` both
change; update a golden with `--update` only after diffing it line by line.

## Where the state lives

The ledger is `.mp_player-intents-<race>.json` next to the RST (same
directory as the other `.mp_player-*` books), with `.bak` fallback and
atomic replace. It is reset when the game key or turn goes backwards;
deleting the file is the manual reset and the next run bootstraps from the
five old books. `off` never touches the file.

## Limitations of the first increment

- The old books (`RoleHistoryBook`, `ParkingBook`, `WaypointHistoryBook`,
  `FuelWaitBook`, `ScoutBook`) keep being written; the ledger only wins in
  the arbitration points it was wired into. Expect a temporary dual state.
- `_finalize_tasks` and the economy may still change speed/waypoint; I7 is
  logged as a reason suffix/event, not fully enforced.
- The fuel formula is unchanged: `_task_fuel_budget` is report-only except
  for the physical impossibility `on_board < out`; the full
  reserve enforcement is increment 2.
- `RouteBook`/`PhaseBook` are not imported into the ledger yet.
- `off` is the default and stays the reference for golden files until the
  shadow acceptance (no command diff) is done.
