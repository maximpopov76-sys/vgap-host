# Измерение эффекта патчей

Цель: эффект патча нельзя спутать с переименованием строки в логе или с
шумом другого seed. Для этого есть три части:

1. **пробы поведения** (`bots/tools/pattern_probes.py`) -- именованные
   числа с явным определением, единицей и источником данных;
2. **реестр паттернов** (`arena/analysis/patterns.json`) -- стабильные id
   паттернов, их старые имена (aliases), механизм и пробы;
3. **панель** (`bots/arena/run_panel.py`) -- фиксированный набор seed,
   сыгранный дважды (baseline и candidate), с парными дельтами.

## Почему старый критерий не годится

Критерием успеха было количество строк в decision-логе и производные
серии. Такое число меняется от переформулировки причины и от seed: в
серии cycle-10x50 четыре матча по 50 ходов дали mp/раса
513/494/350/466 (SD≈73), при этом парных прогонов не было. Имена
паттернов были свободными, `iteration_report` сравнивал имена, а
`match.json` не содержал версии кода бота (`match_id` кодирует только
конфигурацию: seed, ходы, расы, shiplist).

Теперь каждое число считается повторно из архива матча по одной и той
же формуле, а панель сравнивает два прогона на одном и том же наборе
seed (набор рас выводится из seed, поэтому пары совпадают и по расам).

## Пробы

CLI:

```bash
python -m bots.tools.pattern_probes arena/matches/<match-id>
python -m bots.tools.pattern_probes <match-dir> --json --out /tmp/opencode/probes.json
python -m bots.tools.pattern_probes --list
```

Вход -- обычный архив матча: `turns/` + `logs/` распакованные или
`turns.tar.gz` + `logs.tar.gz`. RST/TRN читают существующие парсеры
`vgap_bot.rst` / `vgap_bot.trn`. Каждая проба возвращает
`{probe, value, unit, source, details}`; отсутствие данных -- `null` (или
`0` для счётчика) и `source="missing"`, без падения.

Основные пробы (source -- откуда число):

| Проба | Ед. | Source | Определение |
|---|---|---|---|
| `dry_fleet_pct` | % | rst | доля кораблей с fuel=0 в последнем RST |
| `max_dry_streak` | ходы | rst | max подряд ходов с fuel=0 на корабль |
| `deep_parked_count` | корабли | rst | корабли с серией speed=0 >= 20 ходов |
| `max_park_streak` | ходы | rst | max серия speed=0 на корабль |
| `zero_speed_with_fuel_pct` | % | rst | доля speed=0 среди записей корабль-ход с fuel>=1 |
| `fuel_delivered_kt` | kt | trn+rst | топливо, реально отданное приказами 0x0B |
| `tanker_wait_max` | ходы | decisions | max серия «waiting for tanker» на корабль |
| `write_off_count` | записи | decisions | записи «write the wait off / write-off» |
| `tow_without_rendezvous` | предупр. | host | строки host-лога `Towing ship ... different coordinates` |
| `handoff_to_hold_pct` | % | decisions+rst | доля handoff-ов, после которых в следующем RST speed=0 |
| `role_mismatch_pct` | % | decisions | доля сопоставимых приказов, где task-роль != assigned_role |
| `credit_concentration` | % | rst | max доля одной расы в кредитах последнего RST |
| `combat_ship_count` | корабли | rst | боевые корабли последнего RST (компоненты PHost) |
| `useful_mission_pct` | % | rst | доля кораблей, которые двигаются или на полезной миссии |

Дополнительные пробы под остальные паттерны (все текстового источника,
так как другого сигнала нет): `support_hull_idle_count`,
`hiss_zero_yield_count`, `first_wave_empty_cargo_count`,
`weak_heuristic_count`, `base_defence_100_count`,
`idle_hold_no_reason_count`, `role_cooldown_hold_count`.

### Пробы жизненного цикла задач (`Decision.task`)

Когда бот пишет `Decision.task` (TaskLedger), эти пробы читают
структурированные поля: `task_id`, `owner`, `status`, `event`,
`prior_task_id`, `deadline_turn`, `pair_id`, `pair_role`,
`fuel_budget.{on_board,load,required}`. Старый лог без `task`
обрабатывается fallback-ом или даёт `null` с `source="missing"`:
отсутствие поля никогда не превращается в 0-факт.

| Проба | Ед. | Source | Определение | Fallback старого лога |
|---|---|---|---|---|
| `intent_owner_churn_pct` | % | decisions | доля кораблей с 3+ разными `task.owner` среди кораблей с owner-записями | роль из summary (`_TASK_ROLE_RE`), тот же порог 3+ |
| `tanker_idle_overlap_pct` | % | decisions | доля кораблей, где корабль был танкером (`pair_role` giver/tug, `fuel_give`, tow-роль или реально отдавал 0x0B; owner `tanker` -- только вместе с реальной отдачей) и отдельно был idle/parking (`assigned_role`/mission/waypoint/speed или idle-reason) | reason: `tanker #` (но **не** `waiting for tanker` -- это получатель) против `idle:`/`parked`/`hold position`; с baseline не сравнимо |
| `hold_with_fuel_unjustified_pct` | % | decisions+rst | доля hold-записей (speed=0, по кораблю-ходу) при fuel>=1 без `deadline_turn`, `status=blocked` и без оправдания в reason | reason-шаблоны; fuel -- из RST того же хода |
| `preempt_to_hold_pct` | % | decisions | доля групп с `event`/`status=preempted`, где новая задача -- hold: speed=0 **и** нет waypoint **и** нет полезной работы на месте (mission из useful, load/unload/0x0B/0x0F/0x10, reason про loading/hand/transfer) | reason `handing the task` + то же определение hold |
| `rotation_same_point_pct` | % | decisions+rst | доля **`rotated`**-попыток (определение спеки), где точка не изменилась: `task.waypoint`/`prior_waypoint`, иначе позиция корабля в RST хода и следующего. `rotation_no_exit` -- только в details, не в числителе/знаменателе | reason `rotate to`/`rotation kept the same point`/`parking rotation` + позиция RST; без per-kind разбивки (старая семантика) |
| `task_id_reuse_violations` | инциденты | decisions | reuse идентичности, сгруппированный в инциденты: повтор `task_id` у того же корабля, `task_id` другого корабля, событие `task_id_reuse`; `prior_task_id` mismatch только если prior неправдоподобен. Флаги одного корабля связываются цепочкой `(task_id, prior_task_id)` и считаются один раз. Не считаются: reset ledger, терминальный сегмент (`released`/`expired`/`written_off`/`completed`/`recycled`/`pair_split`/`pair_cancelled`), economy и пропуск хода (gap>1) | `0`, `source="missing"`, `observed=false` (id задач в старом логе нет) |
| `tanker_pair_split_count` | пары | decisions | танкерные пары `pair_id` (`P{min}-{max}`; tow `P0-{min}-{max}`/`tow:`/tug/towed/tow_id исключены), реально разорванные: есть `pair_split` без более позднего 0x0B, либо сторона не появляется, нет половины/роли, `fuel_target` ушёл в другую пару. Пара исключается, если она когда-либо доставила топливо (0x0B: у одного минус, у другого плюс в том же ходу; стороны берутся из `pair_id` `P{a}-{b}` даже если вторая половина не залогирована; до/в/после split), продолжила (поздний 0x0B или mission 11/target на вторую сторону), `pair_cancelled`/`last_pair_event` = `pair_cancelled`/`pair_restored` или реально pending (`pending_split`/`pair_strikes>0`); `pair_grace` -- это конфиг длины grace, а не признак pending, и пару не исключает | только старый лог без task: 0x0B-приказы TRN с целью, отсутствующей в RST (`source="trn"`); aggregate turn-summary не значение, а справочное поле в details |
| `fuel_budget_short_pct` | % | decisions | доля движущихся задач (speed>0) с `on_board+load < required` на момент решения; в details -- сколько short-групп имеют событие `fuel_short` | нет бюджета в старом логе -- `null`/`missing`, не 0 |
| `blocked_without_deadline_count` | группы | decisions | уникальные группы (turn, race, ship) со `status=blocked` без `deadline_turn` | reason со словом `blocked` без `deadline`, иначе `missing` |

`hold_with_fuel_unjustified_pct` считает hold оправданным, если reason
называет конкретный блокер, работу на месте или следующий шаг (нет
достижимой цели, ожидание танкера, cooldown, загрузка/выгрузка, ремонт,
заправка, rendezvous, terraform/alchemy и т.п.). Общий текст «нет
выгодного хода» оправданием не считается. Log-only события: явный
`hold_unjustified` считается неоправданным hold-ом независимо от текста
reason; `blocked` -- это не необъяснимый hold, отсутствие deadline у него
измеряет `blocked_without_deadline_count`. Это прокси: он показывает
долю hold-ов без объяснения, а не доказанный дефект каждого из них.

`intent_owner_churn_pct` и `tanker_idle_overlap_pct` на старом логе
считаются по summary/reason, поэтому это тренд, а не точный счётчик
владельцев. На новом логе `tanker_idle_overlap_pct` классифицирует
каждый корабль-ход: танкер -- это сторона пары (`pair_role` giver/tug),
`fuel_give`, tow-роль или реальная отдача 0x0B (0x0B ниже топлива RST);
owner `tanker` сам по себе не считается, только вместе с реальной
отдачей. Иначе idle/parking по `assigned_role`, mission, waypoint, speed
или reason. Получатель, который ждёт танкера, танкером не считается.
Если в логе нет ни одного корабля-танкера и ни одного idle/parking,
проба возвращает `missing`, а не 0. Значение нового лога **не сравнимо**
с baseline-fallback старого: там танкер -- это текстовый прокси.

`rotation_same_point_pct` -- метрика спеки только по `rotated`:
знаменатель -- rotated-попытки, числитель -- те, где точка не изменилась.
`rotation_no_exit` вынесен в details отдельным блоком
(attempts/checked/same/pct) и **не** входит ни в числитель, ни в
знаменатель основного значения. Точка берётся из
`task.waypoint`/`prior_waypoint`, иначе из позиции RST хода и следующего
хода. Старый лог даёт отдельный reason-fallback без per-kind разбивки,
чтобы не смешивать две семантики.

`task_id_reuse_violations` -- счётчик reuse-инцидентов, а не смен id и не
ходов видимости. Флаги одного корабля связываются цепочкой
`(task_id, prior_task_id)`; один связанный компонент = один инцидент
(повтор трёх ходов подряд не утраивает счётчик). Не считаются:
- reset ledger: массовая смена id в ходе/расе (>=3 падения sequence или
  >=70 % кораблей расы получили новые id);
- новый сегмент: предыдущий закончился `released`, `expired`,
  `written_off`, `completed`, `recycled`, `pair_split`, `pair_cancelled`,
  либо сменилась economy-сторона;
- ненаблюдаемый сегмент: между записями пропущен ход (gap>1), id свежий,
  sequence монотонный -- значит сегмент мог жить и закончиться незаметно;
- `prior_task_id` mismatch считает только неправдоподобный prior:
  другой корабль или sequence не лежит между старым и новым.
Реальный reuse -- повтор id у того же корабля, id другого корабля или
событие `task_id_reuse` -- детектится независимо от этих исключений.

`tanker_pair_split_count` читает `pair_id`, `pair_role`, `pair_strikes`,
`pending_split`, `pair_grace`, `fuel_give`, `fuel_target`, `mission`,
`target_id`, `waypoint` и фактический 0x0B:
- tow-пары исключены по всем признакам: `P0-...`, `tow:`-ключи,
  tug/towed, owner `tow`, непустой `tow_id`. `tow_id` пишется всегда
  (0 включён), поэтому одиночный тег не создаёт искусственную пару
  `tow:<ship>-0`;
- пара исключается, если `pair_cancelled` или реально pending:
  `pending_split`/`pair_strikes>0` -- разрыв ещё не финальный.
  `pair_grace` -- конфиг длины grace, он пишется в каждую запись и
  признаком pending не является; пара с `pair_grace>0`, но без
  pending/strikes считается;
- стороны пары -- это ship id из `pair_id` (`P{a}-{b}`), а не только
  залогированные акторы: доставка видна, даже если вторая половина не
  писала решений;
- пара исключается, если **когда-либо** доставила топливо: в одном ходу у
  одной стороны 0x0B ниже RST-топлива, у другой -- выше. Проверка идёт по
  всему матчу, а не только после split: до, в тот же ход и после split;
- пара исключается, если после `pair_split` был поздний 0x0B/миссия
  11/target на вторую сторону (продолжение);
- `last_pair_event` = `pair_cancelled`/`pair_restored` (и событие
  `pair_cancelled`) снимают пару; aggregate `violations` в turn-summary --
  только справка, по нему нельзя привязать отмену к конкретной паре;
- планетная загрузка (только положительный 0x0B) доставкой не считается.
Считаются только оставшиеся разорванные пары. Aggregate
`violations.pair_split` из turn-summary повторяет pending split каждый
ход и используется только как справка в details. TRN-fallback остаётся
только для старого лога без task.

Определения, которые легко прочитать не так:

- **fuel** -- поле «Neutronium» записи корабля в RST; и RST-хост, и
  Romulus используют его как топливо (`fuel`).
- **speed** -- поле `warp` записи корабля в RST.
- **deep park** -- подряд идущие номера ходов; пропуск хода (корабль
  уничтожен или RST не разобрался) обрывает серию.
- **fuel_delivered_kt** -- 0x0B хранит *абсолютное* значение топлива
  корабля, а не количество передачи. Считается только отрицательная
  разница «значение 0x0B минус топливо того же корабля в RST того же
  хода»: это топливо, которое корабль отдал. Загрузка с планеты и расход
  на движение (положительная сторона) в значение не входят и лежат в
  `details` (`received_or_loaded_kt`).
- **handoff_to_hold_pct** -- событие handoff берётся из решения
  («handing the task to the defender»), а hold -- из RST следующего хода
  (`speed=0`), то есть проверяется поведение, а не текст.
- **role_mismatch_pct** -- сравниваются `inputs.assigned_role` и имя
  задачи из summary только тогда, когда оба входят в словарь ролей
  аллокатора. Это тренд расхождения аллокатора и задачи, **не** счётчик
  дефектов: часть расхождения задумана.
- **credit_concentration** -- по последнему RST: кредиты планет плюс
  cash кораблей каждой расы; в `details` есть и концентрация по
  turn-summary для сверки.
- **useful_mission_pct** -- корабль полезен, если `warp > 0` или миссия
  входит в {2, 3, 4, 6, 7, 8, 9, 10, 11} (sweep, mine, kill, colonize,
  tow, intercept, race mission, cloak, beam fuel). Миссии 0/1 при
  `warp=0` считаются hold-ом.

### Пробы плейбука (`arena/analysis/strategy-sources/playbooks-v0.json`)

Все 10 planned-проб стратегического реестра реализованы в `PROBES` (в
самом `playbooks-v0.json` статус пока `planned`: реестр обновляется
отдельно). Пробы читают только то, что реально несёт архив; где данных
нет -- `null`/`source="missing"` с причиной в `details`, а не выдуманный 0.

| Проба | Ед. | Source | Определение |
|---|---|---|---|
| `planet_factories_avg` | фабрики | rst | среднее число фабрик на своей планете последнего RST (сканированные чужие миры не считаются) |
| `tax_happiness_margin` | points | rst | минимум `happiness - 30` по населённым своим планетам (колонисты и аборигены). 30 -- порог сбора налогов, 70 -- порог роста: число планет ниже него в `below_growth_threshold` |
| `terraform_climate_avg` | degrees | rst | среднее `abs(temp - 50)` по своим планетам последнего RST; для Кристаллов дополнительно отклонение от 100 (`crystal_desert_target`, CrystalsPreferDeserts не в архиве) |
| `dp_breakpoint_waste` | posts | rst | сумма defense posts сверх последнего брейкпоинта боевых формул PHost; вложения сверх лимита населения -- отдельно в `over_cap` |
| `minefield_coverage_pct` | % | rst | **n/a**: минных полей нет в RST, координат планет тоже; в details -- сколько есть минзагов и ключевых планет |
| `loki_escort_pct` | % | rst | **n/a**: в RST нет ни поля Loki, ни координат планет; в details -- Loki-корпуса, их готовность (fuel>=1, damage<80) и число ключевых планет |
| `ship_limit_refit_queue` | ships | rst+decisions | корабли с явным признаком рефита: base `opID/op` (1=fix) или запись решения со словом refit; mission 9 -- только кандидат в details; ship limit и его доля -- в details |
| `fuel_margin_violations` | missions | decisions+rst | число движущихся задач с `on_board+load < required` из `task.fuel_budget`; без бюджета -- fallback: движущийся корабль с fuel=0 в последнем RST |
| `base_idle_turns` | turns | rst+decisions | максимальная серия ходов без строительства на одной базе (RST-поля базы, решения базы, turn-summary `base_builds`, следующий RST) |
| `colony_kit_shortfall` | kt/MC | trn+rst | недостача набора 20 кланов/20 supplies/60 MC при доставке на планету, которая ещё не своя: 0x08 unload и приросты 0x1D/0x1E/0x1F; деньги считаются только при наличии 0x1F-приказа (иначе `money_unobserved`) |

`dp_breakpoint_waste` считает брейкпоинты по формулам PHost
(`Round(Sqrt(DP/2))`, `Round(Sqrt(Total/3))` cap 10,
`Round(Sqrt(Total/4))` cap 20, `Round(Sqrt(DP))`) с half-up округлением;
на точной границе .5 HOST может сдвинуть брейкпоинт на один post.
`colony_kit_shortfall` складывает kt и MC в одно число только потому, что
unit в реестре -- `kt/MC`; в `details` компоненты разделены
(`short_clans_kt`, `short_supplies_kt`, `short_money_mc`).

## Панель

По умолчанию панель измеряет текущую конфигурацию series cycle-10x50:
self-play (бот за все 11 рас, Romulus отстранён), стандартный shiplist,
старт «1 планета с базой, без кораблей», 50 ходов, seed 6001-6003. Это
зафиксировано в `PanelConfig`/`CYCLE_MODE` и в `panel.json` (`mode`).

```bash
# baseline
python -m bots.arena.run_panel --seeds 6001,6002,6003 --turns 50 \
    --label baseline --out arena/analysis/panels/baseline

# candidate и парное сравнение с baseline
python -m bots.arena.run_panel --seeds 6001,6002,6003 --turns 50 \
    --label candidate --out arena/analysis/panels/candidate \
    --baseline arena/analysis/panels/baseline
```

Другой режим задаётся явно (`--opponent romulus --bot-race-count 5`,
`--shiplist`, `--planets-per-race`, `--ships-per-race`) и попадает в
`panel.json`; смешивать режимы в одном сравнении нельзя.

Панель запускает обычный `run_series` (VPA replay по умолчанию выключен:
пробам нужны RST/TRN, а не база VPA), затем считает пробы каждого матча и
складывает:

```
<out>/panel.json          label, bot_version, mode, seed -> match-id, пробы
<out>/summary.json        обычный summary серии (очки по матчам)
<out>/panel-report.json   парные дельты против --baseline
<out>/panel-report.md     те же цифры таблицами
<out>/matches/<id>/       обычные архивы матчей
<out>/series/panel-<label>/  манифест серии
```

Парность: общий seed -> одинаковый набор рас (`pick_races(seed)`), поэтому
дельты по расе сравнивают ту же расу в той же галактике. Недостающие seed
перечисляются отдельно и в дельты не попадают. Отчёт не выносит решения
«патч принят»: он показывает Δ mp, Δ opponent, Δ очков по расам и
Δ каждой пробы (mean/median, сколько seed выросло/упало/не изменилось).

### Защита от смешивания

`match_id` не содержит ни label, ни версии бота, поэтому один и тот же
архив легко переиспользовать незаметно. Панель это проверяет:

- перед прогоном: если архив по плановому match-id уже есть, а его
  `match.json.bot_version` не совпадает с текущим кодом -- ошибка;
  помогает `--force` (переиграть) или другой `--out`;
- при сборке `panel.json`: матч с `bot_version`, отличным от версии
  панели, -- ошибка; переиспользованный (`skipped=true`) архив той же
  версии -- предупреждение в `panel.json`;
- при сравнении: ошибка, если у baseline и candidate одинаковый
  `bot_version` (дельты нулевые по построению), если `bot_version` матча
  не совпадает с версией панели или если режимы панелей разные;
  отсутствие версии/режима в старом документе -- предупреждение.

## Версия кода

`match.json` теперь содержит `bot_version` -- sha256 по дереву
`vgap_bot/` (все `.py` и профили, отсортированные по относительному
пути; кэши и `.pyc` игнорируются). `match_id` не изменился: он
по-прежнему кодирует только конфигурацию. `panel.json` фиксирует
`bot_version` на момент прогона, а сравнение -- изменился ли он между
baseline и candidate.

## Реестр паттернов

`arena/analysis/patterns.json` -- машиночитаемый реестр. `id` паттерна --
каноническое имя: отчёты, пороги и сравнение панели ссылаются на него;
`aliases` нужны только чтобы сопоставить старые имена из `patterns.md`
прошлых циклов. Поля одной записи:

- `id` -- стабильный slug (по нему ссылаются отчёты);
- `title` -- короткое описание;
- `aliases` -- старые имена из `patterns.md` прошлых циклов;
- `root_mechanism` -- механизм, а не формулировка в логе;
- `probes` -- id проб из `pattern_probes`;
- `threshold` -- список `{probe, op, value}` там, где порог уже
  сформулирован в анализе; пусто, если числа нет;
- `status` -- `open` / `fixed` / `moved` / `unobserved`;
- `first_seen`, `last_verified` -- где паттерн впервые/последний раз
  проверяли (`null`, если достоверно неизвестно);
- `fixes` -- упомянутые в анализе FIX-идентификаторы.

**`fixed` означает улучшение пробы на панели до порога, а не
исчезновение строки из лога.** `unobserved` -- проба не дала наблюдений
в последнем разборе; это не доказательство фикса. `moved` -- проба
изменилась, механизм остался. Статус меняется по результату
`panel-report`, а не по переименованию причины.

## Ограничения

- Текстовые пробы (`tanker_wait_max`, `write_off_count`,
  `support_hull_idle_count`, `hiss_zero_yield_count`,
  `first_wave_empty_cargo_count`, `weak_heuristic_count`,
  `base_defence_100_count`, `idle_hold_no_reason_count`,
  `role_cooldown_hold_count`, `role_mismatch_pct`) зависят от
  формулировок бота. Они оставлены, потому что структурного сигнала для
  этих механизмов нет, но доказательством фикса может быть только
  поведенческая проба на панели.
- Пробы жизненного цикла на **старом** логе без `Decision.task`
  (`intent_owner_churn_pct`, `tanker_idle_overlap_pct`,
  `hold_with_fuel_unjustified_pct`, `preempt_to_hold_pct`,
  `rotation_same_point_pct`) тоже опираются на summary/reason/RST.
  `task_id_reuse_violations`, `tanker_pair_split_count`,
  `fuel_budget_short_pct` и `blocked_without_deadline_count` без
  структурных полей возвращают документированный default (`0`) или
  `null`/`missing`: это не доказательство отсутствия нарушения.
- В промежуточных архивах набор полей неполный: candidate-v3 пишет
  `pair_id` (`P{min}-{max}`/`P0-{min}-{max}`), но в этих архивах ещё нет
  `pair_role`, `pair_strikes`, `pending_split`, `fuel_give`/`fuel_target`
  и owner `idle`/`parking`; candidate-v2 не пишет и `pair_role`, а более
  старые -- и `pair_id`. Пробы читают расширенные ключи, когда они есть,
  и деградируют: `tanker_pair_split_count` -- к `pair_id` + фактическому
  0x0B, `tanker_idle_overlap_pct` -- к 0x0B-отдаче и idle-reason,
  `fuel_budget_short_pct`/`blocked_without_deadline_count` -- к
  бюджету/статусу. Эти числа годятся для калибровки, но не доказывают
  отсутствие разрыва пары или пересечения ролей.
- RST не содержит всех внутренних счётчиков бота; host-логи есть только
  в архивах, где их сохранили.
- `minefield_coverage_pct` и `loki_escort_pct` возвращают `null`/`missing`:
  в RST нет минных полей и координат планет, а Loki -- устройство корпуса,
  а не поле записи корабля. Доступное (минзаги, Loki-корпуса и их
  готовность, число ключевых планет) лежит в `details`; для честного
  значения нужен `XYPLAN.DAT`/shiplist или внешний
  `own_minefield_near_path`.
- Панель -- реальные матчи, поэтому в unit-тестах она не запускается:
  тестами покрыты разбор архивов, схемы и парные дельты на синтетике.
- Панель не решает, принять ли патч: она даёт цифры, решение остаётся за
  человеком/оркестратором.
