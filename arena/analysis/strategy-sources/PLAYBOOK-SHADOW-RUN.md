# StrategyPlaybook shadow-прогон на архиве s6004

Дата: 2026-12-15. Проверка Stage 3C на реальном архиве `s6004-t50-self-r1-11-std`
(раса 1, ходы 1–5) через `bots.tools.bot_replay`; PHost не запускался, JEV не
использовался.

## Команды

```bash
VGAP_PLAYBOOK_MODE=shadow \
VGAP_PLAYBOOK_BUNDLE="$PWD/arena/analysis/strategy-sources/playbooks-v0.json" \
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
  --match arena/matches/s6004-t50-self-r1-11-std \
  --race 1 --from-turn 1 --to-turn 5 \
  --out /tmp/opencode/shadow-replay --scratch /tmp/opencode
```

Контрольный прогон без shadow — тот же replay с `--out /tmp/opencode/off-replay`.

## Результаты

- TRN-команды всех 5 ходов **идентичны** (sha256): shadow не меняет приказы.
- Все обычные decision-записи идентичны (кроме timestamp); в каждом ходе
  добавлена ровно одна запись `kind=bookkeeping`, `command=playbook-shadow`.
- State book `.mp_player-playbook-1.json` создаётся рядом с RST и читается
  следующим ходом.
- Сработало 11–15 правил (уникальных 11–13) на ход; конфликтов — 0.
- Неразрешённые правила (8–12 на ход) в основном из-за внешних/missing фич:
  `esb` (OV-FED-01, PB-FED-MIL-005), `host_is_phost` (OV-GEN-01),
  `base_idle_turns` (PB-GEN-ECO-005), `fleet_tanker_count`
  (PB-FED-LOG-001, PB-GEN-LOG-004),
  `fleet_colony_freighter_count` (PB-GEN-EXP-001),
  `fleet_supply_freighter_count` (PB-GEN-ECO-002).

## Вывод

Shadow-режим работает end-to-end на архивных ходах без влияния на приказы.
Для приближения к enforce нужно:
1. закрыть 6 ролевых фич (`fleet_*_freighter/tanker_count`,
   `role_colony/supply_freighter`, `role_tanker`);
2. прокинуть внешние `esb`, `host_is_phost`, `base_idle_turns`,
   `own_minefield_near_path` из конфига/истории;
3. добавить 10 planned probes для измерения эффекта;
4. закрепить golden-фикстуру shadow-прогона и затем решать, какие правила
   можно включать в enforce.


## Повторный прогон после Stage 3D (ролевые фичи + pconfig)

После `dc7581a` (6 ролевых фич) и `c158ef9` (авточтение `host_is_phost`/`esb`
из `pconfig.src`, env/JSON-контекст):

- fired: 11–15 правил (уникальных 11–14) на ход, конфликтов 0;
- unresolved: **1–4 правила на ход** (было 8–12); features:
  `base_idle_turns` (PB-GEN-ECO-005), `own_minefield_near_path`
  (PB-FED-MIL-011), `target_has_fuel`/`target_is_planet` у
  PB-GEN-LOG-001/002 (контакт-цель без RST-записи);
- TRN-команды всех 5 ходов снова идентичны off-прогону (sha256).
