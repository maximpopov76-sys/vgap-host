# THE Q 1.52: DOSBox/Unicorn parity, registration and deterministic clock

Date: 2026-12-19. Repo: `test_host`. All scratch work, copies and runs:
`/tmp/opencode/theq_parity/` (nothing written to `/home/max/Coding/VPA/` except
this report and the patched tools). No commit was made.

## Summary

- **Registration fixed.** The Q builds its registration file name from
  `ParamStr(0)` minus the last 3 characters plus `REG`. Unicorn's fake DOS
  environment did not contain the trailing program path that DOS puts after the
  environment strings, so `ParamStr(0)` was empty, the computed length
  underflowed to `0xfd`, and the open was never attempted (the observed
  `INT 21 AH=3F bx=0` read of 200 bytes was the subsequent read from stdin).
  Appending the standard `word length` + ASCIIZ program path fixes it:
  `Q.REG` is opened (handle 5, 200 bytes) and the banner becomes
  `Registered to ...`.
- **Clock is controllable.** `run_q_trace.py --dos-time HH:MM:SS[.hh]` sets
  CX/DX for `INT 21 AH=2C`; The Q's `Randomize` stores CX at `DGROUP:0x39c` and
  DX at `0x39e`. The default remains `12:00:00` (`CX=0x0c00, DX=0`).
  For DOSBox, an `LD_PRELOAD` shim freezing `time()/gettimeofday()` plus
  `TZ=UTC0` gives a controlled DOS clock; two runs with the same frozen epoch
  are byte-identical and a different epoch changes The Q's output.
- **Parity status:** with both emulators at `01:02:03`, `BDATA.HST` and
  `Q10.LOG` are byte-identical; `PLAYER10.QM` differs in 3 bytes; `SHIP.HST`
  in 25 bytes; `PDATA.HST` in 3 bytes; `Q.LOG` only in free-memory and elapsed
  time. Byte-exact HOST/QM parity with DOSBox 0.74 was **not** achieved; the
  residuals are emulator-environment dependent (see "Oracle variance").

## Inputs

Same copies for every run (`/tmp/opencode/theq_parity/host_base` =
`/home/max/DOS_F/PHOST025/MH-001/*` plus `PLANET.NM` from
`/home/max/DOS_F/ARCHIV/PLANETS.wrk/HOST`; Q files from
`/home/max/DOS_F/BOTS/Q/Q/`). Originals were only read.

| file | sha256 |
|---|---|
| `Q.EXE` | `70fd45a921588d192f378b888af63a95a16a06c1d3cd059c610d8bb8dda31214` |
| `QPLAYER.Q` | `4938d0a7fd0b7ef9d2e86ae6cc8fe6e26bc3e8bca8304bad1a85412a2655ebd2` |
| `Q.REG` | `cadd31b25dae82940cf69efbe5de8f2141252af0bf7ba3c990277e6b2588b0b1` |
| `PDATA.HST` (in) | `e8eb71fe9baeda82b089bbdcaa812270c718473ae51df16841a7148337e88cd4` |
| `SHIP.HST` (in) | `dd9b52c262588a83558701713d4da24994b55e88242e915973d6c2cbee0d4363` |
| `BDATA.HST` (in) | `fc5bcd56df60b16300442fe0c1eafed4b65521b9f0b698efe61edecf6565e3fa` |
| `PLAYER10.QM` (in) | `4335842904dda318544d4568b8068c0057ee3b08fb2b27cc3af0946449eaa311` |
| `HCONFIG.HST` (in) | `756fc483b2706d7324c5fd5b4552e53d8bcd1fd2918e241bf1f122c0d5c0b68d` |
| `NEXTTURN.HST` (in) | `fe393e05ed673d0334505f7de46119f49b3ac6c60dc15f974f3d6c5b1a3f6e24` |

## Registration (Q.REG)

Evidence chain (Unicorn, `Q.EXE` payload image offset = linear - 0x10000):

1. Registration check entry `0x1000:0x49ca`; it calls `ParamStr(0)` via
   `lcall 0x162d,0x3998` (`0x49e7`) and clamps it to 0x7f bytes
   (`0x162d:0x3b63`).
2. Before the fix the returned Pascal string was empty (`[DGROUP:0x6e0]=0`),
   then `sub byte [0x6e0],3` underflowed to `0xfd`; appending `REG` saturated
   the length to `0xff` and `Assign` produced an empty filename. No
   `AH=3D` was issued; the following `AH=3F cx=0xc8` read came from handle 0
   (stdin).
3. DOS passes the program path after the environment block:
   `ENV strings, 00, word len, 'PATH\PROG.EXE', 00`. `ParamStr(0)` reads it.
   `run_q_trace.py` now builds exactly this block
   (`dos_support.build_environment`), with the program path taken from
   `--qexe`'s basename (DOS-style upper case).
4. After the fix: `OPEN 'Q.REG' -> h=5 size=200`, the decryption/checksum at
   `0x1000:0x4a61..0x4acf` passes and the banner is `Registered to ...`.
   Without `Q.REG` in the mount the run still prints `SHAREWARE VERSION`
   (verified), so the fallback is unchanged.

This also matches DOSBox: with `cd Q; Q.EXE C:\GAME2\ a` DOSBox opened
`Q/Q.REG`; launched as `Q\Q.EXE` from `C:\` it opened `Q/Q.REG` (i.e. the
path is `ParamStr(0)`-relative). Changing `PATH`/`COMSPEC` did not change the
opened name; adding the environment tail is the relevant part.

## Deterministic clock

`timeshim.c` (in `/tmp/opencode/theq_parity`, not committed) overrides
`time()`, `gettimeofday()` and `clock_gettime(CLOCK_REALTIME)` with
`VPA_FIXED_EPOCH`; monotonic clocks stay real. `TZ=UTC0` makes DOSBox's
`localtime()` deterministic. Epoch `820458123` = 1996-01-01 01:02:03 UTC;
`localtime` logging confirmed DOSBox hands `01:02:03` to its DOS clock.

DOSBox 0.74-3, two runs, same epoch: `PDATA/SHIP/BDATA/PLAYER10.QM/Q.LOG/Q10.LOG`
all byte-identical (`dbx1` == `dbx2`). A different epoch (`820460000`)
changes `PDATA/SHIP/QM`, so the clock really seeds The Q.

Unicorn: `--dos-time 01:02:03` produced `CX=0x0102` at `DGROUP:0x39c`
(watchpoint `0x1a7ac`), i.e. the same `RandSeed` bytes
(`CX=hour:minute`, `DX=second:hundredths`). Default `12:00:00` still writes
`0x0c00` (checked), so old behaviour is preserved.

## Parity runs and results

Commands:

```bash
# DOSBox 0.74-3 (config autoexec):
#   mount c /tmp/opencode/theq_parity/dbx1
#   c:
#   cd Q
#   Q.EXE C:\GAME2\ a > C:\DOSOUT.TXT
#   exit
TZ=UTC0 VPA_FIXED_EPOCH=820458123 \
  LD_PRELOAD=/tmp/opencode/theq_parity/timeshim.so \
  SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy \
  dosbox -conf dbx1.conf -exit

# Unicorn:
PYTHONPATH=/home/max/tools/dos_re/pydeps python3 bots/tools/dos_re/run_q_trace.py \
  --mount /tmp/opencode/theq_parity/uni1 --cwd Q --args 'C:\GAME2\ a' \
  --dos-time 01:02:03 --dump /tmp/opencode/theq_parity/uni1_dump --seconds 300
```

Both on fresh identical copies of the same HOST set, race A (`a`).

| output | DOSBox 0.74 | Unicorn | match |
|---|---|---|---|
| `BDATA.HST` | `f87f71cb22105ff8a9a59505b51b1f9c07a4f272f5fe20a7d4c7982bebcb167c` | same | **yes** |
| `Q10.LOG` | `db2df9fb50a603fbde7d16098ab926df3e10596e5e2d5556efc3281038a70f93` | same | **yes** |
| `PLAYER10.QM` | `41c6a5273e483b98a140b32ff18baa10ac0cd00abc184000a4216bac6658ec5c` | `e318b018424b96dbd4fc317e09ba7ed08d7124a2071bd8682f15d071f0653d9b` | no (3 bytes) |
| `SHIP.HST` | `4af8bd381f385036aae0e2609dd35154f6a94bb7fa6e74731da23076d61f6768` | `6191a14db7e8c9fb13afad63b7fcdf461045151f9af16f254db600d579a46248` | no (25 bytes) |
| `PDATA.HST` | `e62ef886c19ffc30aaf83c6e1d57e37a0531bc0929327732f6faec5b32b14f7f` | `4e4f279082bdda78d3fd89200bb513f854fbb7a50599385ec3b949fefeb5bcec` | no (3 bytes) |
| `Q.LOG` | `5e2b569727f49301c3540f447ae2d7df8d20478ec9460e1185ffa011fa28529b` | `7d08302c3bacfa9171d784048a82261c23144282fd85e6728c332007997187cf` | only memory/elapsed |

77 other files in the game directory are byte-identical. Text output (DOSBox
`DOSOUT.TXT` vs the Unicorn `OUTPUT:` stream) is identical except
`Running with 513392 bytes of free memory` vs `454544` and
`Elapsed time: 1 minute 23 seconds` vs `0 seconds`.

### Exact residual differences

- `PLAYER10.QM` (1-based `cmp -l` positions 30380, 31380, 44380):
  `0x63->0x69`, `0x71->0x74`, `0x38->0x7b`.
- `PDATA.HST`: planet record 194, friendly code `168` (DOSBox) vs `ATT`
  (Unicorn); all other planets equal.
- `SHIP.HST`: friendly codes of ships 9, 20, 38, 104, 168, 223, 229, 241,
  365, 486 differ (e.g. `117` vs `155`, `116` vs `154`, `HYP` vs `155`,
  `117` vs `HYP`); ship 187 also has `xWay 3->9`, `yWay 2->5`,
  `eleN 122->130`.
- `MESS.OLD`/`MESSPNT.OLD`: DOSBox renames the lowercase MH-001 files;
  Unicorn (case-sensitive VFS) leaves `mess.old`/`messpnt.old` and cannot
  open the upper-case name. Renaming them to upper case makes this behaviour
  match DOSBox but does **not** change HOST/QM hashes.
- `Q.LOG`: only the free-memory line and the elapsed-time line.

### What was ruled out

- Free memory: forcing Unicorn's top of memory so Q prints exactly 513392
  bytes changed nothing (same HOST/QM hashes).
- Uninitialised memory: filling all Unicorn RAM with `0xAA` before load
  changed nothing.
- Environment/case/stdio: uppercase MESS files, stdout redirected to a file,
  `PATH`/`COMSPEC` variations in DOSBox - no HOST/QM change.
- Clock hundredths: 100 Unicorn runs with `01:02:03.00..99` never reproduced
  DOSBox's `PDATA.HST` or `SHIP.HST`; only `PLAYER10.QM` matched at `.10`
  and `.44` (QM alone is not a sufficient oracle).

### Oracle variance

The same fixed-clock run under DOSBox-X 2024.03.01 (`dbxx1`) gives
`PDATA.HST = 4e4f2790...` (**the Unicorn value**), but
`SHIP.HST = eb7d9533...`, `PLAYER10.QM = 139f0462...`,
`Q10.LOG = 7d98c380...` (all different from both DOSBox 0.74 and Unicorn).
So the three conforming emulators disagree on exactly the fields that remain
different; byte-exact parity against "the" oracle is not well defined.
`BDATA.HST` is identical in all three.

## Changed files / tests

- `bots/tools/dos_re/run_q_trace.py`: `--dos-time`, DOS-style environment
  block with program-path tail (registration), docstring.
- `bots/tools/dos_re/dos_support.py` (new): time parsing + CX/DX, environment
  block builder.
- `bots/tools/dos_re/test_dos_support.py` (new): 10 tests.

`PYTHONPATH=/home/max/tools/dos_re/pydeps python3 -m unittest discover -s bots/tools/dos_re -p 'test_*.py' -v`
-> 32 tests, OK. `ruff check` on the three files -> clean.

## Risks / next steps

- HOST/QM parity is limited by emulator-environment differences, not by the
  clock or registration; use one chosen oracle (DOSBox-X is the closer match
  for `PDATA`) and compare structurally (`.QM` pages, ship/planet fields)
  rather than by whole-file hash.
- Case-insensitive DOS file lookup is still missing in the VFS; it only
  affects the MESS archive handling in this run.
- The DOSBox clock shim lives only in `/tmp`; it is a run-time instrument,
  not part of the repo.

## Roadmap

| Этап/пункт | Статус | Time | Комментарий/зависимости |
|---|---|---|---|
| Q.REG: найти причину (ParamStr(0)) | Done | — | Субагент _*SubQ*_; env-tail после строк окружения |
| run_q_trace: `--dos-time` + default 12:00:00 | Done | — | Субагент _*SubQ*_ |
| Тесты `dos_support` + ruff | Done | — | 32 теста OK, ruff чистый |
| Контролируемое время DOSBox (LD_PRELOAD) | Done | — | `timeshim.so`, `TZ=UTC0`, epoch 820458123 |
| Clock-aligned parity race A | Done | — | BDATA/Q10.LOG совпадают; QM/PDATA/SHIP — остаточные диффы |
| Разбор остаточных диффов | Done | — | memory/case/seed/uninit/stdio исключены; DOSBox-X расходится иначе |
| Отчёт THEQ-PARITY.md | Done | — | этот файл |
| Native Python port | План | — | другие субагенты |
