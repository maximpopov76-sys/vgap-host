# Панель: `baseline` → `candidate`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `df98966774c326ff0ccebb2ce533ceda626745f43048e9330e9f5e938189e0bf`
- Режим: opponent `self`, рас у бота `11`, ходов `50`, shiplist `standard`, старт `1` планета(ы) / `0` кораблей
- Общие seed: [6001, 6002, 6003]
- Со счётом у обеих панелей: [6001, 6002, 6003]
- Только в baseline: []
- Только в candidate: []

> Только цифры. «Fixed» в реестре паттернов означает улучшение
> пробы на панели, а не исчезновение строки из лога. Решение о
> приёме патча принимает человек, отчёт его не выносит.

## Счёт по seed

| Seed | mp base | mp cand | Δ mp | opp base | opp cand | Δ opp | Δ Δ |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 6001 | 5674 | 5138 | -536 | 0 | 0 | +0 | -536 |
| 6002 | 5539 | 4411 | -1128 | 0 | 0 | +0 | -1128 |
| 6003 | 5302 | 4698 | -604 | 0 | 0 | +0 | -604 |

- Итог Δ: mp -2268, opponent +0, score delta -2268.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 28.67 | +23 | +17 | 3 | 0 | 0 |
| `blocked_without_deadline_count` | records | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 37.67 | -79.333 | -86 | 0 | 3 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 86.77 | +2.267 | -2.5 | 1 | 2 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 92.67 | +39.667 | +43 | 3 | 0 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 40.13 | +15.933 | +15.2 | 3 | 0 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1303.33 | +123.333 | +110 | 3 | 0 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 2.67 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 38.00 | -11042.7 | -10981 | 0 | 3 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 23.60 | +20.5 | +23.3 | 3 | 0 | 0 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 3.33 | -54 | -54 | 0 | 3 | 0 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 1.80 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 47.33 | -26.667 | -27 | 0 | 3 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 11.00 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 41.67 | +1.333 | +0 | 1 | 1 | 1 |
| `max_park_streak` | turns | 3 | 41.33 | 41.33 | +0 | +1 | 2 | 1 | 0 |
| `preempt_to_hold_pct` | % | 0 | - | 8.13 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 495.00 | +111.667 | +129 | 2 | 1 | 0 |
| `role_mismatch_pct` | % | 3 | 81.83 | 84.87 | +3.033 | +3 | 3 | 0 | 0 |
| `rotation_same_point_pct` | % | 0 | - | 93.33 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 109.00 | -211.333 | -235 | 0 | 3 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 32.00 | +19 | +17 | 3 | 0 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 532.67 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 35.47 | -24.367 | -26.1 | 0 | 3 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 170.00 | +52.333 | +28 | 3 | 0 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 2421.00 | +539.667 | +430 | 2 | 1 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 40.50 | -0.1 | -0.1 | 1 | 2 | 0 |
