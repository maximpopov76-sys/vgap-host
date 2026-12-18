# THE Q 1.52: decision logic (companion to DOS-RE-THEQ.md)

Phase-8 notes for The Q reverse engineering. Everything below is derived from
`QPLAYER.Q` (87663 bytes) executed by the original `Q.EXE` 1.52 under the
Unicorn-based DOS VFS (`run_q_trace.py`) on a copy of a HOST game
(`/home/max/DOS_F/PHOST025/MH-001`, turn 20). Original game/Q files were only
read. Scratch data lives in `/tmp/opencode/theq_work` and is not committed.

Confidence levels used below:

- **confirmed** - two independent observations (code + runtime value or two runs);
- **strong** - one runtime observation plus consistent IR/structure;
- **hypothesis** - pattern only, explicitly unproven.


## Executive summary

How The Q decides, as far as the evidence goes:

- **Economy / bases.** It spends money inside `Q Performing starbase functions...`
  and `Q planning minerals...`: raises base tech, fills starbase stores, builds
  factories/mines/SDI on its planets, and sets colonist tax high (`taxC` up to
  ~23) with native tax moderate (`taxN` ~10). `Q Final Economy Check...` then
  *lowers* the native tax (`taxN 10 -> 1..4`). Per-race weights `var1..var11`
  tune the thresholds used here.
- **Colonization / settling.** `Q Utility Ship Assignments...` picks utility
  ships, gives them warp 7-9 and a waypoint, and marks an unload planet;
  `Q processing ship data...` converts that into unload orders (mission 11,
  `unplanet`, unload resource).
- **Defense / target selection.** `Q Planetary Firepower Check...` is the
  heaviest decision phase: for every planet it combines `distance`,
  `race_relation` and fixed radii (3600/850/1650/3400) and records threat/target
  data in MEMO pages.
- **Fleet management.** Ships with no mission get mission 2, a primary enemy is
  assigned, and special ships get mission 11. Warp and waypoints are assigned
  per ship in the utility/warship phases.
- **Movement.** `Q Ship Movement...` reads ship X/Y fields and `distance`,
  recomputes waypoints and warp, and updates the XY table.
- **Diplomacy.** Relation bits (`race_relation`) drive ally/enemy decisions and
  the alliance message texts; the per-race parameter blocks configure each race.

Still hypothesis: the exact meaning of `var1..var11`, most MEMO page layouts,
the script-function table and 20 builtins.

## How The Q plays a turn

1. Load `QPLAYER.Q`, initialise `var1..var11` from the block for the race being played.
2. Read the HOST data (`HCONFIG, PDATA, BDATA, SHIP, MINES, XYPLAN`, specs, `RACE.NM`, `GREY`).
3. `Q Clearing Old Data...` - reset MEMO working pages.
4. `Q Alliance Status Check...` - conditional, skipped when there is nothing to check.
5. `Q Starship Identification...` - normalise ships (warp/mission reset, friendly code).
6. `Q Planetary Firepower Check...` - the heaviest evaluation: threats, distances,
   relation masks, fixed radii; results go to MEMO.
7. `Q initializing databases...` / `Q Assigning Unassigned Ships...` - build indexes.
8. `Q Warship Arming...`, `Q Warship Armament Check...`, `Q Warship Assignments...`
   - choose warships, set mission/enemy, arm them.
9. `Q processing ship data...` / `Q assigning ship orders...` - turn decisions into
   orders (mission 11, unload target, cargo); the per-ship order loop.
10. `Q Performing starbase functions...` - base/tech/store/economy decisions.
11. `Q Warship Missions...` / `Q Utility Ship Assignments...` - mission and utility
    dispatch (colony ships get warp, waypoint, unload planet).
12. `Q Ship Movement...` - warp and waypoints for moving ships; XY table updates.
13. `Q Ships Default Mission Set...` / `Q Ships Enemy Set...` - fill gaps: mission 2
    and primary enemy.
14. `Q Spare Resources Utilized...`, `Q Final Economy Check...`,
    `Q Ship Final Fuel Check...` - spend leftovers, adjust taxes, fuel.
15. Save HOST data and the `.QM` memo file.

## Top rules a bot engineer could reimplement

| # | rule | condition / threshold | action / order | confidence | evidence |
|---:|---|---|---|---|---|
| R1 | per-race tuning | `race_id == N` | `var1..var11 = table[N]` | confirmed | 0x78..0x6a7; runs race 1 and A |
| R2 | normalise unknown ships | ship in identification list | `warp=0, mission=0`, rewrite friendly code | strong | `Starship Identification` diffs |
| R3 | default mission | `mission == 0` | `mission := 2` | confirmed | 6/10 ships per run |
| R4 | primary enemy | warship without enemy | `enemy := 6` (warships), 2/3/5 elsewhere | confirmed | `Ships Enemy Set`, `Warship Assignments` |
| R5 | unload order | cargo/fuel ship with target | `mission := 11`, `unplanet := target`, unload flag | strong | `processing ship data` |
| R6 | utility dispatch | colony/utility ship | `warp := 7..9`, set `xWay/yWay`, `col`, `unplanet` | strong | `Utility Ship Assignments` |
| R7 | base upgrade | owned base | `techH/techW++`, fill stores, spend planet tech | strong | `Performing starbase functions` |
| R8 | tax policy | owned planet | `taxC ~12..23`, `taxN ~10`; then native tax → 1..4 | strong | `planning minerals`, `Final Economy Check` |
| R9 | threat evaluation | every planet | `distance + race_relation + radii 3600/850/1650/3400` → MEMO | strong | `Planetary Firepower Check` profile |
| R10 | relation filter | every decision | bitmask `DGROUP:0x1b6[race]` | confirmed | `race_relation` 14440 calls |

## Confirmed vs hypothesis vs unknown

- **Confirmed**: 11 per-race parameter blocks and their gating; `cmd 5..0xc` =
  planet/base/ship/mine/hull/engine/beam/torp accessors with bounds; mission 2 and
  primary enemy assignments; MEMO = 50×1000 bytes, `.QM` = `QMEM\0` + pages;
  `03 <u32>` relative jumps (10/10 race blocks).
- **Strong**: phase-to-action attribution from HOST diffs; tax policy direction;
  utility-ship dispatch; base tech/store spending; jump base = end of record.
- **Hypothesis**: exact meaning of `var1..var11`; MEMO page contents (coordinate
  lists); radii semantics; several builtin names; `45*var22+var23`.
- **Unknown**: `cmd=3 index`; script-function table for `call_func`; 20 of 40
  builtins; overlay-resident code; `else`/`while` encodings.


## Variable frames and script functions (phase 15)

Two mechanisms were resolved by disassembling the helpers used by the VM:

- **Variable resolver `0x1000:0x3296`.** Every variable operand passes through
  it. For a negative index `i` it rewrites `i := i + [DGROUP:0x1805] + 1`; for a
  positive index it verifies `i <= [0x1805]`, otherwise it raises
  "Reference to non-existent variable". `[0x1805]` is therefore the **current
  frame base**: globals sit at slots `1..base`, locals are negative indices
  resolved into slots just below/at the base. In the race-A run the base was
  20, which is why `var20` looked like a global touched by every phase.
- **Script functions via `ext 0x00` (`call_func`).** The builtin reads a 32-bit
  function id from the module, errors with "Missing function" on `-1`, saves the
  current stream position, seeks to the id (a module offset), and runs a second
  token loop (`0x1000:0x4461`) over the function body; afterwards it restores
  the position. So there is no separate function table: **the function id is the
  byte offset of the function body in the module**. The body interpreter at
  `0x4461..0x466b` has its own dispatch on record bytes (0 = EOF, 2, 3, ...).
  This explains why `ext 0x00` spans in traces are large and variable: the
  whole function body is consumed.

Consequences for the AST decoder: `call_func` cannot be given a static operand
length without following the jump; the decoder prints `call_func(<offset>)` and
must stop (or follow the offset recursively, which is future work).


## Experimental validation (differential probes)

Method: a /tmp harness copies the HOST game, mutates one field class, runs the
original Q.EXE through the Unicorn VFS, and compares (a) the Q's HOST writes and
(b) the produced `PLAYER10.QM` with a baseline run. Two baseline runs produced
byte-identical HOST and QM outputs, so the emulator is deterministic and the
diffs are meaningful.

| probe | mutation | QM diff | HOST decision diff | reading |
|---|---|---:|---|---|
| `mission5` | all ship missions := 5 | 0 bytes | same mission writes on the same 7 ships | decisions do not depend on existing mission values |
| `enemy7` | all ship enemies := 7 | 0 bytes | same enemy writes on the same 7 ships | decisions do not depend on existing enemy values |
| `natives0` | all planet natives := 0 | 37 bytes | none | internal MEMO state reacts to natives but the HOST actions did not change in this turn |
| `tax0` | colonist tax := 0 on owned planets | 0 bytes | none | taxes are recomputed to absolute values, not adjusted |
| `fact0` | factories := 0 on owned planets | 2 bytes | planet #194: techH upgrade 9 -> 8, techW upgrade skipped, factories +1 | base tech upgrades depend on the planet's factories |

Consequences for the rules:

- **R3 (default mission)** and **R4 (primary enemy)**: the action set is
  independent of the previous field value - the Q assigns them from its own
  state, not from what was there.
- **R7 (base upgrade)**: refined - with no factories the Q upgrades less tech
  (`techH 9->8`, no `techW`) and spends on factories instead.
- **R8 (tax policy)**: strong - zeroing the tax did not change any later action,
  so the Q recomputes taxes rather than nudging them.
- `natives0` shows the Q's internal memo is sensitive to native population even
  when the visible orders are not; decoding the QM page semantics is needed to
  turn that into a rule.

Limits: one field class at a time, one game state, one race; the QM diff is
counted in bytes, not decoded fields.


## MEMO page format and the `natives0` diff

Decoded from the validators used by `op0d` (`0x333c`, `0x33cc`):

- a MEMO page holds **500 16-bit items**; item `i` (1..500) lives at
  `page*1000 + (i-1)*2`;
- page index must satisfy `0 <= page < [DGROUP:0x354]` (the page count);
- item index must satisfy `1 <= item <= 500`.

So `.QM` = `QMEM\0` + `[0x354]` pages × 500 words. This also explains why the
page dump contains alternating small values.

The `natives0` probe changed 37 bytes. Converted to word items
(`item = byte/2 + 1`) the changes hit the **same word positions on several
pages**: words 55, 56, 153, 154, 198, 199, 238, 354, 355, 380 on pages 2, 3, 4,
5, 9, 11, 12, plus word 1 of page 18. Values are always small (0..0x1de).

Interpretation (hypothesis): pages 2..5/9/11/12 are per-race working pages (or
per-player message pages) with a fixed record layout; zeroing native
populations changes the same fields of those records. Page 18 word 1 changed
from 7 to 9, i.e. a counter/state word. To turn this into named rules the page
record layout still has to be decoded (which page belongs to which race/topic).

## Implementation-ready rules

1. **Race profile**: `if race_id == N: var1..var11 := table[N]` (table above).
2. **Default mission**: `if mission == 0: mission := 2`.
3. **Primary enemy**: warships get `enemy := 6`; other armed ships get 2/3/5.
4. **Normalise unknown ships**: `warp := 0; mission := 0`, rewrite friendly code.
5. **Utility dispatch**: warp 7..9, set waypoint, `col`, `unplanet`.
6. **Unload order**: `mission := 11`, `unplanet := target`, unload flag.
7. **Taxes**: `taxC := 12..23`, `taxN := 10`, then native tax lowered to 1..4 in
   the final economy phase (recomputed, not adjusted).
8. **Base economy**: upgrade tech/stores while affordable, then factories/
   mines/SDI; upgrades depend on the planet's factories.
9. **Threat evaluation**: `distance + race_relation` with radii
   3600/850/1650/3400, results stored in MEMO.
10. **Tie-breaking**: `random_range(lo,hi)` is the only confirmed strategic RNG.


## Evidence base

- VM: stack machine; VStack `DGROUP:0x1803 + i*4`, SP `DGROUP:0x1997`.
- Module stream: `getc` `0x1000:0x0095`, 64 KiB window (`0xfff0`) at `[DGROUP:0x6b6]`.
- Record model: `<expr> 00 <cmd> [payload]` (`0x1000:0x3943..0x3a4e`):
  `cmd 4` stores into `var[idx]` (`0x861 + idx*4`), `cmd 0xd` stores into MEMO
  (`page*1000 + item*2 - 2`), `cmd 3` carries `u16 index, u8 field, u8 sub`.
- `qmodule_disasm.py --trace` annotates the command stream, so IR lines read like
  `load 3`, `planet_field`, `cmd4(var=...)`.

## Per-race parameter table (confirmed)

Each race block at `0x78 … 0x6a7` has the shape
`eq(race_id, N); cmd3; var1 := ...; var2 := ...; ...; cmd7` and is gated by the
current race. Confirmed by two runs:

- race A (10): final `var1..var11` = `600,250,1400,4000,3000,3000,10,5,5,5,1`,
  exactly the block for race 10;
- race 1: `var1..var6` = `600,250,1000,4000,2000,3000`, exactly the block for
  race 1 (the rest changed during play).

| race | var1..var11 |
|---:|---|
| 1 | 600, 250, 1000, 4000, 2000, 3000 |
| 2 | 600, 250, 1000, 4000, 3000, 3000, 10, 5, 6, 5, 1 |
| 3 | 600, 250, 1500, 4000, 2500, 3000, 10, 5, 5, 5, 1 |
| 4 | 600, 250, 1500, 4000, 3000, 3000, 10, 5, 5, 5, 1 |
| 5 | 600, 250, 1400, 3000, 1500, 2500, 6, 5, 5, 5, 1 |
| 6 | 600, 250, 2500, 4000, 2000, 3000, 9, 5, 5, 5, 1 |
| 7 | 600, 250, 1500, 5000, 2500, 3000, 10, 5, 5, 5, 1 |
| 8 | 600, 250, 2000, 5000, 2500, 3000, 10, 5, 5, 5, 1 |
| 9 | 600, 250, 1500, 4000, 3000, 3000, 10, 5, 2, 5, 1 |
| A | 600, 250, 1400, 4000, 3000, 3000, 10, 5, 5, 5, 1 |
| B | 600, 250, 1500, 4000, 4000, 3000, 10, 5, 5, 5, 1 |

Meaning of the variables is not fully resolved (see below). The first six are
consumed by the ship/threat evaluation; values 1 and 2 are identical for all
races, 3..6 vary strongly (e.g. race 7/8 have 5000 for var4), which is consistent
with race-tuned strategy weights rather than HOST data fields.

## Area 1: ship evaluation / "has warp" weighting (anchor 0xca4e)

IR (`qmodule_disasm.py --trace`):

```
00ca63  load -16 ; ext obj_x          ; X of local object
00ca6d  load -16 ; ext obj_y          ; Y
00ca77  int16 4000 ; op0d ; 0         ; map size constant 4000
00ca7f  int16 43 ; ext race_id ; add
00ca86  int16 1 ; ext builtin 7 ; op13
00ca91  load -6 ; load 3 ; cmp16
00ca98  load -8 ; load 6 ; cmp16
00ca9f  or
00caa0  load -9 ; load 5 ; int16 2 ; op13 ; cmp16
00caab  or
00caac  load -7 ; load 4 ; int16 2 ; op13 ; cmp16
00cab7  or
00cab8  00  -> cmd3(idx=1176) cmd7(end)
```

- **Condition (strong):** logical OR of four comparisons between ship/object
  attributes held in locals `-6,-8,-9,-7` and race parameters
  `var3`, `var6`, `var5*2`, `var4*2`.
- **Constants:** `4000` (map edge), `43` (added to `race_id`), `2` (multiplier).
- **Action (hypothesis):** the branch body is a `cmd3` block; it drives later
  ship-selection state. The exact order affected (mission/attack/warp) needs the
  overlay code that builds locals `-6..-9`.
- **Why it stops here:** locals `-6..-9` are assigned before `0xca00`, outside the
  captured window; re-running with a larger window is possible but each windowed
  full turn costs ~35 s and the 64 KiB log is dominated by repeated blocks.

## Area 2: warship mission loop (anchor 0x7b08)

```
007b26  int16 500
007b29  load 22
007b2c  lt                 ; 500 < var22   (var22 = 501 at end of turn)
007b2d  00                 ; loop condition
007b34  op07 0
007b3b  ext race_id
007b3d  ne
007b3e  op0d
007b3f  int16 36
007b43  load 22
007b47  or
007b48  00
```

- **Condition (strong):** iterate while `500 < var22`; 500 is the VGA Planets
  ship limit and `var22` behaves like "last used ship slot + 1" (501).
- **Actions:** race filter (`race_id != ...`) and a 36-step index (`int16 36`)
  combined by OR; the block is re-executed for each ship (observed repeats).
- **Confidence:** strong for the loop bound, hypothesis for the semantics of 36.

## Area 3: mineral planning loop (anchor 0x11c0b, executed for race 1 only)

```
011c31  int16 150 ; load -11 ; add
011c3e  load -8 ; ext obj_x
011c48  load -8 ; ext obj_y
011c52  int16 1
011c5a  load -5 ; load -4 ; int16 830 ; load -7 ; ext builtin 0x14
011c6d  load -6 ; int16 0 ; ne
011c74  00  -> cmd3(idx=106) cmd7(end)   ; if ...
011c7b  load -6 ; ext builtin 0x00       ; call script function
011c8b  load -3 ; ship_field(index=-1, field=<load -6>) ; load -6 ; add
011c98  00  -> cmd4(var=-3) cmd6(assign)
011caa  00  -> cmd4(var=-2) cmd6(assign)
011cbc  00  -> cmd4(var=-1) cmd6(assign)
011cc1  load -7 ; int16 1 ; add
011cc8  00  -> cmd4(var=-7) cmd6(assign)   ; increment loop index
```

- **Condition (strong):** `builtin 0x14(load -5, load -4, 830, load -7) != 0`;
  830 is a distance-like constant (coordinates are 0..4000).
- **Actions:** call script function `builtin 0x00`; accumulate
  `ship_field(index=-1, field=<load -6>)` into locals `-3,-2,-1`; increment `-7`.
- **Confidence:** strong for the shape, hypothesis for the meaning of 830
  (radius) and of the accumulated fields.
- The phase did not execute in the race-A run, so this is also a concrete
  race-dependent branch.

## Phase profile (race A full turn)

VM-level profile of every executed phase: builtins called (named where known),
most frequent small integer constants and global/ local variable slots. This is
the practical map of "what a phase does"; it was produced by a scratch hook on
the token dispatch (`0x13b7a`) and is reproducible with `run_q_trace.py` plus a
token log. Numbers are counts, not values.

| phase | top builtins | frequent constants | top vars |
|---|---|---|---|
| `<start>` | race_id×205, g1cf×3, turn_number×2, b16×1 | 500, 1, 5, 10, 3000, 2000, 0 | v21, v20 |
| `Q Clearing Old Data...` | memo_read×21, race_id×11, race_rel×11, turn_number×1 | 50, 11, 1, 30 | v20 |
| `Q Initializing Ship Data...` | race_id×521, strfrag×70, b25×11, race_rel×10, b0f×10 | 0, 32, 31, 500, 34, 35, 33 | v20 |
| `Q Starship Identification...` | race_id×600, b14×588, race_rel×109, shortstr4×11, memo_read×1 | 0, 1, 500, 49, 3, 33, 10 | v21, v22, v20, v19 |
| `Q Planetary Firepower Check...` | race_rel×10333, b14×6564, distance×5478, race_id×1025, memo_read×500 | 0, 1, 3600, 49, 46, 850, 1650 | v25, v29, v28, v24, v26, v27 |
| `Q Starship Location Identification...` | race_id×350, b13×11, obj_x×11, obj_y×11, distance×11 | 500, 1, 0, 37, 30000, 3, 38 | v22, v27, v23, v24, v25, v26 |
| `Q Starship Unloading...` | race_id×1739, b13×261, race_rel×52, memo_read×38, b07×37 | 500, 0, 18, 1, 2, 24, 12 | L-1, L-3, L-4, L-2, L-5, L-15 |
| `Q Assigning Unassigned Ships...` | race_id×2476, call_func×623, b13×84, b14×42, race_rel×40 | 500, 12, 0, 1, 16, 14, 17 | L-1, L-2, L-3, L-4, L-5, L-6 |
| `Q Warship Arming...` | race_id×251, b14×20, call_func×14, b06×4, obj_x×2 | 500, 2, 0, 72, 82, 100, 101 | v28, v22, v27, L-1, L-3, L-4 |
| `Q Warship Armament Check...` | b13×3375, race_rel×1644, race_id×846, b14×165, call_func×56 | 0, 1, 12, 14, 3, 44, 30000 | v23, v24, v22, v25, v28, v27 |
| `Q processing ship data...` | race_id×2786, call_func×1542, b13×203, race_rel×137, distance×104 | 0, 500, 17, 16, 11, 6, 2 | L-1, v26, v31, v22, v30, L-2 |
| `Q Performing starbase functions...` | race_rel×1807, obj_x×776, obj_y×776, race_id×775, b17×255 | 500, 0, 12, 99, 2, 20, 3 | L-1, L-4, L-7, v35, L-5, L-12 |
| `Q Warship Missions...` | race_id×148, race_rel×14, turn_number×9, g1cf×9, call_func×1 | 36, 500, 0, 10, 5, 3, 7 | v22, v23, v24, L-2, v26, L-1 |
| `Q Utility Ship Assignments...` | race_id×468, b13×109, b14×10, turn_number×10, memo_read×6 | 500, 0, 1, 30, 36, 31, 32 | v22, v28, v23, v27, v24, L-2 |
| `Q Ship Movement...` | obj_x×488, obj_y×488, distance×429, call_func×347, race_id×346 | 1, 0, 500, 37, 33, 41, 8 | v31, v22, v32, v30, v25, v28 |
| `Q Ships Default Mission Set...` | race_id×121, b1b×6 | 0, 500, 2, 5, 37, 10, 74 | v22 |
| `Q Ships Enemy Set...` | race_id×115, race_rel×17, b14×13, obj_x×6, obj_y×6 | 0, 500, 36, 1, 870, 10, 20 | v22, v27, v23, v26, v24, v25 |
| `Q Spare Resources Utilized...` | race_id×501 | 500, 3, 1, 20, 0, 6 | v22 |
| `Q Final Economy Check...` | race_id×500 | 500, 0 | v22 |
| `Q Ship Final Fuel Check...` | race_id×219, race_rel×109, memo_read×2, turn_number×1 | 0, 500, 4, 9, 49, 2, 10 | v22, v23, v24 |

Reading of the profile:

- `race_id` (`0x01`) and `race_rel` (`0x24`) are used in nearly every phase:
  The Q constantly filters objects by owner/relation.
- `planet_field` (`0x05`) appears in `Q Performing starbase functions...`
  (776), `Q Warship Arming...` (2) and others; `ship_field` (`0x07`) dominates
  in `Q Ship Movement...` (329) and `Q Warship Armament Check...`.
- `distance` (`0x12`) is concentrated in `Q Planetary Firepower Check...`
  (5478) and `Q Ship Movement...` (429): range checks for combat/movement.
- `Q Planetary Firepower Check...` is the heaviest decision phase: 25k+ calls
  to `race_rel`/`0x14`/`distance` and constants `3600, 850, 1650, 3400`.
- `Q Performing starbase functions...` mixes base fields (`0x03/0x04`), memo
  reads and relation checks - the build/defense logic.
- Globals `v20` and `v22` are touched in almost every phase; `v23..v29` cluster
  around ship/planet checks and `v30..v37` around movement/firepower.

## Phase -> action attribution (HOST array diffs)

Method: at every phase-message boundary the Q's in-memory HOST arrays were
snapshotted and diffed (planets 500×85, bases 500×156, ships 500×107, mines
500×12, XY 500×6, MEMO 50×1000); field names come from `vgap_host/formats.py`.
Two full turns were profiled: race A and race 1. Array layout was validated
against `SHIP.HST` (byte-identical records).

| phase | entity | observed actions | confidence |
|---|---|---|---|
| `Q Starship Identification...` | ship | warp → 0, mission → 0, friendly code rewritten (e.g. `UUS`→`Q99`) for 8-12 ships | strong |
| `Q Utility Ship Assignments...` | ship | warp `0→7/9`, `xWay/yWay` set, `unplanet` set, `col` set | strong |
| `Q Ships Default Mission Set...` | ship | mission `0→2` for 6 (race A) / 10 (race 1) ships | confirmed |
| `Q Ships Enemy Set...` | ship | primary enemy `0→2/3/5` | confirmed |
| `Q Warship Assignments...~` | ship | mission `0→2`, enemy `0→6` | confirmed |
| `Q processing ship data...` | ship | mission `0→11`, `unplanet 0→224`, unload resource flag `@88 0→1` | strong |
| `Q Performing starbase functions...` | base+planet | tech `techH 6→9`, `techW 5→6`; store arrays filled; planet mines/factories/SDI/tech spent | strong |
| `Q planning minerals...` (race 1) | planet/base/ship | `taxC 0→12/22/23`, `taxN 0→10`; factories/mines/SDI added; base `techT 8→10`; ship `eleS` set and unload | strong |
| `Q Final Economy Check...` (race 1) | planet | native tax lowered `taxN 10→1..4`, `17→1` | strong |
| `Q Assigning Unassigned Ships...` | ship | friendly code bytes changed | strong |
| `Q Warship Missions...` | MEMO | per-ship coordinate/waypoint lists written into memo pages 30-32 | hypothesis |
| `Q Planetary Firepower Check...` | MEMO | target/threat lists written into memo pages (values 0..4000) | hypothesis |

Plain-language summary:

- **Colonization / settling**: `Utility Ship Assignments` gives colony ships a
  speed and a waypoint, marks the unload planet; `processing ship data` turns
  that into unload orders (mission 11, unload target).
- **Economy / base building**: `Performing starbase functions` and `planning
  minerals` spend money on tech, stores, factories, mines and SDI, set colonist
  and native taxes, and upgrade base tech; `Final Economy Check` then lowers the
  native tax rate.
- **Defense / target selection**: `Planetary Firepower Check` is the heaviest
  decision phase (`distance` 5478, `race_relation` 10333, constants 3600/850/
  1650/3400) and records threat/target data in MEMO pages.
- **Fleet management**: default mission 2, primary enemy set, mission 11 for
  special/unload ships, warp and waypoints assigned per ship.
- **Diplomacy / messages**: alliance text is assembled from the string
  fragments; `race_relation` decides who is an ally/enemy.

The MEMO pages behave as the Q's working memory: pages 30-32 and 44-45 hold
per-ship coordinate words (values in 0..4000), pages 17/19/20 hold index/value
lists, and pages are read back in later phases (`memo_read`).


## Control flow: `03 <u32>` is a relative jump (strong)

In a record, `03 <u32>` follows an expression terminated by `00`. Treating the
u32 as a *signed relative jump* from the end of the value explains the layout:

| where | u32 | end of u32 | computed target | actual target |
|---|---:|---:|---|---|
| race 1 condition | `0xae` | `0x84` | `0x84+1+0xae = 0x133` | race 2 block at `0x133` |
| race 2 condition | `0x83` | `0x13f` | `0x1c3` | race 3 block at `0x1c3` |
| race 3 condition | `0x83` | `0x1cf` | `0x253` | race 4 block at `0x253` |
| race 10 condition | `0x83` | `0x5bf` | `0x643` | race 11 block at `0x643` |
| race 11 condition | `0x7e` | `0x64f` | `0x6ce` | epilogue after the race table |
| warship-mission loop | `-49` | `0x7b53` | `0x7b57-49 = 0x7b26` | loop body `0x7b26` |
| movement loop | `-51` | `0x9f73` | `0x9f77-51 = 0x9f44` | loop body `0x9f44` |
| message skip | `0x35` | `0x6f6` | `0x6f6+1+0x35 = 0x72c` | next token `0x72c` |

Observations:

- Forward skips use `value_end + 1` as base in every checked sample (8/8).
- Backward jumps use `value_end + 4` in the two checked samples. The base is
  therefore most likely "end of the command record" and the record tail after
  the u32 differs by command kind (1 vs 4 bytes). This is a strong model, not yet
  a closed proof.
- Consequence: `14 00 03 <u32>` is an **`if` statement**: evaluate the condition,
  and if it fails, jump `u32` bytes forward over the body. Negative offsets are
  **loop-backs** to the start of a block. `07` closes a block.

This explains why the "matrix" blocks are gated per race, why the same warship
block repeats, and why `0xffffffdd`-style negative values exist among the 329
`14 00 03 <u32>` records.

Refinement (phase 12): a blind statistical test over all 329 records ("is the
target byte a plausible token?") is not discriminating - most bytes of the
module are plausible token bytes - so the evidence rests on the exact
block-start matches above (10/10 for the race table) and the two loops. The
working model is therefore: the jump base is the **end of the command record**;
forward records have a 1-byte tail after the u32, the loop records a 4-byte tail.

Still open: the exact record-tail length convention, the representation of
`else`/`while` (probably the same jump pair), and the script-function table used
by `ext 0x00 call_func`.


## Rules by area (phase 12)

Confidence: **confirmed** (two independent observations), **strong** (runtime
observation plus consistent IR), **hypothesis**.

### Economy and base building

- **E1 (strong).** In `Q Performing starbase functions...` The Q upgrades its
  bases (`techH 6->9`, `techW 5->6`), fills store arrays, and spends tech on
  planets (`mines 132->153`, `factories 32->53`, `eleT 15->199`).
- **E2 (strong).** In `Q planning minerals...` (executed for race 1, skipped for
  race A) it sets `taxC 0->12/22/23` and `taxN 0->10`, adds factories/mines/SDI,
  raises `techT 8->10`, and uses ships for mineral transport (ship `eleS` set,
  unload order).
- **E3 (strong).** In `Q Final Economy Check...` it lowers native tax
  (`taxN 10->1..4`, one `17->1`) - i.e. it balances happiness against income at
  the end of the turn.
- **E4 (hypothesis).** `var1..var11` are per-race thresholds/weights feeding
  these decisions: `var3..var6` are compared (two of them doubled) against ship
  values in the warp/threat section; `var8/9` are used in starbase functions;
  `var10/11` in ship building.

### Colonization / settling

- **C1 (strong).** `Q Utility Ship Assignments...` sets colony/utility ships to
  warp 7-9, writes `xWay/yWay`, and sets `unplanet` and `col`.
- **C2 (strong).** `Q processing ship data...` turns those into unload orders:
  mission `0->11`, `unplanet 0->224`, unload-resource flag `@88 0->1`.
- **C3 (hypothesis).** Target planets come from MEMO pages written earlier
  (pages 30-32/44-45 hold coordinate words in 0..4000).

### Defense / firepower

- **D1 (strong).** `Q Planetary Firepower Check...` evaluates each planet with
  `distance` (5478 calls), `race_relation` (10333), and constants
  3600/850/1650/3400; results are written to MEMO.
- **D2 (hypothesis).** The 3600/850/1650/3400 constants are engagement/defence
  radii; the per-race parameters scale the threat estimate (Area 1 IR).

### Fleet assignments and missions

- **F1 (confirmed).** `Q Ships Default Mission Set...` sets mission 2 for ships
  with mission 0 (6 ships race A, 10 race 1).
- **F2 (confirmed).** `Q Ships Enemy Set...` sets primary enemy (`0->2/3/5`) and
  `Q Warship Assignments...~` sets mission 2 + enemy 6 for warships.
- **F3 (strong).** `Q Starship Identification...` normalises captured/unknown
  ships: warp->0, mission->0, friendly code rewritten.
- **F4 (strong).** The warship loop runs while `500 < var22` (`var22=501`), i.e.
  over all ship slots, and filters by race.

### Movement

- **M1 (strong).** `Q Ship Movement...` reads ship X/Y (`obj_x/obj_y`), computes
  `distance`, assigns waypoints and warp, and updates the XY table.
- **M2 (hypothesis).** `45*var22 + var23` is the index arithmetic into the ship
  array for those updates.

### Diplomacy / messages

- **P1 (hypothesis).** `race_relation` (bitmask `DGROUP:0x1b6`) decides ally vs
  enemy; the module contains the alliance text fragments and they are pushed 9
  times in a turn (once per other race).


## Variable map

| var | evidence | reading |
|---|---|---|
| 1..6 | race blocks; warp section `0xca91..0xcab7`; ship build `0x10b44..` | race-tuned thresholds/weights (5 and 4 are doubled in comparisons) |
| 7 | turn start `0x6d7`; warship assignments `0x3609` | assignment priority |
| 8,9 | starbase functions `0x67b7..0x6e50` | base/economy priority |
| 10,11 | starbase functions; ship build `0xf89f` | build priority |
| 19..21 | Identification / warship arming / starbases | working globals (mutable) |
| 22 | warship loop `0x7b29`, movement `0x9f47` | ship-slot bound (501 at end of turn) and index |
| 23..29 | ship movement, armament, starbase | per-section working globals (mutable) |
| 30..37 | ship movement, firepower, starbase | per-section working globals (mutable) |
| negative (`0xffff` = -1, …) | local frame slots in every phase | expression temporaries / locals |

Positive slots 19..37 are written during the turn (`cmd4`), so they are mutable
working variables rather than static per-race parameters. Only 1..11 are seeded
from the race table.

## Command `cmd=3 index`

A full-turn hook on `0x1000:0x362f` counted the first argument: `0x07` (ship
field) 70376, `0x05` (planet field) 17502, `0x06` (base field) 829, then a long
tail. **`cmd=3` occurred exactly once in the whole turn, with index 0.** The
other values (`0x47`, `0x4e`, `0xde`, ...) show that `0x362f` is also a generic
value formatter, not only the record-command handler.

Consequence: the numerous `14 00 03 <u32>` records are *not* the `0x362f`
cmd=3 path. They are more likely a typed value (`03` = 32-bit integer) read by
the outer record parser, together with `02 01 <len> <str>` (string),
`04 <byte>` (byte) and `06 ...` (composite). The purpose of the u32 itself
(possible line/statement id) is still unknown. This corrects the phase-7 note
that called it "cmd3 payload".


## Status

- Entity accessors `cmd 5..0xc`: confirmed (planets/bases/ships/mines/hulls/engines/beams/torps).
- Race parameter table: confirmed.
- Three decision areas sketched with IR and confidence levels.
- Control flow: `03 <u32>` is a relative jump (forward = skip, negative =
  loop-back); `14 00 03 <u32>` is an `if` statement. This supersedes the earlier
  "purpose of `03 <u32>` unknown" note.
- Resolved: variable frame model (`0x3296`, `[0x1805]` = frame base) and the
  script-function mechanism (function id = module offset, body interpreted by
  `0x4461`).
- Remaining: exact record-tail/base convention, `else`/`while` forms, semantics
  of the 20 unnamed builtins, overlays.
- Phase-to-action attribution now exists for both races; the open part is the
  exact *condition* for each action (needs the AST/control-flow grammar).
- Builtin names now 20/40 (`max32 0x07`, `abs32 0x08`, `mission_group 0x1b`
  added from the handlers at `0x11b6`, `0x122b`, `0x2cf4`).
