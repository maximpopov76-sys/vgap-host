# A/B 05: только `fleet.roles.minelayer`

Дата: 2026-12-15. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off` (A/B 01, off);
- candidate: `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=fleet.roles.minelayer`;
- отчёт: `/tmp/opencode/playbook-ab/panel-report-minelayer.md`.

## Счёт по seed

| Seed | off MP | minelayer MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5993 | 6244 | +251 |
| 6002 | 5552 | 5754 | +202 |
| 6003 | 6045 | 5388 | −657 |
| **Итого** | **17590** | **17386** | **−204 (−1.2%)** |

Ошибок/issues у матчей нет.

## Пробы (mean по 3)

Улучшения/смешанно:
- `first_wave_empty_cargo_count`: 1155.7 → 1080.7 (−75, все 3 seed лучше);
- `fuel_delivered_kt`: 27058 → 30552 (+3494, все 3 seed лучше);
- `hiss_zero_yield_count`: 20 → 8 (−12);
- `role_cooldown_hold_count`: 277.0 → 237.7 (−39.3);
- `role_mismatch_pct`: 77.10 → 75.57%;
- `tax_happiness_margin`: 27.33 → 43.33 (+16);
- `tanker_wait_max`: 11.67 → 10.67 (−1);
- `base_defence_100_count`: 8.67 → 6.67 (−2, но 1/3 лучше).

Ухудшения:
- `write_off_count`: 102 → 137.3 (+35.3);
- `weak_heuristic_count`: 141.3 → 158.3 (+17, все 3 seed хуже);
- `fuel_margin_violations`: 8.67 → 12.0 (+3.33, все 3 seed хуже);
- `handoff_to_hold_pct`: 6.40 → 12.47% (+6.07 п.п.);
- `preempt_to_hold_pct`: 7.50 → 11.60% (+4.1 п.п.);
- `dry_fleet_pct`: 19.20 → 21.53% (+2.33 п.п.);
- `planet_factories_avg`: 24.17 → 23.10 (−1.07, все 3 seed хуже);
- `rotation_same_point_pct`: 1.13 → 4.27% (+3.13 п.п.);
- `idle_hold_no_reason_count`: 74.0 → 83.0 (+9).

## Сводка A/B 01–05 (Δ MP)

| Вариант target'ов | Seeds | Δ MP |
|---|---|---:|
| enforce-all (A/B 01) | 6001–6003 | −690 |
| Fed+minelayer без dry (A/B 02) | 6001–6003 | **+848** |
| Fed+minelayer без dry (A/B 03) | 6004–6006 | +154 |
| Fed-only без minelayer/dry (A/B 04) | 6001–6003 | −1072 |
| minelayer-only (A/B 05) | 6001–6003 | −204 |

## Вывод

- `fleet.roles.minelayer` сам по себе не даёт устойчивого плюса (−1.2%),
  хотя улучшает часть топливных/первоволновых проб.
- Эффекты разных наборов **не аддитивны и сильно зависят от seed**
  (один seed 6003 даёт −657 при minelayer-only, но лишь −103 при
  Fed+minelayer). Это может быть как взаимодействие правил, так и высокая
  дисперсия self-play.
- Надёжного кандидата для включения по умолчанию нет. Enforce остаётся
  experimental/off; `PLAYBOOK-ENFORCE-PLAN.md` и `PLAYBOOK-CODE-AUDIT.md`
  фиксируют, что для решения нужны больше seed / повторные серии и
  object-aware targets.

## Следующий шаг

1. Не принимать ни один набор в постоянный workflow.
2. Для проверки гипотезы «Fed+minelayer без dry» (единственный вариант с
   плюсом на 6 seed: +1002) — расширить выборку до 9–12 seed, и/или
   снизить дисперсию: фиксировать стартовые позиции/сравнивать пробы.
3. Параллельно закрыть object-aware targets (`PB-GEN-LOG-001/002`,
   `PB-GEN-DEF-001/002`) и поля настроек для остальных правил, чтобы
   играть не только 5 target'ами, а проверять реальные правила.
