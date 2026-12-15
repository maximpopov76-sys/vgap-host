# StrategyPlaybook enforce gate: план Stage 4A

Дата: 2026-12-15. Основание — shadow-survey на s6004 (106 ходов/рас, 26/40
правил, 0 ошибок, 30 конфликтов `PB-GEN-LOG-001/002` на глобальных
`logistics.*` при ship-scope).

## Ключевая проблема текущего shadow

Shadow запускается **после** `plan_economy`/`plan_military` и только пишет
bookkeeping-запись. Чтобы правила реально влияли на бота, их policy targets
нужно применить **до** планирования (к `EconomySettings`/`MilitarySettings`),
иначе приказы уже сформированы.

## Архитектура opt-in enforce

```
mode = off | shadow | enforce   (по умолчанию off; CLI/env/аргумент)
```

- `off` — как сейчас, ничего не импортируется/не читается/не пишется.
- `shadow` — как сейчас: после планирования, один bookkeeping
  `playbook-shadow`, приказы не меняются.
- `enforce` — новый pre-plan проход:
  1. `world`, `state`, исходные `settings`/`military_settings` уже готовы,
     но `alchemy`/`plan_economy`/`plan_military` ещё не вызваны;
  2. `FeatureContext(world, rst, strategy=state, turn, race, tasks=())` +
     внешний контекст (`pconfig.src`, env/JSON, `playbook_context`);
  3. один `RuleEngine.step` со state book `.mp_player-playbook-<race>.json`;
  4. **whitelist** policy targets применяется к рабочей копии настроек:
     - `economy.tax_policy` → `EconomySettings.tax_policy`
     - `economy.credit_reserve` → `EconomySettings.credit_reserve`
     - `fleet.doctrine` → `MilitarySettings.doctrine`
     - `fleet.roles.<role>` → `MilitarySettings.role_bias` (только роли,
       которые реально понимает `plan_military`; неизвестные — skipped)
     - `logistics.dry_streak_limit` → `MilitarySettings.fuel_wait_limit`
  5. только после этого идут `alchemy`/`plan_economy`/`plan_military`;
  6. результат и применённые/пропущенные targets пишутся в один
     bookkeeping `Decision(command=playbook-enforce, rule_ref=bot:playbook:<id>`)
     и `TurnPlan.playbook_enforce`; ошибки перехватываются и не роняют ход
     (fallback к исходным настройкам).
- В enforce-режиме post-plan shadow не запускается (чтобы не делать два
  `step` за ход); трасса pre-plan уже логируется. Task-зависимые правила,
  которым нужны `ShipTask`/target-фичи, в pre-plan честно попадают в
  `unresolved` и **не** применяются; для них позже можно добавить второй
  безопасный проход/object-aware targets.

## Почему такой whitelist

В `PLAYBOOK-CODE-AUDIT.md` §3 только 7 policy targets реально читаются
планировщиками; остальные либо сохраняются в профиле без эффекта, либо
поля настроек пока не существует. Whitelist v0 ограничен теми, что уже
имеют прямой рычаг в `EconomySettings`/`MilitarySettings`, поэтому эффект
можно измерить пробами/панелью без выдуманных полей.

## Что НЕ включаем в первый enforce

- `PB-GEN-LOG-001/002` (`logistics.fuel_margin_pct`,
  `logistics.round_trip_when_no_refuel`) до object-aware target'ов:
  сейчас они дают equal-key конфликт на глобальном target при ship-scope.
- `PB-GEN-DEF-001/002` (`defense.dp_mode`) — глобальный target при
  planet-scope; при PHost override снимает 001, но object-aware семантика
  нужна до enforce.
- Цели, которых нет в настройках (`happy_target`, `native_tax_target`,
  `preferred_warship`, `mine_policy`, `garrison_min_clans`, ...) —
  сначала поля/реализация, потом enforce.

## Критерии приёмки Stage 4A

1. `off` и `shadow` не меняют существующее поведение (все прежние тесты,
   golden shadow, TRN-команды).
2. `enforce` включается только явно; ошибки bundle/движка не роняют TRN.
3. Применяются только whitelisted targets; все остальные policy/actions
   попадают в `skipped` с причиной.
4. Применённые изменения видны в `Decision.inputs`/`TurnPlan.playbook_enforce`
   и проходят `Decision.validate()`.
5. Есть unit/интеграционные тесты на G1/player1.rst и synthetic bundle;
   ruff/полный набор зелёные.
6. После этого — A/B на панели PHost/пробах: сравнить `off` vs `enforce`
   по MP, пробам, предупреждениям/ошибкам хоста; только затем принимать
   какие-либо правила в постоянный workflow.

## Rule-level allowlist (R3, реализовано 2026-12-16)

Поверх target-whitelist добавлен фильтр по правилам: env
`VGAP_PLAYBOOK_RULES` (или аргумент `rules=` / `PlayerBot(playbook_rules=...)`
/ CLI `--playbook-rules`) — comma/semicolon-separated rule id и
`fnmatch`-паттерны вида `PB-GEN-DEF-*`. Пусто/не задано — все правила
(обратная совместимость), явный пустой аргумент — ни одного. Валидируется
полный бандл, движку отдаётся отфильтрованная копия: disallowed правила не
fired, не эмитя targets и не пишут state book; counters/overrides
сохраняются по своему id или по разрешённой цели `rule:<id>`. В payload —
`rules_filter`/`rules_allowed`/`rules_skipped`. Подробности и примеры —
`PLAYBOOK-ENFORCE-IMPLEMENTATION.md`, раздел «Rule-level allowlist (R3)».

## Открытые вопросы для последующего обсуждения

- Как задавать object-scoped targets (например,
  `ship.<id>.logistics.fuel_margin_pct`) и как их компилировать в действия
  планировщика.
- Какие отсутствующие поля настроек (`dp_mode`, `mine_policy`,
  `preferred_warship`, `happy_target`, ...) реализовать первыми.
- Как A/B проводить воспроизводимо: seed-серия, панель, пробы, бюджет
  времени/денег.
