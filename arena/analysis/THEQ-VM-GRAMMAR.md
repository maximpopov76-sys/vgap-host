# THE Q 1.52: QPLAYER.Q VM grammar and native interpreter

Status: complete grammar model, validated end to end against the original
`QPLAYER.Q` and a full-turn execution trace of the original `Q.EXE`.
Companion documents: [`DOS-RE-THEQ.md`](DOS-RE-THEQ.md) (phases 1-19) and
[`THEQ-DECISION-LOGIC.md`](THEQ-DECISION-LOGIC.md) (rules).

All scratch data for this analysis lives in `/tmp/opencode/theq_vm` and is not
committed. The original `Q.EXE` and `QPLAYER.Q` were only read.

## Summary

- `QPLAYER.Q` is a 0x21-byte header followed by a stream of typed records.
- Two cooperating interpreters in Q.EXE 1.52:
  - statement interpreter `0x1000:0x4461` (record dispatch, control flow,
    frames, variable helpers);
  - postfix expression VM `0x1000:0x3b59` plus record executor
    `0x1000:0x3943` for the command byte after an expression.
- Control flow is explicit: `0x03 <i32>` is a relative jump
  (`target = position after the i32 + i32`), `0x07/0x09 <expr> 00 03 <i32>`
  is `if`: when the expression is true the jump record is skipped, otherwise
  it is executed.
- `0x0e 0x00 <u32>` calls a script function whose id is the *absolute module
  offset* of the function body.
- The whole 87,663-byte module decodes without desync: 6,671 instructions,
  82 functions, 100% of the body covered.

## Evidence base

| item | value |
|---|---|
| Q.EXE 1.52 payload | `/tmp/opencode/theq_work/unpack/q_payload_64k.bin`, 64 KiB |
| payload sha256 | `217c7916835d0c88966d1413fc5ecdeaf076bf0f13b5359d72aab189c8118155` |
| QPLAYER.Q | 87,663 bytes (`0x1566f`), read-only |
| runtime | Unicorn x86-16 DOS VFS (`run_q_trace.py`), race A, HOST game PHost 2.5 / MH-001 turn 20 |
| run result | `STOP: exit-0`, full turn, `Q Finished.`, HOST data saved |
| trace | 1,287,517 token dispatches, 718,355 structural events (records, commands, jumps, calls) |
| validation | every unique dispatched token position is decoded; every executed command site matches |

The trace was produced by an instrumented copy of the runner in
`/tmp/opencode/theq_vm/run_trace_inst.py` (the repository copy was not
modified).

## Module container

| offset | size | meaning | evidence |
|---|---:|---|---|
| `0x00` | 4 | magic `QSCR` | bad magic -> `This is not a valid Q-module [4]` |
| `0x04` | 5 | version `19 72 9e d5 ec` | changing byte `0x04` -> `Incompatible Q-module version [5]`; bytes `0x05..0x08` are not checked |
| `0x09` | 1 | title length (11) | |
| `0x0a` | 11 | title `THE Q V1.52` | printed as `Script title: ...` |
| `0x15` | 11 | reserved, all `01` | unknown |
| `0x20` | 1 | MEMO page count (50) | `0xff` -> `Illegal number of MEMO pages: 255` |
| `0x21` | ... | record stream | entry point of the main block |

The native loader validates magic, the first version byte, the title length and
the MEMO count (0 and 255 are rejected; 255 is the observed Q.EXE rejection).

## Interpreter state (DGROUP segment)

| address | state |
|---|---|
| `0x250` | 40 far pointers: builtin table (`lcall [di+0x250]`) |
| `0x314` | `cmd*4`: minimum entity index (1 for kinds 5..c) |
| `0x316` | `cmd*4`: maximum entity index (500/105/9/10) |
| `0x355` | byte size table for entity sub-operands: `0:0, 1:special, 2:2, 3:4, 4:0` |
| `0x6b4..0x6c2` | module stream window: buffer pointer, base offset (32-bit), current offset |
| `0x6e0/0x6e2` | current 32-bit value |
| `0x6e1` | string payload of the current value |
| `0x760` | second string buffer (left operand) |
| `0x7e0` | current value type (token id; `1` string, `3` integer, `0` empty) |
| `0x7e1/0x7e3` | MEMO far pointer for the current access |
| `0x861` | variable table, 32-bit slots |
| `0x1803` | value stack (VStack), 32-bit entries |
| `0x1805` | frame base |
| `0x1997` | VStack pointer (byte) |
| `0x1998` | line/number state used by error messages and record `0x20` |
| `0x82` | far pointer to MEMO storage (50 x 1000 bytes) |

The VStack pointer is a byte, so the stack is limited to 255 entries.

## Statement stream grammar

A block is a sequence of records:

```
block       := record*
record      := 0x00                                       ; end of stream
             | 0x02 expr (expr)* 0x00                     ; message
             | 0x03 i32                                  ; goto
             | 0x04 | 0x0a | 0x0b | 0x0c | 0x0d | 0x0e  ; push frame
             | 0x05 u16                                 ; pop N frames
             | 0x06 expr 0x00 cmd [cmd-payload]          ; value command
             | (0x07|0x09) expr 0x00 0x03 i32            ; conditional
             | 0x0f u16                                 ; inc var
             | 0x10 u16 | 0x11 u16 | 0x12 u16            ; scan next entity
             | 0x13 u16                                 ; dec var
             | 0x16 u8                                  ; bind arguments
             | 0x18 expr 0x00                           ; discard expression
             | 0x19 expr 0x00                           ; return from block
             | 0x1f u8 bytes                            ; string definition
             | 0x20 u16                                 ; number definition
expr        := postfix-token* 0x00
```

Record semantics (Q.EXE `0x4461`):

| record | meaning | implementation detail |
|---:|---|---|
| `0x00` | end of block | sets EOF flag, returns |
| `0x02` | message | evaluate expressions until an expression is empty (starts with `0x00`); concatenate their text forms and print |
| `0x03` | goto | `target = after_i32 + i32` |
| `0x04,0x0a..0x0e` | push frame | `base += 1`, zero the slot, error `Variable space exhausted` above 1000 |
| `0x05` | pop frames | `base -= u16` |
| `0x06` | value command | evaluate expression, read command byte, execute (below) |
| `0x07,0x09` | conditional | evaluate expression; nonzero -> consume the next 5 bytes (a jump record); zero -> execute them as record `0x03` |
| `0x0f` | inc var | resolve `u16`, 32-bit increment |
| `0x10` | next base | scan base records for the next non-empty slot |
| `0x11` | next ship | same for ships |
| `0x12` | next mine | same for mines |
| `0x13` | dec var | resolve `u16`, 32-bit decrement |
| `0x16` | bind args | `n = u8`; pop `n` values from VStack into slots `base+1..base+n`; `base += n` |
| `0x18` | discard | evaluate expression and drop it |
| `0x19` | return | evaluate expression, seek back to the block entry position, leave the block |
| `0x1f` | string definition | read length and bytes into the `0x1d0` buffer |
| `0x20` | number definition | read `u16` into `0x1998` |

Record types `0x01, 0x08, 0x14, 0x15, 0x17, 0x1a..0x1e, 0x21` are not handled by
the interpreter and do not occur in QPLAYER.Q.

## Expression VM

Postfix token stream terminated by `0x00`. Values are 32-bit integers or
Pascal strings. The original keeps strings in the `0x6e0`/`0x760` buffers and
uses the VStack for saved values; the native VM represents both as values and
uses one explicit stack (equivalent for well-formed expressions, which end with
exactly one result).

| token | name | operand | semantics |
|---:|---|---|---|
| `0x00` | end | - | end of expression; checks the stack depth |
| `0x01` | str | `u8 len`, bytes | push string literal |
| `0x02` | int16 | `i16` | push sign-extended 16-bit |
| `0x03` | int32 | `i32` | push 32-bit |
| `0x04` | load | `u16 index` | push `var[resolve(index)]` |
| `0x05..0x0c` | entity | entity operands | read from HOST entity array |
| `0x0d` | memo | `expr expr` | push sign-extended `memo[page][item]` |
| `0x0e` | ext | `u8 id` | call builtin; id 0 additionally reads `u32 function offset` and calls it |
| `0x0f` | add | - | 32-bit add; string concatenation when either side is a string |
| `0x10` | sub | - | 32-bit subtract |
| `0x11` | mul | - | 32-bit multiply |
| `0x12` | div | - | 32-bit division, truncating toward zero |
| `0x13` | div_round | - | division rounded to nearest, half away from zero (8087 emulation) |
| `0x14` | eq | - | equality (strings: common prefix, see below) |
| `0x15` | ne | - | inequality |
| `0x16` | lt | - | less than |
| `0x17` | gt | - | greater than |
| `0x18` | le | - | less or equal |
| `0x19` | ge | - | greater or equal |
| `0x1a` | and | - | logical and (result 0/1) |
| `0x1b` | or | - | logical or (result 0/1) |

Notes:

- Integer arithmetic wraps at 32 bits (the original uses 16-bit word pairs).
- Comparisons use signed 32-bit ordering (high word signed, low word unsigned).
- `0x13` was measured over 657 runtime operand pairs: `round(left/right)`,
  half away from zero. It is implemented by the Borland 8087 emulator.
- String `eq`/`ne` compare only the common prefix of the shorter string
  (helper `0x3ab6`); relational operators compare string lengths. String
  `add` concatenates. These are quirks of the original code, reproduced
  faithfully.

## Entity operands (tokens 5..c and commands 5..c)

```
entity-operands := u16 index
                   [ index == 0xffff : expr 0x00 ]
                   [ index == 0x0000 : u16 variable ]
                   u8 field
                   u8 sub
                   [ sub == 0xff : expr 0x00 u8 sub2 ]
                   [ sub == 1 : u8 length ]
```

- `index == 0xffff`: the index is the value of a nested expression.
- `index == 0`: indirect; the index is the low word of `var[resolve(variable)]`.
- otherwise a literal 1-based index.
- `sub == 0xff`: `field = (field + nested expr) & 0xff`, then a new `sub` byte
  is read.
- `sub == 1`: string access with an explicit length byte; other subs use the
  size table (`2` = word, `3` = dword, `0`/`4` = no data).

Entity kinds and limits:

| kind | entity | records | record size |
|---:|---|---:|---:|
| 5 | planet (PDATA) | 500 | 85 |
| 6 | base (BDATA) | 500 | 156 |
| 7 | ship (SHIP) | 500 | 107 |
| 8 | mine (MINES) | 500 | 12 |
| 9 | hullspec | 105 | 60 |
| 10 | engspec | 9 | 66 |
| 11 | beamspec | 10 | 36 |
| 12 | torpspec | 10 | 38 |

The address is `(index-1)*record_size + field` into the corresponding HOST
array. Bases above 250 use the second base array (`DGROUP:0x5a` for 1..250 and
`0x5e` for 251..500).

## Record-6 value commands

After the expression terminator:

| cmd | payload | meaning |
|---:|---|---|
| `0x04` | `u16 var` | `var[resolve(var)] := value` (32-bit) |
| `0x0d` | `expr page 0x00 expr item 0x00` | `memo[page][item] := value` (low word), sets the changed flag |
| `0x05..0x0c` | entity operands | write the value into a HOST entity field |
| `0x03` | entity operands | operand shape like an entity write, but `0x362f` sets no destination pointer; never occurs in QPLAYER.Q |

For an entity write, the value is converted to a string of `length` bytes
(`length` from the operand for `sub == 1`, otherwise from the size table) and
copied into the HOST record. The native core passes the raw value to the HOST
accessor.

## Functions, frames and variables

- Variable table: `DGROUP:0x861 + slot*4`, slot up to 1000.
- Frame base: `DGROUP:0x1805`.
- Resolution (`0x3296`): the index is a **signed 16-bit word**; if negative,
  `slot = index + base + 1`; the resolved slot must satisfy `0 < slot <= base`
  (slot 0 is rejected by the original too).
- Record `0x04` (and its `0x0a..0x0e` aliases) pushes one zeroed slot; record
  `0x05` pops N slots; record `0x16` binds N stack arguments into
  `base+1..base+n` and raises the base by N.
- Arguments therefore become locals `-1..-n` (last argument is `-1`).
- `ext 0x00` (`call_func`, Q.EXE `0x0fa5`): reads a `u32` function id from the
  module stream, `-1` raises `Missing function`; saves the stream position and
  the frame base; seeks to the id (absolute module offset); executes a nested
  statement block; restores the position and frame base; pushes the return
  value onto the caller's VStack.

There is no function table: the function id is the body offset.

## MEMO model

- Storage: `DGROUP:0x82`, `[0x354]` pages of 1000 bytes; each page is 500
  16-bit words.
- Address: `page*1000 + (item-1)*2`.
- Bounds (validators `0x333c`, `0x33cc`): `0 <= page < page_count`,
  `1 <= item <= 500`.
- Reads sign-extend the word to 32 bits; writes keep the low 16 bits.
- `.QM` file: `QMEM\0` followed by the pages (50 pages -> 50,005 bytes).

`theq_native.Memo` implements read/write bounds, `.QM` export/import, and the
`Memo(50)` default matching the module header.

## Control-flow idioms

Given `target = after_u32 + i32`:

- `if`: `07 cond 00 03 <i32>` - true: skip the jump and fall through; false:
  jump to `target`.
- `if/else`: `if cond goto else; then; goto end; else: ...; end:`.
- `while`: `loop: if !cond goto exit; body; goto loop; exit:` - the backward
  edge is an ordinary `03` record.
- Functions: a body is a block that ends with `19 expr 00` (return) or `00`
  (end of stream). Dead `03` records after a return are still present in the
  stream and are decoded as unreachable instructions.

Records `0x07` and `0x09` have identical runtime behaviour. In QPLAYER.Q both
are only used with forward targets (1271 of `0x07`, 242 of `0x09`).

## Builtins

`0x0e <id>` dispatches through 40 far pointers at `DGROUP:0x250`. The native
core exposes a `BuiltinProvider` protocol (`call_builtin(id, runtime)`); the
default `StubBuiltins` raises `UnsupportedBuiltinError` with the id and known
name. HOST arrays are likewise pluggable through `HostAccess`
(`read_entity`, `write_entity`, `next_entity`); the default `NullHost` raises
`HostAccessError` with the full access description.

Names recovered so far (21 of 40; semantics are outside the grammar core):

`00 call_func`, `01 race_id`, `02 turn_number`, `03 obj_x`, `04 obj_y`,
`07 max32`, `08 abs32`, `09 random_range`, `0c shortstr4`, `10/11/21 message
string fragments`, `12 distance_x10`, `1b mission_group`, `1c memo_read`,
`1e stream_pos`, `1f timer_ticks`, `20 flag_dd`, `22 global_1ce`,
`23 global_1cf`, `24 race_relation`.

## Full-module decode

Reference module `QPLAYER.Q` 1.52:

| item | value |
|---|---|
| instructions | 6,671 |
| functions (`ext 0x00` targets) | 82 |
| bytes covered | 87,630 / 87,630 of the body |
| main entry | `0x21`, main block ends at the `0x00` record at `0xB6CE` |
| function region | `0xB6D4 .. 0x1566F` |
| records | `00`x5, `02`x52, `03`x822, `04`x651, `05`x325, `06`x2410, `07`x1271, `09`x242, `0a`x38, `0b`x30, `0c`x8, `0d`x55, `0e`x2, `0f`x68, `10`x8, `11`x55, `12`x2, `13`x38, `16`x82, `18`x285, `19`x222 |
| commands | `0x04` x1354, `0x05` x108, `0x06` x69, `0x07` x202, `0x0d` x677 |
| entity reads | planet 485, base 119, ship 1008, mine 31, hull 64, engine 14, beam 10, torp 12 |
| entity writes | planet 108, base 69, ship 202 |
| MEMO writes | 677 |

Function listing (entry offset, end of reachable code, decoded instructions):

```
0x001924 0x001a0f   17      0x00b6d4 0x00c815  317
0x00273e 0x002780    9      0x00c81a 0x00ca45   57
0x002785 0x002806    9      0x00ca4a 0x00d025  117
0x002810 0x0028b5   10      0x00d02f 0x00d2a2   67
0x0028bf 0x002996   17      0x00d2a7 0x00d5c9   91
0x0029a0 0x0029eb    6      0x00d5ce 0x00d6c7   25
0x0029f0 0x002ae7   22      0x00d6cc 0x00d808   26
0x002af4 0x002b67    9      0x00d80d 0x00d9ce   32
0x003103 0x0033f3   63      0x00d9d3 0x00db75   33
0x0035b9 0x0037ea   38      0x00db7a 0x00dc2a   23
0x004119 0x00431c   43      0x00dc2f 0x00ddd2   38
0x007949 0x007b00   28      0x00ddd7 0x00e166   61
0x009c66 0x009c7f    3      0x00e16b 0x00e1ba    2
0x00a03f 0x00a18f   18      0x00e1c4 0x00e1ff    4
0x00a194 0x00a251   10      0x00e204 0x00e296   15
                            0x00e29b 0x00e3dd   32
                            0x00e3e2 0x00e42d    7
                            0x00e432 0x00e549   22
                            0x00e54e 0x00e9a0   65
                            0x00e9a5 0x00ea3c   12
                            0x00ea41 0x00eba8   33
                            0x00ebad 0x00ec1e    6
                            0x00ec28 0x00eda2   19
                            0x00eda7 0x00f351  127
                            0x00f356 0x00f638   61
                            0x00f63d 0x00f6e8   16
                            0x00f6f2 0x00ff60  140
                            0x00ff6a 0x0106f3  117
                            0x0106f8 0x0109b0   49
                            0x0109b5 0x010c70   52
                            0x010c75 0x010e96   46
                            0x010e9b 0x010f22   12
                            0x010f27 0x010fea   19
                            0x010fef 0x0116fa  118
                            0x0116ff 0x011a8e   71
                            0x011a93 0x011b70   20
                            0x011b7a 0x011bff   12
                            0x011c04 0x011f6c   68
                            0x011f71 0x0122c3   63
                            0x0122c8 0x012529   37
                            0x01252e 0x01268c   22
                            0x012696 0x012788   16
                            0x012792 0x0127ae    4
                            0x0127b3 0x0127f2    8
                            0x0127fc 0x012908   15
                            0x01290d 0x0129d0   14
                            0x0129da 0x012aa1   18
                            0x012aab 0x012cdd   26
                            0x012ce2 0x012e1d   17
                            0x012e22 0x012f89   24
                            0x012f8e 0x0133ac   62
                            0x0133b6 0x013858   73
                            0x01385d 0x013e4c  102
                            0x013e51 0x013f1a   17
                            0x013f1f 0x014162   32
                            0x014167 0x014442   41
                            0x014447 0x014a67  128
                            0x014a6c 0x014b88   30
                            0x014b8d 0x014bd4    5
                            0x014bd9 0x014ca7   18
                            0x014cac 0x014d70   18
                            0x014d75 0x014e43   18
                            0x014e48 0x014ec4   11
                            0x014ece 0x015180   38
                            0x015185 0x0152e9   26
                            0x0152f3 0x0153ee   19
                            0x0153f8 0x01566f   39
```

Notable function anchors (phase association from the runtime message context):

| entry | evidence |
|---|---|
| `0x1924` | called 339 times inside `Q Planetary Firepower Check...` |
| `0x9c66` | called 329 times inside `Q Ship Movement...` |
| `0xb6d4` | first function, called from `Q Initializing Ship Data...` |
| `0xca4a` | `Q initializing databases...`, warp/threat weighting area |
| `0xe1c4` | most frequently called helper (2045 calls), shared by many phases |
| `0x11c04` | mineral planning block (executed for race 1) |

## Validation against the original interpreter

Full turn, race A, original Q.EXE:

| check | result |
|---|---|
| module parse | 0 errors, 100% of the body decoded |
| unique token dispatch positions from the trace | 12,271; 0 not decoded by the parser |
| record reads in the trace | 271,892; every mismatch is a jump record embedded in an `if` (49,087 events, all at `if.end - 5`) |
| command reads | 47,352; 0 mismatches against the decoded command sites |
| unique jump targets | 747; all decoded (one targets end-of-module) |
| unique function call ids | 64; all are decoded function entries |
| conditional skip behaviour | 98,873 `if` events; in every case the 5-byte jump is skipped exactly when the condition is true |
| opcode `0x13` | 657 operand pairs; round-to-nearest division matches all |

The race parameter table is decoded as a chain of conditionals, e.g. at
`0x77`:

```
0x77  07  0e 01 02 01 00 14 00 03 ae 00 00 00
      if race_id == 1 then fallthrough else goto 0x132
0x84  06  02 58 02 00 04 01 00      var1 := 600
0x8c  06  02 fa 00 00 04 02 00      var2 := 250
...
```

The same chain covers races 1..11 and ends at the epilogue record at `0x6CD`.
Race 1 values are `600, 250, 1000, 4000, 2000, 3000` for `var1..var6`.

## Native implementation

Package: `bots/tournament/theq_native/`

- `qplayer.py`
  - `QPlayerModule.load(path)` / `from_bytes(data)`: header validation and
    program parsing.
  - `Program`: `instructions` (offset -> `Instruction`), `function_entries`,
    `successors`, `call_targets`, `reachable`, `function_ranges`, `report`.
  - `ModuleParser`: full control-flow parser (follows both branches and every
    `call_func` target, classifies dead code too).
  - `Runtime`: 32-bit wrap, signed 16-bit variable resolution, frame push/pop,
    argument binding, VStack limit 255, MEMO, entity access, builtin dispatch,
    message sink, step and call-depth limits.
  - Extension points: `HostAccess` (`NullHost` default), `BuiltinProvider`
    (`StubBuiltins` default), `Memo`.
  - `Memo`: 50 x 500 words, bounds, `.QM` import/export.
- `test_qplayer.py`: 53 unittest tests; synthetic bytecode plus full-module
  checks that skip when the original QPLAYER.Q is unavailable.
- CLI dry parse:

```bash
python3 -m bots.tournament.theq_native.qplayer /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q --report
python3 -m bots.tournament.theq_native.qplayer /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q --summary
python3 -m bots.tournament.theq_native.qplayer /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q --listing 0x78:20
```

Dry-parse output for the reference module:

```
parse: ok
entry 0x21, instructions 6671, functions 82
bytes covered 87630/87630 (100.00%), max end 0x1566f
```

## Remaining uncertainty

1. Builtin semantics: 21 of 40 have names, most are not implemented. The VM
   core deliberately delegates them (`BuiltinProvider`).
2. Record command `0x03`: the operand shape is known but the destination
   pointer is never set by `0x362f`; it does not occur in QPLAYER.Q and the
   native interpreter raises for it (`AuxStore`).
3. The exact 8087 instruction sequence behind opcode `0x13` is not decoded;
   its observable result (rounded division) is measured over all runtime uses.
4. The original string handling uses two fixed buffers instead of stack values;
   the native VM models values uniformly. Edge cases (string stored to a
   variable) are rejected with a precise error rather than guessed.
5. MEMO page layouts and the meaning of `var1..var11` are strategy-level
   questions, outside the grammar (see THEQ-DECISION-LOGIC.md).
6. Record `0x1f`/`0x20` never execute in the reference run; the native VM keeps
   their effects (`last_string`, `last_number`) but their higher-level purpose
   is not established.
7. The difference between conditional records `0x07` and `0x09` is not
   observable in the interpreter; both execute the same handler.

## Roadmap

Current position: grammar/VM core complete; builtin semantics and strategy
decoding remain.

| item | status | Time | comment |
|---|---|---|---|
| Statement/expression grammar from Q.EXE | Done | - | records `0x4461`, tokens `0x3b59`, commands `0x3943` |
| Full-module parse (no desync) | Done | - | 87,630/87,630 body bytes, 82 functions |
| Native interpreter core | Done | - | `theq_native/qplayer.py` |
| Trace validation against Q.EXE | Done | - | tokens, records, commands, jumps, calls |
| Tests + ruff | Done | - | 53 tests, ruff clean |
| Builtin semantics (40 handlers) | В работе | - | 21/40 named, delegated via `BuiltinProvider` |
| Strategy rules / MEMO page meanings | План | - | see THEQ-DECISION-LOGIC.md |
