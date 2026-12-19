# Romulus: дипломатия/сообщения, разведка/карта/цели, расовые профили (логика)

Источник: нативный Pascal `bots/tournament/romulus-native/src/` (`diplo.pas`, `messages.pas`, `targdb.pas`, `map.pas`, `planets.pas`, `ships.pas`, `shiputil.pas`, `ship_fre.pas`, `ship_def.pas`, `ship_swp.pas`, `ship_att.pas`, `shipclas.pas`, `turn.pas`, `romulus.pas`). Сопоставление с существующими отчётами: `ROMULUS-ECONOMY-LOGIC.md`, `ROMULUS-MILITARY-LOGIC.md`, `ROMULUS-COLONIZATION-LOGIC.md`, `ROMULUS-MOVEMENT-LOGIC.md`, а также `19_dec_PROBES.md`, `PROBE100-EARLY-COLONIZATION.md` (эмпирика). Код читался по процедурам; где вывод неочевиден — пометка **(гипотеза)**.

## 1. Дипломатия и отношения (`diplo.pas`, `messages.pas`)

### Состояния и пороги
- На расу (`1..11`) хранится: `dipstate` (0=нет контакта, 1=перемирие/ceasefire, 2=мир/peace, 3=война), `attitude` (0 «любим» … 1000 «ненавидим», старт 500), `offer/accept/send`, `attacked`, `rStr/rBFP/rMFI`.
- `isEnemy(r)`: враг, если `dipstate in {0,3}` (т.е. **нет контакта тоже считается врагом** для таргетинга/защиты). Вне `1..11` → false.
- `intendWar(r)`: намерение воевать, если `attitude>650` **или** `rBFP[r] < 50` (слабая граница/пограничная огневая мощь противника = opportunistic intent). Вне `1..11` → false.
- `aggressive: boolean` объявлен («aggressively attack worlds! weak Defences!»), но **нигде не присваивается** в `diplo.pas`/инициализации (`resetDip` его не трогает). Используется только в `ship_att.pas` как условие атаки планет (`if aggressive and ... then findTargetPlanet`). Фактически это мёртвый флаг (**подтверждённый баг/незавершённость**).

### Инициализация/сброс
- `resetDip`: для всех рас `attitude=500, dipstate=0, offer/accept/send=0, attacked=false, rStr=0`.
- `resetmsgs`: `attacked[1..11]=false`, обнуляет счётчики minе/storm (`mcount/scount=0`).
- Вызов на каждый RST: `resetmsgs; resetDip; load; parseMessages; processVCR; mapworlds; targetdb; empireState; doDiplomacy; ... save; resetdb; resetMap; resetships; resetbases; clearworlds; resetRST` (`romulus.pas`). То есть дипломатическое состояние **не переносится между ходами в файле состояния дипло** — оно реконструируется каждый ход из сообщений/VCR/текущих контактов/оценок (`dipstate/attitude/offer/accept/send/attacked` живут в `messages.pas` как глобалы, но `resetDip/resetmsgs` их сбрасывают; сохранение/загрузка через `shipstat` не видна в этих файлах — **гипотеза: перенос ограничен тем, что пишет/читает `shipstat`**).

### Обновление отношений (`doDiplomacy`)
Порядок за ход:
1. `setLimits(0)` (нормальная база лимитов). Считаются `warcount/warready/fp` по своим кораблям: warship = `isWarship(taskword)` (биты $01/$02/$04/$08, но $80/$200/$400 снимают warship), ready = `isReady(ctask)` (не $1000/$2000/$4004/$4002). `warready% = ready/warcount*100`; средний `fp = totalFP/warcount`.
2. `checkContact`: контакт есть, если есть цель (`target`) владельца или расстояние от любого нашего/их мира до мира другой расы < 300 ly. Если контакта нет и `dipstate>0` → сброс в `dipstate=0, attitude=500, offer=accept=0`.
3. `rStr[r]=raceStrength(r,avgFP)` для рас в контакте (`dipstate>0`). Сила расы = `warshipFP + avgFP*(shipsScore - warshipCount) + 50*basesScore + planetsScore`. Источник FP/числа кораблей — `targdb` (`warshipFP/warshipCount` по `dbtarg`).
4. Любая цель в `targetCount` с `dipstate[target.owner]==0` переводит в войну (`dipstate=3`) — контакт через видимый корабль = война по умолчанию.
5. Если `attacked[i]` и не в войне → `attitude=1500, dipstate=3`. Если `dipstate==1` (ceasefire) → `attitude += 10` (медленное остывание). Для контактов: `borderBalance` даёт `rBFP/rMFI`; `attitude += rBFP div 10`.
6. `territoryCheck(am)`: для каждого кластера, где есть наши и враги, главный враг кластера (`bigEnemy` по max числу его миров в кластере) получает `+am/4..+am` в зависимости от размера кластера ( >10 => /2, >20 => *3/4, >30 => am). Свои миры под вражеским минным полем (`inMines`) → владелец ближайшего к полю вражеского мира получает `attitude += 5`. Вражеская цель внутри нашего «радиуса территории» (min(108, половина дистанции до ближайшего чужого мира) от ближайшего нашего мира) и не текущий враг → `attitude += firepower(target)+1`.
7. Если войн нет (`ch==0`) и `warready>85` → `territoryAttack`: +100 attitude самому «густому» врагу по числу миров в одном кластере.
8. `largeEnemyCheck(st)`: среди воюющих/`attitude>650` берётся самый сильный (`rStr`); если он сильнее нас — всем остальным контактным расам `attitude -= 100` (попытка консолидировать врагов/не плодить больших).
9. `scoreEffect(st)`: на контактных расах корректирует attitude по сравнению счётов (planets/ships/bases ±5/10) и по относительной силе (`st+100 < rStr => -10`, `st-100 > rStr => +10`), clamp 0..1000. Суммирует `att` = сумма `rBFP` всех рас в состоянии войны. Если мы намного слабее (`st < rStr - 30%`) и уже в войне с этой расой — `askAssistance(i)`. Здесь же выставляются лимиты по `att`: `att>200 => setLimits(4)`, `>400 => setLimits(2)`, `< -200 => setLimits(3)`, `< -400 => setLimits(1)`. **Особенность:** `setLimits` вызывается внутри цикла по расам (многократно), а решение зависит от накопленного `att`; последнее срабатывание выигрывает.
10. `checkOffers(warready)`: обработка входящих/взаимных предложений (см. ниже).
11. Если войн нет — принудительно `setLimits(1)` (defensive). Если войн >1 — ветка пустая (комментарий «need to find someone to make peace with»). Если `warready<35` — `askCeaseFire`. Затем `makeOffers(wc)`.

### Предложения/война/помощь
- `makeOffers(wc)`: `attitude<300` и не мир/не предложен мир → предложить мир (`send=3, offer=2`). `attitude>750` и ceasefire → разорвать в войну (`dipstate=3`). `attitude>650`, не война, `wc==0` (ни с кем не воюем), `rBFP>30` → объявить войну (`send=1` если был мир, `dipstate=3`). Если `offer == dipstate` — очистить offer.
- `askCeaseFire`: всем в войне — если уже есть входящий accept ceasefire/peace, принять (`send=4/5`, состояние 1/2, attitude=0); иначе предложить ceasefire (`send=2, offer=1`).
- `askAssistance(enemy)`: расам в мире (`dipstate==2`) без offer/send шлёт `send=10+enemy, offer=3`.
- `checkOffers`: принимает входящий ceasefire (`accept==1`) при войне, если `warready<50` или воюем с >1 или `attitude<500`. Принимает мир (`accept==2`) если `attitude<250` или воюем с >1. Запрос помощи (`accept 10+x`) принимается только если мы в мире с просителем, `attitude<25`, союзник (`x`) в контакте и в состоянии 1/2 → объявляем войну союзнику (`dipstate=3, attitude=700, send=1`). Взаимные совпадения offer/accept нормализуются; устаревший accept==dipstate подтверждается.

### Лимиты задач флота (`setLimits`)
`sLimits[0..6]`: 0 transports, 1 minelayers, 2 special, 3 defenders, 4 tanker, 5 minesweepers, 6 money transports.
- База (state 0): minelayers=9, transport=0, minesweepers=`enemyMineFieldCount div 3`, money=0. Transport=2 для рас 2..5, у Lizard (2) =14. Defenders=`shipCount div 10`.
- Defensive (1): minelayers=19, transport=0 (Lizard 3), defenders=`shipCount/3`.
- Slight defensive (3): minelayers=12, defenders=`shipCount/5`.
- Slight aggression (4): minelayers=7, defenders=`shipCount/15`.
- Aggressive (2): minelayers=5, transport=4 (Lizard 20), defenders=`shipCount/20`.
Лимиты используются в `ships.pas`/`ship_fre.pas`/`ship_def.pas`/`ship_swp.pas` для ограничения ролей (money transports, mine layers/sweepers, defenders и т.д.).

## 2. Сообщения (`messages.pas`, `turn.pas`)

### Исходящие
- Формируются не напрямую «текстом в чат», а через массив `send[1..11]` (устанавливается дипломатией). `turn.processMessages` при записи хода:
  - `send 1..5` → `sendMessage(msgs[send] + msgfooter, r)` (команда хода $3C, message). 
  - `send 10+x` → `msgs[6] + x + msgfooter` (запрос помощи атаковать расу x).
  - `send 7` → `helpmsg + msgfooter`.
- Шаблоны (`msgs`): `ROMU WAR`, `ROMU OFFER CEASE`, `ROMU OFFER PEACE`, `ROMU ACCEPT CEASE`, `ROMU ACCEPT PEACE`, `ROMU ASSIST <n>`. Footer: `"Romulus Computer AI" / "(send HELP for message codes)"`.
- Это реальная отправка дипломатических сообщений через механику TRN (подтверждено `turn.sendMessage`/командой $3C).

### Входящие
- `parseMessages` читает `msgout.log`, режет по маркеру `*` (6 символов `*` = конец сообщения), передаёт в `identifyMessage`.
- `identifyMessage`: по типу символа. `i` → ion storm; `m` → minefield (`Enemy`/`our`); `r` → `diploMessage`; `z` → `planetFoundMessage` (разведданные о чужой колонии). `f/p` (fleet/planet) явно пропущены: «no longer parsed (information gathered from vcr)».
- `diploMessage`: определяет отправителя по символу (`'0'` аноним → игнор; '1'..'9','A'(10),'B'(11) маппинг; >11 игнор). Ищет `ROMU`; если не ROMU — реагирует только на `HELP` (`send[r]=7`). Для ROMU: `ASSIST x` при `dipstate[r]==2` → `accept[r]=10+x`; `ACCEPT PEACE/CEASE` подтверждает только если был соответствующий `offer`; `OFFER PEACE/CEASE` ставит `accept[r]=2/1`; `WAR` → `dipstate=3, attitude=600, offer/accept=0`.
- Ограничения: понимает только собственный ROMU-протокол; произвольный чат/дипломатия других ботов не интерпретируется (кроме HELP). Сообщения без идентифицированного отправителя бесполезны. Нет переговоров о цене/территории/координации, только фиксированный набор.

### VCR/боевые сообщения (`processVCR`)
- Не «сообщения» в чате, но ключевой источник дипломатии/разведки. Для каждого VCR: ship-ship → удаляет погибший из `targdb` (`shipCombat`); ship-planet → если враг владелец и наш корабль погиб, добавляет `scouted` оценку защиты планеты (beams/bays/fighters из VCR), если выжил — `planetCaptured` (удаляет scout-запись). Любой бой, где противник не мы, помечает `attacked[owner]=true`.

## 3. Разведка, исследование, карта

### Карта (`map.pas`)
- При старте модуля читает `xyplan.dat` (500 позиций). Строит кластеры статически: соседство по расстоянию `< 82` ly, кластер только если размер >3; max 40 кластеров, до 40 планет в кластере. `resetMap` очищает owner и `nscouted`.
- `checkClusters` пересчитывает по текущим `chart[i].owner`: owned (owner==1), враги по расам (owner==c+10), `bigEnemy/ecount`.
- `chart[i].owner` кодирует знание/состояние: 0 неизвестно/не своё, 1 наше, 2 «идём колонизировать» (фрахт), 3 чужая планета (из RST), 4 аморф (nrace==5, в planets), 10+r цель/вражеская известная.

### Источники знаний
- `planets.mapworlds`/`doworlds`: из RST планеты игрока помечаются owner=1; чужие известные (owner>0, не наш) → chart owner=3. `doworlds` также помечает аморфные как 4, ставит fcode (ATT для близких к врагу <100, `PBx` для humanoid и т.п.) — это экономика, но формирует «картину» владения.
- `ships.doShips`: проход по `targetCount` (видимые цели из RST) помечает планеты в радиусе `sqr(speed)+1` от цели как `owner = target.owner+10` (если не наши). Это проекция присутствия флота на карту.
- `messages.planetFoundMessage` (тип `z`, «There are enemy colonists»): извлекает оценку колонистов, наличие базы; оценивает защиту (`defp` из кланов → beams/bays/fighters по формулам sqrt/clamp) и сохраняет в `scouted[]` (max 50, по `id`, обновляется). Источник — сенсорное сообщение о планете.
- `processVCR`: при смерти нашего корабля в бою с планетой сохраняет фактические beams/bays/fighters планеты в `scouted`; при захвате удаляет запись.
- Ion storms / minefields / web mines: парсятся из сообщений (`i/m`), хранятся отдельно (`storms/mines`, max 20/100), используются для навигации/опасности (`inStorm/inMines/enemyMineFieldCount`).

### Разведка/исследование (что есть и чего нет)
- **Явного исследовательского маршрута/«explore unknown» нет.** Нет процедуры обхода неизведанных планет; выбор целей идёт по уже известным объектам (`nearestUnOwnedWorld`/кластеры/цели/базы).
- Роль «скаута» косвенная: в `ship_fre.freighterC` корабль с `bcount>0` (имеет beams) считается развед/utility и назначается `moneyTransport` (комментарий «Scout ship! transport money!»). В `ships.doShips` при `stasks[6]<2` малый боевой (`task $1`) может стать `moneyTransport`.
- `moneyTransport` курсирует между `moneySupply` и `moneyDemand` (снабжение деньгами/экономический шаттл), а не исследует туман войны; разведэффект возможен лишь как побочный от движения (**гипотеза, но роль названа Scout в коде**).
- `scouted[]` хранит данные, `isScouted` есть, но **не используется вне `map.pas`** (поиск по src). Значит оценка защиты планет фиксируется, но в боевой логике напрямую не читается (возможна недоделка/legacy).
- `targdb` — база видимых целей кораблей (не планет-разведки): обновляется из `getTarget()`; первые 49/`i<50` подтверждают/перезаписывают запись, остальные — только уточняют hull для известного id+owner. Чужие записи, совпавшие с нашими кораблями, удаляются.

## 4. Целеуказание / база целей (`targdb.pas`, `ship_att.pas`)

- `targdb`: массив до 500 целей (`dbtarg`). `targetdb()` копирует текущие цели из RST; `shipCombat(id)` удаляет погибший корабль. API для дипломатии/ИИ: `warshipCount(race)`, `warshipFP(race)` (сумма firepower hull по расе в DB).
- `ship_att` ведёт оперативные структуры атаки (не в targdb): `attackdata` с зонами ответа (`dloc/dmag/dsc` по близости вражеских warship к нашим мирам), списком атакуемых планет (`attack[]`, защита от double-target) и атакуемых кораблей (`targship/targfp/targatfp`, чтобы не перевыделять огонь).
- Выбор цели корабля (`findTargetShip`): среди `targetCount` ищет вражеский/`intendWar` корабль (`isEnemy` или intendWar), не перегруженный по назначению (`canTargetShip`), предпочитая больший FP; при равенстве — ближе. Если цель ближе к своей планете, чем к нам (`npd<td`) — лететь на планету-перехват (`action=1,target=planet`) вместо прямого intercept. Назначение учитывает FP атакующего.
- Выбор цели-планеты (`findTargetPlanet`): ближайший вражеский/не-наш мир (owner==3 или `isEnemy(owner-10)`), доступный `canAttack`; затем предпочтение планетам в собственных кластерах, где есть враг `bigEnemy` и он enemy, минимизируя расстояние от нашего мира до цели. Помечает `addAttack`.
- `nastyShip`: ищет очень сильную цель (`maxf=41`), но преследует только если её FP больше `maxfp` нашей расы (т.е. реально опасная).
- Использование дипломатии: таргетинг/ответ/мины опираются на `isEnemy/intendWar/rBFP`; `aggressive` позволил бы добивать планеты без иных условий, но флаг мёртв.

## 5. Расовые профили (1..11)

Общие: движение/warp/налоги/строительство — см. `ROMULUS-ECONOMY-LOGIC.md`, `ROMULUS-MOVEMENT-LOGIC.md`; колонизация/freighter — `ROMULUS-COLONIZATION-LOGIC.md`; бой/роли — `ROMULUS-MILITARY-LOGIC.md`. Ниже только расовые ветки, видимые в diplo/messages/scout/targeting/ship roles.

| Раса | Ключевые ветки в коде (дипло/разведка/флот/экономика) | Профиль |
|---|---|---|
| 1 Fed | `setLimits`: transport=2 (как у 2..5). `ship_fre`: нет спец. ветки. `planets`: PBx для humanoid (до 9), обычный mc. В бою/строю спецкорабли Fed (Loki/Nebula и т.д.) описаны в military/economy отчётах. | Универсал; дипломатия общая; разведка не особая. |
| 2 Lizard | `setLimits`: transport **14** (normal), 3 (def), 20 (aggr) — максимальная наземная/транспортная агрессия. `ship_att.Transport`: Lizard-грузовики (hull 15/47) — особая логика захвата/beam-down кланов (до 20 кланов, учёт tech defenses), priority на не-Lizard планеты; может грабить/перевозить. | Сильный ground-assault/transport. Дипломатия общая, но лимиты толкают в захват. |
| 3 Birdman | Transport 2. Спецкорабли/полет — в movement/military. | Общий дипломатический профиль. |
| 4 Fascist | Transport 2. Glory device/особые задачи — в военной логике (task $800/спец). | Общий дипло-профиль. |
| 5 Privateer | Transport 2. Грабёж/клок/эвакуация денег — в economy/military (`moneyTransport`, tow/rob специализации по hull). | Экономический рейдер; moneyTransport важен. |
| 6 Cyborg | `ship_fre.colonyFreighter`: особая ветка borg-assimilation — у планеты без базы может beam up humanoid colonists; при выгрузке `ns=14, uc=1`, особая загрузка (`cs/15`). `shipMaintenance`: self-repair в пути (`speed=0, mission=9`) при повреждении. | Ассимиляция/ремонт; дипломатия общая. |
| 7 Crystal | `planets`: `mc = 1000*temp` (предпочтение горячих), amorphous помечается owner=4. Mine/web поведение в минных/движении (web mines распознаются). | Территориально-температурный профиль; web-мины учитываются как опасность. |
| 8 Empire | Спецкорабли SSD/Gorbie — в military/economy. | Общий дипло-профиль, сила через тяжёлые hull. |
| 9 Robots | `FighterFactory` активна для `player>8`; fighter build mission. `shipMaintenance`: для carriers/factory при player>8 может строить fighters (`lfm`), minelayer/fuel нюансы. | Carrier/fighter экономика. |
| 10 Rebels | `player>8`: FighterFactory; также `mission=9` не ставится как у 9/11 в одном месте (`not(player=10)`), но строит fighters. | Carrier/fighter, чуть отличная логика миссий. |
| 11 Colonies | `player>8`: FighterFactory. | Carrier/fighter экономика. |

Общее по расам в дипломатии: **формул различия в `diplo.pas` почти нет**, кроме Lizard transport limits (и транспортных лимитов 2..5 =2). Остальные расовые различия проявляются в экономике/корабельных ролях/спецкораблях (см. связанные отчёты).

## 5.1 Что Romulus не делает (по коду)

- Не ведёт долгосрочный дипломатический договор/альянс-объект: только `dipstate/attitude/offer/accept/send`; нет shared intel, нет совместных операций кроме косвенного `ASSIST` (просит атаковать X).
- Не отправляет произвольные координационные сообщения: только фиксированные ROMU-шаблоны + HELP.
- Не исследует неизвестные планеты активным роутингом: нет цели «nearest unexplored»; движение к неизвестному появляется через экономику/колонизацию/атаки на известные цели.
- Не использует `isScouted` оценку защиты при выборе атаки (данные пишутся, но не читаются).
- Не включает `aggressive` режим (флаг не задаётся), хотя атака планет в `ship_att` на него завязана.

## 6. Сильные и слабые стороны (evidence-backed)

### Сильные
- Динамическая оценка силы: `raceStrength` = реальный warship FP из `targdb` + оценка недовиденных кораблей по score + базы/планеты.
- Пограничный анализ (`borderBalance`): считает баланс FP в радиусе 200 ly от border worlds и число миров под минами (`rMFI`) — влияет на attitude (`+rBFP/10`) и `intendWar` при слабой границе.
- Контекст лимитов флота: defensive/aggressive/slight режимы меняют доли defenders/minelayers/transports/minesweepers под ситуацию (война/att).
- Реакция на события: VCR атаки → `attacked` → война/attitude 1500; входящие ROMU предложения обрабатываются; ceasefire при низкой готовности.
- Анти-«мультивойна» поведение: при нескольких войнах легче принимает мир/ceasefire; при отсутствии войн не лезет (кроме high attitude+готовность+граница).
- Target DB + анти-перенацеливание (`canTargetShip` по суммарному назначенному FP) и защита от двойной атаки планет.
- Учет мин/штормов/ионных бурь в навигации и сообщений; minesweeper роль.

### Слабые / ограничения
- `aggressive` флаг мёртвый: никогда не устанавливается, но проверяется в `ship_att` для атаки планет — ветка фактически недостижима.
- `dipstate==0` считается врагом (`isEnemy`), а контакт по видимой цели сразу делает dipstate=3; из-за `resetDip` каждый ход состояние переинициализируется (**реконструкция, не долгосрочная память**).
- `setLimits` вызывается многократно в `scoreEffect` внутри цикла по расам; итог зависит от порядка/накопления `att` (грязная логика).
- Ветка `ch>1` («need to find someone to make peace with») пустая.
- Разведка пассивная: нет активного exploration неизвестных планет; `isScouted` не используется; scout-роль = moneyTransport побочно.
- Дипломатия примитивная: только ROMU-протокол, только war/cease/peace/assist/help; нет координации, обмена, учёта репутации вне attitude/attacked/score/border.
- `territoryCheck` при чужой мине добавляет +5 владельцу ближайшего мира к мине (может шуметь/ошибаться по атрибуции).
- Сообщения отправляются всем подходящим расам по `send[]`, но логика выбора ограничена простыми порогами; союзничество не моделируется (кроме временного «assist» через объявление войны).

## 7. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/условия (код) |
|---|---|---|
| Выжить и выбрать врагов | Оценить контакт/силу/границу | contact по target или <300 ly; `raceStrength`; `borderBalance` (FP±, mine count); `intendWar` при attitude>650 или rBFP<50. |
| Реагировать на агрессию | Зафиксировать атаку → война | VCR/planetFound через бой: `attacked[r]=true`; в `doDiplomacy` attacked и не war => `dipstate=3, attitude=1500`. |
| Управлять напряжением | Корректировать attitude | score compare ±5/10; сила ±10; ceasefire +10/ход; territory/clusters +; mine over own planet +5 to mine-owner; enemy in our radius +FP+1; large-enemy pressure -100 другим. |
| Не воевать лишнее | Мир/перемирие/assist | warready<35 => askCeaseFire; checkOffers принимает ceasefire при слабости/мультивойне; makeOffers даёт peace при attitude<300, войну при >650 и свободны. |
| Конвертировать дипломатию в действия | Лимиты флота + таргетинг | `setLimits` по режиму; `ship_att`/`ship_def` используют `isEnemy/intendWar`, target DB, attack assignment. |
| Разведывать/знать карту | Собирать пассивные данные | XY map + кластеры; targets из RST → chart owner 10+r; planetFound/VCR → `scouted`; mine/storm парсинг; targdb из targets. |
| Коммуницировать минимально | ROMU messages | send[] → $3C TRN; parse only ROMU/WAR/OFFER/ACCEPT/ASSIST/HELP. |

## 8. Таблица формул/порогов/констант/якорей

| Константа/формула | Значение/логика | Якорь | Уверенность |
|---|---|---|---|
| Attitude старт/сброс | 500, dipstate=0 | `diplo.resetDip` | высокая |
| isEnemy | `dipstate==3 or dipstate==0` | `diplo.isEnemy` | высокая |
| intendWar | `attitude>650 or rBFP[r]<50` | `diplo.intendWar` | высокая |
| Contact | есть target race или dist до миров <300 | `diplo.checkContact` | высокая |
| Потеря контакта | no contact & dipstate>0 => reset to neutral/0 | `checkContact` | высокая |
| War on attack | `attacked && dipstate!=3 => attitude=1500, dipstate=3` | `doDiplomacy` | высокая |
| Ceasefire cooling | `dipstate==1 => attitude+=10` | `doDiplomacy` | высокая |
| Border effect | `attitude += rBFP div 10` | `doDiplomacy` | высокая |
| raceStrength | `warshipFP + avgFP*(shipScore-warshipCount) + 50*baseScore + planetScore` | `diplo.raceStrength` | высокая |
| borderBalance radius | враг в 200 ly от border world; mine influence <300 ly | `borderBalance` | высокая |
| Territory cluster bonus | +am/4 (small) … +am (size>30), am=40 no-war else 10 | `territoryCheck` | высокая |
| Mine-on-own-world | nearest enemy to minefield owner gets `attitude+5` | `territoryCheck` | средняя (атрибуция грубая) |
| Intrusion radius | `min(108, distToNearestEnemyWorld/2)` | `territoryCheck` | высокая |
| War-ready attack trigger | no wars & warready>85 => `territoryAttack` (+100 biggest cluster enemy) | `doDiplomacy` | высокая |
| Large enemy check | stronger war/hostile enemy => others `attitude-100` | `largeEnemyCheck` | высокая |
| scoreEffect | score comps ±5/10, strength ±10, clamp 0..1000 | `scoreEffect` | высокая |
| Ask assistance | at war & `st < rStr - 30%` => ask allies (`dipstate==2`) | `scoreEffect/askAssistance` | высокая |
| setLimits modes | 0 normal,1 def,2 aggr,3 slight def,4 slight aggr | `setLimits` | высокая |
| Limits defaults | mine layers 9/19/12/7/5; defenders shipCount/10,/3,/5,/15,/20; transport 0/0/4 (Lizard 14/3/20) | `setLimits` | высокая |
| Ceasefire ask | warready<35 => offer ceasefire to all war enemies | `askCeaseFire/doDiplomacy` | высокая |
| Offer peace | attitude<300 => offer peace | `makeOffers` | высокая |
| Declare war | attitude>650, no wars, rBFP>30 => war (send WAR if peace) | `makeOffers` | высокая |
| Ceasefire break to war | attitude>750 and dipstate==1 => dipstate=3 | `makeOffers` | высокая |
| Help acceptance | accept 10+x, attitude<25, at peace, target in peace/ceasefire => war on x, attitude 700 | `checkOffers` | высокая |
| Message protocol | ROMU WAR/OFFER CEASE/OFFER PEACE/ACCEPT CEASE/ACCEPT PEACE/ASSIST n; HELP reply | `messages.pas`, `turn.processMessages` | высокая |
| PlanetFound defense estimate | beams=`round(sqrt(defp/3))` (+base bonus), bays=`trunc(sqrt(defp))` (+5 base), fighters=`round(sqrt(defp-0.75))` (+60 base) | `planetFoundMessage` | средняя (формула эвристическая) |
| Cluster build | distance < 82, size > 3, max 40 clusters * 40 planets | `map.findClusters` | высокая |
| Scout storage | `scouted[1..50]`, updated by id; not consumed by decisions | `map.addScouted/isScouted` | высокая (неиспользование подтверждено grep) |
| Scout role | beam-capable freighter (`bcount>0`) => `moneyTransport` | `ship_fre.freighterC` | высокая |
| Targdb | max 500; i<50 confirmed overwrite, i>=50 only hull update by id+owner; own-ship ids removed | `targdb.targetdb` | высокая |
| Aggressive flag | declared, never assigned; gates planet attacks in ship_att | `diplo` decl + grep | высокая |
| Race limits diff | Lizard transport 14/3/20; others 0/2/4 | `setLimits` | высокая |
| Borg/Cyborg traits | humanoid pickup no-base, unload 1 clan/14 supplies, self-repair mission 9 | `ship_fre`, `ships.shipMaintenance` | высокая |
| Crystal trait | mc = 1000*temp; amorphous marked owner=4 | `planets.doworlds` | высокая |
| Carrier races 9-11 | FighterFactory active when player>8 | `ships.FighterFactory` | высокая |

## Ограничения анализа
- Динамика реальной игры зависит от `shipstat` save/load (часть состояния могла сохраняться) — не раскрыто полностью в прочитанных файлах (**гипотеза**).
- `ship_att`/`ship_def` прочитаны выборочно; точные веса выбора целей/защиты могут иметь дополнительные ветки.
- Эмпирические файлы `19_dec_PROBES.md`, `PROBE100-EARLY-COLONIZATION.md` использованы как контекст названий/существования, но числовые выводы здесь опираются на код.

## Доп. детали реализации (якоря)

- **Warship/готовность:** `isWarship` = task bits $01/$02/$04/$08, но $80/$200/$400 исключают; $80 в `shipclas` = terraformer, $200 alchemy, $400 refinery. `isReady` ложь для ctask $1000 repair, $2000 load ordnance, $4004 ionstorm, $4002 tanker (`diplo.isWarship/isReady`).
- **Targdb подтверждение:** `i<50` → точное совпадение по id заменяет запись; `i>49` → «угадка», обновляется только hull если id+owner совпали. После обновления записи, совпавшие с собственными `shipCount` id, удаляются (`targdb.targetdb`).
- **Defense zones (`ship_def`):** зоны строятся от own minefields + nearestOwnedWorld к вражеским `dbtarg` (сначала `isEnemy`, потом `intendWar`, потом остальные) + humanoid worlds. Радиус/нагрузка зоны учитывается при выборе minelayer/defender; mine zone помечается radius+150 после выбора (`pickMineZone/flagMineZone`).
- **Minesweep (`ship_swp`):** активен для боевых кораблей с beams>=4 при свободном лимите `sTasks[5]<sLimits[5]`; предпочитает enemy minefield (не web), чья ближайшая вражеская планета принадлежит `isEnemy`; при sweep использует speed=eng/4 в мине, mission=2, может укрыться на nearestOwnedWorld.
- **MoneyTransport (`ship_fre`):** не боевая разведка. Пустой → едет на `moneySupply`, грузит (`load`), везёт на `moneyDemand`; полный → выгружает и возвращается. Назначается, когда мало money transport (`stasks[6]<2`) и/или beam-корабль.
- **Перехват целей (`ship_att`):** при выборе корабля-цели если цель ближе к своему миру (`npd<td`), атакующий идёт к планете (`action=1`) для перехвата, а не в прямой chase. Назначение цели записывает `targatfp += attackerFP` (контроль overkill).
- **Сообщения turn:** команда $3C, параметры player/recipient, тело шифруется +13 по байтам (`turn.writeCommand/sendMessage`); максимум 20 сообщений (`mcount`).
- **Карточка владения:** `ships.doShips` помечает планеты в радиусе `sqr(target.speed)+1` вокруг видимой вражеской цели как owner `10+target.owner` (динамическая проекция угрозы).

