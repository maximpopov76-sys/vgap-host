# Arena harness MVP: `bots/arena/run_match.py`

Дата: 2026-12-12. Проект: `/home/max/Coding/VPA/test_host`.
Дизайн: `bots/ARENA.md`. Окружение: Linux, PHost 4.1h, DOSBox 0.74-3,
VPA-Linux 3.67.6.

## 1. Краткий итог

- Написан MVP раннера матча: 11 рас, N ходов, два места (`mp` и `opp`),
  Romulus или self-play, resume/lock, по-ходовый архив и VPA-replay.
- Изменений в существующем коде нет: добавлены только
  `bots/arena/run_match.py`, `tests/test_arena_match.py` и этот отчёт.
  `vgap_bot/`, `vgap_host/`, `games/`, `clients/` не трогались.
- Короткий реальный матч (seed 42, 3 хода, Romulus): **mp 1263 - 895
  Romulus (Δ +368)**, 111.7 с, ~37.2 с/ход. Почти всё время - запуск
  DOSBox на Romulus (~36.5 с/ход), наш бот играет 6 рас за ~1 с.
- Юнит-тесты: 39 в `test_arena_match` (1 интеграционный skip по
  умолчанию); вместе с `test_arena_score` - 66 тестов, OK.
- Интеграционный тест (2 хода, настоящая вселенная, Romulus замокан)
  проходит за ~4 с и не использует `games/G1`.

## 2. Архитектура скрипта

Один файл, только стандартная библиотека плюс существующие модули:

| Модуль | Что берём |
|---|---|
| `vgap_host.master.create_universe` | новая вселенная с seed и ship-list |
| `vgap_host.phost.PhostEngine` | один ход PHost |
| `vgap_bot.batch` | `rst_files`, `read_turn_number`, `run_command`, `bot_command`, `vpa_command`, `vpa_race_order`, `normalize_client_passwords` |
| `vgap_bot.rst.parse_rst` | чтение RST |
| `bots.arena.score` | Tim's score, `scores_from_rst`, `team_total` |

Поток:

```
validate_config (расы, пути, seed, turns)
  └─ match_id = s<seed>-t<turns>-<opponent>-r<расы>-<shiplist>
      work    = <work-dir>/<match_id>     (tmpfs)
      archive = <out>/<match_id>          (SSD)
      lock    = archive/.lock (flock, non-blocking)
  ├─ создать вселенную create_universe(seed, shiplist)
  │    warm-up ход 0 -> 1 (PHost пишет первые RST)
  └─ на каждый ход t:
       1. разложить RST по песочницам мест
          mp  : sandboxes/mp/in  -> vgap_bot CLI (по расе)
          opp : sandboxes/romulus/game -> run_romulus.sh -k
                (или sandboxes/opp для self-play)
       2. собрать TRN в каталог игры
       3. сохранить RST+TRN хода в turns/tNNN/{rst,trn}
       4. PHost один ход (проверка, что счётчик вырос ровно на 1)
       5. score из свежего RST, прогресс-строка, progress.json
       6. state.json (для --resume), зеркало в archive/state.json
  └─ финализация:
       VPA replay по сохранённым RST (ходы 1..N, раса 1 последней)
       match.json + REPORT.md + turns.tar.gz + vpa/VPA1.DB + logs/
```

Ключевые решения:

- **Изоляция.** Вселенная всегда новая в рабочем каталоге. `games/` и
  `clients/` только читаются: клиент для VPA копируется и из копии
  вычищается всё состояние (`VPA*.DB`, `PLAYER*`, номерные `.DAT/.DIS`,
  `TRN-SNAPSHOT`). Оригинал не меняется.
- **Никаких G1/PL1_G1 в матче.** Для интеграционного теста FIZZ берётся из
  `tests/fixtures/FIZZ.BIN` через `VGAP_ARENA_FIZZ`, replay отключён.
- **Romulus отдельно.** Для него создаётся staging-каталог ровно с его
  RST + `xyplan.dat`; `run_romulus.sh` видит только эти расы. `shipN.rom`
  сохраняется между ходами (`-k`).
- **Атомарная запись.** Ход пишется в `tNNN.tmp` и переименовывается.
  Завершённый ход не перезаписывается; каталог хода от прерванной попытки
  (turn > completed) удаляется и пишется заново.
- **Resume.** Состояние - `state.json` в рабочем каталоге. При старте
  сверяется `nextturn.hst`: игра сзади - ошибка; игра впереди (крэш между
  PHost и записью состояния) - предупреждение и продолжение с
  фактического хода. Конфигурация (seed/turns/opponent/races) при resume
  должна совпадать.
- **Lock.** `flock` на `<archive>/.lock`; второй процесс на тот же матч
  получает ошибку, а не портит состояние.

## 3. Архив

`arena/matches/<match-id>/` (по умолчанию; `--out` меняет родителя):

```
match.json          итог: seed, shiplist, расы, score по расам/командам,
                    история по ходам, длительность, версии, ошибки,
                    md5 pconfig/DAT
REPORT.md           человеческий итог
progress.json       последний ход, scores, ships, elapsed, ETA
state.json          состояние на момент последнего хода
turns.tar.gz        turns/tNNN/rst/*.rst + turns/tNNN/trn/*.trn
                    + final-rst/ (RST после последнего хода)
vpa/VPA1.DB         агрегированная VPA-база после replay
logs/run.log        лог матча
logs/host-turnNNN.log
logs/decisions/...  логи решений vgap_bot по местам
logs/romulus/       romulus.log из песочницы
.lock               файл блокировки (остаётся после матча)
```

Сжатие: `turns.tar.gz` (gzip). Для матча из 3 ходов - 52 КБ; сырой
рабочий каталог в `/dev/shm` - 5.5 МБ. Синк в архив идёт после матча;
`match.json` пишется последним как маркер завершённой финализации.

## 4. Как считается прогресс

После каждого хода PHost читается любой свежий RST (general-секция
содержит 11x4 компонентов score):

```
mp   = Σ score(расы места A)
rom  = Σ score(расы места B)
Δ    = mp - rom
ships= Σ (combat_ships + freighters) по расам каждого места
sp   = elapsed / completed
ETA  = sp * (turns - completed)
```

Строка:

```
[turn 042/100] mp=1234 rom=1100 Δ=+134 | ships 120/100 | 6.7s/turn ETA 06:30
```

`progress.json` хранит `turn, turns, mp, opponent, delta, mp_ships,
opponent_ships, elapsed, seconds_per_turn, eta, races[]`.

## 5. Результаты короткого матча

Реальный матч: seed 42, 3 хода, mp 1-6 против Romulus 7-11, стандартный
shiplist, VPA replay включён.

```
[turn 001/3] mp=1161 rom=895 Δ=+266 | ships 18/15 | 35.9s/turn ETA 01:12
[turn 002/3] mp=1212 rom=895 Δ=+317 | ships 24/15 | 37.1s/turn ETA 00:37
[turn 003/3] mp=1263 rom=895 Δ=+368 | ships 30/15 | 37.2s/turn ETA 00:00
```

- Итог: **mp 1263** (210.5/раса) против **Romulus 895** (179.0/раса),
  Δ +368.
- Длительность: 111.7 с, 37.2 с/ход. Romulus/DOSBox - ~36.5 с/ход,
  vgap_bot - 0.12-0.64 с на расу, PHost - доли секунды.
- VPA replay 3 ходов: ~2 с; `VPA1.DB` содержит ходы 1..3, на ходу 3
  PLAN-записи всех 11 рас (BASE 11, SHIP 39).
- Архив 908 КБ: `turns.tar.gz` 52 КБ, `vpa/` 52 КБ, `logs/` 776 КБ.

Self-play (seed 12, 2 хода, без Romulus) также прошёл с VPA replay:
mp 1222 против 974, `VPA1.DB` - 2 хода, 11/11 рас.

## 6. Тесты

`tests/test_arena_match.py` (unittest, без pytest):

- распределение рас: парсинг диапазонов, компрессия, disjoint/union,
  запрет пустого и полного набора;
- прогресс/ETA: точный формат строки, отрицательная дельта, метка
  `opp`, длительности, линейный ETA, поля `progress.json`;
- валидация аргументов: turns/seed/opponent/расы, запрет путей внутри
  `games/` и `clients/`;
- конфиг: стабильный match id, нормализация путей;
- resume: сверка состояния (равно/впереди/сзади), лимит ошибок,
  атомарный JSON;
- архив: `save_turn_inputs` не перезаписывает завершённый ход, чинит
  прерванную попытку, состав `turns.tar.gz`;
- подготовка клиента: состояние вычищается, статические файлы остаются,
  шаблон не меняется;
- VPA replay: порядок 2..11,1, остановка на ошибке, отсутствие хода;
- Romulus-команда: дефолт и подстановка `{game}/{sandbox}/{fizz}`;
- lock: второй flock не проходит, пока держится первый;
- CLI: дефолты, код 2 на неверные аргументы.

Интеграционный тест (`ARENA_INTEGRATION=1`): 2 хода на настоящей свежей
вселенной в `/tmp`, Romulus замокан маленьким launcher'ом, который делает
no-op TRN через `vgap_bot make-trn`. Проверяются `match.json`,
`REPORT.md`, `turns.tar.gz`, разложение RST/TRN и отсутствие обращений к
`games/G1`. Без переменной окружения тест skip.

Команда:

```bash
.venv/bin/python -m unittest tests.test_arena_match tests.test_arena_score
ARENA_INTEGRATION=1 .venv/bin/python -m unittest tests.test_arena_match.IntegrationTests
```

## 7. Ограничения

- **Romulus медленный.** Каждый ход - новый запуск DOSBox, ~36 с. 100
  ходов ≈ 1 час. Когда появится нативная сборка, её можно подключить
  через `--romulus-cmd` без изменения кода.
- **FIZZ и шаблон клиента** читаются из существующего клиента
  (`clients/PL1_G1` по умолчанию) только как статические данные; копия
  для replay полностью очищается от игрового состояния. Оригиналы не
  перезаписываются.
- **Score берётся из RST general-секции** (числа PHost), а не
  пересчитывается по сущностям. Для сверки с VPA есть `score.py`.
- **Resume после крэша между PHost и записью состояния** теряет историю и
  elapsed этого хода (архив хода при этом уже сохранён).
- **VPA replay** - 11 запусков VPA на ход (~0.5 с/ход); для 100 ходов
  около минуты и около 50 МБ в клиенте.
- **Один матч - анекдот.** Асимметрия рас и недетерминизм Romulus/PHost
  никуда не делись; для честного сравнения нужен зеркальный матч и
  среднее по расам (см. ARENA.md). MVP этого не делает.
- **match id детерминирован**: два одновременных матча с одинаковыми
  параметрами делят каталог и lock. Для параллельных прогонов нужно
  менять seed/turns/races/shiplist.
