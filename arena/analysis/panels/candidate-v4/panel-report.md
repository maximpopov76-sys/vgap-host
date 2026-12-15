# Панель: `baseline` → `candidate-v4`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `2666a27de817a13bb1d0d69bea296f6fd53e80af143977c5f3503347a1d42f0d`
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
| 6001 | 5674 | 4939 | -735 | 0 | 0 | +0 | -735 |
| 6002 | 5539 | 5285 | -254 | 0 | 0 | +0 | -254 |
| 6003 | 5302 | 5373 | +71 | 0 | 0 | +0 | +71 |

- Итог Δ: mp -918, opponent +0, score delta -918.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 7.67 | +2 | +1 | 3 | 0 | 0 |
| `blocked_without_deadline_count` | groups | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 71.67 | -45.333 | -46 | 0 | 3 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 89.83 | +5.333 | +7.6 | 3 | 0 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 65.33 | +12.333 | +15 | 3 | 0 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 34.57 | +10.367 | +10.4 | 3 | 0 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1142.67 | -37.333 | -81 | 1 | 2 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 3.70 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 8521.33 | -2559.33 | -2800 | 0 | 3 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 8.20 | +5.1 | +2.5 | 2 | 0 | 1 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 68.33 | +11 | -49 | 1 | 2 | 0 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 4.33 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 70.33 | -3.667 | -1 | 1 | 2 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 37.87 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 42.33 | +2 | +2 | 2 | 0 | 1 |
| `max_park_streak` | turns | 3 | 41.33 | 40.67 | -0.667 | +0 | 0 | 1 | 2 |
| `preempt_to_hold_pct` | % | 0 | - | 4.47 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 340.67 | -42.667 | -64 | 0 | 2 | 1 |
| `role_mismatch_pct` | % | 3 | 81.83 | 84.93 | +3.1 | +2.7 | 3 | 0 | 0 |
| `rotation_same_point_pct` | % | 0 | - | 5.00 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 348.67 | +28.333 | +57 | 2 | 1 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 41.87 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 401.00 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 15.33 | +2.333 | +2 | 2 | 1 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 64.20 | +4.367 | +7.7 | 2 | 1 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 139.33 | +21.667 | +11 | 2 | 1 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 2549.67 | +668.333 | +578 | 3 | 0 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 34.00 | -6.6 | -6.4 | 0 | 3 | 0 |
