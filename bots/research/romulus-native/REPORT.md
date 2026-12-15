# Romulus native Linux port

Status: **success** - Romulus now builds as a native Linux x86_64 executable
with Free Pascal and produces TRN files that PHost accepts. The DOSBox path
(`bots/tournament/run_romulus.sh`) is untouched and still works.

## Goal

Romulus is a VGA Planets 3 computer player written for Borland Turbo Pascal 7
under MS-DOS. The original sources live in `bots/romulus/src` (read-only for
this task). The goal was to make it run natively under Linux for fast matches,
or to document exactly why that is impossible.

## Result at a glance

| Item | Value |
| ---- | ----- |
| Compiler | Free Pascal 3.2.2 (Ubuntu package `3.2.2+dfsg-32`) |
| Target | Linux x86_64, ELF, statically linked |
| Compile mode | `-Mtp` (Turbo Pascal) + `-CPPACKRECORD=1` |
| Binary | `bots/tournament/romulus-native/build/romulus` |
| RST input | 11 players of `games/G1` parsed without errors |
| TRN output | `player1..11.trn` produced |
| PHost validation | accepted, turn 63 -> 64 (first and second run) |
| DOSBox reference | still works, `run_romulus.sh` unmodified |

No blocking issues remained: the port is complete.

## Installing Free Pascal without root

`fpc` was not installed. The Ubuntu packages were downloaded and extracted
into a private prefix instead (no root, no system changes):

```bash
mkdir -p /tmp/opencode/fpc/debs
cd /tmp/opencode/fpc/debs
apt-get download fp-compiler-3.2.2 fp-units-rtl-3.2.2 fp-units-base-3.2.2
for d in *.deb; do dpkg-deb -x "$d" /tmp/opencode/fpc/root; done
```

Only `ppcx64` is shipped in the `.deb` (there is no `fpc` driver), so a small
wrapper passes the unit search paths:

```bash
BASE=/tmp/opencode/fpc/root/usr/lib/x86_64-linux-gnu/fpc/3.2.2/units/x86_64-linux
exec /tmp/opencode/fpc/root/usr/bin/ppcx64-3.2.2 -n \
  -Fu$BASE/rtl -Fu$BASE/rtl-console -Fu$BASE/rtl-extra \
  -Fu$BASE/rtl-objpas -Fu$BASE/rtl-generics -Fu$BASE/rtl-unicode \
  -Fu$BASE/tplylib -Fu$BASE/hash -Fu$BASE/paszlib "$@"
```

This is automated in `bots/tournament/romulus-native/setup-fpc.sh` (default
prefix `~/.local/share/romulus-native/fpc`; pass another prefix as argument).
Linking also needs the normal `as`/`ld` binutils, which are already present.

## Porting work

The sources were copied to
`bots/tournament/romulus-native/src` and the originals were not modified.

Surprisingly little was DOS-specific:

* **No `CRT` unit at all.** Output is plain `write`/`writeln`, so there is no
  screen/keyboard code to replace.
* **No direct memory access** (`Mem[]`, `Ptr`, `absolute`) and no `Inline`
  outside `Bsystem.pas`.
* **File I/O is standard Pascal** (`Assign`/`Reset`/`Rewrite`/`BlockRead`/
  `BlockWrite`/`Seek`), which FPC supports unchanged.
* The RST records are built from `word`, `integer`, `longint`, `byte` and
  `char`. In `-Mtp` mode FPC uses 16-bit `integer`, 32-bit `longint`,
  1-byte `boolean`/`char` and 256-byte short strings, exactly like TP7.

### Changes made in the copy

1. **`bsystem.pas` rewritten.** The original `uses dos`, `FSearch`, `Seg`/`Ofs`
   and 16-bit inline assembly with segment registers (impossible on x86_64).
   Replaced with:
   * `checkfile` -> `SysUtils.FileExists`
   * `copymem` -> `Move(PByte(source)^, PByte(dest)^, size)`
2. **`ship_fre.pas`:** added the missing `shipclas` unit to its `uses` clause
   (it calls `shipclas.tanker`). Turbo Pascal happened to accept the original
   arrangement; FPC requires the unit to be listed.
3. **File names / unit names normalized to lowercase.** FPC's unit lookup is
   case-sensitive on Linux, so `Bsystem.pas` was not found for `uses bsystem`,
   while `RST.PAS` matched `uses RST` by luck. All files were renamed to
   lowercase and the identifiers in `unit`/`uses` lines lowercased (Pascal
   identifiers are case-insensitive, so this is cosmetic).

A normalized diff against the original sources shows that only
`Bsystem.pas` and `SHIP_FRE.PAS` differ in content; every other file is
identical apart from filename/unit-name case and CRLF line endings.

## Compilation errors and how they were fixed

1. `RST.PAS(228,6) Fatal: Can't find unit bsystem used by RST`
   - Cause: case-sensitive file lookup on Linux.
   - Fix: lowercase file and unit names (see above).
2. `ship_fre.pas(345,51) Error: Identifier not found "shipclas"`
   - Cause: missing unit in the `uses` clause.
   - Fix: added `shipclas`.
3. Compiles, but at runtime:
   `4 Ships loading... 108 could not read ship data`
   - Cause: FPC aligned the `starship` record to 108 bytes, while the RST
     format stores a 107-byte record (TP7 build was unaligned). The same
     applied to planet (85), starbase (156), target (34), VCR (100) and
     general data (144).
   - Fix: compile with `-CPPACKRECORD=1` (pack records to 1 byte). This is the
     key flag for binary compatibility with the DOS data format.

After these three fixes the whole program compiled cleanly (no warnings shown
by this FPC build).

## Verification

Sandbox runs used copies of `games/G1` under `/tmp/opencode`; `games/` was
never written to.

1. Native run on all 11 players of `games/G1`, exit code 0, 11 TRN files and
   11 state files (`ship1..9.rom`, `shipa.rom`, `shipb.rom`).
2. PHost (`assets/phost/phost -k -Q . .`) on a copy of the game with the 11
   generated TRNs: exit code 0, `nextturn.hst` advanced from turn 63 to 64,
   no errors in `host.log`.
3. Second run in the same sandbox (state files present): state loaded and
   saved again, TRNs again accepted by PHost (63 -> 64).
4. DOSBox reference (`bots/tournament/run_romulus.sh -g games/G1 -p 1`) still
   runs and produces `player1.trn`.

## Known differences from the DOS build

These do not affect PHost acceptance but explain why the TRNs are not
byte-identical to DOSBox output:

* **`real` is 8 bytes** (IEEE double) in FPC, while TP7 used a 6-byte real.
  It is only used in diplomacy/firepower math, but rounding can differ by 1.
* **Random generator differs** (FPC vs TP7 `Random`), so random-friendly-code
  and similar choices differ. Note that repeated DOSBox runs of the same
  input also differ from each other (843/854/843 bytes), so byte equality was
  never expected.
* With the exact same data files as the DOS run, the native player1 TRN had
  the same size (854 bytes) as one DOS run and differed in ~60 bytes; the
  first differences look like coordinate values off by one, consistent with
  the `real` difference above.

## How to build and run

```bash
# 1. Build (installs a local FPC if none is available)
bots/tournament/romulus-native/build.sh

# 2. Smoke test: all 11 slots of G1, then validate with PHost
bots/tournament/romulus-native/run_romulus_native.sh -c

# 3. Tournament turn: slot 4, keeping state between turns
bots/tournament/romulus-native/run_romulus_native.sh -g games/G1 -p 4 \
    -s /tmp/opencode/rom4 -k
```

The launcher accepts the same options as `run_romulus.sh` (`-g -p -s -k -c -h`).
Output (`playerN.trn`, `shipN.rom`, `romulus.log`) appears in the sandbox
(default `/tmp/opencode/tournament-romulus-native`).

If `fpc` is already in `PATH`, `build.sh` uses it; otherwise it calls
`setup-fpc.sh`. Set `FPC=/path/to/fpc` to force a specific compiler.

## Arena integration fix: case-insensitive data files

The arena stages only `playerN.rst` and `xyplan.dat` into the game directory,
so the DAT files come from `assets/specs`, where they are named in UPPERCASE
(`BEAMSPEC.DAT`). Linux is case-sensitive and the launcher looked for the
exact lowercase names, which failed with:

```
ERROR: missing beamspec.dat in <staging> or .../assets/specs
```

Fixed in `run_romulus_native.sh` with a `find_ci DIR NAME` helper
(`find "$dir" -maxdepth 1 -type f -iname "$name" | head -1`). It is now used
for every input file lookup:

* the six data files: `beamspec.dat`, `engspec.dat`, `torpspec.dat`,
  `hullspec.dat`, `truehull.dat`, `xyplan.dat`
* `fizz.bin` (in `clients/PL1_G1`, fallback game directory)
* `playerN.rst` (the `all` case uses `find -iname 'player*.rst'`)

Files staged into the sandbox always get lowercase names, because Romulus
itself opens them in lowercase. The DOSBox launcher `run_romulus.sh` is not
touched and still works.

Verified with:

```bash
.venv/bin/python bots/arena/run_match.py --seed 123 --turns 2 \
  --bot-races 1-6 --opponent romulus --no-vpa-replay \
  --out /tmp/opencode/arena-native-smoke --work-dir /dev/shm/vgap-arena \
  --force --romulus-cmd "bots/tournament/romulus-native/run_romulus_native.sh -g {game} -s {sandbox} -k -p all"
```

Result: match completed, Romulus seats (races 7-11) `rc=0` in 0.09 s and
0.16 s for the two turns (about 0.9 s/turn for the whole match), final score
mp 1162 vs romulus 925.

## Files

* `bots/tournament/romulus-native/src/` - ported sources (copy)
* `bots/tournament/romulus-native/setup-fpc.sh` - local FPC install, no root
* `bots/tournament/romulus-native/build.sh` - compile the native binary
* `bots/tournament/romulus-native/run_romulus_native.sh` - launcher
* `bots/tournament/romulus-native/build/romulus` - built native binary
* `bots/research/romulus-native/REPORT.md` - this report
