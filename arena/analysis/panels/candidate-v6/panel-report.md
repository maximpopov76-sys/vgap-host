# Панель: `baseline` → `candidate-v6`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `ad7424e59abc26751738712f10b5565a30e18f2589283dc7e6984741c441df32`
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
| 6001 | 5674 | 6039 | +365 | 0 | 0 | +0 | +365 |
| 6002 | 5539 | 5146 | -393 | 0 | 0 | +0 | -393 |
| 6003 | 5302 | 5270 | -32 | 0 | 0 | +0 | -32 |

- Итог Δ: mp -60, opponent +0, score delta -60.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 6.67 | +1 | +1 | 2 | 0 | 1 |
| `blocked_without_deadline_count` | groups | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 150.67 | +33.667 | +28 | 3 | 0 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 82.77 | -1.733 | +3.7 | 2 | 1 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 13.33 | -39.667 | -38 | 0 | 3 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 17.57 | -6.633 | -6.6 | 0 | 3 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1167.33 | -12.667 | -6 | 1 | 2 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 2.97 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 26503.67 | +15423 | +15267 | 3 | 0 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 10.77 | +7.667 | +9.3 | 2 | 1 | 0 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 8.33 | -49 | -50 | 1 | 2 | 0 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 3.87 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 76.33 | +2.333 | +4 | 2 | 1 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 26.57 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 24.67 | -15.667 | -24 | 1 | 2 | 0 |
| `max_park_streak` | turns | 3 | 41.33 | 39.33 | -2 | -3 | 1 | 2 | 0 |
| `preempt_to_hold_pct` | % | 0 | - | 1.60 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 249.67 | -133.667 | -128 | 0 | 3 | 0 |
| `role_mismatch_pct` | % | 3 | 81.83 | 76.83 | -5 | -4.7 | 0 | 3 | 0 |
| `rotation_same_point_pct` | % | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 262.67 | -57.667 | -71 | 1 | 2 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 54.60 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 0.33 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 11.33 | -1.667 | -2 | 1 | 2 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 70.40 | +10.567 | +13.6 | 3 | 0 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 144.33 | +26.667 | +7 | 3 | 0 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 98.67 | -1782.67 | -1754 | 0 | 3 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 41.27 | +0.667 | +0.5 | 2 | 1 | 0 |
