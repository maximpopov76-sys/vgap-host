# Candidate v6: панель `baseline → candidate-v6`

- **Дата:** 2026-12-15 (панель 12:59:01–13:06:44, ~7 мин 43 с; матчи 135.8/135.9/149.4 с + digest)
- **Команда:**
  `VGAP_INTENT_MODE=enforce PYTHONPATH=. .venv/bin/python -m bots.arena.run_panel --seeds 6001,6002,6003 --turns 50 --label candidate-v6 --out arena/analysis/panels/candidate-v6 --baseline arena/analysis/panels/baseline`
- **Baseline:** `4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`
- **Candidate-v6:** `ad7424e59abc26751738712f10b5565a30e18f2589283dc7e6984741c441df32` (новый, отличается от baseline и v1–v5)
- **Режим:** self-play, 11 рас, 50 ходов, стандартный shiplist; `VGAP_INTENT_MODE=enforce`.
  `intent_mode` в `panel.json` не пишется; enforce подтверждён наличием `task`-полей в decisions
  (28–30 тыс. записей на матч, в baseline 0) и новыми полями `pair_role`/`pair_strikes`/`pending_split`/`waypoint`/`mission`/`pair_grace`/`last_pair_event`.
- `skipped` нет, `errors` нет, `warnings` 0, `replay_ok 3/3` (VPA replay не запускался).

## Host-логи (сырые `host-turn*.log`, 3 матча)

| Метрика | s6001 | s6002 | s6003 | Σ |
|---|---:|---:|---:|---:|
| Red Alert | 0 | 0 | 0 | **0** |
| Turn ignored | 0 | 0 | 0 | **0** |
| materialized (planet/ship) | 0 | 0 | 0 | **0** |
| vanished | 0 | 0 | 0 | **0** |
| Yellow Alert | 0 | 0 | 0 | **0** |

Кейсы v3 (s6001 T25 ship39/planet340, s6002 T40 ship184/planet184, s6003 T39 ship129/planet90)
не воспроизводятся; `task_id_reuse_violations=0`, `blocked_without_deadline_count=0`.

## Счёт MP

| Seed | baseline | candidate-v6 | Δ |
|---:|---:|---:|---:|
| 6001 | 5674 | 6039 | +365 |
| 6002 | 5539 | 5146 | −393 |
| 6003 | 5302 | 5270 | −32 |
| **Σ** | **16515** | **16455** | **−60 (−0.36 %)** |

`mp/раса`: 500.45 → 498.64. Дельта в пределах порога ≥ −1 %, но n=3 (SE дельты высокий);
по seed разброс большой.

### Декомпозиция (turn 50, сумма 3 seed)

| Метрика | baseline | v6 | Δ |
|---|---:|---:|---:|
| planets | 688 | 631 | −8.3 % |
| combat_ships / warships | 367 / 299 | 473 / 396 | **+28.9 % / +32.4 %** |
| freighters | 858 | 674 | −21.4 % |
| bases | 42 | 39 | −7.1 % |
| factories | 13735 | 13516 | −1.6 % |
| mines | 14923 | 14958 | +0.2 % |
| supplies | 261883 | 210702 | −19.5 % |
| credits | 434175 | 431927 | −0.5 % |
| mined | 307085 | 274409 | −10.6 % |

Счёт остался примерно тем же при смене состава флота: больше боевых корпусов (+97),
меньше планет (−57) и грузовиков (−184).

По расам (mean Δ score, base SD по 3 seed): R1 +21, R2 −101, R3 +2, R4 +5, R5 +143,
**R6 −297 (base SD 140)**, R7 −12, R8 +105, R9 +5, R10 +28, R11 +82.
Раса 6 — единственная, кто потерял заметно больше шума; остальные в пределах/лучше.

## Пробы (mean 3 seed, текущий `pattern_probes.py` на архивах)

| Проба | baseline | v6 | Δ |
|---|---:|---:|---:|
| dry_fleet_pct | 24.20 | **17.57** | −27.4 % |
| max_dry_streak | 40.33 | **24.67** | −38.8 % |
| deep_parked_count | 53.00 | **13.33** | **−74.8 %** |
| max_park_streak | 41.33 | 39.33 | −4.8 % |
| zero_speed_with_fuel_pct | 40.60 | 41.27 | +1.7 % (хуже) |
| tanker_wait_max | 13.00 | 11.33 | −12.8 % |
| fuel_delivered_kt | 11080.7 | **26503.7** | **+139.2 %** |
| write_off_count | 1881.3 | **98.7** | **−94.8 %** |
| handoff_to_hold_pct | 3.10 | 10.77 | **+7.67 п.п. (хуже)** |
| useful_mission_pct | 59.83 | **70.40** | +17.7 % |
| combat_ship_count | 117.00 | **150.67** | +28.8 % |
| role_mismatch_pct | 81.83 | 76.83 | −6.1 % |
| tanker_idle_overlap_pct | 47.30 (fallback) | 54.60 | несравнимо |
| intent_owner_churn_pct | 40.10 (fallback) | 26.57 | >25 порога |
| rotation_same_point_pct | 2.67 | 0.00 | лучше |
| task_id_reuse_violations | 0 | **0** | OK |
| tanker_pair_split_count | 0 (fallback/trn) | **0.33** (1/0/0) | **не 0** |
| blocked_without_deadline_count | None | **0** | OK |
| fuel_budget_short_pct | — | 2.97 | report-only |
| preempt_to_hold_pct | 2.83 (fallback) | 1.60 | лучше |
| hold_with_fuel_unjustified_pct | 3.33 (fallback) | 3.87 | ~ |
| hiss_zero_yield_count | 57.33 | 8.33 | −85 % |
| role_cooldown_hold_count | 383.3 | 249.7 | −35 % |
| first_wave_empty_cargo_count | 1180 | 1167 | −1.1 % |
| support_hull_idle_count | 320.3 | 262.7 | −18 % |
| weak_heuristic_count | 117.7 | 144.3 | +23 % |
| base_defence_100_count | 5.67 | 6.67 | +1 |
| idle_hold_no_reason_count | 74.0 | 76.3 | +2.3 |

### Пары (детали `tanker_pair_split_count`)

| Seed | pairs | delivered | cancelled | pending_split | split |
|---|---:|---:|---:|---:|---|
| 6001 | 455 | 323 | 2 | 58 | 1 (P281-492, one side only) |
| 6002 | 448 | 316 | 2 | 65 | 0 |
| 6003 | 445 | 292 | 1 | 73 | 0 |
| **Σ** | **1348** | **931 (69 %)** | 5 | 196 | **1** |

Для сравнения v5: пар 568, доставлено 382 (67 %). Plan B разблокировал топливную
логистику: пар и доставок стало в 2.4–2.6 раза больше, доля доставок не упала.
`pair_cancelled` телеметрия работает; pending_split — пары в grace, не разрывы.

## Приёмка §7.4

| Критерий | Результат |
|---|---|
| 5a `task_id_reuse_violations=0` | ✅ 0 |
| 5b `tanker_pair_split_count=0` | ❌ 1 (s6001 P281-492, одна сторона; остальные 0) |
| 5c `blocked_without_deadline=0` | ✅ 0 |
| 6 ≥4 из 7 целевых проб лучше ≥50 % | ❌ 1/7 (`deep_parked_count` −75 %; `max_dry_streak` −39 %, `dry` −27 %, остальные меньше/хуже) |
| 7a `intent_owner_churn_pct ≤ 25` | ❌ 26.57 (близко; baseline fallback 40.1) |
| 7b `tanker_idle_overlap_pct ≤ 5` | ❌ 54.6 (definition/fallback несравнимы; порог не откалиброван) |
| 8a score delta ≥ −1 % | ✅ −0.36 % |
| 8b ни одна раса не потеряла >5 сверх шума | ❌ R6 −297 при base SD 140; R2 −101 при SD 101 |
| 9 нет переноса проблемы | ⚠️ `handoff_to_hold` +7.67 п.п., `zero_speed_with_fuel` +0.7 п.п.; при этом `dry/parked/fuel_delivered` резко лучше |
| Host warnings/errors 0 | ✅ 0/0 по сырым логам |

**Вердикт: формально по строгим §7.4 — не принято; по существу — крупный рабочий прорыв,
рекомендуется «принято с оговорками» / кандидат на доработку хвостов перед фиксацией.**

Что реально изменилось (Plan B, T3 core): one-way танкеры и waiver резерва 1000 kt,
ledger в enforce почти не вмешивается (I3/I6 event-only, mutation/downgrade accept).
Это подтверждает диагноз v5: проблема была в топливном «утёсе» и планировщике, а не в
самом ledger.

## Остатки и рекомендации к v7

1. **Pair split 1 (P281-492, s6001):** одна сторона без танкера — разобрать конкретный
   случай; либо починить T3/ledger, либо (если это ожидаемая отмена/доставка) уточнить пробу.
2. **Churn 26.57 vs 25:** чуть выше порога; продолжить continuity/owner-priority или
   откалибровать порог на новой метрике (baseline fallback не сравним).
3. **`tanker_idle_overlap_pct`:** новая метрика даёт 54.6 при пороге 5 — порог из старой
   proxy-метрики; пересмотреть определение/порог (метрика сейчас считает ярлык/ожидание).
4. **`handoff_to_hold` 3.1→10.77 и `zero_speed_with_fuel` +0.7:** проверить, не связано ли
   с ростом пар/ожиданий и не требует ли точечного фикса handoff/deadline; не откатывать Plan B.
5. **R6 −297:** проверить, почему одна раса просела (состав флота/планеты/гейт); не шум
   по 3 seed.
6. **`economy.py`:** шахты на топливных колониях и `fleet_fuel_scarce` (считать только
   сухие боевые?) — кандидаты следующего инкремента; сначала желательно зафиксировать v6
   как рабочий baseline (обновить golden, baseline-панель новой версии, документацию).
7. **Инструменты:** `intent_mode` не пишется в `panel.json`/`match.json`; добавить при
   подготовке к GitHub/следующем инкременте.

## Артефакты

- Панель: `arena/analysis/panels/candidate-v6/` (matches, panel.json, panel-report.*, summary.json)
- Baseline: `arena/analysis/panels/baseline/`
- Предыдущие отчёты: `CANDIDATE-REPORT.md`, `-v2`…`-v5`
