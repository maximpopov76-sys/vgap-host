# Статус директив после первой итерации исправлений

Все FIX-01 … FIX-15 реализованы в `vgap_bot/` (проверено полным прогоном:
**1034 OK, 5 skipped**). Контрольная серия для проверки эффекта:
seeds 2001–2003, 100 ходов, те же правила (5 случайных рас у бота).

| Директива | Статус | Ключевые изменения |
|---|---|---|
| FIX-01 fuel-wait-deadlock | сделано (частично) | `planet_can_refuel` (резерв N ≥ 1000, лимит очереди 3), резерв рейса вместо полного бака, `FuelWaitBook` с эскалацией после 5 ходов. Не сделана очередь танкеров и слияние с базой. |
| FIX-02 combat-mission-without-means | сделано | единый страж `combat_task_allowed` для пяти веток; `primary_enemy` только у KILL/INTERCEPT с целью |
| FIX-03 teammate-as-enemy | сделано | `--allies` из арены, `World.is_friendly`, союзники исключены из угроз/перехватов/`primary_enemy` |
| FIX-04 primary-enemy-from-global-threat | сделано | enemy = owner цели; `PrimaryEnemyBook` с гистерезисом; warning при расхождении |
| FIX-05 duplicate-task-override | сделано | финальный арбитраж задач на корабль (combat > refuel > cargo > hold), проигравшая задача только в alternatives |
| FIX-06 strategy-phase-flapping | сделано | `PhaseBook`: turns-диапазон как пол, монотонность, K=2 подряд для `next_when` |
| FIX-07 fuel-burn-on-unreachable-move | сделано (частично) | частичный ход только при резерве на возврат; патруль не сжигает последний бак |
| FIX-08 spread-out-converges | сделано | лимит по финальному waypoint после урезания по топливу; «spread out» только при свободном слоте |
| FIX-09 role-churn | сделано | `RoleHistoryBook`, удержание роли, кулдаун 3 хода, лимит A↔B |
| FIX-10 scout-ping-pong | сделано | `ScoutBook`: липкая цель, посещённые планеты, разрыв 2-цикла |
| FIX-11 intercept-unreachable-threat | сделано | дистанция от конкретного корабля, ≤5 ходов, ≤2 перехватчика на threat |
| FIX-12 justification-contradicts-inputs | сделано | нехватка ресурсов называется по фактическим числам; fcode только при реальном грузе |
| FIX-13 tax-reason-sign-mismatch | сделано | фактический знак дельты; маржа `max` −1.0 только при happiness > 60 и явной формулировке |
| FIX-14 heuristic-only | сделано | `kind: bookkeeping`, дедуп одинаковых hold, анализатор не считает их решениями |
| FIX-15 race-name-from-hull | сделано | имя расы из owner, `infer_race(hull)` только при owner = 0 |

## Что осталось на следующую итерацию

- FIX-01: очередь «нужен танкер» (рандеву + передача топлива TRN `0x09`/`0x0B`),
  слияние с базой, полный лимит заправок на планету.
- Проверить на контрольной серии, что паттерны `fuel-wait-deadlock`,
  `combat-mission-without-means`, `teammate-as-enemy` действительно ушли в 0,
  а метрики (планеты, Tim's score) выросли.
- `s1003`: неполный VPA replay из-за падения клиента (`EAccessViolation`
  на ходах 51–52) — отдельная задача для VPA.
