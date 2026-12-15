# A/B 02: enforce без `logistics.dry_streak_limit` vs off

Дата: 2026-12-15. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off` (matcher из A/B 01, код `a03f8f5…`, off);
- candidate: `playbook-enforce-nodry` — `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.*`;
- отличие кода candidate: коммит `8a99187` добавил только filter
  `VGAP_PLAYBOOK_TARGETS` (off/shadow путь не менялся; `enforce.py` не
  импортируется при off);
- результаты: `/tmp/opencode/playbook-ab/enforce-nodry`,
  отчёт: `/tmp/opencode/playbook-ab/panel-report-nodry.md`.

## Счёт по seed

| Seed | off MP | nodry MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5993 | 6399 | +406 |
| 6002 | 5552 | 6097 | +545 |
| 6003 | 6045 | 5942 | -103 |
| **Итого** | **17590** | **18438** | **+848 (+4.8%)** |

Ошибок/issues у матчей нет; все 3 матча завершены на 50 ходов.

## Пробы (mean по 3 seed)

Улучшения:
- `dry_fleet_pct`: 19.20 → 17.47% (−1.73 п.п.);
- `fuel_delivered_kt`: 27058 → 33061 (+6003);
- `fuel_margin_violations`: 8.67 → 5.33 (−3.33);
- `first_wave_empty_cargo_count`: 1155.7 → 1012.0 (−143.7, все 3 seed лучше);
- `role_cooldown_hold_count`: 277.0 → 249.7 (−27.3, все 3 seed лучше);
- `useful_mission_pct`: 64.53 → 67.33% (+2.8 п.п.);
- `combat_ship_count`: 153.3 → 163.7 (+10.3, все 3 seed лучше);
- `tax_happiness_margin`: 27.33 → 35.67 (+8.33).

Ухудшения/смешанно:
- `weak_heuristic_count`: 141.3 → 164.7 (+23.3, все 3 seed хуже);
- `handoff_to_hold_pct`: 6.40 → 13.40% (+7.0 п.п.);
- `preempt_to_hold_pct`: 7.50 → 14.13% (+6.63 п.п.);
- `idle_hold_no_reason_count`: 74.0 → 83.3 (+9.3);
- `planet_factories_avg`: 24.17 → 22.57 (−1.6);
- `base_defence_100_count`: 8.67 → 7.33 (−1.33);
- `write_off_count`: 102 → 111.33 (+9.33, но 2/3 seed хуже);
- `hiss_zero_yield_count`: 20 → 29.3 (+9.3);
- `deep_parked_count`: 13.33 → 16.67 (+3.33);
- `rotation_same_point_pct`: 1.13 → 4.73% (+3.6 п.п.).

## Вывод

1. **Гипотеза подтвердилась:** `logistics.dry_streak_limit` (5→3 у всех рас)
   был основным источником регрессии A/B 01. Его исключение перевернуло
   итог с **−690 MP (−3.9%)** на **+848 MP (+4.8%)** на тех же 3 seed.
2. Enforce без dry-streak — **многообещающий кандидат**, но это ещё не
   принятие: плюс держится на 2 из 3 seed, а часть проб ухудшилась
   (`weak_heuristic`, `handoff/preempt_to_hold`, `write_off`).
3. По умолчанию `enforce` остаётся выключенным.

## Следующий шаг

- Проверить кандидата на **новых seed** (6004–6006), чтобы исключить
  подгонку под 6001–6003.
- Затем ablation по targets: только `fleet.roles.*`, только
  `economy.tax_policy`/`fleet.doctrine` и т.д., чтобы оставить только
  реально полезные цели.
- После этого — решение о включении конкретного подмножества в workflow
  и отдельная запись в панели/реестре.
