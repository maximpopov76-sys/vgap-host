# A/B 06: расширенная проверка enforce-nodry на seed 6007–6009

Дата: 2026-12-15. Панель PHost, `seeds 6007-6009`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off-3` (off, код `72f07aa…`);
- candidate: `playbook-enforce-nodry-3` — тот же код,
  `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.*`;
- отчёт: `/tmp/opencode/playbook-ab/panel-report-nodry-3.md`.

## Счёт по seed

| Seed | off MP | nodry MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6007 | 5816 | 5866 | +50 |
| 6008 | 6107 | 5380 | −727 |
| 6009 | 5093 | 5124 | +31 |
| **Итого** | **17016** | **16370** | **−646 (−3.8%)** |

Ошибок/issues у матчей нет. Один seed (6008) дал большой минус.

## Пробы на новых seed (mean по 3)

Улучшения:
- `first_wave_empty_cargo_count`: 1350.7 → 1188.7 (−162, 2/3 seed лучше);
- `write_off_count`: 140.0 → 86.7 (−53.3, все 3 seed лучше);
- `role_cooldown_hold_count`: 243.0 → 208.3 (−34.7, все 3 seed лучше);
- `tax_happiness_margin`: 26.33 → 48.33 (+22);
- `useful_mission_pct`: 66.73 → 68.20%;
- `dry_fleet_pct`: 19.07 → 18.07%;
- `weak_heuristic_count`: 151.0 → 137.3.

Ухудшения:
- `combat_ship_count`: 154.0 → 135.7 (−18.3, все 3 seed хуже);
- `handoff_to_hold_pct`: 8.37 → 14.13% (+5.77 п.п., все 3 seed хуже);
- `preempt_to_hold_pct`: 8.93 → 14.80% (+5.87 п.п., все 3 seed хуже);
- `credit_concentration`: 79.83 → 84.73% (+4.9, все 3 seed хуже);
- `tanker_idle_overlap_pct`: 61.80 → 65.87% (+4.07, все 3 seed хуже);
- `intent_owner_churn_pct`: 31.63 → 35.07% (+3.43, все 3 seed хуже);
- `idle_hold_no_reason_count`: 74.67 → 81.33 (+6.67, все 3 seed хуже);
- `support_hull_idle_count`: 254.7 → 264.7 (+10).

## Итог по 9 seed (6001–6009)

| Блок | Δ MP |
|---|---:|
| 6001–6003 (A/B 02) | +848 |
| 6004–6006 (A/B 03) | +154 |
| 6007–6009 (A/B 06) | −646 |
| **Итого 9 seed** | **+356 (+0.7%)** |

- 5 seed лучше, 4 хуже; медиана +31 MP; разброс от −727 до +545.
- Устойчивые сдвиги проб за 9 seed:
  - лучше: `first_wave_empty_cargo_count` −121 (8/9 seed лучше),
    `role_cooldown_hold_count` −20 (8/9 лучше),
    `fuel_delivered_kt` +2182 (6/9 лучше),
    `fuel_margin_violations` −2.56 (6/9 лучше),
    `tax_happiness_margin` +18.9, `useful_mission_pct` +1.9 п.п.;
  - хуже: `idle_hold_no_reason_count` +8.6 (8/9 хуже),
    `handoff_to_hold_pct` +4.8 п.п. (8/9 хуже),
    `preempt_to_hold_pct` +4.6 п.п. (8/9 хуже),
    `intent_owner_churn_pct` +2.5 п.п. (8/9 хуже),
    `tanker_idle_overlap_pct` +2.4 п.п.

## Вывод

**Enforce-nodry не принят:** за 9 seed средний/суммарный эффект в пределах
шума (+0.7%, медиана +31 MP), один seed дал −727. Улучшения по
первоволновым/топливным пробам соседствуют с устойчивым ухудшением
hold-ротаций/intent churn.

Решение:
- `enforce` остаётся experimental/off;
- `logistics.dry_streak_limit` не включать;
- никакой target-набор из A/B 01–06 не включать в постоянный workflow;
- переходить к структурным улучшениям (object-aware targets, недостающие
  поля настроек, проверка правил на пробах), а не подгонять seed-панель.
