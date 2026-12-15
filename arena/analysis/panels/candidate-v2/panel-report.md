# Панель: `baseline` → `candidate-v2`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `c00fbb0c5d7fc9b609711a20d84407cde841a2a30d125abb2c89c86efd6f435b`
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
| 6001 | 5674 | 4631 | -1043 | 0 | 0 | +0 | -1043 |
| 6002 | 5539 | 4189 | -1350 | 0 | 0 | +0 | -1350 |
| 6003 | 5302 | 3702 | -1600 | 0 | 0 | +0 | -1600 |

- Итог Δ: mp -3993, opponent +0, score delta -3993.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 67.33 | +61.667 | +62 | 3 | 0 | 0 |
| `blocked_without_deadline_count` | records | 0 | - | 5.67 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 48.67 | -68.333 | -73 | 0 | 3 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 61.63 | -22.867 | -5.6 | 0 | 3 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 71.33 | +18.333 | +21 | 3 | 0 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 30.13 | +5.933 | +5.3 | 3 | 0 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1204.33 | +24.333 | -53 | 1 | 2 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 3.80 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 21698.00 | +10617.3 | +9830 | 3 | 0 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 10.10 | +7 | +4.1 | 3 | 0 | 0 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 16.00 | -41.333 | -18 | 0 | 2 | 1 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 3.70 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 59.67 | -14.333 | -4 | 1 | 2 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 31.07 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 42.33 | +2 | +2 | 2 | 1 | 0 |
| `max_park_streak` | turns | 3 | 41.33 | 42.00 | +0.667 | +2 | 2 | 1 | 0 |
| `preempt_to_hold_pct` | % | 0 | - | 26.70 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 312.00 | -71.333 | -65 | 1 | 2 | 0 |
| `role_mismatch_pct` | % | 3 | 81.83 | 83.43 | +1.6 | +1.6 | 3 | 0 | 0 |
| `rotation_same_point_pct` | % | 0 | - | 77.97 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 226.00 | -94.333 | -63 | 0 | 3 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 53.47 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 2.33 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 22.33 | +9.333 | +11 | 3 | 0 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 140.00 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 66.63 | +6.8 | +8.6 | 2 | 1 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 115.00 | -2.667 | -8 | 1 | 2 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 1740.00 | -141.333 | -464 | 1 | 2 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 32.67 | -7.933 | -8 | 0 | 3 | 0 |
