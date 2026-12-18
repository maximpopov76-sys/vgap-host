# DOS-RE: The Q 1.52 (Q.EXE / QPLAYER.Q)

Дата: 2026-12-18. Репозиторий: `test_host`. Все временные артефакты: `/tmp/opencode/theq_work/`
(распакованный образ `unpack/q_payload_64k.bin` — **не коммитится**). Инструменты:
`bots/tools/dos_re/unpack_q.py`, `bots/tools/dos_re/qmodule_scan.py`.

## Кратко (RU summary)

`The Q` — AI-игрок для VGA Planets (Host 3.2xx) от Alex Ivlev & The ShareNet Trolls.
`Q.EXE` — упакованный 16-битный DOS-интерпретатор (Borland Pascal), который загружает
скрипт-модуль `QPLAYER.Q` и исполняет его в контексте хода игры. Упаковщик снят
воспроизводимо эмуляцией (Unicorn x86-16 + минимальный INT 21): загрузчик расшифровывает
хвост XOR 0x12, проверяет `DUMP1.DAT`, ставит обработчики INT3/INT1, расшифровывает
payload и передаёт управление на linear `0x10000`. После распаковки это обычная
Borland-Pascal программа (в образе видны runtime-строки и код 8087-эмулятора).

Формат `QPLAYER.Q` — поток тегов: `QSCR` + 5-байтовое поле версии + Pascal-строка
заголовка, счётчик MEMO-страниц по смещению `0x20` (50 в 1.52), далее строки с
однобайтовой длиной и повторяющиеся записи `14 00 03 <u32>`. Целостность модуля
проверяется seeded-RNG хешем по всем байтам; несовпадение даёт
«This Q-module has been renamed or tampered with».

Полная карта опкодов VM пока не снята: скрипт исполняется только в реальном игровом
ходе, для которого нужны HOST-данные. Это следующий этап.

## What The Q is

- VGA Planets computer player, версия **1.52** (1995-97), авторы Alex Ivlev и The ShareNet Trolls
  (`Q.DOC`, `Q_WHATS.NEW`).
- Играет за расы VGA Planets, читает HOST-файлы (`PDATA.HST`, `BDATA.HST`, `SHIP.HST`,
  `MINES.HST`, `XYPLAN.HST`, `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`,
  `TRUEHULL.DAT`, `RACE.NM`, `GREY.HST`, `PLAYER*.TRN`, `CONFIG.HST`, `NEXTTURN.HST`),
  генерирует приказы и пишет субпространственные сообщения.
- Стратегия «human-like»: экономика, добыча, колонизация, строительство, движение,
  альянсы, агрессивный/оборонительный режим, shareware-ограничения, команды из `QCONFIG.EXE`.

Файлы в `/home/max/DOS_F/BOTS/Q/Q/`:

| файл | размер | роль |
|---|---:|---|
| `Q.EXE` | 30200 | упакованный интерпретатор/загрузчик |
| `QCONFIG.EXE` | 13577 | конфигуратор (SFX, внутри PKZIP-подобный контейнер; стандартным `unzip`/`7z` не открылся) |
| `QPLAYER.Q` | 87663 | скрипт-модуль стратегии |
| `Q.DOC`, `Q_WHATS.NEW`, `QNAMES.TXT`, `Q.REG`, `REGISTER.DOC` | | документация/имена/регистрация |
| `THEQ152A.EXE`, `THEQ_152.EXE` | 102287 | самораспаковывающийся инсталлятор |

## Tool catalog takeaway (`/tmp/opencode/dos-re-tools/README.md`)

Каталог рекомендует Ghidra как основу статического анализа, DOSBox-X как runtime с
встроенным отладчиком, `GhidraDosToolbox` для DOS-структур и `dosdebug` для фильтрации
трасс. Локально доступно: `dosbox 0.74-3`, `objdump`, `7z`, `unrar`, Python,
`capstone`/`unicorn` в `/tmp/opencode/pydeps`; Ghidra, DOSBox-X и r2 отсутствуют.
Поэтому практичный стек этой фазы: **Unicorn (x86-16) для распаковки и трассировки +
capstone для дизассемблирования + objdump для сверки**. DOSBox 0.74 может пригодиться
для поведенческого сравнения, но без встроенного debugger-а он тут почти бесполезен.
`GhidraDosToolbox`/`idados`/`dosdebug` имеют смысл только если позже появится Ghidra/IDA
или понадобится разбор больших трасс.

## Q.EXE: упаковка, загрузчик, распаковка

### MZ-заголовок

| поле | значение |
|---|---|
| `e_magic` | `MZ` |
| `e_cparhdr` | `0x20` (512 байт заголовка) |
| `e_crlc` | `0` (нет relocations) |
| `e_cs` = `e_ss` | `0x6d0` |
| `e_ip` | `0` |
| `e_sp` | `0xaf6` |
| `e_minalloc` | `0xa34` (≈41 KiB сверх образа) |
| размер файла / load module | 30200 / 29688 |

Точка входа: `CS:IP = 0x16d0:0` при загрузке на segment `0x1000`, т.е. файловое
смещение `0x6f00`.

### Стаб (file 0x6f00..)

- `0x6f00`: `mov si,0x29; mov ah,0x30; int 21h` (версия DOS), затем `DS = ES = CS`.
- `0x6f1d`: цикл `lodsb; xor al,0x12; stosb` для `0x6ce` байт по адресу `0x6f29` (расшифровка
  хвоста на месте).
- `0x6f29`: `open("DUMP1.DAT", 2)`; если открылся — `close` + `unlink` (уборка мусора
  прошлого падения). Строка `DUMP1.DAT` лежит в `0x6f3f`.
- `0x6f14`: `jmp 0x6f49` в расшифрованный хвост. Хвост обфусцирован (перекрывающиеся
  инструкции, работа с IVT), ставит INT3/INT1-ловушки и расшифровывает payload.

### Что делает эмуляция

`Q.EXE` запускается на `0x16d0:0` с PSP в segment `0x0ff0`, `PSP[2]=0x9fff`
(top-of-memory), `SS:SP=0x16d0:0xaf6`, `DS=ES=PSP`. В IVT все векторы указывают на
scratch-стаб `0x9000:0` (`iret`); по INT 21 эмулируются подпрограммы DOS, по
программным векторам (INT3/INT1) управление передаётся установленным самим Q
обработчикам. Поддержаны: `AH=00/01/02/07/08/09/0A/0B/0C/19/0E/1A/25/2A/2C/2F/30/33/
35/36/3C/3D/3E/3F/40/41/42/44/45/47/48/49/4A/4B/4C/4E/4F/57/58`, INT 10/11/12/15/16/
1A/20/33/67/2F.

Наблюдаемая последовательность (без аргументов):

1. `INT 21 AH=30` (версия).
2. `open("DUMP1.DAT")` ×2 (оба раза not found).
3. `INT3` × **1092** и `INT1` × 1 — пошаговая расшифровка/проверка целостности.
4. `PAYLOAD_EXEC` на linear `0x10000` (≈0.2 c, ~1096 прерываний).
5. Инициализация payload, установка векторов, печать баннера и usage, `exit(0)`.

Без аргументов программа печатает:

```
-= THE Q  version 1.52  (c) Alex Ivlev & The ShareNet Trolls, 1995-97 =-
SHAREWARE VERSION. Please register (see REGISTER.DOC for details)

Usage:   Q directory [/][s]aggressive_races[-defensive_races] [module.q]
```

и завершается. С аргументами ` . /s1` она доходит до `Processing module QPLAYER.Q`
и загрузки модуля (см. ниже).

### Верификация распаковки

- Кодовый регион образа `0x0000..0xa400` (64 KiB payload image по linear `0x10000`)
  детерминирован:
  `sha256 = 1e5cd65e023784451c630708dae34a0c6d8f5b6a397b31be457929b9555017c0`.
- Полный 64 KiB образ для запуска без аргументов совпадает побайтно у трёх прогонов:
  `sha256 = 217c7916835d0c88966d1413fc5ecdeaf076bf0f13b5359d72aab189c8118155`.
- Данные выше `0xa400` меняются от прогона к прогону (runtime-состояние), код — нет.

### Карта памяти после инициализации

| адрес | что |
|---|---|
| `0x10000..0x1ffff` | главный 64 KiB образ кода/данных |
| `PSP 0x0ff0`, env `0x0ee0` | PSP и фиктивное окружение |
| `DGROUP = 0x1a41` | глобальные переменные Borland-программы |
| `SS:SP = 0x1d07:…` | стек |
| `0x2107:0` | окно модуля `QPLAYER.Q`, размер `0xfff0` |
| `0x310b:…` (транзиентно) | загружаемый overlay-код (вне главного 64 KiB) |

Важно: программа не «переезжает» одним куском; Borland-модули используют разные CS
внутри одного образа (`0x1000`, `0x10c3`, `0x1621`, `0x162d`, …), а overlay-код
загружается в отдельные сегменты выше `0x20000` и переиспользуется. Поэтому «полный
образ» = главный 64 KiB + снимок всей памяти на нужный момент; для статики главного
интерпретатора 64 KiB достаточно.

### Ключевые функции главного образа (image offsets; linear = 0x10000 + off)

| адрес | назначение | свидетельство |
|---|---|---|
| `0x1000:0x0000` | seek/чтение окна модуля (32-бит позиция, буфер `[0x6b4..]`) | сравнения с `[0x6ba/0x6bc/0x6be]`, вызовы `0x162d:0x38f4`, `0x162d:0x388c` |
| `0x1000:0x0095` | `getc` потока модуля | инкремент `[0x6c0]`, `0x407a`, флаг `[0xcb]` при EOF |
| `0x1000:0x0b81..0x0c68` | проверка целостности модуля (seeded RNG) | строка `0xb51` = «This Q-module has been renamed or tampered with» |
| `0x1621:0x0077` | 32-битный PRNG (seed `[0x35a]/[0x35c]`) | `rcl/rcr/rol/ror`, `adc dx,0` |
| `0x162d:0x3534/0x35cb/0x3b49` | строковый менеджер/вывод | читают Pascal-строки из образа |
| `0x162d:0x407a/0x408f` | файловый record: seek/end/размер | `cmp [di+2],0xd7b3`, INT21 `AH=42` |

### Строки Q.EXE как карта возможностей

В образе (image offset): `Usage` `0x5160`; `QPLAYER.Q` `0x524b`; `Processing module `
`0x5266`; `This is not a valid Q-module` `0x5279`; `Script title: ` `0x52de`;
`Illegal number of MEMO pages: ` `0x52ed`; `Running with N bytes of free memory` `0x530c`;
`CONFIG.HST` `0x5331`; `NEXTTURN.HST` `0x533c`; HOST-файлы `0x5370..0x53e2`;
`Saving HOST data...` `0x5423`. Также: `Not enough memory for script buffer`
(`0x45f`), `Q Memo file is invalid. Q memory destroyed!` (`0x569`),
`Error swapping HOST memory. Disk full?` (`0x6ca`), `Unknown keyword ` (`0x4451`),
`Reference to non-existent variable (` (`0x3263`), `Reference to non-existent memo page (`
(`0x3314`), `VStack underflow` (`0x3a52`), `Unknown value type` (`0x3b25`),
`Variable space exhausted` (`0x4284`).

## QPLAYER.Q: формат

### Заголовок (подтверждено дифференциальными прогонами)

| offset | size | значение в 1.52 | проверка |
|---|---:|---|---|
| `0x00` | 4 | `QSCR` | замена → `This is not a valid Q-module [4]` |
| `0x04` | 5 | `19 72 9e d5 ec` | замена `0x04` → `Incompatible Q-module version [5]`; байты `0x05..0x08` на эту проверку не влияют |
| `0x09` | 1 | `0x0b` | длина заголовка |
| `0x0a` | 11 | `THE Q V1.52` | печатается как `Script title: …` |
| `0x15` | 11 | `01 × 11` | назначение неизвестно |
| `0x20` | 1 | `0x32` (50) | счётчик MEMO-страниц: `0xff` → `Illegal number of MEMO pages: 255` |
| `0x21` | … | тело | поток тегов/операндов |

Ошибки печатаются с числовым кодом в `[N]`: `[4]` invalid module, `[5]` version,
`[33]` общий I/O-контекст (например, `Can't read file .\HCONFIG.HST`), `[996]` tamper.

### Тело: наблюдаемые закономерности

- Строки встроены с однобайтовой длиной. Сканер находит 90 кандидатов; 74 из них
  попадают в два повторяющихся шаблона:
  - `02 01 <len> <строка>` — 34 раза;
  - `0e 10 00 18 01 <len> <строка>` — 40 раз;
  - прочие префиксы: `0e 0f 00 18 01`, `0e 0c 00 18 01`, `00 00 00 18 01`, …
- Запись `14 00 03 <u32>` встречается 329 раз (122 различных значения, есть
  отрицательные как `0xffffffdd`). Девять подряд идущих записей со значением `0x83`
  стоят с шагом `0x90` начиная с `0x138` (`0x138, 0x1c8, … 0x5b8`) — похоже на таблицу
  из 9 однотипных элементов.
- Частые байты тела: `00` (27823), `02` (8231), `ff` (7642), `04` (7165),
  `03` (3056), `06` (2829), `07` (2675), `01` (1916), `0d` (1809), `0e` (1700).
  Отрицательные 16-битные операнды (`fe ff` = −2, `fb ff` = −5, `f5 ff` = −11)
  выглядят как смещения локальных переменных стековой VM.

### Проверка целостности модуля

Функция `0x1000:0x0b81`:

1. Берёт путь к модулю (`0x760`) и «прокручивает» его через RNG.
2. Читает из потока 5 байт (RNG на каждый), затем 4 байта — ожидаемое состояние RNG.
3. Дочитывает модуль до EOF, обновляя RNG каждым байтом.
4. Сравнивает 32-битное состояние с ожидаемым; при несовпадении печатает
   `This Q-module has been renamed or tampered with` (`[996]`) и выходит.

Это объясняет и «вечный» цикл в эмуляции: без EOF-флага цикл ожидания не
завершается. Для исследования он обходится: после N вызовов RNG выставляется флаг
`[DS:0xcb]=1`, а ветка сравнения на `0x1000:0xc58` патчится на безусловный переход.
После этого Q.EXE печатает `Script title: THE Q V1.52` и идёт дальше — значит
заголовок разобран корректно. (Патчи только в памяти эмулятора.)

## VM и стратегические подсказки

Полный диспетчер опкодов не снят: тело модуля не исполняется на этапе загрузки, а для
реального хода нужны HOST-данные игры. Загрузчик лишь разбирает заголовок, копирует
тело в память (`0x2107:0`, окно `0xfff0`) и строит таблицы в DGROUP
(`0x1a41`). Parsed-структуры видны в DGROUP: копия заголовка `0x1aaf0`
(`0b "THE Q V1.52"`), имя модуля (`QPLAYER.Q`) в `0x1a7f4`, `0x1ab70`, таблицы
указателей в `0x1a468`, 12-байтовая копия `01…` в `0x1a63b`.

Порядок стратегических секций извлекается из строк модуля (offset в файле), но это
порядок **определений**, а не исполнения: реальный прогон (Phase 2) показал другой
порядок и пропуск условных фаз. Таблица ниже — карта имён/offset'ов:

| # | фаза | строка (offset) |
|---:|---|---|
| 1 | начало хода | `Q begins next turn` (`0x31`) |
| 2 | очистка старых данных | `Q Clearing Old Data...` (`0x805`) |
| 3 | проверка альянсов | `Q Alliance Status Check...` (`0x87c`) |
| 4 | инициализация кораблей | `Q Initializing Ship Data...` (`0xd67`) |
| 5 | идентификация кораблей | `Q Starship Identification...` (`0x10a3`) |
| 6 | планетарная огневая мощь | `Q Planetary Firepower Check...` (`0x175d`) |
| 7 | позиции кораблей | `Q Starship Location Identification...` (`0x1d57`) |
| 8 | разгрузка кораблей | `Q Starship Unloading...` (`0x1ebe`) |
| 9 | вооружение | `Q Warship Arming...` (`0x2129`) |
| 10 | проверка вооружения | `Q Warship Armament Check...` (`0x2461`) |
| 11 | назначения | `Q Warship Assignments...~` (`0x2b6f`) |
| 12 | обработка данных кораблей | `Q processing ship data...` (`0x5748`) |
| 13 | приказы кораблям | `Q assigning ship orders...~` (`0x57ac`) |
| 14 | функции starbase | `Q Performing starbase functions...` (`0x5f95`) |
| 15 | миссии | `Q Warship Missions...` (`0x7b0a`) |
| 16 | utility-корабли | `Q Utility Ship Assignments...` (`0x8b3b`) |
| 17 | движение | `Q Ship Movement...` (`0x9f2b`) |
| 18 | миссии по умолчанию | `Q Ships Default Mission Set...` (`0xaca0`) |
| 19 | враги | `Q Ships Enemy Set...` (`0xaea5`) |
| 20 | spare resources | `Q Spare Resources Utilized...` (`0xb073`) |
| 21 | экономика (cyborg) | `Q Cyborg Economy Check...` (`0xb2d0`) |
| 22 | финальная экономика | `Q Final Economy Check...` (`0xb3cb`) |
| 23 | финальное топливо | `Q Ship Final Fuel Check...` (`0xb486`) |
| 24 | инициализация БД | `Q initializing databases...~` (`0xd30b`) |
| 25 | назначение кораблей | `Q Assigning Unassigned Ships...` (`0xd6d1`) |
| 26 | минералы | `Q planning minerals...` (`0x11c0b`) |
| 27 | поиск starbase | `Q finding starbase...~` (`0x1444e`) |
| 28 | выход, если нет планет | `Q owns no planets and is Quitting` (`0x14b25`) |

Кроме того, в модуле есть тексты дипломатии («In furthering attempts to maintain the
uniform space-time continuum…», «Greetings Ally!», «The Q comes for you...~»),
сообщения о захвате планет и ошибки вида `!!Error: Trying to build ship from another
race !!` (`0xf78f`), `!ERROR !! -- no planets in sphere` (`0x144cf`),
`ERROR !! -- Sphere N is waaaay too sparse` (`0x14a1a`). Это готовые якоря для
декомпиляции: каждая строка лежит рядом с кодом соответствующей фазы.

## Phase 2: HOST-прогон и структура VM

### Игровые данные и команда

Выбран `/home/max/DOS_F/PHOST025/MH-001` (игра PHost 2.5, ход 20): это полный HOST-набор
и в нём лежат собственные артефакты The Q прошлых прогонов (`PLAYER10.QM`,
`PLAYER11.QM`, `QNAMES.QT`, `player*.rst`) — то есть ground truth. `!WOLF359`
(`/home/max/DOS_F/ARCHIV/`) тоже корректно грузится (HCONFIG/PDATA/BDATA/SHIP/MINES/
XYPLAN открываются), но скрипт для доступных рас завершается сразу; `PLANETS.wrk/HOST`
не понадобился. Оригиналы только читались.

Копия набора: `/tmp/opencode/theq_work/vroot/GAME2/`; файлы Q
(`Q.EXE`, `QPLAYER.Q`, `Q.REG`, `QNAMES.TXT`) — `/tmp/opencode/theq_work/vroot/Q/`;
недостающие `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`,
`TRUEHULL.DAT`, `RACE.NM`, `PLANET.NM` взяты из `PLANETS.wrk/HOST`.

```
PYTHONPATH=/tmp/opencode/pydeps python3 bots/tools/dos_re/run_q_trace.py \
  --mount /tmp/opencode/theq_work/vroot --cwd Q --args 'C:\GAME2\ a'
# полный прогон с подсчётом блоков:
... --args 'C:\GAME2\ a' --blocks --seconds 120
```

Формат командной строки взят из реальных конфигов: `GO_vpa.BAT` →
`q.exe f:\phost025\MH-001\ /23456789ab`; `AUXHOST1.INI` → `q f:\ph41hw32\g1\ b-12356789a`.
Расы задаются буквами: `A`=10, `B`=11; строка `10` отвергается
(`Invalid race(s) specified: "10"! Valid races are 1..9AB`).

### Результат

The Q играет за расу A (The Rebel Confederation), ход 20, и проходит основной скрипт:
23 из 28 сообщений таблицы фаз, затем `Q Finished.`, `Saving HOST data...`.
Не появились условные ветки: `Q Alliance Status Check...`, `Q Cyborg Economy Check...`,
`Q planning minerals...`, `Q finding starbase...~`, `Q owns no planets and is Quitting`.

Фактический порядок исполнения (из вывода): `Clearing Old Data` → `Initializing Ship
Data` → `Starship Identification` → `Planetary Firepower Check` → `Starship Location
Identification` → `Starship Unloading` → `initializing databases` → `Assigning
Unassigned Ships` → `Warship Arming` → `Warship Armament Check` → `Warship
Assignments` → `processing ship data` → `assigning ship orders` → `Performing
starbase functions` → `Warship Missions` → `Utility Ship Assignments` → `Ship
Movement` → `Ships Default Mission Set` → `Ships Enemy Set` → `Spare Resources
Utilized` → `Final Economy Check` → `Ship Final Fuel Check`. С подсчётом блоков прогон занял 93.7 c,
без инструментации ~7.6 c (эмулированное CPU), `STOP: exit-0`.

In-memory bypass из фазы 1 здесь **не понадобился**: после исправления эмуляции
`seek` (offset = `CX:DX`, а не `DX:CX`) проверка целостности модуля проходит сама.

Записано в копию каталога: `Q.LOG`, `Q10.LOG`, `PLAYER10.QM` (50005 байт),
`MESS.TMP`/`MESSPNT.TMP`, и перезаписаны `PDATA.HST`, `SHIP.HST`, `BDATA.HST`.
**`.TRN` не создаётся** — The Q работает на стороне хоста: она пишет приказы прямо
в HOST-данные, а сообщения в `.QM`/`MESS`-файлы.

Сравнение с архивными файлами: `PLAYER10.QM` совпадает по размеру (50005),
но отличается в 776 байтах; `PDATA.HST` — 15 байт, `SHIP.HST` — 63,
`BDATA.HST` — 12. Это ожидаемо: у The Q есть рандом, да и прогон идёт на состоянии
после уже отхостенного хода. Размеры и структура файлов совпадают.

### VM: поток модуля и token-диспетчер

- Поток `QPLAYER.Q` читается через `getc` `0x1000:0x0095`; окно задаётся
  структурой в DGROUP `[0x6b4..0x6c2]` (буфер `0x2107:0`, размер `0xfff0`),
  seek/read — `0x1000:0x0000`.
- Near-вызовы `getc` в инструментированном прогоне (30 c, частичный ход):
  `0x0131` (192673), `0x0c46` (87655, checksum модуля), `0x416c` (60348),
  `0x3b71` (21974), `0x4491` (17777), `0x368d/0x3693` (6711 каждый),
  `0x3958` (4571), `0x40e4` (3932).
- Token-интерпретатор `0x1000:0x3b59..0x41de`: `0x13b64` читает байт токена в
  `[0x7e0]`, `0x13b7a` — начало цепочки сравнений, `0x1417d` — обработка EOF
  (`[0xcb]`). Индекс переменной — `[0x1997]`. Частая подпрограмма `0x3a6f`
  (271891 вызов в том же прогоне).
- Частичная карта токенов (по цепочке `cmp al,N` и адресам обработчиков):

| token | handler | наблюдение |
|---:|---|---|
| 0 | `0x1417d` | EOF-путь, проверка `[0xcb]` |
| 1 | `0x13b8a` | строковый/байтовый операнд через `getc` |
| 2 | `0x13bca` | операнд через `0x112` (чтение N байт) |
| 3 | `0x13c04` | операнд через `0x112` |
| 4 | `0x13c33` | операнд + `call 0x3296` |
| 5..0xc | `0x13ca7` | `call 0x385e` (суб-диспетчер) |
| 0xd | `0x13c76` | `call 0x38db`; `inc [0x1997]` |
| 0xe | `0x40dd`, `0x410d` | отдельная ветка |
| 0xf | `0x13cf3` | — |
| 0x10..0x14 | `0x13d58..0x13e87` | операнды, `call 0x3a6f` |
| 0x15..0x1a | `0x13e8d..0x4079` | второй байт в `[0x6e0]` выбирает суб-операцию |
| 0x1b | `0x409e` | — |
| 0x21 | `0x40fb` | — |

- Порядок фаз из таблицы выше **не совпал** с порядком исполнения: прогон дал другой
  порядок (см. «Результат») и пропустил 5 условных веток. Значит таблица строк —
  это карта определений, а реальный верхнеуровневый поток нужно брать из прогона.
- Регистрация: несмотря на `Q.REG` в каталоге Q, бинарник печатает
  `SHAREWARE VERSION` и отказывает расам 3..9 (`Race 3 is not supported in the
  shareware version of The Q`); shareware-расы — 1, 2, A, B. Принятие `Q.REG`
  осталось нерешённым (возможно, файл привязан к машине/другому каталогу).


## Blockers

1. **Семантика токенов VM не восстановлена полностью**: частичная карта есть, но
   что каждый обработчик делает со стеком, memo, полями кораблей/планет — не декодировано.
2. **Borland overlays**: часть движка исполняется из транзиентных сегментов выше
   `0x20000`; для статики нужен снимок в момент вызова.
3. **Нет Ghidra/DOSBox-X** локально: только capstone/objdump/Unicorn.
4. `QCONFIG.EXE` не открылся стандартными распаковщиками (нестандартный SFX).
5. **`Q.REG` не принимается** в эмуляции: доступны только shareware-расы 1,2,A,B.
6. `.TRN` не генерируется (The Q — host-side AI); ground truth для сверки — это
   `.QM`/изменённые HOST-файлы, а не TRN.

## Roadmap

Текущая позиция: этап **«Полная карта опкодов VM»** (частичная карта получена,
семантика токенов — следующий шаг).

| Этап/пункт | Статус | Комментарий/зависимости |
|---|---|---|
| Каталог DOS RE-инструментов изучен | Done | Ghidra/DOSBox-X недоступны; выбран Unicorn+capstone |
| Q.EXE: загрузчик и воспроизводимая распаковка | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; `unpack_q.py`, sha256 кода проверен |
| QPLAYER.Q: заголовок, строки, memo-счётчик, integrity | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; `qmodule_scan.py`, дифференциальные прогоны |
| Карта памяти и ключевые функции главного образа | Done | CS/DGROUP/SS/overlay-сегменты, getc/seek/RNG/строки/файлы |
| HOST-прогон The Q на копии игры | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; MH-001, раса A, 23 из 28 фаз, `run_q_trace.py` |
| VM: token-диспетчер и частичная карта токенов | Done | `0x1000:0x3b59..0x41de`, карта в отчёте |
| **Полная карта опкодов VM / семантика токенов** | **В работе** | стек/memo/переменные/поля кораблей; нужен символьный разбор обработчиков |
| Декомпилятор QPLAYER.Q → правила стратегии | План | после карты опкодов; якоря — строки фаз |
| Сверка с реальной партией в DOSBox 0.74 | План | нужен VPA game + dosbox; debugger отсутствует |
| Остальные 3 DOS-бота | План | после The Q; каталог и скиллы переиспользуются |

## Helper scripts

- `bots/tools/dos_re/unpack_q.py` — эмулятор загрузчика и дамп 64 KiB payload.
  Зависимость: `unicorn` (в песочнице `PYTHONPATH=/tmp/opencode/pydeps`). `--verify`
  сверяет sha256 кодового региона. Директория Q читается только на чтение.
- `bots/tools/dos_re/qmodule_scan.py` — чисто stdlib сканер модуля: заголовок,
  memo-счётчик, карта length-prefixed строк, шаблоны префиксов, записи
  `14 00 03 <u32>`, гистограмма байт. Эвристики помечены как observed.
- `bots/tools/dos_re/test_qmodule_scan.py` — 5 unittest-тестов на синтетических
  байтах (без игровых данных): `python3 -m unittest test_qmodule_scan`.
- `bots/tools/dos_re/run_q_trace.py` — запуск The Q на копии HOST-набора в
  Unicorn-VFS (файловый I/O, PSP, аргументы; опции `--blocks`, `--watch`,
  `--watchw`, `--callers`, `--trap`, `--poke`, `--patch`, `--dump`). Зависимость:
  `unicorn`; писать можно только внутрь `--mount`.

Примеры:

```bash
PYTHONPATH=/tmp/opencode/pydeps python3 bots/tools/dos_re/unpack_q.py \
    --qexe /home/max/DOS_F/BOTS/Q/Q/Q.EXE --out /tmp/opencode/theq_work/unpack --verify
python3 bots/tools/dos_re/qmodule_scan.py /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q
```
