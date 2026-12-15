# PLAYBOOK-CODE-AUDIT: соответствие StrategyPlaybook коду `vgap_bot`

Дата: 2026-12-15. Автор: субагент Stage 3A. Статус: **краткий аудит**
перед реализацией RuleEngine.

Что проверялось: `arena/analysis/strategy-sources/playbooks-v0.json`
(2 плейбука, 40 правил, 65 features, 33 policy targets, 24 actions,
39 probes) против реальных понятий `vgap_bot` (`World`/`RstFile`/`Ship`/
`Planet`/`Base`, `StrategyProfile`, `EconomySettings`, `MilitarySettings`,
`hull_roles`, `task_ledger`, `bots/tools/pattern_probes.py`). Чужой код не
менялся.

## 1. Итог

- Загрузчик/валидатор: **0 ошибок**, 8 предупреждений; fuzz (seed
  20261215, 500 samples): сработали все 40 правил, конфликтов нет.
- **65 features**: 14 ядра уже есть в `strategy.world_metrics`; ещё ~40
  берутся из `World`/`RstFile`/`ShipTask`/`StrategyState` небольшим
  FeatureProvider-адаптером; **10 отсутствуют** (см. §2).
- **33 policy targets**: 7 реально потребляются планировщиками; 7
  сохраняются в профиле, но никем не читаются; **19 полей не существует**
  (см. §3).
- **24 actions**: 9 имеют реальный символ бота, 4 частично (логика есть,
  но без настраиваемого поля), 11 абстрактные/planned (см. §4).
- **39 probes**: 29 уже реализованы в `pattern_probes.PROBES`, **10 нет**;
  в коде есть лишняя `base_defence_100_count`, не заявленная в реестре
  плейбука.
- Компиляция в `StrategyProfile` работает: `fed-torp-refit-v0` → 5
  скомпилированных правил/counters (8 counters в профиле с базовыми),
  `gen-early-econ-v0` (race 11) → 1 counter; остальное честно помечено
  `planned`.

## 2. Features (65 = 14 core + 51 extended)

### 2.1. Уже доступны напрямую

| Группа | Features | Источник |
|---|---|---|
| Ядро (14) | `turn`, `bases`, `planets_owned`, `population`, `ship_count`, `firepower`, `score`, `enemy_fleet_ratio`, `neighbor_race`, `threat_level`, `has_base`, `tech_avg`, `money`, `minerals_ratio` | `strategy.world_metrics(World)` |

### 2.2. Доступны через адаптер FeatureProvider (данные в боте есть)

| Группа | Features | Откуда |
|---|---|---|
| фаза/раса | `in_early`, `in_mid`, `in_late`, `race` | `StrategyEngine.select_phase()`, `World.player` |
| лимит флота | `ship_limit_pct` | `World.ship_limit`, `World.owned_ships` |
| счётчики флота | `fleet_scout_count`, `fleet_escort_count`, `fleet_cruiser_count`, `fleet_capital_count`, `fleet_carrier_count`, `fleet_minelayer_count`, `fleet_sweeper_count`, `fleet_alchemy_count`, `fleet_refinery_count`, `fleet_terraform_count` | `military.classify_fleet()`: `ShipRole.role`, `can_sweep`, `is_alchemy`, `is_refinery`, `terraforms` |
| топливо | `fleet_dry_count`, `fleet_fuel_ratio` | `Ship.eleN` (топливо), `HullSpec.fuel` |
| цели/двигатели | `fleet_free_colony_targets`, `fleet_low_warp_count`, `ship_max_warp` | `World.planets` (owner 0), `Ship.eng` + таблица двигателей |
| роли/корпус | `role_scout`, `role_freighter`, `role_terraform`, `ship_cargo_capacity` | `classify_ship()`, `ShipRole.terraforms`, `HullSpec.cargo` |
| планета (object scope) | `planet_owned`, `planet_population`, `planet_has_natives`, `planet_natives_population`, `planet_happiness`, `planet_climate`, `planet_defense`, `planet_factories`, `planet_mines`, `planet_has_base`, `planet_mineral_total` | `WorldPlanet`: owner, population, natives, Chappy, temperature, defposts, factories, mines, has_base, mineral_wealth |
| цель | `target_is_planet`, `target_has_fuel` | `RstFile.targets` (hull 0), `World.planet_has_fuel()` |
| империя | `empire_factories_ratio`, `empire_mines_ratio` | `WorldPlanet.factory_cap/mine_cap` |
| доктрина | `doctrine_is_offensive` | `StrategyState.doctrine` |

### 2.3. Частично доступны

- `enemy_carrier_detected` — `Target.hull` + `military.is_carrier()` дают
  признак в принципе, но для вражеских контактов hull не всегда известен;
  нужен явный классификатор цели.
- `role_colony_freighter`, `role_supply_freighter` — `classify_ship()`
  различает только `freighter`/`transport`; колонизатор/снабженец
  определяются по `HullSpec`/HULLFUNC, отдельной роли нет.

### 2.4. Чего нет (10)

| Feature | Почему нет | Где взять |
|---|---|---|
| `host_is_phost` | в `vgap_bot` нет конфига типа хоста | конфиг матча (`batch`/`cli`) или RST-версия |
| `esb` | Engine Shield Bonus нигде не читается | настройки матча/конфиг |
| `fleet_colony_freighter_count` | нет роли colony_freighter в `classify_ship` | классификатор по HULLFUNC/корпусу |
| `fleet_supply_freighter_count` | то же для supply | то же |
| `fleet_tanker_count` | «танкер» — не роль классификатора | HULLFUNC/способность передавать топливо |
| `role_colony_freighter` | нет роли | то же |
| `role_supply_freighter` | нет роли | то же |
| `role_tanker` | нет роли | то же |
| `base_idle_turns` | в `World` нет истории базы | decision-лог + state book |
| `own_minefield_near_path` | своих минных полей нет в RST | состояние бота из TRN/решений |

## 3. Policy targets (33)

### 3.1. Реально потребляются планировщиками (7)

| Target | Реальный концепт |
|---|---|
| `economy.tax_policy` | `EconomySettings.tax_policy` → `plan_economy` |
| `economy.build_priority` | `EconomyPolicy.build_priority` → `StrategyState.economy_settings` меняет резервы/пороги |
| `economy.credit_reserve` | `EconomySettings.credit_reserve` |
| `economy.base_priority` | `EconomySettings.base_reserve` (косвенно) |
| `fleet.doctrine` | `MilitarySettings.doctrine` → `plan_military` |
| `fleet.roles.*` | `MilitarySettings.role_bias`, но только боевые роли (`escort`, `cruiser`, `capital`, `carrier`, `minelayer`, `sweeper`, `scout`) — `StrategyState.military_settings` отбрасывает support-роли |
| `logistics.dry_streak_limit` | `MilitarySettings.fuel_wait_limit` |

### 3.2. Сохраняются в `StrategyProfile`, но не читаются (7)

`economy.colonize` и `expansion.mode` → `EconomyPolicy.colonize`:
парсится и сливается, но expansion-планировщик режим не читает.
`diplomacy.stance` → `DiplomacyPolicy.stance`: планировщика дипломатии нет.
`tech.bias` → `Counter.tech_bias` → `StrategyState.tech_bias`: дальше не
используется. `fleet.engine_small_ship`, `fleet.engine_large_freighter` →
`hull_roles.recommended_engine()` — это функция, а не поле настроек.
`economy.alchemy_priority` → `military.alchemy_goal()` — вычисляемая
императива, а не настраиваемый приоритет.

### 3.3. Поля не существует (19)

`economy.happy_target`, `economy.native_tax_target`,
`economy.colonist_tax_target`, `economy.colony_kit_supplies`,
`economy.colony_kit_money`, `economy.colony_kit_clans`,
`economy.factory_target`, `economy.mine_target`,
`economy.merlin_reserve_mode`, `fleet.preferred_warship`,
`expansion.target_bias`, `expansion.terraform_target_climate`,
`defense.mine_policy`, `defense.dp_mode`, `defense.base_fighter_target`,
`defense.base_fc_policy`, `logistics.fuel_margin_pct`,
`logistics.round_trip_when_no_refuel`, `planet.garrison_min_clans`.

Часть поведения уже есть в коде, но без настройки: налоги считаются из
`tax_policy`/`max_tax_step`, терраформ нормализует климат к 50, топливный
бюджет считается формулами PHost, императива alchemy/refinery строится из
состава флота. Для остального нужны новые поля `EconomySettings`/
`MilitarySettings` или отдельные структуры.

## 4. Actions (24)

| Action | Вердикт |
|---|---|
| `build.ship_role` | **есть**: `MilitarySettings.role_bias` (только боевые роли) |
| `build.base` | **есть**: `plan_economy` строит базы по резерву |
| `build.cheapest_useful` | **нет**: поля `build_queue` не существует; «база не простаивает» — поведение, не настройка |
| `build.engine_for_role` | **есть**: `hull_roles.recommended_engine()` |
| `build.alchemy_ship` | **есть частично**: `military.alchemy_goal()` — императива, не поле |
| `build.refinery_ship` | **есть частично**: refinery выбирается внутри `alchemy_goal`, отдельного поля нет |
| `mission.cycle.scout_colonize` | **нет**: цикл из нескольких миссий не выражен |
| `mission.deliver.colony_kit` | **нет**: доставка 20/20/60 не формализована |
| `mission.lay_mines` | **есть**: `MISSION_LAY_MINES = 3` |
| `mission.mine_sweep` | **есть**: `MISSION_MINE_SWEEP = 2` |
| `mission.fuel_recovery` | **есть**: `MISSION_GATHER_FUEL = 11` |
| `mission.tow.low_engine_ship` | **есть**: `MISSION_TOW = 7` |
| `mission.super_refit` | **частично**: `MISSION_SPECIAL = 9` существует, но логики Super Refit в `vgap_bot` нет (grep `refit` пуст) |
| `mission.patrol.loki` | **нет**: отдельной patrol-миссии нет; Loki — устройство |
| `terraform.assign` | **есть частично**: терраформерная императива в `military`, без настраиваемой цели |
| `base.dump_parts` | **нет**: у `Base` нет fcode; `dmp` нигде не используется |
| `base.stock_fighters` | **нет**: `Base.fighters` читается из RST, но не строится |
| `base.no_force_surrender` | **нет**: base mission 4 — unload, force surrender не моделируется |
| `defense.build_to_breakpoint` | **нет**: DP строится планировщиком экономики без брейкпоинтов |
| `planet.set_garrison` | **нет**: гарнизон как поле отсутствует |
| `diplomacy.offer.refit` | **нет**: дипломатии-планировщика нет |
| `movement.via_own_mines` | **нет**: маршрутизация по своим полям не моделируется |
| `expansion.colonize.best_utility` | **частично**: policy target сохраняется, но не потребляется |
| `economy.tax.growth` | **есть**: `tax_policy = growth` |

## 5. Probes

Реализованы все 39 записей реестра (29 implemented + 10 planned из
Stage 3D-2): в `bots/tools/pattern_probes.py::PROBES` теперь **40 проб**
(добавлены `colony_kit_shortfall`, `tax_happiness_margin`,
`dp_breakpoint_waste`, `minefield_coverage_pct`, `terraform_climate_avg`,
`ship_limit_refit_queue`, `fuel_margin_violations`, `loki_escort_pct`,
`base_idle_turns`, `planet_factories_avg`; плюс `base_defence_100_count`).
`minefield_coverage_pct` и `loki_escort_pct` честно возвращают `n/a`
(в RST нет минных полей/координат/поля Loki), остальные считают доступные
данные. Описания и ограничения — `arena/analysis/MEASUREMENT.md`.

Дополнительно: `base_defence_100_count` есть в коде, но не в реестре
плейбука. Новые пробы добавлять в `bots/tools/pattern_probes.py` (`PROBES`
+ `_spec`) и `arena/analysis/MEASUREMENT.md`.

## 6. Что нужно для RuleEngine

1. **FeatureProvider** (`World` + `RstFile` + `ShipTask`/decision-лог +
   `StrategyState` → `dict[str, Any]`): глобальные features, object-scope
   итераторы (`planet_*`, `ship_*`, `target_*`) и реестр типов/источников.
   Готовые данные уже есть для большей части §2.2.
2. **RuleEngine** поверх `vgap_bot.playbook.parse_feature_expression`
   (переиспользует грамматику `strategy._Parser`):
   - state book на файл расы (как `PhaseBook`) для `for_turns`/`cooldown`;
   - сортировка `(priority, scope_rank, specificity, id)`;
   - слияние `set/add/append/remove`, counters/overrides по `applies_to`;
   - `emitted_by` и проигравшие правила с причиной в `Decision.rule_ref`/
     `inputs` (у `Decision` уже есть `rule_ref`, `inputs`, `alternatives`).
3. **Кросс-плейбучный слой**: общий + расовый плейбук; `conflicts_with`
   проверять глобально (сейчас это предупреждение `PB-FED-ECO-003 <->
   PB-GEN-ECO-001`).
4. **Новые features/probes** из §2.4/§5 и недостающие поля из §3.3.
5. **Golden-фикстуры**: early-Fed RST + general mid, ожидаемые
   срабатывания и политики, затем прогон в арене.

## 7. Минимальный порядок реализации

1. FeatureProvider v0 на уже доступных данных (§2.1–2.2) + object-scope.
2. RuleEngine: when/unless, порядок правил, merge, state book
   (`for_turns`/`cooldown`), трассировка `emitted_by`.
3. Подключение компилятора к профилям + кросс-плейбучный слой.
4. Недостающие features/probes и поля настроек (§2.4, §3.3, §5).
5. Golden-фикстуры и арена-прогон; только после этого менять поведение
   бота.

## 8. Ограничения текущего `vgap_bot/playbook.py`

- Слой **не подключён** к runtime: матчи играются как раньше.
- Валидатор проверяет L0–L3 статически и L4 структурным fuzz; L5
  (сценарные тесты на RST) не реализован.
- Fuzz генерирует один object-scope объект на scope, а не полный мир
  планшетов; это проверка структуры/ссылок, не симуляция партии.
- Компилятор сливает `extends_profile` с плейбуком, но компилирует только
  эффекты, выразимые текущим `StrategyProfile`; `counters` с адресными
  `applies_to`/`mode` и все `overrides` остаются `planned`.
- Неизвестные ключи сохраняются в `extra` моделей (валидатор о них
  предупреждает), чтобы новый draft-формат читался без потери данных.

## 9. Stage 3B: FeatureProvider v0 и RuleEngine

Дата: 2026-12-15. Файлы: `vgap_bot/playbook_features.py`,
`vgap_bot/rule_engine.py`, тесты `tests/test_playbook_features.py`,
`tests/test_rule_engine.py`. Поведение бота **не менялось**: модули не
подключены к turn loop и не формируют приказов.

### 9.1 FeatureProvider v0 (`vgap_bot/playbook_features.py`)

API:

- `FeatureContext(world=, rst=, strategy=, turn=, race=, phase=, actor=,
  tasks=, overrides=, host_is_phost=, esb=, base_idle_turns=,
  own_minefield_near_path=)` — контекст хода; `world`/`rst` дают
  `World.from_rst`, `strategy` — `StrategyState`, `actor` — объект по
  умолчанию для object-scope фич, `tasks` — `ShipTask`
  (список или `ship_id -> ShipTask`), `overrides` побеждает любое
  вычисленное значение.
- `FeatureProvider(bundle, context)`:
  `resolve(name, obj)`, `resolve_many(names, obj)`,
  `evaluate(expr, obj)`, `snapshot(obj)`, `objects(kind)`, `task_for(id)`,
  `known/availability/spec`.
- `FeatureObject(kind, id, actor)` + `objects("planet"|"ship"|"target"|
  "base"|"empire")`; порядок всегда по id.
- Ошибки: `UnknownFeature` (имя не core и не объявлено), `FeatureUnavailable`
  (объявлено, но контекст не даёт значения; `reason` объясняет почему).

Покрытие 51 extended-фичи:

- **47 вычисляется** из `World`/`RstFile`/`StrategyState`/`ShipTask`:
  фаза/раса, лимит и состав флота, топливо, свободные цели, роли (включая
  6 ролевых фич Stage 3D-1: colony/supply/tanker — см. §9.6),
  `ship_cargo_capacity`, 11 `planet_*`, 2 `target_*`, 2 `empire_*`,
  `enemy_carrier_detected`, `doctrine_is_offensive`;
- **4 принимаются явно** из контекста, потому что их нет в RST:
  `host_is_phost`, `esb`, `base_idle_turns`, `own_minefield_near_path`;
- статических missing больше нет: §2.4-пункты про роли закрыты в Stage
  3D-1 (§9.6), остальные 4 внешних значения перечислены выше.

Без внешнего контекста недоступны ровно 10 фич из §2.4. Значения не
выдумываются: `planet_owned` = владелец совпадает с нашим игроком,
`target_has_fuel` = добытый нейтроний, пустой флот даёт
`fleet_fuel_ratio = 1.0`. `ship_max_warp` — класс двигателя 1..9 (в
`engspec.dat` нет max warp, PHost принимает warp 9 для любого двигателя),
`fleet_low_warp_count` считает `eng <= TANKER_TOW_WEAK_ENGINE` (порог
существующего tow-планировщика). `enemy_carrier_detected` остаётся
частичным: он видит только контакты с известным hull.

### 9.2 RuleEngine v0 (`vgap_bot/rule_engine.py`)

API:

- `RuleEngine(bundle).step(context_or_provider, state=None)` →
  `RuleEngineResult`; `state` обновляется на месте.
- `RuleEngineState.load(path)` / `.save(path)` — JSON state book
  (`.mp_player-playbook-state.json`, атомарная запись + `.bak`), запись на
  `rule@object`: `streak`, `active`, `last_active`, `fired_count`.
- `run_playbooks(bundle, context, state)` — одноразовый вызов.

Семантика:

- плейбуки: general + расовый, если `race` совпал с `World.player`/
  `StrategyState.race`; неизвестная раса → только general (note в
  результате);
- фаза: `StrategyState.phase` → `context.phase` → диапазоны `turns`
  первого подходящего плейбука;
- правило активно при истинном `when`, ложном `unless`, подходящих
  phase/scope; если фича не разрешилась, правило **не** срабатывает и
  попадает в `unresolved` с причинами, а не молча пропускается;
- `for_turns` — hysteresis (N ходов подряд до активации, затем правило
  остаётся активным, пока условие держится);
  `cooldown` ограничивает **повторную** активацию после деактивации;
  повторный вызов того же хода идемпотентен;
- порядок `(priority, scope_rank, specificity, id, object_key)`;
  больший priority применяется позже и побеждает;
- `set` перезаписывает, `add` суммирует, `append` добавляет уникальное,
  `remove` удаляет; для каждого target хранятся все contributions,
  `emitted_by`, победитель и проигравшие с причиной
  (`priority`/`scope`/`specificity`/`id`);
- counters `applies_to: all` сливаются после правил по priority;
  адресные overrides применяют `merge`/`replace`/`disable` к цели, phase-
  overrides — к активной фазе;
- конфликты: равные `(priority, scope_rank, specificity)` для одного
  target фиксируются в `conflicts`; явный `conflicts_with` без разницы
  приоритетов помечается unresolved, с разницей — resolved.

Кросс-плейбучный конфликт `PB-FED-ECO-003 ↔ PB-GEN-ECO-001`:
приоритеты 300 и 130, поэтому конфликт разрешается приоритетом в пользу
Fed. В v0 они задают разные target'ы (`economy.build_priority` против
`economy.factory_target`/`mine_target`), так что оба эффекта сохраняются;
это документированное поведение, а не ошибка.

Результат `RuleEngineResult.to_dict()`: `fired` (rule/object,
`emitted_by`, эффект, policy targets, actions, expected, probes, source,
streak/cooldown), `counters`, `overrides`, `disabled`, `replaced`,
`targets`, `policy`, `conflicts`, `unresolved`, `skipped`, `planned`,
`actions`, `trace`, `notes`, `state`. Всё сериализуется в JSON.

CLI:

```bash
python -m vgap_bot.rule_engine \
  --bundle arena/analysis/strategy-sources/playbooks-v0.json \
  --rst games/G1/player1.rst --race 1 --json
python -m vgap_bot.rule_engine --bundle ... --turn 5 --race 1 --phase early \
  --feature ship_limit_pct=0.85 --esb 75 --state /tmp/pb-state.json --save-state
```

### 9.3 Проверки

- `python -m unittest tests.test_playbook_features tests.test_rule_engine
  tests.test_playbook -q` → **91 test OK**.
- Fuzz: 500 seed на `playbooks-v0` поверх реального `G1/player1.rst` (все
  features из L4-сэмплера): детерминированно, без исключений, результат
  JSON-сериализуем.
- Реальный корпус: все 40 правил получают запись в `trace` на
  `G1/player1.rst`, ошибок выражений нет.
- `ruff check` по новым файлам и тестам — чисто.
- Предупреждения при прогоне v0: правила с `esb`, `host_is_phost`,
  `role_*freighter/tanker`, `base_idle_turns`, `own_minefield_near_path`
  уходят в unresolved, пока контекст их не передаст; конфликт
  Fed/Gen отражается как resolved, не как ошибка.
- На реальном `G1/player1.rst` найден **equal-key конфликт**
  `PB-GEN-DEF-001 ↔ PB-GEN-DEF-002` по глобальному
  `defense.dp_mode`: оба правила имеют priority 150, scope planet и
  specificity 1, но срабатывают на разных планетах (`defense >= 1` и
  `defense < 1`) и задают разные значения. Движок разрешает его
  детерминированным id-tie-break (побеждает `PB-GEN-DEF-002`) и
  записывает в `conflicts`. Это ожидаемое предупреждение схемы:
  target глобальный, а правила объектные; для исправления нужен
  object-aware target или разные приоритеты.

### 9.4 Что осталось для Stage 3C (shadow)

1. Подключить `RuleEngine.step` к `player`/`military` в shadow-режиме:
   писать `emitted_by`, winners/losers и missing в `Decision.rule_ref`/
   `inputs`, не меняя ни одного приказа.
2. Передавать реальные `esb`, `host_is_phost`, `base_idle_turns`,
   `own_minefield_near_path` из конфига матча/decision log/state book.
3. Закрыть 6 отсутствующих ролевых features через `HullProfile`/
   HULLFUNC-классификатор и 10 planned probes из §5.
4. Golden-фикстуры (early-Fed RST + general mid) с ожидаемыми срабатываниями
   и арена-прогон shadow-режима.
5. После сверки shadow-лога с пробами — enforce-гейт: применять
   policy targets к `EconomySettings`/`MilitarySettings` и actions к
   планировщикам.

### 9.5 Stage 3C: shadow-подключение к `PlayerBot`

Дата: 2026-12-15. Файлы: `vgap_bot/playbook_shadow.py` (новый),
минимальные изменения `vgap_bot/player.py`/`vgap_bot/cli.py`, тесты
`tests/test_playbook_shadow.py`. Приказы не меняются, `off` — поведение по
умолчанию без каких-либо побочных эффектов.

API:

- `PlayerBot(..., playbook_mode=None, playbook_bundle=None,
  playbook_context=None)`;
- режим: аргумент > `VGAP_PLAYBOOK_MODE` > `off`, неизвестное значение =
  `off` (как `_intent_mode`), допустимы `off|shadow` (enforce позже);
- bundle: аргумент > `VGAP_PLAYBOOK_BUNDLE` > repo default
  `arena/analysis/strategy-sources/playbooks-v0.json`;
- `playbook_context` передаёт внешние значения `FeatureContext`
  (`host_is_phost`, `esb`, `base_idle_turns`, `own_minefield_near_path`,
  `overrides`, ...);
- CLI: `python -m vgap_bot play ... --playbook-mode off|shadow
  --playbook-bundle PATH` (флаги по умолчанию `None`, env не перетирают).
- `playbook_shadow.resolve_mode/resolve_bundle/normalize_mode/state_path`,
  `run_shadow(turn, ...) -> dict | None` (ленивые импорты; при `off` тяжёлые
  модули не загружаются).

Что делает shadow:

1. строит `FeatureContext` из реального хода (`World`, `RstFile`,
   `StrategyState`, `military.tasks`, turn/race) + внешние значения;
2. загружает и валидирует `PlaybookBundle` (L0–L3), гоняет
   `RuleEngine.step` с `RuleEngineState` между ходами; state book лежит
   рядом с RST как `.mp_player-playbook-<race>.json`
   (`military.race_state_path`), без `rst.path` файл не пишется;
3. добавляет ровно один `Decision` (`kind=bookkeeping`):
   - actor `{"kind": "empire", "id": player}`, command
     `{"code": 0, "name": "playbook-shadow"}`;
   - `rule_ref`: `bot:playbook:<rule_id>` сработавших правил (уникальные,
     детерминированный порядок), иначе `bot:playbook-shadow`, при ошибке
     `bot:playbook-shadow-error`;
   - `inputs`: mode, bundle/state path, fired ids, emitted_by, policy и
     targets-победители, конфликты, unresolved rule ids + имена фич,
     counts, error;
   - `reason`: `shadow playbook: N fired, M unresolved, K conflict(s)`
     или `shadow playbook error: ...`;
4. результат же сохраняется в `TurnPlan.playbook_shadow` (JSON-safe
   dict); `TurnPlan` получил поле с default `None`, существующие тесты не
   ломаются.

Ошибки загрузки/валидации/выполнения/записи state book ловятся: shadow
записывает error-decision и генерирует TRN дальше. Явный CLI
`rule_engine`/`playbook validate` остаётся строгим. Счётчик `unresolved`
агрегируется по rule id, поэтому 186 сырых записей G1/player2 дают 7 строк.

Проверки: `tests.test_playbook_shadow` (22 OK, ~0.7с), релевантные
`test_decisions/test_playbook*/test_rule_engine` (136 OK), полный набор
**1866 OK (skipped=7)**, `ruff check` новых/изменённых файлов чист.

Ограничения: enforce-гейта нет; policy targets и actions только
логируются; state book пишется только в shadow; `esb`/`host_is_phost` и
прочие внешние значения CLI пока не передаёт (только через
`PlayerBot(playbook_context=...)`/env). Следующий шаг: golden-фикстуры
(early-Fed + general mid) и shadow-прогон в арене, затем enforce.

### 9.6 Stage 3D-1: ролевые features (colony/supply/tanker)

Дата: 2026-12-15. Файлы: `vgap_bot/playbook_features.py`,
`tests/test_playbook_features.py`, этот документ. Матчи не запускались.

**Что сделано.** 6 фич (`fleet_colony_freighter_count`,
`fleet_supply_freighter_count`, `fleet_tanker_count`,
`role_colony_freighter`, `role_supply_freighter`, `role_tanker`) больше не
в `STATIC_MISSING`. Корабельные фичи считает один классификатор
`_classify_roles`, а `fleet_*_count` суммирует ровно его результат по
`World.owned_ships`, поэтому `role_X(ship) == true` всегда означает, что
`fleet_X_count` учитывает этот корабль (проверено тестом).

**Правила классификации** (мультироль: один корабль может быть colony и
supply одновременно):

- `role_colony_freighter` — истина, если есть любой из признаков:
  колонисты в грузе задачи (`load[0x10]`, `planet_load[0x1D]`,
  `unload["Col"]`, целое значение > 0), `Ship.col > 0`, миссия
  `MISSION_COLONIZE` (6), или `colon` в `task.role`/`assigned_role`/`owner`
  (например `colonizer`).
- `role_supply_freighter` — истина, если есть любой из признаков:
  supplies в грузе задачи (`load[0x0F]`, `planet_load[0x1E]`,
  `unload["S"]`), `Ship.eleS > 0` у грузового корпуса
  (`classify_ship().role` freighter/transport), или `supply` в тексте роли.
- `role_tanker` — истина, если задача говорит о топливной работе:
  `pair_role` = `giver`/`tug`, задан `fuel_give`, или `tanker` в
  роли/владельце при `pair_role != receiver` и баке >=
  `military.TANKER_MIN_TANK`. `receiver` с `fuel_target` танкером **не**
  считается (он получатель). Без такой задачи остаётся hull-fallback:
  бак >= `TANKER_MIN_TANK`, грузовой корпус, трюм меньше бака
  (`cargo < fuel_tank`) и `HullProfile.roles` даёт `tanker >= ROLE_MIN_SCORE`
  и `tanker >= transport/colonizer`.
- Корабль без задачи и без груза не находится ни в одной из трёх ролей:
  это точное `false` для текущей роли, а не догадка. `FeatureUnavailable`
  остаётся для честно недоступного контекста: нет `World` для счётчиков,
  нет ship-объекта/записи корабля, фича на чужом scope.

**HullProfile.** Добавлено необязательное `FeatureContext.hull_profile`.
Провайдер берёт его, иначе переиспользует `hull_roles.current_profile()`
только если `profile.source` совпадает с каталогом RST (чужой глобальный
профиль не протекает), иначе один раз вызывает
`hull_roles.try_load_profile(rst/world)`; результат кэшируется на
провайдере. Профиль сам по себе не решает роль: его `tanker`-score --
относительный ранг, и на реальном `G1` почти каждый корпус проходит
`ROLE_MIN_SCORE` (Hansa 0.855, Merlin 0.889 при `transport` 0.913/0.83),
поэтому он используется только как подтверждение hull-fallback.

**Что осталось missing (4):** `host_is_phost`, `esb`, `base_idle_turns`,
`own_minefield_near_path` — это внешние значения матча/decision log,
передаются через `FeatureContext`.

**Влияние на shadow unresolved** (`s6004-t50-self-r1-11-std`, раса 1,
ходы 1–5): до изменения 8–12 unresolved-правил на ход, из них 5–6 из-за
этих фич; после — 4–7 правил и ни одного из-за ролевых фич. Остались
`esb` (OV-FED-01, PB-FED-MIL-005), `host_is_phost` (OV-GEN-01),
`base_idle_turns` (PB-GEN-ECO-005), `own_minefield_near_path`
(PB-FED-MIL-011) и `target_is_planet/target_has_fuel` у
PB-GEN-LOG-001/002 (контакт-цель без записи в RST). TRN всех 5 ходов
побайтно совпадают с прогоном до изменения (sha256), shadow остаётся
shadow.

**Проверки:** `tests.test_playbook_features` 30 OK (было 20),
`tests.test_playbook_features tests.test_rule_engine
tests.test_playbook_shadow` = 77 OK, `ruff check` изменённых файлов
чистый.


### 9.7 Stage 3D: внешний контекст и пробы (2026-12-15)

- `vgap_bot/playbook_shadow.py`: `pconfig.src` рядом с RST автоматически
  даёт `host_is_phost` (`% PHOST`/`% HOST`) и `esb`
  (`AllowEngineShieldBonus` + `EngineShieldBonusRate`); переопределения —
  env `VGAP_PLAYBOOK_HOST_IS_PHOST`/`VGAP_PLAYBOOK_HOST_TYPE`/
  `VGAP_PLAYBOOK_ESB` и JSON-файл `VGAP_PLAYBOOK_CONTEXT_JSON`, приоритет
  явный `playbook_context` > env > pconfig.
- `bots/tools/pattern_probes.py`: **40 проб** (10 planned реализованы);
  `tests.test_pattern_probes` 92 OK; полный набор 1907 OK (skipped=7).
- Shadow s6004 ходы 1–5 после Stage 3D: unresolved 1–4 правила на ход
  (было 8–12), fired 11–15; TRN-команды не изменились. Остались
  `base_idle_turns` (нет истории в RST), `own_minefield_near_path`
  (нет минных полей в RST) и target-фичи контактов без RST-записи.

### 9.8 Stage 4B: object-aware policy targets (2026-12-15)

Файлы: `vgap_bot/playbook.py`, `vgap_bot/rule_engine.py`,
`vgap_bot/playbook_shadow.py`, `bots/tools/playbook_shadow_report.py`,
`arena/analysis/strategy-sources/playbooks-v0.json`, тесты
`tests/test_playbook.py`, `tests/test_rule_engine.py`,
`tests/test_playbook_shadow.py`, `tests/test_playbook_golden.py`. Матчи
PHost/JEV не запускались (только архивный shadow replay для golden).

**Схема.** `PlaybookRule.target_scope: "global" | "object"` (default
`global`), парсится из JSON, неизвестное значение — `PlaybookError`.
`object` при `scope: global` — L1-ошибка валидатора. Поле известное (не в
`extra`). В корпусе помечены `PB-GEN-LOG-001/002`, `PB-GEN-DEF-001/002`.

**RuleEngine.** Эффекты правил с `target_scope: object` сливаются в
`RuleEngineResult.object_targets[object_key][target]` (ключ —
`FeatureObject.key`, для once-per-empire scope — `empire:<race>`), а не в
глобальный `targets`. Внутри объекта — прежняя семантика
(`contributions`, `winner`, `losers`, equal-key конфликты с полем
`object`); межобъектных конфликтов нет. `policy()`/`targets` остаются
глобальными, поэтому `playbook_enforce` не видит object-цели. Добавлены
`object_policy(object_key=None)`, свойство `object_policies`, поля
`object_targets`/`object_policy` в `to_dict()`. Actions не изменились.
Counters `applies_to: all` остаются глобальными; merge/replace override
применяется к каждому объекту целевого правила, disable убирает их все.
`compile_playbook` помечает object-правила как `planned`; fuzz группирует
global и object правила раздельно и не падает.

**Shadow/golden.** `_summarize` добавляет `object_targets`
(`{object: {target: {value, winner, emitted_by}}}`) и counts
`object_targets`/`objects`; `policy`/`targets` глобальные.
`bots/tools/playbook_shadow_report.py` агрегирует новое поле per turn.
Golden `playbook-shadow-s6004-r1-t1-5` обновлён детерминированно:
`defense.dp_mode` переехал в `object_targets` (`planet:17`, `OV-GEN-01`),
на ходу 5 — `ship:108` с `logistics.*` от `PB-GEN-LOG-001`; конфликтов 0.

**Проверки.** Targeted: `tests.test_playbook tests.test_rule_engine
tests.test_playbook_shadow` 112 OK; golden дважды OK; fuzz 500 на
`playbooks-v0` accepted (40/40 правил сработали, 0 конфликтов);
полный набор 1971 OK (skipped=7); `ruff check` изменённых файлов чист.
Архивный shadow replay s6004, раса 1, ходы 1–10: 0 конфликтов,
`logistics.*` только в object targets кораблей, `defense.dp_mode` — по
планетам.

**Ограничения.** Потребителя object targets (планировщик/enforce) нет:
нужен слой настроек на корабль/планету. Fuzz не моделирует объекты.
Подробности: `PLAYBOOK-OBJECT-TARGETS.md`.

### 9.9 Stage 4F: `planet_native_type` (2026-12-15)

Добавлена planet-scope фича `planet_native_type` в
`vgap_bot/playbook_features.py`, чтобы разблокировать корпусные кандидаты
`PB-GEN-NAT-102..105` (налог/приоритет по типу аборигенов).

**Маппинг (`Planet.nrace` / `WorldPlanet.species`):** `0 -> "none"`,
`1 -> "humanoid"`, `2 -> "bovinoid"`, `3 -> "reptilian"`, `4 -> "avian"`,
`5 -> "amorphous"`, `6 -> "insectoid"`, `7 -> "amphibian"`,
`8 -> "ghipsoldal"`, `9 -> "silicoid"`. Неизвестный код (`<0` или `>9`) →
`FeatureUnavailable("planet_native_type", "unknown native species code ... (expected 0..9)")`
(не угадываем).

**Availability:** planet (object-scoped). Планета без natives (`species==0`)
возвращает точное значение `"none"` (не unavailable). Глобальный/чужой scope
даёт понятный `FeatureUnavailable` (`no object` / `planet feature on a ...`).

**Словарь:** `playbooks-v0.json` → `feature_vocabulary.extended.planet_native_type`
(`type=string`, `source=rst`, `availability=planet`, `status=implemented`).
Сами NAT-102..105 в `playbooks-v0.json` не добавлялись; в `CORPUS-RULES-v1.md`
помечены как "feature ready, rule candidate". В `playbooks-v1-draft.json` они
формализованы и используют строковые литералы (`planet_native_type ==
"avian"`, `in ["humanoid", ...]`) — общая грамматика выражений их
поддерживает, поэтому runtime-резолв не даёт `unresolved`.

**Тесты:** synthetic коды 0..9 + неизвестные (-1/10/99), planet без natives,
нет объекта, чужой scope, детерминизм, мягкая проверка реального G1 RST.
Targeted: `tests.test_playbook_features tests.test_playbook tests.test_rule_engine`
123 OK; `ruff check` изменённых файлов чист.

**Ограничения.** Нет probe/агрегации по типам аборигенов в империи; нет
правил v0/targeting на native_type; `test_playbook.py` счётчик словаря
обновлён 65→66. PHost/JEV не запускались.
