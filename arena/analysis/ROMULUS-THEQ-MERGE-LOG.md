# Romulus × The Q: журнал сравнения и сборки сильнейшего бота

Начато: 2026-12-19. Правило пользователя: за основу берём Romulus; сравниваем
по элементам стратегии на уровне **логики** (какие проверки, приоритеты,
формулы и решения), а не на уровне конкретного кода; в результирующий бот
пишем ту логику, которая сильнее. Код меняем только после выбора логики.

## Формат записи

Каждое действие анализа: время, что сделано/изучено, что выяснено, какое
принято решение (или «решения пока нет»). Итоговые решения по модулям — в
`ROMULUS-THEQ-MODULE-DECISIONS.md` (создаётся по мере завершения модулей).

## Журнал

### 2026-12-19 — старт, декомпозиция

- **Действие:** получена цель: сравнить Romulus и The Q по элементам
  стратегии; экономическое развитие — первый модуль; затем собирать
  сильнейшего на базе Romulus.
- **Разведка источников:**
  - Romulus: `bots/tournament/romulus-native/src/*.pas` (Free Pascal),
    `empire.pas` (планетарная полезность/экономическое состояние),
    `bases.pas` (базы, техи, stores, постройка/снабжение/ремонт),
    `planets.pas` (налоги, счастье, производство, снабжение/спрос),
    `ship_fre.pas`/`shiputil.pas` (фрахт/колонизация/снабжение),
    `turn.pas` (TRN-приказы); эмпирика — пробы 18_dec/19_dec.
  - The Q: `arena/analysis/THEQ-PHASES-DETAILED.md`,
    `THEQ-DECISION-LOGIC.md`, `THEQ-BUILTINS.md`,
    `19_dec_PROBES.md`; экономические фазы — `Performing starbase
    functions`, `Spare Resources Utilized`, `Cyborg Economy Check`,
    `Final Economy Check`, `Ship Final Fuel Check`, а также
    `processing ship data`/`assigning ship orders` в части логистики.
- **План модуля «Экономическое развитие»:**
  1. Извлечь иерархию целей/правил Romulus (планетарная экономика, налоги,
     постройки, базы/техи/stores, корабли, колонизация как экономический
     контур, распределение ресурсов).
  2. То же для The Q (декомпозиция верхнеуровневого императива на
     подзадачи, проверки и формулы).
  3. Сравнить по критериям: полнота контура, качество приоритизации,
     обратная связь/адаптивность, устойчивость к нехватке ресурсов,
     масштабируемость на империю, объяснимость/проверяемость, известные
     провалы и ограничения.
  4. Вынести решение по каждому подмодулю экономики: чья логика сильнее
     и что берём в результирующий бот (Romulus / The Q / синтез).
- **Решение:** модуль анализа — экономическое развитие; код не трогаем.

### 2026-12-19 — запуск сбора доказательной базы

- **Действие:** запущены два параллельных субагента: извлечение логики
  экономического развития Romulus и The Q (структурированные карты
  логики, без изменения кода).
- **Ожидаемые артефакты:** `ROMULUS-ECONOMY-LOGIC.md`,
  `THEQ-ECONOMY-LOGIC.md`.

### 2026-12-19 — промежуточный разбор Romulus и The Q (собственная сверка)

- **Действие:** прочитаны ключевые файлы Romulus (`empire.pas`, `planets.pas`,
  `bases.pas`, `ship_fre.pas`, `turn.pas`) и сводки/фазы The Q
  (`THEQ-PHASES-DETAILED.md`, `19_dec_PROBES.md`).
- **Что выяснено (Romulus):**
  - `planetUtility` (0..3) и `planetEconomicState` (0..4) классифицируют
    планеты; `EmpireState` считает глобальные агрегаты (colplan, baseReady,
    ammunition, fuel, минералы, money).
  - Налоги: итеративная подстройка `ctax`/`ntax` под целевую дельту счастья
    (`ctax` d=2/-2 при CHappy>90; `ntax` d=1/-1 при NHappy>90, d=10 при
    NHappy<80), отключение ctax при CHappy<70, доходе <5, корректировка для
    роста при colonists<1000; особый `b=100` для расы 7; `ngov` у нативов.
  - Производство: фабрики (до `maxfact`, 3mc+1sup; после t10 за supplies) →
    шахты (до `maxmine`, лимит 150/175/500 от нативов, 4mc+1sup; после t10)
    → defense (10mc+1sup); продажа излишка supplies>100 на базе; база при
    credits>899 и минералах 401/119/339.
  - Базы: `hulldemand` (колонизаторы 13 до t50→5, снабженцы `2+nworlds/25`,
    боевые/носители/спец), `upgradeTech` до 6 за `tech*100`, инвентарь
    деталей, `chooseHull` (приоритет фрахтовщиков ради экономики, потом
    special/боевые), `buildShip` с проверкой стоимости/наличия, `loadSupplies`,
    `loadTorps`, `fixShips`, refits, recycle, продажа supplies>10000.
  - Колонизатор: грузит половину трюма колонистами + supplies, идёт к
    `nearestUnownedWorld`, выгружает 25/50/100/всё по `planetUtility`;
    в пробе 2 Romulus: 37–42 планеты, 10–13 баз.
- **Что выяснено (The Q):**
  - Глобальные кластеры/MEMO, расовые `var1..var11`, налоги (высокий
    `taxC`, `taxN`~10; `Final Economy Check` снижает `taxN` по формуле
    `base=natives*SPI/5000`; `Cyborg Economy Check` race6: `taxN=100` /
    `happinessN-40`), `Spare Resources` (богатая планета → supplies/cash на
    свой фрахтовщик), `Performing starbase functions` (базы/техи/stores/
    shipyard/фабрики/шахты/SDI/fcode/fighters/defense), `processing ship
    data`/`assigning ship orders` (кластерный спрос/предложение, радиусы
    810–8000), `Ship Final Fuel Check`.
  - В арене The Q: 1–3 планеты, 1 база; фрахтовщики возят по 1000
    колонистов, но unload/колонизация почти не доезжают; 714–1342 skipped
    HOST-полей на расу за 50 ходов и бюджетные отсечки; счёт 616 (probe2)
    против 7433 у Romulus при 4 расах.
- **Решение (экономическое развитие):**
  - **Победитель верхнеуровневой логики — Romulus**: замкнутый,
    детерминированный, проверяемый по ресурсам контур, эмпирически сильная
    экспансия/экономика и совместимость с TRN.
  - **Из The Q берём точечно:** native-tax/Cyborg-формулу (с сохранением
    Romulus-защиты роста/дохода), расовые профили как policy-слой,
    `Spare Resources` (богатая планета → фрахтовщик) и кластерный
    спрос/предложение как кандидаты на A/B; НЕ берём host-side модель затрат
    и правки HOST, колонизатор с 1000 колонистов без плана выгрузки.
  - Зафиксировано в `ROMULUS-THEQ-ECONOMY-COMPARISON.md`.
- **Следующее действие:** дождаться двух отчётов субагентов
  (`ROMULUS-ECONOMY-LOGIC.md`, `THEQ-ECONOMY-LOGIC.md`), сверить детали и
  уточнить решение; затем перейти к модулю «Колонизация/экспансия».

### 2026-12-19 — получен отчёт по экономике Romulus

- **Действие:** завершён разбор Romulus (`ROMULUS-ECONOMY-LOGIC.md`,
  субагент DeepSeek 4.1 Flash free, 238 строк).
- **Что добавилось к сравнению:**
  - Romulus ведёт **адаптивные доли ролей фрахтовщиков**:
    `colonyFreighter` доминирует при `colplan<61`, доля supply-фрахтовщиков
    растёт с дефицитом `baseReady`, миграция ~20%; `moneyTransport`/scouts
    возят деньги; tanker — к планетам с `Nmined<200` и кораблями.
  - `planetEconomicState` и `demand/supply` образуют глобальный контур
    обратной связи: база просит credits до 10000, минералы до 500/1000
    (humanoid 4000), supplies 1000; обычная колония — 50 supplies;
    кандидат в базу — ровно 900mc+402T/120D/340M.
  - Базы: `upgradeTech` поднимает E/H/W/T до 6 по `tech*100`;
    `hullDemand` с расовыми `FleetModifier`; приоритет
    warship < special < large freighter < colony freighter < alchemy
    (экономика/экспансия важнее обычной войны); `buildShip` проверяет
    стоимость и склад, оставляет 150mc; `recycle` освобождает слоты.
  - Слабые места: нет глобального планировщика/ETA/резервирования,
    логистика жадная локальная, тех-апгрейд в `upgradeTech` ограничен 6,
    налоги не бюджетируются под покупку, военный спрос конкурирует с
    экономикой; Borg-ветка (1 колонист) хрупка вне Borg-экономики.
- **Решение:** без изменений — **Romulus остаётся победителем
  верхнеуровневой экономической логики**. Уточнение: слабое место Romulus
  (нет глобального планировщика/резервирования) — именно та область, где
  логика The Q (кластеры/MEMO/спрос-предложение) может дать усиление; это
  кандидат на следующий слой, а не замена контура.
- **Ожидается:** отчёт по экономике The Q (`THEQ-ECONOMY-LOGIC.md`) для
  финальной сверки; затем модуль «Колонизация / экспансия».

### 2026-12-19 — получен отчёт по экономике The Q; финализация модуля

- **Действие:** завершён разбор The Q (`THEQ-ECONOMY-LOGIC.md`, 243 строки,
  субагент DeepSeek 4.1 Flash free), сверен с `ROMULUS-ECONOMY-LOGIC.md`.
- **Что добавилось:**
  - Налоговая формула The Q `0xe54e` близка к Romulus
    (`target=1000-sqrt(colonists)-(mines+factories)/3-3*abs(temp-50)`, пороги
    счастья 70/40, отдельная ветка Crystals), плюс финальный clamp
    `base=natives*SPI/5000` и Cyborg-правило; Romulus сильнее в защитах
    роста/дохода/молодых колоний.
  - The Q сильнее в **тех-целях и бюджете апгрейда**: `current*100` из
    `money+supplies-reserve`, цели по `var7/8/12/14/25`; Romulus
    `upgradeTech` ограничен 6 и тратит только credits.
  - The Q: явная таблица `var1..var14` для 11 рас, threat-gated
    защита/техи (радиусы 830/2000), Spare Resources (factories>20 →
    supplies/cash на фрахтовщик до 10000), Final Fuel из `planet.neu`,
    планирование минералов `0x11c08` (fcode alm/alt/ald, радиус 830).
  - В арене The Q host-side логистика/колонизация не материализуется
    (1–3 планеты, 1000 колонистов на борту), бюджетные отсечки
    714–1342 skipped HOST-полей на расу.
- **Решение (финальное для модуля «Экономическое развитие»):**
  основа — **Romulus closed-loop**; точечно берём из The Q: (1) тех-цели и
  бюджет с резервом, (2) native-tax/Cyborg/Crystals формулы поверх
  Romulus-защит, (3) `var1..var14` как расовый policy-слой, (4) Spare
  Resources и кластерный спрос/предложение/радиусы — кандидаты A/B,
  (5) threat-gated защиту/техи, (6) финальный fuel safety-pass.
  Не берём host-side правки HOST, модель цен The Q, 1000-колонистные
  рейсы без выгрузки и случайные fcode-ветки без проверки.
- **Артефакты:** `ROMULUS-ECONOMY-LOGIC.md`, `THEQ-ECONOMY-LOGIC.md`,
  `ROMULUS-THEQ-ECONOMY-COMPARISON.md` (раздел 5).
- **Следующее действие:** модуль «Колонизация / экспансия» — сравнить
  логику Romulus `colonyFreighter`/target selection против The Q
  `Utility Ship Assignments`/`processing ship data`/`assigning ship orders`.

### 2026-12-19 — запуск модуля «Колонизация / экспансия»

- **Действие:** экономический модуль закрыт (итог — `cd61fcc`);
  запущены два субагента на извлечение логики колонизации/экспансии
  Romulus и The Q. Код не меняется; ждём отчёты для сравнения.

### 2026-12-19 — получен отчёт по колонизации Romulus

- **Действие:** завершён разбор `ROMULUS-COLONIZATION-LOGIC.md` (~220 строк,
  субагент DeepSeek 4.1 Flash free).
- **Что выяснено:**
  - `nearestUnownedWorld` — только ближайшая планета с `owner==0`, без
    оценки климата/нативов/минералов/угрозы/ETA; цель резервируется
    `chart.owner=2`, снимается при срыве/залипании.
  - `colonyFreighter` берёт у `nearestColonySupply` половину трюма
    колонистами (~100 col + 100 sup для cargo 200), оставляет 100
    колонистов на источнике; выгружает по `planetUtility` 25/25, 50/50,
    100/100 или всё; остаток груза может сразу идти на следующую цель;
    Borg: 1 col + 14 sup + подъём гуманоидов.
  - Доли `freighterC`: `targcol` падает с ростом `colplan` (~100% при 0),
    `targsup=100-baseReady`, `targmig≈20%` (фактически fallback);
    beams→moneyTransport, cargo>600→supply, owner=1/2/3 сохраняет роль.
  - Поддержка: demand/supply (`doworlds`) — молодая колония 50 sup + до
    climate cap колонистов; `migrationFreighter`/`supplyFreighter`/
    `moneyTransport`/`tanker`; налоги/рост/стройка — как в экономическом
    модуле; явного спасения 0-pop нет.
  - Масштаб: `hulldemand[0]=13` (потом 5), `hulldemand[1]=2+nworlds/25`,
    ограничители hull/tech/resources/ship limit/топливо/500.
  - Сильные: массовость и полноценные колонии (эмпирика: 39.2 планеты/расу
    в probe2, 80 планет/6 рас к t20 в 100-ходовой пробе, почти без dead).
  - Слабые: жадный nearest без качества/ETA, примитивное резервирование,
    нет приоритета «поднять старые колонии», мёртвая migration-доля,
    риск слабых/дальних колоний, слабая реакция на угрозы.
- **Решение:** пока нет — ждём отчёт по колонизации The Q
  (`THEQ-COLONIZATION-LOGIC.md`) для сравнения и решения по модулю.

### 2026-12-19 — получен отчёт по колонизации The Q; финализация модуля

- **Действие:** завершён разбор `THEQ-COLONIZATION-LOGIC.md` (201 строка,
  субагент DeepSeek 4.1 Flash free); сверен с
  `ROMULUS-COLONIZATION-LOGIC.md`.
- **Что выяснено:**
  - AST-проверка не подтвердила «литерал 1000 колонистов» как правило
    загрузки: The Q грузит/выгружает доступные объёмы (`ship.col`,
    `freeCargo`, `planet.colonists-memo[6]`, расовые коэффициенты).
  - Для freighter 16/17 `processing ship data` ставит `unplanet/unCol=
    ship.col/unSup/mission=11`; для своей планеты прямо добавляет
    colonists/supplies; для пустой планеты utility-посев 1 клана
    (`0x982b`: `col--, unCol++, unplanet, memo[2]=1`), затем подвоз
    через demand/assigning orders.
  - Кластеры/учёт: `memo[12]/[14]`, спрос `memo[6]`, обеспечено
    `memo[22]`, активность `memo[2]`, угрозы `memo[16]` (враг ≤830),
    радиусы 810..8000, перераспределение избытка `0xe3e2`.
  - Utility/расовые: терраформеры 3/8/64 по temp, race2 hull24 до 3,
    hull39/41 species5, hull42 грузит колонистов, race>=9 квоты
    100/101/72/82, hull105 к дому; threat mark/coordination message.
  - В PHost-арене 1–3 планеты — ограничение неполного HOST→TRN моста.
- **Решение по модулю «Колонизация / экспансия»:**
  - **Победитель — Romulus:** полный пакет (25–100 colon + 25–100 sup),
    адаптивные доли ролей, немедленная жизнеспособность колонии,
    подтверждённая массовая экспансия.
  - **Берём из The Q:** оценку качества цели/угрозы (радиус 830),
    глобальный учёт спрос/обеспечено и радиусы 810..8000/перераспределение
    (A/B), расовые/терраформерные колонизаторы как policy-слой,
    идею координации/подвоза; плюс собственное правило спасения
    0-pop колоний (синтез).
  - **Не берём:** host-side смену владельца/выгрузку как стратегию,
    1-клановый посев без подвоза, неподтверждённые 1000-колонистные
    рейсы, случайные fcode-ветки.
  - Детали — `ROMULUS-THEQ-COLONIZATION-COMPARISON.md`.
- **Следующее действие:** модуль «Военные корабли: постройка на базе, роли,
  вооружение, назначения, миссии и оборона».

### 2026-12-19 — запуск модуля «Военные корабли / миссии / оборона»

- **Действие:** модуль колонизации закрыт (коммит `f9d1b43`); запущены
  два субагента: военно-флотовая логика Romulus и The Q (постройка на базе,
  роли/корпуса, вооружение/торпеды/fighters, назначения/цели, миссии,
  оборона/угрозы, отношения/расовые ветки). Код не меняется.

### 2026-12-19 — получен отчёт по военной логике The Q

- **Действие:** завершён разбор `THEQ-MILITARY-LOGIC.md` (216 строк,
  субагент DeepSeek 4.1 Flash free).
- **Что выяснено:**
  - флот — часть централизованного MEMO-плана; warship-кандидат:
    свой, `memo[30]==0`, `memo[36]==0`, `memo[33][hull]>5`;
  - торпедные цели по hull `memo[34/35]` → target `(35+34)/2`;
    `Warship Arming` перераспределяет торпы между своими с тем же tube и
    догружает с базы `0xff6a`; `Armament Check` проверяет готовность,
    низкие торпы/повреждение → `memo[30]=1`, waypoint к снабжению/ремонту,
    supplies до `damage*5`;
  - `Planetary Firepower Check` — тяжёлая оценка угроз/сил (distance,
    race_relation, радиусы 3600/850/1650/3400, MEMO);
  - `Warship Assignments`: Privateer (race5) rob/tow; иначе выбор
    вражеской цели по relation==0, `memo[49]==1`, max `memo[33]`,
    mission 7; `Warship Missions`: colonize-assist, weak/damaged →
    `0x7949`, mission 3 fcode `mdq/md1`, Privateer support, intercept/tow,
    fallback mission 2/enemy 6;
  - `Default Mission`: `mission_group` + firepower-порог
    (`beams*weapon^2*memo[0][98] >= 500`) → 2, иначе Birdmen 9/Cyborg? 10;
    Privateer 9; Lizard 9 + налоговый бонус;
  - `Enemy Set`: self-enemy очистка, `memo[20]` owner/coords, ближайший
    враг ≤870;
  - `Ship Movement`: hyperjump hull 51/77/87 при `dist(0,0,waypoint)>=2000`
    и `memo[2]==0` → `fuel=min(fuel+51,maxFuel)`, `HYP`, warp 1; иначе
    waypoint/warp/fuel шагами `warp^2*10(+9)`, gravity bonus, обход,
    jitter ±2, дозаправка из `planet.neu`;
  - оборона: threat mark `memo[16]` ≤830, fcode ATT/NUK/mkt scan 2000,
    fighters/defensive builds; отношения `race_relation` 0=враг,
    1=друг/допустимый.
- **Решение:** пока нет — ждём отчёт по военной логике Romulus для
  сравнения и решения по модулю.

### 2026-12-19 — новые указания пользователя: полный цикл до RomQ_bot и проб

- **Цель:** завершить сравнение Romulus × The Q по всем разделам
  (экономика, война, постройка кораблей, выбор целей/маршрутов, дипломатия,
  разведка, расовые профили), собрать список улучшений, пропатчить
  Romulus в нового гибрида **RomQ_bot**, затем прогнать пробы:
  1. 50 ходов: Romulus (1,3,6,9,7) vs RomQ (2,4,8,10,11);
  2. 50 ходов, зеркально: RomQ (1,3,6,9,7) vs Romulus (2,4,8,10,11),
     вселенная — полная копия первой пробы (те же начальные условия);
  3. 100 ходов: RomQ (1,2,10,11), Romulus (1,6,7,9), mpBot (3,4,5) —
     **в расах пересечение (раса 1) и пропуск расы 8; требуется
     уточнение у пользователя**;
  по окончании — анализ действий (сходимость к верхнему действию и т.д.),
  метрики, общая база VPA для всех проб.
- **Правило:** Romulus как бот сохраняем отдельно; RomQ_bot — отдельный
  гибридный бинарник/лаунчер на базе Romulus; код меняем после списка
  улучшений, с тестами.
- **Текущее состояние:** военный модуль — ждём отчёт Romulus; запускаю
  параллельно модуль «Движение/топливо/маршруты/цели».

### 2026-12-19 — получен отчёт по военной логике Romulus; финализация модуля

- **Действие:** завершён разбор `ROMULUS-MILITARY-LOGIC.md` (232 строки,
  субагент DeepSeek 4.1 Flash free); сверен с `THEQ-MILITARY-LOGIC.md`.
- **Что выяснено:**
  - Romulus: явная таксономия классов/ролей (`shipclas`) и селекторы
    корпусов; `FleetModifier`/`hulldemand`; `chooseHull` ставит
    freighter/alchemy выше обычных warship; `resourceState`;
    `loadTorps/loadFighters/loadSupplies/fixShips/refit/recycle`; богатая
    миссионная логика (`shortIntercept` только при FP>цели, `nastyShip`,
    `targetShip`, `respond`, BG, defense zones, minelayers/minesweep,
    ion-storm escape, tanker/maintenance/terraform/transport/alchemy).
  - Обнаружен баг Romulus: `aggressive` объявлен, но нигде не
    присваивается → ветки атаки планет фактически мертвы (высокая
    уверенность по коду; поведение — гипотеза).
  - The Q: централизованный MEMO-план; `Planetary Firepower Check`
    (distance/relation, радиусы 3600/850/1650/3400); рейтинг корпусов
    `memo[33]>5`; torp target `(memo35+memo34)/2`, перераспределение по
    tube; readiness check/догрузка supplies до `damage*5`; Privateer
    rob/tow; mission 3 fcode mdq/md1; Default Mission по firepower-порогу;
    Enemy Set ≤870; threat mark 830; fcode ATT/NUK/mkt (2000);
    расовые корпуса/квоты.
- **Решение по модулю «Военные корабли / миссии / оборона»:**
  - **Победитель — Romulus** как исполнимая военная система (богаче роли,
  maintenance/refit/recycle/BG/мины/шторма/защита; эмпирика probe2:
  10–13 баз, ~32 корабля, 10.8 warships, score 7433 против 1 базы/8
  кораблей/616 у The Q).
  - **Берём из The Q:** глобальную firepower/threat-оценку; torp
  target/redistribution/readiness/repair-supplies; default-mission по
  firepower-порогу; threat-gated fighters/defense/tech; расовые корпуса
  как policy-слой; исправить мёртвую ветку `aggressive`/атаки планет
  Romulus с контролируемым A/B.
  - **Не берём:** host-side правки боя, непрозрачные scoring-helper'ы,
  случайные fcode/jitter/fallback enemy 6 без проверки.
  - Детали — `ROMULUS-THEQ-MILITARY-COMPARISON.md`.
- **Следующее действие:** модуль «Движение/топливо/маршруты/выбор целей»;
  параллельно готовить список улучшений для RomQ_bot.

### 2026-12-19 — запуск модуля «Движение, топливо, маршруты, цели»

- **Действие:** военный модуль закрыт (`2dba446`); запущены субагенты
  Romulus/The Q по движению/топливу/маршрутам/целеуказанию (waypoint,
  warp, fuel, range, intercept, retreat/evasion, hyperjump, tanker/rescue,
  gravity/обход, выбор целей по расстоянию/топливу).

### 2026-12-19 — получен отчёт по движению/топливу The Q

- **Действие:** завершён разбор `THEQ-MOVEMENT-LOGIC.md` (215 строк,
  субагент DeepSeek 4.1 Flash free).
- **Что выяснено:**
  - `Ship Movement` (0x9f28): пред-нормализация `xWay=memo31-x,
    yWay=memo32-y`; пустая цель → обнуление waypoint/warp; ранний подъём
    warp (turn<=5), ограничения по hull (`hullspec[46]<100`), урону
    (`damage-supplies/5`, race2 -50), `memo[45]`.
  - Геометрия: `dist=distance_x10(0,0,xWay,yWay)`, шаг `warp^2*10` (*2 для
    hull 44..46, +9 допуск), оценка ходов `ceil` через `0x9c66`, обрезка
    waypoint `0xa194`, jitter `±2` по X/Y.
  - **HYP:** hull 51/77/87 при `dist>=2000` и `memo[2]==0` → `fuel+=51`
    (cap), fcode `HYP`, warp=1.
  - Маршрут/обход: при `var29>1` промежуточная планета (`nearest_planet`)
    по числу шагов, иначе геометрический обход (`builtin 0x1a/26`,
    waypoint относительный); второй проход — safety-pass.
  - Топливо: `cost=min(round(dist/10),warp^2)` (×2), при `memo[2]==0`
    fuel+=cost, иначе добор из `planet.neu` у `memo[37]`; Final Fuel:
    need=1 или `min(26,maxFuel)` при маршруте, добор из своей планеты;
    враги в движении → `memo[49]=x*10+y`/2; warp 0..9 warning.
  - Range/цели: `0x2785` range=`engine^2*10` (*2 hull44..46, +30 при
    `memo[0][148]&&engine>1`); враг выбирается по relation==0, не mission10,
    не memo30/49, max `memo[33]`, в радиусе range; Enemy Set — nearest
    enemy ≤870 от ship+waypoint; threat mark 0xe9a5 ≤830.
  - Не найдено: `45*var22+var23`, storm/ion/mine-avoidance в movement.
- **Решение:** пока нет — ждём отчёт по движению Romulus для сравнения.

### 2026-12-19 — получен отчёт по движению Romulus; финализация модуля

- **Действие:** завершён разбор `ROMULUS-MOVEMENT-LOGIC.md` (201 строка,
  субагент DeepSeek 4.1 Flash free); сверен с `THEQ-MOVEMENT-LOGIC.md`.
- **Что выяснено (Romulus):**
  - шаг `warp^2`, waypoint через свои планеты (`setWaypointP`, конус <45°),
    `setWaypointS`; перехват `shortIntercept` 1 ход (FP>цели),
    `distanceToIntercept` до 19 ходов с возвратным плечом, `attackShip`
    rtd+fuel gate;
  - точная формула топлива `(dist*mass*eff)/(warp^2*100000)` (meteor /2,
    cloak-доплата), `fuelCheck`: снять cloak → min warp → retreat к
    nearestOwnedWorld → speed0/action7; tanker/rescue/emergency;
  - minefield/web/ion-storm escape, deliberate minesweep, anti-stall, BG
    только при физическом рандеву; гравитации/гиперпрыжка нет;
  - цели: `findTargetShip` FP/масса/дистанция, патруль к своей планете
    ближе к цели, `nastyShip` (только если цель сильнее maxfp),
    distress/attackData; топливный pre-check почти отсутствует;
  - квирки: `dx=x-ix, dy=y-iy` в attackShip (инверсия), reuse `wf` —
    проверить/исправить в RomQ.
- **Решение по модулю «Движение/топливо/маршруты/цели»:**
  - **Победитель — Romulus** (физика топлива, перехват, retreat/танкеры,
    мины/шторма, BG/anti-stall).
  - **Из The Q берём:** HYP hull 51/77/87 (dist>=2000, fuel+51, fcode HYP,
    warp1); ETA/обрезку waypoint (warp^2*10 +9, ×2 hull44..46);
    range/rating/threat-семантику выбора целей (engine^2*10, memo[33],
    relation==0, radius 870/830) + топливный pre-check достижимости;
    финальный fuel safety-pass (need 1/min(26,maxFuel), warp 0..9);
    геометрический обход/промежуточную планету по ETA — кандидат A/B.
  - **Не берём:** jitter, host-side, непроверенные memo-поля и
    отсутствие storm/mine-логики.
  - Детали — `ROMULUS-THEQ-MOVEMENT-COMPARISON.md`.
- **Следующее действие:** модуль «Дипломатия, разведка/исследование и
  расовые профили»; затем список улучшений и патчи RomQ_bot.

### 2026-12-19 — запуск модуля «Дипломатия, разведка/исследование, расовые профили»

- **Действие:** модуль движения закрыт (`ebe21ae`); запущены субагенты
  Romulus/The Q по дипломатии/отношениям/сообщениям, разведке/исследованию/
  скаутам/карте и расовым профилям. После отчётов — сводный список
  улучшений для RomQ_bot, патчи, сборка и пробы.

### 2026-12-19 — получен отчёт по дипломатии/разведке/расам The Q

- **Действие:** завершён разбор `THEQ-DIPLOMACY-SCOUTING-RACES.md`
  (256 строк, субагент DeepSeek 4.1 Flash free).
- **Что выяснено:**
  - Отношения — битовая маска DGROUP `0x1b6+cur_race*2`; builtin 24
    race_relation; builtin 27 обновляет бит и пишет 22 байта в GREY.HST
    offset 0x71e (из 0x1b8); инициализация из GREY/конфига; `0x1ce/0x1cf`
    режимные флаги (QCONFIG Ally/Aggressive/Shareware), `0x1cf` выбирает
    `var13`.
  - `Alliance Status Check` (AST 0x866..0xd4a) условный, в пробах не
    наблюдался: при конфликте (relation есть, но table_235 не подтверждает
    + ATT/NUK fcode или memo[50]) шлёт break-alliance и set_relation(race,0);
    иначе reminder «reciprocate the alliance»; новые альянсы Q не
    инициирует (Q.DOC).
  - Сообщения: msg_begin/append/flush в MESS.TMP/MESSPNT; на первом
    инициализационном ходе (turn != memo[1][1]+1) всем расам кроме себя:
    «In the interests... The Q has assumed control... The Q comes for
    you...» при relation==0, иначе «Greetings Ally!... Let us conquer
    together!»; входящие сообщения не парсятся.
  - Разведка: Q всевидящ host-side (читает полные HOST/PDATA/BDATA/SHIP/
    MINES/XYPLAN; Dark Sense по Q.DOC); fog-of-war/explore-контура нет;
    «разведка» = Starship Identification (нормализация, memo[36]/[49],
    fcode/имена, Crystal-обход мин) и Location Identification (привязка
    чужих к nearest planet, своих к nearest own/preferred base).
  - Целеуказание/угрозы: Planetary Firepower Check (rating по colonists/
    база/owner/relation, радиусы 3600/850/1650/3400), threat mark ≤830,
    enemy radius 870.
  - Расовые профили: таблица var1..var14 подтверждена; Fed var7 gate/crew,
    Lizard tax+mission9/ground/warp damage/hull24, Bird ограничено,
    Fascist hull39/ammo, Privateer rob/tow/random waypoint/слабая экономика,
    Cyborg tax, Crystal temp tax/terraform hull64/mines, Empire большие
    var, Robot/Colony 100/101/72/82, Robot var9=2, Colony var5=4000.
- **Решение:** пока нет — ждём отчёт по дипломатии/разведке/расам Romulus.

### 2026-12-19 — получен отчёт Romulus по дипломатии/разведке/расам; анализ завершён

- **Действие:** завершён `ROMULUS-DIPLOMACY-SCOUTING-RACES.md` (212 строк,
  субагент DeepSeek 4.1 Flash free); сверен с
  `THEQ-DIPLOMACY-SCOUTING-RACES.md`; написано сравнение
  `ROMULUS-THEQ-DIPLOMACY-SCOUTING-COMPARISON.md`.
- **Что выяснено (Romulus):**
  - дипломатия: `dipstate` 0..3, `attitude` 0..1000, isEnemy/intendWar,
    реакция на атаки/территорию/границы (FP в 200 ly + мины), ceasefire/
    peace/war/ASSIST/HELP, реальные сообщения $3C и парсинг ROMU/HELP;
    `setLimits(0..4)`; `aggressive` не присваивается (мёртвые атаки планет);
  - разведка: карта/кластеры (<82 ly), знание из RST/targets/VCR;
    `scouted[1..50]` пишется, но не используется; активного explore нет;
    scout = beam-фрахтовщик moneyTransport; `targdb` до 500 целей,
    warshipFP для дипломатии;
  - расы: точечные ветки (Fed refit/Thor/Missouri, Lizard transport,
    Privateer kill-beams/rob/tow, Borg self-repair, Crystal web/temp,
    Empire SSD, Robots/Colonies carriers и др.).
- **Решение по модулю:**
  - **Дипломатия:** база Romulus (динамика/протокол); из Q — идея
    relation-маски/разрыва альянса при агрессии, первое объявление и
    relation-фильтры.
  - **Разведка/целеуказание:** база Romulus map/targetdb; из Q —
    идентификация/классификация и глобальная firepower/threat-оценка;
    активное исследование — отдельный синтез-кандидат (у Q его нет).
  - **Расовые профили:** Q `var1..var14` и подтверждённые расовые правила —
    policy-слой поверх Romulus-веток; без слепой замены.
- **Следующее действие:** сводный список улучшений
  (`ROMULUS-THEQ-IMPROVEMENTS.md`), затем патчи `RomQ_bot`, сборка,
  поддержка арены и пробы.

### 2026-12-19 — сводный список улучшений и запуск реализации RomQ_bot v1

- **Действие:** создан `ROMULUS-THEQ-IMPROVEMENTS.md` (14 кандидатов из
  всех модулей; v1 выбраны I-01..I-03).
- **Выбранные патчи v1:**
  - I-01: исправить `attackShip` в `shiputil.pas` (знак вектора перехвата,
    fallback на домашнюю планету вместо `wf`);
  - I-02: включить `aggressive` в `diplo.pas` при войне и достаточной
    `warready` (сейчас флаг мёртв);
  - I-03: `upgradeTech` в `bases.pas` — после порога хода разрешить тех до
    10 с резервом 150 mc (раннее поведение сохранить).
- **Запуск:** два субагента: (1) создать `bots/tournament/romq-native/`,
  применить I-01..I-03, собрать `romq_bot`, smoke-тест; (2) поддержка
  RomQ/Romulus как мест арены, `--mp-driver`, `--extra-seat romq`,
  `--save-initial-game`/`--init-from` для копии вселенной, тесты.

### 2026-12-19 — RomQ_bot v1 собран (I-01..I-03)

- **Действие:** субагент DeepSeek 4.1 Flash free создал
  `bots/tournament/romq-native/` (копия Romulus native) и применил
  I-01..I-03; `build/romq_bot` собран, оригинальный `romulus-native`
  не изменён (sha256 `8f535447…`).
- **Патчи:**
  - I-01 `shiputil.pas` `attackShip`: вектор перехвата `ix-x, iy-y`;
    fallback при нехватке топлива на `home=nearestOwnedWorld(ix,iy)` (или
    nearestOwnedWorld(x,y)), а не на `wf`; удалён мёртвый `nrtd`;
  - I-02 `diplo.pas`: `resetDip` агрессивный=false; в `doDiplomacy`
    `aggressive := (ch>0) and (warready>=45)`;
  - I-03 `bases.pas` `upgradeTech`: до хода 15 cap 6 без резерва (как
    Romulus), с хода 15 cap 10 с резервом 150 mc.
- **Smoke:** `run_romq_native.sh` на копии turn-51 игры: все 11 TRN
  сгенерированы, PHost принял ход 51→52; на исходном Romulus та же игра
  тоже проходит; TRN отличаются (ожидаемо).
- **Статус:** код готов; ожидается поддержка арены (субагент), затем пробы.

### 2026-12-19 — поддержка арены для RomQ/Romulus и зеркальной вселенной

- **Действие:** расширена арена (`bots/arena/run_match.py`,
  `tests/test_arena_romq.py`): драйвер `romq` (обёртка
  `bots/tournament/romq-native/run_romq_native.sh`), `--mp-driver
  {mp,romulus,romq}`, generic native seat (staging RST+xyplan, `-k`
  sandbox, логи, timeout), `--save-initial-game` (снимок после warm-up,
  состояние старта хода 1) и `--init-from` (старт из снимка без
  master/warm-up, проверка `nextturn==1`).
- **Проверка:** `tests/test_arena_romq.py` 16 OK, `tests/test_arena_*.py`
  226 passed + 1 skipped, ruff clean; коммит `7df0c70`.
- **Статус:** зеркальные пробы Romulus × RomQ технически готовы.

### 2026-12-19 — пробы 1–2 Romulus × RomQ_bot v1 (50 ходов, seed 1001)

- **Действие:** запущены пробы:
  - `19_dec_004_50t_romulus5_romq6_std`: mp=romulus `[1,3,6,7,9]`,
    romq=romq `[2,4,5,8,10,11]`, `--save-initial-game
    /tmp/opencode/romq_probes/initial_game`;
  - `19_dec_005_50t_romq5_romulus6_mirror_std`: mp=romq `[1,3,6,7,9]`,
    romulus=romulus `[2,4,5,8,10,11]`, `--init-from` того же снимка.
- **Что выяснено:**
  - обе пробы: 50/50 ходов, 0 ошибок/warnings, PHost принял все ходы;
  - зеркальность: SHA-256 RST хода 1 всех 11 рас совпадают между 004 и 005;
    на ходе 50 различаются все 11;
  - в задании было 5+5 рас (без расы 5); арена отдала оставшиеся расы
    сопернику, поэтому в обеих пробах сыграны все 11, раса 5 — в наборе Y
    у RomQ; сравнение ведём по одинаковым наборам X/Y;
  - официальный счёт: 004 — Romulus 8579, RomQ 10665; 005 — RomQ 8017,
    Romulus 11194;
  - одинаковые наборы: X Romulus 8579 → RomQ 8017 (−562, −6,6 %); Y Romulus
    11194 → RomQ 10665 (−529, −4,7 %); Σ 19773 → 18682 (−1091, −5,5 %);
  - разложение счёта: X — планеты −30, боевые корабли −280, фрахтовщики −12,
    базы −240; Y — планеты +60, боевые корабли −340, фрахтовщики −9, базы −240;
  - метрики T50: у RomQ меньше кораблей/боевых кораблей и баз, выше Tech H
    (10,00 vs 8,40 на X; 9,83 vs 8,67 на Y) и суммарный tech; фабрики/шахты
    близки, добыча сопоставима.
- **Статус:** пробы 1–2 проведены; архивные артефакты подготовлены
  (`probe_metrics.json`, `PROBE-REPORT.md`, `pattern_probes.json`,
  `action_analysis.json`, `ACTION-ANALYSIS.md`, `probe_timings.json`,
  `vpa/VPA1.DB` — 50 ходов, 11 рас, 58 032/57 424 ORDR-приказа, VPA replay
  без ошибок).

### 2026-12-19 — анализ действий, VPA, A/B вклада патчей и вывод по v1

- **Действие:** выполнен TRN/ORDR + RST анализ действий (JSONL-решений у
  нативных Romulus/RomQ нет, штатные `command_convergence`/`obligation_coverage`
  для них `n/a`); проведён A/B патчей I-01..I-03 на фиксированном seed
  (`RandSeed := 12345`) в `/tmp/opencode/romq_ab`; проверен экстра-патч
  `autobase` (вне репозитория).
- **Что выяснено:**
  - массовые действия у обоих сходятся к одним верхним командам:
    `cargo_supplies` (top-1 14,8–16,5 %, top-5 54,6–58,4 %), модальная
    миссия флота `5 sensor` (top-1 76,4–89,2 %, top-3 97,6–99,1 %),
    стабильность миссии 94,5–95,5 %; модальная команда хода = общей в
    64–80 % ходов без устойчивого преимущества стороны;
  - поведенческие отличия RomQ: меньше `waypoint`/`mission`/`speed` (меньше
    кораблей), больше тех-команд и положительных приростов теха (+38 % на X,
    +30 % на Y), в Y появились `intercept` 7 vs 0 и `primary_enemy` 35 vs 21;
  - A/B собственный счёт (X / Y): base 8668 / 11155; только I-01 8668 / 10905;
    только I-02 8668 / 11035; только I-03 8017 / 10665; v1 8017 / 10665
    (совпадает с production 004/005); autobase 8018 / 10324;
  - **I-03 полностью объясняет результат v1** (only3 = v1) и ухудшает счёт
    50-ходовой пробы; I-01/I-02 по отдельности роста не дают, при сочетании
    с I-03 их вклад в счёт маскируется; `autobase` ухудшил собственный счёт
    на 650/831 — отклонён;
  - VPA-базы: `vpa/VPA1.DB` в каждом архиве — единая объединённая база
    (50 ходов × 11 рас) + данные клиента и финальные RST; ORDR-блоки
    проверены чтением; ошибок replay нет; бинарник VPA в архивы не кладётся.
- **Решение:**
  - **RomQ_bot v1 не считать усилением Romulus** по итогам 50-ходовых проб
    (одна seed-пара; отрицательный результат зафиксирован честно);
  - для v2: сохранить I-01/I-02 как исправления, **откатить или существенно
    переработать I-03** (порог хода ≥30–35, резерв ≥500–1000 mc, условие
    насыщенного флота/стройки), затем повторить зеркальные пробы; кандидаты
    I-04..I-14 — после стабилизации v2 с отдельными A/B;
  - проба 3 (100 ходов, 3 места) **заблокирована**: в раскладке дубль расы 1
    и пропуск расы 8, нужен выбор пользователя (A/B/свой вариант);
  - `making_a_choice.md` не менялся.
- **Отчёт:** `arena/analysis/19_dec_ROMQ_PROBES.md`; обновлены
  `ROMULUS-THEQ-IMPROVEMENTS.md` и `HANDOFF.md`.

### 2026-12-19 — ответы пользователя и проба 3 (100 ходов, вариант B)

- **Ответы пользователя:** (1) для пробы 3 выбран **вариант B**:
  Romulus `1,6,7,9`, RomQ `2,8,10,11`, mpBot `3,4,5`; (2) v2 пока
  **не делать** — «текущего достаточно»; (3) расу 5 в пробах 1–2
  **оставить как есть**.
- **Действие:** запущена проба 3:
  `19_dec_006_100t_romq4_romulus4_mp3_std` (seed 1001, 100 ходов, standard,
  `--mp-driver mp --opponent romq --bot-races 3,4,5 --extra-seat
  romulus:1,6,7,9`). Все 100 ходов приняты PHost, VPA replay 86,8 с, ошибок
  нет; 117 warnings `Yellow Alert` относятся к mpBot-расам 3,4,5 (как в
  предыдущих пробах с mpBot).
- **Что выяснено (счёт):**
  - mpBot (3,4,5) — **5035** (1678,3/раса);
  - RomQ (2,8,10,11) — **15205** (3801,3/раса);
  - Romulus (1,6,7,9) — **15312** (3828,0/раса);
  - RomQ vs Romulus: **−107 (−0,7 %)** — почти паритет на 100 ходах (в
    отличие от −5,5 % на 50 ходах); наборы рас разные, сравнение по среднему
    на расу, один seed.
  - T100 метрики (среднее/раса): RomQ vs Romulus — планеты 38,0 vs 36,2,
    базы 26,8 vs 25,8, корабли 35,0 vs 49,0, боевые 15,5 vs 32,5, фабрики
    3556 vs 4526, шахты 4535 vs 5824, кредиты 95,5k vs 161,1k, добыча 374k
    vs 308k, население 1,98M vs 1,71M, Tech H 10,00 у обоих.
- **Анализ действий/сходимости:**
  - mpBot: `command_convergence_pct` 99,72 % (89 320/89 567),
    `obligation_coverage_pct` 98,0 % (1566/1598), orphan 247, unmet 32
    (300 рас-ходов); mission 1 explore 61,7 %, стабильность миссии 69,4 %,
    dry 12,5 %, 89 567 приказов;
  - RomQ: mission 5 sensor 59,1 % (top3 94,4 %), стабильность 94,0 %,
    приказов 66 886 (changed 83,7 %), тех-команд 1467 / +1162 уровня,
    intercept 87, primary_enemy 530;
  - Romulus: mission 5 sensor 56,0 % (top3 91,7 %), стабильность 91,7 %,
    приказов 69 278, тех-команд 978 / +672 уровня, intercept 38,
    primary_enemy 654;
  - pattern-пробы: dry_fleet 9,2 % (46/500), max_dry_streak 87,
    fuel_delivered 48 289 kt, fuel_margin_violations 11, base_idle max 33,
    tax margin 35, dp waste 1258, colony kit shortfall 39, terraform avg 23,6;
  - для mpBot сгенерированы `reports/race3..5.digest.md`, `race3..5.story.md`,
    `PATTERNS.digest.md` (флаги story: 434/405/223).
- **Артефакты 006:** `probe_metrics.json`, `PROBE-REPORT.md`,
  `pattern_probes.json`, `action_analysis.json`, `ACTION-ANALYSIS.md`,
  `probe_timings.json`, `vpa/VPA1.DB` (10,64 МБ; 100 ходов × 11 рас;
  ORDR 225 731 приказ; ошибок replay нет).
- **Тайминги 006:** turn loop 95,547 с (`total_seconds` 95,891); seat mp
  60,176, romq 15,652, romulus 13,213; PHost 3,325; VPA replay 86,768;
  пост-анализ: probe_metrics 3,70 + pattern_probes 15,10 + action 10,82 +
  digest 10,15 + story 11,44 = 51,21 с; общее внешнее время матча ~200 с.
- **Про The Q и пароль VPA:** зависание VPA-просмотрщика на `Unpack (y/n)?`
  и `Enter the Fed password:` не связано с логикой The Q: это дефект
  метаданных архивных `PLAYERx.RST` (метка хода не совпадает с `GENx.DAT`
  после патча повторяющихся секунд при replay; пароль RST пустой, а GEN —
  `NOPASSWORD`). Слабый счёт The Q в 19_dec_001/002 объясняется неполным
  HOST→TRN мостом (см. `19_dec_PROBES.md`), а не паролем/просмотрщиком:
  PHost принимал TRN The Q, корабли двигались, но host-side колонизация/
  экономика не выражались в TRN.

### 2026-12-19 — VPA-просмотрщик архивов: причина и исправление

- **Жалоба пользователя:** запуск VPA-базы из вкладки «Тесты» на
  `19_dec_005_.../vpa` (и других пробах) не открывает просмотрщик: VPA
  останавливается на `New RST file(s) found! Unpack (y/n)?`, после `y`
  распаковывает/удаляет `PLAYER*.RST` и просит `Enter the Fed password:`.
- **Причина (не The Q):** `archive_vpa_client` копировал в архив сырые
  финальные `PLAYERx.RST` из `turns/tNNN/rst`: их метка хода — исходная
  (например, `12-19-2026 11:33:13`), тогда как в `GENx.DAT` replay-клиента
  уже лежит патченная метка (`11:33:48`, replay сдвигает повторяющиеся
  секунды). Пароль в RST — пустой (пробелы → VPA спрашивает пароль), в GEN —
  уже `NOPASSWORD`. The Q-логика здесь ни при чём; слабый счёт The Q в
  19_dec_001/002 — из-за неполного HOST→TRN моста (PHost принимал TRN,
  корабли двигались, но host-side колонизация/экономика не выражались).
- **Исправление (субагент DeepSeek 4.1 Flash free, без коммита):**
  - `bots/arena/run_match.py`: `_gen_stamp`, `_prepare_rst_for_vpa`,
    `prepare_vpa_dir`; `archive_vpa_client` для каждого финального RST
    выравнивает метку по `GENx.DAT` и нормализует пароли RST/GEN (no-op для
    битых/маленьких файлов);
  - `bots/tools/vpa_prepare.py` — CLI-обёртка (`python -m bots.tools.vpa_prepare
    <vpa-dir>`), переиспользует `prepare_vpa_dir`, идемпотентна;
  - `scripts/open_arena_vpa.sh`: после копирования архива в RAM-view перед
    запуском VPA вызывает `vpa_prepare` на копии (архив не меняется; при
    сбое — предупреждение и продолжение); старые архивы (001, 005 и др.)
    теперь открываются без диалогов;
  - `tests/test_arena_match.py`: +3 теста (`ArchiveVpaClientTests`:
    нормализация RST-пароля и выравнивание метки по GEN, битые файлы не
    роняют; `PrepareVpaDirTests`: фикс, идемпотентность, копия не трогает
    архив, битые файлы, CLI).
- **Проверка (субагент):** `bash -n scripts/open_arena_vpa.sh` OK; focused
  `tests.test_arena_match tests.test_arena_romq tests.test_web_viewer
  tests.test_linking` — 190 OK (skipped=1); ruff clean. Реальный VPA на
  `/tmp`-копии 005: до фикса — `New RST`/`Unpack`/`password-protected`; после
  `vpa_prepare` — ни одного из этих сообщений, `Current turn is 50 [host
  date: 12-19-2026 11:33:48]`, чтение БД идёт. Через
  `open_arena_vpa.sh` на 005 и 001: view подготовлен (11 рас, changed 11),
  исходный архив не изменён (stamp 11:33:13, pw spaces остались в архиве).
- **Статус:** код и тесты закоммичены (`7f19d77`); полный набор **2701 OK
  (skipped=14)**, ruff clean. `vpa_prepare` дополнительно проверен на
  `/tmp`-копии 006: `prepared 11 race(s), changed 11`, метки RST=GEN
  (`12-19-2026 13:34:11`), пароли RST и GEN — `NOPASSWORD`.

### 2026-12-19 — патч VPA-Linux: пустой пароль = NOPASSWORD

- **Запрос пользователя:** «сделай патч на VPA чтобы не спрашивал пароль».
- **Что сделано:** клонирован исходник VPA-Linux 3.67.6
  (`github.com/promano7/vpa-linux`, тег `v3.67.6`) во временный
  `/tmp/opencode/vpa-linux-src`; в `VPA/VPAINIT.PAS` добавлена нормализация
  `Trim(s); if s='' then s:=NoPassword` в `CheckDataFiles` (другие расы) и
  `Trim(Password); if Password='' then Password:=NoPassword` в
  `CheckPassword` (после расшифровки, до проверки/приглашения). Реальный
  непустой пароль по-прежнему проверяется; пустой/пробельный (как в старых
  `PLAYERx.RST`) больше не вызывает `Enter the ... password:` и не помечается
  `password-protected`.
- **Сборка/установка:** FPC 3.2.2 (`fpc @vpa.cfg VPA/VPA.PAS`, с локальной
  предсборкой `UNIT/MOUSE.PAS` из-за системного `rtl-console/mouse.ppu`);
  бинарник установлен в `VPA/VPA` (sha256 `a0d87126…`), оригинал сохранён
  `VPA/VPA.3.67.6.orig` (sha256 `96aa318a…`). Патч исходника:
  `scripts/patches/vpa-linux-3.67.6-blank-password.patch`; описание —
  `arena/analysis/VPA-PASSWORD-PATCH.md`. `VPA/` в git не коммитится
  (`.gitignore`).
- **Проверка:** pty-запуск пропатченного VPA на сырой копии старого архива
  005: после `y` на `Unpack (y/n)?` в выводе нет `password-protected`,
  `Enter the ... password:`, `password:`, `Invalid password`; VPA доходит до
  `Reading VPA database` и `PHOST version 4.1h detected` (в тесте останавливается
  только на `VPA_GRAPH_BACKEND=dummy`). С `vpa_prepare`/launcher пропадает и
  `Unpack`-prompt.
- **Ограничение:** патч не отключает проверку реального непустого пароля;
  он убирает ложное приглашение для пустого поля. Старые и новые архивы
  арены дополнительно готовятся через `vpa_prepare` (см. выше).

### 2026-12-19 — рассказ о партии для расы 5 (Privateers) в пробе 006

- **Запрос пользователя:** предоставить рассказ о происходящем в партии
  `19_dec_006_100t_romq4_romulus4_mp3_std` за Privateer (раса 5, играл mpBot)
  по ходам, составленный из действий бота.
- **Сделано:** `arena/analysis/19_dec_006_RACE5_STORY.md` — связный рассказ по
  фазам (T1–7 дом и первые Outrider'ы; T8–13 экспансия до 23 планет; T14–19
  до 34; T20–28 пик 41 планета и 2-я база; T29–38 отток до 36; T39–56 отток
  до 29; T57–67 тех-рывок, Merlin#491, стабилизация на 25 планетах;
  T68–85 поздние Red Wind/BR4; T86–100 финал) + приложение с таблицей всех
  100 ходов (планеты, базы, корабли, тех E/H/W/T, фабрики, шахты, supplies,
  кредиты, события) и наблюдениями из `race5.digest.md` (налоги 0,
  `mission=11`/простои, `enemy_contact_ignored`, поздний военный рывок).
- **Итог расы 5:** 25 планет, 12 баз, 37 кораблей (30 фрахтовщиков, 6 военных,
  1 Merlin), тех 10/10/10/10, supplies 165 939, кредиты 167 819, добыто
  N/T/D/M ≈ 62,0k/55,3k/73,6k/73,4k; счёт 1790. Пик — 41 планета на T28;
  с T60 — 25 планет до конца.

### 2026-12-19 — веб «Тесты»: расширенные метрики, корабли и запуск VPA по расам

- **Запросы пользователя:** (1) в закладке «Тесты» при нажатии «Просмотр»
  показывать все метрики, список кораблей (военные/гражданские: корпус +
  двигатель + вооружение), сумму добытого (топливо/тритан/дуран/молибден),
  всего supplies и мегакредиты; (2) в таблице «Доступные VPA*.DB» заменить
  одну кнопку «Запуск VPA» на 11 кнопок 1..11: копировать `VPA1.DB` →
  `VPA{N}.DB` в RAM-копии и запускать `vpa N <путь>` (без 11 каталогов).
- **Реализовано (субагент DeepSeek 4.1 Flash free):**
  - backend: `GET /api/viewer/database?path=...&race=...` (новый endpoint в
    `web/backend/app.py`): метрики последнего хода VPA DB по всем 11 расам
    (фильтр актуальных записей `PLAN/SHIP: owner=race, when=last_turn.number`;
    `BASE: owner=race`), добыча N/T/D/M и остатки в грунте, supplies/кредиты
    (планеты + корабли), тех E/H/W/T, население, корабли с конфигурацией;
  - frontend (`TestsTab.svelte`, `api.js`): расширенная таблица, сводка по
    выбранной расе, списки «Военные корабли» / «Гражданские корабли»,
    11 кнопок запуска в каждой строке БД; смена расы перезагружает детали;
  - `scripts/open_arena_vpa.sh`: если `VPA<race>.DB` нет, но есть `VPA1.DB`,
    после копирования архива в RAM-view создаётся `VPA<race>.DB` только в
    view (источник не меняется); существующий per-race DB предпочитается;
  - тесты `tests/test_web_viewer.py`: endpoint (реальная БД + stale-записи +
    валидация), launcher fallback/prefers-existing/missing-both, dry-run
    `/api/viewer/launch` для race 5.
- **Проверка:** полный набор **2707 OK (skipped=14)**, `bash -n`/`py_compile`
  OK, `ruff check tests/test_web_viewer.py` OK (`web/backend/app.py` имеет
  только pre-existing E402), `npm run build` (vite, 130 modules) OK;
  `dist/` собран заново (не tracked) для работающего uvicorn.
- **Пример API (006, race 5):** last_turn=100; 25 планет, 12 баз, 37 кораблей
  (6 военных + 1 Merlin + 30 фрахтовщиков), score 1790; добыто
  N=61 992, T=55 326, D=73 564, M=73 358 (Σ 264 240); supplies 165 923
  (планеты 165 046 + корабли 877); кредиты 167 444 (планеты 165 088 +
  корабли 2356); ground Σ 357 562.
- **Статус:** код и тесты готовы; коммит/пуш и перезапуск uvicorn — со стороны
  оркестратора.
