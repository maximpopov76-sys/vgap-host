# T8-v2: повторная приёмка кандидатной панели TaskLedger (enforce)

- **Дата:** 2026-12-15
- **Проект:** `/home/max/Coding/VPA/test_host`
- **Задача:** прогнать повторную кандидатную панель в `VGAP_INTENT_MODE=enforce` после исправления P0/P1/P2 и проверить приёмку по `arena/analysis/TASK-LEDGER-SPEC.md` §7.4.
- **Предыдущая панель:** `arena/analysis/panels/candidate/` (не изменялась), отчёт v1: `arena/analysis/panels/CANDIDATE-REPORT.md`.
- **Вердикт: НЕ ПРИНЯТО.** Панель отыграна полностью, без `errors` и с `replay_ok 3/3`, но в матчах снова есть Red Alert / «Turn ignored», жёсткие инварианты нарушены (`task_id_reuse_violations`, `tanker_pair_split_count`, `blocked_without_deadline_count`), целевые пробы в основном ухудшились, а счёт упал на −24.18 %.

---

## 1. Прогон

```
cd /home/max/Coding/VPA/test_host
VGAP_INTENT_MODE=enforce .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v2 \
  --out arena/analysis/panels/candidate-v2 \
  --baseline arena/analysis/panels/baseline
```

- **Длительность:** 3 матча — 580.5 с (184.33 + 199.02 + 197.13), т.е. **9 мин 40.5 с**; панель целиком от 06:09:01 до записи `panel.json` в 06:20:04 ≈ **11 мин 3 с**.
- **Версии:** baseline `bot_version = 4d9f422c7ca633c3414918a968177a60bbb65b7829551932642c3ffea0e52e26`; candidate-v2 `bot_version = c00fbb0c5d7fc9b609711a20d84407cde841a2a30d125abb2c89c86efd6f435b` (новый, от baseline отличается). Python 3.12.3, `vgap_host 2.0`, PHost md5 `8bcc55e8db66d5673d77863412d92a76`.
- **Состояние до запуска:** арена-процессов нет; `arena/analysis/panels/candidate-v2` отсутствовал; RAM-диск `/mnt/vgap-arena-ram` пуст (4.0G свободно); на диске 44G свободно; `.venv/bin/python` → python3.12.
- **Work-dir:** после прогона `/mnt/vgap-arena-ram` снова пуст (0 % занято).
- **Пропусков нет:** `skipped: false`, `reused: false`, `issues: []`, `error: null` у всех трёх матчей; серия: `replay_ok: 3`, `replay_failed: []`, `failed: []`.
- **Тесты перед запуском:** `PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q` → `Ran 1654 tests in 25.9s`, `OK (skipped=6)`, exit 0. (Контекст говорил 1651 OK; в текущем дереве 1654 теста.)

## 2. Матчи и подтверждение enforce

| Seed | match_id | MP | Ходов | bot_version | skipped | errors | warnings в match.json |
| ---: | :--- | ---: | ---: | :--- | :--- | :--- | ---: |
| 6001 | s6001-t50-self-r1-11-std | 4631 | 50 | c00fbb0c… | нет | [] | 45 |
| 6002 | s6002-t50-self-r1-11-std | 4189 | 50 | c00fbb0c… | нет | [] | 29 |
| 6003 | s6003-t50-self-r1-11-std | 3702 | 50 | c00fbb0c… | нет | [] | 50 |

- `match_id` — self-play r1–11, `bot_version` одинаковый и новый во всех трёх матчах.
- **`Decision.task` в логах решений** (`decisions/mp/turnNNN/in/turnNNN/raceN.jsonl`):

| Seed | baseline: с `task` / всего | candidate-v2: с `task` / всего | pair-поля непустые |
| ---: | ---: | ---: | ---: |
| 6001 | 0 / 55930 | 28558 / 52599 | 4752 |
| 6002 | 0 / 52771 | 28337 / 51558 | 6712 |
| 6003 | 0 / 53744 | 26810 / 48541 | 7045 |

- Ключи `task` включают `task_id`, `owner`, `status`, `event`, `deadline_turn`, `pair_id`, `prior_task_id`, `fuel_budget`, `violations` и др.
- **Режим enforce:** поле `intent_mode` по-прежнему не пишется ни в `panel.json`, ни в `match.json`, ни в summary серии (пробел инструментов, как в v1). Режим задан явно `VGAP_INTENT_MODE=enforce` и подтверждается поведением: ~27–29 тыс. записей `task` (в baseline 0), ledger-события (`task_id_reuse`, `pair_split`, `rotation_no_exit`, `hold_unjustified`), и счёт/поведение радикально отличаются от baseline — в shadow команды обязаны совпадать с baseline.

## 3. Host-логи (сырые `logs/host-turn*.log` из `logs.tar.gz`)

Скан каждого архива: `tar -xOf logs.tar.gz` по членам `logs/host-turnNNN.log`, подсчёт вхождений строк.

| Seed | Red Alert | Turn ignored | materialized | Yellow Alert |
| ---: | ---: | ---: | ---: | ---: |
| 6001 | 71 | 71 | 75 | 0 |
| 6002 | 113 | 113 | 137 | 0 |
| 6003 | 191 | 191 | 219 | 0 |
| **Σ** | **375** | **375** | **431** | **0** |

Baseline для сравнения: 0 / 0 / 0 / 0 (Yellow Alert суммарно 6). В v1 было 143 Red Alert и 189 materialized — в v2 стало хуже.

- **Все `materialized` теперь «on planet»** (431), «on ship» — 0. В v1 было «on ship»; судя по всему, корабельная часть исправлена, а планетная/базовая осталась.
- Red Alert по расам: 6001 `{2:9, 3:7, 4:14, 6:22, 9:15, 11:4}` (22 хода); 6002 `{1:25, 2:12, 3:11, 5:26, 6:14, 9:9, 10:16}` (31 ход); 6003 `{1:31, 2:16, 3:30, 4:21, 5:22, 6:33, 9:22, 10:16}` (33 хода).
- **Пример корреляции:** s6001, ход 29, раса 6, планета 39 — решение `t29-r6-planet39-4` (`cargo_neutronium = 56`), и `host-turn029.log`: `WARNING: 56 kt neutronium materialized on planet 39!`, следом `WARNING: player6.trn : Red Alert!` → `Turn ignored.` На ходах 30–31 та же планета/объём (56) повторяются в host-логе, хотя в decisions за эти ходы ордера `0x19` уже нет (есть только `cargo_credits`). Гипотеза: база каждый ход отправляет абсолютные cargo-ордера `0x19–0x1F`, в т.ч. неизменные (поэтому их нет в decisions), а PHost трактует их как transfer и «материализует» недостающее. Нужен разбор записи base cargo в `build_commands`/финализаторе и clamp по фактическому cargo. Это гипотеза, не доказанная причина.
- `ANALYSIS.md` всех трёх матчей: ошибок/упоминаний error/fail/missing не найдено.

## 4. Счёт

| Seed | baseline MP | candidate-v2 MP | Δ MP |
| ---: | ---: | ---: | ---: |
| 6001 | 5674 | 4631 | −1043 |
| 6002 | 5539 | 4189 | −1350 |
| 6003 | 5302 | 3702 | −1600 |
| **Σ** | **16515** | **12522** | **−3993 (−24.18 %)** |

`mp_per_race`: 500.45 → 379.45.

### По расам (score хода 50 из `metrics.json`; среднее по 3 seed)

| Раса | baseline ср. | candidate-v2 ср. | Δ ср. | σ baseline | Δ/σ |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 543.7 | 359.0 | −184.7 | 104.1 | −1.8 |
| 2 | 540.3 | 385.3 | −155.0 | 96.4 | −1.6 |
| 3 | 379.3 | 264.7 | −114.7 | 79.1 | −1.4 |
| 4 | 374.3 | 290.0 | −84.3 | 84.6 | −1.0 |
| 5 | 451.7 | 401.3 | −50.3 | 53.6 | −0.9 |
| 6 | 930.7 | 440.0 | −490.7 | 135.6 | −3.6 |
| 7 | 452.3 | 411.7 | −40.7 | 81.0 | −0.5 |
| 8 | 375.0 | 304.7 | −70.3 | 43.7 | −1.6 |
| 9 | 592.7 | 577.0 | −15.7 | 57.3 | −0.3 |
| 10 | 411.3 | 385.7 | −25.7 | 76.9 | −0.3 |
| 11 | 378.0 | 334.3 | −43.7 | 71.9 | −0.6 |

Сумма по расам на seed: 5429 → 4154 (примерно −23.5 %). Все 11 рас в минусе; расы 1, 2, 3, 4, 6, 8 потеряли больше 1σ baseline-шума (раса 6 — 3.6σ). По MP из `match.json` (RST хода 51) картина та же: хуже по всем 11 расам, максимум у расы 6 (−484 очка в среднем).

## 5. Пробы: все 30, baseline vs candidate-v2

Штатный `panel-report.md` сравнивает только 21 старую пробу из `baseline/panel.json`; все 30 проб пересчитаны текущим `bots/tools/pattern_probes.py` на тех же архивах (архивы только читались). Старые 21 проба на baseline воспроизвелись 63/63 без расхождений со stored-значениями. Значения: `6001 B→C / 6002 B→C / 6003 B→C`.

| Проба | Ед. | 6001 B→C | 6002 B→C | 6003 B→C | Ср. B | Ср. C | Δ | % | Прим. |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `dry_fleet_pct` | % | 24→32.5 / 25.7→29.7 / 22.9→28.2 | 24.2 | 30.1 | +5.9 | +24.5% |  |
| `max_dry_streak` | turns | 37→43 / 43→41 / 41→43 | 40.3 | 42.3 | +2.0 | +5.0% |  |
| `deep_parked_count` | ships | 47→68 / 63→72 / 49→74 | 53.0 | 71.3 | +18.3 | +34.6% |  |
| `max_park_streak` | turns | 40→43 / 43→40 / 41→43 | 41.3 | 42.0 | +0.7 | +1.6% |  |
| `zero_speed_with_fuel_pct` | % | 41.3→32.7 / 41.6→34.4 / 38.9→30.9 | 40.6 | 32.7 | −7.9 | −19.5% |  |
| `fuel_delivered_kt` | kt | 10317→13085 / 11932→21762 / 10993→30247 | 11080.7 | 21698.0 | +10617.3 | +95.8% |  |
| `tanker_wait_max` | turns | 13→14 / 10→21 / 16→32 | 13.0 | 22.3 | +9.3 | +71.8% |  |
| `write_off_count` | records | 1206→1810 / 2540→1976 / 1898→1434 | 1881.3 | 1740.0 | −141.3 | −7.5% |  |
| `tow_without_rendezvous` | warnings | 0→0 / 0→0 / 0→0 | 0.0 | 0.0 | +0.0 | — |  |
| `handoff_to_hold_pct` | % | 3.4→7.5 / 5.9→8.2 / 0→14.6 | 3.1 | 10.1 | +7.0 | +225.8% |  |
| `role_mismatch_pct` | % | 81.6→84.1 / 81.3→82.9 / 82.6→83.3 | 81.8 | 83.4 | +1.6 | +2.0% |  |
| `credit_concentration` | % | 93.7→91.2 / 82.2→76.6 / 77.6→17.1 | 84.5 | 61.6 | −22.9 | −27.1% |  |
| `combat_ship_count` | ships | 118→69 / 124→41 / 109→36 | 117.0 | 48.7 | −68.3 | −58.4% |  |
| `useful_mission_pct` | % | 59.9→58.5 / 57.1→70.3 / 62.5→71.1 | 59.8 | 66.6 | +6.8 | +11.4% |  |
| `support_hull_idle_count` | records | 331→311 / 399→199 / 231→168 | 320.3 | 226.0 | −94.3 | −29.4% |  |
| `hiss_zero_yield_count` | records | 12→12 / 106→0 / 54→36 | 57.3 | 16.0 | −41.3 | −72.1% |  |
| `first_wave_empty_cargo_count` | records | 1355→1065 / 1004→1420 / 1181→1128 | 1180.0 | 1204.3 | +24.3 | +2.1% |  |
| `weak_heuristic_count` | records | 111→97 / 110→124 / 132→124 | 117.7 | 115.0 | −2.7 | −2.3% |  |
| `base_defence_100_count` | records | 6→40 / 5→67 / 6→95 | 5.7 | 67.3 | +61.7 | +1088.2% |  |
| `idle_hold_no_reason_count` | records | 69→70 / 71→67 / 82→42 | 74.0 | 59.7 | −14.3 | −19.4% |  |
| `role_cooldown_hold_count` | records | 392→401 / 384→319 / 374→216 | 383.3 | 312.0 | −71.3 | −18.6% |  |
| `intent_owner_churn_pct` | % | 38.9→36.1 / 39.8→31.4 / 41.6→25.7 | 40.1 | 31.1 | −9.0 | −22.5% | baseline: partial fallback |
| `tanker_idle_overlap_pct` | % | 56.7→51.4 / 39.3→58.6 / 54.8→50.4 | 50.3 | 53.5 | +3.2 | +6.4% | baseline: partial fallback; candidate-v2: partial fallback |
| `hold_with_fuel_unjustified_pct` | % | 2.8→4.4 / 3.1→4.1 / 4.1→2.6 | 3.3 | 3.7 | +0.4 | +11.0% |  |
| `preempt_to_hold_pct` | % | 3.7→20.5 / 6.3→25.1 / 0→34.5 | 3.3 | 26.7 | +23.4 | +701.0% | baseline: partial fallback |
| `rotation_same_point_pct` | % | 8→66.3 / 0→76.9 / 0→90.7 | 2.7 | 78.0 | +75.3 | +2823.8% | baseline: partial fallback |
| `task_id_reuse_violations` | records | 0→187 / 0→139 / 0→94 | 0.0 | 140.0 | +140.0 | — | baseline: missing |
| `tanker_pair_split_count` | pairs | 0→4 / 0→1 / 0→2 | 0.0 | 2.3 | +2.3 | — | baseline: trn fallback |
| `fuel_budget_short_pct` | % | —→4.4 / —→2.7 / —→4.3 | — | 3.8 | — | — | baseline: missing |
| `blocked_without_deadline_count` | records | —→9 / —→4 / —→4 | — | 5.7 | — | — | baseline: missing |

Примечания:
- `task_id_reuse_violations` в baseline — `missing` (0 по умолчанию, не наблюдалось): сравнение нестрогое.
- `tanker_pair_split_count` в baseline — TRN-fallback (наблюдает только потерянную цель 0x0B), в candidate-v2 пары наблюдаются (222/221/133 пары), так что нулевое значение baseline не эквивалентно.
- `tanker_idle_overlap_pct` в обоих панелях частично fallback: `reason keywords: the owner vocabulary lacks tanker or idle/parking` (27 564 / 27 404 / 25 851 запись). Порог ≤5 оценивается на этой семантике.
- `intent_owner_churn_pct`, `preempt_to_hold_pct`, `rotation_same_point_pct` в baseline посчитаны с fallback по старому логу (нет `task`).

### Ключевые пробы

| Проба | baseline | candidate-v2 | Порог §7.3 | Итог |
| :--- | ---: | ---: | :--- | :--- |
| `dry_fleet_pct` | 24.2 | 30.1 | ≤20 | ✗ хуже |
| `max_dry_streak` | 40.3 | 42.3 | ≤10 | ✗ хуже |
| `deep_parked_count` | 53.0 | 71.3 | ≤10 | ✗ хуже |
| `max_park_streak` | 41.3 | 42.0 | ≤20 | ✗ хуже |
| `zero_speed_with_fuel_pct` | 40.6 | 32.7 | ≤20 | ✗ лучше на 19.5 %, но порог не достигнут |
| `tanker_wait_max` | 13.0 | 22.3 | ≤3 | ✗ хуже |
| `handoff_to_hold_pct` | 3.1 | 10.1 | ≤20 | ✗ хуже (порог ещё держится) |
| `role_mismatch_pct` | 81.8 | 83.4 | ≤30 | ✗ хуже |
| `intent_owner_churn_pct` | 40.1 (fallback) | 31.1 | ≤25 | ✗ |
| `tanker_idle_overlap_pct` | 50.3 (fallback) | 53.5 (fallback) | ≤5 | ✗ |
| `task_id_reuse_violations` | 0 (missing) | 140.0 | =0 | ✗ |
| `tanker_pair_split_count` | 0 (trn fallback) | 2.3 | =0 | ✗ |
| `blocked_without_deadline_count` | — (missing) | 5.7 | =0 | ✗ |
| `preempt_to_hold_pct` | 3.3 (fallback) | 26.7 | ≤20 | ✗ |
| `rotation_same_point_pct` | 2.7 (fallback) | 78.0 | ≤10 | ✗ |
| `fuel_budget_short_pct` | — (missing) | 3.8 | report-only inc1 | ℹ |

## 6. Приёмка по §7.4

| № | Критерий | Факт | Вердикт |
| ---: | :--- | :--- | :--- |
| 1 | Shadow: command hashes golden не изменились, diff только `task` | По контексту задачи — OK; `test_bot_replay` в составе 1654 OK. В этой сессии golden-replay не перезапускал | ✓ по контексту/тестам |
| 2 | 5-seed панель: ноль command-diff против baseline | В этой сессии не прогонялась (панель 3-seed, enforce) | не проверялось |
| 3 | Новые пробы посчитаны ≥95 % ship-turn | На candidate-v2 все 30 проб посчитаны, верхнеуровневых missing/fallback нет; `task` в 26.8–28.6 тыс. решениях, пары в 4.7–7.0 тыс. Точную долю ship-turn не измерял | частично |
| 4 | Ledger детерминирован (два replay байт-идентичны) | Unit-тесты детерминизма зелёные; два replay в этой сессии не сравнивал | ✓ по тестам |
| 5 | `task_id_reuse_violations=0`, `tanker_pair_split_count=0`, `blocked_without_deadline_count=0` | reuse **187/139/94** (`no prior_task_id` 179/132/93 + `owner changed under the same task_id` 8/7/1); pair split **4/1/2** (пары наблюдаются: 222/221/133; есть `one side only`: P0-263-364, P20-297-439); blocked без deadline **9/4/4** (из 1523/1413/1089 blocked) | **FAIL** |
| 6 | ≥4 из 7 целевых проб улучшились ≥50 %, ни одна не ухудшилась существенно | Улучшилась только `zero_speed_with_fuel_pct` (−19.5 %); ухудшились dry_fleet +24.5 %, max_dry +5.0 %, deep_parked +34.6 %, max_park +1.6 %, tanker_wait +71.8 %, handoff_to_hold +225.8 %. 0 из 7 набрали ≥50 % | **FAIL** |
| 7 | `intent_owner_churn_pct ≤ 25`, `tanker_idle_overlap_pct ≤ 5` | 31.1 и 53.5 (все три seed выше) | **FAIL** |
| 8 | Панельный score delta ≥ −1 %; ни одна раса не потеряла >5 очков сверх шума | **−24.18 %**; все 11 рас в минусе, 6 рас хуже 1σ (раса 6 −3.6σ) | **FAIL** |
| 9 | Нет переноса проблемы на смежные механизмы | Целевые пробы ухудшились, и смежные тоже: `combat_ship_count` 117→48.7 (−58.4 %), `base_defence_100_count` 5.7→67.3, `dry_fleet`/`deep_parked`/`tanker_wait`/`handoff` вверх | **FAIL** |
| — | Host warnings 0, errors 0, replay_ok 3/3 | errors 0, replay_ok 3/3, но **375 Red Alert / 375 Turn ignored / 431 materialized** (match.json warnings 45/29/50) | **FAIL** |

Итог: критерии 5–9 и «host warnings 0» не выполнены; 1 и 4 подтверждены тестами, 2 не проверялся в этой сессии, 3 подтверждён частично. **Вердикт: не принято.**

## 7. Проблемы

1. **Red Alert / «Turn ignored» (P0, критично, стало хуже v1).** 375 Red Alert против 143 в v1 и 0 в baseline; каждый Red Alert отбрасывает весь TRN расы за ход. Все 431 `materialized` теперь «on planet» (в v1 были «on ship»). Затронуты все три seed, 6–8 рас на матч. Конкретный след: s6001 ход 29 раса 6 планета 39, `cargo_neutronium=56` ↔ `56 kt neutronium materialized on planet 39`; на ходах 30–31 повтор того же объёма без ордера `0x19` в decisions. Это объясняет значительную часть падения MP.
2. **I2 нарушен:** `task_id_reuse_violations` 140 в среднем (187/139/94), в т.ч. 404 случая `no prior_task_id` и 16 `owner changed under the same task_id` суммарно.
3. **Разрыв танкерных пар:** `tanker_pair_split_count` 4/1/2 при 576 наблюдаемых парах суммарно; два случая `one side only`.
4. **blocked без deadline:** 17 записей за 3 матча (9/4/4).
5. **Rotation без выхода:** `rotation_same_point_pct` 78 % (порог ≤10) при `deep_parked_count` 71.3 (порог ≤10) и `max_park_streak` 42 (порог ≤20).
6. **Танкеры/сухость/топливо:** `tanker_wait_max` 22.3 (порог ≤3), `dry_fleet_pct` 30.1 (порог ≤20), `handoff_to_hold_pct` 10.1 (+226 %), `preempt_to_hold_pct` 26.7.
7. **Счёт:** MP −24.18 %, по метрикам хода 50 — примерно −23.5 %; раса 6 потеряла почти половину счёта.
8. **Побочные деградации:** `combat_ship_count` −58 %, `base_defence_100_count` ×12, `credit_concentration` 84.5→61.6.

## 8. Что улучшилось

- `zero_speed_with_fuel_pct` 40.6→32.7 (−19.5 %); `fuel_delivered_kt` 11 081→21 698 (+95.8 %); `useful_mission_pct` 59.8→66.6 (+11.4 %); `hiss_zero_yield_count` −72 %; `support_hull_idle_count` −29 %; `role_cooldown_hold_count` −18.6 %; `write_off_count` −7.5 %.
- `intent_owner_churn_pct` снизился 40.1→31.1, но порог ≤25 не достигнут.
- Танкерные пары теперь наблюдаются (222/221/133), а не вакуум, как в v1.

## 9. Пробелы инструментов

- `intent_mode` не пишется в `panel.json`/`match.json`/summary серии — режим нельзя доказать по архиву (подтверждается только командой и поведением).
- Baseline-панель снята старым 21-пробным `pattern_probes`, поэтому штатное сравнение не имеет baseline для 9 проб; нужен автоматический пересчёт baseline текущим кодом.
- `panel.json` матчей содержит `races: {}`; позрасовая таблица есть только в `metrics.json`.
- В decisions не видно всех cargo-ордеров TRN (неизменные, похоже, не логируются), поэтому атрибуция `materialized` частичная (11/75, 14/137, 16/219 точных совпадений).
- `.mp_player-intents-*.json` в архиве нет (work-dir удаляется).

## 10. Следующий шаг

1. **Не принимать** инкремент в enforce.
2. В первую очередь чинить планетные/базовые cargo-ордера (`0x19–0x1F`): clamp по фактическому cargo базы/планеты, чтобы PHost не «материализовал» нейтроний. Воспроизведение: s6001 ходы 29–31, раса 6, планета 39; s6002 ход 20, раса 5, планета 313; s6003 ход 18, раса 6, планета 196.
3. Разобрать `task_id_reuse` (`no prior_task_id`), `pair_split` (включая `one side only`) и blocked без deadline.
4. Разобрать rotation-no-exit (78 %), preempt→hold (26.7 %), tanker_wait (22.3) и handoff→hold (10.1).
5. После правок повторить панель на тех же seeds с новым `--out` (не трогая `candidate/` и `candidate-v2/`) и пересчитать все 30 проб.

## Приложение: команды сбора данных

```sh
# панель
VGAP_INTENT_MODE=enforce .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v2 \
  --out arena/analysis/panels/candidate-v2 --baseline arena/analysis/panels/baseline

# тесты
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q

# все 30 проб на архиве (архивы только читаются)
PYTHONPATH=. .venv/bin/python - <<'PY'
from bots.tools.pattern_probes import probe_match
probe_match('arena/analysis/panels/baseline/matches/s6001-t50-self-r1-11-std')
probe_match('arena/analysis/panels/candidate-v2/matches/s6001-t50-self-r1-11-std')
PY

# host-логи: Red Alert / Turn ignored / materialized / Yellow Alert
python3 - <<'PY'
import tarfile, re, collections
p = 'arena/analysis/panels/candidate-v2/matches/s6001-t50-self-r1-11-std/logs.tar.gz'
counts = collections.Counter()
with tarfile.open(p) as t:
    for n in t.getnames():
        if re.search(r'host-turn\d+\.log$', n):
            text = t.extractfile(n).read().decode('latin-1', 'replace')
            for pat in ('Red Alert', 'Turn ignored', 'materialized', 'Yellow Alert'):
                counts[pat] += text.count(pat)
print(counts)
PY
```
