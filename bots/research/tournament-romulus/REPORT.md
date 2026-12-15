# Romulus как турнирный противник

Дата: 2026-12-11. Проект: `/home/max/Coding/VPA/test_host`.
Окружение: Linux, DOSBox 0.74-3 (`/usr/bin/dosbox`), PHost 4.1h for Linux.

## Цель

Научиться запускать старый DOS-бот Romulus без ручного ввода (headless),
получить от него TRN и убедиться, что PHost принимает этот TRN.

## Итог коротко

- Romulus запускается в DOSBox полностью автоматически.
- Сгенерировано **11 TRN** (по одному на каждый `playerN.rst` из `games/G1`),
  а в режиме одного слота - **1 TRN**.
- **PHost принял TRN и продвинул ход: `nextturn.hst` 4 -> 5** (и для одного
  `player1.trn`, и для всех 11 TRN сразу).
- Воспроизводимый запуск: `bots/tournament/run_romulus.sh` (см. ниже).

## Песочница

`/tmp/opencode/tournament-romulus`:

- `ROMULUS.EXE` из `bots/romulus/bin/romulus.zip`;
- `player1..11.rst` и `xyplan.dat` из `games/G1`;
- `BEAMSPEC.DAT`, `ENGSPEC.DAT`, `TORPSPEC.DAT`, `HULLSPEC.DAT`,
  `TRUEHULL.DAT` из `assets/specs`;
- `FIZZ.BIN` из `clients/PL1_G1`.

`games/`, `clients/` и `/home/max/DOS_F` не изменялись: игра для проверки
PHost копировалась в песочницу.

## Как запускали

Сырая команда (то, что делает скрипт):

```bash
cd /tmp/opencode/tournament-romulus
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy dosbox -noautoexec \
  -c "mount c /tmp/opencode/tournament-romulus" \
  -c "c:" \
  -c "ROMULUS.EXE > ROMULUS.LOG" \
  -c "exit"
```

Через скрипт:

```bash
# все слоты G1 + проверка PHost
bots/tournament/run_romulus.sh -c

# один слот (4) с сохранением состояния между ходами
bots/tournament/run_romulus.sh -g games/G1 -p 4 -s /tmp/opencode/rom4 -k
```

Romulus не имеет параметров командной строки: он обрабатывает все
`playerN.rst` в текущем каталоге и пишет `playerN.trn` и `shipN.rom`.

## Что получили

Лог Romulus (`romulus.log`) для `player1.rst`:

```
Reading result file player1.rst
4 Ships loading...
3 Planets loading...
1 Bases loading...
10 Messages in inbox
...
Making turn file
Commands 27
saving ship state...
```

Результат прогона по всем слотам:

```
player1.trn ... player11.trn   (11 файлов)
```

`player1.rst` (24237 байт) и `player4.rst` (23030 байт) - содержательные
результаты; остальные `playerN.rst` по 9532 байта (пустые ходы). Romulus
использует `randomize`, поэтому размеры и содержимое TRN немного меняются
от прогона к прогону; состояние хранится в `shipN.rom`.

## Проверка PHost

Копия `games/G1` -> `/tmp/opencode/tournament-romulus/phost-check`,
сгенерированные TRN переименованы в нижний регистр, запуск:

```bash
cd /tmp/opencode/tournament-romulus/phost-check
./phost -k -Q . .
```

Результаты:

- только `player1.trn` от Romulus: PHost rc=0, `nextturn.hst` 4 -> 5;
- все 11 TRN: PHost rc=0, `nextturn.hst` 4 -> 5, `host.log` заканчивается
  `Generating result file for Player 11...` / `Generating utility data files...`;
- режим `-p 4`: PHost rc=0, `nextturn.hst` 4 -> 5.

То есть формат TRN (включая timestamp, скопированный из RST, и подпись из
`FIZZ.BIN`) совместим с PHost.

## Воспроизводимый запуск

- `bots/tournament/run_romulus.sh` - лаунчер (опции `-g`, `-p`, `-s`, `-k`, `-c`, `-h`).
- `bots/tournament/README.md` - краткая инструкция.

Скрипт сам создаёт песочницу, распаковывает EXE, копирует данные, запускает
DOSBox, приводит имена файлов к нижнему регистру и по флагу `-c` прогоняет
PHost на копии игры.

## Проблемы и ограничения

1. **Регистр имён.** DOSBox пишет 8.3-имена в верхнем регистре
   (`PLAYER1.TRN`, `SHIP1.ROM`). Linux-версия PHost ищет `playerN.trn`,
   поэтому имена нужно приводить к нижнему регистру (скрипт делает это).
2. **Код возврата DOSBox всегда 0**, даже если Romulus сделал `halt`.
   Успех надо проверять по наличию TRN и по `romulus.log`, а не по rc.
3. **Путь песочницы без пробелов** - ограничение команды `mount` в DOSBox.
4. **Headless.** Достаточно `SDL_VIDEODRIVER=dummy` (DOSBox 0.74 использует
   SDL 1.2); `SDL_AUDIODRIVER=dummy` убирает звук. Ключ `-noconsole` -
   Windows-only, на Linux не нужен. Предупреждение ALSA MIDI безвредно.
5. **Недетерминированность.** `randomize` в Romulus даёт разные TRN при
   одинаковых входных данных; для сравнения прогонов нужно учитывать это
   или фиксировать состояние `shipN.rom`.
6. **Состояние между ходами.** `shipN.rom` должен сохраняться (флаг `-k`),
   иначе бот каждый ход начинает "с нуля".
7. **Romulus обрабатывает все найденные RST сразу.** Для турнира либо
   оставляйте в песочнице только RST нужного слота (`-p N`), либо принимайте
   TRN для всех слотов.
8. **Shareware-ограничения** встроены в сам Romulus (см. его README).
9. **FIZZ.BIN обязателен**: без него Romulus не может подписать TRN и
   завершается с ошибкой. Подходит shareware-версия из `clients/PL1_G1`.
10. **Скорость**: один прогон ~30 с, почти всё время - старт/работа DOSBox.
