# StrategyPlaybook: схема, семантика и валидация

Дата: 2026-12-15. Статус: **draft / Stage 3 seed**. Автор: исследовательский
субагент (`arena/analysis/strategy-sources`).
Связанные документы: `SOURCE-INVENTORY.md`, `DERIVED-RULES-v0.md`,
`playbooks-v0.json`, `../STRATEGY-KNOWLEDGE-BASE.md`, `bots/STRATEGY-PROFILE.md`,
`bots/STRATEGY-EARLY-GAME.md`, `../patterns.json`, `../MEASUREMENT.md`.

## 1. Место в архитектуре

`StrategyPlaybook` — верхний слой знаний бота, над существующим
`StrategyProfile`:

```
StrategyPlaybook (этот документ)          знания: доктрина, правила, provenance
        │  compile()
        ▼
StrategyProfile (vgap_bot/strategy.py)    исполнимые веса фаз и counters
        │
        ▼
Planners (economy / military / expansion) конкретные решения хода
        │
        ▼
TRN-приказы + decision log
```

Плейбук **не исполняется ботом напрямую** и ничего не меняет в коде. Он
описывает знания так, чтобы их можно было проверить, скомпилировать в профиль
и проследить каждое действие до источника. Компиляция в `StrategyProfile` —
обязательная часть схемы: всё, что не выражается текущим профилем, помечается
`planned` и попадает в Stage 3 (см. §11).

## 2. Принципы

1. **Данные, а не код.** Правило — объект с полями, а не фрагмент Python.
2. **Правило первично, политика производна.** `policies` и `counters` в
   плейбуке собираются из правил; ручные значения допускаются только как
   `defaults` с явной пометкой.
3. **Каждое утверждение имеет provenance.** Чужой текст не копируется:
   пересказ + точная ссылка (файл/раздел/автор/год). Полные тексты остаются в
   `data/strategy-sources/` (gitignored).
4. **Уверенность явная.** `confirmed` (механика/два независимых источника) →
   `probable` → `disputed` → `hypothesis` → `obsolete`.
5. **Механика отдельно от стратегии.** Если правило верно только для HOST 3.x,
   PHost или при конкретной host-опции, это поля `mechanics_dependent` и
   `checked_against`, а не скрытое предположение.
6. **Всё проверяемо.** У правила есть `expected`/`probes` либо
   `no_probe_reason`; у действия — `action_bindings`; у правила-исключения —
   проверяемое условие.
7. **Детерминизм.** Одинаковые входные данные дают одинаковый результат,
   включая порядок применения правил (см. §9).

## 3. Файлы и форматы

- Канонический формат — **JSON** (`playbooks-v0.json`), потому что бот уже
  читает JSON-профили без внешних зависимостей; YAML принимается как
  эквивалент (`strategy.py` читает его при наличии PyYAML).
- Один файл может содержать **bundle** (`"playbooks": [ ... ]`, словари и
  реестр источников) или один плейбук (тогда корень — сам плейбук).
- Расширение `.json`, кодировка UTF-8, ключи в `snake_case`.
- Идентификаторы правил: `PB-<RACE|GEN>-<DOMAIN>-<NNN>` (например
  `PB-FED-MIL-004`), глобально уникальные в пределах корпуса.

## 4. Корневой объект плейбука

| Поле | Тип | Обяз. | Смысл |
|---|---|---|---|
| `id` | string | да | уникальный id, без пробелов |
| `version` | int ≥ 1 | да | версия содержимого |
| `format` | string | да | `strategy-playbook/1` |
| `race` | int 1..11 \| null | да* | номер расы |
| `general` | bool | да* | true для межрасового плейбука (тогда `race: null`) |
| `archetype` | enum | да | `economic`/`aggressive`/`defensive`/`capture`/`stealth`/`balanced` |
| `doctrine` | object | да | `{id, title, text, principles[]}` — NL-доктрина |
| `description` | string | нет | короткое описание |
| `extends_profile` | string \| null | нет | id существующего `StrategyProfile` (`vgap_bot/profiles/*.json`) |
| `context` | object | нет | `host`, `game_settings`, `sources`, `phases_covered` |
| `phases` | object | да | `early`/`mid`/`late`, см. §7 |
| `policies` | object | нет | значения по умолчанию: economy/fleet/expansion/defense/logistics/diplomacy |
| `rules` | array | да | правила, см. §6 |
| `counters` | array | нет | ситуативные переопределения, см. §8 |
| `overrides` | array | нет | адресные переопределения конкретных правил/фаз |
| `tests` | array | нет | unit/scenario/fuzz/coverage-тесты, см. §10 |
| `provenance` | object | да | `{authors, date, method, source_registry[], rights, confidence}` |

\* ровно одно из `race`/`general`.

## 5. Словари

### 5.1. Features (условия состояния)

Имена features подчиняются регулярке `[A-Za-z_][A-Za-z0-9_]*` — это
обязательно, потому что парсер выражений
(`vgap_bot.strategy.parse_expression`) не понимает точки в идентификаторах.
Строковые литералы при этом поддерживаются как значения сравнения:
`planet_native_type == "avian"`, `planet_native_type in ["humanoid",
"silicoid"]`. Пространства имён кодируются префиксом: `fleet_`, `planet_`,
`target_`, `context_`, `role_`, `in_`.

**Ядро (уже реализовано в `vgap_bot.strategy.METRICS`):**
`turn`, `bases`, `planets_owned`, `population`, `ship_count`, `firepower`,
`score`, `enemy_fleet_ratio`, `neighbor_race`, `threat_level`, `has_base`,
`tech_avg`, `money`, `minerals_ratio`.

**Расширения v0** (каждое объявлено в `feature_vocabulary.extended` с полями
`type`, `source` ∈ `rst|trn|decisions|host-log|config|context`, `availability`
∈ `global|planet|ship|target`, `unit`, `status` ∈ `implemented|planned`,
`description`):

- фаза/контекст: `in_early`, `in_mid`, `in_late`, `race`, `host_is_phost`,
  `esb`, `ship_limit_pct`;
- флот: `fleet_<role>_count`, `fleet_dry_count`, `fleet_fuel_ratio`,
  `fleet_free_colony_targets`, `fleet_low_warp_count`;
- корабль: `role_<role>`, `ship_cargo_capacity`, `ship_max_warp`;
- планета (object scope): `planet_owned`, `planet_population`,
  `planet_has_natives`, `planet_natives_population`, `planet_happiness`,
  `planet_climate`, `planet_defense`, `planet_factories`, `planet_mines`,
  `planet_has_base`, `planet_mineral_total`;
- цель (target scope): `target_is_planet`, `target_has_fuel`;
- империя: `empire_factories_ratio`, `empire_mines_ratio`;
- бой/доктрина: `enemy_carrier_detected`, `doctrine_is_offensive`,
  `own_minefield_near_path`;
- база: `base_idle_turns`.

Правило: **условие может ссылаться только на ядро или на объявленный feature**.
Неизвестный идентификатор — ошибка валидации (как сейчас в
`StrategyError: unknown metric`). Новый feature добавляется в реестр вместе с
пробой/источником, а не прямо в правило.

### 5.2. Policy targets (эффекты)

Эффект правила задаёт либо *policy target* (настройка планировщика), либо
*action id* (см. 5.3).

Формат target: `<domain>.<key>[.<subkey>]`, например
`economy.tax_policy`, `fleet.doctrine`, `fleet.roles.cruiser`,
`defense.mine_policy`, `planet.garrison_min_clans`.

Домены v0: `economy`, `fleet`, `expansion`, `defense`, `logistics`,
`diplomacy`, `tech`, `planet`.

Каждый target объявляется в `policy_vocabulary`:

```json
{
  "id": "fleet.doctrine",
  "type": "enum",
  "domain": "fleet",
  "values": ["defend", "raid", "siege", "hunt", "sweep", "patrol"],
  "bound_to": "MilitarySettings.doctrine",
  "status": "implemented"
}
```

`type` ∈ `int|float|percent|bool|enum|list|string`. `bound_to` — реальный
концепт бота или `null` (тогда `status: planned`). Валидатор сверяет
enum-значения с существующими словарями `vgap_bot.strategy` (`DOCTRINES`,
`FLEET_ROLES`, `BUILD_ITEMS`, `TAX_POLICIES`, `TECH_BIASES`, `STANCES`,
`COLONIZE_MODES`).

### 5.3. Action bindings

`action_bindings` связывает абстрактный action-id с конкретным понятием бота:

```json
{
  "build.ship_role": {
    "kind": "planner",
    "planner": "military",
    "field": "role_bias",
    "status": "implemented",
    "notes": "military.plan_military читает MilitarySettings.role_bias"
  },
  "mission.tow.low_engine_ship": {
    "kind": "mission",
    "value": 7,
    "const": "MISSION_TOW",
    "status": "implemented"
  },
  "terraform.assign": {
    "kind": "abstract",
    "description": "назначить терраформер на планету с climate != 50",
    "status": "planned"
  }
}
```

`kind` ∈ `planner | mission | policy | hull_phase | probe | base_fcode |
abstract`. `status` ∈ `implemented | planned`. Валидатор требует: каждый
action из `then.actions` существует в словаре; для `implemented`
существует реальный символ (константа миссии, поле планировщика, probe и т.д.).

### 5.4. Probes

Ссылки на именованные пробы из `bots/tools/pattern_probes.py`
(`probe_registry`). У пробы: `unit`, `source` ∈ `rst|trn|decisions|host`,
`status`, `definition`. Если подходящей пробы нет, правило обязано иметь
`no_probe_reason`, а пробел перечисляется в `probe_gaps` (Stage 3 добавит
пробу).

## 6. Rule object

```json
{
  "id": "PB-FED-MIL-004",
  "kind": "tactical",
  "title": "Thor против тяжёлых носителей, не против базы",
  "when": "enemy_carrier_detected and enemy_fleet_ratio < 1.0",
  "unless": "threat_level >= 4",
  "then": {
    "set": {"fleet.roles.cruiser": 2, "fleet.roles.carrier": 1},
    "actions": ["build.ship_role"]
  },
  "expected": [
    {"metric": "fleet_cruiser_count", "op": ">=", "value": 2, "within_turns": [1, 10]}
  ],
  "priority": 250,
  "scope": "fleet",
  "for_turns": 1,
  "cooldown": 0,
  "probes": [],
  "no_probe_reason": "боевой исход проверяется сценарным тестом в JEV, отдельной пробы нет",
  "objectives": ["fleet"],
  "source": ["FEDS.DOC §Thor", "FEDS.DOC §Playing The Feds"],
  "provenance": {
    "confidence": "high",
    "status": "probable",
    "mechanics_dependent": true,
    "checked_against": ["PHost formulas.html §Combat"],
    "extraction": "paraphrase"
  },
  "tags": ["federation", "carrier", "torpedo"],
  "conflicts_with": [],
  "notes": "E-S Bonus должен быть включён; при выключенном правило оспаривается."
}
```

| Поле | Тип | Обяз. | Смысл |
|---|---|---|---|
| `id` | string | да | `PB-...`, уникален |
| `kind` | enum | да | `mechanic/strategic/tactical/economic/diplomatic/pitfall` |
| `title` | string | да | краткая формулировка |
| `when` | expr | да | условие срабатывания |
| `unless` | expr \| null | да | исключение: если истинно, правило не срабатывает |
| `then.set` | object | нет* | целевые значения policy targets |
| `then.add` | object | нет* | аддитивные изменения (числа) |
| `then.append` | object | нет* | добавить в списки |
| `then.remove` | object | нет* | убрать из списков |
| `then.actions` | array | нет* | action-id из `action_bindings` |
| `expected` | array | да** | ожидаемые наблюдения: `{probe|metric, op, value, within_turns?}` |
| `priority` | int 0..999 | да | см. §9 |
| `scope` | enum | да | `global/race/phase:<name>/diplomacy/fleet/ship/planet/target` |
| `target_scope` | enum | нет | `global` (default) или `object`: эффекты правила сливаются в общий target-map или в карту на объект (`ship:<id>`, `planet:<id>`, …); `object` допустим только при не-глобальном scope, см. `PLAYBOOK-OBJECT-TARGETS.md` |
| `for_turns` | int ≥ 1 | нет | условие должно держаться N ходов (hysteresis) |
| `cooldown` | int ≥ 0 | нет | ходов до повторного срабатывания |
| `probes` | array | нет | пробы, связанные с правилом |
| `no_probe_reason` | string | если `probes` пуст | почему пробы нет |
| `objectives` | array | нет | какие цели покрывает (для coverage) |
| `source` | array | да | ссылки на `source_registry` |
| `provenance` | object | да | уверенность/статус/механика/извлечение |
| `tags` | array | нет | свободные метки |
| `conflicts_with` | array | нет | явные конфликты |
| `notes` | string | нет | оговорки |

\* хотя бы один из `set/add/append/remove/actions`.
\** либо `expected`, либо `no_probe_reason`.

Ограничение: `set` и `actions` не должны ссылаться на один и тот же target
дважды в одном правиле; unknown target/action/feature — ошибка.

## 7. Фазы

```json
{
  "early": {
    "turns": [1, 20],
    "exit_when": "bases >= 2 or turn >= 20",
    "objectives": {"expand": 6, "economy": 6, "fleet": 3, "defend": 3, "tech": 4, "diplomacy": 2},
    "objective_metrics": {
      "expand": ["planets_owned", "population"],
      "economy": ["money", "empire_factories_ratio"]
    },
    "policies": {"economy": {"tax_policy": "growth"}, "fleet": {"doctrine": "defend"}},
    "coverage": {"status": "pilot", "rules": 10}
  },
  "mid": {"turns": [21, 60], "exit_when": "enemy_fleet_ratio > 1.5 or turn >= 60", "...": "..."},
  "late": {"objectives": {"fleet": 7, "defend": 5, "capture": 5}, "coverage": {"status": "stub"}}
}
```

Семантика фаз наследуется от `StrategyEngine`:

- `turns` задают нижнюю границу и стартовую фазу;
- `exit_when` (alias `next_when`) должен продержаться `PHASE_NEXT_WHEN_TURNS`
  (2) хода подряд; фаза никогда не откатывается назад (`PhaseBook`);
- `late` без `turns` — открытая фаза-ловушка, она обязана быть последней;
- фазы покрывают игру без дыр (L1-ошибка иначе);
- `coverage.status` `stub` допустим только для фаз без правил v0 и даёт
  предупреждение, а не ошибку.

`objectives` сохраняют шкалу 0..10 и словарь `OBJECTIVES` из
`vgap_bot.strategy`. `objective_metrics` — какие реальные метрики измеряют цель
(это связывает веса с пробами/тестами).

## 8. Counters и overrides

Counter — правило с более высоким приоритетом, применяемое поверх фазы:

```json
{
  "id": "C-FED-01",
  "when": "neighbor_race == 2",
  "unless": null,
  "priority": 350,
  "applies_to": "all",
  "mode": "merge",
  "set": {"fleet.doctrine": "defend", "defense.mine_policy": "chokepoints"},
  "actions": ["mission.lay_mines"],
  "source": ["FEDS.DOC §Anti-Lizards"],
  "provenance": {"confidence": "high", "status": "probable", "mechanics_dependent": false}
}
```

`applies_to`:

- `all` — глобальное переопределение (участвует в общем слиянии по §9);
- `phase:<name>` — только в этой фазе;
- `rule:<id>` — адресно к правилу:
  - `mode: merge` (по умолчанию) — эффекты counters применяются после цели;
  - `mode: replace` — эффекты цели заменяются;
  - `mode: disable` — цель не срабатывает.

`overrides` в корне плейбука — те же объекты; разделение чисто семантическое:
`counters` описывают ситуацию («против лизарда обороняться»), `overrides` —
адресную замену конкретного правила («при ESB < 50 Diplomacy заменить на
Missouri»). Валидатор требует существования `rule:<id>`/`phase:<name>`.

## 9. Приоритеты и разрешение конфликтов

Диапазоны приоритетов:

| Диапазон | Класс |
|---|---|
| 0–99 | фон/дефолты |
| 100–199 | политика фазы |
| 200–299 | расовая доктрина |
| 300–399 | counters (ситуация) |
| 400–499 | overrides/исключения |
| 500–599 | аварийные (survive) |

Алгоритм применения одного хода:

1. Определить фазу (`turns` + `exit_when` с hysteresis из §7).
2. Собрать активные правила: `when` истинно и `unless` ложно, выдержан
   `for_turns`, не в `cooldown`, не отключено override-ом.
3. Применить counters/overrides согласно `applies_to`/`mode`.
4. Отсортировать активные правила по возрастанию
   `(priority, scope_rank, specificity, id)`, где
   `scope_rank`: global 0, race 1, phase 2, diplomacy 3, fleet 4,
   planet/ship/target 5; `specificity` = число сравнений в `when` (+1 при
   непустом `unless`).
5. Слиять эффекты по порядку: `set` перезаписывает, `add` суммирует,
   `append` добавляет уникальные значения, `remove` удаляет. Последний по
   порядку побеждает для скаляров.
6. Записать в decision log для каждого target: `value`, `emitted_by`
   (цепочку правил), проигравшие правила и причину (`priority`,
   `scope`, `specificity`, `override`).

Правило с `target_scope: object` проходит те же шаги 4–6, но в отдельной
target-map своего объекта (`ship:<id>`, `planet:<id>`, …): конфликт
возникает только между правилами на одном объекте, а глобальные и
объектные значения не смешиваются. Подробности и ограничения:
`PLAYBOOK-OBJECT-TARGETS.md`.

**Обязательные ошибки конфликтов:**

- два активных правила задают один target разными значениями и у них равны
  `priority`, `scope_rank` и `specificity`;
- явный `conflicts_with` и оба активны без разрешающего приоритета/override;
- counter/override ссылается на несуществующее правило/фазу;
- действие, на которое нет binding.

Старшинство `specificity` меньше приоритета: приоритет всегда главнее
конкретности. `id` используется только как последний детерминированный
tie-break и всегда порождает предупреждение, а не молчаливое решение.
`conflicts_with` может ссылаться на правило из другого плейбука, если они
слоятся (общий + расовый): валидатор обязан проверять ссылки глобально по
всем загруженным плейбукам, а не в пределах одного файла.

## 10. Валидация и трассируемость

Уровни (реализуемы как `strategy_playbook validate` в Stage 3):

### L0 — синтаксис
JSON Schema; обязательные поля; уникальные id; regex id; enum-значения;
выражения парсятся общим парсером (`strategy.parse_expression` /
`playbook.parse_feature_expression`, включая строковые литералы); features
объявлены;
actions привязаны; источники существуют; `expected` или `no_probe_reason`.

### L1 — семантика
Фазы без дыр и без `late` в середине; objectives 0..10 и из словаря;
policy targets из словаря; role/build item/tax/tech/stance значения из
словарей `vgap_bot.strategy`; `extends_profile` существует и валиден;
`race` 1..11 или `general`.

### L2 — трассируемость
- каждое действие → минимум одно правило (`action_usage`);
- каждое правило → источник из `source_registry` и provenance;
- каждое правило → `probe`/`expected` либо `no_probe_reason` (→ `probe_gaps`);
- каждая проба → запись в `probe_registry`;
- каждый policy target → правило, которое его задаёт, или явный `default`;
- каждый counter/override → существующее правило/фазу;
- обратный отчёт: правила без действий, действия без правил, пробы без правил.

### L3 — покрытие и конфликты (статически + выборкой)
- покрытие по фазам/целям/расам/scope: сколько правил и действий;
- недостижимые правила: `when` противоречив (`turn < 5 and turn > 10`),
  `unless` идентичен `when`, правило в фазе, которая никогда не активна,
  правило отключено безусловным override;
- всегда-истинные правила (`when` — тавтология);
- затенённые правила: правило с более высоким приоритетом задаёт тот же
  target при надмножестве условий;
- конфликты по §9;
- фаза-заглушка (`coverage.status: stub`) — предупреждение.

### L4 — seed/fuzz checker
Детерминированный генератор миров: `random.Random(seed)`, `samples` штук.
Каждый sample — словарь features из объявленных доменов с инвариантами:

- `turn ≥ 1`, `in_early ⇔ turn ≤ 20` (в v0), `in_mid ⇔ 21..60`, `in_late` иначе;
- `bases ≤ planets_owned`, `has_base ⇔ bases ≥ 1`;
- `tech_avg ∈ [1,10]`, `threat_level ∈ [0,5]`, `neighbor_race ∈ [0,11]`;
- счётчики ролей ≥ 0, `fleet_dry_count ≤ ship_count`;
- `esb ∈ [0,100]`, `ship_limit_pct ∈ [0,1]`;
- object-scope features генерируются для планеты/корабля/цели.

На каждом sample прогоняется тот же алгоритм §9. Отчёт:

```json
{
  "seed": 20261215, "samples": 500,
  "rules": {"fired": 37, "never_fired": 3, "always_fired": 0},
  "conflicts": [],
  "unbound_actions": [],
  "actions_without_rule": [],
  "out_of_scope": [],
  "fired_but_no_effect": [],
  "histogram": {"PB-GEN-EXPLORE-001": 312}
}
```

Порог приёмки: `conflicts = unbound_actions = out_of_scope = fired_but_no_effect = 0`;
`never_fired` перечисляется явно с причиной (условие редкое/неверное).

### L5 — сценарные тесты
Фиксированный мир (golden RST-архив или hand-made fixture) → ожидаемые
срабатывания и пробы. Выполняется в JEV/арена-прогоне, сравнивается с
`expected`. Один тест = один сценарий, без рандома.

### Критерии приёмки плейбука
L0–L2 без ошибок, L3 без конфликтов и недостижимых правил (или с
документированными исключениями), L4 с нулём конфликтов/непривязанных
действий, L5 хотя бы один сценарный тест на фазу.

## 11. Компиляция в StrategyProfile и связи с проектом

`compile(playbook) → StrategyProfile` (Stage 3):

| Из плейбука | В `StrategyProfile` |
|---|---|
| `race`/`general` | `race` или дефолтный профиль |
| `archetype` | `archetype` |
| `phases.<name>.turns` | `phases.<name>.turns` |
| `phases.<name>.exit_when` | `phases.<name>.next_when` |
| `phases.<name>.objectives` | `phases.<name>.objectives` |
| правила с `set` на `economy.*`/`fleet.*`/`diplomacy.*`/`tech.bias` | поля `economy/fleet/diplomacy` фазы (победитель по §9) |
| counters с `applies_to: all` и совместимыми эффектами | `counters[]` (порядок по возрастанию приоритета, «последний побеждает») |
| всё остальное (`actions`, `planet.*`, `logistics.*`, `defense.*`) | остаётся как `planned` до реализации движка |

Связи:

- `bots/STRATEGY-PROFILE.md` — определяет нижний исполнимый слой; плейбук
  обязан быть его надмножеством, а не заменой.
- `vgap_bot/profiles/*.json` — существующие профили; `extends_profile`
  ссылается на них, `compile` не должен ломать их поля.
- `arena/analysis/patterns.json` — *наблюдаемые* дефекты/механизмы; правило
  плейбука ссылается на `probe` из паттерна или его `threshold`. Открытый
  паттерн без правила-противодействия = пробел покрытия; правило с тем же
  probe/op/value = намерение исправить паттерн.
- `bots/rules/cards/*.json` и `bots/rules/SUMMARY.md` — статистические
  draft-профили из реальных игр; используются как дополнительное
  свидетельство (`provenance.checked_against`) и для `status: disputed`,
  а не как источник истины.
- `arena/analysis/MEASUREMENT.md` + `bots/tools/pattern_probes.py` — пробы и
  пороги; новые пробы добавляются туда в Stage 3.
- `bots/STRATEGY-EARLY-GAME.md` — основной проектный источник общего
  early-game плейбука.
- `specs/phost-docs/formulas.html` — проверка механики для
  `mechanics_dependent`-правил (Happiness, Taxation, Population Growth,
  Ground Combat, Mine Hits, Combat).

## 12. Минимальный пример плейбука

```json
{
  "format": "strategy-playbook/1",
  "id": "fed-core-v0",
  "version": 1,
  "race": 1,
  "general": false,
  "archetype": "economic",
  "doctrine": {
    "id": "torp-refit-attrition",
    "title": "Федерация: торпеды, рефит, антиклок",
    "text": "Экономика двойного налога и Super Refit важнее ранней агрессии.",
    "principles": ["Налоги → базы → флот", "Loki там, где клоакеры"]
  },
  "extends_profile": "fed-economic-v1",
  "phases": {
    "early": {"turns": [1, 20], "exit_when": "bases >= 2 or turn >= 20",
      "objectives": {"expand": 6, "economy": 6, "fleet": 3, "defend": 3, "tech": 4}},
    "mid": {"turns": [21, 60], "exit_when": "enemy_fleet_ratio > 1.2 or turn >= 60",
      "objectives": {"fleet": 6, "defend": 5, "tech": 5}},
    "late": {"objectives": {"fleet": 8, "score": 6}, "coverage": {"status": "stub"}}
  },
  "rules": [
    {
      "id": "PB-FED-MIL-001",
      "kind": "strategic",
      "title": "Loki прикрывает ключевые планеты",
      "when": "threat_level >= 2 and fleet_escort_count < 2",
      "unless": "neighbor_race == 2",
      "then": {"set": {"fleet.roles.escort": 2, "fleet.doctrine": "hunt"},
               "actions": ["mission.patrol.loki", "build.ship_role"]},
      "expected": [{"metric": "fleet_escort_count", "op": ">=", "value": 2,
                    "within_turns": [1, 10]}],
      "priority": 230,
      "scope": "fleet",
      "probes": [],
      "no_probe_reason": "эффект виден в боевых исходах, не в пробе",
      "objectives": ["defend"],
      "source": ["FEDS.DOC §Playing The Feds", "VGAPHINT.TXT §V.A"],
      "provenance": {"confidence": "high", "status": "probable",
                     "mechanics_dependent": true,
                     "checked_against": ["RACE_01.TXT §Федерация"],
                     "extraction": "paraphrase"},
      "tags": ["federation", "anti-cloak"],
      "conflicts_with": []
    }
  ],
  "counters": [],
  "overrides": [],
  "tests": [{"id": "T-FED-01", "kind": "unit", "given": {"threat_level": 3,
             "fleet_escort_count": 0, "neighbor_race": 7},
             "expect": {"fires": ["PB-FED-MIL-001"], "conflicts": 0}}],
  "provenance": {
    "authors": ["research subagent"],
    "date": "2026-12-15",
    "method": "source extraction + own paraphrase",
    "source_registry": ["FEDS.DOC §Playing The Feds", "VGAPHINT.TXT §V.A"],
    "rights": "internal only; third-party texts stay in data/",
    "confidence": "medium"
  }
}
```

## 13. Что сознательно не входит в v0

- Функции в выражениях (`count(...)`, `exists(...)`) — хватит текущей
  грамматики; расширение потребует нового парсера и версии формата.
- Строковые литералы в выражениях (`doctrine == "hunt"`) — вместо этого
  boolean-флаги (`doctrine_is_offensive`).
- Временные ряды (тренды, скользящие окна) — только `for_turns`/`cooldown`
  через state book.
- Полный JSON Schema как отдельный файл: в v0 достаточно таблиц §4/§6 и
  примера §12; в Stage 3 — `strategy-playbook.schema.json` рядом с кодом
  валидатора.
- Автоматическое разрешение конфликтов между источниками (1994 vs 2005,
  HOST vs PHost): конфликт фиксируется (`status: disputed`), решает эксперт
  или JEV-тест.
