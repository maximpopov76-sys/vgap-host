# ТЗ: минимальный инкремент TaskLedger/ShipIntent (C0+A1)

**Статус:** проектный документ следующего этапа. Код не меняется, матчи не запускаются.
**Ссылки на код:** текущая версия `vgap_bot/` в `/home/max/Coding/VPA/test_host`.

---

## 0. Решение

Делаем **совмещённый минимальный срез C0+A1**, а не чистый C и не полный A:

1. **Новый модуль `vgap_bot/task_ledger.py`** — персистентный `TaskLedger` с одной записью `ShipIntent` на корабль. Это и есть «чистый снимок» C: состояние корабля нормализуется в одну структуру вместо шести книг.
2. **Гейт только в трёх узлах конвейера:** `_dedupe_tasks` (`military.py:11370`), новый `reconcile` перед `_finalize_tasks` (`military.py:14196`) и `_finalize_tasks`/`build_commands` (`military.py:12418`, `player.py:1753`). Все 20 планировщиков остаются как есть.
3. **Rollout: `off → shadow → enforce`.** В shadow команды обязаны совпасть с baseline побайтно; enforce включает узкий набор инвариантов (§4).
4. **Книги не удаляем.** `RoleHistoryBook`, `ParkingBook`, `WaypointHistoryBook`, `FuelWaitBook`, `ScoutBook` продолжают писаться; ledger на первом инкременте имеет приоритет только при арбитраже намерения.
5. **Формулу топлива не меняем в первом инкременте.** `_task_fuel_budget` считает по правилу «туда + обратно − доступное на цели» и пишет в лог; жёстко проверяется только физическая невозможность `on_board < out`. Полное enforcement — инкремент 2.

Что **не** входит в инкремент: переписывание планировщиков, удаление старых книг, изменение `task_rank`, изменение `plan_leg_fuel`/`trip_fuel`, изменение allocator (`allocate_roles`), смена формата `summary`/`reason` без необходимости.

---

## 1. Почему именно так

| Вариант | Что даёт | Почему не первый |
|---|---|---|
| **C: чистый снимок/состояние** | Все факты о корабле в одном месте | Сам по себе не меняет поведение: распределённые книги уже являются снимком. Появится второе состояние без потребителя, дублирование и риск расхождения |
| **A: полный TaskLedger + переписать планировщики** | Единая модель задач | Слишком большой шаг: 20+ проходов, 14 410 строк `military.py`, 312 военных unit-тестов; конфликт с текущими FIX-механизмами |
| **C0+A1: ledger как снимок и как гейт на узких точках** | Снимок сразу имеет потребителя; поведение меняется управляемо | Выбран |

Факты из кода, которые обосновывают выбор:

- `ShipTask` (`military.py:1545-1611`) — frozen dataclass на один ход: нет `task_id`, `owner`, `deadline`, `status`, `outcome`, `fuel_budget`.
- `_dedupe_tasks` (`military.py:11370-11378`) — «last planner wins»: словарь `by_ship[task.ship_id] = task` без ранга и непрерывности.
- Пост-проходы (`military.py:14125-14195`) перетирают задачи после дедупликации: `rotate_parked_tasks`, `diversify_fleet`, `cap_waypoint_groups`, `escalate_fuel_waits`, `plan_fuel_tankers`, `plan_tanker_tows`, `stabilize_waypoint_history`, `enforce_waypoint_limit`, `credit_haul_tasks`, `fuel_load_tasks`, `plan_recycling`.
- `_finalize_tasks` (`military.py:12418-12482`) может обнулить `speed`/`waypoint` (`12455-12467`), не меняя `mission`/`target`/`reason`.
- Книги сохраняются в `plan_military` (`military.py:14199-14204`) **до** финальной арбитрации в `build_commands` (`player.py:1753-1895`).
- `build_commands` молча отдаёт корабль экономике: `overridden_military`/`overridden_economy` (`player.py:1790-1811`), альтернатива пишется только в лог (`1840-1895`).

Цифры проблемы (аудит cycle-04 и замер по архиву `s6004-t50-self-r1-11-std`):

- 277/352 кораблей имели 3+ «владельца» задачи;
- 171 корабль побывал и танкером, и idle;
- 59 % записей `speed=0` при `fuel>=1` (cycle-04); на `s6004` проба `zero_speed_with_fuel_pct` = **45.6 %** (3358/7371);
- 76 % смен роли не совпадают с `assigned_role` (cycle-04); на `s6004` `role_mismatch_pct` = **80.8 %**;
- 1005/1540 handoff заканчиваются hold; на `s6004` `handoff_to_hold_pct` = **73.4 %**, five-of-ten = 58.1 %;
- `deep_parked_count` = 64, `max_park_streak` = 42, `max_dry_streak` = 43, `tanker_wait_max` = 13, `write_off_count` = 0.

---

## 2. Схема данных

### 2.1 `ShipIntent`

Файл `vgap_bot/task_ledger.py`, без импорта `military.py` (только stdlib). Модель хранит данные, правила приходят колбэками из `military.py` (`facts_of`, `rank_of`, `resolve`).

```python
@dataclass
class ShipIntent:
    task_id: str                  # "T9-411-0118", стабилен, пока сегмент задачи жив
    ship_id: int
    owner: str                    # "combat" | "intercept" | "tanker" | "tow" | ...
    role: str                     # task.role (человеческая роль задачи)
    assigned_role: str            # RoleAssignment.role этого хода
    mission: int
    target_id: int
    target_kind: str              # "planet" | "ship" | "point" | ""
    waypoint: tuple[int, int] | None
    status: str                   # active | blocked | preempted | rotated | handoff | written_off | completed | recycled | released
    event: str                    # последний переход, "" если просто продолжение
    created_turn: int
    updated_turn: int
    deadline_turn: int
    attempts: int                 # ходов без прогресса (позиция/топливо/цель не менялись)
    pair_id: str                  # "P9-411-233" для танкерной/буксирной пары, иначе ""
    pair_role: str                # "giver" | "receiver" | "tug" | "towed" | ""
    tow_id: int
    fuel: "FuelBudget"
    reason: str
    preempted_by: str             # task_id победителя или "owner:<name>"
    prior_task_id: str
    prior_owner: str
    last_position: tuple[int, int] | None
    last_fuel: int
    history: list[dict]            # последние 8 переходов
```

`status` и `event` — фиксированные кортежи `STATUSES`/`EVENTS` в модуле. Неизвестное значение при чтении отбрасывается (как в `RoleHistoryBook.from_json`, `military.py:10025-10074`).

### 2.2 `FuelBudget`

```python
@dataclass
class FuelBudget:
    out: int          # сжечь на пути к цели при плановом warp
    back: int         # сжечь от цели до ближайшего топлива/своего мира (warp 2)
    available: int    # ожидаемое топливо на цели к прибытию
    reserve: int      # max(0, back - available)
    required: int     # out + reserve + margin
    margin: int       # 0 или надбавка (20 % для известной заправляемой цели)
    on_board: int
    load: int         # сколько догружаем этим ходом (load/planet_load/0x0B)
    source_planet_id: int
    basis: str        # known-surface | projected-mining | unknown-optimistic | dry
```

Правило (из `bots/STRATEGY-EARLY-GAME.md:52-60`, уточнено пользователем):

```
reserve  = max(0, back - available)
required = out + reserve + margin
```

Примеры:

| out | back | available на цели | reserve | required |
|---|---|---|---|---|
| 100 | 100 | 50 | 50 | **150** |
| 100 | 100 | 0 | 100 | **200** |
| 100 | 100 | 200 | 0 | **100** |

`available`:
- известная планета с топливом: `surface + min(core, fuel_mining_rate * eta)` — та же проекция, что в `plan_leg_fuel` (`military.py:2248-2258`);
- известная сухая: `0`, `basis="dry"`;
- нейтральная/неразведанная: `back` (оптимистично, 99 % поверхности), `basis="unknown-optimistic"`.

Это **отдельная новая функция** `_task_fuel_budget(world, task, ship)` рядом с `_return_reserve`/`_partial_move_fuel` (`military.py:11400-11431`). `plan_leg_fuel` (`military.py:2192-2309`) не меняется в инкременте 1.

### 2.3 `TaskLedger`

```python
@dataclass
class TaskLedger:
    version: int = 1
    turn: int = 0
    race: int = 0
    game_key: str = ""
    next_seq: int = 0
    ships: dict[int, ShipIntent] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    path: Path | None = None
    # только в памяти, не сохраняется:
    _baseline: dict[int, object] = field(default_factory=dict)
```

**Файл:** `.mp_player-intents-<race>.json` рядом с RST. Путь через существующий `race_state_path` (`military.py:8462-8480`), новое поле `MilitarySettings.intent_state_name` (`military.py:5359-5402`).

**Формат:** один JSON-объект, `sort_keys=True`, компактные сепараторы, без timestamp. Пример:

```json
{
  "version": 1,
  "turn": 47,
  "race": 9,
  "game_key": "9:5000x5000:home=88",
  "next_seq": 1204,
  "ships": {
    "411": {
      "task_id": "T9-411-0118",
      "ship_id": 411,
      "owner": "tanker",
      "role": "logistics",
      "assigned_role": "logistics",
      "mission": 11,
      "target_id": 233,
      "target_kind": "ship",
      "waypoint": [1203, 887],
      "status": "active",
      "event": "pair_assigned",
      "created_turn": 44,
      "updated_turn": 47,
      "deadline_turn": 49,
      "attempts": 0,
      "pair_id": "P9-411-233",
      "pair_role": "giver",
      "tow_id": 0,
      "fuel": {
        "out": 64, "back": 41, "available": 50, "reserve": 0,
        "required": 64, "margin": 0, "on_board": 30, "load": 34,
        "source_planet_id": 17, "basis": "known-surface"
      },
      "reason": "tanker run to #233: rendezvous in 2 turns",
      "preempted_by": "",
      "prior_task_id": "",
      "prior_owner": "",
      "last_position": [1203, 887],
      "last_fuel": 30,
      "history": [
        {"turn": 44, "event": "assigned", "owner": "tanker", "task_id": "T9-411-0118", "mission": 11, "target": 233, "waypoint": [1203, 887], "speed": 5},
        {"turn": 46, "event": "leg_advanced", "waypoint": [1203, 887], "speed": 5}
      ]
    }
  },
  "events": [
    {"turn": 47, "ship": 411, "event": "pair_assigned", "task_id": "T9-411-0118", "pair_id": "P9-411-233"}
  ]
}
```

Ограничения размера: `history` ≤ 8 на корабль, `events` ≤ 500 (ring). Для 350 кораблей файл ~200-400 КБ.

**Атомарная запись:** как `RoleHistoryBook.save` (`military.py:10092-10111`) — `.tmp` + `os.replace`, предыдущий файл в `.bak`. Чтение: основной файл, при ошибке `.bak`, при ошибке — пустой ledger.

### 2.4 Миграция старых книг и очистка

**Bootstrap (ledger отсутствует или битый):**

`TaskLedger.bootstrap(turn, race, legacy)` вызывается в `plan_military` после загрузки книг (`military.py:13778-13796`). `legacy` собирается из уже загруженных объектов:

| Книга | Что импортируем |
|---|---|
| `RoleHistoryBook` (`military.py:10010`) | `role`, `target_id`, `since`, `prior`, `flips` |
| `ParkingBook` (`military.py:10615`) | `key`, `turns`, `since`, `pin_*`, `avoid_points` |
| `WaypointHistoryBook` (`military.py:10437`) | `last`, `prior`, `hold_key`, `hold_until` |
| `FuelWaitBook` (`military.py:8232`) | `waits`, `tankers`/`targets`, `tanker_home`, `tanker_since` |
| `ScoutBook` (`military.py:10196`) | `target_id`, `mode`, `since`, `turns` |

Приоритет при конфликте: tanker pair > role history > parking > scout. Каждый импортированный intent получает `history[0] = {"event": "migrated", "source": "roles|parking|waypoints|fuel|scouts"}` и `origin` в history. `RouteBook` и `PhaseBook` в инкременте 1 не импортируются: RouteBook доступен позже (`expansion.py:2017-2019`), PhaseBook живёт в `strategy.py`. В ledger пишется `legacy_missing: ["routes", "phase"]`.

**Приоритет источников:** пока ledger существует, он главный для арбитража; книги продолжают читаться своими проходами. Это явно документируется в `MilitarySettings` и в `bots/REPLAY.md`.

**Очистка:**
- `game_key = f"{race}:{max_x}x{max_y}:home={min_owned_planet}"`. Несовпадение `game_key` или `turn < ledger.turn` → reset (новая игра в той же директории).
- Корабль исчез из RST: `event="released"`, запись удаляется через 1 ход.
- Нет owned-кораблей 3 хода подряд: файл сжимается до `{"version":1,"ships":{},"events":[]}`.
- Файлы не удаляем автоматически (как и остальные `.mp_player-*` книги); сжатие и reset достаточны. Ручная очистка — через удаление файла, документируется в README.

---

## 3. Точки встраивания

### 3.1 Карта правок

| Файл:строка | Что делаем |
|---|---|
| `military.py:57` | `from .task_ledger import FuelBudget, TaskLedger, ...` |
| `military.py:155-180` | рядом с `task_rank` добавить `task_owner(task)` и `task_is_deliberate(task)` |
| `military.py:1545-1611` | в конец `ShipTask` добавить `task_id: str = ""`, `owner: str = ""` (только два поля; остальное — в ledger) |
| `military.py:5359-5402` | `MilitarySettings`: `intent_mode: str = "off"`, `intent_state_name: str = ".mp_player-intents.json"`, `intent_hold_grace: int = 3`, `intent_pair_grace: int = 2` |
| `military.py:5406-5432` | `MilitaryPlan`: `ledger: TaskLedger | None = None` |
| `military.py:4656-5054` | `task_commands(..., ledger=None)`; после команд каждой задачи проставить `Decision.task` |
| `military.py:4612-4634` | `_arbitrate_tasks(tasks, ledger=None)`; приоритет из ledger |
| `military.py:5345` | `task_commands(..., ledger=plan.ledger)` |
| `military.py:11370-11378` | `_dedupe_tasks(tasks, ledger=None)`; при ledger — `ledger.choose(...)` |
| `military.py:11400-11431` | после `_partial_move_fuel` добавить `_task_fuel_budget` |
| `military.py:11549-11576` | после `_is_parked_task` добавить `_hold_is_justified` |
| `military.py:11597-11834` | рядом `_rotation_task` добавить `_resolve_stall` |
| `military.py:12418-12482` | `_finalize_tasks(..., ledger=None)`; запись каждого изменения speed/waypoint |
| `military.py:13778-13796` | загрузка ledger (после ParkingBook) |
| `military.py:13955-13968` | после `assignments = allocate_roles(...)` вызвать `ledger.begin_turn(world, assignments)` |
| `military.py:14121` | `_dedupe_tasks(tasks, ledger=ledger)` |
| `military.py:14195-14196` | перед `_finalize_tasks` вызвать `ledger.reconcile(...)` |
| `military.py:14196-14198` | `_finalize_tasks(..., ledger=ledger)` |
| `military.py:14226-14241` | `MilitaryPlan(..., ledger=ledger)` |
| `player.py:1753-1895` | `ledger = plan.military.ledger`; запись preemption экономикой и release |
| `player.py:1243-1499` | `_merge_planet_cargo` уважает pair-резервацию топлива |
| `player.py:1636-1708` | `turn_summary`: агрегат ledger в `Decision.task` |
| `player.py:1898-1958` | `ensure_command_decisions`: task-метаданные для «забытых» команд |
| `player.py:2416-2422` | сохранить ledger после `build_commands` и решений, рядом с RouteBook |

### 3.2 Порядок в `plan_military`

Текущий порядок (`military.py:13742-14241`) сохраняется. Добавляются только:

```
load books (13778-13796)
+ ledger = TaskLedger.load(intent_state_path(world, settings))
+ ledger.bootstrap_from_books(...)  если ledger пуст

allocate_roles (13955)
+ ledger.begin_turn(world, assignments, turn=world.turn)

assign_tasks ... expansion_tasks (13979-14117)

_dedupe_tasks (14121)
+ внутри: ledger.choose(...) → task_id/owner, baseline

rotate ... plan_recycling (14125-14195)

+ tasks = ledger.reconcile(
+     world, tasks,
+     facts_of=lambda task: _ledger_facts(world, task),
+     resolve=lambda task, intent: _resolve_stall(world, task, intent),
+     turn=world.turn,
+ )

_finalize_tasks (14196)
+ внутри: ledger.record_finalize(...)

save books (14199-14204)   # ledger здесь НЕ сохраняется

build_commands (player.py:2409)
_merge_planet_cargo (player.py:1839)
turn_summary (player.py:2416)
+ ledger.save()            # player.py:2416-2422
```

Причина: книги сохраняются до финальной арбитрации, поэтому ledger — единственная книга, которая сохраняется **после** фактических команд. Это прямо закрывает расхождение «книга говорит одно, TRN другое».

### 3.3 `_dedupe_tasks`: алгоритм

Без ledger — текущее поведение (`11370-11378`). С ledger:

```
группы по ship_id, порядок первого появления
для каждой группы:
    кандидаты = все задачи, с фактами:
        owner, priority (таблица 3.6), rank=task_rank, deliberate, continuity
    ключ = (deliberate, owner_priority, rank, matches_prior, index)
    winner = max(кандидаты, key=ключ)
    ledger.claim(winner, losers) -> winner с task_id/owner
```

Правило `deliberate`: задача «настоящая», если `speed > 0 или waypoint != None`, или `_hold_is_justified(...)`, или есть cargo/fuel/pair/tow/special/colonize. Это сохраняет текущую логику `idle_tasks`, который заменяет только застрявшие стационарные задачи (`military.py:6621-6652`), и не даёт idle перетереть реальную работу, даже если у idle ниже приоритет.

`ledger.claim`:
- если intent для корабля отсутствует → новый `task_id`, `event="assigned"`;
- если `(owner, mission, target_id, pair_id, tow_id)` совпадает с prior → тот же `task_id`, `event=""` или `leg_advanced` при смене waypoint;
- иначе новый `task_id`, `event="preempted"`, `prior_task_id`, `prior_owner`, `preempted_by` = новый task_id;
- проигравшие сохраняются в `events` как `contended` с owner/priority/reason (это даёт метрику «3+ владельца»).

### 3.4 `reconcile`: перехват перетирания

Вход: финальный список после пост-проходов. Для каждого корабля:

1. `baseline = ledger._baseline.get(ship_id)` (задача после `_dedupe_tasks`).
2. `final = by_ship.get(ship_id)`.
3. Если `final is None`: если baseline был активен и корабль жив → `dropped`; в enforce восстановить baseline. Если корабль исчез → `released`.
4. Если `final` эквивалентен baseline по `(mission, target, waypoint, speed, owner)` → продолжение, обновить attempts.
5. Если изменился только waypoint при той же цели → `leg_advanced`, принять.
6. Если изменился target/mission:
   - target больше не существует/не наш (планета захвачена, корабль уничтожен) → `completed`, принять;
   - событие `rotated`/`handoff` и новый target/waypoint отличается → принять, поставить deadline;
   - новый owner имеет больший priority или `preempted` с валидной причиной → принять;
   - иначе → `mutation`/`downgrade`.
7. Если `final` — hold (`speed=0`, `waypoint=None`) при `fuel>=1`:
   - `_hold_is_justified` → принять, `event="blocked"` при недостижимой цели, deadline;
   - иначе → `hold_unjustified`.
8. Для pair/tow: сверить вторую сторону.
9. Для violation:
   - `shadow`: записать событие, но принять final (поведение не меняется);
   - `enforce`: восстановить baseline, если он был deliberate; иначе `_resolve_stall`; pair split → отменить обе стороны.

После обработки обновить intent полями принятой задачи, attempts, deadline, history.

### 3.5 `_finalize_tasks`

Сейчас (`12418-12482`):
- при `speed > 0` и `ship.eleN < 1` (кроме tow) скорость обнуляется (`12441-12454`);
- при `speed <= 0` обнуляются speed и waypoint (`12455-12457`);
- `clear_waypoint` ставится, если в RST есть старый waypoint (`12458`);
- добавляются `fuel`, `assigned_role`, `situation`, роль в reason (`12459-12481`).

Инкремент 1:
- сигнатура `_finalize_tasks(..., ledger=None)`;
- **mission и target не меняются никогда**;
- если speed/waypoint меняются, вызывается `ledger.record_finalize(ship_id, field, old, new, why)`;
- если `speed` обнуляется при `fuel >= 1` и hold не оправдан → задача помечается `status="blocked"`, `deadline_turn = turn + intent_hold_grace`, в reason добавляется `"; ledger: hold without a task, deadline turn N"`;
- если `fuel < 1` → reason дополняется `"; hold: no fuel for the leg"` (сейчас reason молчит);
- при `clear_waypoint` reason дополняется `"; stale waypoint cleared at warp 0"`.

### 3.6 `task_commands` и `_arbitrate_tasks`

`task_commands` (`4656-5054`):
- параметр `ledger=None`;
- в начале цикла по задачам: `meta = ledger.task_record(task.ship_id) if ledger else {}`;
- после `_record`-вызовов для задачи: `for decision in decisions[start:]: decision.task = meta` — один блок на задачу, без правок 15 вызовов `_record`;
- `_arbitrate_tasks(tasks, ledger=ledger)` использует тот же ключ приоритета; проигравшие попадают в `alternatives` с `task_id`/`owner` (`_lost_task_alternative`, `4637-4653`).

### 3.7 `build_commands` и `_merge_planet_cargo`

`build_commands` (`player.py:1753-1895`):
- `ledger = getattr(plan.military, "ledger", None)`;
- в блоке `1790-1811`, когда экономика выигрывает у military hold:
  `ledger.preempt(ship_id, by="economy", task_id=task.task_id, turn=turn)`;
- после `_merge_planet_cargo`:
  - собрать `economy_ship_ids` из команд; для intent с `owner="economy"` и отсутствующим кораблём → `ledger.release(...)`;
  - если economy-команда появилась без military-задачи → `ledger.claim_economy(...)` (нужно, чтобы idle не отобрал корабль обратно на следующем ходу).

`_merge_planet_cargo` (`player.py:1243-1499`):
- читает `plan.military.ledger`;
- при trim нагрузок (`1356+`) для корабля с `pair_id` резервирует `fuel.load` (танкер не должен остаться без топлива из-за общей планеты);
- не меняет mission/speed/waypoint (инвариант I7).

### 3.8 Таблица проходов и владения

Приоритеты (`OWNER_PRIORITY` в `task_ledger.py`) — политика. `task_rank` (`military.py:155-180`) — класс команды; при расхождении таблица главнее, это зафиксировано тестом.

| Приоритет | Owner | Кто производит |
|---|---|---|
| 100 | `combat` | `assign_tasks`, `stabilize_primary_enemies`, minelayer/sweeper кампании |
| 95 | `intercept` | `assign_tasks` (mission 8), allocator intercept |
| 90 | `tow` | `plan_tanker_tows` |
| 88 | `tanker` | `plan_fuel_tankers`, `fuel_load_tasks` |
| 80 | `hiss` | `hisss_tasks` |
| 75 | `first_wave` | `first_wave_tasks` |
| 70 | `colony` | `colony_tasks` |
| 65 | `expansion` | `expansion_tasks` |
| 60 | `logistics` | `credit_haul_tasks`, cargo |
| 55 | `scout` | `expansion_tasks`, `idle_tasks` |
| 50 | `defense` | `idle_tasks`, `_default_defense_task`, handoff |
| 45 | `economy` | `build_commands` (player.py) |
| 20 | `parking` | `rotate_parked_tasks`, garrison/sweep/reserve |
| 10 | `idle` | `idle_tasks` fallback |
| 5 | `recycle` | `plan_recycling` |

| Проход (строка) | Owner | Может менять | Не может менять |
|---|---|---|---|
| `allocate_roles` (12851, дважды) | allocator | `assignments` | задачи и команды |
| `plan_expansion` (13944) | expansion | резервации, expansion plan | TRN-задачи |
| `plan_campaigns` (13969) | combat | список кампаний | задачи |
| `assign_tasks` (13979, 2465) | combat | mission/target/waypoint/speed/fuel | чужую пару, цель без завершения |
| `colony_tasks` (13997, 5826) | colony | cargo/unload/colonize | combat, pair, first wave |
| `first_wave_tasks` (14011, 6442) | first_wave | load/unload/mission | pair, combat |
| `hisss_tasks` (14023, 5522; удаление 14036-40) | hiss | mission/target, cargo | pair/tow; перетирание только с событием |
| `idle_tasks` (14044, 6567) | idle/defense/scout | fallback mission/waypoint | moving/cargo/pair/combat |
| `expansion_tasks` (14108, 7482) | expansion | cargo/fuel route | combat, pair, hisss |
| `_dedupe_tasks` (14121, 11370) | arbiter | только выбор |
| `rotate_parked_tasks` (14125, 11835) | parking | parked role/target/waypoint/speed, pin | нехе, непаркованные; тот же point без deadline |
| `diversify_fleet` (14133, 12087) | defense/scout | split mission/speed/waypoint | pair, combat target |
| `cap_waypoint_groups` (14134, 12214) | capacity | waypoint/speed | понижение mission в hold без топлива |
| `escalate_fuel_waits` (14135, 8491) | fuel | retarget dry wait, write-off | towed, pair, не ждущих |
| `plan_fuel_tankers` (14146, 8857) | tanker | pair assign/replace hold/explore/wait | cargo/combat/special; одну сторону пары |
| `plan_tanker_tows` (14147, 9470) | tow | tow/pair | pair tanker; бросить tow без release |
| `stabilize_primary_enemies` (14150, 9926) | combat | только `enemy` | mission/target/waypoint/speed |
| `stabilize_waypoint_history` (14153, 10903) + `_pingpong_handoff` (10865) | defense | ban/hold/handoff, deadline | handoff в тот же point |
| `drop_banned_scout_targets` (14157, 11152) | scout | scout target | mission |
| `enforce_waypoint_limit` (14161, 12401) | capacity | waypoint/speed | hold без топлива |
| `credit_haul_tasks` (14164, 8059) | logistics | добавить cargo task | higher priority |
| `fuel_load_tasks` (14167, 7940) | fuel | load/planet_load у mission-11 hold | mission/target |
| `plan_recycling` (14170, 11976) | recycle | удалить задачу | сторону пары |
| `_finalize_tasks` (14196, 12418) | finalizer | fuel/role/situation, clear waypoint при speed 0 | mission/target |
| `task_commands`/`_arbitrate_tasks` (4656/4612) | encoder | только выбор |
| `build_commands` (player.py:1753) | economy | взять hold ≤ cargo, alchemy | pair/combat/cargo без события |
| `_merge_planet_cargo` (player.py:1243) | cargo merge | планетные cargo-ордера | ship mission/speed/waypoint |

---

## 4. Инварианты первого инкремента

| ID | Инвариант | Где проверяется | При нарушении |
|---|---|---|---|
| **I1** | Одна активная задача на корабль | `TaskLedger.to_json`; `build_commands` — счётчик кодов `0x02/0x03/0x04` на ship_id | Отклонить дубль (оставить высший приоритет), событие `duplicate_task`; в enforce лишняя команда не пишется |
| **I2** | `task_id`/`owner` стабильны, меняются только с событием и `prior_task_id` | `reconcile`, `task_commands` | Оставить прежний id, событие `task_id_reuse`; в enforce новый сегмент отклоняется |
| **I3** | Нет hold при `fuel>=1` без причины/дедлайна | `_hold_is_justified` в `reconcile` и `_finalize_tasks` | enforce: `_resolve_stall` (заправка/перелёт к своему миру/defense) или `blocked` + deadline; shadow: событие `hold_unjustified` |
| **I4** | Топливный бюджет посчитан и проверен | `_task_fuel_budget` в `reconcile` | `required != out+reserve+margin` или `on_board+load < required` → `fuel_short`; жёсткое `on_board < out` → понизить warp/очистить waypoint существующим `_travel_warp`; в инкременте 1 reserve-недостача только логируется |
| **I5** | Танкерная/буксирная пара атомарна | `reconcile` (обе стороны), `_merge_planet_cargo` | enforce: отменить обе стороны через `cancel_pair`-эквивалент (`military.py:8907-8934`), событие `pair_split`; одну сторону не оставлять |
| **I6** | Rotation/handoff меняют цель или срок | hook в `rotate_parked_tasks`, `stabilize_waypoint_history` | Если target/waypoint те же при hold → `rotation_no_exit`, deadline `turn+1`; enforce: `_resolve_stall` или явный `blocked` |
| **I7** | Финализатор/экономика не меняют mission/speed/waypoint молча | `_finalize_tasks`, `build_commands` | Финализатор: reason-суффикс + `blocked`; экономика без записи → отклонить override, оставить military, событие `economy_preempt_unrecorded` |
| **I8** | Reason соответствует фактической задаче | `task_commands` перед записью Decision | Добавить `; ledger-check: <mismatch>`, событие `reason_mismatch`; задачу не менять |

Машинные проверки I1-I8 реализуются в `TaskLedger.verify(...)` и в тестах; формат событий один и тот же в ledger и в `Decision.task`.

---

## 5. Совместимость и rollout

**Флаг:** `MilitarySettings.intent_mode` ∈ `off | shadow | enforce`, default `off`. `plan_military` дополнительно читает `VGAP_INTENT_MODE` (для arena, где `_bot_env` наследует окружение, `bots/arena/run_match.py:835-840`) и CLI `--intent-mode` (`vgap_bot/cli.py:86-103,118-140`).

**Стадии:**

| Стадия | Что включено | Критерий прохода |
|---|---|---|
| `off` | ничего; 1393 теста и golden без изменений | — |
| `shadow` | ledger пишется, `Decision.task` пишется, задачи и команды не меняются | команды golden/baseline побайтно равны; все новые пробы посчитаны |
| `enforce` | I1-I3, I5-I6 + I4 (только `on_board < out`), I7/I8 логируются | пороги §7 |

**Старые книги:** при отсутствии ledger — bootstrap из пяти книг (§2.4). При наличии ledger — он главный для арбитража, книги остаются входами своих проходов. Это временное двойное состояние; каждая книга будет переведена на ledger отдельным инкрементом.

**Replay/golden:** `bot_replay` уже изолирует `.mp_player-*` в `state/in` (`bots/tools/bot_replay.py:535-575`), ledger подхватится автоматически. В shadow меняется только `decisions_sha256` (добавлено поле `task`), `commands_sha256` обязаны совпасть. В enforce меняются оба; golden обновляется через `--update` после построчного diff. `bots/REPLAY.md` дополняется именем ledger-книги.

---

## 6. Decision log

### 6.1 Поле `Decision.task`

`decisions.py:175-201`:

```python
task: dict = field(default_factory=dict)
```

Словарь (все ключи опциональны, неизвестные сохраняются):

```
task_id, owner, status, event,
prior_task_id, prior_owner, preempted_by,
deadline_turn, assigned_role, pair_id,
fuel_budget: {out, back, available, reserve, required, on_board, load}
```

`Decision.validate` (`215-280`): если `task` непустой — это dict; строковые ключи `task_id/owner/status/event` должны быть строками; `fuel_budget` — dict с int-значениями; ошибка `DecisionError` иначе.
`Decision.to_dict` (`282-301`): `task` добавляется только если непустой. Существующий тест формы (`tests/test_decisions.py:119-137`) не меняется: `make_decision()` без task даёт прежний список ключей.
`decision_for_command` (`304-342`): новый kwarg `task: dict | None = None`.
`repeat_signature` (`345-361`): **не меняется**; task не входит в сигнатуру повторов. Если статус меняется, меняется reason (суффикс ledger), поэтому повтор не схлопывается.
`decision_digest.signature` (`bots/tools/decision_digest.py:127-150`): task не входит; добавляем тест «две записи, отличающиеся только task, попадают в одну группу».

### 6.2 События жизненного цикла

Пишутся в `Decision.task.event` на командах `mission`/`speed`/`waypoint` (и на экономической команде, если military перетёрт):

`assigned`, `preempted`, `rotated`, `handoff`, `written_off`, `blocked`, `expired`, `completed`, `recycled`, `released`, `pair_assigned`, `pair_cancelled`, `tow_assigned`, `tow_released`, `fuel_short`, `pair_split`, `hold_unjustified`, `rotation_no_exit`, `reason_mismatch`, `duplicate_task`, `task_id_reuse`.

`turn_summary` (`player.py:1636-1708`) получает агрегат `Decision.task`:

```json
{"active": 320, "blocked": 4, "preempted": 12, "rotated": 3,
 "handoff": 2, "written_off": 0, "completed": 5, "released": 1,
 "violations": {"hold_unjustified": 7, "pair_split": 0, "fuel_short": 11}}
```

Это даёт пробам per-turn census даже для кораблей без команд.

### 6.3 Новые пробы

В `bots/tools/pattern_probes.py` (спецификации — `155-241`, реестр — `1193`):

| Проба | Определение | Fallback для старых логов |
|---|---|---|
| `intent_owner_churn_pct` | доля кораблей с 3+ различными `task.owner` | regex `_TASK_ROLE_RE` (`pattern_probes.py:106`) по summary |
| `tanker_idle_overlap_pct` | доля кораблей с owner `tanker` и `idle/parking` | ключевые слова reason |
| `hold_with_fuel_unjustified_pct` | доля hold-записей при fuel>=1 без `deadline`/оправдания | reason-шаблоны |
| `preempt_to_hold_pct` | доля `preempted`, где новая задача hold | reason «handing the task…» |
| `rotation_same_point_pct` | доля `rotated`, где точка не изменилась | RST позиции |
| `task_id_reuse_violations` | смены task_id без `prior_task_id` | 0 при отсутствии данных |
| `tanker_pair_split_count` | пары, где одна сторона потеряна | fuel-команды TRN |
| `fuel_budget_short_pct` | движущиеся задачи с `on_board+load < required` | пропуск (missing) |
| `blocked_without_deadline_count` | `status=blocked` без `deadline_turn` | reason |

В `arena/analysis/patterns.json` добавляется паттерн:

```json
{
  "id": "intent-churn",
  "title": "Одна задача ходит между владельцами и заканчивается hold",
  "root_mechanism": "у ShipTask нет идентичности/владельца/срока, _dedupe_tasks последним выигрывает, пост-проходы и финализатор перетирают задачу без события",
  "probes": ["intent_owner_churn_pct", "tanker_idle_overlap_pct",
             "hold_with_fuel_unjustified_pct", "preempt_to_hold_pct",
             "rotation_same_point_pct", "task_id_reuse_violations",
             "tanker_pair_split_count", "blocked_without_deadline_count"],
  "threshold": [
    {"probe": "intent_owner_churn_pct", "op": "<=", "value": 25},
    {"probe": "tanker_idle_overlap_pct", "op": "<=", "value": 5},
    {"probe": "task_id_reuse_violations", "op": "<=", "value": 0},
    {"probe": "tanker_pair_split_count", "op": "<=", "value": 0},
    {"probe": "blocked_without_deadline_count", "op": "<=", "value": 0}
  ],
  "status": "open"
}
```

Существующие паттерны `fuel-dead-end`, `tanker-pair-terminal`, `rotation-no-exit`, `pingpong-handoff-hold` получают новые пробы (`hold_with_fuel_unjustified_pct`, `preempt_to_hold_pct`, `tanker_pair_split_count`, `rotation_same_point_pct`) без изменения старых порогов.

---

## 7. Тестирование и приёмка

### 7.1 Unit/property

| Файл | Что покрывает |
|---|---|
| `tests/test_task_ledger.py` (новый) | roundtrip/version/`.bak`; bootstrap из каждой книги; приоритет ledger над книгами; prune/reset/game_key/history caps; lifecycle task_id (assign/continue/leg/preempt/rotate/handoff/reuse); таблица приоритетов; hold-матрица; fuel-формула (100/100/50→150, 100/100/0→200, 100/100/200→100); pair atomic/tow release; deadline/attempts/expiry; детерминированный JSON (два прогона байт-идентичны) |
| `tests/test_bot_military.py` (+ ~12) | `_dedupe_tasks` без ledger = старое; shadow = тот же winner + task_id; enforce: stationary combat vs moving idle; hisss vs cargo; `_finalize_tasks` не меняет mission/target, blocked с reason/deadline; `plan_military` в трёх режимах; fuel quote по топливу цели; pair split cancel |
| `tests/test_decisions.py` (+ ~6) | task опционален; прежняя форма `to_dict`; task пишется/валидируется; repeat_signature игнорирует task; старый лог без task читается |
| `tests/test_decision_digest.py` (+1) | task-only различие не разбивает группу |
| `tests/test_pattern_probes.py` (+ ~10) | каждая новая проба на синтетическом `ProbeData`; fallback старого лога; `None` при отсутствии данных |
| `tests/test_intent_integration.py` (новый) | economy preemption/release; pair-резервация в `_merge_planet_cargo`; save после build_commands; агрегат turn_summary |
| `tests/test_bot_replay.py` (+2) | golden shadow: `commands_sha256` равны; ledger в state; повторный replay детерминирован |
| PHost e2e (+1) | 5 ходов enforce на малом seed: нет Red Alert, у каждого корабля ≤1 mission/speed/waypoint |

Property-тест без hypothesis: `random.Random(1234)` генерирует 500 последовательностей задач с owner/rank/pair/fuel; после каждого `choose/reconcile` проверяются I1, I2, I4, I5, детерминизм.

### 7.2 Archive replay

| Сценарий | Почему | Что смотреть |
|---|---|---|
| `s6004 R9 T43-50` (golden `arena/golden/s6004-r9-t43-50`) | dry fleet/tanker, худшие ходы cycle-04 | shadow: команды не изменились; enforce: нет handoff→hold, танкерная пара не разорвана |
| `s6004 R4 T30-50` | ship#154: park streak 40 | deep park не растёт; у hold есть deadline/blocked reason |
| `s6004 R6 T25-45` | ship#428: tanker wait 13 | пара доставляет или отменяется с причиной; нет tanker+idle у одного корабля |
| `s6004 R9 T30-45` | handoff/pingpong, ship#484 park 42 | `handoff_to_hold_pct` вниз; нет re-armed на ту же пару |
| `s6004 R1-R11 полностью` | общий diff | в shadow 0 command-diff; в enforce — построчный разбор |

### 7.3 Пробы и пороги

Baseline — `s6004` (измерено сейчас; в скобках аудит cycle-04, если число другое).

| Проба | Baseline | Порог закрытия |
|---|---|---|
| `dry_fleet_pct` | 26.3 | ≤ 20 |
| `max_dry_streak` | 43 | ≤ 10 |
| `deep_parked_count` | 64 | ≤ 10 |
| `max_park_streak` | 42 | ≤ 20 |
| `zero_speed_with_fuel_pct` | 45.6 (59 %) | ≤ 20 |
| `tanker_wait_max` | 13 | ≤ 3 |
| `handoff_to_hold_pct` | 73.4 (64 %) | ≤ 20 |
| `role_mismatch_pct` | 80.8 (76 %) | ≤ 30 |
| `intent_owner_churn_pct` | 49.4 (proxy) | ≤ 25 |
| `tanker_idle_overlap_pct` | 55.0 (proxy) | ≤ 5 |
| `task_id_reuse_violations` | нет данных | = 0 |
| `tanker_pair_split_count` | нет данных | = 0 |
| `blocked_without_deadline_count` | нет данных | = 0 |
| `preempt_to_hold_pct` | нет данных | ≤ 20 |
| `rotation_same_point_pct` | нет данных | ≤ 10 |
| `fuel_budget_short_pct` | нет данных | report-only в inc1; ≤ 5 в inc2 |

### 7.4 Когда инкремент принят

**Shadow-приёмка (обязательна):**
1. command hashes golden `s6004-r9-t43-50` не изменились; diff decisions содержит только добавленное поле `task`;
2. на 5-seed панели (например, 6001-6005, 50 ходов) ноль command-diff против baseline;
3. новые пробы посчитаны минимум для 95 % ship-turn записей;
4. ledger детерминирован: два replay одного диапазона байт-идентичны.

**Enforce-приёмка:**
5. жёсткие инварианты: `task_id_reuse_violations=0`, `tanker_pair_split_count=0`, `blocked_without_deadline_count=0`;
6. минимум 4 из 7 целевых проб улучшились не менее чем на 50 % относительно baseline, ни одна не ухудшилась более чем на 10 % относительно шума;
7. `intent_owner_churn_pct ≤ 25`, `tanker_idle_overlap_pct ≤ 5`;
8. панельный score delta ≥ −1 % от baseline, ни одна раса не потеряла более 5 очков сверх шума;
9. ни один смежный механизм не «переехал»: если улучшился `handoff_to_hold_pct`, но вырос `tanker_wait_max` или `deep_parked_count` — не принято; если улучшился `deep_parked_count`, но вырос `zero_speed_with_fuel_pct` — не принято.

**Паттерн закрыт** только когда выполнены все пороги `patterns.json` для `fuel-dead-end`, `tanker-pair-terminal`, `rotation-no-exit`, `pingpong-handoff-hold`, `intent-churn`.

---

## 8. Декомпозиция, риски, объём

### 8.1 Задачи для субагентов

Правило: один агент на файл; `military.py` правит только T3.

| # | Агент | Файлы | Зависит от | Результат |
|---|---|---|---|---|
| T1 | `ledger-core` | `vgap_bot/task_ledger.py`, `tests/test_task_ledger.py` | — | модель, load/save/prune/bootstrap, choose/capture/reconcile (generic callbacks), тесты |
| T2 | `decision-schema` | `vgap_bot/decisions.py`, `tests/test_decisions.py`, `tests/test_decision_digest.py` | T1 (ключи task) | `Decision.task`, валидация, `to_dict`, `decision_for_command`, тест digest |
| T3 | `military-wiring` | `vgap_bot/military.py`, `tests/test_bot_military.py` | T1, T2 | `task_owner`, `_task_fuel_budget`, `_hold_is_justified`, `_resolve_stall`, `_dedupe_tasks`, `_finalize_tasks`, `task_commands`, `plan_military`, тесты |
| T4 | `player-wiring` | `vgap_bot/player.py`, `tests/test_intent_integration.py` | T3 | economy preemption/release, pair reservation, late save, turn summary |
| T5 | `probes-registry` | `bots/tools/pattern_probes.py`, `arena/analysis/patterns.json`, `tests/test_pattern_probes.py` | T2, T4 (семантика событий) | 9 новых проб, паттерн `intent-churn`, тесты |
| T6 | `cli-config` | `vgap_bot/cli.py`, `tests/test_intent_cli.py` | T3 | `--intent-mode`, env `VGAP_INTENT_MODE`, документация |
| T7 | `replay-golden` | `bots/tools/bot_replay.py` (если нужно), `bots/REPLAY.md`, `arena/golden/s6004-r9-t43-50/expected.json`, `tests/test_bot_replay.py` | T3, T4, T6 | replay с ledger, обновлённый golden, проверка command hashes |
| T8 | `panel-report` | `arena/analysis/...` (новый отчёт), без правки кода | все | baseline/candidate панель, парные дельты, чек-лист §7.4 |

Порядок: T1 → T2 → T3 → T4 → T5/T6 → T7 → T8. T2 может идти параллельно T1 после фиксации имён полей. T5 может идти параллельно T4 после T3, но значения проб финализируются после T4.

### 8.2 Риски

| Риск | Вероятность | Смягчение |
|---|---|---|
| Поведенческий дрейф при enforce | высокая | shadow-стадия, command-hash gate, панель |
| Конфликт правок в `military.py` | высокая | только T3; интерфейс из этого ТЗ фиксирован |
| Потеря cargo-полей при восстановлении intent | средняя | baseline хранится в памяти как полный `ShipTask`; на диск пишется только сводка |
| Разрыв пары и потеря топлива | средняя | `cancel_pair` для обеих сторон; PHost e2e |
| Старые книги противоречат ledger | средняя | явный приоритет, bootstrap, dual-write; книги не удаляются |
| Недетерминизм replay | средняя | нет timestamp/random; sorted iteration; task_id из `next_seq` |
| Рост файла состояния | низкая | history 8, events 500, prune |
| Тесты на точные reason ломаются | средняя | reason-суффиксы шаблонные; пробы считают числа, не строки |
| `task_rank` и owner priority расходятся | средняя | таблица приоритетов + тест на монотонность и документированное исключение hisss |
| Economy забирает корабль и он возвращается к idle | средняя | persist `owner=economy` до release |

### 8.3 Оценка объёма

| Часть | Ориентир |
|---|---|
| `task_ledger.py` | ~550-700 строк |
| правки `military.py` | ~200-250 строк |
| правки `player.py` | ~60 строк |
| правки `decisions.py` | ~40 строк |
| пробы + реестр | ~180 строк |
| тесты | ~700-900 строк |
| **Итого** | **~1700-2100 строк, 5-7 субагентских прогонов** |

Инкремент 2 (после панели): перевод `plan_leg_fuel` на формулу §2.2, enforcement `fuel_budget_short_pct`, retirement `ParkingBook`/`WaypointHistoryBook` в ledger.
