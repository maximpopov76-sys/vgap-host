# StrategyPlaybook shadow-survey (s6004, все расы, ходы 1–10)

Дата: 2026-12-15. Широкий shadow-прогон перед обсуждением enforce-гейта.
PHost/JEV не запускались; использован архив `s6004-t50-self-r1-11-std`.

## Команда

```bash
VGAP_PLAYBOOK_MODE=shadow \
VGAP_PLAYBOOK_BUNDLE="$PWD/arena/analysis/strategy-sources/playbooks-v0.json" \
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
  --match arena/matches/s6004-t50-self-r1-11-std \
  --from-turn 1 --to-turn 10 --out /tmp/opencode/shadow-wide --scratch /tmp/opencode

PYTHONPATH=. .venv/bin/python -m bots.tools.playbook_shadow_report \
  /tmp/opencode/shadow-wide --json /tmp/opencode/shadow-wide-report.json \
  --md /tmp/opencode/shadow-wide-report.md --top 15
```

## Итоги

- 110 replay-записей ход/раса; 106 shadow-записей (расы 1–11, ходы 1–10);
- **26 уникальных правил** из 40 сработали, всего **2085 срабатываний**;
- shadow-ошибок: **0**;
- конфликтов: **30** (15 ходов × 2 target'а, см. ниже);
- top-fired (число ходов/рас из 106):
  `PB-GEN-DEF-003` 106, `PB-GEN-ECO-001` 106, `PB-GEN-ECO-007` 99,
  `PB-GEN-EXP-003` 99, `PB-GEN-ECO-004` 95, `PB-GEN-LOG-003` 95,
  `PB-GEN-LOG-005` 94, `PB-GEN-LOG-001` 70, `PB-GEN-EXP-001` 64,
  `PB-GEN-ECO-003` 60, `PB-GEN-DEF-002` 60, `PB-GEN-DEF-004` 51.
- 14 правил не сработали на ранних ходах 1–10:
  `PB-GEN-ECO-005` (base_idle_turns), `PB-GEN-ECO-006`,
  `PB-GEN-DEF-001` (перекрыт override `OV-GEN-01` при PHost),
  `PB-GEN-LOG-004`, `PB-FED-ECO-003`, `PB-FED-MIL-003…007`,
  `PB-FED-MIL-009…011`, `PB-FED-EXP-002`.
  Часть из них — late/situational/anti-race правила, часть — заблокирована
  отсутствующими фичами.

## Unresolved (почему правила не сработали)

| Фича | Ходов | Правила |
|---|---:|---|
| `base_idle_turns` | 106 | `PB-GEN-ECO-005` |
| `target_has_fuel`, `target_is_planet` | 95 каждое | `PB-GEN-LOG-001`, `PB-GEN-LOG-002` |
| `own_minefield_near_path` | 9 | `PB-FED-MIL-011` |
| `planet_has_natives` | 4 | `PB-FED-EXP-002` |

`base_idle_turns`: в RST нет истории строительства базы — нужен state book
или чтение прошлых решений; `own_minefield_near_path`: в RST нет минных
полей; `target_*`: цель-контакт без записи в RST; `planet_has_natives` —
единичный случай (планета без записи/неизвестный владелец).

## Конфликты, которые нужно решить до enforce

15 ходов дали пары equal-key конфликтов:

- `PB-GEN-LOG-001` ↔ `PB-GEN-LOG-002` на `logistics.fuel_margin_pct`
  (20 vs 0) и `logistics.round_trip_when_no_refuel` (false vs true),
  победитель по id — `002`.

Причина: оба правила `scope: ship`, но пишут в **глобальный** target
(`logistics.*`); на одном ходу разные корабли матчатся под разные правила,
и движок видит конфликт глобальных значений. Для enforce это неверно:
нужен object-aware target/per-ship policy или явное правило приоритета
«есть ли на цели дозаправка» на уровне плана, а не id-tie-break.
До решения эти два правила нельзя включать в enforce как глобальные.

## Что это значит для enforce

1. Shadow-слой стабилен: 0 ошибок на 106 ходах/расах, команды не меняются.
2. Многие правила уже совпадают с текущим поведением (налог, колонии,
   доктрина, движки) — их enforce может быть безопасным первым шагом,
   но сначала нужно сверить policy target → настройки бота.
3. Нужны:
   - object-aware targets или per-object policy для ship/planet-правил
     (как минимум `PB-GEN-LOG-001/002`, `PB-GEN-DEF-001/002`);
   - закрытие/осознанное оставление unresolved (`base_idle_turns`,
     `own_minefield_near_path`, target-фичи);
   - прогон с `pconfig` + внешним контекстом на поздних ходах/расах;
   - явный whitelist правил для первого enforce и A/B на панели/пробах.
4. 14 несработавших правил пока не проверены на реальных данных; late и
   anti-race правила требуют отдельных сценариев/фикстур.

## Следующий шаг

Спроектировать минимальный `enforce`-гейт (mode=`enforce`, отдельный
whitelist target'ов/правил, запись применённых изменений в decision log,
обязательные тесты «off == shadow == enforce commands» для не-whitelisted
правил) и сначала включить только правила, чьи target'ы уже читаются
настройками бота. После этого — A/B на панели PHost и анализ проб.
