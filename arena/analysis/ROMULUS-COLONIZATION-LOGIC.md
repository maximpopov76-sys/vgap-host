# Romulus: логика колонизации и экспансии (по коду)

Источник: `bots/tournament/romulus-native/src/` (в основном `ship_fre.pas`, `planets.pas`, `shiputil.pas`, `shipclas.pas`, `bases.pas`, `ships.pas`, `turn.pas`, `romulus.pas`, `empire.pas`). Эмпирика: `arena/analysis/PROBE100-EARLY-COLONIZATION.md`, `arena/analysis/19_dec_PROBES.md`. Код не менялся; сравнение с The Q не делалось. Гипотезы помечены явно.

## 1. Верхнеуровневый императив экспансии

- **Цель (имплицитная в коде):** быстро занять свободные планеты, превратить их в экономически полезные колонии (население/фабрики/шахты/доход), затем поднять базы и военное производство. Колония — не «флажок»: она получает колонистов и supplies, чтобы сразу расти и строить инфраструктуру (`ship_fre.pas:colonyFreighter`, `planets.pas:doworlds`).
- **Место в ходе (`romulus.pas:processRST`):** `loadRST -> reset/load state -> parseMessages/processVCR -> mapworlds -> targetdb -> empireState -> doDiplomacy -> doworlds -> doships -> dobases -> maketurn -> save/reset`. Экспансия размазана: `mapworlds/doworlds` формируют карту/спрос-предложение, `doships` двигает/назначает фрахтовщики, `dobases` строит корпуса под спрос.
- **Связь с экономикой:** `empireState` считает `colplan` (% колонизированных планет от 500, `bc div 5`) и `baseReady` (% баз с `planetEconomicState < 2`). Эти два числа напрямую управляют долями ролей фрахтовщиков и приоритетом строительства (`empire.pas:EmpireState`, `ship_fre.pas:freighterC`, `bases.pas:doBases`).

## 2. Выбор цели колонии

- **Свободная цель:** `nearestUnownedWorld(x,y)` (`planets.pas`) — линейный проход по `chart[1..500]`, берёт планету с `chart[i].owner=0` и минимальной евклидовой дистанцией. Это **ближайшая**, а не лучшая по качеству.
- **Качество планеты при выборе цели:** не учитывается (нет климата/нативов/minerals/utility/угрозы в селекторе). Качество учитывается позже, при выгрузке (`planetUtility`).
- **Резервирование дублей:** при назначении цели колонизации фрахтовщик ставит `chart[s^.target].owner := 2` («еду колонизировать», `ship_fre.pas:colonyFreighter`, ветки после загрузки и после частичной выгрузки). `nearestUnownedWorld` игнорирует owner!=0, поэтому owner==2 работает как простой локальный lock.
- **Снятие/сбой lock:** при `action==7` (не удалось добраться) цель сбрасывается; owner очищается, если не 1 (`colonyFreighter`, `shiputil.checkActions` ставит action=7). В конце `ships.doShips` есть cleanup: если маркеров owner==2 больше, чем `hullsupply[0] div 2`, все owner==2 очищаются и заново выставляются только для активных фрахтовщиков с `ctask==9` и реальной целью (`ships.pas` хвост `doShips`). Это ограничивает «залипшие» резервы, но не делает глобального планирования.
- **Свои/чужие/незанятые:** owner==1 свой, 0 свободный, 2 резерв колонизации, 3 чужой/враждебный, 4 аморфный (nrace==5) (`doworlds/mapworlds`). Колонизация выбирает только 0. Чужие не колонизуются.
- **Альтернативный выбор через demand:** `colonyDemand()` (`planets.pas`) выбирает запись demand с максимальным `colonists` demand, возвращает id и **делит demand пополам** (анти-overcommit). Используется `migrationFreighter`, не `colonyFreighter`. Т.е. «куда везти колонистов на развитие» и «какую свободную планету занять» — разные механизмы.

## 3. Формирование состава колонии (`colonyFreighter`)

### Источник груза
- Если груз пуст/нет колонистов или supplies (`us==0` или colonists==0/supplies==0 в начале; также старт action==0): цель = `nearestColonySupply(x,y)` (ближайшая запись supply с `colonists>0` и `chart.owner==1`).
- По прибытии (`action==3`, `us==0`, на планете): `unload()` (сбрасывает лишнее), затем `loadColonists(sid,target, amount)`.
- **Объём загрузки:** `amount = cs div 2` (обычный), `cs div 15` (Borg). `cs = hull.cargo - fish`. Для типичного 200-cargo фрахтовщика это 100.
- **`loadColonists` (`shiputil.pas`):** грузит supplies = `min(planet.supplies, cs-us-amount)` (заполняет «оставшееся место кроме резерва под колонистов»), затем colonists = `min(planet.colonists-100, amount)`. Источник обязан быть своей планетой и на той же клетке. Итог для 200-cargo: ~100 supplies + 100 colonists (если есть).

### Выбор цели после загрузки
- После загрузки базовая цель снова `nearestColonySupply` (странность/стабилизатор цикла), но если `colonists>0 and supplies>4`, цель заменяется на `nearestUnownedWorld`, action=1, owner=1, chart цели помечается owner=2.

### Выгрузка на новой планете
- Срабатывает при `action==3`, `us>0`, на целевой планете. Кол-во определяется `planetUtility`:
  - utility 0 (минимальная): 25 col + 25 sup.
  - utility 1: 50 + 50.
  - utility 2: 100 + 100.
  - utility 3 (важная/база/гуманоиды): выгрузить всё (`ns=supplies, uc=colonists`).
  - Если планета не найдена в `worlds[]` (`findplanet` вернул 0) — трактуется как utility 0 (25/25).
- **Borg override:** всегда 14 supplies + 1 colonist (`player==6`).
- Выгрузка частичная: `unloadtoP[7]=target, [6]=ns, [5]=uc`, затем локально уменьшает грузы корабля. Полный `unload()` не используется.
- **Остаток:** если после выгрузки осталось `colonists>0 and supplies>4`, корабль сразу выбирает следующий `nearestUnownedWorld` (action=1, owner=2) — одна загрузка может основать несколько колоний. Иначе состояние сбрасывается (`action/owner/target=0`; для Borg action=0, но owner/target не очищаются в этой ветке).

### Особый Borg-путь
- Перед обычной логикой: если Borg (`player==6`) на своей планете без базы, где `nrace==1` (гуманоиды) и colonists>1 — забирает `min(colonists-1, cs-us)` колонистов, останавливается (`speed=0`, action=0) и выходит. Это сбор «ассимилируемых» гуманоидов. Если гуманоидов нет и груз пустой (нет col/sup) — сбрасывает состояние.

### Ошибки/возврат
- `action==7` (невыполнимый waypoint/нет пути): перейти к `nearestColonySupply`, очистить резерв owner==2 если не owner==1.
- Нет явной обработки «планета уже занята врагом» на момент прибытия; гипотеза: выгрузка всё равно сформирует команду unloadtoP, но фактический эффект зависит от host/PHost (не подтверждено кодом Romulus).

## 4. Доли ролей фрахтовщиков (`freighterC`)

### Классификация
- `freighterC` вызывается для кораблей с task==0 (`doships`: `if ss^.task = 0 then freighterC`). Танкер `$4002` или hull==tanker — выход.
- Ставит `ctask=9`, `mission=5` (6 для «лишнего» танкерного hull при stasks[4]>4).
- `cu = cargo/100`, минимум 1; `totcount += cu` (глобальный счётчик за ход).

### Жёсткие роли
- Есть beams (`bcount>0`) — `moneyTransport`, выход.
- LDSF (`cs>600`) — всегда `supplyFreighter`.
- Уже назначенный `s^.owner==1` — `colonyFreighter`.
- `s^.owner==2` — `supplyFreighter`.
- `s^.owner==3` — `migrationFreighter`.

### Адаптивное распределение (owner==0)
- `targcol`: зависит от `colplan`.
  - `colplan < 61`: `targcol = roundish((100 - 4*colplan/6) * totcount / 100)`, min 1. Примеры: colplan 0 => ~100%; 30 => ~80%; 60 => ~60%.
  - `colplan >= 61`: `targcol = roundish((60 - (colplan-60)*6/4) * totcount / 100)`, min 1. Примеры: 61 => ~58%; 80 => ~30%; 100 => 1.
- `targsup = max(((100-baseReady) * totcount) / 100, 1)`. 0% готовых баз => ~100% снабжения; 100% => 1.
- `targmig = max(totcount/5, 1)` вычисляется, **но не используется** в сравнениях (фактического порога миграции нет; миграция — fallback).
- Порядок выбора: если `targcol>colcount` => колонизатор; иначе если `targsup>supcount` => снабженец; иначе `migrationFreighter`.
- **Адаптивность:** ранняя игра (низкий colplan, низкий baseReady) толкает в колонизацию/снабжение; по мере заселения доля колонизаторов падает, снабжение падает по мере готовности баз; остаток уходит в миграцию.
- **Ограничения:** распределение глобальное по порядку обхода кораблей, не по расстоянию/ценности; `targmig` мёртвый параметр; `totcount` растёт в процессе обхода (первые корабли видят меньший знаменатель).

## 5. Поддержка колоний после основания

- **Спрос (`doworlds`):**
  - Не-база, не-getbase, своя, не аморфная (кроме Borg-ограничений): если `(colonists < min(200, climateCap) или supplies==0) и не colonists>=climateCap` => demand 50 supplies + (climateCap-colonists) колонистов. Это главный механизм «докачки» молодых колоний.
  - `getbase` (потенциальная база): 402T/120D/340M + 900 credits + colonists до min(1000,climateCap). Для Borg на гуманоидной планете без базы — огромный mineral/credit demand (10000), colonists 0.
  - База: до 500T/500D/500M (1000/1000/1000 для humanoids или colonists>2000/nrace==8), colonists до min(1000,climateCap), credits до 10000, supplies demand 0; surplus supplies/minerals/credits отдаёт в supply.
  - Колония с colonists>2000: экспортирует surplus colonists (`colonists-2000`) и credits>10000, supplies.
  - Климатический cap: обычный `mc = sin(pi*(100-temp)/100)*100000`; Crystals (`player==7`) `mc = 1000*temp`.
- **Снабжение:** `supplyFreighter` берёт у `bestSupply` (взвешенный surplus по нужному минералу/кредитам/supplies, делённый на расстояние до `biggestDemand`) и везёт в `bestDelivery` (максимум покрываемого спроса по текущему грузу / расстояние). `load()` грузит сначала самый дефицитный минерал (`mineralDemand`), затем добирает минералы/ supplies кусками <=400, потом деньги.
- **Миграция:** `migrationFreighter` при отсутствии colonists/supplies идёт к `nearestColonySupply`, грузит `(cs-us)/2` колонистов (`loadColonists`), везёт на `colonyDemand()`; по прибытии делает полный `unload()` и сбрасывается. Если `colonyDemand==0` — превращается в `supplyFreighter`.
- **Рост/экономика (`doworlds`):** колонии строят factories/mines/defposts из supplies/credits по maxFact/maxMine/maxDefp (`sqrt`-формулы после порогов 100/200/50). Налоги колонистов подбираются итеративно до целевого счастья (обычно target 2, при chappy>90 target -2), Crystals cap 100; при CHappy<70 или доход <5 налог 0. Рост проверяется для colonists<1000 (синус температуры, штраф налога; Crystals иначе).
- **Защита:** база может быть запрошена при угрозе (`defendBase` — враг в радиусе 150 от планеты). `shipMaintenance`/`defence`/military не часть freighter-логики, но `doships` сначала обслуживает/воюет, потом груз.
- **Смерть колонии:** явного «спасти от 0 colonists» кода нет. Непрямо помогает только demand colonists при supplies==0 или малом населении; но источник colonists — планеты с colonists>2000 (surplus) или обычные owned с colonists>100 (`loadColonists` оставляет 100). Если население 1-2, рост почти нулевой, а supplies могут быть 0 — колония уязвима. При атаке/Distress Call Romulus-код колонизации не реагирует специальной эвакуацией (гипотеза: только общая военная/defence логика).

## 6. Расширение за пределы первого контура

- **Волны:** формально одной FSM нет; волны emergent. Колонизатор после выгрузки может сразу лететь на следующий `nearestUnownedWorld` (пока есть остаток груза) — это «цепочка» в рамках одного рейса. Новый рейс начинается после сброса состояния.
- **Приоритет старых/новых:** конкуренция через роли. Новые колонии тянут `targcol` вниз только косвенно (colplan растёт). Старые недогруженные колонии создают demand (supplies/colonists/minerals/money), который обслуживают supply/migration. Явного правила «сначала поднять старые до X, потом новые» нет.
- **Пределы:**
  - Число/грузоподъёмность фрахтовщиков (`hullsupply[0/1]`, `totcount`).
  - Постройка: `doBases` задаёт `hulldemand[0]=5` (13 если `turnNumber<50`), `hulldemand[1]=2+nworlds/25`; затем вычитает `hullsupply`. Колониальные корпуса — cargo==200 (`shipclas.colonyFreighter`), supply — наибольший cargo>200.
  - `shipLimit`: при достижении лимита базы стараются достроить нужное; при лимите и tech>6/спец. условия выбирают fallback hull по расе.
  - Тех/ресурсы базы (`canBuild`, mineral/credit cost, devel mode).
  - Дистанция/топливо: `setWaypointP` строит маршрут через свои планеты (owner==1 или target) с отклонением <=45°; `fuelCheck` может замедлить/остановить/поставить action=7 при нехватке топлива; `beamUpFuel/emergBeamUpFuel` дозаправляют на своих мирах.
  - 500-ship limit в экспансии: прямой логики «остановить колонизацию при 500» в freighter нет; косвенно через `shipLimit`/строительство и `hullsupply`. `resetShips`/RST ship arrays ограничены 500 (гипотеза: практический потолок движка/данных).

## 7. Расовая специфика

- **Borg (player 6):** загрузка 1/15 cargo; выгрузка 1 col + 14 sup; может забирать гуманоидов с собственных planet без базы (`nrace==1`, оставляет 1). Не создаёт colonist demand для чужих/native-расовых планет в ряде веток (`nrace>0`), особый getbase-demand на гуманоидной планете без базы (10000 minerals/credits). В коде есть пометки `Borg repair/factory` вне колонизации.
- **Crystals (player 7):** climate cap = `1000*temp` (а не синус), налоговый cap 100, другая функция роста; terraformer-цель 100° (`teraformer` в `ships.pas`). Это делает горячие миры ценными.
- **Lizard/Fed:** прямой колонизационной ветки нет; влияют terraformer/кораблестроение. Fed строит Eros (cooler) и Bohemian (heater) в `checkSpecialShips` (до 3/7), Lizard — Eros.
- **Спецкорабли для экспансии:** terraformers `8/3/64` (Eros/Bohemian/Onyx) назначаются `teraformer()` и едут к своему миру с максимальным отклонением от целевой температуры; ограничение stasks[2]<6. Колониальные корпуса — `colonyFreighter()` (cargo 200). Снабжение — самый большой грузовик >200. Танкер (fuel ratio) поддерживает логистику топлива.

## 8. Сильные стороны и слабые места (подтверждённые/наблюдаемые)

### Сильные
- **Быстрый массовый захват:** ближайшая свободная цель + резерв owner==2 + цепочка выгрузок одним рейсом. Эмпирика PROBE100: Romulus 80 планет на t20 (6 рас), 250 на t100; probe 2 (50 ходов) — 39.2 планеты/расу в среднем.
- **Полноценные стартовые колонии:** 25/50/100/all colonists+supplies по utility, не «1 колонист». Это даёт немедленный cap фабрик/шахт и рост (см. PROBE100: Romulus колонии 25–105, 0–5 dead на t20).
- **Адаптивные доли:** `colplan` и `baseReady` автоматически смещают флот между colonize/supply/migration.
- **Самоподдержка:** demand/supply экономика, миграция на колонии с дефицитом населения, supplyFreighter для минералов/supplies/credits, топливная логистика, автобилд инфраструктуры.
- **Простая устойчивость:** waypointing через свои миры, fuelCheck, возврат к supply при action==7.

### Слабые
- **Жадный nearest без качества:** цель колонизации игнорирует climate/natives/minerals/угрозу/ETA; может брать плохие дальние миры лишь потому, что ближайшие.
- **Нет глобального плана/ETA/резервирования грузов:** owner==2 резервирует только цель, не объём колонистов/supplies; несколько фрахтовщиков могут не координироваться по одному supply.
- **Дубли/залипание резервов:** cleanup owner==2 грубый (порог `hullsupply[0] div 2`), возможны пропуски/лишние сбросы.
- **Тех/корпусный cap:** colony freighter строго cargo==200; supply — просто самый большой. При tech/resource shortage строится не то.
- **Риск слабых колоний:** utility 0 даёт 25/25; без доброса/защиты маленькая колония может не вырасти или быть уничтожена (в PROBE100 у наших 1-pop колонии массово погибали; Romulus избегает этого большим seed, но риск для utility 0/дальних миров остаётся). Явного rescue для 0-pop нет.
- **Ограниченная реакция на угрозу:** colonization code не учитывает вражеские флоты/Distress Call; defence отдельна.
- **Логистические ограничения:** fuelCheck может остановить корабль; маршрут только через owned/target; нет учёта массы груза в выборе скорости в этом модуле (гипотеза: fuelCheck считает по факту, но планирование не оптимизирует).
- **Мёртвый/грубый параметр:** `targmig` вычисляется, но не применяется; миграция только fallback.

### Что можно усилить логикой (для The Q, наблюдение)
- Оценка цели по utility/климату/нативам/минералам/безопасности/ETA, а не только nearest.
- Резервирование цели + груза + времени прибытия; анти-дубль по реальному флоту.
- Гарантированный минимальный жизнеспособный пакет (colonists/supplies/fuel) и доброс до порога самороста.
- Приоритизация «поднять старые до self-sustaining» перед дальней экспансией при дефиците грузовиков.
- Учёт угрозы/войны при выборе колонии и маршрута.

## 9. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизм (код) |
|---|---|---|
| Захватить свободные планеты | Найти цель, зарезервировать, долететь | `nearestUnownedWorld` (nearest, owner==0); `chart.owner=2` lock; `setWaypointP` через свои миры; `checkActions` action 1/3/7. |
| Основать жизнеспособную колонию | Взять людей+supplies, выгрузить по ценности, продолжить цепочку | `nearestColonySupply` -> `loadColonists` (100/100 типично, leave 100 on source); unload 25/50/100/all по `planetUtility`; остаток -> следующий unowned. |
| Поддержать рост колоний | Довезти colonists/supplies/minerals/money | `doworlds` формирует demand/supply; `migrationFreighter` (colonyDemand), `supplyFreighter` (bestSupply/bestDelivery), `moneyTransport`. |
| Сбалансировать экономику и экспансию | Распределить роли фрахтовщиков и постройку | `colplan/baseReady` -> `targcol/targsup`; fallback migration; `bases.doBases` hulldemand[0]=13 early/5 later, [1]=2+nworlds/25. |
| Не умереть в пути | Топливо/маршрут/аварии | `beamUpFuel/emergBeamUpFuel/fuelCheck`; action 7 reset; tanker/rescue отдельными ролями. |
| Спец-расовая экспансия | Borg assimilation, terraforming | Borg: 1/14 unload, humanoid pickup; Crystals temp cap/growth; Eros/Bohemian/Onyx terraformers. |

## 10. Ключевые формулы/пороги/константы

| Константа/формула | Значение/смысл | Якорь |
|---|---|---|
| `colplan` | `(сумма planet scores по расам) div 5` (~% от 500) | `empire.pas:EmpireState` |
| `baseReady` | `% баз с planetEconomicState < 2` | `empire.pas:EmpireState` |
| `hulldemand[0]` | 13 при `turnNumber<50`, иначе 5; потом `-= hullsupply[0]` | `bases.pas:doBases` |
| `hulldemand[1]` | `2 + nworlds div 25`; потом `-= hullsupply[1]` | `bases.pas:doBases` |
| `targcol` | `colplan<61: max((100-4*colplan/6)*totcount/100,1)`; иначе `max((60-(colplan-60)*6/4)*totcount/100,1)` | `ship_fre.pas:freighterC` |
| `targsup` | `max(((100-baseReady)*totcount)/100,1)` | `ship_fre.pas:freighterC` |
| `targmig` | `max(totcount/5,1)` (вычисляется, не используется) | `ship_fre.pas:freighterC` |
| cargo unit | `cu = cs div 100`, min 1 | `ship_fre.pas:freighterC` |
| Colony load amount | normal `cs div 2`; Borg `cs div 15` | `ship_fre.pas:colonyFreighter` |
| `loadColonists` reserve | оставляет 100 colonists на источнике; supplies берёт до `cs-us-amount` | `shiputil.pas:loadColonists` |
| Unload on new colony | utility 0 => 25/25; 1 => 50/50; 2 => 100/100; 3 => all; Borg => 1 col + 14 sup | `ship_fre.pas:colonyFreighter` |
| Colony demand trigger | non-base/getbase: `colonists < min(200,climateCap) or supplies==0` и не `>=climateCap` => demand `supplies=50, colonists=climateCap-colonists` | `planets.pas:doworlds` |
| Climate cap `mc` | normal `sin(pi*(100-temp)/100)*100000`; Crystals `1000*temp` | `planets.pas:doworlds` |
| `nearestUnownedWorld` | min distance among `chart.owner==0` | `planets.pas` |
| `nearestColonySupply` | min distance among supply with `colonists>0` and `chart.owner==1` | `planets.pas` |
| `colonyDemand()` | max colonists demand entry; halves that demand | `planets.pas` |
| Owner codes | 0 free,1 own,2 colonize-reserved,3 enemy,4 amorphous | `planets.pas:doworlds/mapworlds`, `ship_fre.pas` |
| Marker cleanup | if owner==2 count > `hullsupply[0] div 2` => clear all, re-mark active colony freighters | `ships.pas:doShips` tail |
| Terraformer target | Fed/Liz heater/cooler to 50; Crystals to 100 | `ships.pas:teraformer` |
| Colonizer hull | class 0, cargo==200, tech<=available, `isFreighter` | `shipclas.pas:colonyFreighter` |
| Supply hull | class 0, largest cargo>200, tech<=available | `shipclas.pas:supplyFreighter` |
| Route/fuel safety | waypoint via owned planets within 45°; `fuelCheck` slows/stops/action=7; beam-up on owned worlds | `shiputil.pas:setWaypointP/fuelCheck/beamUpFuel` |

## 11. Наблюдения из проб (контекст)

- `19_dec_PROBES.md` (50 ходов, std): Romulus в среднем 39.2 планеты/расу, 2906 фабрик, 3155 шахт, 99747 добыто Σ (проба 2) — заметно сильнее по экономической базе.
- `PROBE100-EARLY-COLONIZATION.md` (s1001, 100 ходов): у 6 рас Romulus t20 = 80 планет (0–5 dead pop<=2), t100 = 250; колонии получают 25–105 colonists + 100 supplies, рост/фабрики стартуют сразу. Для контраста наш бот сеял 1-colonist флажки (94% dead pop<=2 на t20). Это подтверждает эффективность «полного пакета» Romulus, но не доказывает оптимальность его выбора целей.

*Гипотеза (не подтверждена кодом напрямую):* отсутствие учёта массы груза в планировании топлива/скорости на уровне экспансионного решения может давать редкие «сухие» рейсы; в PROBE100 у Romulus на t20 было 3 сухих пустых корабля на 77. 
