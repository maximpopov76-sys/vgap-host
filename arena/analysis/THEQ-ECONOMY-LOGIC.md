# The Q 1.52 — логика экономического развития (для сравнения с Romulus)

Дата: 2026-12-19. Цель: извлечь **верхнеуровневую экономическую стратегию/императивы** The Q (не пошаговый код), чтобы оркестратор мог сравнить с Romulus.

Источники (код/доки/наблюдения): `THEQ-PHASES-DETAILED.md` (AST-уровень, основной), `THEQ-BUILTINS.md`, `THEQ-DECISION-LOGIC.md` (частично устаревший), `THEQ-VM-GRAMMAR.md`, `THEQ-NATIVE-RUNNER.md`, `19_dec_PROBES.md`, AST `QPLAYER.Q` через `qplayer.py` (точечная сверка оффсетов/формул), пробы `19_dec_001_50t_theq6_mp5_std` и `19_dec_002_50t_theq4_romulus4_mp3_std`. Romulus-код не читался.

Обозначения: **confirmed** — код+наблюдение/две независимые опоры; **strong** — код согласован с рантаймом; **hypothesis** — читается из кода, но семантика/эффект не подтверждён отдельным прогоном. Пределы доказательств оговорены явно.

## 1. Верхнеуровневый экономический императив

**Императив The Q (host-side):** превратить стартовую империю в самоподдерживающуюся военную машину через централизованный план: закрепить планеты за кластерами, обеспечить налоговый/ресурсный доход, построить базы и поднять техи, произвести нужные hull'ы (freighter/warship/special), раздать снабжение и топливо по назначенным кластерам, затем добить экономику/топливо safety-pass'ами.

Разложение по фазам (цель → средство):

| Фаза (порядок) | Экономическая цель | Средство |
|---|---|---|
| `Q initializing databases...` / `Assigning Unassigned Ships` (0xd6ce) | Привязать активы к плану | `memo[14][ship]` ← кластер/планета (`memo[12]`, `memo[50]`) для свободных кораблей |
| `Warship Arming/Armament Check` (0x2126/0x245e) | Сохранить боеспособность как защиту экономики | Довести торпы до hull-нормы `memo[34/35]`, перераспределить между своими, догрузить с базы/планеты, подлечить supplies |
| `processing ship data` (0x5745) | Превратить план колонизации/перевозки в выгрузку | Для freighter hull 16/17: unload colonists+supplies на свою/целевую планету, `mission=11`, учёт `memo[22]`; пометка угроз `memo[16]` |
| `assigning ship orders` (0x57a9) | Закрыть спрос планет/кластеров транспортом | Demand/supply через `memo[6]/memo[22]/memo[26..29]`, выбор freighter'ов в радиусах 810..8000, назначение миссий/загрузки helper'ами |
| `Performing starbase functions` (0x5f93) | Ядро роста: база, техи, производство, налоги | Строить базу (402N/120T/340D/900mc+sup), апгрейд tech (`0xf63d`), строить hull'ы (`0xf6f2`), fighters, налоги (`0xe54e`), fcode (`0xdc2f`), surface build (`0xddd7`) |
| `Utility Ship Assignments` (0x8b38) | Спец-работы и колонизация | Терраформеры 3/8/64, колонизаторы/транспорты 42/39/41, спец 100/101/72/82, выгрузка кланов на пустую планету |
| `Ship Movement` (0x9f28) | Доставить экономический эффект | Реальный waypoint/warp с fuel/gravity/обходом, HYP для 51/77/87 |
| `Default Mission/Enemy` (0xac9d/0xaea2) | Не оставлять активы idle | mission 2/9/10 по умолчанию; enemy по relation; Lizard-налоговый бонус |
| `Spare Resources Utilized` (0xb070) | Утилизировать излишки | С богатой планеты (factories>20, не `memo[3]==1`) догрузить freighter supplies/cash |
| `Cyborg Economy Check` (0xb2cd, race 6) | Расовый налоговый пресс | `taxN=100` при малых natives, иначе `happinessN-40` |
| `Final Economy Check` (0xb3c8) | Не обрушить happiness/рост | Снижать `taxN`, пока `colonists < natives*SPI/5000*(2*taxN-1)/5` |
| `Ship Final Fuel Check` (0xb483) | Safety перед HOST | Дозаправка из planet.neu, валидность warp 0..9, `memo[1][1]=turn` |

Наблюдаемый PHost-эффект (пробы 19.12, 50 ходов): The Q жив, даёт валидные TRN, но экономика не разворачивается в империю (1–3 планеты, 4–13 кораблей, 1 база, tech до 10 у части рас, крупные остатки supplies/credits). Это измерение **частичного HOST→TRN моста**, не силы оригинального The Q (см. §5).

## 2. Контур решений по шагам

### 2a. Оценка планет/империи и кластеров
- **Модель:** глобальная, MEMO-центричная. Кластер/назначение корабля хранится в `memo[14]`; планетный кластер/индекс — `memo[12]`, рабочие списки — `memo[1][150+idx]`, счётчики — `memo[1][2]` (**strong**).
- **Demand/supply:** `memo[6]` — потребность (колонисты/ресурсы), `memo[22]` — уже обеспечено/летит; `memo[26..29]` — агрегаты минералов/денег (cap 30000, через `0xec28/0xe432/0x109b5`). `processing ship data` добавляет выгруженных колонистов в `memo[22]`.
- **Угроза:** `0xe9a5` помечает `memo[16][planet]=1`, если вражеский (`race_relation==0`) корабль в радиусе <=830 от планеты возле waypoint (**confirmed by code**).
- **Планирование минералов (`planning minerals`, 0x11c08):** блок присутствует в скрипте (**confirmed**). Логика: для кластера берёт планету `memo[1][150+var]`, суммирует минералы (neu/tri/dur) у своих freighter'ов hull16/17 в радиусе 830 (`builtin20`), добавляет минералы планеты; если какой-то минерал <100 — ставит fcode корабля `alm/alt/ald` (маркер дефицита), иначе выбирает по `memo[1][200/250+...]` приоритету; догружает supplies с планеты на корабль (`call 0xe16b`, лимит по колонистам/грузу). В наблюдаемых probe/MH-001 прогоне 19.12 не фиксировался как отдельная фаза (**strong отрицание по наблюдению, не доказательство отсутствия вызова**).

### 2b. Налоги и счастье
- **Обычный расчёт (`0xe54e`, confirmed):** целевой `var34` = `1000 - sqrt(colonists) - (mines+factories)/3 - 3*abs(temp-50)` (для Crystals/race7+`memo[0][149]` старт 50). Подбирает `taxC` итеративно (`while (var34 - taxC*80)/100 >= 0`), затем корректирует по happiness.
- **Колонисты (`taxC`, planet offset 65):** при temp 16..85: если `happyC < 70` → `taxC=0`; иначе `taxC = memo[4]` (предыдущее?) и может +`min(happyC-70,10)`. При экстремальном климате порог 40; если `happyC>40` даёт +`min(happyC-40,10)`. Доп. ограничение: если `(taxC*colonists/1000 * memo[0][55+race]* /100) > 2*taxN*natives*SPI/5000` → `taxC=0`.
- **Нативы (`taxN`, offset 67):** species 5 (amorphous) → `taxN=0`. Иначе при temp 16..85: `happyN<70` → 0; `happyN>70` → `memo[4] + min(happyN-70,10)`. При экстремальном климате порог 40.
- **Crystals (race 7, `memo[0][149]`):** отдельная ветка: при `temp<=70`/иначе пороги happyC 70/40, `taxC = var34 (+bonus)`.
- **Cyborg (race 6, `0xb2cd`, confirmed):** если natives <= `colonists*100/memo[0][82]` → `taxN=100`; иначе если избыток natives в пределах порога и `happyN>40` → `taxN = happyN-40`.
- **Final Economy (`0xb3c8`, confirmed):** `base = natives*SPI/5000`; пока `taxN>1` и `colonists < base*(2*taxN-1)/5` уменьшать `taxN` на 1. Это финальный предохранитель, не оптимизатор дохода.
- **Lizard bonus (Default Mission, race 2, strong):** при `mission_group`-условии и своём вооружённом корабле на своей планете `memo[17]<4` увеличивает `planet.taxC += memo[0][100]` и для non-species5 также `taxN += memo[0][100]`, mission=9.

### 2c. Постройки на планете (mines/factories/defense)
- **Явный код `0xddd7`** в срезах не раскрыт полностью здесь; **strong по THEQ-PHASES-DETAILED**: выбирает сколько factories/mines строить по `memo[10][planet]`/species/temp, вызывает строительные helper'ы `0x14bd9/0x14cac/0x14d75`, затем при условиях вызывает налоги/fcode (`0xe54e`,`0xdc2f`).
- **Косвенное подтверждение:** probe `fact0` (THEQ-DECISION-LOGIC): обнуление factories изменило решение — techH апгрейд 9→8 вместо 9, techW не апгрейдился, построена +1 factory; значит план строек/апгрейдов зависит от factories (**confirmed дифф-пробой**).
- **Наблюдение:** в пробах фабрики/шахты есть (например R6 probe1: 693 factories, 892 mines на 3 планетах; R10: 227/299 на 1), но рост империи не последовал — строит локальную экономику, не экспансию.

### 2d. Базы: tech, stores/build, defense, fcode
- **Строительство базы (`0xf356`, confirmed):** цена `402 neu, 120 tri, 340 dur, 900 mc`. Ставит owner=race, tech=1/1/1/1, очищает stores/slots/fighters/build. Бонус по native species: species 8→techE=10, 1→techH=10, 7→techW=10, 9→techT=10.
- **Условие авто-базы в starbase phase:** для планеты кластера без базы и при `money+supplies>=900 && tri>=120 && neu>=402 && dur>=340` строит базу; в конце ещё `0xea41` строит базу на своей планете без базы при тех же ресурсах и общем числе кораблей <400 (**confirmed**).
- **Tech upgrade (`0xf63d`, confirmed):** аргументы `(base, current, target, reserveMoney, reserveSupplies)`. Бюджет = `max(planet.money-reserveMoney,0)+max(planet.supplies-reserveSupplies,0)`. Пока `current<target` и бюджет >= `current*100` — списывает `current*100` mc, `tech++`. Стоимость растёт с уровнем (100*текущий уровень за шаг).
- **Использование в фазе (strong):** при контексте кластера (`var24`) поднимает `techE` до `var12`, `techH` до 6; без контекста `techH` до `var14`, `techE` до 5. Дополнительно при конфликте/поздней игре поднимает techW/techT/techH до порогов `var25/var8/var7` (условно, turn>5, `11a93`). `var25` = 6 при `global_1cf` иначе 10.
- **Ship build (`0xf6f2`, strong):** проверяет нет текущего заказа (`base.142==0`), проверяет race hull engine/beam/torp tech и наличие компонентов/ресурсов; строит при валидности. Ошибка — сообщение `!!Error...`.
- **Race-specific build rules (strong/hypothesis по точным веткам):** race 9/10/11 с turn>=5 — желаемые hull 82/101; race 1/2 — hull 7/8/3/24 при условиях; race 4 — hull 39 при наличии ammo-planets (species==5) и лимите; race 5/11 — hull 42 Meteor; race 7 — hull 64 Vindicator по пригодным планетам. Также при угрозе/дефиците может строить hull 105, 17/16 (freighter) с лимитами `11f71`.
- **Fighters/defense (strong):** при угрозе, враге рядом (`race_relation==0`) и ресурсах `money>=100, tri>=1` увеличивает `base.fighters` (offset 134) и списывает 100mc+1T.
- **Fcode (`0xdc2f`, strong):** ищет ближайший вражеский armed ship в радиусе 2000; при угрозе ставит случайно `mkt/ATT/NUK` (пороги 25/50/75). Иначе для безопасных планет тоже может ставить `ATT/NUK` случайно. Сохраняет `SUR`.
- **Stores/торпы на базе:** догрузка кораблей в позиции базы через `0xff6a` до `memo[35][hull]`/`memo[34][hull]`; точная политика stores не распакована полностью (**hypothesis**).

### 2e. Логистика сырья/топлива/колонистов и почему в арене не доезжает
- **Модель логистики:** назначить freighter'ы кластерам (`memo[14]==var22`), найти нуждающиеся планеты (`memo[22] < memo[6]`, `memo[2]` не занята), искать в радиусах 810..8000 шагом 810 (`assigning ship orders`, strong). Для загрузки/маршрута используются helper'ы `0x1252e/0x127fc/0x12792/0x127b3/0x12aab/0x12e22/0x1385d`.
- **Выгрузка:** `processing ship data` реально пишет `unplanet/unCol/unSup` или прямо прибавляет колонистов/supplies на свою планету и ставит `mission=11` (**strong**).
- **Spare Resources:** богатая своя планета (factories>20, supplies+money>0, `memo[3]!=1`) отдаёт supplies и money/supplies→`ship.cash` freighter'у своего кластера, cap cash 10000 (**strong по коду**; семантика cash как fuel-budget — hypothesis).
- **Финальное топливо:** если fuel < 1 (или < min(26, hullspec.maxFuel40) при `memo[2]` маршруте), берёт недостающее из `planet.neu` своей планеты `memo[37]` (**confirmed**).
- **Почему не доезжает в PHost-арене (confirmed by probes + runner docs):** The Q host-side: меняет HOST напрямую (грузы, колонизация, экономика, unload/mission semantics). TRN-мост переводит только безопасно выражаемые приказы; часть unload/колонизации/бюджета не имеет прямого TRN-аналога. Runner/PHost валидируют бюджет → дорогие tech/build могут не материализоваться; груз/трансферы маппятся ограниченно (owned orbit transfer, cap half declared stock, no in-flight magic). Итог: движение/частичная логистика есть, рост империи почти нет.

### 2f. Колонизация как экономический контур
- **Намерение (strong):** Utility Assignments ищет пустые планеты для колонизации (`owner==0`, species!=5, `memo[2]==0`), ставит `ship.unCol++/unplanet/memo[2]=1` при колонистах на борту; также обрабатывает hull 42 (грузит колонистов с планеты), hull 39/41 (amorphous/sensor), hull 3/8/64 (terraform targets по temp). Processing ship data формирует colonize/unload для freighter'ов.
- **Фактический мост (confirmed):** runner делает best-effort: 1-clan `0x08` unload при орбите колонистского корабля над unowned planet; mission 6 оставляется PHost. Этого недостаточно для штатной колонизационной экономики The Q.
- **Наблюдение:** в probe1 у всех 6 рас The Q `first_colony_turn=1`, `planets_last` 1–3, `ship_500_turn=None`; колонии почти не растут (2–3 планеты максимум у R4/R6/R8). Экономика остается «дом+остатки».

### 2g. Флот как цель экономики
- **Боевой флот:** arming/assignments/missions обслуживают warship'ы (`memo[33][hull] > 5`, hull rating из таблицы `0xb6d4`), target torps `(memo[35]+memo[34])/2` до полного `memo[35]` (**strong**).
- **Транспорт/экономика:** freighter'ы hull 16/17 — основной носитель colonists/supplies/minerals/cash; hull 14/18/104/15 в utility уходят в `0x7949` reset/return; special hull 105/39/41/42/3/8/64/100/101/72/82 по ролям.
- **Производственные ограничения:** строить только при валидном tech/components/resources (`0xf6f2`), база нужна (`0xf356`), лимиты по числу кораблей (`ea41` строит базы только если <400 ships total). В starbase есть race-specific build selectors (`0x11f71` таблица hull-пар 3/21/27/40/44/51/54/59/66/73/77/85/87... по var65534 режимам, **code present, semantics hypothesis**).
- **Наблюдение:** военный компонент мал (0–4 warships), фрахтовщики 3–11; это согласуется с тем, что экономика/мост не разворачивают массовое производство.

### 2h. Расовые параметры и вариации
- **Параметры (`var1..var11,13,14`, confirmed by AST 0x84..0x6cd):**

| Race | var1 | var2 | var3 | var4 | var5 | var6 | var7 | var8 | var9 | var10 | var11 | var13 (global_1cf?) | var14 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 Fed | 600 | 250 | 1000 | 4000 | 2000 | 3000 | 9/8* | 5 | 5 | 5 | 1 | 5/20 | 4 |
| 2 Lizard | 600 | 250 | 1000 | 4000 | 3000 | 3000 | 10 | 5 | 6 | 5 | 1 | 22/23 | 4 |
| 3 Bird | 600 | 250 | 1500 | 4000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 33/29 | 1 |
| 4 Fascist | 600 | 250 | 1500 | 4000 | 3000 | 3000 | 10 | 5 | 5 | 5 | 1 | 33/35 | 6 |
| 5 Privateer | 600 | 250 | 1400 | 3000 | 1500 | 2500 | 6 | 5 | 5 | 5 | 1 | 46/50 | 5 |
| 6 Cyborg | 600 | 250 | 2500 | 4000 | 2000 | 3000 | 9 | 5 | 5 | 5 | 1 | 56/53 | 1 |
| 7 Crystal | 600 | 250 | 1500 | 5000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 61/67 | 1 |
| 8 Empire | 600 | 250 | 2000 | 5000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 69/70 | 1 |
| 9 Robot | 600 | 250 | 1500 | 4000 | 3000 | 3000 | 10 | 5 | 2 | 5 | 1 | 78/79 | 1 |
| 10 Rebel | 600 | 250 | 1400 | 4000 | 3000 | 3000 | 10 | 5 | 5 | 5 | 1 | 92/94 | 1 |
| 11 Colony | 600 | 250 | 1500 | 4000 | 4000 | 3000 | 10 | 5 | 5 | 5 | 1 | 92/99 | 1 |

`*` race 1: `var7=9` если `memo[0][94] and memo[0][95]>=45`, иначе 8. `var13` выбирается по `builtin35(global_1cf)` (два режима). `var12` не виден в инициализационном блоке 0x84..0x6cd (возможно 0/отдельно вычисляется; **hypothesis**).

- **Использование (strong/hypothesis):** `var3/4/5/6` участвуют в ship/threat evaluation (DECISION-LOGIC); `var7/var8/var14` — tech-пороги в starbase; `var13` — race-specific hull/режим (используется в build selector/условиях; точная роль hypothesis); `var1/2` одинаковы для всех рас (600/250) — вероятно общие экономические/боевые веса.
- **Расовые экономические особенности (confirmed/strong):** race 6 — Cyborg tax; race 7 — Crystals tax/temp + terraform 64 до 100 temp; race 5 Privateer — robbery/mission 9/10; race 2 Lizard — ground-attack tax bonus; race 9-11 — спец hull 100/101/72/82 и постройка 82/101; race 4 — hull 39 по ammo planets.

## 3. Правила/пороги/формулы (сводно)

| Область | Формула/порог | Уверенность |
|---|---|---|
| Постройка базы | `money+supplies>=900 && tri>=120 && neu>=402 && dur>=340`; cost 402N/120T/340D/900mc; tech 1/1/1/1; native bonus species 8/1/7/9 → techE/H/W/T=10 | confirmed |
| Tech upgrade | `budget=max(money-reserveM,0)+max(supplies-reserveS,0)`; шаг `current*100 mc` пока `current<target` | confirmed |
| Starbase tech targets | контекст: techE→`var12`, techH→6; без контекста: techH→`var14`, techE→5; `var25=6/10` по `global_1cf`; конфликтные апгрейды до `var8/var7` | strong |
| TaxC/TaxN | `target = 1000 - sqrt(colonists) - (mines+factories)/3 - 3*abs(temp-50)`; iter taxC++; happiness gates 70 (temp 16..85) / 40 (иначе); Crystals special | confirmed (code) |
| Cyborg | если natives <= colonists*100/`memo[0][82]` → `taxN=100`; else if near-threshold and `happyN>40` → `taxN=happyN-40` | confirmed |
| Final Economy | `base=natives*SPI/5000`; while `taxN>1 && colonists < base*(2*taxN-1)/5`: `taxN--` | confirmed |
| Spare Resources | planet own, `memo[3]!=1`, factories>20, supplies+money>0; freighter same cluster: `supplies += min(planet.supplies, freeCargo)`; `cash += min(planet.supplies+planet.money, 10000-ship.cash)` (money first) | strong |
| Final Fuel | if fuel < need (1 или min(26,maxFuel) при маршруте): `need=min(need-fuel, planet.neu)` с собственной планеты `memo[37]` | confirmed |
| Freighter logistics | radii 810..8000 step 810; demand `memo[6]`, done `memo[22]`, cluster `memo[12]==memo[14]`; freighter hull 16/17 (`0xe1c4`) | strong |
| Planning minerals | радиус 830; суммирует N/T/D на своих hull16/17 + planet; fcode `alm/alt/ald` при минерале <100; иначе по `memo[1][200/250]` priority | confirmed code, not observed |
| Торпы/arming | target ammo `(memo[35][hull]+memo[34][hull])/2`; arm до `memo[35]`/`memo[34]`; balance между кораблями с тем же torp type | strong |
| Warship ready | не готов если torps < half target; если damage>0 — добрать supplies до `damage*5` (ограничено cargo/planet supplies) | strong |
| Ship build selector `0x11f71` | режимы 1..10 → пары hull (10,3/21/27/40/44/51/54/59/66/73/77/85/87...) через `0xf6f2`; gate по `var19`, `memo[1][2]` | code present, semantics hypothesis |
| Константы | 402/120/340/900 (база), 100 (tech step), 20 factories (spare resources), 10000 cash cap, 830 threat/arm/cluster radius, 810..8000 logistics radii, 2000 fcode scan, 500 ship limit, 30000 memo resource cap | confirmed/strong |

## 4. Обратная связь и адаптивность

- **Реакция на нехватку денег/минералов:** tech upgrade ограничен бюджетом `money+supplies-reserves`; строения/корабли/база требуют наличных минералов+mc; при нехватке просто не выполняются (нет кредита/очереди долга). **strong**.
- **Реакция на нехватку топлива:** Final Fuel Check дозаправляет только с собственной планеты `memo[37]` и только нейтронием (`planet.neu`); movement пересчитывает warp/fuel и может снижать warp/дозаправлять. Нет глобального fuel-рынка. **confirmed/strong**.
- **Реакция на отсутствие базы:** авто-строит базу при достаточных ресурсах (в starbase и в `0xea41`). **confirmed**.
- **Реакция на угрозу:** `memo[16]` угроза по radius 830; fcode на ATT/NUK/mkt при враге в 2000; fighters при враге рядом; defensive ship builds (hull 105/17/16/военные); warship assignments/missions. **strong**.
- **Реакция на размер империи/флота:** кластеры по `memo[1][2]`; ship cap 400 для `ea41`; build limits через `memo[1][2]`/`var19` в `0x11f71`; радиусный подбор 810..8000.
- **Реакция на расу/ход:** race params `var1..var14`, race gates (Cyborg/Privateer/Lizard/Crystals/Robots), turn gates (`turn>5`, `turn<=10`).
- **Глобальный план vs локальные правила:** сильно **централизованная** host-side модель. Глобальные массивы/MEMO (`memo[0..50]`) хранят план, кластеры, спрос/предложение, цели, флаги; фазы исполняются последовательно и переписывают общее состояние. Локальные решения (конкретная планета/корабль) принимаются по глобальным меткам (`memo[12]/[14]/[16]/[22]/[30]...`), а не автономно агентами. Это хорошо для согласованности в оригинальном Q, но плохо переносится через TRN-мост.

## 5. Сильные и слабые стороны (экономический фокус)

### Сильные стороны
- **Централизованный учёт спроса/предложения:** `memo[6]/[22]/[26..29]`, кластеризация `memo[12]/[14]`, радиусный подбор freighter'ов — намерение глобально балансировать экономику (**strong**).
- **Расовая параметризация:** явная таблица `var1..var14` по 11 расам + race-specific ветки (Cyborg tax, Lizard bonus, Privateer robbery, Crystals terraform/tax, Robot/Colony hulls) (**confirmed**).
- **Налоговые предохранители:** двухуровневая схема — агрессивный расчёт (`0xe54e`) + Cyborg max/relax + Final Economy clamp (`natives*SPI/5000`) снижает риск экономического коллапса (**confirmed**).
- **Бюджетная дисциплина апгрейдов:** tech-upgrade тратит только доступный `money+supplies-reserve` и дорожает по уровню (`current*100`) (**confirmed**).
- **Экономика+оборона связаны:** arming, threat marks, defensive builds/fighters/fcodes защищают производственную базу (**strong**).
- **Safety-pass в конце хода:** fuel check, warp validation, default missions/enemy — уменьшает число «мертвых» приказов (**confirmed**).

### Слабые стороны / провалы в PHost-арене
- **Host-side природа не равна TRN-стратегии:** ключевые эффекты достигаются прямой правкой HOST (`pdata/bdata/ship.hst`), а мост допускает только безопасный поднабор (cargo/budget/colonize best-effort). Наблюдение: 1–3 планеты, 4–13 ships, score 135–194 у 6 рас в probe1; но это не verdict оригинальному Q (**confirmed наблюдение + ограничение моста**).
- **Бюджетная несовместимость с PHost:** Q планирует по своей модели; PHost пересчитывает/отклоняет дорогие/невалидные заказы. Runner специально budget-режет tech/build/cargo, иначе Red Alert (**confirmed by runner report**).
- **Колонизация не материализуется:** Utility/processing готовят unload/colonize, но мост дает только 1 clan unload и не переносит полную host-side колонизацию/владение (**confirmed**).
- **Накопление вместо экспансии:** большие остатки supplies/credits (напр. R4: 69567 sup, 39487 mc на 2 планетах; R6: 16481/15771) при малом числе планет — признак, что добыча/локальная экономика живут, а конверсия в территорию/флот через мост ломается (**observation**).
- **Зависимость от глобального MEMO/порядка фаз:** стратегия не «локально робастна»; при частичном переносе приказов теряется связность плана (назначение есть, доставка/владение нет).
- **Ограниченная явная обратная связь по макро-цели:** нет видимого механизма «если не расту по планетам N ходов — перестроить экономику»; есть локальные реакции (ресурс/угроза/топливо/налог). **hypothesis по отсутствию в просмотренных срезах**.

## 6. Экономическая модель (императивы → подзадачи → правила)

| Императив | Подзадачи | Правила/механизмы |
|---|---|---|
| I1. Сохранить платежеспособность | Налоги, happy, не убить рост | `0xe54e` налоговая формула + happiness gates; Cyborg special; Final Economy clamp `base=natives*SPI/5000` |
| I2. Обеспечить производственную базу | База, техи, ресурсы на апгрейд | Авто-база 402/120/340/900; tech upgrade `current*100`; tech targets `var7/8/12/14/25`; при нехватке бюджета — пропуск |
| I3. Конвертировать ресурсы в активы | Mines/factories/defense/fighters/ships | `0xddd7` surface build; fighters 100mc+1T при угрозе; `0xf6f2` build ship; race-specific hull choices |
| I4. Обслужить кластерную экономику | Назначить корабли, закрыть спрос, вывезти излишки | `memo[12/14/6/22/26..29]`; assigning ship orders radii 810..8000; processing ship data unload/mission11; Spare Resources |
| I5. Поддержать экспансию | Колонисты/supplies на цели, terraform/special | Utility assignments hull 42/39/41/3/8/64; freighter unload; planet target markers `memo[2]/[37]/[50]` |
| I6. Защитить экономику | Торы, готовность, миссии, fcode, топливо | Arming/Armament/Warship missions; threat radius 830; fcode 2000; Final Fuel from neu |
| I7. Сохранить выполнимость хода | Убрать idle/invalid состояния | Default mission/enemy; warp validation; final fuel; memo turn marker |

**Краткая формула стратегии:** *централизованный планировщик host-side* сначала маркирует экономику и флот в MEMO, затем материализует это в базы/техи/приказы/налоги, а в конце чистит риски (налоги, топливо, idle). В PHost-арене доезжает в основном «локальная экономика + часть движения», но не «экспансия/полная колонизация».

## 7. Якоря (для сверки)

- Фазы/offset'ы: init/assign unassigned 0xd6ce; arming 0x2126; armament check 0x245e; warship assignments 0x2b6c; processing ship data 0x5745; assigning ship orders 0x57a9; starbase 0x5f93; warship missions 0x7b07; utility 0x8b38; movement 0x9f28; default mission 0xac9d; enemy set 0xaea2; spare resources 0xb070; cyborg 0xb2cd; final economy 0xb3c8; final fuel 0xb483; planning minerals 0x11c08.
- Функции: base build `0xf356`; tech upgrade `0xf63d`; ship build `0xf6f2`; taxes `0xe54e`; fcode `0xdc2f`; surface build `0xddd7`; threat mark `0xe9a5`; build selector `0x11f71`.
- Memo/поля: `memo[1][2]` count/clusters, `memo[1][150+i]` planet id, `memo[2]` занятость/маршрут, `memo[6]` demand, `memo[12]` planet cluster, `memo[14]` ship cluster, `memo[16]` threat, `memo[22]` supplied colonists, `memo[26..29]` mineral/money aggregates, `memo[30..32]` ready/target coords, `memo[33..35]` hull rating/ammo tables, `memo[37]` assigned planet/base, `memo[50]` ship linkage.
- Наблюдения 19.12: probe1 (The Q 3,4,6,8,10,11) final planets 1/2/3/3/1/1, ships 5/13/8/4/4/8, scores 135/171/194/163/143/163; probe2 The Q 2,4,7,10 scores 152/155/169/140. PHost принял TRN без Red Alert; Yellow alerts были редкими. Экономика/колонизация ограничены мостом.
- Ограничения анализа: не декомпилированы полностью `0xddd7/0xdc2f/0x12aab/0x12e22/0x1385d/0x127fc/0xff6a`; часть семантики memo-полей — по согласованию кода и существующих доков; это не заменяет пошаговый аудит каждой ветки.
