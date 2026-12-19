# Romulus: логика экономического развития (императив)

Источник: нативный Pascal-порт Romulus (`bots/tournament/romulus-native/src/`, Free Pascal, поведение совместимо с DOS-оригиналом; см. `bots/research/romulus-native/REPORT.md`). Фокус: верхнеуровневая экономика/рост, не боевая тактика. Эмпирика: `arena/analysis/PROBE100-EARLY-COLONIZATION.md`, `arena/analysis/19_dec_PROBES.md` (probe2), `arena/analysis/PROBE-METRICS.md`.

## 1. Верхнеуровневый императив

Императив Romulus — **нарастить экономическую мощь империи быстрее соперника** через цикл: захватить свободные планеты полноценными колониями -> вырастить население/фабрики/шахты -> построить базы -> апгрейдить техи -> строить флот/грузовики -> обеспечить сырьём/топливом/деньгами -> расширяться дальше. Экономика обслуживает и экспансию, и войну; флот — и инструмент, и продукт экономики.

Порядок хода (`romulus.pas`, `processRST`): `load/parse/map/targetdb -> empireState -> doDiplomacy -> doworlds -> doships -> dobases -> maketurn`. То есть сначала глобальная оценка империи, потом экономика планет (налоги/стройка/база/спрос-предложение), потом корабли (в т.ч. фрахт/колонизация/логистика), потом базы (техи/стройка/снабжение).

### EmpireState / полезность планеты (`empire.pas`)

`EmpireState` считает глобальные индикаторы (все свои планеты/базы):
- `colplan = (sum getScore(i,1) по расам 1..11) div 5` — % колонизированных планет (грубый глобальный счётчик).
- `baseReady` — % баз, у которых `planetEconomicState < 2` (нет дефицита supplies/денег/руды), от `baseCount`.
- `money/trit/dura/moly` — сумма credits и минералов на планетах с базой; `fuel` — сумма `Nmined` на всех своих планетах.
- `ammunition = min(trit, moly, dura, money div 31)` — сколько Mark-5 торпед/боезапаса теоретически можно построить (цена/минерал-ограничение).
- Считает распределения `planetUtility` (0..3) и `planetEconomicState` (0..4) для диагностики (`{$ifdef d_Empire}`).

`planetUtility(p)` — стратегическая ценность планеты (куда вкладываться):
- `0` минимальная (базовое развитие).
- `1` умеренная: любой ground mineral > 3000 (`tground/dground/mground>3000`) ИЛИ полезные natives `nrace in {2,3,4}`.
- `2` высокая, кандидат в базу: `(tmined+tground>1999 and dmined+dground>1999 and mmined+mground>1999)`.
- `3` важная: humanoid natives (`nrace=1`) ИЛИ уже есть база (`hasBase(id)`). Перекрывает остальное.

`planetEconomicState(p)` — что планете нужно сейчас (0 surplus, 1 neutral, 2 нужны supplies, 3 нужны деньги, 4 нужны минералы):
- если `supplies < 100` -> `2` (нужны supplies).
- если есть база или суммарные минералы >1999/1999/1999: `0` при любом mined >2000; `3` при `money < 3000`; `4` при любом mined <1500.
- если базы нет и база не назрела: `0` (минералы не критичны). 

Смысл: база/кандидат в базу почти всегда «хочет» денег или минералов; обычная колония в основном хочет supplies; излишки на богатых планетах становятся supply.

## 2. Контур решений по шагам

### (a) Оценка империи/планет
- `EmpireState` (глобально) до экономики (`romulus.pas`).
- `doworlds` копирует планеты из RST, помечает чужие (`chart.owner=3`), свои (`1`), amorphous (`nrace=5 -> chart.owner=4`) (`planets.pas`).

### (b) Налоги и счастье (`planets.pas`, `doworlds`)
Для каждой своей планеты подбирает `ctax`/`ntax` итеративной подстройкой на 1% за проход, пока значение не стабилизируется (`while not(ctax=m) do ... m:=ctax; inc/dec`).

Колонисты (`ctax`):
- `b = 50` (нормально), для Crystals `player=7 -> b=100` (любят жару).
- целевая «плохость» `d = 2`; если `chappy>90 -> d=-2` (можно давить налог сильнее).
- формула настроения: `t = (1000 - trunc(sqrt(colonists)) - 80*Ctax - 3*abs(b-temp) - ((factories+mines) div 3)) div 100`.
- если `t>d` и `ctax<100` -> `ctax++`; если `t<d` и `ctax>0` -> `ctax--`.
- жёсткий пол: `CHappy<70 -> ctax=0`.
- проверка дохода: `income = round((colonists/100) * (ctax/10))`; если `<5 -> ctax=0`.
- проверка роста (если `colonists<1000`): рост `m = round(sin(pi*temp/100) * (colonists/20) * (5/(5+ctax)))`; для Crystals `m = round((temp/100) * (colonists/20) * (5/(5+ctax)))`. Если рост `<1`, снижает `ctax` пока рост не >=1 (или налог 0).

Нативы (`ntax`):
- `d = 1`; `nhappy>90 -> d=-1`; `nhappy<80 -> d=10` (резко отпускает налог).
- `t = (1000 - trunc(sqrt(natives)) - 85*Ntax - ((factories+mines) div 2) - 50*(10-ngov)) div 100` (учитывает `ngov`).
- подстройка в пределах `0..15`.

Наблюдение: налоги — локальный feedback-контур по happiness/росту/доходу, а не глобальный бюджетный план. Приоритет — не убить рост/счастье (особенно малых колоний) и не держать налог без реального дохода.

### (c) Что строить на планете (фабрики/шахты/защита/база)

Пределы (`maxFact/maxMine/maxdefp`): до 100/200/50 — 1 к 1 клану; дальше `100+sqrt(pop-100)`, `200+sqrt(pop-200)`, `50+sqrt(pop-50)` (стандартная формула PHost).

Стройка (порядок в `doworlds`):
1. Фабрики за деньги: пока `supplies>1 and factories<t and credits>3` -> `+1 factory, -1 supply, -3 mc` (быстро, если есть деньги).
2. (Закомментирован старый блок «1 fact+1 mine+1 def за 20 supplies» после turn>10.)
3. Фабрики за supplies (после `turnNumber>10`): пока `supplies>3 and factories<t` -> `+1 factory, -4 supplies`.
4. Шахты: лимит `mm=150`, Fed (`player=1`) `mm=175`, без natives/нет аборигенов `mm=500` (чтобы не провоцировать беспорядки natives). За деньги: `supplies>1, credits>4, mines<d, mines<mm` -> `+1 mine, -4 mc, -1 supply`. За supplies после хода 10: `supplies>104 and mines<d and mines<mm` -> `+1 mine, -5 supplies`.
5. Оборона (последняя): за деньги `supplies>1, credits>10, defposts<m` -> `+1 def, -10 mc, -1 supply`; за supplies после хода 10: `supplies>110 and defposts<m` -> `+1 def, -11 supplies`.

Строительство базы (`buildbase`): кандидат `getbase=true`, если базы нет и (`t+d+m суммарные >1999/1999/1999` ИЛИ `nrace=1` humanoid ИЛИ `defendBase(id)` — рядом <150 ly есть враг). Перед постройкой, если нужен база и `supplies>100`, продаёт supplies до 100 (`credits += supplies-100`) ради денег. Строит, если `getbase and credits>899 and tmined>401 and dmined>119 and mmined>339` -> `buildbase=1`, списывает `900 mc, 402T, 120D, 340M`.

Особенности: приоритет — фабрики (доход/производство), затем шахты (с ограничением по natives), затем защита. Деньги в приоритете над supplies (сначала денежная стройка). База — как только есть минералы/деньги или стратегическая причина (humanoid/фронт).

### (d) Базы: техи, stores, стройка кораблей, снабжение

`doBases` (`bases.pas`) работает по базам после планет/кораблей. Сначала `initBase` (кэширует hull id/cost/class/eff по расе).

Расчёт спроса на корпуса (`hulldemand[0..9]`): `0 colony freighter,1 large freighter,2 small warship,3 med warship,4 battle cruiser,5 battleship,6 factory ship,7 light carrier,8 heavy carrier,9 alchemy/refinery`.
- База: `hd[0]=5` (или `13` если `turnNumber<50`), `hd[2]=1`, `hd[1]=2 + nworlds div 25`.
- Если есть враги и не хватает minesweeper-capable (`stasks[1]<sLimits[1] and targetCount>0`) -> `hd[3] += sLimits[1]-stasks[1]`.
- Fighter races (`player>8`) -> `hd[6]=6`; иначе после копирования баз `hd[6]=0`. Для каждой tech-10 базы `hd[9]+=2` (алхимия/рефинерия).
- `FleetModifier` добавляет военный спрос при `turnNumber>15` или наличии целей: `ew=(nworlds div 25)+1`; `hd[2]+=2*ew, hd[3]+=7*ew, hd[4]+=6*ew, hd[5]+=3*ew, hd[7]+=5*ew, hd[8]+=3*ew`; затем расовые преобразования (Fed: cruiser/bb/без carriers; Lizard: cruisers/bb; Bird: крейсера+bc; Privateer: мелкие+carriers; Cyborg: cruiser/bb/carrier; Crystal: bc/bb; Empire: carriers; Robots: heavy carriers; Rebel/Colonies: лёгкие/medium+heavy carriers; Kling/Rom без tech10 planet — смещают в cruiser/лёгкие). Потом `hulldemand[i]-=hullsupply[i]`.

`resourceState(p)` (ограничитель производства боеприпасов по минералам на планете базы): `0` ок; `1` если любой mined <500 (мало fighters/torps); `2` если <300 (очень мало, беречь на корабли); `3` если <100 (не строить). Но `shipLimit -> min(r,2)` (если лимит кораблей, всё равно немного строить). 

Апгрейд техов (`upgradeTech`): только `tech<=5` (`if tech>5 exit` — комментарий «will need to be changed for registered users»). Цена `tech*100` mc за +1 уровень, списывается сразу. В `doBases`: в цикле `while upgradeTech(...) do` для `E,H,W,T` подряд — стремится максимально поднять до 6 при наличии денег.

Торпеды: не строит/грузит активно, если `devel` (любой tech <6). `loadTorps` грузит торпы на корабли у базы (с учётом `resourceState`: при 3 — не грузить; при 2 — +5; при 1 — +20; иначе полный). Строит торпы при нехватке, если `Ttech` позволяет (цена torp cost + 1T/1D/1M).

Fighters: `buildFighter` строит по 1 за `100mc+3T+2M`, до 60 на базе; лимит итераций по `resourceState` (`c=60/5/2/0`). `loadFighters` перераспределяет fighters между carriers и не-carriers.

Stores/снабжение: `loadSupplies` докладывает до 50 supplies кораблям (боевым/повреждённым) у базы, если на планете >100. Продаёт supplies планеты, если `supplies>10000` (`-10 supplies +10 mc`). `fixShips` ставит `mission 1 (fix)` на повреждённые у базы. Fed-спец: при `Etech==10` — `engineRefit` (строит/хранит transwarp engines type 9 до 6 на базе, ставит mission 9 на корабли с eng<9 при запасе>3); при `Wtech==10` — `weaponRefit` (heavy blasters type 10).

Стройка корабля (`buildShip`): не строит в ионном шторме (`inStorm < 21` exit). Бюджет `temp = min(maxint, p.credits)-150` (оставляет 150 mc). Если уже строится hull (`buildhull>0`), считает `shipLimit=true`; отменяет/продолжает по спец-правилам (teraformer/tanker/special или реальный спрос по supply code) — иначе сбрасывает слот. Иначе выбирает hull через `chooseHull`: проверяет доступность по минералам/деньгам/tech; отбрасывает низкотех (`hull.tech<7`) на tech>6 базах. Приоритет выбора: сначала лучший warship по demand (2..8), затем special (10), затем large freighter (1), затем colony freighter (0), затем alchemy (9) — т.е. колония/фрахт/алхимия важнее обычного военного при прочих равных. Если выбрать не удалось — может достроить из склада (`HStore`) с ограничениями. Не строит factory-ship (`cl==6`) если fighters>40. Ставит hull+engines+beams+tubes, списывает ресурсы; engines — лучший по `getBestEng(Etech)`; beams/tubes — лучшие по бюджету/tech (Privateer cloaker предпочитает kill beam). 

`fleetModifier` (`bases.pas`): масштабирует военный спрос от числа миров и наличия врагов; расовые профили перераспределяют категории (пример: Fed превращает carriers/bc в BB/cruiser, при отсутствии tech10-планет (`hd[9]==0 and hullsupply[9]==0`) сваливает спрос в cruiser; аналогично Lizard/Kling/Rom/Bird). Это привязка флота к экономике/технологической стадии.

`recycle` (`bases.pas`): старые/устаревшие корабли утилизирует по score (штрафы за низкий eng/beam/torp tech + возраст*10), порог >500. Не трогает high-tech hulls, teraformer, спец/транспорт/колонизаторские задачи, tanker/rescue/defender/minesweep/ionstorm/repair/battlegroup/factory/alchemy. Цель — освободить ship slots под актуальный флот.

### (e) Логистика: минералы/supplies/колонисты, топливо

Модель спрос/предложения — глобальные массивы `supply[]/demand[]` (`units`: trit/dura/moly/colonists/supplies/credits), лимит 200 записей, агрегируются по planet id (`addSupply/addDemand`).

Формирование спроса (`doworlds`):
- База: `credits need = 10000-credits`; `colonists need = min(1000,mc)-colonists` (mc = климатическая ёмкость: `sin(pi*(100-temp)/100)*100000`, Crystals `1000*temp`); минералы до 500; если humanoid natives — до 4000 T/D/M и `supplies need 1000`; если colonists>2000 или nrace=8 — до 1000 T/D/M. Предложение с базы (если не humanoid): supplies сверх 250, минералы сверх 1000.
- Кандидат в базу: `credits 900`, колонисты до min(1000,mc), минералы `402T/120D/340M` (ровно на постройку). Borg+humanoid кандидат (`player=6,nrace=1`) запрашивает огромный запас (10000/10000/10000/10000 credits) — спец-логика ассимиляции.
- Обычная колония (не база, не кандидат, не borg-native особый случай): спрос на `supplies 50` и колонистов до климатической ёмкости (ограничение 200/mc) если малонаселена/нет supplies; предложение — половина supplies, все минералы, credits.
- Перенаселённая колония (`colonists>2000`): предлагает `colonists-2000`, supplies, credits сверх 10000.

Фрахт (`ship_fre.pas`, вызывается из `doships` для кораблей с `task==0`/freighter): `freighterC` назначает роль по долям от экономики.
- `colcount/supcount/migcount/totcount` (в cargo-единицах 100). 
- Цели долей: `targcol` зависит от `colplan`: при `colplan<61` — `((100 - 4*colplan/6) * totcount/100)` (много колонизаторов рано), иначе падает после 60%. `targsup = ((100-baseReady)*totcount/100)`. `targmig = totcount/5`.
- Приоритет назначения: разведчики с beam (scout) -> `moneyTransport`; LDSF (cargo>600) -> всегда `supplyFreighter`; уже назначенный owner=1/2/3 сохраняет роль; иначе по дефициту col/sup/mig.
- `colonyFreighter`: берёт колонистов+supplies на ближайшем `nearestColonySupply` (своя планета, есть colonists supply), едет на `nearestUnOwnedWorld` (помечает `chart.owner=2`). Выгружает пакет по utility цели: util3 -> всё; util2 -> 100c/100s; util1 -> 50/50; util0 -> 25/25. Borg (`player=6`) — особый режим: 1 колонист + 14 supplies, умеет подбирать гуманоидов с планет без базы.
- `supplyFreighter`: загружает на `bestSupply` (взвешено по текущему mineralDemand и расстоянию), выгружает на `bestDelivery` (учитывает состав груза и расстояние/100), затем сбрасывает состояние.
- `moneyTransport`: возит деньги с `moneySupply` (supplies+credits) на `moneyDemand`.
- `tanker` (hull с max fueltank/mass, tech<=6): заправляется на богатой нейтрали/своей (`bestFuelSupply`), сдаёт топливо планете с `Nmined<200` и кораблями (`fuelDemand`), участвует в rescue.

`shiputil.load` берёт у планеты один «самый востребованный» минерал (по `mineralDemand` глобально) + логика по supplies/credits/колонистам; `loadColonists` грузит `amount` колонистов и supplies под них; `unload` выгружает всё на свою планету. Это делает логистику простой и локально-жадной.

### (f) Экспансия колоний как часть экономического контура

- Цели: `nearestUnOwnedWorld` (любой owner=0). Колонизация — задача freighter’ов с `task==0`.
- Размер партии: не 1 колонист, а половина груза колонистами+supplies (обычно 100/100 на Medium Freighter cargo 200), либо 1/14 для Borg. При выгрузке на хорошую цель (utility 2/3) оставляет 100/100 или даже всё; на слабую — 25-50.
- Почему колонии быстро жизнеспособны: сразу получает десятки кланов и supplies -> `maxFact` даёт десятки фабрик на первом же ходе (`maxfact(pop)=pop` до 100), налоги/рост считают с реального населения; `doworlds` сразу ставит налоговый режим, строит фабрики/шахты, создаёт demand на supplies/колонистов при необходимости.
- Контроль дублей: `chart[target].owner=2` помечает «летим колонизировать»; после doShips есть проверка/чистка меток, чтобы не плодить лишние рейсы.
- Эмпирика (`PROBE100-EARLY-COLONIZATION.md`): Romulus за Fed покупает техи до 6 на t1 и строит Medium Freighter (hull16, eng6) каждый ход; каждый рейс ~100 colonists + ~100 supplies + топливо, колония с хода основания pop 25–105, t20 16 колоний/950 фабрик/548 шахт, t50 35 колоний/2694 фабрики/2955 шахт. В 100-ходовой s1001 Romulus 80 колоний к t20 (5 pop<=2), 250 к t100 (10 pop<=2), фабрики 5501->23377. Это прямое следствие «полный пакет + сразу экономика планеты».

### (g) Флот как цель экономики

- Категории спроса (`bases.pas`): 0 колонизатор, 1 большой фрахтовик, 2 лёгкий боевой, 3 средний, 4 BC, 5 BB, 6 factory ship (fighters), 7 light carrier, 8 heavy carrier, 9 alchemy/refinery.
- `shipLimit` выставляется, когда база видит уже строящийся hull при новой попытке стройки (`buildShip`); также влияет на `resourceState` (не обнулять боеприпасы совсем) и на `checkSpecialShips` (при лимите строить полезные общие hull'ы). Явного числового лимита 500 в этом коде нет, но есть реакция на «лимит достигнут» через флаг и переработку (`recycle`).
- Роли hull'ов определяются `shipclas.getShipClass/getSupplyCode`: cargo-only -> freighter/scout (0/1 по cargo>200); боевые по массе/firepower/beams/tubes/bays; спец-флаги для cloaker, teraformer, alchemy(105), refinery(104), special.
- Строительство ориентировано на спрос: warship выбирается самый сильный доступный по `eff = firepower*mass` в классе (`bestPerClass`), с ограничениями tech/cost/minerals. Колонизатор — дешёвый cargo 200 tech-доступный (`colonyFreighter` в shipclas). Большой фрахтовик — наибольший cargo>200.
- `hullsupply` считается из текущих кораблей (`doships`/`shiputil`), `hulldemand` уменьшается на supply и на уже строящееся.

### (h) Расовые различия

- Crystals (`player=7`): `mc = 1000*temp` (жаркие миры лучше), налоговый комфорт `b=100`, рост населения линейный по temp.
- Borg (`player=6`): особая колонизация (1 колонист/14 supplies, может забирать гуманоидов с планет без базы; не просит colonists demand для обычных native-миров; кандидат-гуманоид запрашивает 10000/10000/10000), ставит метки `PBx` на tech10 базах.
- Fed (`player=1`): mines limit 175 при natives; при tech10 делает engine refit (transwarp 9) и weapon refit (heavy blaster 10); fleet modifier склоняет к cruiser/BB/Thor/Missouri при tech>6.
- Privateer (`player=5`): особые hull'и (Meteor Class Blockade Runner/45 при demand small warship, Dwarfstar transport 43, Lady Royale 42), предпочитает kill beams на cloaker; moneyTransport/scout логика активна.
- Lizard (`player=2`): больше транспортов по дипломатическим лимитам; Bohemian/Eros терраформеры; наземные войска/транспорт (военное, но влияет на приоритеты).
- Empire (`player=8`), Robots/Rebel/Colonies, Kling/Rom, Bird — свои сдвиги `FleetModifier` и спец-корабли (SSD 69, Loki/terraf и т.д., часть через `checkSpecialShips`).
- Терраформеры: Eros `hull 8` (Fed/Lizard), Bohemian `hull 3` (Fed), Onyx `hull 64` (Kling?) — строятся при ограничениях `stasks[2]`/`hullCount`.

## 3. Правила/пороги/формулы (явное)

| Область | Правило/формула | Якорь |
|---|---|---|
| % колонизации | `colplan = sum(getScore(i,1), i=1..11) div 5` | `empire.pas:EmpireState` |
| Готовность баз | `baseReady = br*100/bc`, br = базы с `planetEconomicState<2` | `empire.pas` |
| Боезапас | `ammunition=min(trit,moly,dura,money div 31)` | `empire.pas` |
| Utility 1 | ground mineral >3000 или natives 2/3/4 | `empire.pas:planetUtility` |
| Utility 2 | суммарно T/D/M >1999/1999/1999 | `empire.pas` |
| Utility 3 | humanoid native или есть база | `empire.pas` |
| EconState 2 | `supplies < 100` | `empire.pas:planetEconomicState` |
| EconState база/кандидат | money<3000 ->3; any mined<1500 ->4; any mined>2000 ->0 | `empire.pas` |
| Налог колонистов | `t=(1000-sqrt(colonists)-80*ctax-3*abs(b-temp)-((factories+mines)div 3)) div 100`; целевой d=2 (-2 если chappy>90); b=50/100(Crystals) | `planets.pas:doworlds` |
| Налог safety | `chappy<70 -> ctax=0`; income `round(colonists/100*ctax/10)<5 -> ctax=0`; рост <1 -> снижать ctax | `planets.pas` |
| Рост | `round(sin(pi*temp/100)*(colonists/20)*(5/(5+ctax)))`; Crystals `round((temp/100)*(colonists/20)*(5/(5+ctax)))` | `planets.pas` |
| Налог natives | `t=(1000-sqrt(natives)-85*ntax-((factories+mines)div 2)-50*(10-ngov)) div 100`; d=1/-1/10; ntax<=15 | `planets.pas` |
| Предел фабрик/шахт/def | до 100/200/50 линейно, далее `base+sqrt(pop-base)` | `planets.pas:maxFact/maxMine/maxdefp` |
| Стройка фабрик | деньги: `-1 sup,-3 mc`; supplies после t>10: `-4 sup` | `planets.pas` |
| Стройка шахт | деньги: `-1 sup,-4 mc`, лимит mm=150/175/500; supplies после t>10: `-5 sup, >104` | `planets.pas` |
| Стройка def | деньги: `-1 sup,-10 mc`; supplies после t>10: `-11 sup, >110` | `planets.pas` |
| Постройка базы | кандидат: минералы >1999/1999/1999 или humanoid или враг <150ly; стоимость `900mc + 402T + 120D + 340M`; перед этим продаёт supplies>100 в деньги | `planets.pas` |
| Demand базы | credits до 10000; colonists до min(1000,mc); minerals до 500 (humanoid 4000/4000/4000 + 1000 supplies; colonists>2000 или nrace=8 до 1000) | `planets.pas` |
| Demand кандидата базы | 900mc, 402T/120D/340M, colonists до min(1000,mc); Borg+humanoid: 10000/10000/10000/credits | `planets.pas` |
| Tech upgrade | только `tech<=5`; цена `tech*100` за уровень; цикл while по E/H/W/T | `bases.pas:upgradeTech/doBases` |
| Fighter build | `100mc+3T+2M`, max 60; количество за проход по resourceState (60/5/2/0) | `bases.pas` |
| resourceState | <500 ->1, <300 ->2, <100 ->3; shipLimit => min(r,2) | `bases.pas` |
| Hull demand старт | `hd[0]=13 (turn<50 else 5), hd[1]=2+nworlds div 25, hd[2]=1`; fighter races hd[6]=6; tech10 база +2 alchemy | `bases.pas:doBases` |
| FleetModifier | при turn>15 или targetCount>0: `ew=nworlds div 25+1`; +2/7/6/3/5/3 в hd[2,3,4,5,7,8], далее расовые трансформации | `bases.pas` |
| Выбор hull | валидность по ресурсам/tech; приоритет: warship(2..8) < special(10) < large freighter(1) < colony freighter(0) < alchemy(9) | `bases.pas:chooseHull` |
| Стоимость стройки | списывает hull+engines+beams+tubes фактически недостающие от store; оставляет 150mc бюджетного резерва | `bases.pas:buildShip` |
| Колония выгрузка | util3: всё; util2: 100/100; util1: 50/50; util0: 25/25; Borg: 1 col + 14 sup | `ship_fre.pas:colonyFreighter` |
| Доля колонизаторов | `colplan<61: ((100-4*colplan/6)*totcount)/100`; иначе снижается после 60% | `ship_fre.pas:freighterC` |
| Доля снабжения | `((100-baseReady)*totcount)/100` | `ship_fre.pas:freighterC` |
| Топливо | fuelDemand: планета с `Nmined<200` и кораблями; tanker (max fueltank/mass hull) заправляет/развозит | `planets.pas`, `ship_fre.pas:tanker` |
| Recycle | score >500 (устаревшие tech+age*10); исключения high-tech/teraformer/special/важные ctask | `bases.pas:recycle` |

## 4. Обратная связь и адаптивность

- **Деньги**: низкие деньги на базе -> `planetEconomicState=3`, demand credits до 10000; `doworlds` продаёт supplies при credits<3000 на базе; база не апгрейдит tech/не строит без бюджета (оставляет 150 mc). Налог обнуляется, если доход <5 mc.
- **Минералы**: дефицит mined -> demand minerals; `resourceState` режет fighters/torps; `buildShip`/`chooseHull` проверяют реальное наличие T/D/M и `setSupply`; mineralDemand выбирает самый востребованный минерал глобально.
- **Supplies**: <100 -> econ state 2; обычные колонии просят 50 supplies; supplyFreighter/migration/colony фрахт закрывают спрос; при стройке базы продаёт излишки supplies в деньги.
- **Топливо**: fuelDemand/bestFuelSupply/tanker цикл; emergency beam-up fuel (`shiputil`) вне этого файла, но контур есть.
- **Ship limit**: флаг `shipLimit` при попытке строить поверх уже строящегося; меняет решение о продолжении стройки, разрешает немного ammo при бедных минералах, заставляет `checkSpecialShips` выбирать полезные hull'ы при лимите.
- **Базы есть/нет**: нет базы, но минералы/гуманоиды/фронт -> getbase demand + buildbase; база есть -> другой demand/supply профиль, техи, производство.
- **Угрозы**: `defendBase` (враг <150ly) форсирует кандидат в базу; дипломатия задаёт `sLimits` (defensive/aggressive) и enemy targets; военный спрос растёт при `targetCount>0`.
- **Раса/ход**: расовые ветки (Crystals, Borg, Fed, Privateer, Lizard, Empire/Robots/Rebel/Colonies и др.), turnNumber пороги (turn<50 больше колонизаторов; turn>10 стройка за supplies; turn>15 военный рост).
- **Глобальный план vs локальные правила**: глобального долгосрочного планировщика нет. Есть глобальные скаляры состояния (`colplan/baseReady/ammunition/fuel/minerals/money`) и глобальные demand/supply списки, но решения принимаются локальными правилами (планета, база, корабль) с обратной связью через эти общие массивы/счётчики.

## 5. Сильные и слабые стороны

### Сильные стороны (подтверждённые кодом/пробами)
- **Быстрый экономический старт**: базы апгрейдят техи до 6 сразу (`while upgradeTech...`, цена 100/200/300/400/500/600 mc за уровень; `bases.pas:upgradeTech/doBases`). Это открывает hull16/engine6 и нормальные компоненты очень рано.
- **Полноценные колонии с первого рейса**: freighter везёт ~половину cargo колонистами+supplies, выгружает 25-100 колонистов и 25-100 supplies по utility (`ship_fre.pas:colonyFreighter`). Это сразу даёт cap фабрик и рост. Эмпирика: Romulus-Fed s1001 t50 — 16 колоний/950 фабрик/548 шахт к t20; в probe2 Romulus 37-42 планеты, 10-13 баз, 1633-2188 score к t50 (`19_dec_PROBES.md`).
- **Колонии не «флажки»**: в s1001 у Romulus к t20 только 5/80 колоний pop<=2, к t100 10/250; у сравниваемого бота 117/124 pop<=2 к t20 (`PROBE100-EARLY-COLONIZATION.md`). Romulus также избегает нулевого роста, поддерживая налоги через happiness/рост-проверки.
- **Экономика замкнута в контур**: demand/supply связывает добычу, базы, фрахт и колонизацию; `colplan` и `baseReady` напрямую управляют долей колонизаторов и грузовиков.
- **Практичная приоритизация**: фабрики раньше шахт/def; база строится при готовности минералов или стратегической необходимости; военный спрос масштабируется от числа миров/врагов; устаревшие корабли recycle.
- **Специализация по расам**: Crystals/Borg/Fed/Privateer/Lizard имеют рабочие экономические ветки (климат, ассимиляция, refit/terraf, спец-hull'и).

### Слабые стороны / риски
- **Грубая глобальная эвристика**: нет реального планирования цепочек поставок, ETA, резервирования грузов; demand/supply массивы ограничены 200 и перезаписываются по max.
- **Локальная жадность логистики**: `load` берёт «самый востребованный минерал глобально», а не то, что нужно конкретной цели; `bestDelivery`/`bestSupply` упрощённо взвешивают расстояние.
- **Тех-апгрейд ограничен 6** (`upgradeTech: if tech>5 exit`), хотя комментарий намекает на shareware/registered; дальнейший рост tech зависит от других механизмов/условий.
- **Налоги без бюджета казны**: налоговая формула не оптимизирует накопление под конкретную покупку, только happiness/рост/минимальный доход.
- **Военный/экономический конфликт за ресурсы**: базы строят боевые корабли и потребляют минералы/деньги; `resourceState` смягчает, но не планирует дефицит.
- **Borg/спец-ветки рискованные**: Borg отдаёт 1 колониста на колонию (спец-стратегия), что в чужом контексте было бы хрупко; зависит от корректной работы special logic.
- **Зависимость от данных мира/seed/расы**: экспансия в ближайший unowned world без учёта качества дальнего кластера; дипломатия/лимиты влияют на спец-постройки.

## 6. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизмы Romulus |
|---|---|---|
| Увеличить налоговую базу | Найти свободные планеты, основать колонии, сделать их живыми | `colonyDemand/nearestUnOwnedWorld`; freighter colony role по `colplan`; выгрузка 25-100c + 25-100s; demand supplies/colonists для малых колоний |
| Увеличить производство | Рост населения, фабрики, шахты | налоговый контур (happiness/рост/доход); `maxFact/maxMine`; стройка фабрик приоритетно, шахты с лимитом по natives |
| Обеспечить доход/ликвидность | Налоги, продажа supplies, перевоз денег | ctax/ntax формулы; sell supplies при низких credits/перед базой/излишках; `moneyTransport`, `moneySupply/Demand` |
| Обеспечить сырьё для роста/баз | Добыча, накопление, доставка минералов | mines build; supply/demand mineral arrays; `mineralDemand/bestSupply/bestDelivery`; выгрузка на базах/кандидатах |
| Создать промышленность (базы/тех) | Построить базу в правильном месте, поднять tech | кандидат по минералам/humanoid/фронту; стоимость 900+402/120/340; `upgradeTech` до 6 (100*tech); tech10 базы -> alchemy demand |
| Обеспечить строительство флота | Stores, hull/engine/beam/torp выбор, не голодать | `chooseHull` по demand+ресурсам; buildShip со store; fighters/torps по `resourceState`; sell excess supplies |
| Обеспечить топливо/мобильность | Neutronium на планетах и кораблях | `fuelDemand/bestFuelSupply`; tanker role; fuel counters в EmpireState |
| Расширить и удержать флот | Военный спрос, спец-корабли, ремонт/перевооружение, утилизация | `FleetModifier` от миров/врагов/расы; special ships/terraf/refit; fixShips/loadTorps/loadFighters; `recycle` устаревших |
| Защитить экономику | Defense posts, база у фронта, fighters, боевой флот | defposts последними но строятся; `defendBase` -> getbase; base defense/fighters/mission; военный hulldemand |

## 7. Якоря в коде

- Порядок хода: `romulus.pas:processRST` (empireState -> doDiplomacy -> doworlds -> doships -> dobases -> maketurn).
- Имперская оценка: `empire.pas:EmpireState`, `planetUtility`, `planetEconomicState`, `hasBase`.
- Планетная экономика/налоги/стройка/база/спрос: `planets.pas:doworlds`, `maxFact/maxMine/maxdefp`, `addSupply/addDemand`, `mineralDemand/moneySupply/moneyDemand/fuelDemand/bestSupply/bestDelivery/bestFuelSupply/colonyDemand/nearest*`.
- Базы/техи/стройка/боеприпасы/флот: `bases.pas:doBases`, `upgradeTech`, `buildFighter`, `resourceState`, `chooseHull`, `checkSpecialShips`, `buildShip`, `loadSupplies/loadTorps/fixShips/engineRefit/weaponRefit/loadFighters`, `FleetModifier`, `recycle`.
- Классификация hull/роль/спец: `shipclas.pas:getShipClass`, `getSupplyCode`, `initBase/setSupply`, `bestPerClass/*`, `colonyFreighter/supplyFreighter`, `isTeraformer/iscloaker/isSpecial/iscarrier/loadout`.
- Фрахт/колонизация/топливо: `ship_fre.pas:freighterC`, `colonyFreighter`, `supplyFreighter`, `migrationFreighter`, `moneyTransport`, `tanker`, `RescueShip`, `resetFreighters`.
- Утилиты загрузки/снабжения: `shiputil.pas:loadColonists`, `unload`, `load`, `hullsupply/stasks`, `checkActions/fuelCheck`.
- Испуск команд: `turn.pas:maketurn` (processShips/processPlanets/processBases/processMessages).
- Эмпирика: `arena/analysis/PROBE100-EARLY-COLONIZATION.md` (полные пакеты 100/100, старт техов до 6, 0 сухих гружёных у Romulus на t20), `arena/analysis/19_dec_PROBES.md` (probe2 Romulus 37-42 планет/10-13 баз/1633-2188 score на t50).

*Примечание о неполноте:* лимиты `sLimits` задаются в дипломатии (`diplo.pas:setLimits`) и используются в `bases.pas/checkSpecialShips`; часть боевой/миссионной логики кораблей (`ships.pas`, `ship_att/def/swp`) влияет на экономику косвенно (защита, захват, minesweep), но здесь не детализирована. `shiputil.load` имеет дополнительную ветвь после показанного фрагмента; общая идея (грузить самый востребованный минерал/ресурс с учётом supply/demand) подтверждена.