# Tim's score: формула и сверка с VPA

Отчёт по задаче «формула Tim's score + `bots/arena/score.py`» для полигона
матчей (`bots/ARENA.md`).

## 1. Формула

Стандартный счёт VGA Planets (он же Tim's score) считается по четырём
компонентам каждой расы:

```
TimScore = planets * 10
         + capital_ships * 10
         + freighters * 1
         + starbases * 120
```

| Компонент | Вес | Смысл |
|---|---:|---|
| `planets` | 10 | планеты, принадлежащие расе |
| `capital_ships` | 10 | боевые/капитальные корабли (у корабля есть хотя бы одно оружие) |
| `freighters` | 1 | грузовые корабли (без лучей, торпедных аппаратов и боевых отсеков) |
| `starbases` | 120 | звёздные базы |

Раса, выбывшая из игры, имеет все компоненты `0` и итог `0`. Отсутствие баз
просто не даёт 120 очков. Отрицательные компоненты недопустимы.

## 2. Источники

Формула независимо подтверждена в четырёх местах.

| Источник | Что там | Строки |
|---|---|---|
| VPA `SCORES.PAS` | `CalcScore`: `kP=10, kC=10, kF=1, kB=120`; `sc[1]*kP+sc[2]*kC+sc[3]*kF+sc[4]*kB` | `/home/max/Coding/VPA/vpa.src/VPA/SCORES.PAS:26-33` |
| PHost `formulas.html` | раздел General → Score: `Num_planets*10 + Num_capital_ships*10 + Num_freighters + Num_starbases*120` | `/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML/formulas.html` (grep: строки 249-258) |
| PHost `config.html` | `ScoringMethod` — какие компоненты вообще рассылаются игрокам | `/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML/config.html:309-326` |
| VPA help `score.htm` | «1 point per freighter, 10 points per battleship, 10 points per planet, 120 points per starbase» | `DOC/HELP.ZIP:help/score.htm` (распаковано в `/tmp/opencode`) |

Дополнительно:

* Romulus читает те же 44 слова из RST:
  `bots/romulus/src/RST.PAS:348-354` (`getScore`).
* VPA DB хранит их как `Score(planets, combat_ships, freighters, bases)`:
  `bots/tools/vpadb.py:244-251`.

### Где лежат компоненты

Порядок компонентов везде одинаков: **planets, combat_ships, freighters,
bases**.

* RST, секция general: `general.scores` — 44 слова = 11 рас × 4
  (`vgap_bot/rst.py`, `_GENERAL`; `vgap_bot/model.py`).
* VPA DB, заголовок `TURN`: 11 × 4 `int16` (`bots/tools/vpadb.py`,
  `Turn.scores`).
* `score.log` PHost: колонки `SCORE PLANETS BASES CAPITAL SHIPS FREIGHTERS`.

### Что Tim's score НЕ такое

`PTSCORE` (`/home/max/DOS_F/PH41h/ptscore.txt`) и AltScore
(`Faq/Addons/AltScore.txt`) — **альтернативные** методы подсчёта (минералы,
технологии, структуры и т.п.). Их числа нельзя путать со стандартным счётом.
VPA help прямо перечисляет их как «many alternative scoring methods».

## 3. Реализация

`bots/arena/score.py`:

* `tim_score(planets=0, combat_ships=0, freighters=0, bases=0)` — формула,
  проверка типов и неотрицательности.
* `RaceScore` — компоненты одной расы + `total`, `components`, `as_dict()`.
* `scores_from_turn(turn)`, `scores_from_vpadb(path, turn=None)`,
  `scores_from_rst(rst)` — чтение из VPA DB и RST через `bots.tools.vpadb` и
  `vgap_bot.rst.parse_rst`.
* `read_race_names(RACE.NM)` — имена 11 рас (VPA layout, offset 330, 20 байт).
* `parse_score_log(path)` и `check_against_score_log(races, rows)` — сверка с
  `score.log` (сопоставление по компонентам, без зависимости от сокращённых
  имён).
* `total_score`, `team_total(scores, races)` — сумма всех рас или набора рас
  одного бота.

CLI:

```
python -m bots.arena.score db clients/PL1_G1/VPA4.DB
python -m bots.arena.score db VPA4.DB --turn 43 --json
python -m bots.arena.score rst games/G1/player4.rst
python -m bots.arena.score check VPA4.DB --score-log games/G1/score.log
```

## 4. Сверка с реальными данными

Проверено на `clients/PL1_G1/VPA*.DB` и текущих RST/`score.log` проекта.

### 4.1 VPA DB против RST

| База | Ход | RST | Совпало |
|---|---:|---|---:|
| `VPA4.DB` | 43 | `clients/PL4_G1/player4.rst` | 11/11 рас по компонентам |
| `VPA4.DB` | 63 | `games/G1/player4.rst` | 11/11 рас по компонентам |

То есть компоненты в заголовке `TURN` байт-в-байт равны `general.scores`
соответствующего RST.

### 4.2 VPA DB против `score.log`

`python -m bots.arena.score check clients/PL1_G1/VPA4.DB --score-log games/G1/score.log`
→ `OK (11/11 races matched)`, код возврата 0. Каждая строка `score.log`
совпала с итогом формулы по компонентам своей расы.

Примеры (G1, ход 63):

| Раса | Планеты | Базы | Боевые | Грузовые | Формула | `score.log` |
|---|---:|---:|---:|---:|---:|---:|
| Privateer | 5 | 3 | 49 | 6 | 50+360+490+6 = **906** | 906 |
| Lizard | 1 | 1 | 62 | 0 | 10+120+620 = **750** | 750 |
| Fed | 4 | 1 | 2 | 2 | 40+120+20+2 = **182** | 182 |

Сумма по 11 расам на этом ходу: **5944**.

Для `games/G2/score.log` все 11 строк также удовлетворяют формуле
(`row.score == row.computed`), хотя это другой набор компонентов.

### 4.3 Замечание об архиве RST

`clients/PL1_G1/RST-ARC/player1_*.DAT` — старые RST из прежней истории игры
(ходы 1, 104, 120, …), после сброса базы они не соответствуют текущим ходам
`VPA1.DB`. Это не расхождение формулы; текущие RST совпадают (см. 4.1).

## 5. Тесты

`tests/test_arena_score.py` (unittest, 27 тестов): формула и веса,
каждый компонент, комбинированный пример, отрицательные и нечисловые
значения, выбывшая раса, база 0, суммы по команде, чтение синтетических
VPA DB и минимального RST, `RACE.NM`, разбор и сверка `score.log`,
CLI и коды возврата.

Запуск:

```
python -m unittest tests.test_arena_score -v
```

## 6. Оговорки для арены

* Счёт отражает мощность (территория/флот/базы), а не качество решений.
* При 5 против 6 рас сумма смещена; нужен зеркальный матч и отчёт по
  среднему на расу (`bots/ARENA.md`).
* В матче суммировать только расы конкретного бота:
  `team_total(scores, races)`.
