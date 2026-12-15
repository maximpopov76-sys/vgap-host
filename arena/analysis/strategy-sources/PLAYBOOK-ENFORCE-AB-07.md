# A/B 07: enforce на новых потребителях (object/R4/R?) vs off

Дата: 2026-12-16. Панель PHost, `seeds 6001-6003`, 50 ходов, 11 рас,
self-play, `--no-reports`. JEV не использовался.

## Конфигурация

- baseline: `playbook-r5-off` (off, `bot_version a130f41fe777…`);
- candidate: `playbook-r5-enforce` — тот же код,
  `VGAP_PLAYBOOK_MODE=enforce`, bundle `playbooks-v0.json`,
  `VGAP_PLAYBOOK_TARGETS=defense.dp_mode,economy.factory_target,economy.mine_target,economy.happy_target,economy.colonist_tax_target,economy.native_tax_target,fleet.preferred_warship,logistics.fuel_margin_pct,logistics.round_trip_when_no_refuel`
  (включаются только новые потребители object/R4/R?; старые targets
  выключены фильтром — в логах `target is disabled by the experiment target filter`);
- результаты: `/tmp/opencode/r5-panel/off/panel.json`,
  `/tmp/opencode/r5-panel/enforce/panel.json`;
- архивы: `/tmp/opencode/r5-panel/matches-off/`, `/tmp/opencode/r5-panel/matches-enforce/`;
- логи: `/tmp/opencode/r5-panel/*.log`.

Ошибок/issues у матчей нет, все 6 матчей завершены на 50 ходов,
`replay_ok = 3/3` в каждой панели. `races` в `panel.json` пустое — разбор по
расам сделан из `match.json → scores.races`.

## Счёт по seed

| Seed | off MP | enforce MP | Δ MP | Δ % |
| ---: | ---: | ---: | ---: | ---: |
| 6001 | 5129 | 3596 | −1533 | −29.9% |
| 6002 | 5812 | 3531 | −2281 | −39.2% |
| 6003 | 5414 | 3376 | −2038 | −37.6% |
| **Итого** | **16355** | **10503** | **−5852** | **−35.8%** |

Регрессия устойчива: все 3 seed хуже, разброс −1533…−2281 MP.
`mp_per_race`: 495.61 → 318.27.

### Разбор по расам (score за turn 50 из `match.json`)

| Раса | off (6001/6002/6003) | enforce (6001/6002/6003) | Σ Δ |
| ---: | --- | --- | ---: |
| 1 Feds | 615 / 656 / 507 | 356 / 396 / 315 | −711 |
| 2 Lizards | 566 / 449 / 454 | 382 / 377 / 253 | −457 |
| 3 Bird Men | 342 / 286 / 361 | 343 / 273 / 239 | −174 |
| 4 Fascists | 334 / 252 / 321 | 348 / 434 / 253 | +128 |
| 5 Privateers | 324 / 421 / 478 | 303 / 260 / 421 | −239 |
| 6 Cyborg | 790 / 1177 / 1068 | 354 / 315 / 397 | **−1969** |
| 7 Crystal People | 326 / 477 / 249 | 201 / 324 / 192 | −335 |
| 8 Evil Empire | 422 / 393 / 432 | 373 / 233 / 233 | −408 |
| 9 Robots | 545 / 783 / 856 | 524 / 274 / 624 | −762 |
| 10 | 362 / 498 / 280 | 201 / 392 / 233 | −314 |
| 11 | 503 / 420 / 408 | 211 / 253 / 216 | −651 |

Хуже всех раса 6 (Cyborg: 48→23 планеты на 6001, 0 боевых кораблей),
затем раса 9 (Robots) и 11. Это согласуется с гипотезой о налоговом
голоде: у рас с аборигенами/большим населением enforced-налоги отбирают
главный источник кредитов.

## Пробы (mean по 3 seed)

Улучшения (в основном артефакты почти остановленного флота — см. ниже):

- `handoff_to_hold_pct`: 10.17 → 0.93% (−9.23 п.п.);
- `preempt_to_hold_pct`: 9.37 → 1.40% (−7.97 п.п.);
- `rotation_same_point_pct`: 10.10 → 0.00%;
- `role_cooldown_hold_count`: 253.3 → 64.3 (−189);
- `idle_hold_no_reason_count`: 84.0 → 42.7 (−41.3);
- `weak_heuristic_count`: 142.7 → 51.7 (−91);
- `support_hull_idle_count`: 271.3 → 6.0 (−265.3);
- `hiss_zero_yield_count`: 21.3 → 0;
- `base_defence_100_count`: 7.67 → 0.33;
- `fuel_margin_violations`: 9.67 → 2.67;
- `zero_speed_with_fuel_pct`: 41.27 → 35.37%;
- `credit_concentration`: 86.27 → 51.03 (−35.2, но на фоне 10-кратного
  падения самих кредитов);
- `tax_happiness_margin`: 25.67 → 70.00 (счастье высокое ровно потому,
  что налоги обнулены);
- `dp_breakpoint_waste`: 104.33 → 99.33.

Ухудшения:

- `dry_fleet_pct`: 19.87 → 36.30% (+16.43 п.п.);
- `max_dry_streak`: 21.67 → 42.67 (+21 ход);
- `deep_parked_count`: 15.33 → 20.67; `max_park_streak`: 37.67 → 42.00;
- `fuel_delivered_kt`: 28991 → 14962 (−14029, −48%);
- `tanker_wait_max`: 13.33 → 15.33; `tanker_idle_overlap_pct`: 61.53 → 82.53%;
- `write_off_count`: 114.0 → 838.7 (**+725**, хуже на всех 3 seed:
  224/100/18 → 830/752/934);
- `combat_ship_count`: 137.0 → 10.33 (−126.7);
- `useful_mission_pct`: 67.0 → 45.47% (−21.5 п.п.);
- `first_wave_empty_cargo_count`: 1125 → 1959 (+834);
- `intent_owner_churn_pct`: 31.77 → 61.20% (+29.43);
- `role_mismatch_pct`: 77.37 → 78.77%;
- `planet_factories_avg`: 25.03 → 20.13 (−4.9);
- `terraform_climate_avg`: 23.93 → 23.33 (−0.6).

Ряд «улучшений» (`support_hull_idle_count`, `role_cooldown_hold_count`,
`handoff_to_hold_pct`, `credit_concentration`) получены не от лучшего
планирования, а потому что кораблей стало в 3 раза меньше — это
статистический артефакт, а не выигрыш.

## `bots.tools.bot_metrics`, turn 50 (сумма по 3 seed)

| Метрика | off | enforce | Δ |
| ---: | ---: | ---: | ---: |
| planets | 638 | 565 | −11.4% |
| bases | 40 | 34 | −15.0% |
| ships | 1103 | 424 | **−61.6%** |
| warships | 355 | 30 | **−91.5%** |
| freighters | 692 | 393 | −43.2% |
| factories | 15894 | 11372 | −28.5% |
| mines | 16174 | 4206 | **−74.0%** |
| mined | 338009 | 202579 | −40.1% |
| supplies | 208315 | 462753 | **+122.1%** |
| credits | 568729 | 56440 | **−90.1%** |
| htech | 330 | 330 | 0 |
| score (t50 snapshot) | 15982 | 10433 | −34.7% |

Ключевая развилка: **кредиты рухнули в 10 раз, а supplies выросли вдвое** —
ресурсы есть, но нечем платить за постройки и корабли. Дивергенция видна
уже к turn 20 (6001: off credits 4430 / enforce 2267) и нарастает к turn 50
(241524 / 21849).

## Разбор причины: что сработало в decision-логах

В `decisions/mp/turnNNN/in/.../raceN.jsonl` у candidate есть записи
`playbook-enforce` с полем `inputs`. Сводка по 550 раса-ходам (3 seed × 50 × 11):

- глобальные targets применялись: `economy.factory_target` (444),
  `economy.mine_target` (444), `economy.colonist_tax_target` (475),
  `economy.native_tax_target` (486), `economy.happy_target` (20);
- object-цель `defense.dp_mode` — 6536 применений (`minimum` почти везде,
  `max` — оверрайд на нескольких планетах);
- ship-цели `logistics.fuel_margin_pct` / `round_trip_when_no_refuel`:
  применены на ~75 корабельных слотах (34× `20/false`, 41× `0/true`),
  но на большинстве ходов пропускались с `task does not move this turn`;
- `fleet.preferred_warship` **не применялся ни разу** — bundle v0 не
  эмитирует это имя, поэтому падение warship-флота не может быть
  объяснено «не тем кораблем»;
- старые targets (`defense.base_fighter_target`, `fleet.doctrine`,
  `fleet.roles.*`, `logistics.dry_streak_limit`, `economy.build_priority`,
  `expansion.terraform_target_climate`, ...) в payload помечены
  `target is disabled by the experiment target filter`.

Пример payload (turn 1, race 1):
`applied = {factory_target: None, mine_target: 50, happy_target: 62,
native_tax_target: 6}`, `applied_object = {planet:17: dp_mode=max}`.
Правила-эмиттеры: `PB-GEN-ECO-001` (factory/mine), `PB-GEN-ECO-003`
(colonist tax 0), `PB-GEN-ECO-004` (native tax 6), `PB-GEN-DEF-002`
(dp_mode minimum), `PB-GEN-LOG-001/002` (ship fuel targets).

### Primary cause — глобализация планетарного правила налогов

`PB-GEN-ECO-003` в bundle v0 имеет `"scope": "planet"` и условие
`planet_population < 1000000 and not planet_has_natives` — то есть
«не облагать налогом мелкую колонию». В enforce `economy.colonist_tax_target`
— **скаляр** в `EconomySettings`, и `_target_cap()` обрезает налог **на всех
планетах империи**, включая большие колонии с населением > 1 млн, где
налог — единственный заметный доход. На turn 50:

- off, race 1: colonist tax = 0 на 173 планетах, но 4/5/6/7/8/9/10/28 на
  остальных 35 (mean 1.50);
- enforce, race 1: colonist tax = 0 на **всех 192** планетах (mean 0.00);
- off race 6 native tax до 4, enforce race 6 — 0 на всех 23 планетах.

Итог — кредитовый голод: 568729 → 56440 кредитов, флот 1103 → 424,
warships 355 → 30, planets 638 → 565. Это и есть −35.8% MP.

### Secondary cause — семантика `economy.mine_target=50`

`PB-GEN-ECO-001` озаглавлено «Фабрики до максимума, шахты 50–100, на бедных
10–20», но enforce-конвертер пишет `EconomySettings.mine_target = 50`, а
`_requested_structures()` делает `mine_cap = min(mine_cap, 50)` —
**жёсткий потолок 50 шахт на планету без нижней границы и без диапазона
50–100**. Верхняя граница из источника (`до 100`) потеряна. На turn 50:

- off: 16174 шахты,	max на планете 1440 (11 развитых планет >50);
- enforce: 4206 шахт, max 155, ни одной планеты ровно 50 — шахты выше
  потолка не сносятся, но рост остановлен.

Вклад в регрессию меньше, чем у налогов (шахты в среднем и так ниже 50/планету),
но для развитых ядер это −3…−10 раз по добыче: mined 338009 → 202579.

### Прочее

- `economy.factory_target = "max"` → `None` — no-op, совпадает с default;
- `economy.happy_target = 62` против default 60 — минимальный сдвиг margins
  только для политики `max`, сам по себе MP не объясняет;
- `defense.dp_mode = minimum` на ~17 планетах каждой расы: `base_defence_100_count`
  7.67 → 0.33, `dp_breakpoint_waste` −5. В self-play без врага эффект на MP
  близок к нулю (но бюджет DP уходит не в защиту);
- ship-цели коррелируют с ухудшением логистики (`dry_fleet_pct` +16.4 п.п.,
  `write_off_count` +725, `fuel_delivered_kt` −48%), однако на фоне
  трёхкратного сокращения флота выделить их вклад без отдельного A/B нельзя.

## Гипотезы для ablation (без запуска новых матчей)

1. **`economy.colonist_tax_target` — основной виновник.** Ожидаемый ablation
   (только этот target выключить) должен вернуть большую часть MP: речь идёт
   о 10-кратной разнице в кредитах и 91.5% потере warships.
2. **`economy.mine_target` — второй кандидат.** Требует исправления
   семантики: либо range 50–100 (с нижней и верхней границей), либо target
   «до 100 шахт на развитую планету» вместо хардкопа 50; перед повторным A/B починить
   `_requested_structures` и добавить тест на диапазон.
3. **`economy.native_tax_target`** сам по себе, вероятно, не критичен
   (cap 6 выше реальных 0–5 в этих сидах), но в связке с колонистским 0
   добивает доход рас с аборигенами.
4. **`logistics.fuel_margin_pct` / `round_trip_when_no_refuel`** — требуют
   отдельного A/B на тонком флоте; сейчас эффект замурован в общем
   коллапсе флота.
5. **`fleet.preferred_warship`** — в v0 не эмитируется; включать в
   конфигурацию бессмысленно до появления правила-эмиттера.

## Вердикт

**Enforce-набор не принят.** `VGAP_PLAYBOOK_MODE=enforce` остаётся
экспериментальным, по умолчанию `off`. Набор targets из R5/R? даёт
стабильную регрессию −35.8% (−5852 MP на 3 seed), все seed хуже,
основной механизм — налоговый голод из-за глобализации планетарного
правила `PB-GEN-ECO-003`, усугубленный хардкопом шахт в 50.

Что делать до следующей попытки:

1. Исправить семантику `economy.colonist_tax_target` / `native_tax_target`:
   цели должны быть per-planet или хотя бы не обнулять налог на колониях
   > 1 млн. В противном случае rule `scope:"planet"` нельзя маппить в
   глобальный scalar.
2. Исправить `economy.mine_target`: поддержать диапазон `50–100` (lower/upper)
   или явно переименовать в `mine_cap` и написать в документации, что это
   потолок, а не цель.
3. Провести ablation по одному target за раз (colonist tax → mine →
   ship logistics), каждый раз 3 seed, `--no-reports`, тот же `bot_version`.
4. Не включать ни один из targets A/B 01–07 в постоянный workflow без
   подтверждения на новых seed.
