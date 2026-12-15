# Object-aware policy targets

Дата: 2026-12-15. Статус: Stage 4B реализован в `vgap_bot/playbook.py`,
`vgap_bot/rule_engine.py`, `vgap_bot/playbook_shadow.py`.
Связанные документы: `PLAYBOOK-SCHEMA.md`, `PLAYBOOK-CODE-AUDIT.md` §9.8,
`PLAYBOOK-SHADOW-SURVEY.md`, `PLAYBOOK-GOLDEN.md`.

## Зачем

Правила со `scope: ship|planet` писали в **глобальные** policy targets
(`logistics.fuel_margin_pct`, `defense.dp_mode`). Два правила на разных
кораблях/планетах давали один target с разными значениями и одинаковым
ключом `(priority, scope_rank, specificity)` — движок разрешал это
tie-break'ом по id и записывал equal-key конфликт (survey s6004: 30 таких
конфликтов `PB-GEN-LOG-001 ↔ PB-GEN-LOG-002`; на G1 —
`PB-GEN-DEF-001 ↔ PB-GEN-DEF-002`). Для enforce это неверно: разные объекты
не должны конкурировать за одно значение.

## Схема

Новое необязательное поле правила:

```json
{"id": "PB-GEN-LOG-001", "scope": "ship", "target_scope": "object", "...": "..."}
```

| Значение | Смысл |
|---|---|
| `global` (default) | эффекты сливаются в один `RuleEngineResult.targets` — прежнее поведение |
| `object` | эффекты сливаются в `RuleEngineResult.object_targets[object_key]` |

- Неизвестное значение — `PlaybookError` при загрузке.
- `target_scope: object` допустим только для не-глобального scope:
  `scope: global` + `object` даёт L1-ошибку валидатора.
- Поле известное: оно не попадает в `extra` и не порождает warning.

В v0 помечены `PB-GEN-LOG-001`, `PB-GEN-LOG-002`, `PB-GEN-DEF-001`,
`PB-GEN-DEF-002`; остальные правила остаются `global`.

## Семантика RuleEngine

Ключ объекта — `FeatureObject.key` (`<kind>:<id>`, например `ship:108`,
`planet:17`). Для scope, который вычисляется один раз на империю
(`fleet`, `race`, `diplomacy`, `phase:*`), используется `empire:<race>`.

Внутри каждого объекта действует ровно та же семантика merge, что и для
глобальных targets:

- порядок `(priority, scope_rank, specificity, id, object_key, sequence)`;
- `set` перезаписывает, `add` суммирует, `append` добавляет уникальное,
  `remove` удаляет;
- у каждого target есть `contributions`, `winner`, `losers` с причиной;
- equal-key конфликт фиксируется в `conflicts` с полем `object`, но только
  внутри одного объекта: у разных объектов разные карты, поэтому
  межобъектных конфликтов не бывает.

`RuleEngineResult`:

- `targets`/`policy()` — по-прежнему только глобальные значения (enforce
  читает именно их и не может случайно применить object-цель);
- `object_targets: {object_key: {target: record}}` — та же структура
  записи (`value/removed/emitted_by/winner/status/bound_to/domain/
  contributions/losers`);
- `object_policy(object_key)` и свойство `object_policies` — победившие
  значения (без key — вся карта);
- `to_dict()` добавляет `object_targets` и `object_policy`;
  `planned`/`status/bound_to/domain` для object-целей заполняются по
  аналогии, planned-записи содержат `object`.

Actions записываются как раньше — один раз на сработавшее правило/объект в
общем `actions`.

Counters/overrides:

- counters `applies_to: all` остаются глобальными (у них нет объекта);
- `applies_to: rule:<id>` с `mode: merge|replace` применяется к каждому
  объекту, на котором сработало правило; `mode: disable` убирает все его
  object-эмиссии;
- фаза/`applies_to: phase:<name>` не меняются.

## Shadow и golden

`playbook_shadow._summarize` добавляет компактное
`object_targets: {object: {target: {value, winner, emitted_by}}}` и counts
`object_targets` (число записей) и `objects` (число объектов). `policy` и
`targets` остаются глобальными. Golden
`arena/golden/playbook-shadow-s6004-r1-t1-5/expected.json` обновлён:
`defense.dp_mode` ушёл из глобальных targets в `object_targets`
(`planet:17`, winner `OV-GEN-01`), на ходу 5 добавился `ship:108`
(`logistics.*` от `PB-GEN-LOG-001`).

## Ограничения и следующий шаг

- Stage 4C добавил первого потребителя: `defense.dp_mode` на `planet:*`
  применяется в `plan_economy`/enforce (см. `PLAYBOOK-OBJECT-CONSUMER.md`).
- Stage 4E добавил post-plan потребителя ship targets:
  `logistics.fuel_margin_pct`/`round_trip_when_no_refuel` на `ship:*`
  корректируют парную топливную загрузку уже спланированной задачи (см.
  `PLAYBOOK-SHIP-CONSUMER.md`). Прочие ship targets остаются skipped.
- `compile_playbook` помечает object-правила как `planned` (в
  `StrategyProfile` нет объектного слоя).
- Fuzz не моделирует объекты (один sample = один мир): global и object
  правила группируются раздельно, поэтому межобъектные конфликты там не
  проверяются; это покрыто unit-тестами RuleEngine.
- Следующий шаг: post-plan consumer для ship logistics object targets и A/B
  на панели/пробах (default остаётся off).
