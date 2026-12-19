# The Q 1.52 — логика колонизации и экспансии (AST-уровень)

Дата: 2026-12-19. Цель: извлечь **логику** (не код) колонизации/экспансии The Q 1.52 для сравнения с Romulus. Код Romulus не анализировался.

Источники (только The Q): `THEQ-PHASES-DETAILED.md`, `THEQ-ECONOMY-LOGIC.md`, `THEQ-BUILTINS.md`, `THEQ-DECISION-LOGIC.md` (устаревшие места помечены), `THEQ-NATIVE-RUNNER.md`, `19_dec_PROBES.md`, AST `QPLAYER.Q` (`bots/tournament/theq_native/qplayer.py`) и точечные листинги оффсетов 0x5745/0x57a9/0x8b38/0x9f28/0xd6ce/0x7949/0xe1c4/0x133b6/0xe9a5/0x11f71/0xb6d4/0x1252e.

Обозначения: **confirmed** — видно в AST/коде (+часто согласовано с доком); **strong** — код+структура согласованы, но часть семантики поля/эффекта не прогнана отдельно; **hypothesis** — логика читается, но значение/намерение не доказано.

Ограничение: The Q — host-side бот; PHost/TRN-мост неполный (см. §8). Это описание **реальной логики скрипта**, а не того, что гарантированно доезжает в арену PHost.

## 1. Верхнеуровневый императив экспансии

**Императив:** расширяться не «одиночными колонизаторами», а через **кластерный план** в MEMO: привязать корабли/планеты к кластерам, оценить спрос на колонистов/ресурсы, назначить freighter/utility-корабли на доставку и выгрузку, затем довезти физически (waypoint/warp/fuel) и закрыть хвосты (default mission/fuel/spare resources).

Место в фазах (порядок влияния на экспансию):
`Assigning Unassigned Ships` (кластерная привязка) -> `processing ship data` (реальная выгрузка/mission 11/учёт колонистов) -> `assigning ship orders` (подбор freighter'ов под спрос планет/кластеров) -> `Warship/Starbase` (защита и производство транспорта) -> `Utility Ship Assignments` (terraform/colonize/special utility) -> `Ship Movement` (доставка) -> `Default/Enemy/Spare/Final Fuel` (добивка).

Ключевые роли:
- **Кластеры**: `memo[12][planet]` = кластер/назначение планеты; `memo[14][ship]` = кластер корабля; `memo[1][150+i]` = planet id по индексу кластера; `memo[1][2]` = число кластеров/элементов (**strong**).
- **Utility/colonizer roles**: freighter/colonizer = own hull 16 или 17 (`0xe1c4`, confirmed). Utility-раздача по hull: 3/8/64 terraformers, 24 (race2), 42 colonist transport, 39/41 amorphous/species-5 scanner, 14/18/104/15 возврат/сброс, 100/101/72/82 race>=9 special, 105 home-base courier.
- **Terraformers**: hull 8 -> целевой temp 51..100; hull 3 -> 0..49; hull 64 -> 0..49, но для race 7 + `memo[0][149]` до 0..99 (**confirmed by AST 0x8d60..0x8ec0**).
- **Race-specific expansion**: race 2 — hull 24 до 3 кораблей на подходящей планете; race 4 — hull 39 при species-5 ammo planets (строительство в starbase); race 5/11 — hull 42; race 7 — hull 64 и Crystals tax/temp; race >=9 — квота hull 100/101/72/82 по базе.
- **Экономика/флот**: starbase строит базу/tech/флот (`0xf356/0xf63d/0xf6f2/0x11f71`), а экспансия потребляет колонистов (`planet.colonists`), supplies, топливо (`planet.neu`) и слот freighter'а.

## 2. Как выбираются цели и планеты

### 2.1 Привязка свободных кораблей (`Assigning Unassigned Ships`, 0xd6ce, strong)
Для каждого своего корабля (`owner==race_id`) с `memo[14][ship]==0`:
- если `ship.beam_banks + ship.torp_banks + ship.bays > 0` и есть `memo[50][ship]` -> `memo[14][ship]=memo[12][memo[50][ship]]` (унаследовать кластер связанной планеты);
- иначе ищет ближайшую планету (`builtin19` от ship.x/y, radius 30000, n=1..), берёт первую с `memo[12][planet]!=0` -> `memo[14][ship]=memo[12][planet]`.
Смысл: любой свободный корабль должен попасть в существующий кластерный контур.

### 2.2 Обработка данных freighter'ов (`processing ship data` -> `0x133b6`, confirmed/strong)
Предусловия: `builtin28(11)`; только свой корабль; для hull 16/17 (`0xe1c4`) обнуляет `memo[11][ship]`. Берёт `target=memo[37][ship]`.

**A. Своя или неколонизированная цель (`planet.owner==0` ИЛИ `planet.owner==race_id` и `ship.col>0`)**:
- если `planet.owner==0`: `ship.unplanet=target`, `ship.unCol=ship.colonists`, `ship.unSup=ship.supplies` (подготовка выгрузки/колонизации);
- если своя: `planet.colonists += ship.col`, `planet.supplies += ship.supplies` (прямое пополнение);
- в обоих случаях: `memo[22][planet] += ship.col`; `ship.mission=11`; `ship.col=0`; `ship.supplies=0`; `memo[18][planet]=1`.
Смысл: выгрузка колонистов/припасов приоритетна; для пустой планеты — через unload-поля, для своей — прямым добавлением (host-side).

**B. Чужая/враждебная цель (сложная ветка, strong/hypothesis по смыслу части условий)**:
- условие входа: `race_relation(planet.owner)==0` или `memo[12][planet]` задано (по AST: `planet.owner race_relation ==0 or memo[12][planet]`);
- считает уже летящих/стоящих колонистов своих freighter'ов в той же точке (`builtin20` по coord, фильтр own+hull16/17+unCol>0);
- `need = planet.colonists * memo[0][19+planetOwner] * (20 + planet.mines) / (memo[0][7+race_id]*20) * 110/100 + 1`;
- если `need` не покрыт уже и условия relation выполняются, выставляет `ship.unplanet/unCol=min(ship.col,need)` и шлёт координационное сообщение (`"In coordinated efforts..." / take control / The Q` через builtin15/16/17/33/12); иначе `ship.mission=0`.
Смысл: попытка координированного захвата/колонизации чужой планеты с оценкой нужных кланов; рискованно для TRN-моста.

**C. Угроза (`0xe9a5`, confirmed)**: для каждого чужого корабля с `race_relation(owner)==0` берёт ближайшую планету к `(ship.xWay,ship.yWay)` (`builtin19`) и если `distance_x10(ship.x,y -> xWay,yWay-планета) <= 830` ставит `memo[16][planet]=1`.

**D. Агрегация ресурсов (`0xec28`, confirmed)**: для индекса кластера копирует minerals/money планеты `memo[1][150+i]` в `memo[19][100/150/200/250+i]` с cap 30000.

### 2.3 Подбор заказов снабжения (`assigning ship orders`, 0x57a9, strong)
- Перебор планет кластера `memo[12]==var22`: если `memo[22] < memo[6]` и `memo[2]==0` — активировать планету (`memo[2]=1`) при `ebad(planet)`; на ранней игре (`turn<=10`) активирует и own/neutral.
- Если планета не активирована, но подходит — ищет соседей в radius 30000 (`builtin19`), проверяет `memo[3]` в {1..3} и `ebad`/own/neutral ранней игры, агрегирует спрос: `memo[6][neighbor]+=memo[6][planet]`, помечает neighbor.
- Читает memo pages 26-29; суммирует ресурсы своих планет (`0xe432`, cap 30000).
- Основной цикл радиусов: `var26 = 810..8000 step 810` (confirmed). Ищет own freighter hull16/17 (`e1c4`) с `memo[11]==0`, `memo[14]==cluster`, не «готов/занят» (`0x12696` false), подбирает ближайшую планету в радиусе, пропуская ранние неподходящие/`memo[16]==99`/`0x11a93`.
- При назначении: если у корабля есть `memo[37]` — загрузить (`0x1252e`, у race 6 особые коэффициенты 2/3 и 5/6 vs 5/6 и 6/6), затем выставить mission/target (`0x127fc`, `0x12792`). При перепоставке (`memo[22]>memo[6]`) сбрасывает `memo[2]`, уменьшает избыток, перераспределяет на соседей (810/1620 окно) через `0xe3e2`.
- Финал: добирает свободные freighter'ы (`0x127b3`), доп. перераспределение `0x12aab/0x12e22`, затем `0x1385d(cluster)`.

`ebad` (`0xebad`, confirmed): возвращает «не годится» при `memo[41] >= memo[46]+5`; иначе считает неподходящей при `memo[41]` в `[memo[46], memo[46]+5)` и `race_relation(owner)==0` (враг). Иначе пригодна.

### 2.4 Выбор целей Utility (`Utility Ship Assignments`, 0x8b38, confirmed/strong)
- **Race >=9 prepass**: всем `memo[30][ship]=1`; для своей базы quota: если `memo[3][base]==1` и `planet.species==2` и `natives>=40000` -> 5; если `memo[3]==1` -> 3; иначе 1. Считает свои hull 100/101/72/82 в точке базы; лишним оставляет пометку, недостающим `memo[2][base]=quota-count`.
- **Terraformers 3/8/64**: ищут планету (`builtin19`, radius 4000, затем шире до 30000) где `memo[40]==0`, `memo[5]>=200`, temp в целевом диапазоне (`100-planet.temp`). Найдена -> waypoint `memo[31/32]=coords`, `memo[45]=0`; нет -> `0x7949`.
- **Race>=9 hull 100/101/72/82**: если `memo[30]` установлен — лететь к ближайшей базе с `memo[2][base]>0`, уменьшить `memo[2][base]`, очистить `memo[14]`.
- **Race 2 hull 24**: планета `memo[5]>=200`, temp 51..100, на ней <3 своих race2 кораблей -> waypoint + `memo[30]=1`.
- **Hull 42**: если `memo[50]==memo[37]` — загрузить колонистов `min(freeCargoByE16b, planet.colonists-memo[6][planet])` с планеты на борт; иначе лететь к `memo[50]`.
- **Hull 39/41**: если текущая `memo[37]` — species 5 (amorphous) -> `fcode='pop'`, очистить waypoint; иначе искать species 5 (`memo[40]` критерий в коде) и лететь `fcode='trg'`; иначе к `memo[50]`.
- **Hull 14/18/104/15**: `call 0x7949` (сброс/возврат/разгрузка).
- **Hull 105 post-pass**: привязать к домашней планете `memo[1][150+cluster]` без `memo[2]`; если уже занят — может переехать на более близкую.
- **Пустая планета, «посев» (0x97e4..0x98a5, confirmed)**: для своего корабля с `colonists>0`, если `memo[37]` есть, `memo[2][planet]==0`, `planet.owner==0`, `planet.species!=5` -> `ship.col--`, `ship.unCol++`, `ship.unplanet=planet`, `memo[2][planet]=1`. Это выгрузка **ровно 1 клана**.

## 3. Состав колонии / пакет доставки

Что The Q реально формирует (по коду):

| Ситуация | Что делает | Поля/эффект | Уверенность |
|---|---|---|---|
| Freighter 16/17 над пустой планетой (`owner==0`) | Готовит unload всего груза колонистов+supplies | `unplanet=target`, `unCol=ship.col`, `unSup=ship.supplies`, `mission=11`, `memo[22]+=col`, обнуление col/supplies | confirmed |
| Freighter 16/17 над своей планетой (с колонистами на борту) | Прямо добавляет на планету | `planet.colonists+=ship.col`, `planet.supplies+=ship.supplies`, `mission=11`, обнуление col/supplies | confirmed |
| Freighter 16/17 в сложной чужой ветке | Считает `need`, может выгрузить часть | `unCol=min(ship.col,need)`, `unplanet=target`, координационное сообщение | strong (формула), hypothesis (политический смысл) |
| Любой свой корабль с colonists>0 над пустой планетой (Utility pass) | «Посев» 1 кланом | `ship.col--`, `ship.unCol++`, `unplanet=planet`, `memo[2]=1` | confirmed |
| Hull 42 на своей/назначенной планете | Забирает колонистов | `ship.col += min(freeCargo, planet.colonists-memo[6])`, `planet.colonists -= amount` | confirmed |
| Загрузка перед вылетом (`0x1252e`) | Берёт колонистов+supplies с планеты | race 6: колонисты `min(...) *2/3`, supplies `min(...) /5`; иначе `*5/6` и `/6`; обновляет `memo[22]`, ship/planet | confirmed code |

Ответы на ключевые вопросы:
- **Груз freighter'а**: колонисты (`ship.col`, offset 43) и supplies (`ship.supplies`, 73). Минералы в этом пути не выгружаются как колонизационный пакет; минералы фигурируют в planning/logistics агрегатах.
- **«1000-colonist loads?»** — **не подтверждено**. В AST нет литерала 1000 для загрузки/выгрузки колонистов. Фактические объёмы: весь текущий `ship.col` (для unload) или `min` по free cargo / `planet.colonists-memo[6]` / race-коэффициентам (`0x1252e`). Число 1000 встречается как cap ресурсов/денег в других местах (не колонисты).
- **Сколько выгружает**: в пустую/свою цель — весь `ship.col` (и весь supplies). В чужой сложной ветке — `min(ship.col, need)`. В utility-посеве — ровно 1 клан.
- **Когда цель своя/neutral/другая**: own+colonists -> прямое добавление на планету; owner==0 -> unload-поля (колонизация); чужая+враждебная relation -> расчёт `need`, возможная частичная выгрузка и сообщение; иначе mission очищается.
- **Borg-like?** Для пустой планеты — по смыслу да, выгрузка кланов + mission 11; для своей — догрузка населения/припасов. Но в PHost/TRN это не эквивалентно штатной host-side колонизации (см. §8).
- **Race-specific**: race 6 особые коэффициенты загрузки (`0x1252e`); race 7 + `memo[0][149]` расширяет temp для hull 64 до 99; race 2 hull 24 ограничение до 3 кораблей; race>=9 квоты 100/101/72/82.

Детали `0x1252e` (загрузка, confirmed by AST): берёт доступных колонистов `min(capacityBy14e48, planet.colonists-memo[6], >=0)`. Для race 6: `colonistsToLoad = min(request, limit, freeCargo*2/3)`, `suppliesToLoad = min(planet.supplies, colonistsToLoad/2, freeCargo/5)`. Для остальных: `min(request, limit, freeCargo*5/6)` и `min(planet.supplies, colonistsToLoad/5, freeCargo/6)`. Затем уменьшает `planet.colonists`, `memo[22]`, `planet.supplies` и увеличивает `ship.col`, `ship.supplies`.


## 4. Поддержка колоний после основания

Механизмы поддержки (host-side намерение):
- **Прямая доставка**: `assigning ship orders` подбирает freighter'ы по demand (`memo[6]`) и уже поставленному (`memo[22]`), в радиусах 810..8000; `0x1252e` грузит колонистов/supplies; `0x127fc/0x12792/0x127b3` назначают маршрут/миссию.
- **Догрузка припасов/денег**: `Spare Resources` (0xb070) на своей планете с `factories>20`, `memo[3]!=1`, `supplies+money>0` отдаёт supplies freighter'у своего кластера и добавляет cash (`ship.cash`) из money/supplies до cap 10000 (**strong**; точная экономическая семантика cash — hypothesis).
- **Топливо**: `Ship Movement` дозаправляет при route (`memo[2]` спец. случай для HYP hull 51/77/87) и/или с планеты `memo[37]` по нейтронию; `Final Fuel Check` (0xb483) добирает fuel из `planet.neu` своей планеты (`memo[37]`) до need (1 или min(26,maxFuel) при маршруте) (**confirmed**).
- **Кластерный спрос**: `memo[6]` — потребность, `memo[22]` — уже обеспечено, `memo[2]` — планета активна в обработке, `memo[3]` — статус/тип планеты в кластере (точная семантика значений 1..3 hypothesis).
- **Terraformers**: hull 3/8/64 летят на планеты с `memo[5]>=200` и подходящим temp; реальный terra-эффект зависит от host-side исполнения приказа/возможности hull (в коде назначения виден выбор цели, не сама формула терраформа).
- **Оборона/угроза**: `memo[16]` угроза (radius 830), warship assignments/missions, starbase fighters/fcode; но это косвенная защита экономики, не рост колонии.

Почему в PHost-арене колонии почти не растут (1-3 планеты в probes, confirmed наблюдение из `19_dec_PROBES.md`):
- The Q принимает решения host-side и меняет `pdata/bdata/ship.hst` напрямую; TRN-мост экспортирует только безопасный поднабор.
- Колонизация/выгрузка (`unplanet/unCol/unSup`, mission semantics) не имеет полного TRN-аналога. Runner делает best-effort: 1-clan unload `0x08` на орбите unowned planet; этого недостаточно для нормальной экспансии.
- PHost бюджет/валидатор режет дорогие заказы; часть экономики не материализуется.
- В probe1: у 6 рас The Q `first_colony_turn=1`, `planets_last` 1/2/3/3/1/1, `ships_last` 5/13/8/4/4/8, scores 135-194; `ship_500_turn=None`. В probe2 аналогично 1 планета у 4 рас.

## 5. Несколько волн / масштабирование

- **Квоты/лимиты**: race>=9 utility quota 1/3/5 по `memo[3]`/species/natives. Race2 hull24 — не более 3 на целевой планете. `0xea41` строит авто-базу только если общее число кораблей < 400 (confirmed). `0x11f71` гейтит постройку: `var19 < min(5,var21) * min(memo[1][2]*var65535/3,...)` -> reject (confirmed gate shape; смысл параметров hypothesis).
- **Слоты/корабли**: циклы по 1..500 (`var_next_ship/planet/base`) — лимит host slots 500. Это не «строить до 500 осознанно», а обход всего массива.
- **Кластеры**: `memo[1][2]` — число кластерных элементов; assigning ship orders и starbase идут по `1..memo[1][2]`; новый кластер/планета должен быть отражён в `memo[1]/memo[12]/memo[14]`, иначе не попадёт в demand loop (**strong**).
- **Радиусы**: 810..8000 шаг 810 — подбор freighter->planet в assigning ship orders (confirmed). 30000 — широкий поиск ближайших планет/кластерная агрегация (confirmed). 4000 — поиск terra/special целей (confirmed). 830 — threat/планетная близость/минеральный scan (confirmed). 2000 — поиск врага для fcode (из economy/other phases, strong).
- **Волны**: явного «wave N» счётчика нет; есть итеративные проходы по радиусам, перераспределение избытка (`memo[22]>memo[6]` -> `0xe3e2`), и повторная обработка до исчерпания `var24/var23`. Это даёт эффект нескольких волн в пределах одного/последующих ходов: сначала ближние цели (810), потом дальние (до 8000).
- **Как новая планета входит в demand system**: нужна привязка к кластеру (`memo[12][planet]`), ненулевой спрос (`memo[6]`), и чтобы её подобрал цикл assigning ship orders (`memo[2]==0`, критерий `ebad`/ранняя игра/соседняя агрегация). Колонизационный «посев» ставит `memo[2]=1` и `unplanet/unCol`, но полноценное включение в экономику зависит от последующих фаз/мемо-инициализации (часть вне разобранных срезов, hypothesis).
- **Build selector (`0x11f71`, confirmed code)**: режимы 1..11 вызывают `0xf6f2` с фиксированными hull-парами: 1->(10,3,3,0), 2->(10,21,3,0), 3->(10,27,3,0), 4->(10,40,3,0)/(10,59,3,0), 5->(10,44,3,0)/(10,59,3,0), 6->(10,51,3,0)/(10,54,3,0), 7->(10,59,3,0)/(10,66,3,0), 8->(10,77,3,0)/(10,73,3,0), 9->(10,85,3,0), 10->(10,87,3,0)/(10,91,3,0), 11->(10,95,3,0)/(10,98,3,0). Точная интерпретация аргументов `f6f2` кроме hull/slot — hypothesis.

Поведение `0x7949` (reset/return, confirmed): берёт `target=memo[38][ship]`; если 0 — выход. Если `target == memo[37][ship]` и база не строит (`base.138==0`) — назначает базе обслуживание этого корабля (`base.138=2`, `base.136=ship`) и выгружает на планету все колонистов/minerals/supplies/money корабля, обнуляя груз. Если target иной — ставит waypoint в coords target (`memo[31/32]`), `memo[45]=0`. В конце `memo[30]=1`.

## 6. Расовая специфика экспансии

| Раса/условие | Поведение | Уверенность |
|---|---|---|
| Race 2 (Lizard) | Hull 24: ищет `memo[5]>=200`, temp 51..100, не более 3 своих race2 кораблей в точке; Lizard tax bonus в default mission | confirmed/strong |
| Race 4 | В starbase строит hull 39 по числу ammo-planets (`species==5`) и лимиту (из PHASES) | strong |
| Race 5 (Privateer) | Warship/privateer robbery logic (mission 9/7/10), не экспансия колонией; hull 42 build в starbase (race 5/11) | strong |
| Race 6 (Cyborg) | `0x1252e` берёт колонистов/supplies агрессивнее (2/3 и /5 вместо 5/6 и /6); Cyborg native tax branch | confirmed |
| Race 7 (Crystals) | Hull 64 terra range 0..99 при `memo[0][149]`, иначе 0..49; Crystals tax/temp ветка; starbase может строить 64 | confirmed/strong |
| Race >=9 | Prepass квота hull 100/101/72/82 (1/3/5), назначение к базам с `memo[2]>0`; starbase race 9/10/11 желаемые hull 82/101 | confirmed/strong |
| Race 5/11 | Строят hull 42 Meteor при отсутствии (starbase) | strong |
| Любая, hull 39/41 | Работа с species==5 планетами: `fcode=pop` на месте, иначе поиск и `fcode=trg` | confirmed |
| Любая, hull 105 | Назначение к домашней планете кластера (`memo[1][150+i]`) без `memo[2]`; перераспределение ближе | confirmed |

## 7. Сильные стороны и слабые места

### Реальная логика The Q (сильные стороны)
- **Кластерная модель**: единый план через `memo[12]/[14]/[6]/[22]/[26..29]` связывает производство, доставку и колонизацию.
- **Ролевая специализация hull'ов**: freighter 16/17, terra 3/8/64, colonist 42, species5 39/41, utility 14/18/104/15, special 100/101/72/82/105 — поведение выбирается по роли.
- **Координация поставок**: радиусный поиск 810..8000, перераспределение избытка, учёт уже летящих колонистов (`memo[22]`), отметка угроз (`memo[16]`).
- **Явное планирование выгрузки**: `unplanet/unCol/unSup` + `mission=11` + прямое добавление на свою планету.
- **Safety/связность**: 0x7949 возврат/разгрузка, final fuel, default mission/enemy, threat marks.

### Слабые места / провалы в мосте (важно разделять)
- **Host-side != TRN**: ключевые действия (прямая правка host, unload semantics, ownership effects) не выражаются полностью в TRN. **Confirmed ограничение моста.**
- **Колонизация ломается на мосте**: есть логика выгрузки, но runner даёт только 1-clan best-effort unload на орбите unowned planet; сложная чужая ветка/координация не переносится.
- **1-клановый «посев» в utility**: даже в родной логике пустая планета помечается после выгрузки всего 1 клана (0x982b), что само по себе хрупко без последующей массовой доставки.
- **Зависимость от MEMO-консистентности**: если `memo[12]/[14]/[37]/[50]/[6]/[22]` рассинхронизированы, цепочка разваливается.
- **Сложность/непроверенные ветки**: чужая colonize-ветка в 0x133b6, helper'ы 0x127b3/0x127fc/0x12aab/0x12e22/0x1385d, часть смыслов memo-полей — hypothesis.
- **Слабая наблюдаемая экспансия в PHost probes**: 1-3 планеты на расу, нет 500 ships; это измерение моста, не приговор оригиналу.

## 8. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизмы (AST) |
|---|---|---|
| E1. Привязать активы к плану | Назначить свободные корабли кластерам | `memo[14]=memo[12][memo[50]]` или ближайшая планета с `memo[12]!=0` (0xd6ce) |
| E2. Найти куда расширяться/везти | Определить спрос и активные планеты | `memo[22] < memo[6]`, `memo[2]` activation, `ebad`, соседняя агрегация спроса radius 30000 (0x57a9) |
| E3. Доставить колонистов/припасы | Загрузить, назначить маршрут, выгрузить | freighter 16/17; load `0x1252e`; assign `0x127fc/0x12792/0x127b3`; unload/mission11 в `0x133b6` |
| E4. Посеять новую колонию | Выгрузить минимум на пустую планету | empty planet (`owner==0`, species!=5, `memo[2]==0`): `col--, unCol++, unplanet`, `memo[2]=1` (0x982b) |
| E5. Подготовить цели терраформом/спецролями | Направить utility hull'ы | terra 3/8/64 по temp+`memo[5]>=200`; 39/41 species5; 42 colonist loading; 105 home; 100/101/72/82 quotas (0x8b38) |
| E6. Удержать логистику живой | Fuel/supplies/cash/возврат | movement fuel+HYP, final fuel from `planet.neu`, spare resources cash/supplies, `0x7949` reset/return |
| E7. Защитить расширение | Пометка угроз и военный контур | `memo[16]` threat radius 830 (0xe9a5); warship/mission/enemy/default phases |

## 9. Ключевые константы/формулы/offset'ы (свод)

| Элемент | Значение / смысл | Уверенность |
|---|---|---|
| 0xd6ce | `Assigning Unassigned Ships` | confirmed |
| 0x5745 | `processing ship data` (вызывает 0x133b6, 0xec28 по кластерам, 0xe9a5) | confirmed |
| 0x133b6 | freighter unload/colonize/messaging logic | confirmed |
| 0xe1c4 | freighter/colonizer predicate: own hull 16 или 17 | confirmed |
| 0x7949 | reset/return: unload at base (set base 138/136, transfer cargo/money) или waypoint to target + `memo[30]=1` | confirmed |
| 0xe9a5 | threat mark: enemy ship near planet (<=830) -> `memo[16][planet]=1` | confirmed |
| 0x57a9 | `assigning ship orders` | confirmed |
| 0xebad | planet suitability filter (`memo[41]/memo[46]`, relation) | confirmed code, semantics hypothesis |
| 0x8b38 | `Utility Ship Assignments` | confirmed |
| 0x9f28 | `Ship Movement` | confirmed |
| 0xb6d4 | hull table init: `memo[33]` rating, `memo[34/35]` torp targets | confirmed |
| 0x11f71 | build selector modes 1-11 -> hull pairs via `0xf6f2`; gate by `var19` и `memo[1][2]` | confirmed code |
| 0x1252e | load colonists/supplies from planet to ship; race 6 ratio 2/3,/5 else 5/6,/6 | confirmed |
| Радиусы | 810..8000 step 810 (freighter assignment), 30000 (nearest/aggregate), 4000/30000 (utility search), 830 (threat/mineral proximity), 2000 (fcode enemy scan) | confirmed/strong |
| Колонизация пустой планеты | owner==0, species!=5, `memo[2]==0` => `col--, unCol++, unplanet`, `memo[2]=1` | confirmed |
| Unload freighter на пустой | `unCol=ship.col`, `unSup=ship.supplies`, `mission=11`, `memo[22]+=col`, col/sup=0 | confirmed |
| Demand/plan memos | `memo[2]` active/route, `memo[6]` demand, `memo[11]` ship work flag, `memo[12]` planet cluster, `memo[14]` ship cluster, `memo[16]` threat, `memo[18]` unload marker, `memo[22]` supplied colonists, `memo[26..29]` aggregates, `memo[30..32]` ready/target coords, `memo[37]` assigned planet/base, `memo[50]` linked planet/ship | strong/hypothesis (по согласованию кода и доков) |
| Mission 11 | используется в colonize/unload пути обработки данных корабля | strong |
| HYP hulls | 51/77/87 special hyperjump in movement (`fcode=HYP`, warp=1, fuel adjust) | confirmed |
| Enemy-colonize need (0x133b6) | `need = planet.colonists * memo[0][19+planetOwner] * (20 + planet.mines) / (memo[0][7+race_id]*20) * 110/100 + 1`; сравнивается с суммой уже летящих own freighter colonists в той же точке | confirmed formula, hypothesis semantics |
| 0x1252e load | race 6: col `min(req,limit,free*2/3)`, sup `min(planet.sup, col/2, free/5)`; иначе col `*5/6`, sup `/6` и `/6`; уменьшает planet/memo[22], увеличивает ship | confirmed |
| 0x982b seed colonize | only if own ship has colonists, target exists, `memo[2]==0`, `planet.owner==0`, `species!=5`; unloads exactly 1 clan | confirmed |
| 0x133b6 own/neutral unload | owner==0 => `unplanet/unCol/unSup`+mission11; own => direct planet add; always `memo[22]+=col`, col/sup=0, `memo[18]=1` | confirmed |
| Utility cargo top-up (0x98a8+) | armed own ship over own planet with resources: may load torps/fuel/colonists/supplies by conditions (memo[33]<=10, mission_group, freeCargo) | strong |
| Spare Resources | own planet, `memo[3]!=1`, factories>20, supplies/money available; transfer to same-cluster freighter: supplies then cash cap 10000 | strong |

## 10. Итог (для сравнения с Romulus)

The Q мыслит экспансию как **централизованную кластерную логистику**: сначала план в MEMO, потом назначение ролей hull'ов, потом выгрузка/доставка/перераспределение. Это потенциально мощнее локальной эвристики, когда host-side состояние доступно целиком. В PHost-арене эта сила почти не проявляется: мост не переносит полноценно колонизацию/владение/часть unload-семантики, поэтому наблюдается «живая, но не растущая» экономика (1-3 планеты).
