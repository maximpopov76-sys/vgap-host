# The Q 1.52: runtime environment (`environment.py`)

Date: 2026-12-19. Code: `bots/tournament/theq_native/environment.py`,
tests: `bots/tournament/theq_native/test_environment.py`. All scratch
copies and runs: `/tmp/opencode/theq_env/`. No commit was made.

This report documents the environment/initialisation/persistence layer of
The Q: the DGROUP globals, the HOST arrays in Q's memory layout, MEMO and
`.QM` files, `HCONFIG.HST`/`NEXTTURN.HST`, `GREY.HST` relations, and the
HOST save block.  Addresses are Q.EXE image offsets (linear =
`0x10000 + offset`); `DGROUP` is segment `0x1a41`, linear `0x1a410`, image
offset `0xa410`, so `DGROUP:off` = image offset `0xa410 + off`.
Evidence: the unpacked image `q_payload_64k.bin`, the runtime snapshot
`/tmp/opencode/theq_work/runq/mem_full.bin` (race A, turn 20), and real data
from `/home/max/DOS_F/PHOST025/MH-001/` (read only; copied to `/tmp`).

## 1. Model

`QEnvironment` is a byte-accurate model of Q's mutable state:

| attribute | size | Q pointer |
|---|---:|---|
| `globals` | `0x2000` | DGROUP |
| `memo` | 65000 | `[0x82]` |
| `planets` | 42500 | `[0x56]` |
| `bases1` / `bases2` | 39000 each | `[0x5a]` / `[0x5e]` |
| `ships` | 53500 | `[0x62]` |
| `mines` | 6000 | `[0x66]` |
| `xyplan` | 3000 | `[0x6a]` |
| `hullspec` | 6300 | `[0x6e]` |
| `engspec` | 594 | `[0x72]` |
| `beamspec` | 360 | `[0x76]` |
| `torpspec` | 380 | `[0x7a]` |
| `truehull` | 440 | `[0x7e]` |
| `grey` | file size | read on demand |

Every array is a raw `bytearray` in Q's own layout: the VM addresses records
by byte offset, so a builtin provider can index these buffers directly.

## 2. DGROUP map

| offset | size | meaning |
|---|---:|---|
| `0x56` | 4 | far pointer planets |
| `0x5a` | 4 | far pointer base half 1 (bases 1..250) |
| `0x5e` | 4 | far pointer base half 2 (bases 251..500) |
| `0x62` | 4 | far pointer ships |
| `0x66` | 4 | far pointer mines |
| `0x6a` | 4 | far pointer XYPLAN |
| `0x6e` | 4 | far pointer hull specs |
| `0x72` | 4 | far pointer engine specs |
| `0x76` | 4 | far pointer beam specs |
| `0x7a` | 4 | far pointer torpedo specs |
| `0x7e` | 4 | far pointer TRUEHULL |
| `0x82` | 4 | far pointer MEMO |
| `0x86` | 67 | Pascal string: game directory + separator |
| `0xcb` | 1 | module EOF flag |
| `0xd0..0xd3` | 4 | HOST dirty flags: PDATA, BDATA, SHIP, MINES |
| `0xd8` | 1 | MEMO (`.QM`) dirty flag |
| `0xd9`/`0xdb` | 4 | module stream position |
| `0xdd..0xe1` | 5 | registration code (first byte 0 = shareware) |
| `0x1b6` | 2 | relation word of the current race |
| `0x1b8..0x1cd` | 22 | relation table, 11 words |
| `0x1ce` | 1 | aggressive-list flag (builtin 22) |
| `0x1cf` | 1 | `S` option flag (builtin 23) |
| `0x220` | 11 | `"123456789AB"` race characters |
| `0x22b..0x235` | 11 | allowed-race mask from the module header |
| `0x236..0x240` | 11 | selected race counts |
| `0x350` | 4 | `"QSCR"` module magic |
| `0x354` | 1 | MEMO page count; valid pages are `0..count` inclusive |
| `0x355` | 4 | entity subscript size table `0,1,2,4` |
| `0x39c`/`0x39e` | 4 | RNG state (low/high word) |
| `0x6c2` | 1 | current race |
| `0x6c3` | 21 | Pascal string: race argument |
| `0x6d8` | 4 | module body offset |
| `0x6dc` | 2 | turn number |
| `0x197c` | 330 | race name table, 30 bytes per race |
| `0x199a` | 330 | `RACE.NM` long names as loaded |

The variable table `0x861..0x1802`, the value stack `0x1803..0x1997`
(pointer at `0x1997`, frame base at `0x1805`) and the message context at
`0x1ae4` live in the same segment and are therefore part of `globals` too.

## 3. Startup sequence (Q.EXE `0x15465` onward)

1. BIOS ticks are saved at `[0x3b0]`; `[0x3ac]` is cleared.
2. `ParamCount` must be at least 2, otherwise the usage text is printed and
   the program exits.  `ParamStr(1)` becomes the game directory in the
   Pascal string at `0x86`; a trailing separator is appended if missing.
3. `Q.LOG` is opened in that directory.
4. `ParamStr(2)` is copied to `0x6c3` (max 20 characters), uppercased, and a
   leading `/` is removed.
5. The race argument is scanned (section 4).
6. The module is `ParamStr(3)` when given, else `QPLAYER.Q` (section 5).
7. Heap blocks are allocated (section 6).
8. The RNG is seeded from the DOS clock (section 9).
9. `HCONFIG.HST` -> MEMO page 0; `NEXTTURN.HST` -> turn; HOST files ->
   arrays; `GREY.HST` -> relations (section 7).
10. Races whose `PLAYER<n>.TRN` already exists are disabled.
11. The race argument is scanned a second time; every selected race runs
    immediately: `PLAYER<n>.QM` is loaded, the module executes, and the MEMO
    is saved back if dirty.
12. If any HOST/MEMO dirty flag is set, `Saving HOST data...` is printed and
    the dirty files are rewritten (section 8).

### 3.1 Shareware and registration

`[0xdd..0xe1]` holds a 5-byte registration code decoded from `Q.REG`
(`Q.REG` = `ParamStr(0)` minus 3 characters + `REG`).  Any nonzero first byte
counts as registered.  In the shareware build races 3..9 are rejected with
`Race <n> is not supported in the shareware version of The Q`; races 1, 2,
10 (`A`) and 11 (`B`) are allowed.  The registered-only path at `0x14bd4`
scans ships, compares their names with the registration name and may mutate
ship records and set `[0xd2]`.  That side effect is **not** modelled; the
environment only exposes the boolean registration state.

## 4. Race argument

Usage: `Q directory [/][s]aggressive_races[-defensive_races] [module.q]`.
The string is uppercased first.

| character | effect |
|---|---|
| leading `/` | removed once |
| `-` | `[0x1ce] = 0`; the following races are defensive |
| `S` | `[0x1cf] = 1` |
| `1..9`, `A`, `B` | race 1..11; count at `0x236 + race - 1` incremented |
| anything else | logged as invalid and ignored |

`[0x1ce]` is exposed to scripts as builtin 22 and `[0x1cf]` as builtin 23.
Because Q runs a race immediately when its character is scanned in the second
pass, a race before `-` runs with `[0x1ce] = 1` and one after it with `0`;
`RaceSelection.plan` keeps that per-race mode.  After the module header is
read, every count is ANDed with the allowed-race mask
(`counts[i] &= [0x22b + i]`).

## 5. Module header

| offset | size | content |
|---|---:|---|
| `0x00` | 4 | `QSCR` |
| `0x04` | 5 | version bytes; Q accepts first byte `0x17..0x19` |
| `0x09` | 1 | title length |
| `0x0a` | n | title |
| `0x0a+n` | 11 | allowed-race mask -> `0x22b` |
| `0x15+n` | 1 | MEMO pages -> `0x354` (max `0x40`) |

The body starts at `n + 0x16`; Q stores that 32-bit offset at
`0x6d8`.  For `QPLAYER.Q` 1.52 `n = 11`, so body offset = `0x21` and MEMO
pages = 50.  A page count above `0x40` is only logged by Q; the environment
clamps it (safe default).

`[0x354]` is an **inclusive last page**, not a page count of addressable
pages below it: the validator at `0x333c` rejects only `page < 0` or
`page > [0x354]`.  With 50 pages, pages 0..50 are valid: page 0 is
`HCONFIG.HST`, pages 1..50 are the 50 pages of `PLAYER<n>.QM` (file page
index 49 is MEMO page 50), and the 65000-byte MEMO allocation (65 pages)
still bounds-checks page 64.  The runtime snapshot confirms the mapping:
MEMO page 50 equals the last `.QM` page and page 51 is zero.  With
`[0x354] = 0` only page 0 is addressable.

## 6. Heap blocks

| DGROUP pointer | requested bytes | Q array |
|---|---:|---|
| `0x56` | 42500 (`0xa604`) | planets, 500 x 85 |
| `0x5a` | 39000 (`0x9858`) | base half 1, 250 x 156 |
| `0x5e` | 39000 (`0x9858`) | base half 2, 250 x 156 |
| `0x62` | 53500 (`0xd0fc`) | ships, 500 x 107 |
| `0x66` | 6000 (`0x1770`) | mines, 500 x 12 |
| `0x6a` | 3000 (`0xbb8`) | XYPLAN, 500 x 6 |
| `0x6e` | 6300 (`0x189c`) | hull specs, 105 x 60 |
| `0x72` | 594 (`0x252`) | engine specs, 9 x 66 |
| `0x76` | 360 (`0x168`) | beam specs, 10 x 36 |
| `0x7a` | 380 (`0x17c`) | torpedo specs, 10 x 38 |
| `0x7e` | 440 (`0x1b8`) | TRUEHULL |
| `0x82` | 65000 (`0xfde8`) | MEMO, 65 x 1000 |

The base split is explicit at `0x15a66`: `[0x5e] = [0x5a] + 250*156` (the
far pointer is normalised afterwards).  The runtime snapshot confirms it:
the far pointers at DGROUP `0x5a` and `0x5e` differ by exactly 39000 bytes.

## 7. File loads

| file | seek | bytes read | destination |
|---|---:|---:|---|
| `HCONFIG.HST` | 0 | file size | MEMO page 0 (`0x82`) |
| `NEXTTURN.HST` | `0x12` | 2 | turn word `0x6dc` |
| `PDATA.HST` | 2 | 42500 | `0x56` |
| `BDATA.HST` | 2 | 39000 + 39000 | `0x5a`, then `0x5e` |
| `SHIP.HST` | 2 | 53500 | `0x62` |
| `MINES.HST` | 0 | 6000 | `0x66` |
| `XYPLAN.HST` | 0 | 3000 | `0x6a` |
| `HULLSPEC.DAT` | 0 | 6300 | `0x6e` |
| `ENGSPEC.DAT` | 0 | 594 | `0x72` |
| `BEAMSPEC.DAT` | 0 | 360 | `0x76` |
| `TORPSPEC.DAT` | 0 | 380 | `0x7a` |
| `TRUEHULL.DAT` | 0 | 440 | `0x7e` |
| `RACE.NM` | 0 | 330 | `0x199a` |
| `GREY.HST` | `0x71e` | 22 | `0x1b8` |

Notes:

* The spec arrays are **flat prefixes** of the on-disk files, not per-record
  copies.  `TORPSPEC.DAT` has 47-byte records on disk but Q reads a single
  380-byte block, so its in-memory records are misaligned relative to the
  file records.  The same is true for `ENGSPEC.DAT` (598 -> 594 bytes).
* `NEXTTURN.HST`: if the file is shorter than 18 bytes, Q first writes nine
  zero words and then reads the word at offset 18.  A partial read leaves the
  high byte of the statically zero turn word unchanged.  The environment
  computes the same value but never rewrites the file on load.
* `GREY.HST` is zero-extended to at least `0x734` bytes by Q before the seek.
  The environment pads in memory and leaves the file alone until
  `save_relations()` is called.
* `XYPLAN.HST` is the literal name Q opens; `HostData` prefers
  `XYPLAN.DAT`, so `load_host` explicitly reloads from `.HST` when both exist.

## 8. HOST save block (`0x15f58`..`0x16086`)

If any of `[0xd0]`, `[0xd1]`, `[0xd2]`, `[0xd3]`, `[0xd8]` is nonzero, Q logs
`Saving HOST data...` and then rewrites only the dirty arrays:

| flag | file | seek | written |
|---|---|---:|---|
| `[0xd0]` | `PDATA.HST` | 2 | 42500 from `0x56` |
| `[0xd1]` | `BDATA.HST` | 2 | 39000 from `0x5a`, then 39000 from `0x5e` |
| `[0xd2]` | `SHIP.HST` | 2 | 53500 from `0x62` |
| `[0xd3]` | `MINES.HST` | 0 | 6000 from `0x66` |

Afterwards `[0xca]` triggers the `HOSTSWAP.$$$` restore (`0x108e1`), which is
not a HOST save.  The environment keeps the original 2-byte headers (count
word, often 0 in DOS-era files), the BDATA trailing turn word and any extra
trailer bytes, and rewrites only the record bodies at the same offsets, so an
unchanged load/save cycle is byte identical.  `save_host(force=False)`
mirrors Q (dirty arrays only); `force=True` writes every loaded array.
Arrays whose file was missing are never created.

## 9. Entity access (builtins 5..12)

| kind | entity | records | record size | array |
|---:|---|---:|---:|---|
| 5 | planet | 500 | 85 | `planets` |
| 6 | base | 500 | 156 | `bases1` (1..250), `bases2` (251..500) |
| 7 | ship | 500 | 107 | `ships` |
| 8 | mine | 500 | 12 | `mines` |
| 9 | hullspec | 105 | 60 | `hullspec` |
| 10 | engspec | 9 | 66 | `engspec` |
| 11 | beamspec | 10 | 36 | `beamspec` |
| 12 | torpspec | 10 | 38 | `torpspec` |

Address: `(index-1) * record_size + field`, index 1-based, field a raw byte
offset.  Subscript sizes come from `0x355`: `0:0, 1:string length, 2:2,
3:4, 4:0`.  Word and dword reads are signed; writes store the low bits.  Q
does plain pointer arithmetic, so a field may cross into the next record;
the environment only bounds-checks against the end of the whole half-array
(the two base halves are separate allocations in Q and are not joined).

`next_entity` (Q `0x142cd` / `0x14342` / `0x1438f`) increments until a
non-empty record is found:

* base/ship: owner word `pNum` at record offset 2 must be nonzero;
* mine: radius word at offset 4 must be nonzero;
* the scan stops at index 501 (`0x1f5`).

`write_entity` sets the matching dirty flag (`[0xd0]` planet, `[0xd1]`
base, `[0xd2]` ship, `[0xd3]` mine); reads never do.

## 10. Races and relations

`race_relation(race)` (builtin 24, helper `0x1008`):

```
if race == 0 or race == [0x6c2]: 1
else ([0x1b6 + [0x6c2]*2] >> (race-1)) & 1
```

so the current race and race 0 are always "friendly".  The table
`0x1b8..0x1cd` is loaded from `GREY.HST` offset `0x71e`.  `set_race_relation`
(builtin 27, `0x319f`) updates bit `race-1` of the current race's word and,
unless disabled, writes the 22-byte table back to `GREY.HST` at `0x71e`
(preserving the rest of the file).

## 11. Random numbers

`Randomize` (`0xa1ac`) calls DOS `INT 21h AH=2Ch` and stores `CX` at
`0x39c` and `DX` at `0x39e` (`CX = hour:minute`, `DX = second:hundredths`).
The deterministic default is 12:00:00 -> `0x00000c00`; `seed="time"` uses
the wall clock.

The update at `0xa174` is an obfuscated 16-bit LCG.  The environment is a
direct transliteration of the decompiled operations (multiplier `0xb002`
from image `0x3eda`): the low word is multiplied by `0xb002`, the high word
is mixed with `hi*5`, `hi<<7`, `hi*4` and the shifted low word, then the low
word is incremented.  `random_range(lo, hi)` (builtin 9) computes the span
as a 16-bit value and returns `sign_extend32(int16(lo) + ((state * span) >> 32))`.

## 12. API

| member | purpose |
|---|---|
| `QEnvironment(game_dir, ...)` | load HOST data, module header, race state |
| `globals` / `memo` / entity arrays | raw Q memory |
| `read_entity` / `write_entity` / `next_entity` | builtin HOST access |
| `entity_record(kind, index)` | one raw record (base split applied) |
| `read_memo` / `write_memo` / `memo_page` | MEMO word access |
| `load_memo` / `save_memo` | `PLAYER<race>.QM` |
| `load_host` / `save_host` | HOST files in place |
| `save_relations` / `set_race_relation` / `race_relation` | `GREY.HST` |
| `race_name(race)` | builtin 21 |
| `next_random32` / `random_range` / `set_seed` / `seed_value` | RNG |
| `select_race` / `begin_race` / `race_plan` | per-race startup |
| `parse_race_arguments` / `parse_module_header` | standalone parsers |

## 13. Uncertainties and safe defaults

1. `[0x1ce]`/`[0x1cf]` semantics are inferred from the usage line and the
   per-race immediate execution; the module may also modify them.
2. The Pascal open-mode helper (`0x102ed`, `0x37a1`, `0x37aa`) was not fully
   decoded.  The implementation models the observed effect (in-place body
   rewrite preserving headers/trailers) instead of emulating `FileMode`.
3. The 5-byte registration code is not reproduced; only `registered`
   (first byte nonzero) is modelled.  The registration contact mutation is
   not applied.
4. `HCONFIG.HST` larger than 1000 bytes is truncated with a warning; Q would
   overrun MEMO page 0.
5. A module page count above `0x40` is clamped; Q only logs it and would
   overrun the MEMO allocation.
6. The RNG is a transliteration of the decompiled code, not yet verified
   against a DOS execution trace.
7. Q's heap is uninitialised; the environment zero-fills arrays instead.
8. Truncated HOST files raise `HostDataError`; only *missing* files are
   tolerated (`allow_missing`).
9. Accesses across the two base halves are not modelled (Q uses two separate
   allocations).
10. `next_entity` clamps starts outside `0..500`.
11. `GREY.HST` padding and `NEXTTURN.HST` extension are in-memory only; Q
    writes them to disk during startup.
12. `RACE.NM` is loaded into `0x199a`; the 30 bytes at `0x197c` (race 0)
    stay as in the image.

## 14. Verification

```
python3 -m unittest bots.tournament.theq_native.test_environment   # 54 tests OK
ruff check bots/tournament/theq_native/environment.py \
           bots/tournament/theq_native/test_environment.py          # clean
```

Covered: array dimensions and file->array mapping, base split records,
entity read/write and dirty flags, `next_entity` for all three kinds,
byte-identical `save_host`, MEMO load/save/invalid/missing, inclusive MEMO
page bounds (page 0, page 50 valid; page 51 invalid; page 50 roundtrip
through `.QM`), HCONFIG page 0,
turn parsing (10/18/19/20-byte `NEXTTURN.HST`), race argument parsing,
shareware/allowed guards, RNG determinism and range, missing files, and
snapshot comparisons of the key globals, relations, race names, base
far-pointer split and the MEMO page 50 mapping.  The tests use a `/tmp` copy
of the real game directory and skip when it is absent.

The sibling modules still pass: `test_hostdata` 14 tests, `test_qplayer`
53 tests.  `test_trn_bridge` currently has 5 failures in another
subagent's untracked work; it was not modified here.
