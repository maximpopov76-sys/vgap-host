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

## Variable map (evidence-based)

| var | evidence | reading |
|---|---|---|
| 1,2 | warp section (`0xccb4`), ship build | thresholds in ship evaluation; identical for all races |
| 3..6 | `0xca91..0xcab7` | race-tuned comparison weights (5/4 doubled) |
| 7 | turn start `0x6d7`, warship assignments `0x3609` | assignment priority |
| 8,9 | starbase functions `0x67b7..0x6e50` | base/economy priority |
| 10,11 | starbase functions, ship building `0xf89f` | build priority |
| 22 | warship loop `0x7b29` | ship-slot bound (501) |
| 23 | `0x9f47` ship movement | ship index/offset |

`var22`/`var23` are general loop variables (412/595 reads), not per-race
parameters.

## Command `cmd=3 index`

Still unresolved. Evidence: `0x34b4` only validates `cmd` 5..0xc (entity
accessors) and `0x362f` reads `index:u16, field:u8, sub:u8` for `cmd=3`.
Observed indexes: `0x18, 0x83, 0xae, 0x7e, 0x0c, 0x15, ...`. They are small and
repeat (`0x83` nine times in the race blocks), so an id into a table is more
likely than an address, but no consumer was located. This is the main remaining
unknown of the record model.

## Status

- Entity accessors `cmd 5..0xc`: confirmed (planets/bases/ships/mines/hulls/engines/beams/torps).
- Race parameter table: confirmed.
- Three decision areas sketched with IR and confidence levels.
- Remaining: full AST/control-flow grammar, meaning of cmd3 index, semantics of
  the 24 unnamed builtins, overlay-resident code.
