# The Q 1.52 — логика военного флота (для сравнения с Romulus)

Дата: 2026-12-19. Цель: извлечь **верхнеуровневую военную логику** The Q (кораблестроение, роли/рейтинги, вооружение, назначения/миссии, движение, оборона, дипломатия, расовые ветки) для сравнения с Romulus. Это не спецификация реализации.

Источники (read-only): `arena/analysis/THEQ-PHASES-DETAILED.md` (основной, AST+runtime), `THEQ-ECONOMY-LOGIC.md`, `THEQ-DECISION-LOGIC.md` (старее, сверено с PHASES/AST), `THEQ-BUILTINS.md`, `19_dec_PROBES.md`, `DOS-RE-THEQ.md` (через DECISION-LOGIC ссылки), AST `QPLAYER.Q` (`bots/tournament.theq_native/qplayer.py --listing`) для ключевых смещений. Romulus Pascal не читался.

Обозначения: **confirmed** — код+runtime/две независимые опоры; **strong** — код согласован со структурой/наблюдением; **hypothesis** — читается из кода, но семантика/порог не подтверждён отдельным прогоном. Числа/поля без подтверждения не выдумывались.

## 1. Военный императив и место в общей стратегии

**Императив:** флот в The Q — не самостоятельная игра, а инструмент централизованного host-side плана. Он обслуживает 4 задачи: (1) защита экономики/баз/планет, (2) атака/сдерживание врагов, (3) сопровождение экспансии (захват/колонизация/перевозка), (4) расовая спец-логистика (Privateer robbery/tow, terraformers, спец-утилиты).

**Как встроен в экономику/кластеры (strong):** решения принимаются по глобальным MEMO-массивам, а не автономно кораблями. Корабль привязан к кластеру/планете (`memo[14]` ← `memo[12]`/`memo[50]`, `Assigning Unassigned`, 0xd6ce). Экономика даёт ресурсы/базы/техи (`Performing starbase functions`, 0x5f93; `Final Economy/Fuel`), а флот потребляет их (торпы, топливо, supplies, fighters) и возвращает безопасность/территорию. Производство кораблей ограничено базой, tech, компонентами, mineral/mc бюджетом и лимитами флота.

**Режим агрессии/обороны (strong/hypothesis):** прямого одного "aggressive mode" флага в военных фазах не видно как ветвления на атаку/оборонy; поведение складывается из условий. Глобалы из DECISION-LOGIC: `[0x1ce]` (`global_1cf`/`builtin35`) влияет на пороги tech/движения (`var25=6/10`, warp/engine пороги); `[0x24]`/`[0x27]` — team/alliance-related (**hypothesis по имени, упоминается в DECISION-LOGIC/DOS-RE**). Фактический боевой режим определяется отношениями (`race_relation`), угрозой (`memo[16]`, planetary firepower), наличием цели, готовностью корабля и расой.

**Дипломатический контекст (confirmed):** `builtin36 = race_relation(race)` читает битмаску отношений (`DGROUP:0x1b6` в DECISION-LOGIC; в AST используется как `builtin36(race_relation)`). Значение 0 трактуется как враг/не-друг, 1 — дружественный/допустимый в фильтрах (**strong по использованиям**). `builtin24` в AST обозначен как `?` в листинге, но по THEQ-BUILTINS индекс 0x24 = `race_relation` (имя в таблице), а в коде встречается вызов `builtin24` в default-mission/координатной проверке — **в листинге имя может быть неполным; confidence: hypothesis на семантику конкретного вызова**.

## 2. Классы/роли/рейтинги кораблей

**Рейтинг hull (confirmed/strong):** `memo[33][hull]` — боевая ценность/рейтинг hull. Инициализируется таблицей (функция 0xb6d4, упомянута в PHASES/ECONOMY): hull 1/14/15/16/17/21/8/9 имеют нулевые/низкие боевые цели; боевые hull'ы имеют ненулевые рейтинги (примеры из кода: hull 2→34/14, 10→42/18, 19→65/40, 20→80/40 в ammo-таблицах; сам `memo[33]` используется как порог/сортировка). В назначениях warship-кандидат: `memo[33][hull] > 5` (**strong**).

**Таблицы вооружения (strong):** `memo[34][hull]` и `memo[35][hull]` — целевые уровни torp/fighter-related ammo по hull (два профиля). Целевой запас торпед: `(memo[35][hull] + memo[34][hull]) / 2`; полный целевой — `memo[35][hull]` для проверки/дозарядки. Значения берутся из таблицы 0xb6d4 (**code-present**).

**Определение warship/utility (strong):**
- Warship для arming: свой корабль в позиции базы с `bays!=0 OR torp_banks!=0`.
- Warship для assignments/missions: `owner==race`, `memo[30]==0`, `memo[36]==0`, `memo[33][hull] > 5`.
- "Не вооружённый/не боевой": `(beam_banks + torp_banks + bays) == 0` → `memo[30]=1` в arming; missions пропускает дальнейшую боевую логику.
- Freighter: helper `0xe1c4` — свой и hull 16 или 17 (**confirmed в PHASES**).
- Utility/спец роли по hull id: terraform 3/8/64; колонизатор/транспорт 42; bioscan/ammo-planet utility 39/41; спец race>=9 100/101/72/82; special 105; возврат/разгрузка 14/18/104/15; hyperjump 51/77/87.
- `mission_group(hull)` (`builtin27`) выделяет hull'ы с особым mission-поведением (default mission 2/9/10).

**Наблюдаемое в арене (probes 19.12, ограничение моста):** warships 0–4 на расу, freighters 3–11, общий флот 4–13 у The Q; это отражает и экономические лимиты, и неполный TRN-мост.

## 3. Постройка флота на базе

**Где принимается решение (confirmed by offsets):** `Performing starbase functions` (0x5f93). Ключевые helper'ы: `0xf356` (строительство базы), `0xf63d` (tech upgrade), `0xf6f2` (заказ постройки корабля), `0x11f71` (селектор hull-пары по режиму), `0xff6a` (загрузка/снабжение), `0xea41` (авто-база при ресурсах).

**Предусловия базы/экономики (confirmed):** база строится при `money+supplies>=900 && tri>=120 && neu>=402 && dur>=340`; стоимость 402N/120T/340D/900mc, tech 1/1/1/1. Native species bonus: 8→techE=10, 1→techH=10, 7→techW=10, 9→techT=10. `0xea41` строит базу на своей планете без базы при тех же ресурсах и общем числе кораблей <400.

**Tech gating (strong):** `0xf63d` поднимает tech пока `current<target` и бюджет `max(money-reserveM,0)+max(supplies-reserveS,0) >= current*100`; списывает `current*100` mc за шаг. В starbase: при контексте кластера techE→`var12`, techH→6; без контекста techH→`var14`, techE→5; `var25=6` если `global_1cf` иначе 10. При конфликте/поздней игре поднимает techW/techT/techH до порогов (`var25/var8/var7`) (**strong**).

**Заказ постройки (`0xf6f2`, strong):** только если текущего build нет (`base.142==0`), hull/engine/beam/torp валидны по tech, есть компоненты и mineral/mc ресурсы. Подбирает допустимые engine/beam/torp при ограничениях, списывает ресурсы, выставляет build order. При ошибке печатает `!!Error...`.

**Селектор hull (`0x11f71`, code-present/hypothesis по семантике):** режимы 1..10 выбирают пару hull'ов из таблицы (наблюдаемые значения: 10,3,21,27,40,44,51,54,59,66,73,77,85,87...) и вызывают `0xf6f2` при проходе gate по `var19`, `memo[1][2]`.

**Расовые постройки (strong):** race 9/10/11 (turn>=5) — желаемые hull 82/101; race 1/2 — hull 7/8/3/24 по условиям; race 4 — hull 39 при наличии ammo-planets (species==5) и лимите; race 5/11 — hull 42 Meteor; race 7 — hull 64 Vindicator по пригодным планетам. Также при дефиците/угрозе строит hull 105 (special/freighter-role) или 17/16.

**Оборона базы (strong):** если рядом враги (`race_relation==0`) и есть `money>=100, tri>=1`, `base.fighters++`, списывает 100mc+1T. Торпы/боезапас догружаются кораблям в координатах базы через `0xff6a`.

## 4. Вооружение и боеготовность

**Arming (0x2126, strong):** для каждой своей базы сканирует свои корабли в точке базы (`builtin20`, radius 0). Для корабля с `bays!=0 OR torp_banks!=0` выставляет `memo[2][ship] = (memo[35][hull] + memo[34][hull]) / 2`. Затем перераспределяет торпы между своими кораблями с ненулевой целью и одинаковым типом торпедной трубы (`ship.tube`): донор с избытком передаёт приёмнику до цели, с учётом свободного груза (`min` через `builtin6` и helper 0xe16b). После этого догружает с базы/планеты (`0xff6a`) до целей (`memo[35]`, затем `memo[34]`). Финальная маркировка: полностью невооружённый `(beams+torps+bays)==0` → `memo[30]=1`; иначе чистит `memo[30/31/32]`.

**Armament Check (0x245e, strong):** проход 1 — если есть назначенная база `memo[37]` (своя, `memo[3]==1`) и торпед меньше половины цели `(memo35+memo34)/2`, корабль не готов (`memo[30]=1`). Если торпед меньше полного `memo[35]` и есть `memo[50]` точка снабжения — ставит waypoint `memo[31/32]=coords(memo[50])`, `memo[30]=1`. Проход 2 — для `memo[30]==0` и повреждённых: если база `memo[38]` уже чинит/строит этот ship (`base.136==ship`) — skip; иначе переливает supplies с планеты на корабль до `damage*5` (ограничено cargo и planet supplies). При нехватке supplies ставит waypoint на базу/точку ремонта и `memo[30]=1`.

**Планетарная огневая/угрозовая оценка (0x175d / Planetary Firepower Check, strong by DECISION-LOGIC+AST start):** очень тяжёлая фаза (профиль: `distance` ~5478, `race_relation` ~10333, `builtin14`/memo read ~6564 по DECISION-LOGIC). Для планет считает боевую/угрозовую оценку от состава (mines/defense/fighters context), владельца/отношений (`race_relation`) и расстояний; константы радиусов 3600/850/1650/3400 фигурируют в фазе (**confirmed by DECISION-LOGIC profile**). Результат пишется в MEMO (в AST видно `memo[46]` для оценки, `memo[33]` рейтинги hull и т.д.). Семантика каждого радиуса — **hypothesis** (порог дальности угрозы/поддержки/перехвата).

**Тактический смысл:** The Q не отправляет "голый" warship. Сначала доводит торпы, потом проверяет повреждение/supplies, потом назначает миссию.

## 5. Назначения, цели, миссии, движение

**Warship Assignments (0x2b6c, strong по ключевым веткам):** фильтр кандидата — свой, `memo[30]==0`, `memo[36]==0`, `memo[33][hull]>5`.

- **Privateer (race 5, strong):** при beam banks и отсутствии `memo[37]` сканирует ближайшие корабли. Считает ценность чужих (`race_relation==0`) по colonists/cargo контексту, учитывает уже грабящие/буксирующие приватиры. Если выгодно — уменьшает `ship.colonists` до 10, остаток в unload/transfer, ставит mission 9 (rob) и случайный локальный waypoint (+/-random 4..10). Если цель для tow — mission 7, target=tow, waypoint к базе `memo[38]`, `memo[30]=1`.
- **Общий выбор цели (strong):** при `memo[0][145]` или крупном hull (`hullspec[44]>1`) ищет лучший вражеский корабль (`builtin20`) с `race_relation==0`, `memo[49]==1`, `memo[30]==0`, максимальным `memo[33][hull]`; помечает target `memo[30]=1`, ставит mission 7, target ship, waypoint к базе `memo[38]`, себе `memo[30]=1`. Есть race 5/7 ветки с crew/transfer-colonists и fcode `SUR` на базе.
- Остальные подблоки (0x3103/0x35b9/0x4119) делают scoring по расстоянию (`distance_x10`), nearest ship/planet, relation, mission_group, fuel/warp (`0x2785`), оценке угроз/ценности (`0x2af4`) — **hypothesis по точной формуле**.

**Warship Missions (0x7b07, strong):** обрабатывает свои корабли с `memo[36]!=0`.
- Colonize-assist на вражескую планету: если `memo[0][7+race_id]>0` и `race_relation(planet.owner)==0`, считает нужные colonists по формуле `planet.colonists * memo[0][19+planetOwner] * (20 + planet.mines) / (memo[0][7+race_id]*20) * 110/100 + 1`; если хватает — `unplanet=target`, `unCol=need`.
- Повреждённый слабый warship (turn>5, mission 0 или невооружён, малый engine, `memo[33]<=10`, `memo[36]==0`) → `call 0x7949` (возврат/сброс).
- Mission 3: `torps/4 > 10` → fcode `md1`, иначе `mdq` (confirmed by AST).
- Privateer support (не race 5): если на позиции приватир owner==5 mission==10 rob и нет более сильного своего warship — ставит mission 11, `ship.fuel=1`, переливает топливо в planet.neu (точная арифметика по AST есть, бизнес-смысл **hypothesis**).
- Выбор боевой цели: ищет вражеский корабль (`race_relation==0`, не mission 10, не memo[30], не memo[49]==1) с максимальным `memo[33]` и свободную planet-target (`memo[39]==0`) в радиусе `sqrt(engine^2*10)` (+30 если `memo[0][148]` и engine>1). При успехе: mission 7, target=ship, waypoint на planet, `memo[30]` обоим.
- Иначе если enemy-ship есть: mission 8, target/enemy/waypoint на цель.
- Иначе не race 5: mission 2, enemy=6; race 5 очищает enemy.
- Слабый/неготовый (`memo[20]==0` и условия по hull/оружию) → `0x7949`.

**Default Mission Set (0xac9d, confirmed by AST):** только свои mission==0. Для `mission_group(hull)`: если `builtin24(ship.x,ship.y)` и `beams * weapon^2 * memo[0][98] >= 500` → mission 2 (kill); иначе race 3 → mission 9, иначе mission 10. Для не-mission_group → mission 2. Privateer race 5 с beams и (`memo[37]` или mission!=10) → mission 9. Lizard race 2 при `memo[0][74]`, beams, своя планета owner==2, `memo[17][planet]<4`: mission 9, `memo[17]++`, `taxC += memo[0][100]`; если species не 5 — `taxN += memo[0][100]`.

**Enemy Set (0xaea2, confirmed by AST):** для своих вооружённых (`beams+torps+bays>0`) и `memo[36]==0`, кроме mission 10. Если enemy==self race — очистить. Если есть `memo[20]` и owner этой планеты враг (`race_relation==0`) — enemy=owner. Иначе центр поиска = coords memo[20] или `ship.x+xWay, ship.y+yWay`. Если enemy пуст — ближайший корабль в радиусе 870 (`builtin20`) с `race_relation==0` становится enemy.

**Ship Movement (0x9f28, strong):** два прохода. Для своих warp>0: hyperjump hull 51/77/87, если расстояние от (0,0) до waypoint >=2000 и `memo[2][ship]==0` — `fuel=min(fuel+51,maxFuel)`, fcode `HYP`, warp 1. Обычный путь: цель `memo[31/32]`, оценка дистанции/fuel (`warp^2*10`, *2 для hull 44..46; +9 в гипер-условии), гравитационный бонус при `memo[0][148]` и warp>1 (+30). Ищет промежуточную планету для безопасного маршрута/заправки; может обойти препятствие (`builtin26`). `0xa194` ограничивает шаг до `warp^2*10 (+9)`. Добавляет случайный jitter waypoint +/-2 и пересчитывает. При turn<=5 может снижать warp выше engine если дальность позволяет. Дозаправляет по потребности (из planet.neu `memo[37]` когда маршрутный случай). Второй проход валидирует дальние маршруты и может перенастроить waypoint на дружественную планету/базу.

## 6. Оборона и огневая мощь

**Слои обороны (strong):**
1. **Threat mark:** `0xe9a5` ставит `memo[16][planet]=1`, если вражеский (`race_relation==0`) корабль в радиусе <=830 от планеты возле waypoint.
2. **Planetary firepower check:** оценивает угрозу/силу по расстояниям и relation (радиусы 3600/850/1650/3400), пишет MEMO (в т.ч. `memo[46]`).
3. **Starbase defense:** поднимает tech, строит fighters (100mc+1T) при враге рядом, строит защитные/фретовые hull'ы, выставляет `fcode` `ATT/NUK/mkt`/сохраняет `SUR` через `0xdc2f` (скан врага 2000).
4. **Warship missions/assignments:** intercept/tow/kill mission 7/8/2, enemy 6 по умолчанию, перераспределение по threat/nearest.
5. **Ship fuel/movement safety:** дозаправка в финале, проверка warp 0..9.

**Реакция на врага у базы/планеты:** сочетание relation==0 + расстояние + вооружённость. Для планеты — fcode и fighters; для флота — назначение enemy/mission и waypoint. Точный выбор "defend home vs attack" определяется scoring в assignments (**hypothesis**), но входы подтверждены.

## 7. Дипломатия/отношения в военной логике

**Механизм (confirmed/strong):** отношение читается через `builtin36(race_relation)`. В коде сравнивается с 0 (враг) и 1 (дружественный/нейтрально-допустимый). Используется везде: firepower, threat mark, assignments, missions, enemy set, fcode scan, colonize-assist, movement.

**Team/alliance (hypothesis/DECISION-LOGIC):** team/alliance flags `0x24/0x27`, `mission_group`/relation-фильтры и alliance messages упомянуты в DECISION-LOGIC; точные биты/протокол в военных фазах здесь не декомпилированы. В практическом смысле The Q ориентируется на relation bitmask, а не на отдельный "договор уровня миссии".

**Решение enemy/target (confirmed):** enemy не назначается на себя; приоритет — владелец планеты-цели если он враг, иначе ближайший вражеский корабль в 870. Для атакующих миссий цели фильтруются по `race_relation==0`.

**Ограничения:** оригинал host-side и может учитывать host alliances/отношения; в TRN/PHost-мосте дипломатия и часть боевых эффектов неполно наблюдаемы (см. probes).

## 8. Расовые военные ветки

| Раса/группа | Ветка | Эффект | Уверенность |
|---|---|---|---|
| 5 Privateer | Warship Assignments / Missions | Rob mission 9, tow mission 7, случайный waypoint для robbery, поддержка/взаимодействие с rob mission 10; enemy по умолчанию не фиксируется как 6 | strong |
| 2 Lizard | Default Mission + starbase/utility | Mission 9 на своей планете с `memo[17]<4`: +`memo[0][100]` к taxC и taxN (если species!=5); hull 24 build/utility ветка | confirmed/strong |
| 3 Birdmen | Default Mission | Для mission_group hull без firepower-порога ставит mission 9 (вместо 10) | confirmed (AST) |
| 4 Fascist | Starbase build | Строит hull 39 при наличии ammo-planets (species==5) и лимите | strong |
| 6 Cyborg | Economy + общая военная логика | Отдельный Cyborg Economy Check; явной уникальной боевой ветки в рассмотренных фазах не выделено | strong (отсутствие в срезе) |
| 7 Crystals | Starbase/utility/tax | Terraform/build hull 64, широкий temp диапазон для terraform (`0..99` при race7+memo[0][149]), особая tax ветка | strong |
| 9 Robots / 10 Rebels / 11 Colonies | Utility + starbase | Спец hull 100/101/72/82 с квотами по базе (`memo[2]`, quota 1/3/5 по условиям); race 9 хочет 82, race 10/11 — 101 (turn>=5) | strong |
| Hyperjump hulls 51/77/87 | Movement | HYP-прыжок: dist(0,0,waypoint)>=2000 и `memo[2]==0` → fuel+51 cap, `HYP`, warp 1 | confirmed (AST) |

**Per-race параметры (confirmed):** `var1..var11,13,14` задаются по race (таблица в ECONOMY-LOGIC). В военной логике используются пороги tech/движения/оценок (`var7/8/14/25/13`, `global_1cf` выбор var13). Точная семантика всех var в scoring — **hypothesis**.

## 9. Сильные и слабые стороны

### Сильные (intrinsic)
- **Централизованная согласованность:** один MEMO-план связывает экономику, кластеры, снабжение, цели и миссии.
- **Дисциплина боеготовности:** отдельные фазы arming/armament check перед назначением; учёт torp target, damage, supplies, fuel.
- **Расовая специализация:** Privateer robbery/tow, Lizard tax pressure, Crystals terraform, Robots/Rebels/Colonies спец-hull'ы.
- **Safety-pass:** default mission/enemy set, fuel check, warp validation, возврат слабых кораблей.
- **Экономика не отделена от войны:** базы строят fighters/ships/tech и одновременно кормят флот.

### Слабые / ограничения наблюдения
- **Host-side зависимость:** оригинал правит HOST напрямую; PHost TRN-мост не выражает всю колонизацию/владение/часть unload и боевых эффектов. Probes 19.12 показывают 1–3 планеты и малый флот, но это не вердикт оригинальному The Q.
- **Непрозрачный scoring:** большие assignment-блоки (0x3103/0x35b9/0x4119) сложны; часть весов/порогов остаётся hypothesis.
- **Глобальный план хрупок при частичном переносе:** если часть приказов не материализовалась, связность MEMO-плана рушится.
- **Ограниченная наблюдаемая боевая активность в арене:** в probes мало warships/целей, поэтому combat outcome подтверждён слабее экономической части.
- **Случайность:** random waypoint у Privateer robbery, jitter +/-2 в movement, случайный fcode ATT/NUK/mkt.
- **Жёсткие дефолты:** default enemy может стать 6 для не-Privateer при отсутствии лучшей цели; mission fallback в mission 2.

## 10. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизмы |
|---|---|---|
| I1. Сохранить империю | Оборона баз/планет, ремонт, дозаправка | threat `memo[16]` radius 830; firepower check 3600/850/1650/3400; base fighters 100mc+1T; `fcode` ATT/NUK/mkt/SUR; armament check damage*5 supplies; final fuel from planet.neu |
| I2. Иметь пригодный флот | Рейтинг hull, производство, tech | `memo[33]>5` warship; `memo[34/35]` ammo tables; base build 402/120/340/900; tech upgrade `current*100`; `0xf6f2` build order; race-specific hulls |
| I3. Подготовить к бою | Торпы, перераспределение, догрузка | target `(memo35+memo34)/2`; balance same tube; load via `0xff6a`; ready/not-ready `memo[30]` |
| I4. Выбрать военную задачу | Attack/intercept/tow/rob/colonize-assist | assignments select enemy by relation/rating; missions 7/8/2/9/10/11; enemy set radius 870; default mission by mission_group/firepower |
| I5. Доставить корабль | Waypoint, warp, fuel, обход | `0xa03f/0xa194`; `warp^2*10` шаг; gravity bonus; HYP 51/77/87; jitter +/-2; fuel from planet.neu |
| I6. Использовать расовые сильные стороны | Privateer/Lizard/Crystals/Robots etc. | race gates по `race_id` и hull id; спец quotas/missions/builds |
| I7. Не оставлять флот idle/сломано | Fallback missions/enemy, warp validation | mission 0 → 2/9/10; self-enemy clear; warp outside 0..9 warning; default enemy |

## 11. Ключевые константы/пороги/offset'ы (сводка)

| Элемент | Значение / смысл | Уверенность |
|---|---|---|
| Фазы (offsets) | Unassigned 0xd6ce; Arming 0x2126; Armament 0x245e; Assign 0x2b6c; Processing 0x5745; Orders 0x57a9; Starbase 0x5f93; Warship Missions 0x7b07; Utility 0x8b38; Movement 0x9f28; Default Mission 0xac9d; Enemy Set 0xaea2; Spare 0xb070; Cyborg 0xb2cd; Final Econ 0xb3c8; Final Fuel 0xb483; Firepower 0x175d | confirmed |
| Warship filter | `memo[33][hull] > 5`, `memo[30]==0`, `memo[36]==0`, own ship | strong |
| Torp target | `(memo[35][hull] + memo[34][hull]) / 2`; full `memo[35]` | strong |
| Armament not-ready | torps < half target at assigned base; or torps < full and supply point exists | strong |
| Damage supply | load supplies up to `damage*5` from planet (cargo/planet limited) | strong |
| Threat mark | enemy ship within 830 of planet near waypoint → `memo[16][planet]=1` | confirmed |
| Firepower radii | 3600 / 850 / 1650 / 3400 in Planetary Firepower Check | strong (numbers), hypothesis (semantics) |
| Fcode scan | enemy armed ship within 2000 → random `mkt/ATT/NUK` (25/50/75), keep `SUR` | strong |
| Enemy search | nearest enemy ship within 870 around target coords | confirmed (AST) |
| Movement hyperjump | hull 51/77/87, dist(0,0,waypoint)>=2000, `memo[2]==0` → fuel+51 cap, `HYP`, warp 1 | confirmed (AST) |
| Movement step | max step `warp^2*10` (+9 hyper/bonus case), jitter +/-2, gravity bonus +30 when `memo[0][148]` and warp>1 | strong |
| Build base | 402N/120T/340D/900mc+sup; tech 1/1/1/1 | confirmed |
| Tech cost | `current*100` mc per tech level | confirmed |
| Fighters build | 100mc + 1T per fighter when enemy nearby | strong |
| Ship limit | `ea41` builds base only if total ships < 400 | confirmed |
| Default mission firepower | `beams * weapon^2 * memo[0][98] >= 500` → mission 2 for mission_group hull | confirmed (AST) |
| Privateer | race 5: rob mission 9, tow mission 7, local random waypoint | strong |
| Lizard bonus | race 2: mission 9, `memo[17]++`, `taxC/taxN += memo[0][100]` under conditions | confirmed (AST) |
| Ammo-planet hull 39 | race 4, species 5 planets count/limits | strong |
| Special utility quota | race>=9 hull 100/101/72/82 quota 5/3/1 by memo[3]/species2/natives>=40000 | strong |
| Memo keys | `memo[12]` planet cluster, `memo[14]` ship cluster, `memo[16]` threat, `memo[20]` target planet, `memo[30]` ready/assigned, `memo[31/32]` coords, `memo[33]` hull rating, `memo[34/35]` ammo targets, `memo[36]` warship marker, `memo[37/38]` assigned planet/base, `memo[46]` firepower score, `memo[49]` moving enemy marker, `memo[50]` linkage | strong |

## 12. Ограничения анализа

- Полностью не декомпилированы scoring-helper'ы `0x2af4/0x2785/0x2810/0x3103/0x35b9/0x4119/0x7949/0xff6a/0x11a93/0x127fc/0x1290d` — их роль выводилась по вызовам/контексту.
- Семантика части MEMO-страниц и глобалов (`memo[0][...]`, `var12/13/19`) местами hypothesis.
- Наблюдения 19.12 — PHost+TRN мост, не нативный host-side запуск; выводы о «слабости» The Q в арене нельзя переносить на оригинал.
- Для сравнения с Romulus этот документ даёт логику/императивы The Q; прямое сопоставление с Romulus делать по отдельному comparison-документу.

## 13. Коды миссий/полей (как используются в рассмотренных фазах)

| Код/поле | Наблюдаемое использование | Уверенность |
|---|---|---|
| `ship.mission = 0` | idle; default mission потом ставит 2/9/10 | confirmed |
| `ship.mission = 2` | kill/боевой default; также fallback для не-race5 в Warship Missions | confirmed |
| `ship.mission = 3` | спец-режим; фаза ставит fcode `mdq`/`md1` по запасу торпед | strong/confirmed by AST |
| `ship.mission = 7` | tow/intercept: target ship + waypoint (к базе или к planet-target) | strong |
| `ship.mission = 8` | intercept enemy ship; target/enemy/waypoint на цель | strong |
| `ship.mission = 9` | rob/special: Privateer robbery; Birdmen default; Lizard ground-tax action | strong/confirmed |
| `ship.mission = 10` | special default (mission_group без firepower); Privateer rob target context | strong |
| `ship.mission = 11` | unload/colonize/assist (processing ship data) и Privateer-support fuel transfer branch | strong |
| `ship.enemy` | race id цели; очищается если указывает на self; race5 может очищать | confirmed |
| `ship.fcode` | `HYP` (hyperjump), `mdq/md1` (mission 3), `mkt/ATT/NUK/SUR` (планета/база), `alm/alt/ald` (minerals, economy) | confirmed/strong |
| `ship.warp=0` | не двигается; movement skip | confirmed |
| `memo[30]` | ready/assigned/blocked flag (1 = не готов или уже назначен) | strong |
| `memo[36]` | маркер warship/utility-обработки (assignments берут 0, missions берут !=0) | strong |
| `memo[49]` | отметка движущегося вражеского корабля (`x*10+y` или 2) | confirmed |

## 14. Наблюдаемые evidence-якоря

- **AST подтверждения (этот анализ):** `0x9f28` — hyperjump hull 51/77/87, `dist(0,0,xWay,yWay)>=2000`, `memo[2]==0` → `fuel=min(fuel+51,maxFuel)`, `fcode=HYP`, `warp=1`; `0x7b07` — mission 3 даёт `md1` при `torps/4>10`, иначе `mdq`; `0xac9d` — default mission формула `beams*weapon^2*memo[0][98]>=500`, Birdmen=9, иначе 10, Privateer=9, Lizard tax bonus; `0xaea2` — enemy set radius 870, self-enemy clear, `memo[20]` planet owner.
- **Runtime probes 19.12 (`19_dec_PROBES.md`):** The Q давал валидные TRN, но колонизация/рост империи не разворачивались (1–3 планеты, 4–13 кораблей, 0–4 warships). Это ограничение TRN-моста, не прямой вердикт host-side AI.
- **DECISION-LOGIC:** Planetary Firepower Check — самая тяжёлая фаза (`distance` 5478, `race_relation` 10333, memo read 6564), константы 3600/850/1650/3400; default mission 2 и primary enemy=6 подтверждены наблюдениями.
- **ECONOMY-LOGIC:** связка флот↔экономика (кластеры, база/tech/build/fuel/supplies) подтверждает, что военный флот планируется из того же MEMO-плана.

## 15. Что важно для сравнения с Romulus (логические оси)

1. **Централизация:** The Q — глобальный MEMO-планировщик; Romulus сравнивать по тому, где у него локальные/глобальные решения.
2. **Боеготовность:** у The Q явный pre-combat pipeline (arming → armament check → assignments → missions).
3. **Целеуказание:** relation+nearest+rating+memo flags; дефолт enemy 6/nearest in 870.
4. **Экономика флота:** постройка и снабжение ограничены реальным бюджетом/tech/компонентами.
5. **Расовая специализация:** сильна у The Q (Privateer/Lizard/Crystals/Robots).
6. **Исполнимость в PHost:** у The Q большой разрыв host-side vs TRN; сравнение с Romulus нужно делать с учётом канала исполнения.
