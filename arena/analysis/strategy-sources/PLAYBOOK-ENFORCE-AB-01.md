# A/B 01: StrategyPlaybook enforce (все whitelist-targets) vs off

Дата: 2026-12-15. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-off` — код `a03f8f5…`, `VGAP_PLAYBOOK_MODE` не задан (off);
- candidate: `playbook-enforce` — тот же код, `VGAP_PLAYBOOK_MODE=enforce`;
- сравнение: `run_panel` не разрешает одинаковый `bot_version` для A/B по
  env-режиму, поэтому для отчёта в копии candidate `bot_version` добавлен
  суффикс `+playbook-enforce-env`; расчёт дельт — штатный `compare_panels`;
- результаты прогонов: `/tmp/opencode/playbook-ab/{off,enforce}`,
  отчёт: `/tmp/opencode/playbook-ab/panel-report.md`.

## Счёт по seed

| Seed | off MP | enforce MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5993 | 5793 | -200 |
| 6002 | 5552 | 5348 | -204 |
| 6003 | 6045 | 5759 | -286 |
| **Итого** | **17590** | **16900** | **-690 (-3.9%)** |

Ошибок/предупреждений/issues у матчей нет; все 3 матча завершены на 50 ходов.

## Что изменилось в пробах (mean по 3 seed)

Улучшения/смешанно:
- `dry_fleet_pct`: 19.20 → 17.57% (−1.63 п.п., 2/3 seed лучше);
- `fuel_delivered_kt`: 27058 → 29340 (+2282 kt);
- `useful_mission_pct`: 64.53 → 68.90% (+4.37 п.п.);
- `credit_concentration`: 87.4 → 82.2% (−5.2 п.п.);
- `preempt_to_hold_pct`: 7.50 → 5.93% (−1.57 п.п.).

Регрессии/ухудшения:
- `write_off_count`: 102 → 210 (+108, все 3 seed хуже);
- `support_hull_idle_count`: 219.7 → 295.7 (+76, все 3 seed хуже);
- `first_wave_empty_cargo_count`: 1155.7 → 1281.7 (+126);
- `rotation_same_point_pct`: 1.13 → 7.47% (+6.33 п.п.);
- `intent_owner_churn_pct`: 31.67 → 40.43% (+8.77 п.п.);
- `idle_hold_no_reason_count`: 74.0 → 90.7 (+16.7);
- `base_defence_100_count`: 8.67 → 6.67 (−2);
- `tanker_wait_max`: 11.67 → 14.00 (+2.33);
- `handoff_to_hold_pct`, `hold_with_fuel_unjustified_pct` также чуть хуже.

## Вывод

**Enforce v0 со всем whitelist отклонён как кандидат**: MP −3.9% на 3 seed,
плюс явные регрессии по write-off/простоям/ротациям. В текущем виде
`enforce` остаётся opt-in и не включается по умолчанию.

Наиболее вероятный источник регрессий — глобальный target
`logistics.dry_streak_limit` (`PB-GEN-LOG-003`: `fuel_wait_limit 5→3`,
срабатывает у всех рас). Также менялись `economy.tax_policy` и
`fleet.roles.*`/`doctrine` у Федерации.

## Следующий шаг

Добавлена возможность экспериментального фильтра целей:
`VGAP_PLAYBOOK_TARGETS=target1,target2,...` (`fleet.roles.*` матчит роли).
Запускается A/B 02: тот же `enforce`, но **без** `logistics.dry_streak_limit`
(`VGAP_PLAYBOOK_TARGETS=economy.tax_policy,economy.credit_reserve,fleet.doctrine,fleet.roles.*`).
Цель — атрибуция эффекта по target'ам; итоговый кандидат должен улучшать
MP/пробы, а не просто менять поведение.
