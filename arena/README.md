# Арена: где что лежит

Один матч проходит через три независимых места. Их не надо смешивать:
исходники только читаются, рабочий полигон живёт в RAM, архив остаётся
на SSD.

## 1. Исходники (только чтение)

| Путь | Что это |
|---|---|
| `games/` | готовые вселенные (G1, G2, TEST …) |
| `clients/` | шаблоны клиентов с `FIZZ.BIN` (PL1_G1 …) |
| `VPA/` | нативный Linux-клиент VPA (`VPA/VPA`) и его данные |
| `shiplists/` | альтернативные списки кораблей |
| `vgap_host/`, `vgap_bot/` | мастер вселенной и бот |

`run_match.py` эти каталоги никогда не меняет: он копирует клиента во
временную песочницу и создаёт вселенную с нуля.

## 2. Рабочий полигон (tmpfs с noswap, RAM)

```
/mnt/vgap-arena-ram/vgap-arena/<match-id>/
├── game/                 вселенная PHost: RST/TRN текущего хода
├── sandboxes/
│   ├── mp/{in,out,decisions}/    место бота mp_player
│   └── opp/{in,out,decisions}/   место Romulus или второго бота
├── turns/tNNN/{rst,trn}/ все RST и TRN каждого сыгранного хода
├── logs/                 host-turnNNN.log, вывод бота, решения
├── final-rst/            RST последнего хода
├── state.json            состояние resume (ход, счёт)
└── progress.json         строка прогресса
```

Это временные данные: после матча всё нужное копируется в архив, а
каталог можно стирать.

Полигон смонтирован отдельно от системного `/dev/shm` с опцией `noswap`
(на этой машине — `/mnt/vgap-arena-ram`, 4 ГБ, uid/gid 1000):

```bash
sudo scripts/setup_vgap_ram.sh        # размер по умолчанию 4G
sudo VGAP_RAM_SIZE=6G scripts/setup_vgap_ram.sh
findmnt --target /mnt/vgap-arena-ram/vgap-arena
# /mnt/vgap-arena-ram tmpfs rw,...,size=4194304k,...,noswap
```

`noswap` (Linux 6.4+; здесь ядро 7.0) запрещает выгружать страницы tmpfs
в swap-файл. Без него tmpfs при давлении на память может писать на SSD,
что и было причиной отдельного монтирования: у системного `/dev/shm`
этой опции нет, а перемонтировать его «на ходу» нельзя — опция
фиксируется при первом монтировании. Скрипт также один раз добавляет
строку в `/etc/fstab` (с предварительным бэкапом), чтобы диск
поднимался после перезагрузки:

```
tmpfs /mnt/vgap-arena-ram tmpfs rw,nosuid,nodev,size=4G,uid=1000,gid=1000,mode=0755,noswap 0 0
```

`run_match.py` проверяет это: если рабочий каталог по умолчанию оказался
не на tmpfs или на tmpfs без `noswap`, матч не стартует (иначе он молча
писал бы на диск). Другой каталог можно задать через `--work-dir` или
переменную `VGAP_ARENA_WORK`.

Очистка (безопасна, архив уже на диске):

```bash
rm -rf /mnt/vgap-arena-ram/vgap-arena/*
```

## 3. Архив (SSD)

```
arena/matches/<match-id>/   валидные матчи
├── match.json              seed, счёт, версии, md5 DAT
├── REPORT.md               отчёт по расам и очкам
├── metrics.json            метрики по каждой расе на вехах и финале
├── ANALYSIS.md             вердикт оркестратора: метрики + host.log
├── turns.tar.gz            все RST/TRN по ходам, один сжатый файл
│                           (собирается на RAM-диске, на SSD копируется
│                           уже готовый архив; распакованного turns/ нет)
├── logs.tar.gz             run.log, host-логи, решения ботов, логи Romulus
├── reports/                сжатые отчёты решений:
│   ├── raceN.digest.md      уникальные пары действие-обоснование расы
│   └── PATTERNS.digest.md   те же группы по всем расам матча
└── vpa/                    ОДИН каталог для запуска всей галактики:
    ├── VPA1.DB             одна объединённая база (все расы, все ходы)
    ├── PLAYER1.RST …       финальный ход каждой расы
    ├── PLANET.NM           имена планет (без него VPA не стартует)
    ├── GEN*.DAT, SHIP*.DAT, PLANET*.DAT, BDATA*.DAT, FIZZ.BIN
    ├── HULLFUNC.TXT, UTIL1.DAT, pconfig.src, *.dat/spec
    └── RST-ARC/            архив RST, который ведёт сам клиент
```

Архив хранит только необходимое: распакованные ходы, отдельный
`final-rst/` и десять per-race баз больше не дублируются (финальный ход
берётся из последнего `turns/tNNN/rst`, per-race вид при необходимости
пересобирается `bots.tools.vpa_replay`). Один матч занимает ~20 МБ вместо
~190 МБ. Сырые логи решений остаются в `logs.tar.gz`, а компактный digest
делает `bots/tools/decision_digest.py` детерминированной группировкой
(LLM получает уже «отжатый» файл).

Отдельный `VPA1.DB` открыть нельзя: клиенту нужны `PLANET.NM`, DAT-файлы
и `PLAYERx.RST`. Поэтому архив хранит **весь каталог клиента**, а не одну
базу. VPA пишет INI/TRN и обновляет базу, поэтому открывать архив нужно
через копию. Готовый запускатор делает это сам (копирует на RAM и
убирает копию после выхода):

```bash
scripts/open_arena_vpa.sh s418-t50-self-r1-6-std 1
scripts/open_arena_vpa.sh arena/matches/s418-t50-self-r1-6-std 7 /B
VPA_KEEP_COPY=1 scripts/open_arena_vpa.sh s418-... 11 /B   # оставить копию
```

Вручную то же самое:

```bash
cp -a arena/matches/s418-t50-self-r1-6-std/vpa /mnt/vgap-arena-ram/vgap-view
vpa 1 /mnt/vgap-arena-ram/vgap-view   # раса 1, база VPA1.DB
vpa 7 /mnt/vgap-arena-ram/vgap-view   # раса 7, база VPA7.DB
```

`<match-id>` = `s<seed>-t<ходов>-<противник>-r<расы>-<shiplist>`, например
`s416-t50-self-r1-6-std`.

Имя каталога архива можно задать явно: `--archive-name
17_dec_001_50t_early_romulus` (конвенция проб
`<day>_<month>_<NNN>_<text>`). Это меняет только имя архива: рабочий
каталог на RAM-диске по-прежнему называется по match-id, поэтому resume и
дедупликация не меняются. Имя должно быть одним безопасным компонентом
пути (без `/`, `..`).

VPA молча ничего не делает, если путь к каталогу игры длиннее **66
символов** (выходит с кодом 0 и не создаёт баз). Поэтому replay-клиент
матча создаётся по короткому пути рядом с каталогом матча
(`<work>/vpa-<hash>`), а не внутри `<match-id>/client`. При ручном запуске
держите путь к копии короче 66 символов.

### Серия матчей (run_series)

```bash
python -m bots.arena.run_series --seeds 1001-1010 --turns 100
```

Одна серия = N матчей, каждый на новой вселенной (свой seed). В каждом
матче наш бот ведёт **5 случайных рас**, Romulus — остальные 6. Выбор рас
детерминирован seed'ом и записан в `manifest.json`, так что серия
воспроизводима. После каждого матча:

* архив целиком остаётся в `arena/matches/<match-id>/`;
* по каждой расе нашего бота строится `reports/raceN.md` (действия,
  обоснования, ссылки на правила, уверенность, подозрительные паттерны);
* `summary.md` / `summary.json` серии обновляются;
* рабочий каталог матча на RAM-диске удаляется (нужен только для resume).

```
arena/series/<series-id>/
├── manifest.json    конфиг серии + назначение рас по seed
├── summary.json     записи всех матчей и итоги
└── summary.md       человекочитаемая сводка
```

С `--series-id` архивы матчей называются по нему (конвенция проб): для
одного seed — ровно `<series-id>`, для нескольких — `<series-id>_s<seed>`.
Без `--series-id` остаётся обычный match-id.

Упавший матч не останавливает серию: он повторяется (с resume рабочего
каталога, если тот сохранился) и попадает в сводку с ошибкой.

### Self-play: наш бот за все расы

```bash
python -m bots.arena.run_series --seeds 3001 --turns 100 \
    --bot-race-count 11 --opponent self --series-id iter-0001
```

Romulus не участвует: все 11 рас ведёт наш бот («все против всех», без
союзников между расами). Метрики каждой расы лежат в `metrics.json`
архива; сайдбар показывает суммарную строку MP.

### Предупреждения host.log и «карантин»

Отдельного каталога `arena/quarantine/` больше нет: он дублировал
данные и мешал считать статистику. Правила сейчас такие:

* **Фатальные строки** (`same registered copy`, `PHP Abyss`) прерывают
  матч исключением `MatchError` — архив не пишется, прогон считается
  неудачным и просто перезапускается с другим seed.
* **Остальные предупреждения** (`Red Alert`, `Turn ignored`, `Invalid
  ship build`, `without hulls`) не отменяют матч: они попадают в
  `ANALYSIS.md` (с номерами ходов) и в `metrics.json`, чтобы видеть
  регрессии бота. Метрики при этом остаются валидными.
* Новый корректный матч всегда кладётся в `arena/matches/`; «мусорных»
  каталогов в `arena/` не держим.

Историческая справка: `s413` (try 12) записан с предупреждениями
`Red Alert` / `Turn ignored` — старый баг правил; `s416` и `s418`
чистые (0 предупреждений) и являются эталоном для сравнения.
Не задавайте `--out /tmp/...` — именно из-за этого архивы раньше
расползались по `/tmp/opencode`.

## 4. Метрики и сайдбар

| Путь | Что это |
|---|---|
| `bots/bot_metrics/stats_try_N.md` | отчёт по попытке (планеты, шахты, фабрики, алхимики) |
| `bots/bot_metrics/arena_matches.json` | реестр матчей для средних значений |
| `.opencode/resilience/widget.json` | виджет сайдбара (schema 1: строка прогона, `Avg`, `Last`) |
| `.opencode/resilience/arena.json` | устаревший format 2; читается только `arena_stats migrate` |
| `bots/tools/bot_metrics.py` | расчёт метрик по архиву |
| `bots/tools/arena_stats.py` | запись матча в реестр и сайдбар |

Пересчитать метрики попытки:

```bash
python -m bots.tools.bot_metrics arena/matches/<match-id> --turn 50 --races 1-11
python -m bots.tools.arena_stats record arena/matches/<match-id>
python -m bots.tools.arena_stats migrate   # старый arena.json -> widget.json
```

Если матч игрался с `--no-vpa-replay`, каталог для просмотра можно
собрать позже из `turns.tar.gz` (создаются все `VPAx.DB` и финальные
RST):

```bash
python -m bots.tools.vpa_replay arena/matches/<match-id>
```

## 5. Запуск матча

```bash
python -m bots.arena.run_match --seed 416 --turns 50 \
    --bot-races 1-6 --opponent self
```

По умолчанию `--work-dir /mnt/vgap-arena-ram/vgap-arena` (tmpfs с
`noswap`) и `--out arena/matches` (SSD). `--no-vpa-replay` отключает
сборку VPA-базы и заметно ускоряет прогон.

## 6. Клиент VPA из любого каталога

Клиент и его служебные файлы (`DISTTABL.DAT`, `VPA.HLP`, `VPA.MSG`,
`RESOURCE.PLN`, `LITT_VPA.CHR`, `plugins/`) лежат в `VPA/`. Каталог
добавлен в `PATH` (строка в `~/.bashrc`), поэтому работает и обёртка
`vpa`, и прямой вызов `VPA`:

```bash
cd /любой/каталог/с/клиентом
vpa 1 . /B        # обёртка: проверяет каталог и пути
VPA 1 . /B        # сам клиент
```

Второй аргумент — это **каталог игры** с `PLAYERx.RST`, `PLANET.NM`,
`GENx.DAT` и остальными файлами хода, а не файл базы `VPA1.DB`.
`PLANET.NM` в комплект VPA не входит: без него клиент пишет
`Can't read file PLANET.NM` и останавливается. Готовые каталоги:
`clients/PL1_G1` (шаблон клиента) и `games/G1` (вселенная).

Обёртка `~/.local/bin/vpa`:

* добавляет `VPA/` в `PATH`;
* переводит существующие пути-аргументы в абсолютные;
* если второй аргумент — файл, объясняет, что нужен каталог игры;
* если в каталоге нет `PLANET.NM`, подсказывает, где его взять.

Другой путь к клиенту задаётся через `VPA_HOME`:

```bash
VPA_HOME=/path/to/VPA vpa 1 /path/to/client /B
```

`VPA1.DB` создаётся клиентом в каталоге игры (там же появляется
`PLAYERx.TRN`). Для просмотра архива арены ничего собирать не нужно:
`arena/matches/<id>/vpa` — это уже полный каталог игры со всеми базами и
финальными RST (см. раздел 3).

Для headless-прогонов (без окна) добавьте `VPA_GRAPH_BACKEND=dummy`.

## 7. Double Commander: Enter на `VPA1.DB`

Ассоциация хранится в текстовом файле
`~/.config/doublecmd/extassoc.xml` (перед правкой сделана копия
`extassoc.xml.bak-*`). Добавлена группа `VPA database` для расширения
`db` с действием `Open`:

```xml
<FileType>
  <Name>VPA database</Name>
  <ExtensionList>db</ExtensionList>
  <Actions>
    <Action>
      <Name>Open</Name>
      <Command>/home/max/Coding/VPA/test_host/scripts/vpa_open_db.sh</Command>
      <Params>%p</Params>
      <StartPath>%d</StartPath>
    </Action>
  </Actions>
</FileType>
```

`%p` — полный путь к выбранному файлу, `Open` — действие по
Enter/двойному клику. Скрипт `scripts/vpa_open_db.sh`:

* для `VPA1.DB … VPA11.DB` берёт номер расы из имени и запускает
  `vpa <раса> <файл>` (обёртка открывает каталог с `PLANET.NM`);
* если база лежит в `arena/matches/<id>/vpa/`, сначала копирует каталог
  на RAM через `scripts/open_arena_vpa.sh` — архив не меняется;
* для остальных `*.db` вызывает `xdg-open`, чтобы не отбирать
  ассоциацию у обычных баз;
* если рядом с `VPAx.DB` нет `PLANET.NM`, объясняет, что это файл базы,
  а не каталог игры.

Если проект переедет, поправьте `<Command>` в `extassoc.xml` (или
настройте через GUI: **Options → File associations → Add**, расширение
`db`, действие `Open`, команда — путь к `scripts/vpa_open_db.sh`,
параметры `%p`).

`/tmp/opencode` — это временный скретч-каталог (логи, отладка,
промежуточные копии), а не место хранения архивов.
