# RomQ_bot (romq-native)

Hybrid tournament bot: a separate copy of `bots/tournament/romulus-native/`
(Romulus, Free Pascal native port) with selected v1 improvements from
`arena/analysis/ROMULUS-THEQ-IMPROVEMENTS.md` (Romulus vs The Q comparison).

- Binary: `build/romq_bot`
- Wrapper: `run_romq_native.sh` (same interface as `run_romulus_native.sh`)
- Source origin: copied from `bots/tournament/romulus-native/` (license/header
  notices preserved in source files). Original Romulus is untouched.

This is **not** a replacement for Romulus. Romulus remains the baseline for
mirror probes.

## Build

```sh
cd bots/tournament/romq-native
./build.sh
# -> build/romq_bot
```

Requires Free Pascal (`fpc`) in PATH or the local install used by the original
Romulus native port (`$HOME/.local/share/romulus-native/fpc/bin/fpc`).
`setup-fpc.sh` is copied from Romulus native and can install it.

## Run (smoke / arena-style)

```sh
# one player
bots/tournament/romq-native/run_romq_native.sh -g <game_dir> -p 2 -s /tmp/opencode/romq_build/run -c

# all players in RST dir
bots/tournament/romq-native/run_romq_native.sh -g <game_dir> -p all -s /tmp/opencode/romq_build/run -c
```

The wrapper stages a throw-away sandbox (default `/tmp/opencode/tournament-romq-native`),
copies required data files, runs `romq_bot`, and optionally validates TRNs with PHost (`-c`).

## v1 patches (I-01..I-03)

### I-01 (critical) — `src/shiputil.pas` `attackShip`

Problem (Romulus): intercept waypoint vector was inverted and fuel-shortage
fallback used wrong planet id.

- Intercept vector sign fixed:
  - before: `dx := x-trunc(ix); dy := y-trunc(iy);` (current - intercept)
  - after:  `dx := trunc(ix)-x; dy := trunc(iy)-y;` (intercept/target - current,
    matching `setWaypointP` convention `dx := tx-x; dy := ty-y`)
- Fuel-shortage fallback fixed:
  - before: reused `hd` for nearest-owned-world id then overwrote it with fuel
    usage; fallback called `setWaypointP(x,y,dx,dy,wf)` where `wf` was target
    warp/speed from `findShip` (not a planet id).
  - after: saves `home := nearestOwnedWorld(round(ix),round(iy))`, fallback to
    `nearestOwnedWorld(x,y)` if 0; on fuel shortage calls
    `setWaypointP(x,y,dx,dy,home)` and sets `s^.action:=7`.
- Dead/confusing `nrtd` recomputation removed (rtd from `distanceToIntercept`
  already includes return trip). `hd` remains only as temp distance/fuel value.

Expected effect: correct intercept geometry and safe retreat to an owned world
when intercept round-trip fuel is insufficient.

### I-02 (critical) — `src/diplo.pas` `aggressive`

Problem (Romulus): `aggressive` was declared and used by `ship_att.pas` planet
attack paths, but never assigned (planet-attack path effectively dead).

- `resetDip` initializes `aggressive := false`.
- `doDiplomacy` sets it after war count (`ch`) is known:

```pas
aggressive := (ch > 0) and (warready >= 45);
```

Constants/rationale:
- `ch > 0`: no war => `aggressive` false (required).
- `warready >= 45`: conservative readiness threshold. Existing diplomacy asks
  ceasefire when `warready < 35` and does no-war territory attack only when
  `warready > 85`; 45 enables planet attacks during war only when there is a
  modest ready-warship buffer, avoiding suicide attacks.

### I-03 (high) — `src/bases.pas` `upgradeTech`

Problem (Romulus): `upgradeTech` exited when `tech>5`, capping tech at 6.

Patch (minimal/safe, preserves early behavior):

```pas
EARLY_TECH_CAP = 6;   {original cap before late game}
LATE_TECH_CAP  = 10;  {late-game cap}
LATE_TURN      = 15;  {enable late upgrades from this turn}
TECH_RESERVE   = 150; {credits reserve for shipbuilding/ops}
```

Behavior:
- before turn 15: cap 6, reserve 0 (original behavior preserved).
- from turn 15: cap 10, require `credits > tech*100 + TECH_RESERVE` before
  upgrade (keeps 150 mc for shipbuilding/ops).

`doBases` devel condition remains `Etech/Htech/Wtech/Ttech < 6`, so it does not
block building once tech >= 6 (including 7..10). `turnNumber` is a global from
`rst.pas` already used in `bases.pas`.

## Smoke test (2026-12-19)

Temp workspace: `/tmp/opencode/romq_build/` (all test games/copies there).

Game copy source (read-only): `/mnt/vgap-arena-ram/vgap-arena/s1001-t50-romulus-r2,5,7,9-10-std/game`
(copied to `/tmp/opencode/romq_build/smoke_game`).

Commands:

```sh
bash bots/tournament/romq-native/build.sh
bash bots/tournament/romq-native/run_romq_native.sh -g /tmp/opencode/romq_build/smoke_game -p 2 -s /tmp/opencode/romq_build/smoke_run
bash bots/tournament/romq-native/run_romq_native.sh -g /tmp/opencode/romq_build/smoke_game -p all -s /tmp/opencode/romq_build/smoke_run_all -c
# comparison baseline (original Romulus, same game/mode):
bash bots/tournament/romulus-native/run_romulus_native.sh -g /tmp/opencode/romq_build/smoke_game -p all -s /tmp/opencode/romq_build/smoke_run_orig_all
```

Results:

- Build: OK (`build/romq_bot` produced by FPC 3.2.2).
- Original Romulus binary unchanged: `bots/tournament/romulus-native/build/romulus`
  SHA256 `8f535447a41f5fe569d4552fa35e80b24ddfd2d65d49a9412968b997b9ce1ffe`.
- Single-player smoke (`-p 2`): produced `player2.trn` (3372 bytes), no crash.
- All-player smoke (`-p all -c`): produced 11 TRNs, PHost accepted:
  `turn 51 -> 52`.
- RomQ TRN sizes (all players): 1=4191 2=3383 3=3861 4=3898 5=3790 6=2807 7=1400 8=3119 9=4041 10=3880 11=3653.
- Original Romulus TRN sizes (same game/mode): 1=3983 2=3326 3=3628 4=3834 5=3735 6=2900 7=1377 8=3153 9=4105 10=3933 11=3846.
- Byte-level differences exist for all 11 TRNs (expected due to I-02/I-03 on a
  turn-51 game; I-01 affects intercept cases). RomQ output was PHost-valid.

## v2 / remaining improvements

See `arena/analysis/ROMULUS-THEQ-IMPROVEMENTS.md` for deferred items:
I-04 HYP hull movement, I-05 fuel pre-check/range+threat radii, I-06 ETA/waypoint
normalization, I-07 colony quality/threat filter, I-08 hybrid taxes, I-09 spare
resources/cash logistics, I-10 threat-gated base defense, I-11 relation/ally-break
diplomacy, I-12 active scouting/scouted, I-13 race policy layer, I-14 torp/readiness.

v2 candidates should be A/B tested (especially economy/colonization/defense) and
validated with mirror probes before promotion.
