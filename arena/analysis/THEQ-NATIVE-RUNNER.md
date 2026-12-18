# The Q 1.52: native builtins and arena runner

Date: 2026-12-19. Code: `bots/tournament/theq_native/builtins.py`,
`bots/tournament/theq_native/runner.py`, launcher
`bots/tournament/theq-native/run_theq_native.sh`. Tests:
`bots/tournament/theq_native/test_builtins.py`,
`bots/tournament/theq_native/test_runner.py`. All scratch copies and runs:
`/tmp/opencode/theq_int/`. No commit was made.

This report covers the two layers that turn the decoded Q script into a
playable arena seat:

* `builtins.py` -- the 40 extended operations (`0x00..0x27`) on top of
  `QEnvironment` and `qplayer.Runtime`;
* `runner.py` + `run_theq_native.sh` -- the CLI that plays one or more races,
  persists `PLAYERn.QM`, saves the HOST edits and writes `PLAYERn.TRN`.

Semantics of every builtin come from `arena/analysis/THEQ-BUILTINS.md`
(addresses there are Q.EXE image offsets). Argument order is always "first
argument deepest, last on top"; `call_builtin` pops exactly the documented
`argc` and returns the 32-bit result.

## 1. Builtin provider

`TheQBuiltins.call_builtin(id, runtime)` dispatches through a table of all
40 ids. Anything outside `0x00..0x27` raises `qplayer.UnsupportedBuiltinError`.

| group | ids | notes |
|---|---|---|
| HOST accessors | `01..05` | race id, turn, `XYPLAN` x/y, TRUEHULL 40-byte record |
| arithmetic | `06..0b` | min/max/abs, RNG, sqrt, sin -- x87 rounding modelled with `f32`/`round_x87` |
| strings | `0c, 0d, 21` | `int_to_str`, `str_to_int` (Turbo Pascal `Val`), `race_name` |
| messages | `0e, 0f, 10, 11` | `QNAMES`-style text lookup and MESS/MESSPNT writing |
| geometry | `12..1a` | distance, nearest planet/ship/mine, min distance, triangle, mine radius, line/mines, waypoint |
| misc | `1b..27` | mission groups, MEMO clear/load, stream/timer/flags, relations, VCR read |

MEMO is reached through `EnvMemoAdapter`, which forwards to
`QEnvironment.read_memo/write_memo` (page `0..[0x354]` inclusive, page 0 is
`HCONFIG.HST`) instead of `qplayer.Memo`.

### 1.1 Strings

The original keeps strings in the shortstring buffer `DGROUP:0x6e0`, not on
the VStack, and the dispatcher does not push a result for `0x0c`/`0x21`.
`qplayer` models strings as ordinary stack values and always pushes the
provider's return value, so the provider adapts:

* string builtins return the characters as `bytes` (no length prefix) --
  an entity store of a string field then writes the text, exactly like the
  original's character-area copy;
* the full shortstring is kept in `TheQBuiltins.string_buffer` and mirrored
  at `DGROUP:0x6e0`, so `0x0d` and later string operations parse the same
  text the original would;
* `0x0e`/`0x10` consume the stack values `qplayer` pushed for their string
  inputs even though the original reads them from `0x6e0`.

The returned text and every numeric result match the original; only the
internal stack bookkeeping differs.

### 1.2 Messages

`0x0f` initialises the three 42-byte header slots (`(-r<race><000>)<<< Sub
Space Message >>>`, `FROM:`, `TO:`), `0x10` wraps body lines at 40 chars or
`~`, and `0x11` appends the encoded lines to `MESS.TMP` and updates
`MESSPNT.TMP`. The on-disk record layout was re-verified against real Q
output: `u16 count` followed by 8-byte `<written, recipient, offset>` records
(offset is 1-based). Every byte of the body is stored as `(byte + 13) & 0xff`.

### 1.3 File-backed builtins

* `0x1d memo_load(dest, player, src)` reads `PLAYER<player>.QM` (sandbox
  first, then the game directory), validates `QMEM\0`, and copies page
  `src` into MEMO page `dest`.
* `0x26 vcr_read(index, page)` reads a 100-byte record from `VCR.HST`.
* `0x27 set_relation(race, flag)` sets the bit of the current race's relation
  word and writes the 22-byte table to `GREY.HST` at `0x71e`.
* `0x0e read_message_line` reads a random line of a `[Section]` from a text
  file in the game directory (the runner stages `QNAMES.TXT` from the
  script's directory when the game directory lacks it).

## 2. Runner

```
run_theq_native.sh -g GAME -s SANDBOX -r RACES [-k] [-f FIZZ] [--script PATH]
```

`runner.py` options: `--game`, `--races`, `--sandbox`, `-k/--keep`,
`--script`, `--seed`, `--fizz`, `--max-steps`, `--allow-missing`. The script
defaults to `$THEQ_SCRIPT` or `/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q` (the
proprietary script is never copied into the repository). The launcher uses
the repository root on `PYTHONPATH` and `.venv/bin/python` when present.

Per invocation:

1. load and verify the module header once (`QSCR`, version, allowed races)
   and, when the game directory has no `QNAMES.TXT`, copy it from the
   script's directory (builtin `0x0e` reads it from the working directory;
   an existing file is never overwritten and a missing source is ignored;
   the `QNAMES.QT` index is not staged because `0x0e` parses the text
   directly);
2. build one `QEnvironment` for all races (RNG and DGROUP state continue
   across races like one Q process), `registered=True`, aggressive mode;
3. for every race: snapshot `HostData`, select the race, reset the per-race
   VM globals (the equivalent of `QEnvironment.begin_race`), load
   `PLAYER<race>.QM` from the sandbox (deleted first unless `-k`), run the
   decoded program with one `Runtime`, write the MEMO back when dirty;
4. save the dirty HOST arrays, diff the directory against the snapshot and
   convert the changes with `trn_bridge` (`BridgeOptions()` defaults,
   messages excluded -- see below), then write `PLAYER<race>.TRN` with the
   RST timestamp/time checksum (fallback: `NEXTTURN.HST`) and the requested
   fizz (a zeroed 204-byte block when `--fizz` is absent).

Messages are extracted by the runner: `MESSPNT.TMP` written by The Q is
count-prefixed, while `hostdata.parse_messages` expects the bare PHost record
array, so the runner decodes the records appended during the race itself and
appends `0x3c` message orders to the TRN. This also avoids the
`(recipient, body)` de-duplication of `HostData.diff` losing repeated
messages.

`-k` keeps the sandbox QM between turns (the arena always passes it); the
TRN is always written to the sandbox, where `collect_trn` expects it.

## 3. Validation

* `test_builtins.py`: 29 tests -- every id dispatches and consumes its
  arguments, plus hand-computed values for the arithmetic, HOST accessors,
  MEMO clear/load, VCR, relations, nearest (including cache reuse and
  invalidation), mine radius/line, waypoint, message begin/append/flush and
  `Val` edge cases.
* `test_runner.py`: 5 tests -- race/seed parsing, launcher usage/exit codes,
  and one real race on a copy of a real game directory (skipped when the
  script or the game directory is absent).
* Whole package: 173 tests OK (`python -m unittest discover -s
  bots/tournament/theq_native`, 7.1 s), `ruff check` clean on the four new
  files.
* One real race (race 10, `s1001-t50-romulus-r2,5,7,9-10-std`):
  31.3 s, 889 925 VM steps, 275 TRN orders (10 messages), 111 HOST changes
  had no safe TRN equivalent, HOST `pdata.hst`, `bdata.hst`, `ship.hst`
  changed, `PLAYER10.QM` written.
* Three races (1, 2, 10) in one process: 94.3 s, 317/199/274 orders and
  10/9/9 messages; the RNG and QM state continue between races.
* A second turn of race 10 with `-k` on the same sandbox loaded the
  persisted `PLAYER10.QM` (no "memo file not found" warning), ran 851 780
  steps in 28.2 s and produced 124 orders / 10 messages.
* PHost 4.1h on a copy of the same game with the three generated TRNs:
  exit code 0, turn 52, no "hacked" TRNs. The turn reports RED alerts
  (`Too many mines/factories`, credits vanished) because The Q edits HOST
  state directly while PHost re-validates the equivalent player orders --
  see the limitations.

## 3.1 Performance

The first end-to-end version spent ~32 s per race. Profiling
(`cProfile`, race 1 on the turn-50 arena copy, 918 149 VM steps) showed
78 s cumulative in `call_builtin`: 35 699 nearest-entity calls
(27 901 ships, 7 798 planets) scanning all 500 records each, i.e.
14.1 M `sqdist` calls plus millions of `s32/u32/mul_low32/unpack_from`
helper calls.

`_nearest` now keeps, per kind, a tuple of the records it actually uses
(`(x, y, index)` for planets, `(owner, x, y, index)` for ships and mines),
rebuilt from the raw bytearray only when that array changed, and a bounded
(512-entry, insertion-order) cache of the *fully sorted* `(distances,
indices)` list keyed by the signed query point. The distance filter and the
`n`-th hit are then a `bisect_right` on the sorted distances, so every `n`
and every `maxdist` reuses one computation. The 32-bit arithmetic is inlined
in the loops (mask, then sign-extend), with the same modular wrap and signed
compare as the original.

Cache invalidation is content-based: before a lookup the source bytearray is
compared with a snapshot; if it changed, the record tuple is rebuilt and the
cache is cleared when that tuple differs. This catches every mutation path
(`write_entity`, the direct waypoint writes of `0x1a`, HOST saves, tests that
edit the arrays directly) without touching the read-only environment or VM.
Each race constructs a new provider, so nothing survives a turn.

Measured on fresh copies of the same arena game, race 1, seed 3072:

| | baseline | optimized |
|---|---:|---:|
| wall time (`/usr/bin/time`) | 32.47 s / 32.75 s | 5.41 s / 5.76 s |
| profiled total | 106.2 s | 29.6 s |
| `_nearest` cumulative | 77.6 s | 1.4 s |
| `call_builtin` cumulative | 78.9 s | 2.6 s |
| TRN orders / messages | 317 / 10 | 317 / 10 |
| VM steps | 918 149 | 918 149 |

Cache statistics for that race: 34 890 hits, 802 misses (245 planet and
557 ship sorted lists; the script never calls nearest-mine here). The TRN,
`pdata.hst`, `bdata.hst` and `ship.hst` are byte-identical to the baseline
(SHA256 compared); race 10 (889 925 steps, 275 orders) is identical too,
31.66 s -> 5.42 s. PHost still accepts the optimized TRN (exit code 0,
turn 52, no "hacked"). A second turn with `-k` runs in 5.22 s.

Residual bottleneck: the VM interpreter. In the optimized profile
`qplayer._eval_op`/`eval_expr`/`_execute` account for ~25 s of the 29.6 s
profiled, mostly `isinstance` dispatch (26.9 M calls) on every operand;
`environment.read_entity` adds 2.1 s. `builtins.py` is now ~2.6 s
cumulative. `qplayer.py` is not owned by this change; a safe future
optimization would be to dispatch on the operand class once (or store a
small integer tag per op) instead of the `isinstance` chain.

## 4. Cargo/budget mapping (arena-safe)

The Q is host-side: it writes ship cargo (fuel/colonists/supplies/cash) and
planet economy directly into HOST.  The bridge's default safe mode skips ship
cargo changes because a naive absolute cargo order makes PHost report the cargo
as materialized and ignore the turn.

`runner.py` now post-processes the bridge result with
`_balance_ship_cargo(...)`:

* when a ship orbits one of its own planets and Q increased its cargo, the
  runner emits absolute ship cargo orders (`0x0B/0x0F/0x10/...`) and reduces
  the planet's absolute cargo declaration by the same amount (paired
  same-race transfer);
* loads are capped by hull cargo/fuel room and by half of the bridge's
  already-declared planet stock (`old - PHost charges`), so
  structure/tech/build charges and ship loads cannot overdraw a planet;
* the ship friendly code is set to the source planet code for the transfer;
* only owned source planets are used (no unowned/foreign source, no
  in-flight magic refuel) -- un-sourceable increases remain host-side only;
* as a best-effort colonize bridge, a colonist carrier orbiting an unowned
  planet emits a 1-clan `0x08` unload (mission 6 is left to PHost).

Budget/tech/store/ship-build orders stay bridge-budgeted (`budget=True`): an
unaffordable tech jump or build is dropped with a note, which prevents Red
Alerts but also means Q's over-optimistic host-side tech/build plan may not
fully materialise in PHost.

## 5. Validation / limits (updated)

* Real turn-50 arena copy, race 1, seed 3072, fizz `clients/PL1_G1/FIZZ.BIN`:
  5.49 s, 918 149 steps, 317 TRN orders, 10 messages, 147 skipped; TRN/HOST
  SHA256 identical before/after the nearest-query optimisation.
* Race 10 same setup: 5.42 s, 889 925 steps, 275 orders, identical SHA256.
  `-k` second turn (race 1): 5.22 s. Full package tests 175 OK, ruff clean.
* PHost acceptance (real turn-50 game, race 1 TRN, PHost 4.1h): exit code 0,
  turn 52, no "hacked".
* Arena-style mini-probe (fresh universe, seed 1001, staging copy per turn,
  only TRNs collected, 6 Q races 3/4/6/8/10/11, 10 turns): no Red Alerts; 2
  Yellow Alerts total (tritanium vanished on planets 331/350, turn ignored for
  those commands only). Race 3 moved/loaded cargo (fuel+colonists on ships,
  ships warped to new coords) instead of sitting at home with 0 fuel.
* Limitation: colonization is still weaker than real host-side Q because Q's
  script assumes direct HOST mutation for planet ownership/economy. The runner
  now makes ship movement/logistics legal and accepted, but planet-count growth
  is not yet equivalent to native Q and needs further bridge work (safe
  unload/beam-down mapping) for full strategic fidelity.
* Fizz: arena default command passes `-f {fizz}` (game's `FIZZ.BIN`). Without
  it PHost rejects the TRN as hacked.
* QNAMES: builtin `0x0e` reads `QNAMES.TXT` from the game directory; runner
  stages it from the script directory when missing (never overwrites).
