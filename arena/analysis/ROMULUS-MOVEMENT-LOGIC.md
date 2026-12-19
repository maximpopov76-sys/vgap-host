# Romulus: логика движения, топлива, маршрутизации и выбора целей (извлечено из исходников)

Документ дополняет `ROMULUS-MILITARY-LOGIC.md` (миссии/роли/дипломатия/постройка). Здесь фокус: **как** Romulus двигается, тратит/добывает топливо, строит маршрут, выбирает цель по геометрии и дальности. Только логика (не код). Якоря: `shiputil.pas`, `ships.pas`, `ship_att.pas`, `ship_def.pas`, `ship_fre.pas`, `ship_swp.pas`, `planets.pas`, `map.pas`, `vector.pas`, `shipclas.pas`, `shipstat.pas`, `hull.pas`, `turn.pas`. Пометки: **[confirmed]** — прямо видно в коде; **[strong]** — следует из нескольких мест кода; **[hypothesis]** — вероятная интерпретация/следствие.

## 1. Императив и место в ходе

- **Верхний императив движения** [strong]: корабль должен выполнить назначенную роль/задачу (атака, защита, груз, заправка, спец), не умереть от нехватки топлива/шторма/мины, и не застрять. Движение подчинено `ctask/action/mission`, а не глобальному маршрутному плану.
- **Порядок обработки в `doShips` (`ships.pas`)** [confirmed]:
  1. Разметка угроз на карте по видимым target-кораблям (`chart[c].owner = target.owner+10` для планет в радиусе `sqr(target.speed)+1`).
  2. Копия кораблей, `maxfp`, сброс `hullsupply/stasks`, `initState` (сброс состояния при смене `task`).
  3. Для каждого корабля: `checkActions` (выполнить уже назначенное действие/интерсепт/атаку) → учёт supply/task → combat fcode → установка `enemy` для видимого врага в радиусе `2*sqr(speed)+1` (только если не cloaked и есть beams) → обслуживание/роль (`shipMaintenance`, `tanker`, `teraformer`, `freighterC`, `alchemy/refinery`, money transport, transport/minelayer, `BattleGroup`, warship tiers, `Defence`, `mineSweep`) → `mines` → `IonStorm` → `warFreighter` fallback → `checkActions` ещё раз → fallback `stopped` при `action==7` → anti-stall.
  4. `runBattleGroups` в конце синхронизирует waypoint/mission членов с лидером; потом обслуживание colonise markers.
- **Связь с ролями/экономикой** [confirmed]: транспорт/фрахт выбирает цель по supply/demand; tanker/rescue обслуживает топливные нужды; военные получают цели из target DB/defense zones; колонизаторы помечают `chart.owner=2`.

## 2. Геометрия, дальность, варп

| Величина | Формула/правило | Якорь | Статус |
|---|---|---|---|
| Расстояние | `distance = sqrt(sqr(x-x2)+sqr(y-y2))` (евклид, ly) | `vector.distance` | confirmed |
| Пеленг | `calcbearing` по квадрантам, 0°=север (y вверх в расчёте), 90°=восток; `bearing_angle` защищён от `c>=1/NaN` | `vector.calcbearing` | confirmed |
| Вектор шага | `calcvector(brg,sp,rx,ry)`; для 0/90/180/270 и квадрантов; при 0 ry = -sp | `vector.calcvector` | confirmed |
| Ход на варпе | дистанция за ход = `warp^2` (`sqr(speed)`), используется везде | `shiputil`, `ship_att`, `ships` | confirmed |
| Макс. варп | задаётся как `speed:=eng` для обычного движения (двигатель корабля) | `checkActions`, многие задачи | confirmed |
| ETA/досягаемость | явного ETA нет; проверки вида `dist < speed*speed`, `round(distance)<=sqr(speed)`, или симуляция перехвата до 19 ходов | `checkActions`, `attackShip`, `distanceToIntercept` | confirmed |
| Предиктивный интерсепт | `distanceToIntercept`: симулирует до 19 ходов; цель смещается на `(px,py)` каждый ход; перехватчик идёт на текущую позицию цели с ограничением шага `min(tr,sp)`; успех при `rd<=1`; возвратный лег добавляется до `nearestOwnedWorld` финальной точки | `shiputil.distanceToIntercept` | confirmed |
| 1-ходовый короткий интерсепт | `shortIntercept`: прогноз точки цели `t.x/y + calcvector(heading, sqr(target.speed))`; если `distance(pred,ship) < speed^2` и `ourFP > targetFP` → mission 8, intercept, enemy | `ship_att.shortIntercept` | confirmed |
| Waypoint (планета) | `setWaypointP`: `dx,dy = target.x/y - x,y`; если далеко, ищет owned planet (или сам target) ближе текущего и с отклонением пеленга `<45°` (`nh>180 => 360-nh`) — один жадный hop | `shiputil.setWaypointP` | confirmed |
| Waypoint (корабль) | `setWaypointS`: если `nearestOwnedWorld(target)` ближе к цели, чем ship к цели — маршрут через эту owned planet, иначе прямо на цель (`tx-x,ty-y`) | `shiputil.setWaypointS` | confirmed |
| AttackShip геометрия | speed `sp=sqr(speed)` (hull 46 meteor: `*2`); цель предсказывается по heading/warp (`edx,edy` из `calcvector`, передаётся как `edx,0-edy`); если цель не видна — лететь к `nearestEnemyWorld` предполагаемой точки, cloak при task $40, если близко mission 4 | `shiputil.attackShip` | confirmed |
| Квирк dx/dy в attackShip | после intercept расчёта `dx := x-trunc(ix); dy := y-trunc(iy)` (комментарий "set dx,dy to intercept point"), тогда как обычный формат waypoint — `dest-current`. Возможна инверсия/особенность координатного контракта движка. | `shiputil.attackShip` | hypothesis (нужна сверка с движком waypoint) |

## 3. Топливо

| Аспект | Правило | Якорь | Статус |
|---|---|---|---|
| Расход `fuelUsage` | масса = `hull.mass + beam.mass*bcount (beam 1..10) + torp.mass*tcount (torp 1..10) + fish + fuel + colonists + supplies + tritanium + duranium + molybdenum`; `eff=engines[eng].fconsumption[sp]`; `t=(dist*mass*eff)/(sqr(sp)*100000)`; hull 46 meteor: `round(t/2)` | `shiputil.fuelUsage` | confirmed |
| Cloak fuel | при `mission==10`: `turns = trunc(dist/sqr(sp))+1`; добавка `+5*(hulls[hull].mass/100)*turns`; исключение hull 31,29 (`eff=0`) | `shiputil.fuelUsage` | confirmed |
| Обычная заправка `beamUpFuel` | считает dist как `distance(0,0,dx,dy)+(speed*speed)`; wanted = usage этого dist; если wanted<2000 то `wanted*2+10` (резерв туда+обратно+детур); не более бака; добирает нейтрий на owned planet в текущей точке до wanted | `shiputil.beamUpFuel` | confirmed |
| Аварийная `emergBeamUpFuel` | на owned planet делит `Nmined` поровну между всеми кораблями на планете (`avail div ships`), берёт min(avail, free tank) | `shiputil.emergBeamUpFuel` | confirmed |
| Проверка `fuelCheck` | если не хватает: при cloak сначала выключает cloak (mission 5) и пересчитывает; пробует меньший warp `eng..1`, где `fuelUsage(sid,temp*temp,temp)==0` => ставит этот `speed` и выходит (режим "бесплатного" хода); иначе маршрут к `nearestOwnedWorld`, mission 4 (Privateer 5 => mission 9), при недосягаемости speed 0; если бак полон но speed 0, или бак меньше needed => `action=7` и роспуск BattleGroup (`group.target=0`) | `shiputil.fuelCheck` | confirmed |
| Когда заправляемся | `checkActions` в конце: если не tanker-rescue ctask `$400` — `beamUpFuel`; затем `fuelCheck` (кроме случая action 7 и ctask $4004?) | `shiputil.checkActions` | confirmed |
| Rescue tanker | tanker (hull==`tanker(6)`) заправляется на fuel-supply planet (fill до половины/полного бака по логике), отвозит к `fuelDemand` planet; `RescueShip` ищет застрявший корабль (`speed<3`, не уже rescued, ближайший), летит к нему (action 2), отдаёт лишний fuel сверх резерва на возврат домой (`fuelUsage` до nearestOwnedWorld +20) | `ship_fre.tanker/RescueShip` | confirmed |
| Ограничение rescue | max 6 rescued id в массиве `rescue[1..6]`; tanker-роль активна при `stasks[4]<=4` | `ship_fre` | confirmed |

## 4. Маршруты, навигация, опасности

- **Action 1 (к планете)** [confirmed]: `setWaypointP` строит 1-hop waypoint через owned planet в конусе 45°; при прибытии `action=3`; если dx/dy 0 и не на планете — `action=7`; speed=eng.
- **Action 2 (к кораблю)** [confirmed]: `setWaypointS` (direct или через owned planet около цели); если дистанция до цели `< speed*speed` — mission 8 + intercept target; при совпадении позиции `action=3, mission 5`.
- **Action 4 (атака корабля)** [confirmed]: проверка diplomacy (`isEnemy`) иначе abort; `attackShip` строит предиктивный intercept + проверку roundtrip fuel; при контакте/догоне mission 8, при недоступности топлива action 7. Спец. ветка: цель на месте (`wf==0`) и Privateer 5 без fighter bays (`fbays==0`) => mission 9 tow/rob.
- **Action 5 (атака планеты)** [confirmed]: abort если планета не enemy; speed=eng; waypoint к планете; cloak (mission 10) для task $40 если хватает топлива, иначе mission 4; финальный подход (`dist <= sqr(speed)`) => mission 4; по прибытии очищает owner marker (`chart[target].owner=0`) и action 0.
- **Action 6** [confirmed]: пустой в `checkActions`; реальная синхронизация BattleGroup — в `runBattleGroups`.
- **Action 7** [confirmed]: speed 0.
- **Post-action** [confirmed]: если на owned world и mission 10 и speed 0 — снимает cloak (mission 5). Всегда fuel pipeline (`beamUpFuel` кроме tanker ctask $400, затем `fuelCheck`).
- **Re-planning / fallback** [strong]: при `action==7` после основного прохода вызывается `stopped()` (defence -> minesweep -> random/nearestOwnedWorld action 1), затем снова `checkActions`.
- **Anti-stall** [confirmed]: если `(dx==0 and dy==0) or speed==0` 5 циклов подряд и корабль не в спец-ctask ($4004 ionstorm, $4003 minesweep, $200/$400 alchemy/refinery, $10 factory, $2001 battlegroup member, $4002 tanker, 9 freighter) — сброс `ctask=0`.
- **Ion storm (`IonStorm`)** [confirmed]: если в шторме (`inStorm < 21`) — ctask $4004, action 8, mission 11, emergBeamUpFuel. Близко к краю (`ed < 3*sqr(speed)`) — боковой выход перпендикулярно heading шторма, выбирая направление, увеличивающее расстояние от центра. Глубоко внутри — против heading шторма (`+180`). После выхода — к `nearestOwnedWorld`, speed=eng; если не может дотянуть — max safe warp или stop.
- **Minefields (`mines`)** [confirmed]: в enemy minefield (не свой) и не в deliberate minesweep: если cloaked и не web и не повреждён — может продолжать; webmine+cloak -> выход; иначе mission 2 mine sweep. Обычное поле: speed 4. Web: action 1 к nearestOwnedWorld, speed 2, beamUpFuel.
- **Deliberate minesweep (`ship_swp.minesweep`)** [confirmed]: только ready, beams>=4, warship task bit, лимит `sTasks[5]`; выбирает ближайшее enemy non-web field (предпочитая врага по dipstate), входит на `radius-1`, speed 4 внутри, mission 2; если далеко — идёт через owned world. Контроль топлива: если расход до home+eng^2 +10 >= fuel — возвращается домой.
- **Gravity wells / storm fuel penalty / explicit map obstacles** [confirmed absence]: в `vector/map/shiputil` нет расчёта gravity-well fuel penalty или обхода гравитации; `map` хранит XY, кластеры, scout info. Учитываются только ion storms (`inStorm`) и minefields (`inMines`) из сообщений. Это ограничение модели, не гипотеза.

## 5. Выбор целей по расстоянию/топливу

- **Target DB / threat scan** [confirmed]: `doShips` помечает планеты рядом с видимыми вражескими кораблями. `ship_att.init` строит `attackData`: distress zones у owned worlds, ранжир по FP (<=4/14/21 => mag 1/2/3), считает ships nearby.
- **`findTargetShip`** [confirmed]: перебирает target DB; кандидат если `(ff<=maxf or em<m)` и enemy и `canTargetShip`; выбирает больший FP, при равенстве ближе. Если ближайшая owned planet к цели ближе, чем корабль к цели (`npd<td`) — ставит action 1 patrol к этой планете вместо прямой атаки. Регистрирует target в attackData (fp cap by `targatfp>targfp`).
- **`nastyShip`** [confirmed]: ищет сильную цель (`maxf=41`), но преследует только если её FP больше `maxfp` нашей расы; иначе мелкий корабль может сесть на nearestOwnedWorld к цели и minelay (`mission 3`, Crystals `mission 9`).
- **`shortIntercept`** [confirmed]: 1-ходовый, только FP-выгодный.
- **`findTargetPlanet`** [confirmed]: ближайший enemy/marked planet, не занятый уже атакой (`canAttack`); учитывает кластеры (owned+enemy clusters, ближайший от owned world в кластере). Назначает action 5.
- **`respond`** [confirmed]: defensive response к distress planet (mag/ship count), предпочитает уже начатый response.
- **Порядок выбора по классам** [confirmed]: small warship: shortIntercept → nasty → target<=0 → target<=4 → target<=fp → respond(0). medium: shortIntercept → nasty → target<=fp → planet if aggressive and fp>8 → respond(1). battlecruiser: shortIntercept → planet if groupFull/aggressive → target<=fp → target<=20 → respond(2). battleship/carrier: shortIntercept → planet (carrier fp>35/aggressive/groupFull) → target<=fp → target<=30 → respond(3).
- **Влияние топлива на выбор** [strong]: прямой pre-filter "хватит ли топлива до цели" в target selection почти отсутствует; вместо этого `attackShip`/`fuelCheck` отсекают/ломают маршрут post-factum (action 7, retreat home, speed down). Это делает выбор целей дальним, но исполнение топливо-зависимым.

## 6. Гравитация и условия карты

- **Есть** [confirmed]: XY карта (`map.pas`, `xyplan.dat`), кластеры (радиус связи <82 ly, cluster size 4..40), owner marks, scout info, minefield/storm objects из сообщений.
- **Нет явной механики** [confirmed absence]: гравитационные колодцы, стоимость fuel около звёзд/планет, дрейф, чёрные дыры, warp wells в route planner не моделируются. `fuelUsage` зависит только от dist/mass/engine/warp/cloak/meteor, не от координат карты.
- **Storm/mine условия** [confirmed]: только ion storms (`inStorm`) и minefields (`inMines`, web/normal, enemy/own) влияют на движение.

## 7. Расовые/спец-ветки движения

- **Cloak (task $40 / mission 10)** [confirmed]: повышает расход топлива (кроме hull 31,29); включается в attackShip/findTargetPlanet/Transport/nasty/minelay при возможности; снимается на owned world при остановке; fuelCheck может отключить cloak при нехватке.
- **Privateer (player 5)** [confirmed]: fuel retreat использует mission 9 вместо 4; при attack action 4 и неподвижная цель на точке, fbays==0 — mission 9 tow/rob. Спец. hulls 43/45/42 влияют на роль (из military doc).
- **Borg (6)** [confirmed]: repair в движении (mission 9, stop) при повреждении; colony freighter особая логика ассимиляции/груза.
- **Crystals (7)** [confirmed]: web mine special in defence context (`mission 9` when laying at planet); nasty small ship at planet may set mission 9.
- **Meteor hull 46** [confirmed]: fuelUsage/2; attackShip использует `sp=sqr(speed)*2`.
- **Hyperjump/tow-chunnel/grav wells** [confirmed absence]: в Romulus исходниках нет hyperjump-ветки; tow используется как mission/field (`tow`) для rob/tractor cases, не отдельный hyperspace route.

## 8. Обратная связь и адаптивность

- **Fuel shortage** [confirmed]: снижение warp до no-fuel-per-turn; иначе retreat к nearestOwnedWorld; при невозможности action 7 / stop.
- **Target unreachable / no fuel for intercept** [confirmed]: `attackShip` при `fuelUsage(rtd)>fuel` делает waypoint к `wf` и action 7. (Квирк повторного использования `wf` см. §2.)
- **Threat change** [strong]: `enemy` пересчитывается каждый цикл для ближайших видимых целей; shortIntercept может мгновенно перехватить выгодную цель; defence/minesweep/response используют текущие DB/messages.
- **No-path / stuck** [confirmed]: `action==7` => `stopped()` fallback; anti-stall 5 циклов сбрасывает ctask.
- **Group movement** [confirmed]: члены BattleGroup (action 6, ctask $2001) едут к лидеру; при `atShip` копируют `dx,dy,enemy,mission,intercept,speed` лидера. Неклоакер не копирует cloak mission. Лидер после disband/fuel issue может обнулить group target.
- **Emergency refuel** [confirmed]: emergBeamUpFuel в attackShip перед fuel check; в ion storm; tanker/rescue цепочка.

## 9. Сильные и слабые стороны (evidence)

| Сторона | Почему так | Evidence |
|---|---|---|
| Сильная: fuel-aware fallback | Пытается снизить warp до нулевого расхода, потом ищет owned world, потом стоп/action 7 | `fuelCheck` |
| Сильная: маршрут через свои планеты | `setWaypointP/S` уменьшают риск уйти в пустоту без дозаправки | `setWaypointP`, `setWaypointS` |
| Сильная: tanker/rescue | отдельная логистика топлива и спасение stuck ships | `ship_fre.tanker/RescueShip` |
| Сильная: уклонение от шторма/мин | явные процедуры выхода из ion storm и mine sweep/web avoidance | `IonStorm`, `mines`, `ship_swp` |
| Сильная: предиктивный + короткий перехват | 1-turn opportunistic intercept и multi-turn intercept estimate с return leg | `shortIntercept`, `distanceToIntercept` |
| Слабая: локальный greedy routing | один hop по углу 45°, без глобального path planner/учёта нескольких опасностей | `setWaypointP` |
| Слабая: нет глобального ETA/fuel planner | цель выбирается почти без fuel pre-check; fuel failure ловится позже | `findTargetShip` vs `attackShip/fuelCheck` |
| Слабая: ограниченная адаптация route | при невозможности часто action 7/stop/nearestOwnedWorld, без альтернативных путей | `attackShip`, `fuelCheck` |
| Слабая: координация групп простая | только копирование состояния лидера при физической встрече | `runBattleGroups/syncShip` |
| Риск/quirk: attackShip waypoint | `dx=x-ix` и reuse `wf` при fuel fail выглядят подозрительно; поведение зависит от контракта движка | `shiputil.attackShip` | 

## 10. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/пороги | Якоря |
|---|---|---|---|
| Дойти до роли-цели | Выбрать waypoint, выдержать варп, прибыть | action 1/2/5/6; speed обычно `eng`; прибытие => action 3/0; planet hop 45°; ship waypoint direct/через owned near target | `checkActions`, `setWaypointP/S` |
| Не кончиться топливо | Оценить расход, добрать, снизить скорость, уйти домой | `fuelUsage`; reserve `2*usage+10` при <2000; cloak surcharge; no-fuel warp scan; retreat nearestOwnedWorld; action 7/disband | `fuelUsage`, `beamUpFuel`, `fuelCheck` |
| Обеспечить логистику топлива | Tanker delivery, rescue stuck ship | tanker hull, stasks[4]<=4; fuelDemand/bestFuelSupply; rescue speed<3, max 6 ids, give spare fuel over home reserve+20 | `ship_fre` |
| Перехватить/атаковать | Предсказать точку, оценить roundtrip, выбрать intercept/planet patrol | shortIntercept 1 turn & FP advantage; distanceToIntercept <=19 turns + return; mission 8 close; if fuel low action 7 | `shortIntercept`, `attackShip`, `distanceToIntercept` |
| Выжить в опасной среде | Выйти из шторма, не погибнуть в минном поле, тралить | storm: action 8/mission 11, lateral/anti-heading escape; mines: speed 4 sweep, web retreat speed 2; minesweep task $4003 | `IonStorm`, `mines`, `ship_swp` |
| Не застрять | Fallback и anti-stall | action 7 => stopped(); 5 idle cycles => ctask reset (кроме спец-ctask) | `ships.doShips`, `stopped` |

## Ключевые формулы/константы (сводка)

- `dist = sqrt((x-x2)^2 + (y-y2)^2)`.
- Ход варпа `w`: `w^2` ly/turn.
- Fuel mass: hull + beams*tcountMass + torps*tcountMass + fish + fuel + colonists + supplies + tri + dur + mol.
- Fuel: `t=(dist*mass*engine.fconsumption[warp])/(warp^2*100000)`, meteor hull46 `/2`.
- Cloak extra: `+5*(hull.mass/100)* (trunc(dist/warp^2)+1)`, кроме hull 31/29.
- Beam-up reserve: `wanted = usage(dist=|dx,dy|+warp^2, warp)`; if `<2000` then `wanted*2+10`.
- Route hop: owned planet candidate, `dist < sd`, `|bearingDelta| < 45°`.
- Intercept sim: max 19 turns, stop at `rd<=1`, fail => 4000; +return leg to nearestOwnedWorld.
- Short intercept: `distance(predTargetXY, ship) < speed^2` и `myFP > targetFP`.
- Defense/scan radii: enemy marker around target `sqr(target.speed)+1`; ship enemy scan `2*sqr(speed)+1`; respond proximity 150 ly.
- Minesweep: beams>=4, speed 4 in field, speed 2 web retreat.
- Anti-stall: 5 cycles.

## Связь с `ROMULUS-MILITARY-LOGIC.md`

Военный документ описывает роли/миссии/дипломатию/постройку. Этот документ фиксирует нижний уровень исполнения: геометрия waypoint/intercept, формула топлива, fuel-fallback, storm/mine navigation, distance/fuel влияние на target execution. Вместе они дают полный цикл: **роль/цель -> маршрут/варп -> проверка топлива/опасностей -> действие/перехват -> fallback**.

## Приложение A. Action/mission-коды, важные для движения

| Код | Тип | Смысл для движения/топлива | Якорь |
|---|---|---|---|
| action 1 | nav | Идти к планете; waypoint hop через owned planet (45°) | `checkActions`, `setWaypointP` |
| action 2 | nav | Идти к кораблю; direct/через owned near target; близко => intercept | `checkActions`, `setWaypointS` |
| action 3 | state | Прибыл/ожидание загрузки-разгрузки | `checkActions` |
| action 4 | combat nav | Атака корабля через `attackShip` (predictive intercept + fuel gate) | `checkActions`, `attackShip` |
| action 5 | combat nav | Атака планеты (enemy check, cloak option, final mission 4) | `checkActions` |
| action 6 | group | Член BattleGroup; реальное движение копируется в `runBattleGroups` | `BattleGroup`, `runBattleGroups` |
| action 7 | fail/stop | Нет пути/топлива/не выполнено; speed 0 | `checkActions`, `fuelCheck` |
| action 8 | special | Ion storm escape state | `IonStorm` |
| mission 2 | movement | Minesweep/безопасное движение/патруль | defence/mines/sweep |
| mission 4 | risk/fuel | Kill/финальная атака/топливный режим | fuelCheck/attack planet |
| mission 5 | idle/normal | Снятие cloak/обычный режим | fuelCheck/post-action |
| mission 8 | intercept | Перехват цели (`intercept=id`, `enemy=owner`) | shortIntercept/attackShip/action 2 |
| mission 9 | special | Privateer rob/tow; Borg repair; Crystal special | race branches |
| mission 10 | cloak | Скрытое движение; дороже по топливу | cloak tasks |
| mission 11 | fuel emergency | Beam up fuel в ion storm | `IonStorm` |

## Приложение B. Подтверждённые пороги/эвристики (якоря)

| Порог/правило | Значение | Якорь |
|---|---:|---|
| Конус waypoint-hop | `< 45°` от bearing на цель | `setWaypointP` |
| Симуляция intercept | до 19 ходов; успех `rd<=1`; fail `4000` | `distanceToIntercept` |
| Возвратный лег intercept | от финальной точки до `nearestOwnedWorld` | `distanceToIntercept` |
| Short intercept | `< speed^2` до прогнозной точки и `myFP > targetFP` | `shortIntercept` |
| AttackShip close intercept | `b < sp`, где `sp=sqr(speed)` (meteor x2) | `attackShip` |
| AttackShip fuel fail | `fuelUsage(rtd,speed) > fuel` => waypoint + action 7 | `attackShip` |
| Fuel reserve (beamUpFuel) | если usage<2000: `usage*2+10`; dist = `|dx,dy| + speed^2` | `beamUpFuel` |
| Cloak fuel add-on | `+5*(hull.mass/100)*turns`, turns=`trunc(dist/sqr(sp))+1`, кроме hull 31/29 | `fuelUsage` |
| No-fuel warp scan | ищет max `temp` (от eng вниз) с `fuelUsage(temp*temp,temp)==0` | `fuelCheck` |
| Mine sweep speed | обычное поле speed 4; web retreat speed 2 | `mines` |
| Minesweeper criteria | beams>=4, warship task bit, лимит `sTasks[5]` | `ship_swp.minesweep` |
| Ion storm edge manoeuvre | edge если `ed < 3*sqr(speed)`; иначе курс против heading шторма | `IonStorm` |
| Enemy scan radius (doShips) | видимый enemy в `2*sqr(speed)+1` => `enemy=owner` (если не cloak и beams>0) | `doShips` |
| Threat mark radius | планеты в `sqr(target.speed)+1` от target | `doShips` |
| Anti-stall | 5 циклов без движения/скорости и не спец-ctask => `ctask=0` | `doShips` |
| Rescue tanker | цель: корабль со `speed<3`; резерв возврата `fuelUsage(homeDist,eng)+20`; max 6 rescue ids | `ship_fre.RescueShip` |
| Tanker role limit | `stasks[4] <= 4` активных tanker jobs | `ship_fre.tanker` |

## Приложение C. Наблюдения/гипотезы (требуют осторожности)

- **[hypothesis] Инверсия dx/dy в `attackShip`:** код пишет `dx := x-trunc(ix); dy := y-trunc(iy)` после расчёта intercept, хотя остальные waypoint-ы используют `dest-current`. Без проверки контракта движка интерпретировать как баг нельзя; но это явное отличие от общего паттерна.
- **[hypothesis] Reuse `wf` при fuel fail в `attackShip`:** в одной ветке `wf` хранит warp цели, в другой — planet id; при fuel fail вызывается `setWaypointP(...,wf)` с текущим `wf`. Возможен артефакт переиспользования переменной.
- **[strong] "Глобальной" навигации нет:** путь не планируется как граф; решения локальные (текущий target + nearestOwnedWorld + один bearing-hop).
- **[confirmed absence] Нет gravity-well routing:** только storms/mines/ownership; fuel cost от terrain/гравитации не моделируется.
- **[evidence context] Пробы:** `19_dec_PROBES.md`/`PROBE100...` дают внешние метрики матчей Romulus/The Q, но не содержат трассировки внутренних waypoint/fuel решений; поэтому этот отчёт опирается на код как первичный источник.

## Приложение D. Мини-карта исполнения (один корабль за цикл)

1. `checkActions` — попытка выполнить уже заданный action (может выставить mission/intercept/speed/waypoint).
2. Role logic — может переопределить `ctask/action/target/mission`.
3. Hazards — `mines`/`IonStorm` могут перебить mission/speed/waypoint.
4. `checkActions` — финальная нормализация действия.
5. Fuel pipeline внутри `checkActions` — `beamUpFuel` (если не tanker $400) → `fuelCheck` (speed down / retreat / action 7).
6. Fallback — `stopped()` при action 7; anti-stall при 5 пустых циклах.
7. Конец хода — `runBattleGroups` копирует состояние лидера членам, уже находящимся на одной клетке.

Итог: Romulus — реактивный диспетчер ролей с жёсткой топливной безопасностью и простыми геометрическими эвристиками, а не планировщик маршрутов.
