# A/B 08: контроль после фикса tax/mine (R5b)

Дата: 2026-12-16. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- `off`: `playbook-r5b-off` (off, `bot_version 0db129ea…`);
- `tax`: `playbook-r5b-tax` — тот же код, `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.colonist_tax_target,economy.native_tax_target`;
- `mine`: `playbook-r5b-mine` — тот же код, `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.mine_target`;
- результаты: `/tmp/opencode/r5b/{off,tax,mine}/panel.json`,
  архивы `/tmp/opencode/r5b/matches-{off,tax,mine}/`;
- код: `4280780` (фикс семантики после A/B 07: colonist_tax_target не обнуляет
  колонии ≥1M; mine_target — потолок, в v1 draft 100).

Ошибок/issues у всех 9 матчей нет.

## Счёт по seed

| Seed | off MP | tax MP | Δ tax | mine MP | Δ mine |
|---:|---:|---:|---:|---:|---:|
| 6001 | 5483 | 5666 | +183 | 5218 | −265 |
| 6002 | 5705 | 5892 | +187 | 5590 | −115 |
| 6003 | 5021 | 5488 | +467 | 4981 | −40 |
| **Итого** | **16209** | **17046** | **+837 (+5.2%)** | **15789** | **−420 (−2.6%)** |

- **tax (colonist+нативные цели после фикса):** все 3 seed лучше; +837 MP
  (+5.2%). Улучшения проб: `dry_fleet_pct` 23.3→18.1% (−5.2 п.п.),
  `tax_happiness_margin` 21.3→41.3, `max_dry_streak` 34.3→19.0,
  `write_off_count` 100→82, `support_hull_idle` 254.7→233,
  `useful_mission_pct` 66.4→68.4%, `combat_ship_count` 143.7→161.0.
  Смешанно/хуже: `weak_heuristic` +17.7, `intent_owner_churn` +3.5 п.п.,
  `fuel_delivered_kt` −1537, `first_wave_empty_cargo` +34.7,
  `hiss_zero_yield` 44→29 (лучше).
- **mine (жёсткий cap 50 на v0):** все 3 seed хуже; −420 MP (−2.6%).
  `write_off_count` 100→494.7, `combat_ship_count` 143.7→110.3,
  `fuel_delivered_kt` −6704, `useful_mission_pct` −3.7 п.п.,
  `deep_parked_count` 11.7→20.0. Cap 50 на v0 остаётся вредным; в v1 draft
  верхняя граница поднята до 100, но v0-правило не менялось.

## Вывод

1. **Фикс tax-семантики сработал:** исчезла катастрофа A/B 07 (−35.8%);
   только tax-цели дают **+837 MP (+5.2%)** на тех же 3 seed, все seed лучше,
   и улучшают топливную/хозяйственную картину.
2. **mine_target=50 в v0 всё ещё вреден** (−2.6%, все seed хуже) — в
   постоянный workflow не включать; для v1 проверять уже с cap 100.
3. `enforce` остаётся experimental/off: 3 seed — мало (A/B 01–06 уже
   показывали разброс по seed). Кандидат `tax` (colonist+native) требует
   проверки на новых seed 6004–6006 перед принятием.

## Следующий шаг

- Валидация `tax` на новых seed 6004–6006 (off vs tax, `--no-reports`).
- При подтверждении — рассмотреть точечный whitelist `economy.colonist_tax_target`
  + `economy.native_tax_target`, не включая mine_target=50 и не blanket-enforce.
