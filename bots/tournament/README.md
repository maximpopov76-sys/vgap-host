# Tournament bots

## Romulus (native Linux port)

`romulus-native/run_romulus_native.sh` runs the Romulus player as a native
Linux x86_64 binary (Free Pascal port, 10+ times faster than the old DOSBox
run). It prepares a clean sandbox with the RST files, VGA Planets data files
and `FIZZ.BIN`.

```bash
# Smoke test on games/G1: all 11 slots, then validate the TRNs with PHost
bots/tournament/romulus-native/run_romulus_native.sh -c

# Tournament turn: Romulus plays slot 4 and keeps its ship state between turns
bots/tournament/romulus-native/run_romulus_native.sh -g games/G1 -p 4 \
    -s /tmp/opencode/rom4 -k
```

Options:

| Option | Meaning |
| ------ | ------- |
| `-g DIR` | game directory with `playerN.rst` and `xyplan.dat` (default `games/G1`) |
| `-p N`   | run only player `N` (1..11); `all` (default) runs every `playerN.rst` |
| `-s DIR` | sandbox directory (default `/tmp/opencode/tournament-romulus-native`) |
| `-k`     | keep the sandbox so `shipN.rom` state survives between turns |
| `-c`     | copy the game and validate the generated TRNs with PHost |

Output: `playerN.trn` files in the sandbox plus `shipN.rom` state files and
`romulus.log`.

Requirements: the native binary (`romulus-native/build/romulus`, built by
`romulus-native/build.sh`) and the repository data under `assets/specs`.
Nothing is written into `games/` or `clients/`.

The arena (`bots/arena/run_match.py`) uses this launcher by default. The old
DOS/DOSBox Romulus launcher and binary were removed from disk.

See `bots/research/tournament-romulus/REPORT.md` for the original DOS
investigation and `bots/tournament/romulus-native/README.md` for the port.
