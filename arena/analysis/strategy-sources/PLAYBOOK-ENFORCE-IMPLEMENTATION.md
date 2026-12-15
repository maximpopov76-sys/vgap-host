# StrategyPlaybook enforce: реализация Stage 4A

Дата: 2026-12-15. Статус: реализовано, по умолчанию `off`; матчи PHost/JEV
не запускались. Основание — `PLAYBOOK-ENFORCE-PLAN.md`,
`PLAYBOOK-SHADOW-SURVEY.md`, `PLAYBOOK-CODE-AUDIT.md` §3/§9.5–9.7.

## Файлы

- новый `vgap_bot/playbook_enforce.py`;
- минимально изменены `vgap_bot/playbook_shadow.py` (`MODES` теперь
  `off|shadow|enforce`, неизвестное значение по-прежнему `off`),
  `vgap_bot/player.py` (hook pre-plan, `TurnPlan.playbook_enforce`,
  bookkeeping-запись), `vgap_bot/cli.py` (`--playbook-mode enforce`);
- новые `tests/test_playbook_enforce.py` и этот документ;
- в `tests/test_playbook_shadow.py` один тест неизвестного режима переведён
  с `enforce` на `enforce-ish`: `enforce` теперь известное значение.

`off`/`shadow` не изменились: off ничего не импортирует и не пишет; shadow
остаётся post-plan bookkeeping.

## API

- `run_enforce(world, *, rst=None, strategy=None, settings=None,
  military_settings=None, mode=None, bundle=None, context=None, tasks=())
  -> EnforceOutcome | None` — `None` для `off`/`shadow`. Вызывается в
  `PlayerBot._plan` после `world`/`state`/`state.economy_settings`/
  `state.military_settings` и до `alchemy`/`plan_economy`/`plan_military`.
- `EnforceOutcome(payload, economy, military, decision)` — рабочие копии
  настроек для планировщиков, JSON-payload и готовая bookkeeping-запись.
  `TurnPlan.playbook_enforce` хранит payload.
- `apply_policy(policy, settings=None, military_settings=None, *,
  winners=None, emitted_by=None) -> (economy, military, applied, skipped)` —
  чистая функция whitelist-применения; ею же пользуются тесты с
  синтетическим policy.
- `WHITELIST`, `ROLE_PREFIX`, `PLANNER_ROLES`, `ENFORCE_COMMAND`.

Enforce проходит один `RuleEngine.step` с
`FeatureContext(world, rst, strategy=state, turn, race, tasks=())` и внешним
контекстом `playbook_shadow.resolve_context` (явный `playbook_context` >
env > `pconfig.src`). State book — `.mp_player-playbook-<race>.json` рядом с
RST через `playbook_shadow.state_path`/`RuleEngineState`; без `rst.path`
файл не пишется. В enforce режиме post-plan `run_shadow` не вызывается
(второй `step` за ход не нужен), `TurnPlan.playbook_shadow` остаётся `None`.

## Whitelist и mapping

| Policy target | Куда применяется | Валидация |
|---|---|---|
| `economy.tax_policy` | `EconomySettings.tax_policy` | `TAX_POLICIES` |
| `economy.credit_reserve` | `EconomySettings.credit_reserve` | int >= 0 |
| `economy.factory_target` | `EconomySettings.factory_target` | `"max"` -> `None`, `"none"` -> `0`, int >= 0 |
| `economy.mine_target` | `EconomySettings.mine_target` | `"max"` -> `None`, `"none"` -> `0`, int >= 0 |
| `economy.happy_target` | `EconomySettings.happy_target` | int 0..100 |
| `fleet.doctrine` | `MilitarySettings.doctrine` | `DOCTRINES` |
| `fleet.roles.<role>` | `MilitarySettings.role_bias[role]` | только роли planner'а, int >= 0 |
| `logistics.dry_streak_limit` | `MilitarySettings.fuel_wait_limit` | int >= 0 |

Роли: `escort`, `cruiser`, `capital`, `carrier`, `minelayer`, `sweeper`,
`scout` (то, что сохраняет `StrategyState.military_settings`); концептуальные
`warship_small/medium/large` маппятся через `strategy.ROLE_TO_PLANNER` в
`escort`/`cruiser`/`capital`. Support-роли (`freighter`, `colony_freighter`,
`supply_freighter`, `transport`, `tanker`) и все остальные targets попадают
в `skipped` с причиной. Значения ролей **добавляются** к существующему
`role_bias` (как в стратегии), остальные targets — set.

Копии обязательны: `apply_policy` всегда начинает с `dataclasses.replace`
и копирует `role_bias`; исходные `PlayerBot.settings`/`military_settings`
не мутируются (проверено тестом).

## Что пишется в decision

Ровно одна запись `kind=bookkeeping`, actor `{"kind": "empire", "id": race}`,
`command={"code": 0, "name": "playbook-enforce"}`:

- `rule_ref` = `bot:playbook:<rule_id>` для fired-правил (уникальные,
  детерминированный порядок), иначе `bot:playbook-enforce`; при ошибке
  `bot:playbook-enforce-error` (prefix `bot` разрешён `decisions.RULE_PREFIXES`);
- `reason` = `enforce playbook: N fired, M applied, K skipped, U unresolved,
  C conflict(s)` или `enforce playbook error: ...`;
- `inputs` = payload: `mode`, `bundle`, `state_path`, `fired`, `emitted_by`,
  `policy`, `targets`, `applied` (target → old/new/changed/winner/
  emitted_by), `skipped` (target → reason), `conflicts`, `unresolved`,
  `counts` (включая `applied`/`targets_skipped`), `error`.

Ошибки загрузки/валидации/движка/применения/записи state перехватываются:
настройки откатываются к исходным, TRN строится как в `off`, а decision
получает `error`.

## Ограничения

- Pre-plan `tasks=()`, поэтому task/target-зависимые правила (`PB-GEN-LOG-
  001/002`, `PB-GEN-DEF-001/002` и т.п.) честно уходят в `unresolved` и не
  применяются; глобальные targets при object-scope всё ещё дают equal-key
  конфликты.
- Whitelist — по target, не по rule: любое правило, задающее эти targets,
  применяется. Rule-level whitelist пока нет.
- Поля `fleet.preferred_warship`, `expansion.*` и прочие из §3.3 аудита не
  существуют в настройках и пропускаются.  `defense.dp_mode` применяется
  только как object target (`planet:*`, Stage 4C), не как глобальный target.
  `economy.factory_target`/`mine_target`/`happy_target` реализованы (Stage
  4D, см. `PLAYBOOK-POLICY-FIELDS.md`).
- Enforce и shadow взаимоисключающие в один ход; сравнение с shadow-трассой
  делается отдельными прогонами.

## Проверки

- `tests.test_playbook_enforce tests.test_playbook_shadow tests.test_playbook
  tests.test_playbook_features tests.test_rule_engine tests.test_decisions`:
  **194 OK**.
- Полный набор: **1956 OK (skipped=7)**, exit 0.
- `ruff check` новых/изменённых файлов: чисто.

## Проверки (Stage 4C, 2026-12-15)

- `tests.test_bot_economy` + `tests.test_playbook_enforce` + targeted
  (`tests.test_playbook_shadow tests.test_playbook_golden tests.test_rule_engine`):
  зелёные; полный набор **1987 OK (skipped=7)**.
- `ruff check` изменённых файлов: чисто.

## Проверки (Stage 4E, 2026-12-15)

- Post-plan consumer корабельных `logistics.*`: `applied_ship`/
  `skipped_ship` в payload, `save_state=False` у pre-plan прохода.
- `tests.test_playbook_enforce` (включая `ShipFuelPolicyTests`,
  `ApplyShipPolicyTests`, `PrePlanStateSaveTests`, `PostPlanErrorTests`):
  зелёный; полный набор и `ruff` — см. финальный прогон в `HANDOFF.md`.
- Подробности: `PLAYBOOK-SHIP-CONSUMER.md`.

## Следующий шаг: A/B

1. Панель PHost: `off` vs `enforce` на одинаковых seed/расах; сравнить MP,
   пробы, RED/Yellow-предупреждения хоста, расход топлива, постройки и
   суммарный score.
2. Отдельно проверить вклад каждого whitelisted target (tax_policy,
   credit_reserve, doctrine, roles, dry_streak_limit) и нового object-target
   `defense.dp_mode`, чтобы принять или отклонить правило по эффекту.
3. Post-plan consumer для ship logistics object targets — готов (Stage 4E,
   `PLAYBOOK-SHIP-CONSUMER.md`); остались недостающие поля (`mine_policy`,
   ...).
4. Решить, нужен ли rule-level whitelist/allowlist и как хранить A/B-версии
   state book.
