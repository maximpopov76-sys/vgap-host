# A/B 03: проверка enforce-nodry на новых seed 6004–6006

Дата: 2026-12-15. Панель PHost, `seeds 6004-6006`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off-2` (off, код `72f07aa…`);
- candidate: `playbook-enforce-nodry-2` — тот же код,
  `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.*`;
- отчёт: `/tmp/opencode/playbook-ab/panel-report-nodry-2.md`.

## Счёт по seed

| Seed | off MP | nodry MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6004 | 5466 | 5937 | +471 |
| 6005 | 5774 | 5644 | −130 |
| 6006 | 5612 | 5425 | −187 |
| **Итого** | **16852** | **17006** | **+154 (+0.9%)** |

Ошибок/issues у матчей нет.

## Сводка по 6 seed (6001–6006)

| Seed | Δ MP |
| ---: | ---: |
| 6001 | +406 |
| 6002 | +545 |
| 6003 | −103 |
| 6004 | +471 |
| 6005 | −130 |
| 6006 | −187 |
| **Итого** | **+1002 (+2.9%)** |

- 3 seed лучше, 3 хуже; медианная дельта +151.5 MP;
- по расам (сумма за 6 seed): race 10 +801 (5/6 лучше), race 7 +546,
  race 1 +458, race 6 +343; хуже всего race 4 −461, race 5 −413,
  race 8 −186, race 3 −145, race 9 −39.

## Пробы на новых seed (mean по 3)

Улучшения:
- `first_wave_empty_cargo_count`: 1186.3 → 1128.3 (−58, все 3 seed лучше);
- `fuel_margin_violations`: 10.67 → 6.67 (−4);
- `hiss_zero_yield_count`: 66.0 → 45.3 (−20.7);
- `dry_fleet_pct`: 18.93 → 18.10%;
- `useful_mission_pct`: 67.77 → 69.20%;
- `tax_happiness_margin`: 7.67 → 34.00 (+26.3);
- `rotation_same_point_pct`: 8.83 → 2.63;
- `weak_heuristic_count`: 156.7 → 153.7 (−3).

Ухудшения:
- `intent_owner_churn_pct`: 30.73 → 34.63 (+3.9, все 3 seed);
- `idle_hold_no_reason_count`: 74.67 → 84.33 (+9.7);
- `handoff_to_hold_pct`: 10.60 → 12.13 (+1.53, все 3 seed);
- `preempt_to_hold_pct`: 11.53 → 12.93 (+1.4, все 3 seed);
- `write_off_count`: 69.3 → 78.0 (+8.7);
- `combat_ship_count`: 147.0 → 152.3 (+5.3, но 1/3 лучше).

## Вывод

- Эффект **недостаточно стабилен** для принятия: общий плюс +2.9% за 6 seed,
  но на новых seed всего +0.9%, половина seed отрицательная.
- Подтверждается, что `logistics.dry_streak_limit` — вредный target;
  его исключение необходимо.
- Подозрение на общий `fleet.roles.minelayer` (PB-GEN-DEF-004) у всех рас:
  отрицательные расы 3/4/5/8/9 могут быть побочным эффектом
  минзагов/ролей. Нужна следующая ablation: оставить только Fed-цели
  (`economy.tax_policy`, `fleet.doctrine`, `fleet.roles.escort`,
  `fleet.roles.scout`) без общего `fleet.roles.minelayer`.

## Следующий шаг

A/B 04: targets `economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.escort,fleet.roles.scout`
(исключён `fleet.roles.minelayer`) на seed 6001–6003; если лучше — проверить
на 6004–6006. По умолчанию `enforce` остаётся off.
