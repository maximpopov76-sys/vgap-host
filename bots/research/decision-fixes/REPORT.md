# FIX-BATCH-2: исправления бота по агрегированному анализу логов

Дата: 2026-12-12. Задача из `fixes_to_bot_orch.md` (Батч 2), источник чисел
«до»: `bots/research/decision-analysis/REPORT.md` (54 737 записей, G1).

Затронутый код: `vgap_bot/military.py`, `vgap_bot/player.py`.
Тесты: `tests/test_bot_military.py`, `tests/test_decisions.py`.

## 1. Что исправлено

### 1.1 Waypoint при speed 0

- `_finalize_tasks` (перед сборкой плана) гарантирует: если `speed <= 0`,
  то `waypoint = None`. Больше ни один приказ не уходит с целью и нулевой
  скоростью.
- Если у корабля в RST остался старый waypoint, а ход 0, задача помечается
  `clear_waypoint` и `task_commands` пишет явный приказ `0x03 (0, 0)`:
  speed 0 сам по себе старый waypoint не очищает. В логе такой приказ имеет
  `inputs.waypoint = null`, чтобы анализатор не считал его «целью».
- `assign_tasks`: при `speed == 0` waypoint очищается; сухой корабль
  получает mission 11 (gather fuel) и идёт к ближайшей своей заправке, а не
  стоит с целью. Если топливо есть, но цели недостижимы, миссия кампании
  сохраняется, а waypoint убирается.
- `_travel_warp` больше не считает «бесплатный» ход при пустом баке:
  при `eleN < 1` возвращается 0 (иначе округление формулы PHost до 0
  выглядело как доступный warp 2).
- `colony_tasks`: если цель в той же точке (distance <= 1), waypoint не
  пишется.
- `ship_commands` (экономика): при hold и старом waypoint пишется очистка
  `0x03 (0, 0)`.

### 1.2 Не больше 3 кораблей на одну точку

- `cap_waypoint_groups`: группы по точным координатам waypoint; сверх
  лимита (`MAX_SHIPS_PER_WAYPOINT = 3`) корабли переназначаются на самую
  свободную свою планету, неизвестный сектор или отдельную патрульную точку.
  Сильные корабли остаются в точке первыми.
- Переназначение всегда легально: warp считается по формуле PHost; если
  ход невозможен, корабль либо заправляется, либо остаётся с очищенной
  целью. Грузовые приказы при смене миссии сбрасываются, чтобы не
  материализовать груз.

### 1.3 Диверсификация флота

- `diversify_fleet`: если все корабли расы с waypoint летят одним
  `(warp, mission)` и их >= 5, лидер с максимальным firepower остаётся,
  остальные получают роли по кругу: оборона своего мира, эскорт
  приоритетного грузовика, разведка другого сектора.
- Исключение: осознанная боевая группа с firepower-лидером (миссия
  kill/intercept и лидер минимум вдвое сильнее следующего) не
  разбивается.
- Последний предохранитель: если вектор всё ещё один, warps «расстаиваются»
  (лидер спешит, эскорты экономят топливо).

### 1.4 Логирование `inputs.fuel`, waypoint и speed

- `ShipTask` получил поле `fuel`; `_finalize_tasks` заполняет его из RST
  для каждого корабля. `task_commands` пишет `fuel` в `inputs` каждого
  приказа (speed, waypoint, mission, primary enemy, intercept, cargo,
  fcode, clear waypoint).
- `ship_commands` (hold/unload/fcode) тоже пишет `fuel`; safety net
  `ensure_command_decisions` добавляет `fuel/speed/waypoint` для
  необъяснённых корабельных приказов.

### 1.5 Альтернативы с `why_not`

- `mission_alternatives` даёт минимум один отвергнутый вариант для каждой
  миссии (gather fuel, Hissssss, colonize, kill/intercept, sweep, minelay,
  cloak, explore), `speed_alternatives` и `waypoint_alternatives` — для
  скорости и точки. `Decision.alternatives` теперь заполняется в
  `task_commands` и в hold/unload/fcode приказах экономики.

### 1.6 Дополнительно: Red Alert в `tests/test_bot_expansion`

- Воспроизведено: `SandboxExpansionTests` в `/tmp/opencode/expansion`,
  PHost: `WARNING: 540 credits materialized on planet 202!`,
  `player6.trn : Red Alert! Turn ignored.`
- Причина: в `expansion_tasks` остаток груза планеты вёлся раздельно
  (`remaining` для cargo, `fuel_left` для топлива), и каждый корабль
  считал «сколько можно взять» от начального запаса. Два грузовика взяли
  700 + 859 mc из 938 mc — 540 mc материализовались.
- Исправлено: единый счётчик `remaining[(planet, code)]` и функции
  `planet_available`/`planet_take`; каждый корабль берёт только то, что
  оставили предыдущие, топливо и груз учитываются вместе, Hissssss-резерв
  нейтрониума сохранён.
- Тест проходит: 10 ходов, 8 новых колоний, разброс скаутов 155°.

## 2. Числа анализатора

### 2.1 Весь G1 «до» и 3-ходовая песочница «после»

Корпуса разные (вся история G1 против свежих 3 ходов), поэтому это не
строгое сравнение, а проверка задания.

| Детектор | До (G1, 54 737) | После (3 хода, 3 630 записей) |
|---|---:|---:|
| `speed_zero_with_waypoint` | 356 | **0** |
| `crowded_waypoint` (макс. кораблей в точке) | 121 (10) | **0 (3)** |
| `single_vector_fleet` | 5 (макс. 7) | **0** |
| `fuel_not_logged` | 3 657 | **0** |
| `fuel_mission_without_fuel` | нельзя было проверить | **0** |
| `mission9_without_fuel` | нельзя было проверить | **0** |
| `missing_alternatives` | 43 240 (79 %) | 180 |
| `heuristic_only` | 6 623 | 520 |

Прямая проверка новых логов: 2 650 из 2 650 корабельных записей содержат
`inputs.fuel` (100 %), максимальная группа на waypoint — 3 корабля,
групп «один вектор» при >= 5 кораблях — 0.

Оставшиеся `missing_alternatives` (180) и `heuristic_only` (520) относятся
только к планетным/экономическим и стратегическим решениям
(`colonist_tax` 96, `factories` 36, `strategy` 30, `mines` 11,
`defense` 4, `native_tax` 3), а не к миссиям кораблей.

### 2.2 Честное сравнение на одном ходе (turn 63, 10 рас)

| Метрика | До | После |
|---|---:|---:|
| записей | 1 209 | 1 245 |
| `speed_zero_with_waypoint` | 8 | **0** |
| `crowded_waypoint` (макс.) | 1 (5) | **0** |
| `single_vector_fleet` | 0 | 0 |
| `fuel_not_logged` | 87 | **0** |
| `missing_alternatives` | 953 | 59 |
| `heuristic_only` | 160 | 169 |

`heuristic_only` не уменьшился: это планетные приказы (fcode, удержание
производства) и служебные записи; миссии кораблей теперь всегда имеют
внешний источник (`expert:E1`, `mech:fuel`, ...).

## 3. Песочница и тесты

Прогон для «после»:

```bash
# копия G1 -> /tmp/opencode/decfix (games/ только читается), 3 хода,
# 10 рас (2..11) + PHost; логи решений в /tmp/opencode/decfix-botlogs
python /tmp/opencode/run_decfix.py
python -m bots.tools.analyze_decisions /tmp/opencode/decfix-botlogs \
    --format both --out-dir /tmp/opencode/decfix-analysis
```

Host за 3 хода: без `Red Alert`, `Turn ignored` и `materialized`.

Полный набор:

```bash
python -m unittest discover -s tests
# Ran 809 tests ... OK (skipped=5)
```

`tests/test_bot_expansion.SandboxExpansionTests` (бывший Red Alert) входит
в этот прогон и проходит. Пропуски: 5 интеграционных тестов, требующих
внешних данных/переменных окружения (арена, реальный TRN клиента,
G1 dry-run, VPA-базы), как и до правок.

## 4. Ограничения

- `single_vector_fleet` исчезает для обычных флотов, но осознанная боевая
  группа с firepower-лидером может остаться одним вектором (по заданию
  это допустимо).
- Кэп waypoint'ов ограничивает и боевые группы (задание требует <= 3),
  поэтому крупный бой собирается не более 3 кораблями в одной точке.
- Альтернативы добавлены к корабельным приказам; планетные решения
  (налоги, производство) по-прежнему без них и остаются в
  `missing_alternatives`.
