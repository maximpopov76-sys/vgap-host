# Панель: `baseline` → `candidate-v5`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `5c64cea692de89e282ad1a56d523a1467b88eaab4b15b1d047948297d33eaab6`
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
| 6001 | 5674 | 4795 | -879 | 0 | 0 | +0 | -879 |
| 6002 | 5539 | 5202 | -337 | 0 | 0 | +0 | -337 |
| 6003 | 5302 | 5826 | +524 | 0 | 0 | +0 | +524 |

- Итог Δ: mp -692, opponent +0, score delta -692.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 6.67 | +1 | +1 | 3 | 0 | 0 |
| `blocked_without_deadline_count` | groups | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 88.33 | -28.667 | -37 | 1 | 2 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 86.77 | +2.267 | +1.2 | 2 | 1 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 67.00 | +14 | +18 | 3 | 0 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 35.20 | +11 | +13.5 | 3 | 0 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1489.00 | +309 | +324 | 3 | 0 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 2.23 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 7599.00 | -3481.67 | -4159 | 0 | 3 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 5.93 | +2.833 | +5.6 | 2 | 1 | 0 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 34.33 | -23 | -12 | 1 | 2 | 0 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 3.03 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 57.33 | -16.667 | -17 | 0 | 3 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 27.73 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 43.00 | +2.667 | +2 | 2 | 0 | 1 |
| `max_park_streak` | turns | 3 | 41.33 | 43.00 | +1.667 | +2 | 2 | 0 | 1 |
| `preempt_to_hold_pct` | % | 0 | - | 4.47 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 400.67 | +17.333 | +44 | 2 | 1 | 0 |
| `role_mismatch_pct` | % | 3 | 81.83 | 82.40 | +0.567 | +0.1 | 2 | 1 | 0 |
| `rotation_same_point_pct` | % | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 407.00 | +86.667 | +151 | 2 | 1 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 31.73 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 0.67 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 10.67 | -2.333 | -3 | 0 | 3 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 55.10 | -4.733 | -4.7 | 0 | 3 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 130.67 | +13 | +9 | 2 | 1 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 2702.00 | +820.667 | +328 | 3 | 0 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 39.57 | -1.033 | -3.3 | 1 | 2 | 0 |
