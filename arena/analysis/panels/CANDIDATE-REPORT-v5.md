# Candidate v5: приёмка панели (enforce)

- Дата: 2026-12-15, панель `candidate-v5` → `arena/analysis/panels/candidate-v5`.
- Baseline: `arena/analysis/panels/baseline` (bot_version `4d9f422c7ca6…`, seeds 6001–6003, 50 ходов, self-play 11 рас, сумма MP 16515). Не изменялся.
- Candidate bot_version: `5c64cea692de89e282ad1a56d523a1467b88eaab4b15b1d047948297d33eaab6` (одинаковый во всех 3 матчах, отличается от baseline и v1–v4).
- Длительность: старт 11:33:35 → `panel.json` создан 11:42:14 = **≈8 мин 40 с**; матчи 143.6 / 141.4 / 144.6 с.
- Код не редактировался; `games/`, `vgap_bot/`, baseline и панели v1–v4 не изменялись. Временные файлы — `/tmp/opencode/candv5`.

## 1. Команда и предусловия

```
cd /home/max/Coding/VPA/test_host
VGAP_INTENT_MODE=enforce PYTHONPATH=. .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v5 \
  --out arena/analysis/panels/candidate-v5 \
  --baseline arena/analysis/panels/baseline
```

Предусловия: матчей/серий не запущено (только web-backend), `candidate-v5` отсутствовал, RAM-диски `/dev/shm/vgap-arena` и `/mnt/vgap-arena-ram/vgap-arena` пусты, на диске 38 ГБ свободно. Exit code 0, падений нет.

**`intent_mode` не пишется в `panel.json`** (проверено: `grep -c intent_mode` = 0). Enforce задан явно через `VGAP_INTENT_MODE=enforce` и подтверждается:

- в `decisions/*.jsonl` есть `"task"`: **28255 / 28385 / 29317** записей (всего 85957); в baseline таких записей **0** (55930 / 52771 / 53744 записей);
- в task_record присутствуют новые поля: `task_id`, `owner`, `status`, `event`, `mission`, `target_id`, `target_kind`, `waypoint`, `pair_role`, `pair_strikes`, `pending_split`, `pair_id`, `pair_grace`, `deadline_turn`, `prior_task_id`, `prior_owner`, `preempted_by`, `assigned_role`, `fuel_budget`, агрегат `violations`;
- события task: `preempted` 30567, `mutation` 13127, `hold_unjustified` 8526, `assigned` 6504, `leg_advanced` 3602, `handoff` 2375, `blocked` 2124, `fuel_short` 1764, `downgrade` 1713, `reason_mismatch` 1405, `rotation_no_exit` 1212, `pair_split` 297, `rotated` 63, `completed` 135 и др.

## 2. Проверка матчей

| Матч | match_id | bot_version | skipped | errors | warnings | turns | MP |
|---|---|---|---|---:|---|---:|---:|
| s6001 | s6001-t50-self-r1-11-std | 5c64cea6… | нет | `[]` | 0 | 50/50 | 4795 |
| s6002 | s6002-t50-self-r1-11-std | 5c64cea6… | нет | `[]` | 0 | 50/50 | 5202 |
| s6003 | s6003-t50-self-r1-11-std | 5c64cea6… | нет | `[]` | 0 | 50/50 | 5826 |

- self-play r1–11: `races.mp = [1..11]`, `races.opponent = []`, `skipped = false` (panel.json), `exit_code = 0`, `error = null` во всех матчах.
- `replay_ok`: **N/A** для VPA replay — панель без `--vpa-replay` (`vpa_replay: false`, `vpa_replay_errors: []`). В `summary.json`/`panel.json` `series.replay_ok = 3` относится к скоринговому replay RST, а не к VPA.
- `ANALYSIS.md`: ошибок разбора нет; «хост принял все ходы: ошибок и предупреждений нет» во всех 3 матчах.
- `match.json.warnings` = `[]`, `panel.json.warnings` = `[]`; это совпадает с сырыми host-логами.

### Сырые host-логи (`logs.tar.gz`, host-turn*.log)

```
for m in s6001-… s6002-… s6003-…; do
  mkdir -p /tmp/opencode/candv5/logs/$m
  tar xzf arena/analysis/panels/candidate-v5/matches/$m/logs.tar.gz -C /tmp/opencode/candv5/logs/$m logs
done
bash /tmp/opencode/candv5/host_scan.sh /tmp/opencode/candv5/logs
```

| Паттерн | s6001 | s6002 | s6003 | **v5 всего** | v4 | baseline |
|---|---:|---:|---:|---:|---:|---:|
| `Red Alert` | 0 | 0 | 0 | **0** | 0 | 0 |
| `Turn ignored` | 0 | 0 | 0 | **0** | 0 | 0 |
| `materialized` | 0 | 0 | 0 | **0** | 0 | 0 |
| `vanished` | 0 | 0 | 0 | **0** | 0 | 6 |
| `Yellow Alert` | 0 | 0 | 0 | **0** | 0 | 6 |

Ожидание «0 по всем» **выполнено**; строк с `materialized` on planet/on ship нет. (В baseline 6 `vanished`/6 `Yellow Alert`, в v5 они исчезли.)

### Forensic 0x0B/0x19

Полный скан всех 1650 (матч, ход, раса) по `turns.tar.gz` (`/tmp/opencode/candv5/scan_0x0b.py`):

- `0x19`: 1525 ордеров, **0** случаев `value > stock (Nground+Nmined)`, 0 kt сверх stock → фантомных 0x19 нет.
- `0x0B`: 3308 ордеров, арифметически pos=143383 / neg=22797 kt. «Непарный плюс» 120586 kt — это загрузка топлива с планет/баз (например, 900 kt в t2 у каждой расы), а не отдача без источника. **Host материализовал 0 kt**, т.е. все 0x0B сбалансированы с точки зрения хоста (иначе были бы `materialized`/RED).
- Точечные кейсы v3/v4 больше не воспроизводятся: для s6001 T25 ship#39/planet340, s6002 T40 ship#184/planet184, s6003 T39 ship#129/planet90 `forensic_case.py` не находит ни одного 0x0B-ордера этих кораблей и ни одного 0x19-ордера к этим планетам ни у одной расы.

## 3. Счёт

| Seed | baseline MP | v5 MP | Δ MP | Δ % |
|---:|---:|---:|---:|---:|
| 6001 | 5674 | 4795 | -879 | -15.49 % |
| 6002 | 5539 | 5202 | -337 | -6.08 % |
| 6003 | 5302 | 5826 | +524 | +9.88 % |
| **Сумма** | **16515** | **15823** | **-692** | **-4.19 %** |

Средняя дельта по seed -230.7 при SE ≈ 408.5 (SD дельт 707.5): разброс огромный, но точечный порог ≥ -1 % (-165) пробит. Динамика по панелям: baseline 16515 → v1 14247 → v2 12522 → v3 14967 → v4 15597 → **v5 15823**; v5 лучше v4 на +226, но ниже baseline на -692.

### MP по расам (среднее по 3 seed)

| Раса | baseline | v5 | Δ | SE дельты | Δ отрицательна в seed |
|---:|---:|---:|---:|---:|---:|
| 1 | 564.7 | 490.7 | -74.0 | 27.0 | 3/3 |
| 2 | 549.0 | 553.3 | +4.3 | 92.8 | 2/3 |
| 3 | 379.3 | 279.7 | -99.7 | 64.3 | 3/3 |
| 4 | 374.7 | 431.0 | +56.3 | 136.1 | 1/3 |
| 5 | 462.0 | 387.0 | -75.0 | 35.2 | 3/3 |
| 6 | 924.3 | 1033.7 | +109.3 | 213.8 | 2/3 |
| 7 | 466.0 | 383.7 | -82.3 | 27.7 | 3/3 |
| 8 | 379.7 | 293.0 | -86.7 | 23.9 | 3/3 |
| 9 | 603.0 | 594.0 | -9.0 | 6.1 | 2/3 |
| 10 | 413.3 | 426.7 | +13.3 | 105.9 | 2/3 |
| 11 | 389.0 | 401.7 | +12.7 | 69.3 | 2/3 |

6 рас с отрицательной средней дельтой. За 1 SE выходят 6 рас (1, 3, 5, 7, 8, 9), строго за 2 SE — **1, 5, 7, 8** (расы 3 и 9 — 1.5 SE).

### Декомпозиция MP (сумма по 11 расам, среднее по seed)

MP = планеты×10 + капитальные×10 + грузовики×1 + базы×120.

| Компонент | baseline | v5 | Δ | Δ % |
|---|---:|---:|---:|---:|
| планеты | 231.0 | 228.0 | -3.0 | -1.3 % |
| капитальные (combat_ships) | 122.3 | 91.7 | -30.7 | **-25.1 %** |
| грузовики (freighters) | 291.7 | 317.7 | +26.0 | +8.9 % |
| базы | 14.0 | 14.7 | +0.7 | +4.8 % |

По `metrics.json` (ход 50): warships 99.7 → 70.0 (**-29.8 %**), freighters 286.0 → 309.3 (+8.2 %), ships 403 → 397.7 (-1.3 %), планеты 229.3 → 226.7 (-1.2 %). Главный вклад в потерю MP — капитальные корабли: в v4 было -38.7 % (probe) / ещё хуже по warships, в v5 **-25…-30 %**; к baseline флот не вернулся. Сухой флот тоже не вернулся: `dry_fleet_pct` 24.2 → 35.2 (+45.5 %).

## 4. Пробы (свежий пересчёт `bots/tools/pattern_probes.py` на архивах baseline и candidate-v5)

```
PYTHONPATH=. .venv/bin/python -m bots.tools.pattern_probes \
  arena/analysis/panels/{baseline,candidate-v5}/matches/<match> --json \
  --out /tmp/opencode/candv5/probes/<panel>/<match>.json
```

Baseline пересчитан текущей версией проб на старом формате логов (fallback там, где нет `Decision.task`). `panel-report.md` самой панели показывает n=0 для новых проб, потому что сравнивает со старым `baseline/panel.json`; таблица ниже честнее.

| Проба | Ед. | baseline mean (6001/6002/6003) | v5 mean (6001/6002/6003) | Δ mean | Δ % | примечание |
|---|---|---:|---:|---:|---:|---|
| `base_defence_100_count` | records | 5.67 (6/5/6) | 6.67 (7/6/7) | +1.00 | +17.6 % | |
| `blocked_without_deadline_count` | groups | - (-/-/-) | 0 (0/0/0) | - | - | baseline missing; blocked-групп 1743/1689/2024, у всех deadline |
| `combat_ship_count` | ships | 117.00 | 88.33 (68/87/110) | -28.67 | -24.5 % | |
| `credit_concentration` | % | 84.50 | 86.77 | +2.27 | +2.7 % | |
| `deep_parked_count` | ships | 53.00 (47/63/49) | 67.00 (67/67/67) | +14.00 | **+26.4 %** | целевая |
| `dry_fleet_pct` | % | 24.20 (24/25.7/22.9) | 35.20 (41.8/39.2/24.6) | +11.00 | **+45.5 %** | целевая |
| `first_wave_empty_cargo_count` | records | 1180.00 | 1489.00 | +309.00 | +26.2 % | |
| `fuel_budget_short_pct` | % | - (-/-/-) | 2.23 (1.9/2.4/2.4) | - | - | baseline missing; report-only inc1 |
| `fuel_delivered_kt` | kt | 11080.67 | 7599.00 (4283/7773/10741) | -3481.67 | **-31.4 %** | |
| `handoff_to_hold_pct` | % | 3.10 (3.4/5.9/0) | 5.93 (9/0/8.8) | +2.83 | **+91.4 %** | целевая |
| `hiss_zero_yield_count` | records | 57.33 | 34.33 | -23.00 | -40.1 % | |
| `hold_with_fuel_unjustified_pct` | % | 3.33 (2.8/3.1/4.1) | 3.03 (3.1/3/3) | -0.30 | -9.0 % | baseline fallback по reason; v5: unjustified 48/49/60 из 1573/1610/1982 fuelled holds, deadline у 1521/1552/1912 |
| `idle_hold_no_reason_count` | records | 74.00 | 57.33 | -16.67 | -22.5 % | |
| `intent_owner_churn_pct` | % | 40.10 (fallback) | 27.73 (26/27.1/30.1) | -12.37 | -30.8 % | baseline fallback: summary role; v5: 91/95/113 кораблей с 3+ owner из 350/350/376 |
| `max_dry_streak` | turns | 40.33 (37/43/41) | 43.00 (43/43/43) | +2.67 | +6.6 % | целевая |
| `max_park_streak` | turns | 41.33 | 43.00 (43/43/43) | +1.67 | +4.0 % | целевая |
| `preempt_to_hold_pct` | % | 2.83 (fallback) | 4.47 (4.8/4.5/4.1) | +1.63 | +57.6 % | база событий несопоставима: 214/333/210 vs 2863/3017/3073 |
| `role_cooldown_hold_count` | records | 383.33 | 400.67 | +17.33 | +4.5 % | |
| `role_mismatch_pct` | % | 81.83 | 82.40 | +0.57 | +0.7 % | |
| `rotation_same_point_pct` | % | 2.67 (fallback, все попытки) | 0.00 (0/0/0) | -2.67 | -100.0 % | v5: только `rotated` (attempts 9/9/3); `rotation_no_exit` отдельно: attempts 210/143/178, same point **94.3/92.3/94.4 %**; merged 90.4/86.8/92.8 % |
| `support_hull_idle_count` | records | 320.33 | 407.00 | +86.67 | +27.1 % | |
| `tanker_idle_overlap_pct` | % | 47.30 (fallback) | 31.73 (27.9/28.5/38.8) | -15.57 | -32.9 % | определения разные; v5: overlap 115/114/165, tanker ships 120/117/165, idle 392/396/408 |
| `tanker_pair_split_count` | pairs | 0.00 (TRN-fallback) | 0.67 (0/0/2) | +0.67 | - | **жёсткий инвариант нарушен**: s6003 P251-261 и P251-374 («one side only», «tanker side missing»); pending_split 5/17/21; delivered 97/116/169; cancelled 0 |
| `tanker_wait_max` | turns | 13.00 (13/10/16) | 10.67 (10/9/13) | -2.33 | -17.9 % | целевая |
| `task_id_reuse_violations` | records | 0.00 (missing) | 0.00 (0/0/0) | +0.00 | - | v5: incidents 0, reset_race_turns 0, turn_summary_violations 0 |
| `tow_without_rendezvous` | warnings | 0.00 | 0.00 | +0.00 | - | |
| `useful_mission_pct` | % | 59.83 | 55.10 | -4.73 | -7.9 % | |
| `weak_heuristic_count` | records | 117.67 | 130.67 | +13.00 | +11.0 % | |
| `write_off_count` | records | 1881.33 (1206/2540/1898) | 2702.00 (3086/2868/2152) | +820.67 | **+43.6 %** | |
| `zero_speed_with_fuel_pct` | % | 40.60 (41.3/41.6/38.9) | 39.57 (37.2/38.3/43.2) | -1.03 | -2.5 % | целевая |

Улучшились: `rotation_same_point_pct` (условно — другое определение), `tanker_idle_overlap_pct` (условно), `intent_owner_churn_pct` (условно), `tanker_wait_max` (-17.9 %), `hiss_zero_yield_count`, `idle_hold_no_reason_count`, `hold_with_fuel_unjustified_pct`, `zero_speed_with_fuel_pct` (-2.5 %). Ухудшились целевые: dry (+45.5 %), deep_parked (+26.4 %), max_dry (+6.6 %), max_park (+4.0 %), handoff (+91.4 %), а также write_off (+43.6 %), fuel_delivered (-31.4 %), support_hull_idle (+27.1 %), first_wave_empty_cargo (+26.2 %). **Ни одна проба не улучшилась на ≥50 %** (лучшая `tanker_wait_max` -17.9 %).

### Детали новых проб

- **pair_split.** 0/0/2. Оба сплита в s6003: `P251-261` и `P251-374` — у пары осталась одна сторона, танкерная сторона отсутствует. `pending_split` 5/17/21 (pair_strikes≥1, ещё в grace 2): это не разрывы, но и не закрытые пары. `cancelled = 0` — событий `pair_cancelled` нет ни в одном матче, хотя `pair_split` событий 297 (105/43/149), а `turn_summary` aggregate pair_split 65/26/84.
- **Пары.** Кораблей с `pair_id`: 184/186/247, из них с **2+ pair_id**: 98/98/146 (частая пересборка пар, в т.ч. P0-tow-пары). Доставлено пар 97/116/169, pending 5/17/21, split 2, cancelled 0.
- **rotation.** `rotated`-попыток мало (9/9/3), все без смены точки; основной поток теперь `rotation_no_exit` (210/143/178 попыток), и в 92–94 % точка не меняется. Merged same-point 90.4/86.8/92.8 % — паттерн `rotation-no-exit` далёк от закрытия.
- **churn.** 27.73 % (26.0/27.1/30.1) при пороге 25: чуть выше порога; max owners 5.
- **tanker-idle.** 31.73 % (27.9/28.5/38.8) при пороге 5: далеко.
- **hold_with_fuel.** Неоправданных holds 48/49/60 (в v4 65/61/63); deadline есть у 1521/1552/1912 из 1572/1608/1978 fuelled holds с task.
- **preempt_to_hold.** 136/136/127 из 2863/3017/3073 preemption-событий (≤20 — проходит, но база событий другая, чем fallback baseline).
- **fuel_budget_short.** 85/110/112 из 4575/4607/4674 движущихся задач; без `fuel_short`-события 3/5/1; report-only inc1.
- **blocked_without_deadline.** 0: blocked-групп 1743/1689/2024, у всех deadline_turn > 0.
- **task_id_reuse.** 0 инцидентов, 0 reset race-turn, 0 turn_summary violations.

### Deadline re-arm, expiry/written_off, lifecycle

- **Deadline re-arm** (один task_id, deadline растёт): 148 / 147 / 192 случая у `hold_unjustified`+`blocked` (deadline каждый раз +5); `blocked`+`blocked` 12/10/7; `handoff` 9/4/5; `fuel_short` 1/4/2; `rotation_no_exit` 5/6/2; `leg_advanced` 4/4/5; **`mutation` 1 (s6002), `downgrade` 0**. То есть re-arm идёт в основном у заблокированных hold-задач, а не у mutation/downgrade.
- **Expiry/written_off** (агрегат `turn_summary.violations`, по-ходовые счётчики, не уникальные задачи): expired 249/253/306, written_off 234/243/296. Отдельных ship-level событий `expired`/`written_off` в decisions нет (statuses: active/blocked/handoff/completed/rotated/preempted/released) — expiry виден только в агрегате. `completed` 135/75/105, `released` 4/2/4.
- **Остатки:** pair_split без pair_cancelled, pending 5/17/21, 2 односторонние пары, re-arm заблокированных задач, rotation_no_exit 92–94 % в ту же точку.

## 5. Приёмка §7.4 (enforce)

«7 целевых проб» здесь = первые семь строк §7.3 (`dry_fleet_pct`, `max_dry_streak`, `deep_parked_count`, `max_park_streak`, `zero_speed_with_fuel_pct`, `tanker_wait_max`, `handoff_to_hold_pct`); при любом другом прочтении (набор intent-churn) ни одна проба тоже не улучшилась на ≥50 %.

| # | Критерий | Факт | Вердикт |
|---|---|---|---|
| 5a | `task_id_reuse_violations = 0` | 0/0/0 | **PASS** |
| 5b | `tanker_pair_split_count = 0` | 0/0/**2** (P251-261, P251-374; pending 5/17/21) | **FAIL** |
| 5c | `blocked_without_deadline_count = 0` | 0/0/0 | **PASS** |
| 6 | ≥4 из 7 целевых проб лучше на ≥50 %, ни одна не хуже шума | 0 из 7: улучшены только `tanker_wait_max` -17.9 % и `zero_speed` -2.5 %; ухудшены dry +45.5 %, deep_parked +26.4 %, max_dry +6.6 %, max_park +4.0 %, handoff +91.4 % | **FAIL** |
| 7a | `intent_owner_churn_pct ≤ 25` | 27.73 (26.0/27.1/30.1) | **FAIL** |
| 7b | `tanker_idle_overlap_pct ≤ 5` | 31.73 (27.9/28.5/38.8) | **FAIL** |
| 8a | score delta ≥ -1 % | -4.19 % (-692 из 16515) | **FAIL** |
| 8b | ни одна раса не потеряла >5 очков сверх шума | 6 рас хуже; 1, 5, 7, 8 — за 2 SE, 3 и 9 — за 1.5 SE | **FAIL** |
| 9 | нет переноса проблемы | формально не сработал (handoff и deep_parked ухудшились, а не улучшились), но кластер dry/parked/handoff хуже baseline, `write_off` +43.6 %, `fuel_delivered` -31.4 % при улучшении `tanker_wait` | **FAIL по картине** (условия критерия не выполнены) |
| 10a | host warnings 0 | 0 Red/0 ignored/0 materialized/0 vanished/0 Yellow | **PASS** |
| 10b | errors 0 | `[]` во всех матчах | **PASS** |
| 10c | replay_ok 3/3 | VPA replay не запускался (`vpa_replay: false`) | **N/A** |
| — | пороги §7.3, которые выполнены | `preempt_to_hold_pct` 4.47 ≤ 20, `fuel_budget_short_pct` 2.23 (report-only inc1) | — |

Shadow-приёмка (пп. 1–4) в этой задаче не перепроверялась; в контексте задачи golden off/shadow и replay s6004 уже проверены (shadow 50/50 команд совпадают с off, enforce-дистанция 112/9402 = 1.19 %).

## 6. Вердикт

**Не принято.** Жёсткий инвариант pair-split не выполнен (2 односторонние пары в s6003 + pending 5/17/21), целевые пробы не улучшены на 50 % (0 из 7), churn 27.7 > 25, tanker-idle 31.7 > 5, счёт -4.19 %, у 4 рас потеря за 2 SE.

Что реально улучшилось относительно v4: **MP +226** (15597 → 15823; -4.19 % к baseline вместо -5.56 %), `tanker_pair_split_count` 401 → 0.67 (артефакт `tow:*-0` исправлен, остались 2 реальные пары), `tanker_wait_max` 15.33 → 10.67 (теперь лучше baseline 13), `combat_ship_count` 71.67 → 88.33 (потеря -24.5 % вместо -38.7 %), `intent_owner_churn` 37.87 → 27.73, `tanker_idle_overlap` 41.87 → 31.73, `handoff_to_hold` 8.2 → 5.93. **0 host-алертов**, 0 materialized, task_id_reuse = 0, blocked_without_deadline = 0, нет фантомных 0x19.

Что осталось/ухудшилось: dry 35.2 % (+45.5 % к baseline), deep_parked 67 (+26.4 %), handoff 5.93 (+91.4 %), write_off +43.6 %, fuel_delivered -31.4 %, warships -29.8 %, rotation_no_exit 92–94 % в ту же точку, pair pending/split, expired/written_off агрегаты 249–306 / 234–296 за панель.

## 7. Рекомендации следующего шага

1. **Pair-атомарность:** 2 односторонние пары (P251-261, P251-374) и 5/17/21 pending; нет ни одного `pair_cancelled`, хотя pair_split событий 297. Нужно отменять пару обеими сторонами и закрывать pending до порога, иначе инвариант 5b не пройдёт.
2. **Churn/tanker-idle:** 27.7 и 31.7 при порогах 25 и 5. Tanker-idle далёк от цели: у 115–165 кораблей одновременно owner tanker и idle/parking. Разобрать жизненный цикл танкера (назначение → доставка → release), а не только счётчик.
3. **Rotation:** `rotation_no_exit` 92–94 % остаётся в той же точке; метрика `rotation_same_point_pct` 0 % обманчиво узкая (только `rotated`). Паттерн `rotation-no-exit` не закрывать.
4. **Dry/parked/handoff:** регрессия к baseline. Это кандидат на economy gate: enforce-ledger отбирает/держит корабли под military-задачи, а флот сохнет и паркуется; стоит проверить, не блокирует ли ledger экономику (fuel/refuel) на этих кораблях, прежде чем ещё сужать enforce.
5. **Дальнейшее сужение/доработка:** v5 улучшил счёт и пару-сплит относительно v4, но целевые пробы и жёсткий инвариант не закрыты. Следующий инкремент должен закрыть 5b и churn/tanker-idle, затем повторить панель; для шума желательно 5 seed (спека shadow и так требует 5), потому что SD дельт MP = 707 при n=3.
6. **Экономия топлива:** `fuel_delivered_kt` -31.4 % и `write_off_count` +43.6 % при сухом флоте 35 % — проверить, не стало ли хуже планирование топлива (fuel_budget_short report-only 2.2 %).

### Приложение: где что лежит

- Панель: `arena/analysis/panels/candidate-v5/` (`panel.json`, `panel-report.md`, `summary.json`, `matches/…`).
- Пересчитанные пробы, сканы и вспомогательные скрипты: `/tmp/opencode/candv5/` (`probes/`, `scan_0x0b.py`, `forensic_case.py`, `host_scan.sh`, `decisions_analysis.py`, `mp_races.py`, `compare_probes.py`).
- Сырые host-логи и turns распакованы в `/tmp/opencode/candv5/logs`, `/tmp/opencode/candv5/turns` (архивы не изменялись).
