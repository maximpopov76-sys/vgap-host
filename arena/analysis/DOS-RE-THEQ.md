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


## Phase 3: VM-семантика и грамматика токенов

### Что это: стековая VM, а не просто AST-парсер

`QPLAYER.Q` действительно исполняется как программа. В Q.EXE есть:

- **VStack**: массив 32-битных значений по `DGROUP:0x1803 + i*4`; указатель
  вершины — байт `DGROUP:0x1997` (растёт при push, уменьшается при pop).
- **Цикл токенов** `0x1000:0x3b59..0x41e5` (пролог `0x3b59`, `ret` на `0x41e5`),
  обёртка `0x1000:0x1f2`. Токен читается через `getc` (`0x13b64`/`0x4169`),
  диспетчеризация — цепочка сравнений с `0x3b7a`.
- Конец выражения: токен `0x00`; обработчик `0x1417d` сверяет `[0x1997]` с
  глубиной стека на входе (`[bp-2]`), при расхождении вызывает ошибки
  «VStack underflow»/«Garbage in VStack», затем восстанавливает SP и делает `ret`.
- **Расширенные операции**: токен `0x0e`, следующий байт — id builtin'а;
  `lcall [di+0x250]` (`0x40f0`). В DGROUP:0x250 лежит таблица 40 far-указателей
  (см. ниже). Для sub-op `0x0c`/`0x21` обработчик ставит `[0x7e0]=1`, для
  остальных `[0x7e0]=3`.
- Арифметика/сравнения работают прямо со VStack, например `0x10` = вычитание:
  `[0x3d66..0x3d8b]` читает два значения, делает `sub ax,cx; sbb dx,bx` и пушит
  результат через `0x3a6f`.

### Таблица опкодов (Q.EXE 1.52; подтверждено по обработчикам)

| token | имя | операнды | семантика | evidence |
|---:|---|---|---|---|
| `00` | end | — | конец выражения, проверка/восстановление VStack | `0x1417d..0x41e5` |
| `01` | str | `len:u8` + bytes | push строки | `0x3b8a`, пример `01 16 "Q Clearing Old Data..."` |
| `02` | int16 | `i16` | push i16 со знаком | `0x3bca..0x3c01` |
| `03` | int32 | `i32` | push i32 | `0x3c04..0x3c30` |
| `04` | load | `u16 idx` | push значения из таблицы `DGROUP:0x861+idx*4` | `0x3c33..0x3c73` |
| `05` | op05 | 6 bytes | доступ к сущности HOST (index/field) | `0x385e` → `0x362f` |
| `06` | op06 | `u16` | операнд (часто `ffff`) | `0x385e` |
| `07` | op07 | `u16` (иногда вложенное выражение) | операнд | `0x385e`, `0x3672` |
| `09` | op09 | `u16` | операнд | `0x385e` |
| `0d` | op0d | — | трогает индекс переменной | `0x3c76` |
| `0e` | ext | `u8 builtin` | вызов builtin'а из таблицы `DGROUP:0x250` | `0x40dd..0x4116` |
| `0f` | add | — | 32-битное сложение | `0x3d39..` (`add ax,cx; adc dx,bx`) |
| `10` | sub | — | 32-битное вычитание | `0x3d58..0x3d8b` |
| `11` | mul | — | `lcall 0x162d:0x3a20` (runtime longint) | `0x3d8e..0x3dc2` |
| `12` | div | — | `lcall 0x162d:0x3a5d` | `0x3dc5..0x3df9` |
| `13` | op13 | — | использует 8087-эмуляцию (`int 34h..3dh`) | `0x3dfc..0x3e36` |
| `14` | eq | — | 32-битное сравнение | `0x3e39..0x3e8a` |
| `15` | ne | — | сравнение | `0x3e8d..` |
| `16` | cmp16 | — | сравнение; строковая ветка при `[0x7e0]==1` | `0x3ee8` |
| `17` | gt | — | больше (32-бит) | `0x3f46`, `jg/jl/ja` |
| `18` | le | — | меньше-или-равно | `0x3fa4`, `jbe` |
| `19` | lt | — | меньше | `0x4002` |
| `1a` | and | — | битовые операции | `0x4060` |
| `1b` | or | — | битовые операции | `0x409e` |
| `21` | special | — | обрабатывается внутри ext-пути | `0x40fb` |

Точные операторы `0x14..0x1b` частично выведены из сравнений (`jg/jl/ja/jbe`)
и помечены в `qmodule_disasm.py` как inferred; `0x11`/`0x12` названы mul/div по
вызовам runtime-хелперов.

### Таблица расширенных операций (builtins)

40 записей, все far-указатели в сегмент `0x1000` (из `DGROUP:0x250`):

```
00:0fa5 01:1059 02:1073 03:108a 04:10c2 05:10fa 06:1141 07:11b6
08:122b 09:125f 0a:12b9 0b:12f7 0c:133e 0d:13b6 0e:14b9 0f:1a8f
10:1c3d 11:1cfe 12:1ed6 13:21f6 14:2207 15:2218 16:222d 17:23a4
18:252c 19:25f9 1a:2925 1b:2cf4 1c:2d50 1d:2d9e 1e:2f20 1f:2f3a
20:2f60 21:2f89 22:2fe7 23:3001 24:301b 25:3048 26:307d 27:319f
```

`0x0e 02` (builtin 2 → `0x1073`) открывает самый первый record модуля;
`0x0e 23` (builtin 0x23 → `0x3001`) встречается многократно.

### VStack и таблицы DGROUP

| адрес DGROUP | назначение | evidence |
|---|---|---|
| `0x0250` | таблица builtin'ов, 40 × far ptr | `lcall [di+0x250]` `0x40f0` |
| `0x0355` | байтовая таблица, используется sub-dispatch'ем | `0x38b8` |
| `0x0760/0x07e5` | строковые буферы | `0x13b94`, `0x41c2` |
| `0x07e0` | текущий токен/флаг | `0x13b71` |
| `0x0861` | таблица значений для токена `04` | `0x3c54` |
| `0x1803` | VStack, 32-бит элементы | `0x3bf9`, `0x3d30` |
| `0x1997` | VStack pointer | `0x3be3`, `0x3e13` |
| `0x06b4..0x06c2` | состояние потока модуля (окно) | `0x10000` |

### HOST-сущности в builtin'ах

Sub-dispatch `0x385e` → `0x362f` читает индекс и поле и обращается к массивам через
DGROUP-указатели. Размеры записей видны прямо в коде (`imul ..., N`):

| DGROUP ptr | размер записи | сущность |
|---|---|---|
| `0x56` | `0x55` (85) | планеты (PDATA.HST; `0x1228b`, `0x136d4`) |
| `0x5a` | `0x9c` (156) | неизвестно (`0x13706`) |
| `0x5e` | `0x6b` (107) | неизвестно (`0x13732`) |
| `0x62` | `0x6b` (107), также `0xc` (12) | корабли (SHIP.HST; `0x12c9c`, `0x1375d`) |
| `0x66` | `0x3c` (60) | неизвестно (`0x13787`) |
| `0x6a` | `0x6b` (107) | неизвестно (`0x12087`) |
| `0x6e` | `0x42` (66) | неизвестно (`0x137b1`) |
| `0x72` | `0x24` (36) | неизвестно (`0x137da`) |
| `0x76` | `0x26` (38) | неизвестно (`0x13803`) |
| `0x82` | `0x3e8` (1000) | неизвестно (`0x10674`) |

Размеры 85 и 107 совпадают с HOST-записями планет и кораблей
(`PDATA.HST = 2 + 500*85`, `SHIP.HST = 2 + 500*107`), что подтверждает модель.

### Грамматика тела модуля (наблюдения)

- Заголовок: `QSCR` + 5-байтовое поле + `len title`; `0x20` — число MEMO-страниц
  (50), дальше тело.
- В теле смешаны выражения VM и типизированные записи. Повторяющийся юнит
  `02 <u16> 00 04 <byte> 00` и `06 02 <u16> 00 04 <byte> 00` выглядит как
  пара «значение/индекс».
- Десять записей `0e 01 02 <idx> 00 14 00 03 <u32> 06 02 ... 07` с `idx = 1..10`
  стоят подряд (0x78, 0x133, …) и содержат по 11 пар значений с индексами
  1..11; гипотеза (не подтверждена) — матрица параметров по расам.
- `14 00 03 <u32>` встречается 329 раз; назначение поля не установлено.
- Строки встроены как `01 <len> <text>` (токен) или `02 01 <len> <text>`
  (запись), поэтому сканер строк и VM видят одни и те же байты по-разному.
- MEMO-страницы: их 50, но таблица страниц/элементов пока не декодирована;
  фазовые сообщения лежат в модуле как обычные строки.

### Путь исполнения одного хода (из лога push-строк)

Полный ход (раса A, MH-001) дал 177 push-строк, 37 уникальных. Порядок фаз
(offset строки в модуле):

```
0803 Q Clearing Old Data...          0d65 Q Initializing Ship Data...
0dd8 In the interests...             0dfe the uniform space-time...
0e25 of the Echo Cluser...           0e51 control of
0e6a .~                            0e72 The Q comes for you...~
... (дипломатический блок повторён 9 раз для разных рас)
10a1 Q Starship Identification...   175b Q Planetary Firepower Check...
1d56 Q Starship Location Ident...   1ebc Q Starship Unloading...
d309 Q initializing databases...    d6cf Q Assigning Unassigned Ships...
2127 Q Warship Arming...            245f Q Warship Armament Check...
2b6d Q Warship Assignments...       5746 Q processing ship data...
57aa Q assigning ship orders...     5f94 Q Performing starbase functions...
7b08 Q Warship Missions...          8b39 Q Utility Ship Assignments...
9f29 Q Ship Movement...             ac9e Q Ships Default Mission Set...
aea3 Q Ships Enemy Set...           b071 Q Spare Resources Utilized...
b3c9 Q Final Economy Check...       b484 Q Ship Final Fuel Check...
```

`Q planning minerals...`, `Q Alliance Status Check...`, `Q Cyborg Economy Check...`
в этом ходе не исполнялись (условные ветки). Порядок строк в файле не совпадает
с порядком исполнения.

### Инструменты фазы 3

- `bots/tools/dos_re/qmodule_disasm.py` — статический линейный декодер (останавливается
  на границе выражения) и trace-driven листинг (`--trace tokens.tsv`), таблица
  опкодов/операндов, таблица builtin'ов.
- `bots/tools/dos_re/run_q_trace.py` расширен: `--token-log FILE`,
  `--only-token N`, `--token-max N` (TSV: позиция, токен, точка диспетчеризации).
- `bots/tools/dos_re/test_qmodule_disasm.py` — 11 unittest-тестов на синтетических данных.


## Blockers

1. **Грамматика записей не декодирована до конца**: выражения VM читаются, но
   внешний формат record/memo-таблиц (и поле `14 00 03 <u32>`) пока неизвестен.
2. **40 builtin'ов описаны только адресами**: семантика каждого (поля кораблей,
   планет, приказы, memo) требует отдельного разбора.
3. **Q.REG не принимается** в эмуляции: доступны только shareware-расы 1,2,A,B.
4. `.TRN` не генерируется (The Q — host-side AI); сверка идёт по `.QM` и
   изменённым HOST-файлам.
5. Нет Ghidra/DOSBox-X локально; `QCONFIG.EXE` — нестандартный SFX.

## Roadmap

Текущая позиция: этап **«Декомпилятор правил/стратегии QPLAYER.Q»** (VM-семантика
частично снята, записи и builtin'ы — следующий шаг).

| Этап/пункт | Статус | Комментарий/зависимости |
|---|---|---|
| Каталог DOS RE-инструментов изучен | Done | Ghidra/DOSBox-X недоступны; Unicorn+capstone |
| Q.EXE: загрузчик и воспроизводимая распаковка | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; sha256 кода проверен |
| QPLAYER.Q: заголовок, строки, MEMO-count, integrity | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; `qmodule_scan.py` |
| Карта памяти и ключевые функции главного образа | Done | CS/DGROUP/SS/overlay, getc/seek/RNG/строки/файлы |
| HOST-прогон The Q на копии игры | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; MH-001, раса A, полный ход за ~8 c |
| VM: стек, опкоды, builtin-таблица, HOST-сущности | Done | Субагент _*DeepSeek 4.1 Flash free (API)*_; `qmodule_disasm.py` |
| Путь исполнения хода (phase anchors) | Done | 37 уникальных push-строк, порядок фаз |
| **Грамматика записей и memo-таблиц** | **В работе** | внешний record-формат, `14 00 03 <u32>`, таблица MEMO-страниц |
| Семантика 40 builtin'ов | `Очередь` | поля кораблей/планет, приказы, сообщения |
| Декомпилятор правил/стратегии QPLAYER.Q | План | после грамматики и builtin'ов |
| Сверка с реальной партией в DOSBox/VPA | План | нужен VPA game + dosbox; debugger отсутствует |
| Остальные 3 DOS-бота | План | после The Q |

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
  `--watchw`, `--callers`, `--trap`, `--poke`, `--patch`, `--dump`,
  `--token-log`/`--only-token`/`--token-max`). Зависимость: `unicorn`; писать
  можно только внутрь `--mount`.
- `bots/tools/dos_re/qmodule_disasm.py` — таблица опкодов VM и trace-driven
  дизассемблер QPLAYER.Q (см. `--help`).
- `bots/tools/dos_re/test_qmodule_disasm.py` — тесты дизассемблера.

Примеры:

```bash
PYTHONPATH=/tmp/opencode/pydeps python3 bots/tools/dos_re/unpack_q.py \
    --qexe /home/max/DOS_F/BOTS/Q/Q/Q.EXE --out /tmp/opencode/theq_work/unpack --verify
python3 bots/tools/dos_re/qmodule_scan.py /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q
```
