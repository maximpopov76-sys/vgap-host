# A/B 04: ablation без `fleet.roles.minelayer` (Fed-цели)

Дата: 2026-12-15. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off` (A/B 01, off);
- candidate: `playbook-enforce-nominelayer`,
  `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.escort,fleet.roles.scout`
  (исключён общий `fleet.roles.minelayer` из `PB-GEN-DEF-004`);
- отчёт: `/tmp/opencode/playbook-ab/panel-report-nominelayer.md`.

## Счёт по seed

| Seed | off MP | nominelayer MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5993 | 5755 | −238 |
| 6002 | 5552 | 5178 | −374 |
| 6003 | 6045 | 5585 | −460 |
| **Итого** | **17590** | **16518** | **−1072 (−6.1%)** |

Ошибок/issues у матчей нет; все 3 seed хуже.

## Пробы (mean по 3)

Улучшения/смешанно:
- `handoff_to_hold_pct`: 6.40 → 3.90% (−2.5 п.п., все 3 seed лучше);
- `preempt_to_hold_pct`: 7.50 → 5.13% (−2.37 п.п.);
- `role_mismatch_pct`: 77.10 → 75.57%;
- `write_off_count`: 102 → 80.7 (−21.3, но 2/3 seed хуже);
- `dp_breakpoint_waste`: 117.7 → 109.3;
- `first_wave_empty_cargo_count`: 1155.7 → 1074.7;
- `fuel_delivered_kt`: 27058 → 27426.

Ухудшения:
- `base_defence_100_count`: 8.67 → 5.00 (−3.67, все 3 seed хуже);
- `hiss_zero_yield_count`: 20 → 103.3 (+83.3);
- `tax_happiness_margin`: 27.33 → 11.33 (−16, все 3 seed хуже);
- `planet_factories_avg`: 24.17 → 21.93 (−2.23);
- `support_hull_idle_count`: 219.7 → 238.7 (+19);
- `tanker_wait_max`: 11.67 → 14.67 (+3, все 3 seed хуже);
- `intent_owner_churn_pct`: 31.67 → 33.63 (+1.97, все 3 seed хуже);
- `idle_hold_no_reason_count`: 74.0 → 84.7 (+10.7);
- `fuel_margin_violations`: 8.67 → 11.0 (+2.33);
- `weather`: `weak_heuristic_count` +6, `credit_concentration` +3.6.

## Вывод

1. Удаление общего `fleet.roles.minelayer` **ухудшило** результат сильнее,
   чем всё вместе в A/B 01: **−6.1% MP** на тех же seed.
2. Следовательно, общий target `fleet.roles.minelayer` (PB-GEN-DEF-004)
   — главный положительный вклад в A/B 02 (+848 MP), а Fed-цели
   (`tax_policy`/`doctrine`/`escort`/`scout`) без него, вероятно, вредны:
   `tax_happiness_margin` −16, `hiss_zero_yield_count` +83,
   `planet_factories_avg` −2.2.
3. A/B 03 (`enforce-nodry` на новых seed) был нестабилен именно из-за
   смеси полезного `minelayer` с вредными Fed-целями.

## Следующий шаг

A/B 05: только `VGAP_PLAYBOOK_TARGETS=fleet.roles.minelayer` на seed
`6001–6003`. Если он даёт устойчивый плюс — проверить на `6004–6006` и
рассматривать как первый кандидат в постоянный workflow (вместо всего
whitelist). Остальные target'ы (dry_streak, tax_policy/doctrine/escort/scout)
пока не включать.
