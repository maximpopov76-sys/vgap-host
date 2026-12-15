# Romulus native (Linux)

Native Free Pascal port of the Romulus VGA Planets 3 player. See
`bots/research/romulus-native/REPORT.md` for the full investigation.

```bash
./build.sh                              # compile (installs local FPC if needed)
./run_romulus_native.sh -c              # play all G1 slots + PHost check
./run_romulus_native.sh -g games/G1 -p 4 -s /tmp/opencode/rom4 -k
```

* `src/` - ported sources (copy of `bots/romulus/src`)
* `setup-fpc.sh` - install Free Pascal locally without root
* `build.sh` - compile to `build/romulus`
* `run_romulus_native.sh` - headless launcher, same options as the DOSBox
  launcher (`-g -p -s -k -c -h`)
