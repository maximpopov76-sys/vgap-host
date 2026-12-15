# StrategyProfile — стандарт описания стратегии бота

Единый язык для трёх вещей: ручных стратегий нашего бота, поведения старых
ботов и закономерностей, извлечённых из исторических партий. Утверждён как
M1 роадмапа.

## 1. Зачем

Стратегия — это данные, а не код. Тогда её можно:

- сравнивать между расами и версиями;
- извлекать из игр и ботов;
- подкручивать весами, не меняя движок;
- проверять в турнире.

## 2. Схема

Формат — YAML (JSON тоже валиден). Полный пример:

```yaml
id: fed-economic-v1
version: 1
race: 1
archetype: economic          # economic | aggressive | defensive | capture | stealth | balanced
description: "Федерация: экономика и Super Refit."

phases:
  early:
    turns: [1, 20]
    objectives:              # веса 0..10
      expand: 5
      economy: 5
      fleet: 2
      defend: 3
      tech: 3
      diplomacy: 1
    economy:
      tax_policy: growth     # growth | balanced | max
      build_priority: [colony_freighter, supply_freighter, factories]
      colonize: best_utility # nearest | best_utility | minerals
    fleet:
      roles:                 # желаемое число кораблей роли
        colony_freighter: 5
        supply_freighter: 2
        warship_small: 1
      doctrine: defend       # defend | raid | siege | hunt
    diplomacy:
      stance: neutral        # neutral | friendly | hostile
    next_when: "bases >= 2 or turn >= 20"
  mid:
    turns: [21, 60]
    objectives: {expand: 4, economy: 4, fleet: 5, defend: 4, tech: 5, deny: 3}
    economy: {tax_policy: balanced, build_priority: [base, factories, warship]}
    fleet: {doctrine: raid}
    diplomacy: {stance: neutral}
    next_when: "enemy_fleet_ratio > 1.5"
  late:
    objectives: {fleet: 7, defend: 5, capture: 5, deny: 4, score: 5}
    fleet: {doctrine: siege}
    diplomacy: {stance: hostile}

counters:                     # приоритет над фазой
  - when: "neighbor_race in [3, 4]"      # клоакеры
    then:
      fleet:
        roles: {warship_medium: 3}
        doctrine: hunt
  - when: "neighbor_race in [9]"
    then:
      tech_bias: weapons
      fleet: {doctrine: sweep}
```

## 3. Словарь

### 3.1. Архетипы

| Архетип | Смысл |
|---|---|
| `economic` | рост экономики, затем флот |
| `aggressive` | раннее давление, захват |
| `defensive` | оборона, мины, выжидание |
| `capture` | захват чужих кораблей/планет |
| `stealth` | клоаки, диверсии, разведка |
| `balanced` | адаптация по ситуации |

### 3.2. Цели (`objectives`)

| Цель | Что оптимизирует |
|---|---|
| `survive` | не потерять последние планеты/флот |
| `expand` | новые планеты и население |
| `economy` | производство, налоги, логистика |
| `tech` | технологии и апгрейды |
| `fleet` | число и качество кораблей |
| `defend` | защита своих миров и баз |
| `deny` | мины, саботаж, перехват, «сушка» противника |
| `capture` | захват кораблей/планет |
| `diplomacy` | отношения, союзы |
| `score` | итоговый счёт |

### 3.3. Метрики условий

Доступны в выражениях `next_when`/`when`:

- `turn`, `bases`, `planets_owned`, `population`, `ship_count`,
  `firepower`, `score`;
- `enemy_fleet_ratio` (наш firepower / ближайшего врага),
- `neighbor_race` (номер расы ближайшего соседа),
- `threat_level` (0..5), `has_base`, `tech_avg`;
- `money`, `minerals_ratio`.

Выражения простые: сравнения, `and/or/not`, `in [..]`, числа.

## 4. Как это использует бот

```
StrategyProfile (YAML)
        │
        ▼
StrategyEngine: выбрать фазу (turns / next_when) и активные counters
        │
        ▼
Веса целей + параметры (tax_policy, build_priority, doctrine, ...)
        │
        ▼
Planners: economy, fleet, military, diplomacy
```

Правила:

1. `counters` применяются поверх фазы (последний подходящий побеждает).
2. Веса целей нормализуются; планировщики берут их как приоритеты.
3. Всё, что не задано, берётся из дефолтов расового профиля
   (`research/RACE-PROFILES.md`).

## 5. Валидация

- `id` уникален, `version` целое.
- `race` в 1..11.
- `objectives` 0..10, неизвестные цели запрещены.
- `phases` покрывают игру без дыр (или заданы `turns`).
- `build_priority` и `roles` из фиксированного словаря.
- `when`/`next_when` разбираются парсером выражений.
- Ошибка валидации = бот не стартует, а не «молча игнорирует».

## 6. Откуда берутся профили

| Источник | Как превращается |
|---|---|
| Ручная стратегия | пишется напрямую в YAML |
| Аудит бота (`research/BOT-LOGIC.md`) | решения бота переводятся в веса и параметры |
| Исторические партии | признаки победителей → веса |
| Расовый профиль | дефолтные значения |

## 7. Версии

- `version: 1` — текущая.
- Изменение схемы требует новой версии и миграции профилей.
- Профили хранятся в `bots/profiles/<id>.yaml` (создать при первой
  реализации).
