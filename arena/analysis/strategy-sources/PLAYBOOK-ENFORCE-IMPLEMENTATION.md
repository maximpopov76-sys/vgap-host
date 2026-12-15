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
  military_settings=None, mode=None, bundle=None, context=None, tasks=(),
  targets=None, rules=None) -> EnforceOutcome | None` — `None` для
  `off`/`shadow` (`rules` — rule-level allowlist R3, см. ниже).
  Вызывается в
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
| `economy.mine_target` | `EconomySettings.mine_target` | `"max"` -> `None`, `"none"` -> `0`, int >= 0 (потолок) |
| `economy.happy_target` | `EconomySettings.happy_target` | int 0..100 |
| `economy.colonist_tax_target` | `EconomySettings.colonist_tax_target` | int 0..100 (guard для малых колоний, не floor) |
| `economy.native_tax_target` | `EconomySettings.native_tax_target` | int 0..100 (cap, не floor) |
| `fleet.doctrine` | `MilitarySettings.doctrine` | `DOCTRINES` |
| `fleet.roles.<role>` | `MilitarySettings.role_bias[role]` | только роли planner'а, int >= 0 |
| `fleet.preferred_warship` | `MilitarySettings.preferred_warship` | непустая строка (имя корпуса) |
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

## Rule-level allowlist (R3, 2026-12-16)

Кроме target-whitelist есть необязательный rule-level фильтр — аналог
`VGAP_PLAYBOOK_TARGETS`, но по правилам целиком:

- env `VGAP_PLAYBOOK_RULES` (константа `RULES_ENV`), резолвер
  `resolve_allowed_rules(value=None)`: приоритет
  `аргумент > env > None`. Не задано/пустой env → `None` (разрешены все
  правила, поведение обратно совместимо); явно пустой аргумент (`""`,
  `[]`) → пустой frozenset (ни одно правило). Разделители — запятая и
  точка с запятой; токен — точный rule id или `fnmatch`-паттерн
  (`*` в начале/середине/конце, регистр важен): `PB-GEN-LOG-003`,
  `PB-GEN-DEF-*`, `PB-*-LOG-003`. Токены, не матчующие ни одно правило,
  просто ничего не разрешают (не ошибка).
- API: `run_enforce(..., rules=...)`, `run_enforce_post_plan(...,
  rules=...)`, `PlayerBot(playbook_rules=...)`, CLI `--playbook-rules`.
  Shadow-путь фильтр не применяет. Примеры:

  ```
  VGAP_PLAYBOOK_RULES=PB-GEN-LOG-003
  VGAP_PLAYBOOK_RULES="PB-GEN-DEF-*;PB-GEN-LOG-003"
  vgap_bot play ... --playbook-mode enforce --playbook-rules PB-GEN-DEF-*
  ```

- Семантика: полный бандл сначала валидируется как раньше, затем движку
  отдаётся отфильтрованная копия (`dataclasses.replace`, входной бандл не
  мутируется; playbook selection по general/race не меняется). Правила вне
  allowlist не попадают в движок: нет `fired`/`targets`/`object_targets`/
  `applied`/`applied_object`/`applied_ship` и нет ключей в state book
  (как будто правила нет). Target-фильтр `VGAP_PLAYBOOK_TARGETS`
  применяется независимо после движка — оба фильтра можно комбинировать.
- Counters/overrides: модификатор сохраняется, если его собственный id
  матчится allowlist **или** он целит разрешённое правило
  (`applies_to="rule:<id>"`). Поэтому `OV-GEN-01` продолжает работать при
  `PB-GEN-DEF-*`, а глобальный `C-FED-01` при `rules=PB-GEN-LOG-003`
  отбрасывается и не протекает в `fleet.doctrine`/`fleet.roles.minelayer`.
- Post-plan: если `rules` не передан и в env пусто, post-plan наследует
  фильтр pre-plan прохода из payload (`rules_filter`) — оба прохода хода
  оценивают один набор правил. Явный аргумент/env в post-plan выигрывает.
- Payload: `rules_filter` (`None` = без фильтра, иначе отсортированные
  паттерны), `rules_allowed`/`rules_skipped` (отсортированные id правил
  всего бандла, не только применимого race), counts
  `rules_allowed`/`rules_skipped`/`rules_total`. В `reason` decision при
  `rules_skipped > 0` добавляется `N rules skipped by rule filter`.

## Ограничения

- Pre-plan `tasks=()`, поэтому task/target-зависимые правила (`PB-GEN-LOG-
  001/002`, `PB-GEN-DEF-001/002` и т.п.) честно уходят в `unresolved` и не
  применяются; глобальные targets при object-scope всё ещё дают equal-key
  конфликты.
- Whitelist — по target: любое (прошедшее rule allowlist, см. R3 выше)
  правило, задающее эти targets, применяется.
- `expansion.*`, `defense.mine_policy`, `planet.garrison_min_clans`,
  `economy.base_priority` и прочие из §3.3 аудита пока не имеют отдельной
  логики планировщика и пропускаются.  `defense.dp_mode` применяется
  только как object target (`planet:*`, Stage 4C), не как глобальный target.
  `economy.factory_target`/`mine_target`/`happy_target`,
  `economy.colonist_tax_target`/`native_tax_target` и
  `fleet.preferred_warship` реализованы (Stage 4D/R4, см.
  `PLAYBOOK-POLICY-FIELDS.md`).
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

## Проверки (R3, 2026-12-16)

- Новые тесты в `tests/test_playbook_enforce.py`
  (`RuleAllowlistResolutionTests`, `RuleAllowlistOnRealRstTests`,
  `RuleAllowlistShipPostPlanTests`): без фильтра поведение не меняется,
  `PB-GEN-LOG-003`/`PB-GEN-DEF-*`/`PB-*-LOG-003` и env-allowlist на G1,
  disallowed нет в fired/applied/object_targets/state book, ship-правило
  в post-plan не применяет `applied_ship`, invalid/empty env.
- `tests.test_playbook_enforce tests.test_playbook_shadow
  tests.test_playbook_golden tests.test_playbook_v1_draft`: **89 OK**;
  `tests.test_playbook_enforce` один — **58 OK**.
- `ruff check` изменённых py-файлов: чисто (полный набор — у оркестратора).

## Проверки (R4, 2026-12-16)

- Whitelist вырос на `economy.colonist_tax_target`,
  `economy.native_tax_target` (int 0..100, cap поверх happiness/income
  политики) и `fleet.preferred_warship` (непустая строка).
- На G1 `PB-GEN-ECO-004` теперь даёт applied `native_tax_target: None -> 6`
  вместо skipped; остальные applied targets не изменились.
- `tests.test_bot_economy tests.test_bot_military tests.test_playbook_enforce
  tests.test_playbook_v1_draft`: **568 OK**; `ruff` изменённых py-файлов
  чисто.

## R5 (2026-12-16): семантика после A/B 07

Разбор: `PLAYBOOK-ENFORCE-AB-07.md` (−35.8% MP на seeds 6001–6003).

- `economy.colonist_tax_target` больше не глобальный cap: `choose_colonist_tax`
  применяет его только ниже порога `MIN_TAXABLE_COLONIST_CLANS` (1 млн
  колонистов), где налог и так 0. На крупных колониях target игнорируется.
  Это соответствует `scope: planet` правила `PB-GEN-ECO-003` и не позволяет
  правилу обнулить основной налог империи.
- `economy.native_tax_target` остаётся cap (0..100): он только понижает
  ставку, выбранную happiness/income-политикой; аморфы, отсутствие
  аборигенов, порог счастья 30 и `MaxPlanetaryIncome` не затрагиваются.
- `economy.mine_target` — потолок, не квота; v1 draft (`PB-GEN-ECO-001`)
  использует 100 (верхняя граница источника 50–100), v0 остаётся 50.
- `tests.test_bot_economy tests.test_playbook_enforce
  tests.test_playbook_v1_draft`: OK; `ruff` изменённых py-файлов чисто.

## Следующий шаг: A/B

1. Панель PHost: `off` vs `enforce` на одинаковых seed/расах; сравнить MP,
   пробы, RED/Yellow-предупреждения хоста, расход топлива, постройки и
   суммарный score.
2. Отдельно проверить вклад каждого whitelisted target (tax_policy,
   credit_reserve, doctrine, roles, dry_streak_limit, colonist/native tax
   target, preferred_warship) и нового object-target `defense.dp_mode`,
   чтобы принять или отклонить правило по эффекту.
3. Post-plan consumer для ship logistics object targets — готов (Stage 4E,
   `PLAYBOOK-SHIP-CONSUMER.md`); остались поля без отдельной логики
   планировщика (`defense.mine_policy`, `planet.garrison_min_clans`,
   `economy.base_priority`, ...).
4. Rule-level allowlist реализован (R3, см. выше); осталось решить, как
   хранить A/B-версии state book.

## R9 (2026-12-16): снимок режимов в аренных архивах

Арена теперь пишет `modes` в `match.json` и `panel.json` (объект с ключами
`intent`, `playbook`, `playbook_bundle`, `playbook_targets`, `playbook_rules`;
все значения — JSON-строки, не заданное → `""`). Bundle нормализуется до
basename, target/rule-фильтры — до отсортированного списка токенов, так что
одинаковые A/B-армы дают одинаковые метаданные. Снимок фиксируется при
создании `MatchContext` из env процесса и попадает в `REPORT.md` матча.
`panel.json` дублирует режим на уровне панели и в `matches[]`;
`panel-report.json`/`.md` показывают пару baseline/candidate и отличающиеся
режимы, но не запрещают сравнение `off` vs `enforce`. Подробности —
`bots/ARENA.md`, раздел «Режимы окружения в match.json / panel.json».
Тесты: `tests/test_arena_modes.py`; ruff изменённых py-файлов чисто.
