# Romulus: логика военного флота (извлечено из исходников)

Документ фиксирует **логику** (не реализацию) военного контура Romulus по `bots/tournament/romulus-native/src/`. Цель — сравнение с The Q, не портирование. Экономика/колонизация описаны в `ROMULUS-ECONOMY-LOGIC.md`; здесь они упомянуты только на стыках.

Источники: `bases.pas`, `shipclas.pas`, `ships.pas`, `shiputil.pas`, `ship_att.pas`, `ship_def.pas`, `ship_swp.pas`, `ship_fre.pas`, `shipstat.pas`, `diplo.pas`, `targdb.pas`, `messages.pas`, `rst.pas`, `turn.pas`, `hull.pas`, `parts.pas`, `map.pas` (по вызовам). Эмпирика: `19_dec_PROBES.md` (проба 2, seed 1001, 50 ходов, std) — Romulus 4 расы: 39.2 планеты, 10.8 баз, 32.0 корабля, 10.8 военных, 20.5 фрахтовщиков, score 7433.

## 1. Верхнеуровневый военный императив

**Императив:** построить экономически обеспеченный, расово-профилированный флот, удерживать/заминировать границы, реагировать на ближайшие угрозы и истощать врага локальными атаками; планетарный захват — вторичен и в коде фактически ослаблен.

- **Связь с экономикой (якорь):** строительство идёт только на базе и только при тех/ресурсных воротах (`buildShip`: требует `Etech>=5, Htech>=3, Wtech>2`; проверка `canBuild` по T/D/M/credits; при дефиците минералов/кредита торпы/истребители ограничиваются `resourceState`). `shipLimit` поднимается, когда база уже строит ненужный hull (`buildhull>0` и demand по его supply-коду <=0) — сигнал "лимит достигнут", после чего база может достраивать/выбирать из склада и `resourceState` разрешает немного производства даже при бедности.
- **Приоритет экономики над войной в выборе корпуса:** `chooseHull` выбирает лучший военный (2..8), но special (10) приоритетнее обычного военного только при наличии; **фрахтовики (1, затем 0) перебивают военные**; алхимия (9) — наивысший приоритет (`bases.pas:chooseHull`).
- **Спрос (`hulldemand[0..9]`):** 0 colony freighter,1 large freighter,2 small warship,3 med warship/cruiser,4 BC,5 BS,6 factory ship,7 light carrier,8 heavy carrier,9 alchemy/refinery. База: `d[0]=5` (`13` если `turn<50`), `d[2]=1`, `d[1]=2+nworlds div 25`; +`d[3]+=sLimits[1]-stasks[1]` при активных целях и нехватке минзаградителей; `d[6]=6` для рас >8; `d[9]+=2` за каждую tech10-базу. Затем `fleetModifier` и вычитание `hullsupply` (`doBases`).
- **FleetModifier (фаза/раса):** если `turnNumber>15` или есть цели (`targetCount>0`) — добавить военный спрос пропорционально `ew=(nworlds div 25)+1`: `+2*ew` лёгких, `+7*ew` крейсеров, `+6*ew` BC, `+3*ew` BS, `+5*ew` лёгких carriers, `+3*ew` тяжёлых carriers. Далее расовая конверсия (см. §8). При отсутствии tech10-баз (`hulldemand[9]==0 && hullsupply[9]==0`) Fed/Lizard/Rom/Kling дополнительно конвертируют высокотех-войну в доступные классы.
- **Оборона/агрессия:** `diplo.setLimits(state)` задаёт лимиты minelayers/transport/defenders. Состояние выбирается по `att` = сумме `rBFP` врагов (`scoreEffect`): `att>200 -> slight defense (3)`, `att>400 -> aggressive stance (2)`, `att<-200 -> slight defense? (3)`, `att<-400 -> defense (1)`; при отсутствии войн (`ch==0`) — принудительно defense; при `warready<35` — запрос ceasefire. Флаг `aggressive: boolean` объявлен (`diplo.pas`) но **нигде не устанавливается** (`aggressive :=` отсутствует) — ветки атаки планет, зависящие от него, фактически мертвы (гипотеза: по умолчанию false в Pascal). Уверенность: высокая по коду, поведение — гипотеза.
- **Дипломатия как военный вход:** отношения (`isEnemy/intendWar/attitude/dipstate/sLimits`) определяют цели, отклик, minelaying/defense priorities и запросы мира/помощи.

## 2. Классы/роли кораблей и назначение

Класс/задача вычисляются в `shipclas.getshipclass` из `hullspec`+массы/огневой мощи (`getfirepower = beams + 2*tubes + 3*bays`).

| Класс (class) | Критерий (упрощ.) | task-бит | Военная роль |
|---|---|---:|---|
| 0 freighter/scout | нет оружия/бays/tubes/beams | 0 | груз/колония/скаут/деньги |
| 1 small warship | mass>79, слабый/малый | $1 | перехват/рейд по слабым/фрахтам, деф/свип вспом. |
| 2 med warship/cruiser | mass>149 или fp*mass>1080; слабые fp<8 понижаются до 1 | $2 | основной hunter-killer |
| 3 battlecruiser | mass>179 | $4 | лидер/удар, может вести BG |
| 4 battleship | mass>390 и fp>19 | $8 | тяжёлый удар/осада, BG |
| 8 factory/transport carrier | carrier, fp<=14 | $1 (+$10 если cargo>99) | производство истребителей/транспорт |
| 9 light carrier | carrier, fp>14 | $4 | carrier-удар |
| 10 medium carrier | carrier, fp>19 и mass>170 | $4 | carrier-удар |
| 11 heavy carrier | carrier, fp>27 | $8 | тяжёлый carrier/осада |

Доп. биты task: `$20` transport (cargo>150 и class<3), `$100` minelayer (tubes>0 и cargo>99 и class<4), `$40` cloaker (по hull id), `$80` teraformer (8/3/64), `$800` special (41/39/69/7/42), `$200` alchemy (hull 105), `$400` refinery (104, 97 закомментирован как shareware), `$10` fighter factory (class 8 и cargo>99). Hull 46 (Meteor) учитывается особо в fuel/intercept.

`getSupplyCode` маппит hull в категорию спроса 0..9/10 (freighter small/large, small/med/BC/BS, factory, light/heavy carrier, alchemy/refinery, special/прочее). `bestPerClass` выбирает hull по максимуму `eff = firepower*mass` при ограничениях tech/cost/T/D/M/не hull 104/105.

Специализированные селекторы (`shipclas`): `bestFhunter` (class 1), `bestCruiser` (2), `BattleCruiser` (3), `BattleShip` (4), `lightCarrier` (9), `heavyCarrier` (11), `factory` (8), `colonyFreighter` (class 0, cargo==200), `supplyFreighter` (class 0, max cargo>200), `tanker` (max fuelTank/mass, tech<=6), `sweeper` (class 1/2, max beams, при равенстве дешевле), `layer` (task $100, max cargo, +100 бонус cloaker).

## 3. Постройка на базе (`bases.pas`)

- **Цикл `doBases`:** initBase; считает demand; копирует базы; `FleetModifier`; корректирует demand на `hullsupply`; для каждой базы: грузит fighters на carriers, продаёт supplies >10000, решает `devel` если любой tech<6; апгрейдит tech пока хватает кредитов (`upgradeTech`: +1 за `tech*100`, до tech>5); если не devel — `loadTorps/loadSupplies`; если `Etech>=5,Htech>=3,Wtech>2` — `buildShip`; если не devel — строит fighters до упора; `fixShips`; Fed refit на tech10 (engine/weapon); строит defense posts до 200 (лимит по ресурсам/resourceState); ставит mission 6 (5 если повреждена); затем `recycle`.
- **resourceState(p):** 0 богато; 1 если какой-то минерал <500; 2 если <300; 3 если <100; при `shipLimit` cap до <=2. Влияет на buildFighter (60/5/2/0) и loadTorps (нет/ +5/+20/полный).
- **Строительство hull (`buildShip`):** не строить в ионном шторме (`inStorm<21` выход). Бюджет = credits-150. Если уже строится hull: при несоответствии demand может отменить (кроме teraformer при stasks[2]<6, special, tanker при stasks[4]<3); иначе `dec(hulldemand[cl])` и продолжить. Иначе выбирает `chooseHull`. Если не выбран — берёт первый hull из `Hstore` (с ограничениями по teraformer/tanker). Не строить factory (cl=6) если fighters>40 на базе. Считает стоимость hull+двигатели+beams+tubes с учётом склада (H/E/B/TStore), берёт лучший engine/beam/tube по tech/стоимости; у Privateer cloaker получает `getKillBeam` вместо `getBestBeam`. Списывает ресурсы, выставляет buildhull/компоненты.
- **Очередь `chooseHull`:** считает кандидатов по demand (0..9) + special (10) + alchemyNeeded(только tech=10). Фильтрует canBuild; на tech>6 отбрасывает hull с tech<7. Выбирает лучший военный из 2..8, затем special (если есть), затем freighter 1, затем colony 0, затем alchemy 9. На tech>6 финальный hull с tech<7 отбрасывается.
- **checkSpecialShips (приоритет внутри special):** fighter hunter если stasks[6]<2 и hullcount<3. До turn 20 — стоп. Tanker до 4. Если лучший cruiser не умеет minelay (`task&$100`) — строить minelayer (до slimits[1]). Если minesweeper имеет больше beams чем лучший cruiser — строить sweeper (до slimits[5]), иначе `inc(hulldemand[3])`. Terraformers: Bohemian (3) Fed до 7/stasks<6; Eros (8) Fed до 3/stasks<6, Lizard до 3; Onyx (64) до 3. Privateer: dwarfstar 43 до slimits[0], torp boat 45 до 6 при hulldemand[2]>0. Fed tech>6: Thor 11 до 10 при hulldemand[3], Missouri 13 до 6 при hulldemand[5]. Lady Royal 42 до 3. Cobol 96 до 5. SSD 69 до 6. При shipLimit/tech<=6 fallback по расе (Rom/Kling/Fed/Liz/Borg -> bestCruiser; Priv -> bestFhunter; Crystal -> BattleCruiser; Empire -> SSD 69; Rebels/Robots/Colonies -> lightCarrier).
- **Загрузка/боеготовка базы:** `loadFighters` — балансирует: грузит carriers (кроме factory-task carrier) до loadout+15, выгружает factory carriers на базу до 60. `loadTorps` — держит торпы у военных кораблей по loadout (carriers не грузит торпами как боезапас), учитывает resourceState; при нехватке торп на базе может строить торпы (стоимость по torp spec) если Ttech достаточен. `loadSupplies` — подкидывает supplies до 50 кораблям с tubes/повреждением. `fixShips` — ставит `op=1, opid` для повреждённых на базе. `engineRefit/weaponRefit` (Fed, tech10): держит запас transwarp engines (9) / heavy phasers (10) и помечает корабли на базе для refit (speed=0, mission=9).
- **Recycle (`bases.pas:recycle`):** оценка устаревания для не-special/не-tech>6/не-teraformer/не-alchemy/refinery/special-task и неактивных критичных ctask. Score: +100*(6-engTech) если eng<6; +10*(6-(beamTech+1)) если beams и beamTech+1<6; +50*(6-(torpTech+1)) если tubes и torpTech+1<6; hull 16 (MDSF) -> score 1; если score>0 добавить `age*10`. `score>500` => scrap: mission 6, ctask $FFFF, speed=eng, target nearestOwnedWorld, `checkActions`.

## 4. Вооружение / боеготовность кораблей

- **loadout:** torp-корабли: base 20, multiplier по class (0:0,1:6,2:8,3:10,4:12), `max(tubes*mult,10)`. Carrier: base 20, multiplier по class (8:0,9:10,10:15,11:16), `max(bays*mult,30)`.
- **shipMaintenance:** игнор freighter (task 0). Повреждение -> ctask $1000, action to nearestBase, mission 15 (unload+?) при damage>50 иначе mission 5; после ремонта выгружает и освобождает. Borg (player 6): повреждённый саморемонт на месте (speed 0, mission 9). Не грузит ordnance на tankers (`hull==tanker(6)`), factory ships (task $10) и при уже достаточном боезапасе. Carrier: хочет `min(loadout, cargo-us) - fbays*3`; обычный torp-ship: `< loadout/2` при наличии tubes. Идёт на `bestBase` по torp tech, fallback nearestBase; Rebels/Colonies могут включить `lfm`/mission 9 для производства fighters.
- **Fighter factory (`FighterFactory`):** только расы >8; если есть свободный cargo>9 — mission 9 (build fighters), tow 11, fcode `lfm`, action к nearestOwnedWorld; иначе target = fighterDemand. Не перехватывает танкер-режим.
- **Alchemy/Refinery:** alchemy (task $200) — ездит на базу, mission 15, unload. Refinery ($400) — mission 2, на базе грузит supplies/ минералы (T/D/M при >1500/1500/1200), сливает лишний fuel на планету; ограничения по supplies.
- **Топливо:** `fuelUsage` учитывает массу (hull+beams+tubes+fish+fuel+cargo), engine consumption table, meteor hull 46 x0.5; cloaking добавляет `5*(hull.mass/100)` за ход (кроме hull 31,29). `beamUpFuel` берёт fuel для туда+запаса. `emergBeamUpFuel` делит доступный нейтрий поровну между кораблями на планете. `fuelCheck` снижает скорость до минимальной no-fuel-per-turn при возможности, иначе уходит на ближайший owned world (mission 4, privateer 9), при невозможности/полном баке ставит action 7.

## 5. Назначения / цели / миссии (`ships.pas`, `ship_att/def/swp/util`)

**Главный цикл `doShips`:** помечает планеты под угрозой по видимым enemy targets; считает `maxfp`; инициализирует hullsupply/stasks. Для каждого корабля: `initState` (сброс при смене task), `checkActions` (выполнить текущую навигацию/атаки/перехват), учёт supply, combat fcode (`getCombatFcode` по class), установка `enemy` для видимого врага в радиусе `2*warp^2+1` (если не cloaked и есть beams). Далее приоритеты задач:

1. `shipMaintenance` (ремонт/боезапас).
2. `tanker` (fuel logistics/rescue) — перехватывает tanker hull.
3. Terraformer, freighter (task 0), fighter factory, alchemy, refinery.
4. Money transport для малого warship если `stasks[6]<2`.
5. Special war ops: Lizard transport до других? (код: `if task $20 and player=2 then transport`; затем minelayer; затем transport для не-Lizard) — фактически Lizard transport приоритетнее minelaying.
6. Warships: `BattleGroup` (присоединение), Battleship, BattleCruiser, medWarship, smallWarship.
7. `Defence` (лимитированный), `mineSweep` (deliberate).
8. `mines` (аварийное уклонение/свип в поле), `IonStorm`.
9. Если готов и warship idle — `warFreighter` (разгрузиться и вернуться к войне; если целей нет — colony freighter, ctask 9).

Post: `runBattleGroups` синхронизирует группы; сброс "colonise markers" (`chart.owner==2`) при накоплении; anti-stall: если 5 циклов без движения и не спец-ctask — сброс ctask.

**Действия (`shiputil.checkActions`):** 1 — waypoint к планете (по цепочке owned worlds), по прибытии action=3. 2 — к кораблю; близко -> mission 8 intercept. 4 — `attackShip`: предиктивный intercept по heading/speed цели, расчёт roundtrip distance; если близко — mission 8 + intercept + enemy; cloak для cloakers; если не хватает топлива — уходит к планете, action 7. Особый Privateer (fbays=0, player 5) при контакте с неподвижной целью: mission 9 tow/rob behaviour. 5 — атака планеты: если цель не enemy — abort; идёт к планете, cloak по возможности, mission 4 в конце; по прибытии очищает маркер (не выгружает войска явно здесь). 6 — battle group (пустой обработчик, синхронизирует runBattleGroups). 7 — стоп.

**Выбор целей атаки (`ship_att`):**
- `findTargetShip`: ищет enemy target из targdb с `ff<=maxf` или меньшая масса; предпочитает больший firepower, при равенстве ближе; если ближе своя планета к цели — ставит patrol к планете (action 1) вместо прямого intercept. Регистрирует атаку в `attackData` (не дублировать чрезмерную атаку).
- `nastyShip`: берёт сильнейшую цель (maxf 41), но отказывается если её FP < maxfp нашего флота (т.е. не "nasty" относительно нас). Cloaker клоачится. Слабый атакующий (fp<8) вместо прямой атаки идёт к ближайшей своей планете к цели и ставит mine mission (3) / Crystal mission 9.
- `shortIntercept`: если за 1 ход можно догнать (расстояние до прогнозируемой точки <= warp^2) и наш FP > FP цели — немедленно mission 8 intercept.
- `findTargetPlanet`: ближайшая помеченная enemy world (`chart.owner==3` или enemy) без уже назначенной атаки; или ближайшая enemy planet в собственном кластере с врагом. Ставит action 5.
- `respond`: реагирует на "distress" (свой мир + рядом enemy targets в радиусе 150 от home world). Не дублирует, если уже в зоне/на задаче.

**Поведение по классам:**
- Small warship ($1): shortIntercept -> nasty -> targetShip(0,4,fp) -> respond(0). Иначе к nearestOwnedWorld.
- Med warship ($2): shortIntercept -> если уже назначен target/planet — продолжить -> nasty -> targetShip(fp) -> если `aggressive && fp>8` planet attack -> respond(1).
- BattleCruiser ($4): формирует BG размер 2 если carrier. shortIntercept если не идёт на планету. Продолжает назначенную цель. Приоритет: full BG -> planet; `aggressive` -> planet; targetShip(fp,20); respond(2).
- Battleship ($8): BG 6 для carrier, иначе 4. Аналогично BC; carrier fp>35 может атаковать планету; `aggressive` -> planet; full BG -> planet; targetShip(fp,30); respond(3).
- Transport ($20): только если лимит stasks[0] не превышен; у рас 2..5 обычно только cloaker transports (`not $40` -> exit). Цикл: взять колонистов с colony supply world, при полном грузе найти target planet (`findTargetPlanet`), клоачиться и лететь; на месте выгрузить colonists через unloadtoP (без захвата логики в коде корабля кроме выгрузки). Lizard получает больший лимит.

**Battle groups (`ships.pas`):** `BattleGroup` присоединяет свободный ship к rally group (action 6). `runBattleGroups` копирует waypoint/mission/intercept/enemy/speed от лидера только когда член физически `atShip` с лидером; наращивает group fp/ships[10] count; неклоакеры не копируют cloak mission (сбрасывается в 2). Лидер с полной группой не делает minelay/defend (`groupFull`).

**Mines/ion storms:** в minefield (enemy, не web при cloak) — mission 2 sweep, speed 4 в обычном поле; web mine -> action к home, speed 2, beamUpFuel. `minesweep` (deliberate, ctask $4003): только warships с beams>=4, при лимите sLimits[5]; ищет ближайшее enemy minefield (предпочитая поля у enemy dipstate), летит внутрь radius-1, mission 2, speed 4 в поле; если далеко/ближе планета — через planet. Ion storm: выйти из радиуса (манёвр по heading+90/против шторма), mission 11 beam fuel, при выходе — домой.

## 6. Оборона / огневая мощь

- **Базовая/планетарная оборона:** базы строят defense posts до 200 при ресурсах (`doBases`), mission 6 (5 при damage). `planet.defposts`/starbase defense есть в данных; прямой код распределения наземной обороны вне этого фрагмента не выделен.
- **Defense task (`ship_def.Defence`, ctask $4000):** лимит `sLimits[3]` (доля флота, по умолчанию 10%, defensive 33%, aggressive 5% и т.д.). Не для battleships с task $8. Выбирает defense zone (`pickDefZone`) — предпочитает зону с недобором кораблей, иначе ближайшую/наименее прикрытую. Патрулирует/встаёт (mission 2 sweep). Атакует enemy target в радиусе `3*eng^2+1`.
- **Mine laying (`MineLayer`, ctask $100):** лимит `sLimits[1]`. Не для full battle group leader. Cloaker клоачится и beamUpFuel. Выбирает mine zone (`pickMineZone`) по радиусу/дистанции; по прибытии mission 3 (lay mines), Crystal player 7 — mission 9; `flagMineZone` увеличивает radius marker.
- **Defense zones (`ship_def.init`):** строятся из существующих своих minefields, затем enemy db targets, затем intendWar targets, затем остальных db targets, затем humanoid owned worlds. Зона не ближе 70ly к существующей.
- **Threat detection:** `diplo` считает border firepower balance (`rBFP`) и minefield indicator (`rMFI`) по границе (ближайшие owned border worlds, enemy ships в 200ly, свои ships в 200ly). `targdb` хранит до 500 целей, обновляет подтверждённые (первые 50 RST targets) и догружает hull для догадок. `messages.processVCR` (не раскрыт здесь) обновляет attacked/relations; `attacked[i]` заставляет перейти к войне и attitude=1500.

## 7. Дипломатия/отношения в военной логике (`diplo.pas`, `messages.pas`)

- **Состояния:** 0 no contact, 1 ceasefire, 2 peace, 3 war. `isEnemy`: dipstate 0 or 3. `intendWar`: attitude>650 или border firepower врага `rBFP[r] < 50`.
- **Контакт:** теряется если нет видимых targets и нет чужих миров ближе 300ly; тогда состояние/attitude/offer/accept сбрасываются.
- **Attitude изменения:** атака (`attacked`) => война/1500. Ceasefire дает +10/turn. Score/strength сравнения +/-5..10. Территория: чужие в наших кластерах повышают attitude пропорционально размеру кластера; свои планеты под чужими minefields +5; чужие warships внутри нашего радиуса (между нами и ближайшим чужим) +firepower. Large-enemy check снижает attitude к прочим, если воюем с более сильным.
- **Решения:** `setLimits` по оборон/агресс. контексту (defense/aggressive/slight). `makeOffers`: любит (attitude<300) -> peace offer; attitude>750 and ceasefire -> war; attitude>650, no war, no other wars, `rBFP>30` -> объявить войну. `askCeaseFire` при warready<35. `checkOffers` принимает ceasefire/peace/assist по условиям. `askAssistance` при слабости против текущего врага.
- **Военная готовность:** `warready = readyWarships / warships * 100`; warship = task is warship; ready если не repair/load ordnance/ionstorm/tanker special ctask.

## 8. Расовые ветки

| Раса (player) | Военные особенности в коде |
|---|---|
| 1 Fed | FleetModifier: BS += heavyCarrier; heavyCarrier=0; small/3 conv to cruiser/BC; без tech10 — cruiser+=BC+BS+lightCarrier. Special: Bohemian/Eros terraformers, Thor(11)/Missouri(13) при tech>6. Tech10 refit engines/beam10 на базе. Cruiser-preference fallback. |
| 2 Lizard | FleetModifier: heavy carriers -> BS, cruiser перераспределение в med/BS, BC=0; без tech10 — med+=BS+lightCarrier. Транспортный лимит 14 (агр 20, обор 3). Transport приоритетнее minelaying. Eros teraformer. |
| 3 Bird / 4 Kling | FleetModifier: BS+=heavyCarrier, heavyCarrier=0; без tech10 Bird: med+=BS, lightCarrier+=BC; Kling: med+=BS. Fallback bestCruiser. |
| 5 Privateer | FleetModifier: лёгкие/крейсера/BC конвертируются в small+lightCarrier, BS/BC/8 heavy обнулены. Cloaker получает kill beams (`getKillBeam`). MBR вместо cruiser для minelayer/sweeper heuristics. Special: dwarfstar 43, torpedo boat 45, Lady Royal 42. Mission 9 (rob/tow special) в intercept/contact cases; при атаке неподвижной цели с fbays==0 mission 9. |
| 6 Borg | FleetModifier: med+=BC; BS+=lightCarrier/2; heavy+=lightCarrier/2; BC/lightCarrier=0. Self-repair в shipMaintenance (mission 9). Colony freighters особая логика: сбор гуманоидов с планет без базы, мелкие выгрузки (14 supplies/1 clan), ищут humanoid no-base. |
| 7 Crystal | FleetModifier: med/2 в small и BC, med=0; BS+=lightCarrier, lightCarrier=0. Minelaying использует mission 9 (web mine laying context) и при ожидании у планеты. Terraformer Onyx (64), tt=100. |
| 8 Empire | FleetModifier: lightCarrier поглощает small/BC/BS. Special: Super Star Destroyer 69. Fallback build 69. |
| 9 Robots | FleetModifier: почти всё в heavyCarrier. Fallback lightCarrier. |
| 10 Rebels / 11 Colonies | FleetModifier: small+=med; med=BC/2; lightCarrier+=BC/2; heavy+=BS; BC/BS=0. Factory ships active (`hulldemand[6]=6`, fighter factory routine). `lfm`/build fighters mission 9 при загрузке. Fallback lightCarrier. |

## 9. Сильные и слабые стороны (с доказательствами)

**Сильные**
- Экономически привязанное производство: не строит в шторм, учитывает T/D/M/credits, resourceState ограничивает torp/fighter при бедности (`bases.pas:buildShip/loadTorps/buildFighter`).
- Расовая специализация корпуса/поведения: `fleetModifier`, race-specific special hulls, Borg self-repair, Privateer rob/kill beams, Lizard transports, carrier races (`bases.pas`, `ship_att.pas`, `shiputil.pas`).
- Жизненный цикл флота: ремонт, дозаправка, reload, refit Fed tech10, recycling устаревших hulls (`shipMaintenance`, `fuelCheck`, `engineRefit/weaponRefit`, `recycle`).
- Базовая координация: battlegroups, defense zones/minelayer zones, target DB, border balance (`shipstat`, `ship_def`, `targdb`, `diplo`).
- Практический результат в пробе 2: высокая экономическая база (39.2 планет, 10.8 баз, 2906 фабрик) при умеренном военном флоте (10.8 военных) и лучшем score 7433 (`19_dec_PROBES.md`).

**Слабые / рискованные**
- **Планетарная атака фактически ослаблена:** `aggressive` объявлен, но не присваивается нигде в `diplo.pas`; ветки `findTargetPlanet` в med/BC/BS зависят от `aggressive` или полного BG/особых условий (`ship_att.pas`, grep по `aggressive :=` пуст). Уверенность: высокая.
- **Локальная/жадная цель:** выбор цели по ближайшей дистанции/простому fp порогу, без глобального плана войны, концентрации огня по стратегической ценности, оценки потерь/подкреплений (`findTargetShip/findTargetPlanet/respond`).
- **Ограниченная тактика перехвата:** `shortIntercept` только 1 ход и только если FP строго больше; `attackShip` использует heading prediction но при потере цели едет к nearestEnemyWorld без сложного поиска.
- **Жёсткие лимиты/эвристики:** `sLimits` статичны по состоянию, defender limit как доля флота (в т.ч. `shipCount div 20`), mine sweepers `enemyMineFieldCount div 3`, transports фиксированы; нет адаптации к реальной угрозе по типам hull.
- **Тех/составные ограничения:** обычный build gate требует Wtech>2/Etech>=5/Htech>=3; tech upgrade до <=5 (`upgradeTech`), но refit/некоторые ветки предполагают tech10; без tech10 базы часть race war demand конвертируется в более простой состав.
- **Возможные странности логики (гипотезы, требуют runtime-проверки):** `smallWarship` считает `fp` но не использует; `Defence` не проверяет `bt==0` перед `distance`; `shipChangeTorp` использует команду $0C как и tritanium? (в turn.pas `shipChangeT` и `shipChangeTorp`/torp amount naming неоднозначны — возможный артефакт); многие массивы/лимиты фиксированного размера (500 ships/targets, 100 zones etc.).

## 10. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизм (якоря) |
|---|---|---|
| Обеспечить военное производство | Считать спрос, выбрать hull, построить, пережить дефицит | `doBases` demand+FleetModifier-supply; `chooseHull` (special>war, но freighter/alchemy выше); `buildShip` tech/resource/store gates; `resourceState` |
| Поддержать боеготовность | Ремонт, топливо, торпы, fighters, refit | `shipMaintenance`, `fuelCheck/beamUpFuel`, `loadTorps/loadFighters/loadSupplies`, Fed `engineRefit/weaponRefit`, `fixShips` |
| Защитить свои миры/границы | Defend zones, minefields, response, border monitoring | `ship_def.init/pickDefZone/MineLayer`, `ship_att.respond`, `diplo.borderBalance/territoryCheck`, `messages.inMines` |
| Нанести локальный урон врагу | Intercept/harass/attack planet (ограниченно), battlegroup | `shortIntercept/findTargetShip/nastyShip/findTargetPlanet/attackShip`, `BattleGroup/runBattleGroups` |
| Сохранить флот | Уклонение/выход из опасности, recycling, retreat by fuel | `mines/IonStorm/minesweep`, `fuelCheck` action 7, `recycle`, cloak/mine tricks |
| Управлять дипломатическим риском | Контакт, attitude, ceasefire/peace/war, assistance | `doDiplomacy/checkContact/checkOffers/makeOffers/askCeaseFire/largeEnemyCheck` |

## Ключевые формулы / пороги / константы (якоря)

| Константа/формула | Значение/смысл | Якорь |
|---|---|---|
| Tech gates | buildShip: `Etech>=5,Htech>=3,Wtech>2`; upgradeTech до `tech<=5` за `tech*100` | `bases.buildShip/upgradeTech` |
| resourceState | <500 любой минерал =>1; <300=>2; <100=>3; shipLimit => min(r,2) | `bases.resourceState` |
| Fighter build | 60/5/2/0 fighters при state 0/1/2/3; cost 100cr+3T+2M | `bases.buildFighter` |
| Defense posts | до 200, 10cr+1D за пост | `bases.doBases` |
| FleetModifier trigger | `turnNumber>15 or targetCount>0`; `ew=(nworlds div 25)+1` | `bases.fleetModifier` |
| Demand seed | d0=13 при turn<50 иначе 5; d1=2+nworlds/25; d2=1; d6=6 для player>8; d9+=2 за tech10 | `bases.doBases` |
| Recycle score | 100*(6-engTech)+10*(6-(beamTech+1))+50*(6-(torpTech+1))+age*10; recycle if >500 | `bases.recycle` |
| Firepower | `beams + 2*tubes + 3*bays` | `shipclas.getfirepower` |
| Loadout | torp: max(tubes*mult,10), mult by class 0/6/8/10/12; carrier: max(bays*mult,30), mult 0/10/15/16 | `shipclas.loadout` |
| Supply/fuel actions | beamUpFuel запас = `min(fuelTank, 2*usage+10)`; meteor hull 46 fuel/2, warp dist*2 | `shiputil.fuelUsage/beamUpFuel/attackShip` |
| Stance limits | normal def=10% fleet; defense 33%; slight def 20%; slight aggr ~6.7%; aggressive 5%; minelayers 9/19/12/7/5 | `diplo.setLimits` |
| War readiness | `warready = readyWarships/warships*100`; ceasefire ask if <35 | `diplo.doDiplomacy` |
| Attack ranges | defense response radius `3*eng^2+1`; enemy-near check `2*speed^2+1`; mine/planet approach uses warp^2 | `ship_def.Defence`, `ships.doShips`, `shiputil/ship_att` |
| Task/ctask codes | task: $1/$2/$4/$8/$10/$20/$40/$80/$100/$200/$400/$800; ctask: $9 freight,$10 factory,$200 alch,$400 ref,$1000 repair,$2000 load ord,$2001 BG,$4000 def,$4001 rescue,$4002 tanker,$4003 minesweep,$4004 ionstorm,$FFFF recycle | `shipclas`, `shiputil/ships/*` |
| Battle group sizes | BC carrier leader size 2; BS carrier 6, BS non-carrier 4 | `ship_att.BattleCruiser/BattleShip` |
| Minelayer/defender guards | не действуют если groupFull leader; stasks лимиты | `ship_def.Defence/MineLayer` |

**Уверенность:** высокая для перечисленных веток кода; средняя для фактического runtime-эффекта (зависит от данных hullspec/rst, порядка вызовов host/PHost). Гипотезы помечены явно (dead `aggressive`, неоднозначность shipChangeT/changeTorp в turn.pas).
## Дополнение: миссии, действия, целеуказание (детали)

### Коды миссий (из `rst.pas` / использования)
| Mission | Смысл | Где используется |
|---:|---|---|
| 2 | mine sweep / безопасное движение | defense, attack default, sweep, web-mine approach |
| 3 | lay mines | minelayer on target; fighter factory? no; mine-lay action |
| 4 | kill/разгрузка-опасный режим | fuel shortage / planet attack final / privateer cases |
| 5 | sensor/обычный | idle/default |
| 6 | scrap/recycle (у базы) / max defense context | recycle sets mission 6 |
| 7 | tow | Privateer tow on disabled target (`shiputil.attackShip`) |
| 8 | intercept | shortIntercept / attackShip close |
| 9 | race special | Borg self-repair/build fighters; Rebels/Colonies lfm; Crystal web/mine related; Privateer rob |
| 10 | cloak | cloaker attack/transport/nasty ship |
| 11 | beam up fuel | ion storm / emergency |
| 15 | beam up supplies / repair unload | alchemy/repair |

### Action codes (`shiputil.checkActions` / producers)
| Action | Смысл | Типичный источник |
|---:|---|---|
| 0 | нет движения/ждать | после разгрузки/сброса |
| 1 | идти к планете `target` | patrol/defense/fuel/retreat |
| 2 | идти к кораблю `target` | rescue/group/intercept setup |
| 3 | прибыл / загрузка-разгрузка | checkActions arrival |
| 4 | атаковать корабль `target` | ship_att target selection |
| 5 | атаковать планету `target` | findTargetPlanet/transport |
| 6 | присоединиться к BG лидера `target` | BattleGroup |
| 7 | не могу выполнить (нет пути/топлива) | fuelCheck/checkActions |
| 8 | временное состояние в ion storm (внутреннее) | IonStorm |

### Правила выбора цели (сводка)
- **Корабль-цель:** enemy из `targdb`; фильтр `ff<=maxf` или масса цели меньше; предпочтение больший FP, затем меньшая дистанция. Если рядом своя планета к цели ближе — патрулировать планету вместо погони. Атака регистрируется (`addTargetShip`) чтобы не слать слишком много FP.
- **"Nasty" ship:** специальный поиск с потолком maxf=41; если цель не сильнее нашего `maxfp` — не считать nasty. Для слабого атакующего (FP<8) — не догонять, а минировать/занять ближайшую свою планету около цели.
- **Планета-цель:** ближайшая enemy-marked planet (`chart.owner==3` или enemy) без уже назначенной атаки; или enemy planet в owned cluster. Но в med/BC/BS реальный вызов gated `aggressive`/groupFull/carrier-fp условиями.
- **Defense response:** выбирает distress у своего мира с enemy ships вблизи; по уровню угрозы (1/2/3 по FP) и незакрытости.
- **Short intercept:** только 1-ходовая догонка по прогнозу heading/speed и только при `ourFP > targetFP`.

### Дипломатия → военные эффекты
- `isEnemy`: dipstate 0 или 3. `intendWar`: attitude>650 или `rBFP<50`.
- `checkContact`: контакт есть при видимых targets или чужой planet <300ly; иначе reset.
- `territoryCheck`: враги в наших кластерах повышают attitude; minefield на нашем мире +5 к владельцу поля; чужие targets внутри нашей сферы влияния повышают attitude на их FP.
- `scoreEffect/largeEnemyCheck`: сравнение силы/score корректирует attitude; если текущий враг сильнее на >30% — запрос assistance.
- `makeOffers/askCeaseFire/checkOffers`: война/мир/ceasefire/assist по attitude, warready, числу войн.

## Дополнение: расовые нюансы (сводно)

- **Fed (1):** tech10 super refit (engines 9 / beams 10 на базе, mission 9 на корабле); Thor/Missouri постройка; преобразование спроса в cruisers/BS; terraformer Bohemian/Eros.
- **Lizard (2):** много transports (`sLimits[0]=14/20`), transport priority before minelayer; Eros; demand смещён к med/BS.
- **Bird/Kling (3/4):** без tech10 переводят тяжёлый спрос в доступный; Kling лёгкий carrier bias.
- **Privateer (5):** kill beams на cloakers, rob/intercept mission 9, dwarfstar/torp boat, MBR как "cruiser" для sweep/layer heuristic, лёгкие/cheap warships.
- **Borg (6):** self-repair, особая колониальная логистика гуманоидов, набор PB-меток tech10 баз.
- **Crystal (7):** web/mission 9 для minelaying; Onyx terraformers; ориентация на BC/BS.
- **Empire (8):** SSD/Gorbie-ветка через carrier/lightCarrier conversion и special 69.
- **Robots (9):** heavy carriers.
- **Rebels/Colonies (10/11):** fighter factories, build-fighters mission 9, carrier-heavy demand.

## Наблюдение по данным пробы

Проба 2 (`19_dec_PROBES.md`, 50 ходов, std): Romulus в среднем 39.2 планеты, 10.8 баз, 32.0 корабля (10.8 военных, 20.5 фрахтовщиков), 2906 фабрик, 3155 шахт, score 7433 — профиль подтверждает сильную экономику/инфраструктуру и умеренный военный флот; это согласуется с кодовым приоритетом freighter/alchemy перед warship и консервативными лимитами.
