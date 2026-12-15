# T8: приёмка кандидатной панели TaskLedger (enforce)

- **Дата:** 2026-12-15
- **Проект:** `/home/max/Coding/VPA/test_host`
- **Задача:** прогнать кандидатную панель в `VGAP_INTENT_MODE=enforce` и проверить приёмку по `arena/analysis/TASK-LEDGER-SPEC.md` §7.4.
- **Итоговый вердикт: НЕ ПРИНЯТО.** Панель отыграна полностью и без ошибок хоста в смысле `errors: []`/`replay_ok 3/3`, но кандидат хуже baseline по счёту, целевым пробам и жёстким инвариантам; кроме того, в матчах кандидата PHost 143 раза выдал Red Alert и проигнорировал ход игрока.

---

## 1. Прогон

```
cd /home/max/Coding/VPA/test_host
VGAP_INTENT_MODE=enforce .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate \
  --out arena/analysis/panels/candidate \
  --baseline arena/analysis/panels/baseline
```

- **Длительность:** 3 матча — 619.0 с (193.8 + 212.7 + 212.6), т.е. 10 мин 19 с; панель целиком от 03:40:06 до записи `panel.json` в 03:51:58 ≈ **11 мин 52 с**.
- **Версии:** baseline `bot_version = 4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`; candidate `bot_version = df98966774c326ff0ccebb2ce533ceda626745f43048e9330e9f5e938189e0bf`. Python 3.12.3, `vgap_host 2.0`, PHost md5 `8bcc55e8db66d5673d77863412d92a76`.
- **Состояние до запуска:** `arena/analysis/panels/candidate` отсутствовал; матчей/серий не запущено; RAM-диск `/mnt/vgap-arena-ram/vgap-arena` пуст (0 байт, 4.0G свободно); на диске 46G свободно; RAM available ≈3.2Gi + swap.
- **Work-dir:** после прогона `/mnt/vgap-arena-ram/vgap-arena` снова пуст (0 байт) — за собой не оставлено мусора.
- **Пропусков/переиспользований нет:** `skipped: false`, `reused: false`, `error: null`, `issues: []` у всех трёх матчей; `errors: []`, `replay_ok: 3/3` в серии.

## 2. Матчи и подтверждение enforce

| Seed | match_id | MP | Ходов | bot_version | skipped | errors | warnings в match.json |
| ---: | :--- | ---: | ---: | :--- | :--- | :--- | ---: |
| 6001 | s6001-t50-self-r1-11-std | 5138 | 50 | df989667… | нет | [] | 6 |
| 6002 | s6002-t50-self-r1-11-std | 4411 | 50 | df989667… | нет | [] | 35 |
| 6003 | s6003-t50-self-r1-11-std | 4698 | 50 | df989667… | нет | [] | 5 |

- `match_id` — self-play, `races = {"mp": [1..11], "opponent": []}`; `bot_version` одинаковый и новый во всех трёх.
- **`Decision.task` в логах решений** (`decisions/mp/turnNNN/in/turnNNN/raceN.jsonl`):

| Seed | baseline: записей с `task` / всего | candidate: записей с `task` / всего |
| ---: | ---: | ---: |
| 6001 | 0 / 55930 | 28884 / 53533 |
| 6002 | 0 / 52771 | 29214 / 54386 |
| 6003 | 0 / 53744 | 29098 / 52529 |

- **Fallback в пробах:** у candidate ни одна проба не помечена `fallback`; у baseline старый лог использует fallback в `intent_owner_churn_pct`, `tanker_idle_overlap_pct`, `preempt_to_hold_pct`, `rotation_same_point_pct` (и TRN-fallback в `tanker_pair_split_count`).
- **Режим enforce:** `panel.json`/`match.json` поле `intent_mode` не записывают (пробел инструментов). Режим был задан через `VGAP_INTENT_MODE=enforce`; это подтверждается косвенно: ~29 тыс. записей `Decision.task`, ledger-события (`rotation_no_exit`, `hold_unjustified`, `task_id_reuse`, `blocked`/`fuel_short`), и поведение/MP радикально отличаются от baseline — shadow обязан давать те же команды, чего здесь нет.
- **`.mp_player-intents-*.json`:** work-dir не сохраняется, в `logs.tar.gz` и `turns.tar.gz` этого файла нет. Проверить содержимое нельзя — зафиксировано как пробел.

## 3. Счёт

| Seed | baseline MP | candidate MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5674 | 5138 | **−536** |
| 6002 | 5539 | 4411 | **−1128** |
| 6003 | 5302 | 4698 | **−604** |
| **Σ** | **16515** | **14247** | **−2268 (−13.73 %)** |

`mp_per_race`: 500.45 → 431.73.

### По расам (score на ходе 50 из `metrics.json`; Σ по метрикам немного отличается от MP из-за RST хода 51)

| Раса | Сред. baseline | Сред. candidate | Δ сред. | σ baseline (шум) | Вердикт |
| ---: | ---: | ---: | ---: | ---: | :--- |
| 1 | 544 | 417 | -127 | 104 | хуже шума |
| 2 | 540 | 426 | -114 | 96 | хуже шума |
| 3 | 379 | 335 | -44 | 79 | в пределах шума |
| 4 | 374 | 407 | +33 | 85 | в пределах шума |
| 5 | 452 | 358 | -93 | 54 | хуже шума |
| 6 | 931 | 965 | +34 | 136 | в пределах шума |
| 7 | 452 | 265 | -188 | 81 | хуже шума |
| 8 | 375 | 241 | -134 | 44 | хуже шума |
| 9 | 593 | 543 | -50 | 57 | в пределах шума |
| 10 | 411 | 435 | +24 | 77 | в пределах шума |
| 11 | 378 | 346 | -32 | 72 | в пределах шума |
| **Σ** | 16288 | 14216 | **-2072** | — | (по метрикам хода 50) |

## 4. Пробы: все 30, baseline vs candidate

Штатный `panel-report.md` сравнивает только пробы, сохранённые в `baseline/panel.json` (21 старая), поэтому 9 новых проб у baseline показаны как `n=0`. Я пересчитал **все 30 проб текущим `bots/tools/pattern_probes.py`** на тех же baseline- и candidate-архивах (архивы не изменялись). Старые 21 проба на baseline воспроизвелись 63/63 без расхождений со stored-значениями.

Значения: `6001 B→C / 6002 B→C / 6003 B→C`.

| Проба | Ед. | 6001 B→C | 6002 B→C | 6003 B→C | Сред. B | Сред. C | Δ | % | Примечание |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `dry_fleet_pct` | % | 24→39.2 / 25.7→37.4 / 22.9→43.8 | 24.20 | 40.13 | +15.93 | +65.8% |  |
| `max_dry_streak` | turns | 37→43 / 43→41 / 41→41 | 40.33 | 41.67 | +1.33 | +3.3% |  |
| `deep_parked_count` | ships | 47→90 / 63→92 / 49→96 | 53.00 | 92.67 | +39.67 | +74.8% |  |
| `max_park_streak` | turns | 40→42 / 43→40 / 41→42 | 41.33 | 41.33 | +0.00 | +0.0% |  |
| `zero_speed_with_fuel_pct` | % | 41.3→41.2 / 41.6→37.7 / 38.9→42.6 | 40.60 | 40.50 | -0.10 | -0.2% |  |
| `fuel_delivered_kt` | kt | 10317→74 / 11932→28 / 10993→12 | 11080.67 | 38.00 | -11042.67 | -99.7% |  |
| `tanker_wait_max` | turns | 13→30 / 10→34 / 16→32 | 13.00 | 32.00 | +19.00 | +146.2% |  |
| `write_off_count` | records | 1206→2608 / 2540→2327 / 1898→2328 | 1881.33 | 2421.00 | +539.67 | +28.7% |  |
| `tow_without_rendezvous` | warnings | 0→0 / 0→0 / 0→0 | 0.00 | 0.00 | +0.00 | — |  |
| `handoff_to_hold_pct` | % | 3.4→31.5 / 5.9→16 / 0→23.3 | 3.10 | 23.60 | +20.50 | +661.3% |  |
| `role_mismatch_pct` | % | 81.6→84.6 / 81.3→84.8 / 82.6→85.2 | 81.83 | 84.87 | +3.03 | +3.7% |  |
| `credit_concentration` | % | 93.7→90.6 / 82.2→79.7 / 77.6→90 | 84.50 | 86.77 | +2.27 | +2.7% |  |
| `combat_ship_count` | ships | 118→31 / 124→38 / 109→44 | 117.00 | 37.67 | -79.33 | -67.8% |  |
| `useful_mission_pct` | % | 59.9→33.8 / 57.1→42.5 / 62.5→30.1 | 59.83 | 35.47 | -24.37 | -40.7% |  |
| `support_hull_idle_count` | records | 331→89 / 399→164 / 231→74 | 320.33 | 109.00 | -211.33 | -66.0% |  |
| `hiss_zero_yield_count` | records | 12→0 / 106→10 / 54→0 | 57.33 | 3.33 | -54.00 | -94.2% |  |
| `first_wave_empty_cargo_count` | records | 1355→1464 / 1004→1155 / 1181→1291 | 1180.00 | 1303.33 | +123.33 | +10.5% |  |
| `weak_heuristic_count` | records | 111→139 / 110→223 / 132→148 | 117.67 | 170.00 | +52.33 | +44.5% |  |
| `base_defence_100_count` | records | 6→17 / 5→46 / 6→23 | 5.67 | 28.67 | +23.00 | +405.9% |  |
| `idle_hold_no_reason_count` | records | 69→58 / 71→44 / 82→40 | 74.00 | 47.33 | -26.67 | -36.0% |  |
| `role_cooldown_hold_count` | records | 392→608 / 384→513 / 374→364 | 383.33 | 495.00 | +111.67 | +29.1% |  |
| `intent_owner_churn_pct` | % | 38.9→10.8 / 39.8→12.4 / 41.6→9.8 | 40.10 | 11.00 | -29.10 | -72.6% | baseline: fallback старого лога |
| `tanker_idle_overlap_pct` | % | 56.7→0 / 39.3→0 / 54.8→0 | 50.27 | 0.00 | -50.27 | -100.0% | baseline: fallback старого лога |
| `hold_with_fuel_unjustified_pct` | % | 2.8→2.1 / 3.1→1.9 / 4.1→1.4 | 3.33 | 1.80 | -1.53 | -46.0% | baseline: топливо из RST; candidate: из task |
| `preempt_to_hold_pct` | % | 3.7→9.3 / 6.3→7 / 0→8.1 | 3.33 | 8.13 | +4.80 | +144.0% | baseline: fallback старого лога |
| `rotation_same_point_pct` | % | 8→93.8 / 0→95.2 / 0→91 | 2.67 | 93.33 | +90.67 | +3400.0% | baseline: fallback старого лога |
| `task_id_reuse_violations` | records | 0→542 / 0→677 / 0→379 | 0.00 | 532.67 | +532.67 | — | baseline: missing (=0 по умолчанию, не наблюдалось) |
| `tanker_pair_split_count` | pairs | 0→0 / 0→0 / 0→0 | 0.00 | 0.00 | +0.00 | — | baseline: TRN-fallback; candidate: пар не наблюдалось |
| `fuel_budget_short_pct` | % | —→3 / —→2.4 / —→2.6 | — | 2.67 | — | — | baseline: missing |
| `blocked_without_deadline_count` | records | —→0 / —→0 / —→0 | — | 0.00 | — | — | baseline: missing |

### Ключевые пробы

| Проба | baseline | candidate | Порог §7.3 | Итог |
| :--- | ---: | ---: | :--- | :--- |
| `dry_fleet_pct` | 24.20 | 40.13 | ≤20 | ✗ хуже |
| `max_dry_streak` | 40.33 | 41.67 | ≤10 | ✗ |
| `deep_parked_count` | 53.00 | 92.67 | ≤10 | ✗ хуже |
| `max_park_streak` | 41.33 | 41.33 | ≤20 | ✗ |
| `zero_speed_with_fuel_pct` | 40.60 | 40.50 | ≤20 | ✗ без изменений |
| `tanker_wait_max` | 13.00 | 32.00 | ≤3 | ✗ хуже |
| `handoff_to_hold_pct` | 3.10 | 23.60 | ≤20 | ✗ хуже |
| `role_mismatch_pct` | 81.83 | 84.87 | ≤30 | ✗ хуже |
| `intent_owner_churn_pct` | 40.10 (fallback) | 11.00 | ≤25 | ✓ по абсолюту |
| `tanker_idle_overlap_pct` | 50.27 (fallback) | 0.00 | ≤5 | ✓ по абсолюту |
| `task_id_reuse_violations` | 0 (missing) | 532.67 | =0 | ✗ |
| `tanker_pair_split_count` | 0 (TRN-fallback) | 0 (пар не наблюдалось) | =0 | ⚠ формально ✓, наблюдение вакуумное |
| `blocked_without_deadline_count` | — (missing) | 0 | =0 | ✓ (1447 blocked, у всех deadline) |
| `preempt_to_hold_pct` | 3.33 (fallback) | 8.13 | ≤20 | ✓ по абсолюту, хуже baseline |
| `rotation_same_point_pct` | 2.67 (fallback) | 93.33 | ≤10 | ✗ |
| `fuel_budget_short_pct` | — (missing) | 2.67 | report-only в inc1 | ℹ |

## 5. Приёмка по §7.4

| № | Критерий | Факт | Вердикт |
| ---: | :--- | :--- | :--- |
| 5 | `task_id_reuse_violations=0`, `tanker_pair_split_count=0`, `blocked_without_deadline_count=0` | reuse 542/677/379 (сред. 532.67 при 4850/4558/4441 сменах task_id; samples: `no prior_task_id`); pair split 0 (но пар в decisions не наблюдалось); blocked без deadline 0 | **FAIL** (reuse) |
| 6 | ≥4 из 7 целевых проб улучшились ≥50 %, ни одна не ухудшилась существенно | 0 из 7 улучшились; 4 ухудшились сильно: dry_fleet +65.8 %, deep_parked +74.8 %, tanker_wait +146 %, handoff_to_hold +661 %; max_park и zero_speed без изменений | **FAIL** |
| 7 | `intent_owner_churn_pct≤25`, `tanker_idle_overlap_pct≤5` | 11.0 и 0.0 | **PASS** (baseline-значения — fallback, сравнение нестрогое) |
| 8 | score delta ≥ −1 % baseline; ни одна раса не потеряла >5 сверх шума | **−13.73 %**; расы 1, 2, 5, 7, 8 хуже более чем на σ baseline | **FAIL** |
| 9 | Нет переноса проблемы на смежные механизмы | Ни одна целевая не улучшилась, а смежные деградировали: `fuel_delivered_kt` 11081→38 (−99.7 %), `combat_ship_count` 117→37.7 (−67.8 %), `useful_mission_pct` 59.8→35.5 (−40.7 %), `write_off_count` +28.7 %, `base_defence_100_count` +406 % | **FAIL** |
| — | Host warnings/errors/replay | errors [], replay_ok 3/3, но warnings: 143 Red Alert / 143 «Turn ignored» против 0 в baseline | **FAIL** |

Целевые 7 проб трактую как первые 7 строк таблицы §7.3 (`dry_fleet_pct`, `max_dry_streak`, `deep_parked_count`, `max_park_streak`, `zero_speed_with_fuel_pct`, `tanker_wait_max`, `handoff_to_hold_pct`). Если под «7 целевыми» понимать набор intent-churn (8 проб), ≥50 % улучшились только 2 из них — `intent_owner_churn_pct` и `tanker_idle_overlap_pct`, обе с fallback-baseline; 4 из 7 не набирается и там.

## 6. Найденные проблемы

1. **Red Alert / «Turn ignored» (новое, критично).** В baseline 0, в candidate **143 Red Alert и 143 проигнорированных хода**; перед ними 189 предупреждений `WARNING: N kt neutronium materialized on ship X!` (например, `s6001`, ход 48: `13 kt neutronium materialized on ship 270`, затем Red Alert у player5/8/11). Затронуты расы: 6001 — 5, 7, 8, 11; 6002 — 2, 3, 4, 6, 7, 9; 6003 — 1, 2, 5, 7. PHost отбрасывает весь TRN расы за ход, это напрямую объясняет часть падения MP. Похоже на незаконные fuel/cargo-приказы (перегруз топлива/танкерные передачи) в enforce.
2. **I2 нарушен:** `task_id_reuse_violations` 532.67 (событие `task_id_reuse` тоже присутствует в логах, 9 записей на s6001). Спецификация требует 0.
3. **Rotation без выхода:** `rotation_same_point_pct` 93.3 % (порог ≤10) при `deep_parked_count` 92.7 (порог ≤10) и `max_park_streak` 41.3 (порог ≤20).
4. **Танкеры/топливо:** `tanker_wait_max` 32 (порог ≤3), `fuel_delivered_kt` 38 против 11081, `dry_fleet_pct` 40.1 (порог ≤20). Пар танкеров в decisions не наблюдалось вообще (`pairs: 0`), т.е. `tanker_pair_split_count=0` ничего не доказывает.
5. **Handoff → hold:** `handoff_to_hold_pct` вырос 3.1→23.6 (порог ≤20), `preempt_to_hold_pct` 8.1.
6. **Счёт:** MP −13.73 %, по метрикам хода 50 — −2072; расы 1, 2, 5, 7, 8 хуже шума. `combat_ship_count` −68 %, `useful_mission_pct` −41 %.
7. **Позитив:** `intent_owner_churn_pct` 11.0 и `tanker_idle_overlap_pct` 0.0 проходят пороги; `blocked_without_deadline_count` 0 (1447 blocked, все с deadline); `hold_with_fuel_unjustified_pct` 3.33→1.80; `hiss_zero_yield_count` и `support_hull_idle_count` снизились (частично из-за меньшего числа кораблей).

## 7. Пробелы инструментов (не правил, фиксирую)

- `intent_mode` не пишется ни в `panel.json`, ни в `match.json`, ни в summary серии — режим прогона нельзя доказать по архиву.
- Baseline-панель снята старым 21-пробным `pattern_probes`, поэтому штатный `compare` не имеет baseline-значений для 9 проб. Нужен автоматический пересчёт baseline-архивов текущим кодом (или сохранение версии проб в `panel.json`).
- `panel.json` матчей содержит `races: {}`, поэтому `panel-report.json → races` пуст; сравнение по расам есть только вручную по `metrics.json` каждого матча. Штатный отчёт также не выводит позрасовую таблицу.
- `tanker_pair_split_count` в baseline — TRN-fallback (наблюдает только отсутствующую цель 0x0B), в candidate — 0 наблюдённых пар; проба не даёт реального инварианта.
- Для 4 новых проб baseline-значения получены fallback’ом по старому логу, для `task_id_reuse_violations` baseline = `missing`; парные дельты по ним нестрогие.
- `.mp_player-intents-*.json` не сохраняется в архиве (work-dir удаляется), проверить нельзя.
- `panel-report.md` пишет «Только цифры», но не отмечает fallback/missing у baseline-проб.

## 8. Следующий шаг

1. **Не принимать** инкремент в enforce.
2. Исправить в первую очередь незаконные fuel/cargo-приказы, дающие `neutronium materialized` → Red Alert → «Turn ignored» (проверять по host-turn логам s6001 ход 48, s6002 ходы 30–49, s6003 ход 43).
3. Разобрать I2 (`task_id_reuse_violations`: смены task_id без `prior_task_id`), rotation-no-exit (93 %), танкерные пары/ожидание и `handoff→hold`.
4. После правок повторить панель на тех же seeds (новый `--out` или `--force` только для candidate после согласования) и пересчитать все 30 проб на baseline и candidate.

### Приложение: команды сбора данных

```
# сводка по панели
python -c "import json; p=json.load(open('arena/analysis/panels/candidate/panel.json')); ..."

# пересчёт всех проб текущим кодом (архивы только читаются)
python - <<'PY'
from bots.tools.pattern_probes import probe_match
probe_match('arena/analysis/panels/baseline/matches/s6001-t50-self-r1-11-std')
probe_match('arena/analysis/panels/candidate/matches/s6001-t50-self-r1-11-std')
PY
```
