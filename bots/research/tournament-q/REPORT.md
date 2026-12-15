# The Q как противник в турнире

Дата: 2026-12-11. Песочница: `/tmp/opencode/tournament-q`.
Исходники: `/home/max/DOS_F/BOTS/Q/Q`, тестовая игра `games/G1` (только чтение).
Готовый запуск: `bots/tournament/run_q.sh` + `bots/tournament/dosbox-q.conf`.

## Краткий итог

- The Q — **host-side AUXHOST-программа** (как CPlayer), а не player-side клиент.
  Она **не генерирует TRN**: правит `*.HST` на месте и хранит свою память в
  `PLAYERn.QM`.
- The Q успешно запущен для расы 2 (Lizard Alliance) в DOSBox 0.74-3.
- PHost 4.1h принял его через `AUXHOST1.INI`: ход 4 → 5, `host.log` содержит
  `Running: .../run_q.sh --auxhost-run -r 2`, `Q.LOG` — `Turn number: 5`,
  `Q is playing for The Lizard Alliance`, создан `PLAYER2.QM`.
- PHost также принимает обычный TRN: `player1.trn` обработан
  (`Processing 18 commands for player 1`, ход 4 → 5). Это отдельная проверка,
  не связанная с The Q.
- Получить TRN именно от The Q нельзя по его конструкции. Если турнирному
  пайплайну нужен TRN от бота-игрока, для этого нужен другой бот (например,
  SpaceLord), а The Q должен запускаться хостом.

## 1. Песочница

```bash
mkdir -p /tmp/opencode/tournament-q
cd /tmp/opencode/tournament-q
cp -a /home/max/Coding/VPA/test_host/games/G1 game
cp -a /home/max/DOS_F/BOTS/Q/Q/* q/
cp -a q/* game/          # как это делает инсталлятор The Q
chmod -R u+w game q
```

`games/`, `clients/` и `DOS_F` не изменялись; все эксперименты шли в копиях.

## 2. QCONFIG: установка и настройка

`QCONFIG.EXE` — интерактивная DOS TUI-программа. Она сканирует каталог и
подкаталоги в поисках данных игры (`PDATA.HST` и т.п.) и правит `AUXHOST1.INI`.

Точная ручная последовательность (проверена):

```text
C:\GAME> QCONFIG.EXE
Enter          # выбрать найденный каталог игры ("Current dir.")
Down           # курсор на Lizard Alliance (раса 2)
Space          # OFF -> Aggressive
Space          # Aggressive -> Defensive
Space          # Defensive -> OFF
Esc            # назад к списку каталогов
Esc            # выход
```

После выхода в `AUXHOST1.INI` записано:

```text
q .\ 2
```

Это означает: запустить `Q.EXE` в текущем каталоге для расы 2. Именно эту
строку PHost/TimHost исполняют как AUXHOST-программу.

Экраны QCONFIG (верхняя строка, список рас) расшифрованы из скриншотов DOSBox:

```text
The Computer Mind of The Q   /   The Echo Cluster   /   A ShareNet Utility
Game data found in these directories. Please select the game you want to setup The Q for.
Press Esc to quit

Game in the current directory      The game is Registered
Select races to be played by The Q
Fed : OFF ... Lizard : Aggressive ... Colonial : OFF
Press T for teams                 Press Esc when done
```

Автоматизация QCONFIG: `-c`/`echo` в DOSBox не подходят, программа читает
клавиатуру. Использовали Xvfb + xdotool:

```bash
Xvfb :77 -screen 0 800x600x24 &
DISPLAY=:77 dosbox -conf dosbox-q.conf -c "mount c /tmp/opencode/tournament-q" -c "c:"
# затем: xdotool windowfocus --sync <win>; xdotool key Return Down space ...
```

Для турнира QCONFIG не нужен: `run_q.sh` сам пишет `AUXHOST1.INI`.

## 3. Запуск Q.EXE

```text
C:\GAME> Q.EXE .\ 2
```

Q.DOC и `Q_WHATS.NEW` описывают формат `Q.EXE game_directory [/]races`.
Проверены оба варианта, `.\ 2` и `.\ /2` — поведение одинаковое (слэш не
переключает режим).

`Q.LOG` после запуска:

```text
-= THE Q  version 1.52  (c) Alex Ivlev & The ShareNet Trolls, 1995-97 =-
Parameters: .\ 2
Processing module QPLAYER.Q
Script title: THE Q V1.52
Running with 513392 bytes of free memory
Turn number: 4
Q is playing for The Lizard Alliance
Elapsed time: 30 seconds
```

Артефакты в каталоге игры:

- `PLAYER2.QM` (~50 000 байт) — память The Q между ходами;
- `Q.LOG`, `Q2.LOG` — журналы;
- изменённые на месте `PDATA.HST`, `SHIP.HST`, `BDATA.HST`, `MESS.OLD`,
  `MESSPNT.OLD` и т.п.

**TRN не создаётся.**

## 4. Почему от The Q нет TRN

- The Q — AUXHOST-программа: Q.DOC прямо описывает запуск через
  `AUXHOST1.INI`/PHost между фазами 1 и 2, а не как игрока.
- Q.DOC: «Q will not run a race if there is a TRN already submitted for that
  race» — TRN для The Q только входной признак, что расу играет человек.
- В `Q.EXE`, `QPLAYER.Q` и `QCONFIG.EXE` нет ни одной строки `TRN`
  (`grep -abo -i TRN` пуст).
- `.QM` — это «Q memory», а не ход: такие файлы (`PLAYER1.QM` … `PLAYER11.QM`,
  в сценарии COOLHOST они нулевые) лежат в данных игры рядом с AUXHOST.
- `Q.EXE .\ 2` пишет в HST и `PLAYER2.QM`; `PHost` затем читает уже
  изменённые HST.

Если нужен именно TRN от бота, это должен быть player-side бот
(RST → TRN), например SpaceLord. The Q так не умеет.

## 5. Проверка PHost

PHost: `assets/phost/phost` (Portable Host 4.1h, Linux/x64), запуск как в
`vgap_host/phost.py`:

```bash
cd <game-copy> && /home/max/Coding/VPA/test_host/assets/phost/phost -k -Q . .
```

Каталог `/tmp/opencode/tournament-q/phost-check` использовался для первичной
проверки, что PHost вообще исполняет `AUXHOST1.INI`: строка
`echo AUX_RAN > aux_marker.txt` создала `aux_marker.txt`. Полный прогон The Q
через PHost сделан в `/tmp/opencode/tournament-q/FINALPHOST`.

### 5.1. PHost принимает обычный TRN

Копия `games/G1` с `player1.trn`:

```text
Looking for player1.trn
Processing 18 commands for player 1
...
```

Код возврата 0, `nextturn.hst` 4 → 5.

### 5.2. PHost принимает The Q как AUXHOST

`AUXHOST1.INI`:

```text
/home/max/Coding/VPA/test_host/bots/tournament/run_q.sh --auxhost-run -r 2
```

PHost запускался без `-i` (то есть с исполнением AUXHOST), `host.log`:

```text
Executing AUXHOST programs in file 'auxhost1.ini' section '(all)'
   Running: /home/max/Coding/VPA/test_host/bots/tournament/run_q.sh --auxhost-run -r 2
```

Результат: код возврата PHost 0, ход 4 → 5, `Q.LOG`:

```text
Turn number: 5
Q is playing for The Lizard Alliance
Elapsed time: 30 seconds
```

создан `PLAYER2.QM` (50 005 байт). То есть PHost исполнил The Q и продолжил
обработку хода с его изменениями HST.

Дополнительная проверка, что правки Q не потерялись при обработке PHost
(чтение HST через `vgap_host.formats`, только чтение):

| файл | до Q (games/G1) | после Q (FINALTEST) | после хода PHost с Q |
|---|---|---|---|
| база 82, race 2: techH | 1 | 6 | 6 |
| база 82: очередь постройки (hull/eng) | 0 / 0 | 9 / 9 | 0 / 0 (исполнена) |
| ship ID 4: mission | 0 | 9 | 9 |
| ship ID 85 у расы 2 | нет | нет | появился новый корабль |

То есть купленные Q технологии и очередь постройки реально попали в ход
PHost: techH остался 6, очередь была обработана и обнулена, у расы 2 появился
новый корабль, mission 9 сохранилась.

## 6. Готовый запуск

```bash
# 1) прямой запуск The Q (раса 2):
bots/tournament/run_q.sh -r 2 /tmp/opencode/tournament-q/FINALTEST

# 2) полный цикл: AUXHOST1.INI + один ход PHost:
bots/tournament/run_q.sh --phost -r 2 /tmp/opencode/tournament-q/FINALPHOST

# 3) только установить Q и AUXHOST1.INI (запуск хоста отдельно):
bots/tournament/run_q.sh --install-auxhost -r 2 <game-copy>
```

Требования: `GAME_DIR` — записываемая копия игры (скрипт откажется работать
в `games/`, `clients/`, `DOS_F`), `dosbox` в PATH, Q-дистрибутив по пути
`/home/max/DOS_F/BOTS/Q/Q` (переопределяется `--q-src` или `Q_SRC`).
Полезные переменные: `Q_TIMEOUT` (по умолчанию 300 с), `DOSBOX_CONF`.

Скрипт копирует в игру `Q.EXE`, `QPLAYER.Q`, `QNAMES.TXT`, `Q.REG` (если их
нет), проверяет наличие `playerN.rst` и отсутствие `playerN.trn`, запускает
DOSBox headless (`SDL_VIDEODRIVER=dummy`) с `mount c <game>` и `Q.EXE .\ N`,
затем печатает хвост `Q.LOG`.

## 7. Расы

- Shareware-версия The Q по Q.DOC играет расы **1, 2, 10, 11**.
- В нашем дистрибутиве есть `Q.REG`, и The Q выводит
  `Registered to  [= ] A]`; QCONFIG в этой копии позволял включать и другие
  расы (например, расу 3 — Bird Man). Тем не менее для проверки взята раса 2,
  разрешённая в любом случае.
- QCONFIG не даёт The Q играть расу, для которой уже лежит TRN.

## 8. Проблемы и ограничения

- **Конфиг DOSBox пользователя.** `~/.dosbox/dosbox-0.74-3.conf` содержит
  `[autoexec]` с монтированием реальных дисков (`C:\DOS`, `F:\DOS_F`, запуск
  `dn`). Из-за этого первые тесты писали файлы в `DOS_F/TRN-REG` (случайно
  созданные файлы удалены). Решение: отдельный минимальный конфиг без
  `[autoexec]` (`bots/tournament/dosbox-q.conf`).
- **Регистр DOS-путей.** DOSBox создаёт новые файлы по DOS-имени в верхнем
  регистре. Если каталог в DOS-пути существует на хосте только в нижнем
  регистре (`exp1` против `C:\EXP1`), чтение работает, а создание файла падает
  (`Can't write file C:\EXP1\Q.LOG`). Поэтому игра монтируется корнем в `C:`,
  без подкаталогов.
- **QCONFIG только с клавиатурой.** `-c`/`echo` не подают клавиши в TUI;
  автоматизация возможна через Xvfb + xdotool (использовано при исследовании).
- **The Q правит HST на месте.** Запускать только на копии, не на `games/`;
  нужен бэкап. Если для расы уже есть TRN, Q её пропустит.
- **Скорость.** ~30 секунд на расу за ход в DOSBox 0.74-3.
- **Нет TRN.** Турнирный пайплайн должен либо принимать AUXHOST-режим
  (The Q играет внутри хост-обработки), либо использовать другого бота для
  player-side TRN.
