# Playbook object-target consumer (Stage 4C)

Дата: 2026-12-15. Статус: первый потребитель object targets реализован (только
`defense.dp_mode` на планетах), opt-in enforce; default `off`/`shadow` не
меняются. A/B не проводился. PHost/JEV матчи не запускались.

## Что реализовано

- `vgap_bot/economy.py`:
  - `EconomySettings.planet_dp_mode: dict[int, str] = field(default_factory=dict)` —
    per-planet object target (`planet:<id>`). Frozen dataclass, но `replace`
    шарит mapping: записывать только в копию (enforce делает копию).
  - `production_targets(...)` читает `settings.planet_dp_mode.get(planet.id)`:
    - `"minimum"` — запрос обороны не ниже 1 поста (но не выше `defense_cap`);
      применяется даже пока растут factories/mines, при этом `_pay_for_builds`
      по-прежнему платит factories→mines→defense, так что приоритет строек не
      ломается.
    - `"max"` — в фазе обороны (factories и mines на cap) запрос = `defense_cap`;
      снимает классический порог `defense_value_threshold` для отмеченной планеты.
      До фазы обороны цель не поднимается.
    - `"breakpoints"` — принят, но **игнорируется** (HOST-only семантика
      ступеней; в PHost Defender rate непрерывен `GroundDefenseFactor +
      Planet_defense/20`, а override `OV-GEN-01` на PHost заменяет правило на
      `max`).
  - Пустой dict / отсутствие planet_id → классическое поведение (существующие
    тесты без изменений зелёные).
  - `plan_economy` передаёт `settings` в `production_targets` как раньше —
    режим доходит автоматически.
- `vgap_bot/playbook_enforce.py`:
  - новый `apply_object_policy(object_policy, settings, ...) -> (economy,
    applied, skipped)`: whitelist только `planet:*` + `defense.dp_mode`.
    Валидация id/значения (`minimum|max|breakpoints`), уважает
    `VGAP_PLAYBOOK_TARGETS` (`defense.dp_mode` / `defense.*`). Невалидное →
    `skipped_object` с причиной.
  - `run_enforce(...)` передаёт `result.object_policies` (и winners/emitted_by)
    после глобального `apply_policy`; object-цели применяются на рабочую копию
    economy settings.
  - payload: `applied_object`, `skipped_object`, counts `applied_object`,
    `object_targets_skipped`; reason включает object-счётчики. Decision валиден.
  - `PB-GEN-LOG-001/002` (ship `logistics.*`) честно попадают в `skipped_object`
    (нужен post-plan слой с реальными ShipTask/топливным бюджетом).
  - `off`/`shadow` не меняются.

## Проверки

- `tests.test_bot_economy.DefenseModeTests` — 7 unit-тестов (default/empty,
  max в фазе обороны, max до фазы не прыгает, minimum, breakpoints ignored,
  no-mutation, `plan_economy` использует режим).
- `tests.test_playbook_enforce` — synthetic `apply_object_policy` (apply,
  invalid/unknown object+target, target filter, no-mutation) + G1/player1.rst
  enforce с `host_is_phost=True`: `planet_dp_mode` непустой, `OV-GEN-01` даёт
  `planet:500 -> max`, `PB-GEN-DEF-002` даёт `minimum`, decision валиден,
  `plan_economy` получает режим (planet 459: 0 -> 1 defpost).
- Таргетный набор: `tests.test_bot_economy tests.test_playbook_enforce
  tests.test_playbook_shadow tests.test_playbook_golden tests.test_rule_engine` —
  зелёный.
- Полный набор: **1987 OK (skipped=7)**.
- `ruff check` изменённых файлов: чисто.

## Ограничения / следующий шаг

- `logistics.fuel_margin_pct` / `round_trip_when_no_refuel` на `ship:*` не
  применяются: требуют post-plan слоя (после планирования маршрутов/тасков),
  а enforce сейчас pre-plan (`tasks=()`).
- `breakpoints` не моделируются (только HOST, неприменимо к PHost); значения из
  корпуса для PHost заменяются `OV-GEN-01`.
- A/B (off vs enforce с object dp_mode) не запускался; default остаётся off.
- Дальше: post-plan consumer для ship logistics object targets; затем A/B на
  панели/пробах.
