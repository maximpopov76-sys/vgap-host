# Панель: `baseline` → `candidate-v3`

- Baseline bot_version: `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- Candidate bot_version: `37e2ed104125e4ec090660ded42306f8ce5dfa61dc46d9e1d0a3637208796993`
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
| 6001 | 5674 | 4766 | -908 | 0 | 0 | +0 | -908 |
| 6002 | 5539 | 5109 | -430 | 0 | 0 | +0 | -430 |
| 6003 | 5302 | 5092 | -210 | 0 | 0 | +0 | -210 |

- Итог Δ: mp -1548, opponent +0, score delta -1548.

## Пробы

| Проба | Ед. | n | base mean | cand mean | Δ mean | Δ median | ↑ | ↓ | = |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `base_defence_100_count` | records | 3 | 5.67 | 8.67 | +3 | -1 | 1 | 2 | 0 |
| `blocked_without_deadline_count` | groups | 0 | - | 0.00 | - | - | 0 | 0 | 0 |
| `combat_ship_count` | ships | 3 | 117.00 | 90.33 | -26.667 | -21 | 0 | 3 | 0 |
| `credit_concentration` | % | 3 | 84.50 | 88.33 | +3.833 | +6.1 | 2 | 1 | 0 |
| `deep_parked_count` | ships | 3 | 53.00 | 62.67 | +9.667 | +9 | 2 | 1 | 0 |
| `dry_fleet_pct` | % | 3 | 24.20 | 31.03 | +6.833 | +4.2 | 3 | 0 | 0 |
| `first_wave_empty_cargo_count` | records | 3 | 1180.00 | 1212.67 | +32.667 | +8 | 2 | 1 | 0 |
| `fuel_budget_short_pct` | % | 0 | - | 3.40 | - | - | 0 | 0 | 0 |
| `fuel_delivered_kt` | kt | 3 | 11080.67 | 8735.67 | -2345 | -2079 | 0 | 3 | 0 |
| `handoff_to_hold_pct` | % | 3 | 3.10 | 13.03 | +9.933 | +8.1 | 3 | 0 | 0 |
| `hiss_zero_yield_count` | records | 3 | 57.33 | 38.67 | -18.667 | -37 | 1 | 2 | 0 |
| `hold_with_fuel_unjustified_pct` | % | 0 | - | 3.87 | - | - | 0 | 0 | 0 |
| `idle_hold_no_reason_count` | records | 3 | 74.00 | 62.33 | -11.667 | -8 | 0 | 3 | 0 |
| `intent_owner_churn_pct` | % | 0 | - | 33.97 | - | - | 0 | 0 | 0 |
| `max_dry_streak` | turns | 3 | 40.33 | 43.00 | +2.667 | +2 | 2 | 0 | 1 |
| `max_park_streak` | turns | 3 | 41.33 | 42.67 | +1.333 | +2 | 2 | 0 | 1 |
| `preempt_to_hold_pct` | % | 0 | - | 4.07 | - | - | 0 | 0 | 0 |
| `role_cooldown_hold_count` | records | 3 | 383.33 | 335.33 | -48 | -41 | 0 | 3 | 0 |
| `role_mismatch_pct` | % | 3 | 81.83 | 82.13 | +0.3 | +0 | 1 | 1 | 1 |
| `rotation_same_point_pct` | % | 0 | - | 53.57 | - | - | 0 | 0 | 0 |
| `support_hull_idle_count` | records | 3 | 320.33 | 288.33 | -32 | -42 | 1 | 2 | 0 |
| `tanker_idle_overlap_pct` | % | 0 | - | 51.60 | - | - | 0 | 0 | 0 |
| `tanker_pair_split_count` | pairs | 0 | - | 46.33 | - | - | 0 | 0 | 0 |
| `tanker_wait_max` | turns | 3 | 13.00 | 15.67 | +2.667 | +2 | 3 | 0 | 0 |
| `task_id_reuse_violations` | records | 0 | - | 1.00 | - | - | 0 | 0 | 0 |
| `tow_without_rendezvous` | warnings | 3 | 0.00 | 0.00 | +0 | +0 | 0 | 0 | 3 |
| `useful_mission_pct` | % | 3 | 59.83 | 59.03 | -0.8 | +0.5 | 2 | 1 | 0 |
| `weak_heuristic_count` | records | 3 | 117.67 | 114.67 | -3 | -6 | 1 | 2 | 0 |
| `write_off_count` | records | 3 | 1881.33 | 2073.33 | +192 | +495 | 2 | 1 | 0 |
| `zero_speed_with_fuel_pct` | % | 3 | 40.60 | 35.07 | -5.533 | -4.9 | 0 | 3 | 0 |
