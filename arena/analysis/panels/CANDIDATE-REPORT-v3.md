# Candidate v3: приёмка панели (enforce)

- Дата: 2026-12-15, панель `candidate-v3` → `arena/analysis/panels/candidate-v3`.
- Baseline: `arena/analysis/panels/baseline` (bot_version `4d9f422c7ca6…`, сумма MP 16515).
- Candidate bot_version: `37e2ed104125e4ec090660ded42306f8ce5dfa61dc46d9e1d0a3637208796993` (одинаковый во всех 3 матчах).
- Длительность: 07:45:03 → 07:54:16 = **9 мин 13 с**; матчи 148.1 / 155.2 / 179.2 с.
- Код не редактировался; baseline, `candidate/`, `candidate-v2/`, `games/`, `vgap_bot` не изменялись. Временные файлы — `/tmp/opencode`.

## 1. Команда

```
cd /home/max/Coding/VPA/test_host
VGAP_INTENT_MODE=enforce PYTHONPATH=. .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v3 \
  --out arena/analysis/panels/candidate-v3 \
  --baseline arena/analysis/panels/baseline
```

Предусловия: матчей/серий не запущено, `candidate-v3` отсутствовал, RAM-диск `/mnt/vgap-arena-ram` пуст (4 ГБ), на диске 42 ГБ свободно. Exit code 0, падений нет.

**`intent_mode` не пишется в `panel.json`** (его там нет). Enforce задан явно через `VGAP_INTENT_MODE=enforce` и подтверждается косвенно: в `decisions/*.jsonl` есть поле `"task"` (в baseline таких записей 0), pair-поля (`pair_id`) и события `pair_split`; поток команд изменился относительно baseline (MP и поведение отличаются, что исключает shadow).

## 2. Проверка матчей

| Матч | match_id | bot_version | skipped | errors | turns | MP |
|---|---|---|---|---:|---|---:|---:|
| s6001 | s6001-t50-self-r1-11-std | 37e2ed10… | нет | `[]` | 50/50 | 4766 |
| s6002 | s6002-t50-self-r1-11-std | 37e2ed10… | нет | `[]` | 50/50 | 5109 |
| s6003 | s6003-t50-self-r1-11-std | 37e2ed10… | нет | `[]` | 50/50 | 5092 |

- self-play r1–11: `races.mp = [1..11]`, `races.opponent = []` во всех матчах.
- `replay_ok`: **не применимо** — панель запускалась без `--vpa-replay` (`vpa_replay: false`), `vpa_replay_errors: []` во всех матчах. VPA-replay не выполнялся.
- Decisions: `"task"` 27942 / 28812 / 28640 записей; `pair_id` 5275 (s6001); события `pair_split` 799 / 977 / 793; `task_id_reuse` 0 / 0 / 12. В baseline `"task"` = 0.
- `ANALYSIS.md`: ошибок разбора нет, но в s6002 написано «хост принял все ходы: ошибок и предупреждений нет» — это **неверно** (см. ниже). `match.json.warnings` неполон: 20 / 0 / 4 записи, тогда как в сырых host-логах RED-ходов 18 / 5 / 5.

### Сырые host-логи (`logs.tar.gz`, host-turn*.log)

```
mkdir -p /tmp/opencode/v3logs
tar xzf arena/analysis/panels/candidate-v3/matches/<match>/logs.tar.gz -C /tmp/opencode/v3logs/<match>
grep -rh "<pattern>" /tmp/opencode/v3logs --include='*.log' | wc -l
```

| Паттерн | s6001 | s6002 | s6003 | **v3 всего** | baseline |
|---|---:|---:|---:|---:|---:|
| `Red Alert` | 18 | 5 | 5 | **28** | 0 |
| `Turn ignored` | 18 | 5 | 5 | **28** | 0 |
| `materialized` | 18 | 5 | 5 | **28** | 0 |
| `vanished` | 0 | 0 | 0 | **0** | 6 |
| `Yellow Alert` | 0 | 0 | 0 | **0** | 6 |

Ожидание «0 по всем» **не выполнено**: 28 RED-ходов, в каждом ход игрока игнорируется целиком. Для сравнения, v2 давала 375/375/431. Baseline не идеален: у него 6 `Yellow Alert`/`vanished` (у v3 их 0), но Yellow Alert мягче RED (удаляются только вызвавшие команды, а не весь ход).

RED-ходы: s6001 r1 t25–34, r2 t38–45; s6002 r10 t40–41, r5 t45, r2 t48 и t50; s6003 r10 t38, r6 t39–41, r5 t50.

### Forensic 0x0B/0x19 (`/tmp/opencode/v3_forensic.py`: TRN+RST по RED-ходам)

- Планетных `0x19` сверх stock (Nground+Nmined): **0** — фантомных 0x19 нет.
- `0x0B`: 135 ордеров, из них положительные (заправка) 2816 kt, отрицательные (отдача) 1559 kt → **несбалансированных положительных 1257 kt**; host материализовал **591 kt** суммарно.
- Примеры: s6001 t25–34 r1 `pos=109 neg=38 unpaired=71`, материализация 28 kt на планете 340 каждый ход; s6002 t40–41 r10 `pos=124 neg=0 unpaired=124`, 98 kt на планете 184; s6003 t39–41 r6 `unpaired=95`, 34 kt на планете 90.
- Вывод: RED Alert вызывается непарной положительной половиной `0x0B` (корабль берёт топливо без отдающей стороны, планета не имеет столько нейтрониума) → PHost материализует недостачу и игнорирует ход. Это согласуется с `tanker_pair_split_count=46.3` и `task_id_reuse_violations=1`.

## 3. Счёт

| Seed | baseline MP | v3 MP | Δ MP |
|---:|---:|---:|---:|
| 6001 | 5674 | 4766 | -908 |
| 6002 | 5539 | 5109 | -430 |
| 6003 | 5302 | 5092 | -210 |
| **Сумма** | **16515** | **14967** | **-1548 (-9.37 %)** |

Все три seed отрицательные (среднее Δ -516, SE по seed ≈ 203). Порог §7.4 ≥ -1 % провален.

### MP по расам (среднее по 3 seed)

| Раса | baseline | v3 | Δ |
|---:|---:|---:|---:|
| 1 | 564.7 | 510.0 | -54.7 |
| 2 | 549.0 | 419.3 | -129.7 |
| 3 | 379.3 | 334.7 | -44.7 |
| 4 | 374.7 | 422.7 | +48.0 |
| 5 | 462.0 | 400.3 | -61.7 |
| 6 | 924.3 | 749.7 | -174.7 |
| 7 | 466.0 | 281.0 | -185.0 |
| 8 | 379.7 | 365.3 | -14.3 |
| 9 | 603.0 | 649.7 | +46.7 |
| 10 | 413.3 | 547.7 | +134.3 |
| 11 | 389.0 | 308.7 | -80.3 |

Расы 7 и 11 хуже во всех трёх seed; 2, 6, 7, 11 потеряли более 5 очков заметно сверх разброса. Критерий «ни одна раса не потеряла больше 5 очков сверх шума» провален.

## 4. Пробы (свежий пересчёт `bots/tools/pattern_probes.py` на архивах baseline и v3)

```
PYTHONPATH=. .venv/bin/python -m bots.tools.pattern_probes \
  arena/analysis/panels/{baseline,candidate-v3}/matches/<match> --json --out /tmp/opencode/probes/<...>.json
```

Baseline пересчитан текущей версией проб (в старом `baseline/panel.json` 8 новых проб были fallback n=0; теперь для большинства есть реальные значения). `blocked_without_deadline_count` и `fuel_budget_short_pct` на baseline по-прежнему отсутствуют (None) — fallback.

| Проба | Ед. | baseline mean (6001/6002/6003) | v3 mean (6001/6002/6003) | Δ mean | Δ % | baseline ранее |
|---|---|---:|---:|---:|---:|---|
| `base_defence_100_count` | records | 5.67 (6/5/6) | 8.67 (18/4/4) | +3.00 | +52.9% | n=3 |
| `blocked_without_deadline_count` | groups | None (-/-/-) | 0 (0/0/0) | - | - | fallback (n=0) |
| `combat_ship_count` | ships | 117 (118/124/109) | 90.33 (98/103/70) | -26.67 | -22.8% | n=3 |
| `credit_concentration` | % | 84.5 (93.7/82.2/77.6) | 88.33 (90.6/88.3/86.1) | +3.83 | +4.5% | n=3 |
| `deep_parked_count` | ships | 53 (47/63/49) | 62.67 (56/58/74) | +9.67 | +18.2% | n=3 |
| `dry_fleet_pct` | % | 24.2 (24/25.7/22.9) | 31.03 (28.2/28.8/36.1) | +6.83 | +28.2% | n=3 |
| `first_wave_empty_cargo_count` | records | 1180 (1355/1004/1181) | 1212.67 (1168/1281/1189) | +32.67 | +2.8% | n=3 |
| `fuel_budget_short_pct` | % | None (-/-/-) | 3.4 (3.4/3.9/2.9) | - | - | fallback (n=0) |
| `fuel_delivered_kt` | kt | 11080.67 (10317/11932/10993) | 8735.67 (8238/10774/7195) | -2345.00 | -21.2% | n=3 |
| `handoff_to_hold_pct` | % | 3.1 (3.4/5.9/0) | 13.03 (11.5/10.1/17.5) | +9.93 | +320.4% | n=3 |
| `hiss_zero_yield_count` | records | 57.33 (12/106/54) | 38.67 (47/69/0) | -18.67 | -32.6% | n=3 |
| `hold_with_fuel_unjustified_pct` | % | 3.33 (2.8/3.1/4.1) | 3.87 (3.4/4.5/3.7) | +0.53 | +16.0% | fallback (n=0) |
| `idle_hold_no_reason_count` | records | 74 (69/71/82) | 62.33 (61/67/59) | -11.67 | -15.8% | n=3 |
| `intent_owner_churn_pct` | % | 40.1 (38.9/39.8/41.6) | 33.97 (35.1/29.2/37.6) | -6.13 | -15.3% | fallback (n=0) |
| `max_dry_streak` | turns | 40.33 (37/43/41) | 43 (43/43/43) | +2.67 | +6.6% | n=3 |
| `max_park_streak` | turns | 41.33 (40/43/41) | 42.67 (42/43/43) | +1.33 | +3.2% | n=3 |
| `preempt_to_hold_pct` | % | 2.83 (3.7/4.8/0) | 4.07 (4.1/3.7/4.4) | +1.23 | +43.5% | fallback (n=0) |
| `role_cooldown_hold_count` | records | 383.33 (392/384/374) | 335.33 (291/343/372) | -48.00 | -12.5% | n=3 |
| `role_mismatch_pct` | % | 81.83 (81.6/81.3/82.6) | 82.13 (81.6/80.8/84) | +0.30 | +0.4% | n=3 |
| `rotation_same_point_pct` | % | 2.67 (8/0/0) | 53.57 (43.9/55.8/61) | +50.90 | +1908.8% | fallback (n=0) |
| `support_hull_idle_count` | records | 320.33 (331/399/231) | 288.33 (289/283/293) | -32.00 | -10.0% | n=3 |
| `tanker_idle_overlap_pct` | % | 47.3 (53.8/37.7/50.4) | 51.6 (51.2/51.8/51.8) | +4.30 | +9.1% | fallback (n=0) |
| `tanker_pair_split_count` | pairs | 0 (0/0/0) | 46.33 (41/47/51) | +46.33 | - | fallback (n=0) |
| `tanker_wait_max` | turns | 13 (13/10/16) | 15.67 (18/12/17) | +2.67 | +20.5% | n=3 |
| `task_id_reuse_violations` | records | 0 (0/0/0) | 1 (0/0/3) | +1.00 | - | fallback (n=0) |
| `tow_without_rendezvous` | warnings | 0 (0/0/0) | 0 (0/0/0) | +0.00 | - | n=3 |
| `useful_mission_pct` | % | 59.83 (59.9/57.1/62.5) | 59.03 (60.4/63/53.7) | -0.80 | -1.3% | n=3 |
| `weak_heuristic_count` | records | 117.67 (111/110/132) | 114.67 (127/91/126) | -3.00 | -2.5% | n=3 |
| `write_off_count` | records | 1881.33 (1206/2540/1898) | 2073.33 (1701/1688/2831) | +192.00 | +10.2% | n=3 |
| `zero_speed_with_fuel_pct` | % | 40.6 (41.3/41.6/38.9) | 35.07 (36.7/34.5/34) | -5.53 | -13.6% | n=3 |

Улучшились: `zero_speed_with_fuel_pct` (-13.6 %), `intent_owner_churn_pct` (-15.3 %), `hiss_zero_yield_count`, `idle_hold_no_reason_count`, `role_cooldown_hold_count`, `support_hull_idle_count`, `weak_heuristic_count`. Ухудшились почти все целевые: dry/parked/streaks/tanker_wait/handoff/rotation/pair_split/task_id_reuse/fuel_delivered/write_off.

### Намеренные изменения определений T5

`tanker_idle_overlap_pct`, `rotation_same_point_pct`, `preempt_to_hold_pct`, `task_id_reuse_violations`, `tanker_pair_split_count`, `blocked_without_deadline_count` переопределены в T5. В старом baseline `panel.json` их не было (fallback n=0); свежий пересчёт даёт реальные baseline-значения для всех, кроме `blocked_without_deadline_count` (None). Поэтому сравнение выше корректно парное, но baseline-числа этих проб не тождественны тем, что были в v1/v2-отчётах.

## 5. Приёмка §7.4 (enforce)

| # | Критерий | Факт | Вердикт |
|---|---|---|---|
| 5a | `task_id_reuse_violations=0` | 1.0 (seed 6003: 3 записи) | **FAIL** |
| 5b | `tanker_pair_split_count=0` | 46.33 (41/47/51) | **FAIL** |
| 5c | `blocked_without_deadline_count=0` | 0 | PASS |
| 6 | ≥4 из 7 целевых проб лучше на ≥50 %, ни одна не хуже шума | 0 из 7 при любом прочтении «7 целевых»: набор intent-churn (лучшая `intent_owner_churn` -15 %) или ядро §7.3 (лучшая `zero_speed_with_fuel` -13.6 %); многие ухудшились | **FAIL** |
| 7a | `intent_owner_churn_pct ≤ 25` | 33.97 | **FAIL** |
| 7b | `tanker_idle_overlap_pct ≤ 5` | 51.6 | **FAIL** |
| 8a | score delta ≥ -1 % | -9.37 % | **FAIL** |
| 8b | ни одна раса не потеряла >5 очков сверх шума | 7 рас хуже, 2,6,7,11 — на десятки-сотни очков; 7 и 11 хуже во всех seed | **FAIL** |
| 9 | нет переноса проблемы | handoff 3.1→13.0, tanker_wait 13→15.7, deep_parked 53→62.7, dry 24.2→31.0, fuel_delivered -21 % | **FAIL** |
| 10a | host warnings 0 | 28 Red Alert / 28 Turn ignored / 28 materialized (591 kt) | **FAIL** |
| 10b | errors 0 | `[]` во всех матчах | PASS |
| 10c | replay_ok 3/3 | не проверялось: панель без `--vpa-replay` | N/A |

## 6. Вердикт

**Не принято.** Жёсткие инварианты нарушены (pair split и task_id reuse), host warnings не нулевые (28 RED-ходов с игнорированием хода), панельный счёт -9.4 %, целевые пробы не улучшены на 50 % и многие деградировали. Единственные плюсы: `blocked_without_deadline=0`, errors 0, нет фантомных 0x19, 0 vanished/Yellow (против 6 в baseline), улучшены zero_speed/intent_churn/hiss/idle/role-cooldown.

## 7. Проблемы и следующий шаг

1. **Непарные 0x0B** (главное): положительная половина заправки без отдающей стороны; enforce не отменяет пару и не режет load. 1257 kt unpaired → 591 kt materialized → 28 RED. Нужно: при сборке 0x0B проверять, что сумма положительных дельт по расе покрыта отрицательными + stock планеты, иначе отменять/урезать до баланса (не чинил: код не редактируется в этой задаче).
2. `tanker_pair_split_count` 46.3 и `task_id_reuse` 1: pair-атомарность и стабильность task_id не держатся на панели, хотя на replay s6004 R9 были 0.
3. `rotation_same_point_pct` 53.6 (было 2.7) и `handoff_to_hold_pct` 13.0 (было 3.1) — rotation/handoff массово возвращаются в ту же точку.
4. `match.json.warnings`/`ANALYSIS.md` недосчитывают host-предупреждения (s6002: 0 при 5 RED-ходах) — доверять только сырым host-логам.
5. Повторная панель после фикса pair-баланса; приёмка требует 0 RED и возврата MP к baseline ±1 %.
