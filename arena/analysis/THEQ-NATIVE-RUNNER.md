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

## 4. Limitations

* A TRN is only accepted by PHost when the 204-byte fizz block matches the
  game's `FIZZ.BIN` (byte-exact check, verified by flipping one byte). The
  runner writes a zero fizz when `--fizz` is absent (PHost rejects that as
  "hacked"); the arena's default The Q command now passes `-f {fizz}` with
  the game's `FIZZ.BIN`, so real matches use the correct block.
* `0x0e` reads the text file directly and does not rebuild the `.QT` index
  cache The Q writes next to it; the selected lines are the same.
* `0x1e stream_pos` returns 0 (the module stream cursor is not exposed by
  `qplayer`); `0x1f timer_ticks` returns 0 unless a provider is supplied.
  Neither is used by `QPLAYER.Q`.
* `0x19 line_mines` starts the two x87 root slots at 0.0 (their real initial
  contents are unknown), so a mine with a negative discriminant can match a
  segment containing 0; this mirrors the stale-root quirk of the original.
* `0x0c int_to_str` caps the padding at 127 characters instead of looping
  forever for `width > 127`.
* `0x25 table_235` returns 0 for addresses beyond the modelled `0x2000`
  bytes of DGROUP.
* The TRN bridge is a player-order emulation of a host-side program: PHost
  may raise RED alerts for resource/colonist limits that The Q would bypass
  as the host, and some HOST edits have no TRN equivalent (logged as
  skipped).
* `MESS.TMP`/`MESSPNT.TMP` are written into the game directory by `0x11`,
  exactly like the original; `hostdata`'s message parser does not understand
  The Q's count-prefixed pointer file (the runner works around it).
