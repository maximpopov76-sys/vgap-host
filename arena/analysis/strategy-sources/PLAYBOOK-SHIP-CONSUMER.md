# Playbook ship-logistics consumer (Stage 4E)

Дата: 2026-12-15. Статус: post-plan потребитель ship object targets
(`logistics.fuel_margin_pct`, `logistics.round_trip_when_no_refuel`),
opt-in enforce; default `off`/`shadow` не меняются. A/B не проводился.
PHost/JEV матчи не запускались (только архивный replay s6004).

## Зачем post-plan

`PB-GEN-LOG-001/002` зависят от `target_is_planet`/`target_has_fuel`, а эти
фичи считаются по `ShipTask` (цель корабля). Pre-plan enforce запускается
до планирования (`tasks=()`), поэтому правила честно уходили в
`unresolved`. Значения `logistics.*` влияют на топливную загрузку уже
спланированной задачи (`0x0B` + парный `0x19`), поэтому их место — после
`plan_military`, когда известны реальные задачи, warp и топливный бюджет.

## Как устроено

```
PlayerBot._plan:
  run_enforce(..., save_state=False)   # pre-plan: globals + planet objects
  plan_economy / plan_military
  run_enforce_post_plan(world, military.tasks, outcome=enforce)
  build_commands(turn)                 # уже с изменёнными задачами
```

- Pre-plan проход по-прежнему применяет глобальные targets и
  `planet:<id>:defense.dp_mode`, но **не сохраняет** state book
  (`save_state=False` из `PlayerBot`): вычисление без задач могло бы
  деактивировать task-зависимое правило, и его cooldown заблокировал бы
  повторную активацию в том же ходу. Прямой вызов `run_enforce` без
  post-plan сохраняет книгу как раньше (`save_state=True` по умолчанию).
- Post-plan проход (`playbook_enforce.run_enforce_post_plan`) загружает
  книгу с диска (состояние прошлого хода), делает `RuleEngine.step` с
  реальным списком `ShipTask`, применяет ship-политику и сохраняет
  итоговое состояние. Семантика same-turn в движке не даёт правилу
  посчитаться дважды.

## Что реализовано

- `vgap_bot/military.py`:
  - `apply_ship_fuel_policies(world, tasks, policies) -> (tasks, outcomes)`:
    `policies: ship_id -> {margin_pct: int, round_trip: bool}`. Меняется
    только движущаяся задача (`speed > 0`, есть `waypoint`, расстояние > 1)
    с парной планетной загрузкой топлива (`load[0x0B]` + `planet_load[0x19]`
    + `load_planet`). Пересчёт:
    - `one_way = fuel_usage(ship, distance, warp)`;
    - `margin = ceil(one_way * margin_pct / 100)` (минимум 1 kt при > 0);
    - `desired = one_way + margin + (one_way if round_trip else 0)`, не выше
      бака и не ниже того, что уже на борту;
    - загрузка ограничена тем, что планета реально может отдать: прежняя
      выданная часть + остаток сверх `FUEL_PLANET_RESERVE` (резерв
      снимается для сухого корабля), не выше свободного места в баке;
    - парный планетный приказ поддерживается в балансе:
      `planet_load[0x19] = old_planet_left - (new_fuel - old_fuel)`.
  - Корабли с ship-to-ship передачей (`fuel_target`/`fuel_give`) и задачи
    без парной загрузки пропускаются с причиной; исходная задача не
    мутируется (изменённая возвращается через `dataclasses.replace`).
- `vgap_bot/playbook_enforce.py`:
  - `apply_ship_policy(tasks, object_policy, *, world, winners, emitted_by,
    allowed_targets) -> (tasks, applied, skipped)`: whitelist
    `logistics.fuel_margin_pct` (int 0..100) и
    `logistics.round_trip_when_no_refuel` (bool) на `ship:<id>`; уважает
    `VGAP_PLAYBOOK_TARGETS`; неизвестные/невалидные значения и
    незапланированные корабли → `skipped` с причиной.
  - `run_enforce_post_plan(...) -> (tasks, decision)`: обновляет payload
    pre-plan `EnforceOutcome` финальной трассой (`fired`, `targets`,
    `object_targets`, …), заполняет `applied_ship`/`skipped_ship` и counts
    `applied_ship`/`ship_targets_skipped`; `post_plan_error` при сбое.
    Возвращает новую bookkeeping-`Decision` вместо pre-plan.
  - payload: `applied_ship` (object/target/old/new/changed/winner/
    emitted_by + `ship_id`, `task_id`, `old_fuel`, `new_fuel`, `desired`),
    `skipped_ship`, `post_plan_error`.
  - `_payload` больше не теряет pre-plan counts при `result is None`.
- `vgap_bot/player.py`: post-plan вызов сразу после `plan_military`; при
  успехе decision заменяется на финальный.

## Проверки

- `tests.test_playbook_enforce`:
  - `ShipFuelPolicyTests` — margin меняет загрузку и баланс планеты, старый
    task не мутирован; round_trip держит обратный путь; stationary-задача и
    задача без загрузки — skipped.
  - `ApplyShipPolicyTests` — apply по whitelist, invalid/unknown target,
    фильтр targets, корабль без задачи, non-ship объект игнорируется.
  - `PrePlanStateSaveTests` — `save_state=False` не пишет книгу, default
    пишет.
  - `PostPlanErrorTests` — битый bundle в post-plan: `post_plan_error`,
    задачи не изменены, fallback сохраняет pre-plan книгу.
- Архивный replay s6004 (раса 1, ходы 1–5, enforce): на ходу 5
  `ship:108` получает оба target'а от `PB-GEN-LOG-001`; загрузка
  31 → 27 kt с парным уменьшением планеты; ошибок хоста нет.
- Полный набор и `ruff` — см. `HANDOFF.md` (финальный прогон после
  последних правок).

## Ограничения / следующий шаг

- Политика меняет только объём загрузки, не warp и не waypoint.
- `round_trip` оценивает обратный путь тем же one-way расходом (как
  `plan_leg_fuel` для «way back»); масса на обратном плече может отличаться.
- Танкерные пары и tow не участвуют: их топливо балансируется между
  кораблями, а не с планетой.
- Остальные ship targets (например, `logistics.dry_streak_limit` на
  конкретном корабле) не потребляются: `skipped_ship` с причиной.
- A/B (off vs enforce с ship logistics) не запускался; default остаётся
  `off`. Следующий шаг — A/B на панели/пробах вместе с остальными
  whitelisted targets.
