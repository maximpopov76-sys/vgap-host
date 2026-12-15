# Candidate v4: приёмка панели (enforce)

- Дата: 2026-12-15, панель `candidate-v4` → `arena/analysis/panels/candidate-v4`.
- Baseline: `arena/analysis/panels/baseline` (bot_version `4d9f422c7ca6…`, сумма MP 16515, seeds 6001–6003, 50 ходов, self-play 11 рас).
- Candidate bot_version: `2666a27de817a13bb1d0d69bea296f6fd53e80af143977c5f3503347a1d42f0d` (одинаковый во всех 3 матчах). В контексте задачи ожидался `bfdcc004e324a432…`; этой строки нет ни в одном файле репозитория, фактическая панель записала `2666a27d…` (последние правки `vgap_bot/` — 09:08, `bots/tools/pattern_probes.py` — 09:38, до старта панели).
- Длительность: 09:40:35 → 09:50:21 = **9 мин 46 с**; матчи 169.5 / 165.6 / 169.1 с.
- Код не редактировался; baseline, `candidate/`, `candidate-v2/`, `candidate-v3/`, `games/`, `vgap_bot` не изменялись. Временные файлы — `/tmp/opencode/candv4`.

## 1. Команда

```
cd /home/max/Coding/VPA/test_host
VGAP_INTENT_MODE=enforce PYTHONPATH=. .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v4 \
  --out arena/analysis/panels/candidate-v4 \
  --baseline arena/analysis/panels/baseline
```

Предусловия: матчей/серий не запущено, `candidate-v4` отсутствовал, RAM-диск `/mnt/vgap-arena-ram` пуст (4 ГБ), на диске 41 ГБ свободно. Exit code 0, падений нет.

**`intent_mode` не пишется в `panel.json`** (проверено: строки `intent_mode` в файле нет). Enforce задан явно через `VGAP_INTENT_MODE=enforce` и подтверждается:
- в `decisions/*.jsonl` есть `"task"` — 29460 / 30650 / 30818 записей (в baseline таких записей 0);
- присутствуют новые поля task_record: `pair_role`, `pair_strikes`, `pending_split`, `waypoint`, `mission`, `target_kind`, `pair_grace`, `pair_id`, `prior_task_id`, `deadline_turn`;
- в host-логах нет RED/Yellow, т.е. поведение не shadow-копия baseline (MP и команды отличаются).

## 2. Проверка матчей

| Матч | match_id | bot_version | skipped | errors | warnings | turns | MP |
|---|---|---|---|---:|---|---:|---:|
| s6001 | s6001-t50-self-r1-11-std | 2666a27d… | нет | `[]` | 0 | 50/50 | 4939 |
| s6002 | s6002-t50-self-r1-11-std | 2666a27d… | нет | `[]` | 0 | 50/50 | 5285 |
| s6003 | s6003-t50-self-r1-11-std | 2666a27d… | нет | `[]` | 0 | 50/50 | 5373 |

- self-play r1–11: `races.mp = [1..11]`, `races.opponent = []`, `skipped = false`, `exit_code = 0`, `error = null` во всех матчах.
- `replay_ok`: **N/A** — панель без `--vpa-replay` (`vpa_replay: false`), `vpa_replay_errors: []` во всех матчах.
- `ANALYSIS.md`: ошибок разбора нет; строка «хост принял все ходы: ошибок и предупреждений нет» теперь согласуется с сырыми логами.
- `match.json.warnings` = 0 и совпадает с сырыми host-логами (в v3 было расхождение).
- Decisions: `pair_split` события 79 / 32 / 62; `blocked` 3498 / 3557 / 2964; `task_id_reuse` событий **0**; `deadline_turn` присутствует в 28910 / 30100 / 30268 task_record.

### Сырые host-логи (`logs.tar.gz`, host-turn*.log)

```
for m in s6001-… s6002-… s6003-…; do
  mkdir -p /tmp/opencode/candv4/logs-v4/$m
  tar xzf arena/analysis/panels/candidate-v4/matches/$m/logs.tar.gz -C /tmp/opencode/candv4/logs-v4/$m
done
for p in 'Red Alert' 'Turn ignored' 'materialized' 'vanished' 'Yellow Alert'; do
  grep -rh "$p" /tmp/opencode/candv4/logs-v4 --include='*.log' | wc -l
done
```

| Паттерн | s6001 | s6002 | s6003 | **v4 всего** | v3 | baseline |
|---|---:|---:|---:|---:|---:|---:|
| `Red Alert` | 0 | 0 | 0 | **0** | 28 | 0 |
| `Turn ignored` | 0 | 0 | 0 | **0** | 28 | 0 |
| `materialized` | 0 | 0 | 0 | **0** | 28 | 0 |
| `vanished` | 0 | 0 | 0 | **0** | 0 | 6 |
| `Yellow Alert` | 0 | 0 | 0 | **0** | 0 | 6 |

Ожидание «0 по всем» **выполнено**. (В baseline 6 Yellow Alert/vanished; в v4 их тоже 0.)

### Forensic 0x0B/0x19

Полный скан всех 1650 (матч, ход, раса) по `turns.tar.gz` (`/tmp/opencode/candv4/scan_0x0b.py`):

- `0x19`: 1544 ордера, **0** случаев `value > stock (Nground+Nmined)`, 0 kt сверх stock → фантомных 0x19 нет.
- `0x0B`: 3603 ордера, арифметически pos=152512 / neg=25564 kt. «Непарный плюс» 126948 kt — это в основном загрузка топлива с планет/баз (например, 900 kt в t2 у всех рас), а не отдача без источника. **Host материализовал 0 kt**, т.е. все 0x0B сбалансированы с точки зрения хоста (иначе были бы `materialized`/RED).
- Точечные кейсы v3 (методика воспроизводит v3-числа на v3-архивах):

| Кейс | v3 | v4 |
|---|---|---|
| s6001 T25 ship#39/planet340 | r1 `0x0B` ship39=35 при fuel 7, pos109/neg38/unpaired71, materialized 28 kt/ход | ордеров ship39/planet340 нет ни у одной расы, materialized 0 |
| s6002 T40 ship#184/planet184 | r10 `0x0B` ship184=104 при fuel 6, pos124/neg0/unpaired124, materialized 98 kt | ордеров ship184/planet184 нет, materialized 0 |
| s6003 T39 ship#129/planet90 | r6 `0x0B` ship129=35 при fuel 1, pos95/neg0/unpaired95, materialized 34 kt | у r6 ордеров нет; есть не связанный с кейсом r4 ship129 `0x0B`=15 при fuel 4, host принял без materialized; `0x19` к planet90 нет |

Вывод: непарные 0x0B из v3 устранены; конкретные кейсы больше не воспроизводятся.

## 3. Счёт

| Seed | baseline MP | v4 MP | Δ MP | Δ % |
|---:|---:|---:|---:|---:|
| 6001 | 5674 | 4939 | -735 | -12.95 % |
| 6002 | 5539 | 5285 | -254 | -4.59 % |
| 6003 | 5302 | 5373 | +71 | +1.34 % |
| **Сумма** | **16515** | **15597** | **-918** | **-5.56 %** |

Средняя дельта по seed -306 при SE ≈ 233 (SD дельт 403): точечно порог ≥ -1 % (-165) пробит, но при n=3 разброс большой (t ≈ -1.3). Динамика по панелям: baseline 16515 → v1 14247 → v2 12522 → v3 14967 → **v4 15597**; v4 лучше v3 на +630, но всё ещё ниже baseline на -918.

### MP по расам (среднее по 3 seed)

| Раса | baseline | v4 | Δ | SE дельты | Δ отрицательна в seed |
|---:|---:|---:|---:|---:|---:|
| 1 | 564.7 | 566.0 | +1.3 | 132.1 | 2/3 |
| 2 | 549.0 | 383.3 | -165.7 | 93.3 | 3/3 |
| 3 | 379.3 | 307.7 | -71.7 | 48.3 | 3/3 |
| 4 | 374.7 | 315.0 | -59.7 | 66.5 | 2/3 |
| 5 | 462.0 | 518.3 | +56.3 | 129.0 | 1/3 |
| 6 | 924.3 | 1027.0 | +102.7 | 151.4 | 2/3 |
| 7 | 466.0 | 433.7 | -32.3 | 114.9 | 2/3 |
| 8 | 379.7 | 471.3 | +91.7 | 93.4 | 1/3 |
| 9 | 603.0 | 549.7 | -53.3 | 95.9 | 2/3 |
| 10 | 413.3 | 324.0 | -89.3 | 59.7 | 3/3 |
| 11 | 389.0 | 303.0 | -86.0 | 68.5 | 2/3 |

7 рас с отрицательной средней дельтой; у 2, 3, 10, 11 потеря 72–166 очков выходит за 1 SE (у 2 и 10, 3 — все три seed отрицательные). Строго за 2 SE при n=3 не выходит ни одна — шум большой, но точечный критерий нарушен.

## 4. Пробы (свежий пересчёт `bots/tools/pattern_probes.py` на архивах baseline и candidate-v4)

```
PYTHONPATH=. .venv/bin/python -m bots.tools.pattern_probes \
  arena/analysis/panels/{baseline,candidate-v4}/matches/<match> --json --out /tmp/opencode/candv4/probes/<panel>/<match>.json
```

Baseline пересчитан текущей версией проб на старом формате логов (fallback там, где нет `Decision.task`). `panel-report.md` самой панели показывает n=0 для новых проб, потому что сравнивает со старым `baseline/panel.json`; таблица ниже честнее.

| Проба | Ед. | baseline mean (6001/6002/6003) | v4 mean (6001/6002/6003) | Δ mean | Δ % | примечание |
|---|---|---:|---:|---:|---:|---|
| `base_defence_100_count` | records | 5.67 (6/5/6) | 7.67 (7/9/7) | +2.00 | +35.3 % | |
| `blocked_without_deadline_count` | groups | - (-/-/-) | 0 (0/0/0) | - | - | baseline missing |
| `combat_ship_count` | ships | 117.00 | 71.67 | -45.33 | -38.7 % | |
| `credit_concentration` | % | 84.50 | 89.83 | +5.33 | +6.3 % | |
| `deep_parked_count` | ships | 53.00 (47/63/49) | 65.33 (62/78/56) | +12.33 | +23.3 % | |
| `dry_fleet_pct` | % | 24.20 (24/25.7/22.9) | 34.57 (34.4/34.4/34.9) | +10.37 | +42.8 % | |
| `first_wave_empty_cargo_count` | records | 1180.00 | 1142.67 | -37.33 | -3.2 % | |
| `fuel_budget_short_pct` | % | - (-/-/-) | 3.70 (4.3/2.6/4.2) | - | - | baseline missing; report-only inc1 |
| `fuel_delivered_kt` | kt | 11080.67 | 8521.33 | -2559.33 | -23.1 % | |
| `handoff_to_hold_pct` | % | 3.10 (3.4/5.9/0) | 8.20 (16.2/8.4/0) | +5.10 | +164.5 % | |
| `hiss_zero_yield_count` | records | 57.33 | 68.33 | +11.00 | +19.2 % | |
| `hold_with_fuel_unjustified_pct` | % | 3.33 (2.8/3.1/4.1) | 4.33 (4.5/3.8/4.7) | +1.00 | +30.0 % | baseline без task/deadline; абсолют: 63/68/80 → 65/61/63 |
| `idle_hold_no_reason_count` | records | 74.00 | 70.33 | -3.67 | -5.0 % | |
| `intent_owner_churn_pct` | % | 40.10 (fallback) | 37.87 (35.6/34.6/43.4) | -2.23 | -5.6 % | baseline fallback: summary role |
| `max_dry_streak` | turns | 40.33 (37/43/41) | 42.33 (41/43/43) | +2.00 | +5.0 % | |
| `max_park_streak` | turns | 41.33 | 40.67 | -0.67 | -1.6 % | |
| `preempt_to_hold_pct` | % | 2.83 (fallback) | 4.47 | +1.63 | +57.6 % | база событий несопоставима: 214/333/210 vs 3530/3618/3970 |
| `role_cooldown_hold_count` | records | 383.33 | 340.67 | -42.67 | -11.1 % | |
| `role_mismatch_pct` | % | 81.83 | 84.93 | +3.10 | +3.8 % | |
| `rotation_same_point_pct` | % | 2.67 (fallback, все попытки) | 5.00 (15/0/0) | +2.33 | +87.5 % | v4: rotated-only; rotation_no_exit отдельно |
| `support_hull_idle_count` | records | 320.33 | 348.67 | +28.33 | +8.8 % | |
| `tanker_idle_overlap_pct` | % | 47.30 (fallback) | 41.87 (41.2/37.3/47.1) | -5.43 | -11.5 % | определения разные, см. ниже |
| `tanker_pair_split_count` | pairs | 0.00 (TRN-fallback) | 401.00 (391/419/393) | +401.00 | - | см. разбор ниже |
| `tanker_wait_max` | turns | 13.00 (13/10/16) | 15.33 (15/17/14) | +2.33 | +17.9 % | |
| `task_id_reuse_violations` | records | 0 (missing) | 0 (0/0/0) | +0.00 | - | baseline без task-метаданных |
| `tow_without_rendezvous` | warnings | 0 | 0 | +0.00 | - | |
| `useful_mission_pct` | % | 59.83 | 64.20 | +4.37 | +7.3 % | |
| `weak_heuristic_count` | records | 117.67 | 139.33 | +21.67 | +18.4 % | |
| `write_off_count` | records | 1881.33 | 2549.67 | +668.33 | +35.5 % | |
| `zero_speed_with_fuel_pct` | % | 40.60 | 34.00 | -6.60 | -16.3 % | |

Улучшились: `zero_speed_with_fuel_pct` (-16.3 %), `max_park_streak` (-1.6 %), `role_cooldown_hold_count`, `idle_hold_no_reason_count`, `first_wave_empty_cargo_count`, `intent_owner_churn_pct`, `tanker_idle_overlap_pct` (но определение другое), `useful_mission_pct` (+7.3 % — это рост полезности). Ухудшились целевые: dry, max_dry, deep_parked, tanker_wait, handoff, preempt, rotation, pair_split, fuel_delivered, write_off. **Ни одна проба не улучшилась на ≥50 %.**

### Детали новых проб

- **pair_split.** Значение 401 = 391/419/393. Из них ~390/418/391 — записи `tow:<ship>-0`: у корабля `tow_id=0` (нет буксировки) и нет `pair_id`, а проба строит из этого псевдопару и помечает «one side only». Это артефакт пробы (условие `tow is None` не считает 0 отсутствием), не реальные разрывы. Реальные P-пары в значении: 1/1/2 (`one side only` + `tanker side missing`). Отдельно `pending_split` = 9/16/15 (pair_strikes>0, ещё в grace, в значение не входят). `turn_summary_pair_split` = 66/33/44. `delivered` = 154/166/185, `cancelled` = 0.
- **rotation.** v4: rotated attempts 20/7/8, same point 15 %/0 %/0 %; `rotation_no_exit`: 76/82/91 попыток, same point 81.6 %/91.5 %/73.6 %; merged all attempts 67.7 %/84.3 %/67.7 %. Baseline (fallback) мерил все попытки: 8 %/0 %/0 %. То есть по метрике `rotated` 5 % ≤ 10 (порог §7.3), но большинство попыток теперь классифицируются как `rotation_no_exit` и почти всегда остаются в той же точке; merged-картина хуже baseline.
- **tanker-idle.** Baseline — fallback по ключевым словам reason (47.3 %); v4 — по task-полям (41.87 %: overlap 171/164/185 при 415/440/393 кораблях, tanker_ships 177/173/193, idle_ships 398/416/377). Сравнение направлений условно; новый порог ≤5 не выполнен с большим запасом.
- **hold_with_fuel.** Абсолютные «неоправданные» holds почти не изменились (63/68/80 → 65/61/63), процент вырос из-за падения знаменателя (fuelled holds 2226/2196/1955 → 1440/1624/1345). В v4 у 1370/1557/1274 fuelled holds есть deadline.
- **preempt_to_hold.** База событий в v4 в ~16 раз больше (все preemption-события против fallback «handing the task»), поэтому 2.83 % → 4.47 % — не парное сравнение.

## 5. Приёмка §7.4 (enforce)

| # | Критерий | Факт | Вердикт |
|---|---|---|---|
| 5a | `task_id_reuse_violations = 0` | 0/0/0 | **PASS** |
| 5b | `tanker_pair_split_count = 0` | 401 (реальных P-пар 1.3; pending 13.3; остальное артефакт `tow:*-0`) | **FAIL** |
| 5c | `blocked_without_deadline_count = 0` | 0/0/0 | **PASS** |
| 6 | ≥4 из 7 целевых проб лучше на ≥50 %, ни одна не хуже шума | улучшено ≥50 %: 0 (лучшая `zero_speed` -16.3 %); ухудшились dry +42.8 %, deep_parked +23.3 %, tanker_wait +17.9 %, handoff +164.5 %, rotation +87.5 %, pair_split | **FAIL** |
| 7a | `intent_owner_churn_pct ≤ 25` | 37.87 | **FAIL** |
| 7b | `tanker_idle_overlap_pct ≤ 5` | 41.87 (определение новое) | **FAIL** |
| 8a | score delta ≥ -1 % | -5.56 % (-918) | **FAIL** |
| 8b | ни одна раса не потеряла >5 очков сверх шума | 7 рас хуже; 2, 3, 10, 11 — за 1 SE; строго за 2 SE ни одна (n=3, шум большой) | **FAIL** (точечно; при 2 SE — borderline) |
| 9 | нет переноса проблемы | handoff 3.1→8.2, tanker_wait 13→15.3, deep_parked 53→65.3, dry 24.2→34.6, write_off +35.5 %; улучшился только zero_speed 40.6→34.0 | **FAIL** |
| 10a | host warnings 0 | 0 Red/0 ignored/0 materialized/0 vanished/0 Yellow | **PASS** |
| 10b | errors 0 | `[]` во всех матчах | **PASS** |
| 10c | replay_ok 3/3 | не проверялось: панель без `--vpa-replay` | **N/A** |
| — | пороги §7.3, которые выполнены | `rotation_same_point_pct` 5.0 ≤ 10 (только rotated; см. rotation_no_exit), `preempt_to_hold_pct` 4.47 ≤ 20, `fuel_budget_short_pct` 3.7 (report-only inc1) | — |

## 6. Вердикт

**Не принято.** Жёсткий инвариант pair-split не выполнен (401; даже без артефакта пробы 1–2 реальных P-сплита и 9–16 pending на матч), churn 37.9 > 25, tanker-idle 41.9 > 5, счёт -5.56 %, целевые пробы не улучшены на 50 %, dry/parked/wait/handoff ухудшились.

Что реально исправлено относительно v3: **0 host-алертов** (было 28 RED) и **0 materialized**; **task_id_reuse = 0** (было 1); **blocked_without_deadline = 0**; нет фантомных 0x19 (0 сверх stock на всех 1650 race-turn); MP +630 к v3 (-5.56 % к baseline вместо -9.37 %); `zero_speed_with_fuel` -16.3 %, `useful_mission` +7.3 %.

Что осталось: dry/parked и их streak'и хуже baseline, tanker_wait и handoff хуже, pair-атомарность (pending 9–16, 1–2 реальных сплита), rotation_no_exit (73–92 % в ту же точку), churn и tanker-idle далеки от порогов, MP -5.56 % (порог -1 %), combat ships -38.7 %, fuel delivered -23.1 %, write-off +35.5 %.

## 7. Рекомендации следующего шага

1. Разобрать pair-split: почему у 9–16 пар `pair_strikes>0` и 1–2 пары остаются с одной стороной; pair-атомарность на панели всё ещё не доказана.
2. Проверить `tow_id=0` в пробе pair_split (это артефакт `tow:<ship>-0`, ~400 из 401) — отдельной задачей T5, но код в этой задаче не менялся.
3. Dry/parked: 34.6 % сухого флота и 65 «глухо припаркованных» кораблей хуже baseline; нужен разбор по расам 2, 3, 10, 11, где потери стабильны.
4. Rotation/handoff: `rotation_no_exit` 73–92 % и handoff-to-hold 8.2 % (было 3.1) — не закрывать паттерн `rotation-no-exit`.
5. Повторная панель после исправлений; приёмка потребует pair-split=0 (с pending=0), churn ≤25, tanker-idle ≤5 и возврата MP к baseline ±1 %.

### Приложение: где что лежит

- Панель: `arena/analysis/panels/candidate-v4/` (`panel.json`, `panel-report.md`, `summary.json`, `matches/…`).
- Пересчитанные пробы и вспомогательные скрипты: `/tmp/opencode/candv4/` (`agg_probes.py`, `compare_probes.py`, `pair_breakdown.py`, `forensic_case.py`, `scan_0x0b.py`).
