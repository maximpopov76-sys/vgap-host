# A/B 09: валидация tax-кандидата на новых seed 6004–6006

Дата: 2026-12-16. Панель PHost, `seeds 6004-6006`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- `off`: `playbook-r5c-off` (off, `bot_version 0db129ea…`);
- `tax`: `playbook-r5c-tax` — тот же код, `VGAP_PLAYBOOK_MODE=enforce`,
  `VGAP_PLAYBOOK_TARGETS=economy.colonist_tax_target,economy.native_tax_target`;
- результаты: `/tmp/opencode/r5c/off/panel.json`,
  `/tmp/opencode/r5c/tax/panel.json`;
- архивы: `/tmp/opencode/r5c/matches-{off,tax}/`;
- тот же фикс семантики, что в A/B 08 (`4280780`).

Ошибок/issues у всех 6 матчей нет.

## Счёт по seed

| Seed | off MP | tax MP | Δ tax |
|---:|---:|---:|---:|
| 6004 | 5855 | 6004 | +149 |
| 6005 | 5596 | 5166 | −430 |
| 6006 | 5480 | 6179 | +699 |
| **Итого 6004–6006** | **16931** | **17349** | **+418 (+2.5%)** |

## 6 seed вместе (A/B 08 + A/B 09)

| Seed | off MP | tax MP | Δ tax |
|---:|---:|---:|---:|
| 6001 | 5483 | 5666 | +183 |
| 6002 | 5705 | 5892 | +187 |
| 6003 | 5021 | 5488 | +467 |
| 6004 | 5855 | 6004 | +149 |
| 6005 | 5596 | 5166 | −430 |
| 6006 | 5480 | 6179 | +699 |
| **Итого 6 seed** | **33140** | **34395** | **+1255 (+3.8%)** |

5 seed лучше, 1 хуже; медиана Δ +186 MP; среднее +209 MP/seed.
По блокам: 6001–6003 +837 (+5.2%), 6004–6006 +418 (+2.5%); оба блока
положительные.

## Пробы на 6004–6006 (mean)

Улучшения:
- `max_dry_streak`: 33.33 → 17.00 (−16.3);
- `handoff_to_hold_pct`: 9.87 → 5.50% (−4.37 п.п.);
- `preempt_to_hold_pct`: 9.93 → 5.80% (−4.13 п.п.);
- `first_wave_empty_cargo_count`: 1268.3 → 1133.3 (−135);
- `write_off_count`: 87.3 → 82.7;
- `fuel_delivered_kt`: 28106 → 29107 (+1001);
- `fuel_margin_violations`: 9.67 → 8.67;
- `tax_happiness_margin`: 39.0 → 46.7;
- `combat_ship_count`: 144.3 → 149.7;
- `useful_mission_pct`: 68.07 → 65.73% (хуже −2.33 п.п.);
- `planet_factories_avg`: 27.13 → 24.50 (хуже −2.63);
- `hiss_zero_yield_count`: 9.33 → 16.67 (хуже +7.33).

Хуже: `useful_mission_pct` −2.3 п.п., `planet_factories_avg` −2.6,
`hiss_zero_yield_count` +7.3; остальное в пределах смешанного/положительного.

## Вывод

1. **tax-кандидат подтверждается на новых seed:** +418 MP (+2.5%) на
   6004–6006, 2/3 seed лучше; вместе с A/B 08 — **+1255 MP (+3.8%) на 6 seed,
   5/6 лучше**, оба блока положительные.
2. Пробы в основном согласуются с улучшением (dry streak, handoff/preempt,
   first_wave_empty_cargo, fuel delivered, write_off), хотя есть локальные
   минусы (`useful_mission`, `planet_factories`, `hiss_zero_yield`) и один
   просевший seed 6005 (−430).
3. Решение: оставить `enforce` experimental/off (как и другие A/B 01–07),
   зафиксировать **tax-only** (`economy.colonist_tax_target`,
   `economy.native_tax_target`) как единственный кандидат, подтверждённый на
   двух блоках seed; для постоянного workflow нужно отдельное решение
   пользователя/расширение выборки (например, ещё 3–6 seed).
4. `mine_target=50` в v0 не включать; для v1 проверять cap 100 отдельно.

## Следующий шаг

- Решение пользователя: принять tax-only кандидат в workflow (точечный
  whitelist) или расширить выборку seed ещё на 3–6 и повторить.
- R6: интеграция v1 (draft с mine_target=100) — после отдельного A/B по v1.
