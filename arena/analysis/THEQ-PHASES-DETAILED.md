# THE Q 1.52 — подробное описание фаз скрипта QPLAYER.Q

Дата: 2026-12-19. Источник: статический разбор AST `QPLAYER.Q` через `bots/tournament/theq_native/qplayer.py` (6671 инструкция, 82 функции, entry `0x21`) + документация `DOS-RE-THEQ.md`, `THEQ-DECISION-LOGIC.md`, `THEQ-BUILTINS.md`, `THEQ-VM-GRAMMAR.md`, runtime-следы 19.12 (`arena/matches/19_dec_001_50t_theq6_mp5_std`, probes). Временные артефакты анализа: `/tmp/opencode/theq_phases/`.

Обозначения уверенности: **confirmed** — подтверждено кодом + runtime/двумя наблюдениями; **strong** — код + согласованный runtime-паттерн; **hypothesis** — логика читается из кода, но семантика части полей/порогов не подтверждена отдельным прогоном.

## 0. Обзор порядка выполнения и зависимостей

### Цепочка фаз (порядок сообщений/кода в `QPLAYER.Q`)

`Assigning Unassigned Ships` (0xd6ce, поздний блок в файле, но исполняется в цепочке инициализации) → `Q initializing databases...` (0xd308) → ... → `Warship Arming` (0x2126) → `Warship Armament Check` (0x245e) → `Warship Assignments` (0x2b6c, длинный блок с подсообщениями `.~`) → `processing ship data` (0x5745) → `assigning ship orders` (0x57a9) → `Performing starbase functions` (0x5f93) → `Warship Missions` (0x7b07) → `Utility Ship Assignments` (0x8b38) → `Ship Movement` (0x9f28) → `Ships Default Mission Set` (0xac9d) → `Ships Enemy Set` (0xaea2) → `Spare Resources Utilized` (0xb070) → `Cyborg Economy Check` (0xb2cd, условная) → `Final Economy Check` (0xb3c8) → `Ship Final Fuel Check` (0xb483) → EOF.

Примечание по порядку: в байтовом расположении `Assigning Unassigned Ships` находится после `Ship Final Fuel Check` (offset 0xd6ce > 0xb483), но в логической цепочке он вызывается как часть инициализации/назначений (в DOS-RE зафиксирован как фаза 25 после `Q initializing databases...`). Сообщение в коде может печататься до/после фактического эффекта; для атрибуции использованы AST + runtime traces.

### Зависимости данных (что производит → что потребляет)

| Ранний блок | Что пишет (memo/поля) | Кто потребляет позже |
|---|---|---|
| `initializing databases` / `Assigning Unassigned Ships` | `memo[14][ship]` (назначение корабля планете/кластеру), `memo[19][...]` счётчики | `processing ship data`, `assigning ship orders`, `Spare Resources`, `Ship Final Fuel` |
| `Warship Arming` | `memo[2][ship]` целевой запас торпед, фактический `ship.torps`, `memo[30/31/32]` флаги вооружения/целей | `Warship Armament Check`, `Warship Assignments`, `Warship Missions`, `Ship Movement` |
| `Warship Armament Check` | `memo[30]` готовность, `memo[31/32]` координаты цели снабжения | `Warship Assignments` (пропускает уже готовые/назначенные) |
| `Warship Assignments` | цели/миссии/флаги warship'ов (`memo[30/36/45]`, поля ship mission/tow/target/waypoint memo) | `Warship Missions`, `Ship Movement`, `Default Mission/Enemy` |
| `processing ship data` | очищает/готовит `memo[11]`, выгружает колонистов/ресурсы с freighter'ов на планету (mission 11, uncolonize/unload) | `assigning ship orders`, `Ship Movement` |
| `assigning ship orders` | `memo[2][planet]` активность, перераспределение `memo[6]` потребности, назначение freighter'ов на планеты (mission/target через helper'ы) | `Utility Ship Assignments`, `Ship Movement`, `Spare Resources` |
| `Performing starbase functions` | техи базы (`base.techE/H/W/T`), stores, постройка (`base.build hull`), налоги/экономика планеты, сбор/выгрузка у базы | `Final Economy Check`, `Ship Final Fuel Check`, поздние миссии |
| `Utility Ship Assignments` | waypoint'ы (`memo[31/32]`), `memo[30]`, `memo[2]` для utility/колонизаторов/terraform/special | `Ship Movement`, `Default Mission Set` |
| `Ship Movement` | `ship.xWay/yWay` (фактический сдвиг), `ship.warp`, `ship.fuel`, `ship.fcode` (`HYP`) | HOST движение; `Default Mission/Enemy`, `Final Fuel` |
| `Default Mission Set` / `Enemy Set` | `ship.mission`, `ship.enemy`, `ship.fcode` (`mdq/md1`), локальные налоги (Lizard) | итоговые приказы HOST |
| `Spare Resources Utilized` | догрузка кораблей mineral/fuel с планеты | `Final Fuel Check` |
| `Cyborg Economy Check` | `planet.taxN` (только Cyborg) | `Final Economy Check` (может понизить дальше) |
| `Final Economy Check` | снижает `planet.taxN` до устойчивого уровня | итоговое состояние планеты |
| `Final Fuel Check` | дозаправка с планеты, проверка warp 0..9, `memo[1][1]=turn` | конец хода |

### Что выполняется условно/заполняет пробелы

- **Условные по расе:** блоки параметров `var1..var11` (race_id), Cyborg Economy (`race_id==6`), Privateer/Lizard/Crystals/Fed и др. ветки в starbase/mission/utility/movement.
- **Условные по состоянию:** `Alliance Status Check` и `planning minerals` в наблюдаемом ходе могли не исполняться (DOS-RE). Многие ветки требуют `memo[...] != 0`, наличия базы, relation-bit, достаточных денег/ресурсов.
- **Заполняют пробелы в конце:** `Ships Default Mission Set` ставит mission=2/9/10 только если mission==0; `Ships Enemy Set` ставит enemy только если есть оружие и enemy не задан; `Spare Resources Utilized` тратит остатки; `Final Fuel Check` только дозаправляет и валидирует warp.

## 1. Карта полей/глобалов (используемая в описании)

| Объект | Поле (byte offset) | Смысл (по формату/коду) |
|---|---:|---|
| Ship | 2 | owner (`pNum`) |
| Ship | 4 | friendly code (3 байта) |
| Ship | 7/9/11 | warp / xWay / yWay |
| Ship | 13/15 | x / y |
| Ship | 17/19/21 | engine / hull / weapon |
| Ship | 23/25/27/29/31 | beam banks / bays / tube / torp ammo / torp banks |
| Ship | 33/35/37/39/41/43 | mission / enemy / tow / damage / crew / colonists |
| Ship | 65/67/69/71/73 | neu/tri/dur/mol/supplies на борту |
| Ship | 75/77/79/81/83/85/87 | unload N/T/D/M/Col/Sup + unplanet |
| Ship | 89/91/93/95/97/99/101 | transfer N/T/D/M/Col/Sup + transtarget |
| Ship | 103/105 | iTarget / cash |
| Planet | 0/4 | owner / fcode |
| Planet | 7/9/11 | mines / factories / defense posts |
| Planet | 13/17/21/25/29/33/37 | neu/tri/dur/mol/colonists/supplies/money |
| Planet | 65/67/69/71/73 | taxC/taxN/happyC/happyN/SPI |
| Planet | 75/79/81/83 | native pop / species / temp/climate / starbase flag |
| Base | 2/4/6 | owner / defense / damage |
| Base | 8/10/12/14 | techE/techH/techW/techT |
| Base | 16.. | storeE/H/W/T/torps/fighters/строительные слоты (частично по коду) |
| Base | 134/136/138/140/142 | fighters / build-related slot / build action/type / build hull order (по использованию в коде) |

Глобалы/builtins: `builtin1=race_id`, `builtin2=turn_number`, `builtin3/4=obj_x/y`, `builtin5=rec40` (таблица), `builtin6=min` (в коде используется как min/clamp), `builtin7=max`, `builtin8=abs32`, `builtin9=random_range`, `builtin10=sqrt`, `builtin12=int_to_str`, `builtin18=distance_x10`, `builtin19/20=nearest planet/ship` (по THEQ-BUILTINS), `builtin24=?` (используется в movement/mission), `builtin27=mission_group`, `builtin28=memo_clear/read page`, `builtin33/16/17/15` — строка/сообщение, `builtin35=global_1cf`, `builtin36=race_relation`, `builtin37=?`.

---

## 2. Assigning Unassigned Ships

**Смещение/вход:** сообщение `Q Assigning Unassigned Ships...` @ `0xd6ce` (функция/блок рядом с `0xd6cc`). В файле стоит поздно (после Final Fuel), но логически относится к инициализации (`DOS-RE`: после `Q initializing databases...`). **Confidence: strong** (позиция в коде подтверждена, точный момент вызова — по DOS-RE/trace).

**Условия входа:** явного race-check в шапке нет; блок работает по циклу `var_next_ship` (все слоты кораблей 1..500).

**Пошагово (код 0xd6f2..0xd803):**
1. Цикл по всем кораблям (`frame_push_d`, `var_next_ship var65535`, пока `var65535 <= 500`).
2. Фильтр: `ship.owner == race_id` **и** `memo[14][ship] == 0` (корабль свой и ещё не назначен).
3. Если на корабле уже есть груз/боезапас для выгрузки/учёта: `ship.beam_banks + ship.torp_banks + ship.bays > 0` (поля 23,31,25) — трактуется как «вооружённый/боевой/имеющий значимый грузовой/боевой отсек» (hypothesis по комбинации полей), тогда:
   - если `memo[50][ship] != 0` (есть связанная планета/цель), то `memo[14][ship] = memo[12][ memo[50][ship] ]` (наследует назначение от связанной планеты).
4. Иначе (нет beam/torp banks/bays): ищет ближайшую планету через `builtin19` (nearest-planet-поиск, аргументы `ship.x, ship.y, 30000, n`) начиная с n=1, увеличивая n.
   - Для найденной планеты: если `memo[12][planet] != 0`, присваивает `memo[14][ship] = memo[12][planet]` и выходит из поиска.
   - Если у планеты нет назначения, пробует следующую ближайшую.
5. Возвращает 0.

**Что читает:** ship owner/x/y (2,13,15), ship beam_banks/torp_banks/bays (23,31,25), `memo[50][ship]`, `memo[12][planet]`, `builtin1 race_id`, `builtin19 nearest`.
**Что пишет:** `memo[14][ship]`.
**Стратегическая роль:** привязать «свободные» свои корабли к существующему кластеру/планете назначения, чтобы downstream-фазы (`processing ship data`, `assigning ship orders`, `Spare Resources`) знали, какой планете/группе обслуживает корабль. **Confirmed by code structure**, семантика memo[12]/memo[14] — **strong hypothesis**.

**Пример (документированный):** в прогоне 19.12 The Q обрабатывал корабли/планеты без ручных назначений; фаза логирует `Q Assigning Unassigned Ships...` в логе `turn_001/theq_A.log` (источник: DOS-RE-THEQ execution trace).

## 3. Warship Arming

**Смещение/вход:** `Q Warship Arming...` @ `0x2126`, конец блока перед `0x245e`.
**Условия входа:** нет race-check; цикл по базам (`var_next_base`, до 500).

**Пошагово (0x2126..0x245b):**
1. Для каждой базы `var22`: пропускает, если `planet[var22].owner != race_id`.
2. Берёт координаты базы `x=builtin3(baseId)`, `y=builtin4(baseId)`.
3. Читает memo-страницу `builtin28(2)` (инициализация/актуализация страницы). 
4. **Скан кораблей в позиции базы:** `builtin20` (nearest-ship по координатам, radius 0, n=1..) перебирает корабли в точке базы.
   - Для каждого своего корабля (`ship.owner==race_id`) с оружейным потенциалом (`ship.bays!=0 OR ship.torp_banks!=0`): вычисляет целевой боезапас в `memo[2][ship] = (memo[35][hull] + memo[34][hull]) / 2`.
   - `memo[34/35]` — таблицы по hull (инициализируются функцией `0xb6d4`: для hull 1/14/15/16/17/21/8/9 значения 0/0/0; hull 2=34/14; hull 10=42/18; hull 19=65/40; hull 20=80/40 и т.д.). **Strong** (таблица видна в коде).
5. **Балансировка торпед между своими кораблями:** цикл `var_next_ship var27` по всем кораблям. Если `memo[2][var27] > 0` и `memo[2][var27] - ship[var27].torps > 0` (не хватает торпед до цели), ищет донор `var28>var27` с `memo[2][var28]!=0`, тем же типом торпеды (`ship.tube`, поле 27, одинаковое значение) и `ship[var28].torps > 0`.
   - Передаёт `amount = min(memo[2][var27]-ship[var27].torps, ship[var28].torps, freeCargo(var27), freeCargo(var28)? по формуле через call 0xe16b)`; фактически код: `amount = min(memo[2][var27]-ship[var27].torps, ship[var28].torps, min_by_builtin6, freeCargo(var27 by call))` (**hypothesis по точному порядку min**).
   - `ship.donor.torps -= amount; ship.receiver.torps += amount`.
6. **Второй проход по кораблям в позиции базы:** для своих кораблей вызывает `call 0xff6a(ship, base, targetAmmo, reserveMoney, reserveSupplies?)` — функция загрузки торпед/минералов/денег с планеты/базы на корабль (видны проверки cargo, torp tech, planet minerals/money/supplies, `base.techT`, запись `ship.torps`, `ship.cash/neu/tri/dur/mol/sup`, fcode `mkt`). **Strong** (тело 0xff6a большое, но ключевые записи видны).
7. Вызывает `call 0x106f8()` — вспомогательная очистка/пересчёт (hypothesis).
8. **Финальная маркировка всех своих кораблей:** если свой корабль и `(beam_banks + torp_banks + bays) == 0` (невооружённый) → `memo[30][ship]=1` (пометить «не боевой/требует особого внимания»). Иначе обнуляет `memo[31/32/30][ship]=0`.

**Что читает:** planet owner, obj_x/y базы, ship owner/hull/tube/torps/bays/beam_banks/torp_banks, memo[34/35], builtin19/20.
**Что пишет:** memo[2], memo[30/31/32], ship.torps (через перераспределение и 0xff6a), возможно ship cargo/cash/fcode через 0xff6a.
**Стратегическая роль:** довести торпеды боевых кораблей до целевого уровня (по hull-таблице) за счёт перераспределения между своими кораблями и догрузки со starbase. **Confirmed** (поля torps/таблицы) + **strong** (роль 0xff6a).

**Пример:** в 19.12 run The Q массово менял friendly code/состояние кораблей на базе; артефакт `turn_001/after/theq_A.log` фиксирует фазу `Q Warship Arming...` (DOS-RE-THEQ).

## 4. Warship Armament Check

**Смещение/вход:** `Q Warship Armament Check...` @ `0x245e`, до `0x2b6c`.
**Условия входа:** нет race-check; два прохода по всем кораблям.

**Пошагово:**
1. **Проход 1 (0x247f..0x259e):** для каждого своего корабля (`owner==race_id`) где `memo[30][ship]` не установлен (кандидат warship):
   - Если есть назначенная база `memo[37][ship]` и `base[memo[37]].owner==race_id` и `memo[3][memo[37]]==1`, и текущие торпеды меньше половины целевого (`ship.torps < (memo[35][hull]+memo[34][hull])/2`) → `memo[30][ship]=1` (нужна дозарядка/не готов).
   - Иначе если торпеды меньше полного целевого (`ship.torps < memo[35][hull]`) и есть `memo[50][ship]` (планета/точка снабжения) → `memo[31/32][ship]=obj_x/y(memo[50])`, `memo[30][ship]=1` (направить к точке снабжения).
2. **Проход 2 (0x25a2..0x2736):** для своих кораблей с `memo[30]==0` (ещё «готовых»):
   - Если `ship.damage > 0` (поле 39): если есть `memo[38][ship]` и `base[memo[38]].buildShipId(136)==ship` — пропуск (корабль уже в ремонте/очереди базы).
   - Иначе если есть планета `var23=memo[37][ship]` и она своя: считает недостающие припасы `needSup = ship.damage*5 - ship.supplies`, ограничивает `min(needSup, freeCargo(ship), planet.supplies)` (через `call 0xe16b` и `builtin6`). Переносит supplies с планеты на корабль (`planet.eleS -= n; ship.supplies += n`).
   - Если после этого корабль всё ещё сильно повреждён/не обеспечен (`ship.supplies >= ship.damage*5`? нет — условие инвертировано: если хватает, пропуск; если не хватает и supplies < 5 или < damage*5/4, то ставит waypoint на `memo[38]` и `memo[30]=1`). **Strong по коду, точная формула порога — hypothesis**.
3. Дальше в файле следуют вспомогательные функции (0x273e, 0x2785 оценка топлива/дальности, 0x2810 предикат «годится для атаки/перехвата» и т.д.), используемые Warship Assignments.

**Что читает:** ship torps/damage/supplies/owner/hull, memo[30/31/32/37/38/50], base owner/field136, planet owner/supplies, hull memo[34/35].
**Что пишет:** memo[30/31/32], ship.supplies, planet.supplies.
**Стратегическая роль:** отфильтровать warship'ы, которые ещё не готовы (мало торпед/повреждены/без припасов), и либо отправить их к базе/точке снабжения, либо дозагрузить supplies с планеты. **Strong**.

**Пример:** типичный паттерн из 19.12 — боевые корабли не атакуют сразу, а сначала появляются фазы arming/armament check перед назначениями (DOS-RE table 7.1).

## 5. Warship Assignments

**Смещение/вход:** `Q Warship Assignments...~` @ `0x2b6c`, очень большой блок до `0x5745` (890 инструкций в диапазоне до следующего `Q ...`), содержит подсообщения `.~`.
**Условия входа:** цикл по всем кораблям; для каждого своего warship-кандидата проверяет `owner==race_id`, `memo[30]==0`, `memo[36]==0`, `memo[33][hull] > 5` (только «настоящие» боевые hull'ы по таблице memo[33]).

**Пошагово (верхний уровень, по коду):**
1. **Privateer special (race 5, 0x2bf9..0x2f0d):** если раса Privateer (`race_id==5`), у корабля есть beam banks и нет `memo[37]`:
   - Читает memo page 20 (`builtin28(20)`).
   - Сканирует ближайшие корабли (`builtin20`, radius 0). Считает сумму `var27 += ship[colonists]` (field 65) для чужих кораблей, где relation плохой (`race_relation==0`) и `call 0x2810` (не перехватывать/не цель по правилам) false; отмечает `var28=1` если найден.
   - Особая логика против расы 5: если рядом ship owner==5 и mission==9 (rob) — уменьшает оценку; если mission==7 (tow) — записывает `memo[20][ship]=ship`.
   - Если набрал ценность (`var27>0`): уменьшает собственных колонистов до 10 (`ship.col=10`), излишек в `unColonists` (field 75), `transColonists` очищает, mission=9 (rob), ставит случайный waypoint около текущей позиции (+/- random 4..10).
   - Иначе если есть цель для буксира/атаки (`var28`/условия race relation): может поставить mission=7 (tow), target=tow target, и т.д.
   - Если выбрано действие — ставит `memo[30]=1`, помечает координаты и `continue`.
2. **Общий выбор цели для warship (0x2f0d..):** если `memo[0][145]` или крупный hull (`hullspec[44]>1`) — ищет лучший вражеский корабль рядом (`builtin20`), предпочитая relation-enemy (`race_relation==0`), `memo[49]==1`, `memo[30]==0`, максимальный `memo[33][hull]` (боевой рейтинг hull). При нахождении: помечает цель `memo[30][target]=1`, ставит своему mission=7 (tow) / target=ship id, waypoint к `memo[38]` базы, `memo[30]=1`. Доп. ветки для race 5/7 с учётом crew/transfer colonists, fcode `SUR` на базе.
3. **Дальнейшие подблоки (0x3103, 0x35b9, 0x4119 ...):** вызывают крупные helper'ы для подбора целей/планет/маршрутов (по вызовам `call 0x3103/0x35b9/0x4119` и множеству `memo[31/32/45/46/47/48]` присваиваний). Код использует расстояния (`distance_x10`), nearest ship/planet (`builtin19/20`), relation checks, mission_group, hull rating `memo[33]`, fuel/warp формулы (`call 0x2785`), оценку угроз/ценности (`call 0x2af4`).
4. **Выход:** после обработки warship'ов блок переходит к следующей фазе.

**Что читает:** ship owner/hull/beams/torps/bays/mission/crew/colonists/x/y/engine/weapon, memo[0/2/20/30/33/36/37/38/45/46/47/48/49], relation, hullspec/engspec, nearest builtins.
**Что пишет:** ship mission/enemy/tow/target/xWay/yWay/fcode/colonists/unColonists/trans*, memo[20/30/31/32/36/45...].
**Стратегическая роль:** главный выбор боевых задач — кого атаковать/буксировать/грабить (Privateer), куда лететь, какие цели приоритетны. **Strong по структуре и ключевым веткам; точная семантика всех scoring-веток — hypothesis** (блок очень большой).

**Пример (наблюдение 19.12):** `Q Warship Missions/Assignments` сопровождаются изменениями mission/enemy у боевых кораблей; в probes/logic подтверждено назначение primary enemy и mission 2/attack-related поведения (THEQ-DECISION-LOGIC R4, DOS-RE 6.2/7.1).
## 6. processing ship data

**Смещение/вход:** `Q processing ship data...` @ `0x5745`, до `0x57a9`.
**Условия входа:** нет race-check; вызывает helper'ы.

**Пошагово (0x5745..0x57a1):**
1. `call 0x133b6()` — основной обработчик данных кораблей.
2. Цикл `var22 = 1..memo[1][2]` (по внутреннему списку/счётчику кластеров планет): `call 0xec28(var22)`.
3. `call 0xe9a5()` — постобработка.

**Что делает `0x133b6` (подтверждено кодом):**
- `builtin28(11)` — читает/инициализирует memo page 11.
- Для каждого своего корабля:
  - если это freighter/colonizer (`call 0xe1c4`: свой и hull 16 или 17) → `memo[11][ship]=0`.
  - Берёт `targetPlanet = memo[37][ship]`.
  - Если target есть и корабль — freighter (hull 16/17):
    - Если планета неколонизирована (`planet.owner==0`) **или** планета своя и на корабле есть колонисты (`ship.col>0`): 
      - если планета чужая/0: ставит `ship.unplanet = targetPlanet` (87), `ship.unCol = ship.col` (83), `ship.unSup = ship.supplies` (85) (подготовка выгрузки/колонизации);
      - если планета своя: добавляет колонистов и supplies на планету (`planet.colonists += ship.col`, `planet.supplies += ship.supplies`).
      - В обоих случаях: `memo[22][planet] += ship.col` (учёт ожидаемых колонистов), `ship.mission = 11` (colonize/lay mines? В контексте The Q/host mission 11 используется как unload/colonize-special; в коде здесь это выгрузка колонистов — **strong**), обнуляет `ship.col` и `ship.supplies`, ставит `memo[18][planet]=1`.
    - Иначе (планета чужая/вражеская по relation): формирует сложный расчёт потребности колонизации (сумма уже летящих колонистов от своих freighter'ов в точке, порог по `memo[0][19+planetOwner]`, `planet.colonists`, `memo[0][7+race_id]`, формула даёт `neededColonists`), при выполнении условий может выставить `ship.unplanet/ship.unCol` для захвата/колонизации и отправить дипломатическое/координационное сообщение (`builtin15/16/17/33` строки про "coordinated efforts..." / "take control" / "The Q"). Если не подходит — `ship.mission=0`.

**Что делает `0xec28(var22)` (подтверждено):** копирует ресурсы планеты `memo[1][150+var22]` в рабочие memo-слоты `memo[19][100/150/200/250 + var22]` (neu/tri/dur/money, cap 30000), затем вызывает `0x109b5` для накопления/нормализации.

**Что делает `0xe9a5` (подтверждено):** для каждого чужого корабля с relation-enemy (`ship.owner != race_id` и `race_relation(owner)==0`) берёт nearest planet к waypoint/позиции (`builtin19` по ship.xWay/ship.yWay) и если расстояние от корабля до этой планеты <= 830 (`distance_x10`), ставит `memo[16][planet]=1` (планета под угрозой).

**Что читает:** ship owner/hull/col/supplies/x/y/xWay/yWay/mission fields, memo[11/12/14/18/22/37], planet owner/colonists/supplies/minerals, relation, globals memo[0].
**Что пишет:** memo[11/16/18/19/22], ship.mission/unplanet/unCol/unSup/colonists/supplies, planet.colonists/supplies (в прямой выгрузке).
**Стратегическая роль:** превратить решения колонизации/перевозки в реальные unload/mission приказы; пометить планеты под угрозой; подготовить агрегаты ресурсов. **Strong**.

**Пример:** в 19.12 run фаза `processing ship data...` присутствует в логе; в DOS-RE-THEQ зафиксировано, что processing/assigning orders переводят решения в mission 11/unload target/cargo (THEQ-DECISION-LOGIC R5).

## 7. assigning ship orders

**Смещение/вход:** `Q assigning ship orders...~` @ `0x57a9`, до `0x5f93`.
**Условия входа:** основной цикл по `var22 = 1..memo[1][2]`.

**Пошагово (верхний уровень):**
1. `builtin28(2)` — читает memo page 2.
2. **Выбор планет для обслуживания/колонизации (0x5808..0x59e8):** обходит планеты `var26=1..500`.
   - Если `memo[12][planet]==var22` и `memo[22][planet] < memo[6][planet]` и `memo[2][planet]==0`:
     - если `call 0xebad(planet)` истина (планета «подходящая»: по коду `memo[41]`/`memo[46]` окна и relation) → `memo[2][planet]=1`, `var23++`.
     - если turn<=10 и планета не отмечена, и планета своя или neutral (`owner==race_id or 0`) → тоже отметить.
   - Если планета всё ещё не отмечена, но нужна: ищет соседние планеты в радиусе до 30000 (`builtin19`), где `memo[3]` в {1..3} и planet подходит (`ebad` или своя/neutral при ранней игре) — агрегирует `memo[6][neighbor] += memo[6][planet]` и помечает neighbor.
3. Читает memo pages 26-29 (`builtin28`).
4. Для каждой своей планеты добавляет ресурсы в агрегаты через `call 0xe432(planet, neu,tri,dur,money)` (суммирует в memo[26..29] с cap 30000).
5. **Основной подбор ship->planet (0x5a5d..0x5e53):** перебирает радиусы `var26` от 810 до 8000 шагом 810. Пока есть непокрытые потребности (`var24/var23`):
   - Ищет свой freighter (`call 0xe1c4`) с `memo[11]==0`, `memo[14]==var22`, не уже занятый (`12696` false = не готов/не загружен по критерию). Для кандидата ищет ближайшую планету (`builtin19`) в текущем радиусе.
   - Пропускает неподходящие планеты (ранняя игра + `ebad` false, или `memo[16]==99` / `call 0x11a93` и т.п.).
   - Если нашёл: если у корабля есть `memo[37]` — вызывает `call 0x1252e` (загрузка колонистов/ресурсов с планеты на ship, учитывает race 6 особый коэффициент). Затем `call 0x127fc(ship,planet,1)` и `call 0x12792(ship,planet)` (установка mission/target/waypoint).
   - Если `memo[22][planet] > memo[6][planet]` (перепоставка), уменьшает потребность, пытается перераспределить избыток на соседние планеты (в пределах 810/1620 в зависимости от turn) через `call 0xe3e2`.
6. **Финальный проход (0x5ea5..0x5f8b):** если остались задачи, пытается найти любой свободный свой freighter и назначить через `call 0x127b3` (проверка топлива/готовности/маршрута). Если `var24` ещё есть — `call 0x12aab`, `0x12e22` (доп. перераспределение/переназначение). Затем `call 0x1385d(var22)`.

**Что читает:** memo[1/2/3/6/11/12/14/16/19/22/26..29/37], planet owner/resources/coords, ship owner/hull/coords/mission/cargo, turn.
**Что пишет:** memo[2/6/11/14/19/22/26..29], ship mission/target/cargo (через helper'ы), planet resources (через helper'ы).
**Стратегическая роль:** сопоставить потребности планет/кластеров с доступными freighter'ами, назначить маршруты и загрузку. **Strong по структуре; точные критерии helper'ов 0x12aab/0x12e22/0x1385d/0x127b3/0x127fc — hypothesis/частично по именам вызовов**.

**Пример:** DOS-RE-THEQ фиксирует `assigning ship orders...~` с подблоком `.~`; THEQ-DECISION-LOGIC R5/R6 связывает этот этап с mission 11/unload target и utility dispatch.
## 8. Performing starbase functions

**Смещение/вход:** `Q Performing starbase functions...` @ `0x5f93`, до `0x7b07`.
**Условия входа:** глобальный проход по `var22 = 0..memo[1][2]-1` и затем по базам `var_next_base var23`.

**Пошагово (по коду):**

### 8.1 Предварительная подготовка планет/баз
1. Для индексов `var22>0` берёт `planetId = memo[1][150+var22]`.
   - Если базы нет (`base[planetId].owner == 0`) и ресурсов планеты достаточно (`money+supplies >= 900` и tri>=120 и neu>=402 и dur>=340) → `call 0xf356(planetId)` (строит starbase).
   - Иначе `call 0x116ff(planetId, race_id)`.
2. **`0xf356` (строительство базы, confirmed by code):** списывает с планеты `402 neu, 120 tri, 340 dur, 900 money`; вызывает `0x14b8d`; ставит `base.owner=race_id`, обнуляет defense/damage/stores/build slots/fighters/mission/shipyard fields; ставит techE/H/W/T=1; если native species 8/1/7/9 — даёт techE/H/W/T=10 соответственно.

### 8.2 Основной цикл по своим базам
Для каждой базы `base.owner==race_id` и `memo[12][base] == var22`:
1. Определяет флаги: `var24` (есть связанный контекст), `var25` tech-limit = 6 если `global_1cf` (builtin35) иначе 10.
2. `call 0x10e9b(base)` → если да, ставит `base.field140=6`, иначе 5. Затем `call 0x10f27(base)`.
3. **Оценка угрозы/потребности (если есть контекст var24):** ищет свои корабли с mission 2 (`memo[11]==2`) в радиусе <=830 от базы и с целью в точке базы — суммирует `hullspec.mass/6` в `var30`, считает `var31 = max(765 - memo[5][base] - planet.factories, 0)`.
4. **Подъём tech при контексте:** `base.techE = call 0xf63d(base, base.techE, var12, 0, 0)`, `base.techH = call 0xf63d(base, base.techH, 6, 0, 0)` (и ветка без контекста: `techH` до `var14`, `techE` до 5).
5. **`0xf63d` (апгрейд tech, confirmed):** если current>=target — вернуть; считает доступный бюджет `max(planet.money-var33,0)+max(planet.supplies-var34,0)`; пока target не достигнут и бюджет >= `cur*100` — списывает `cur*100` с planet.money, инкрементирует tech; вызывает `0x14b8d`.
6. **Race-specific posturing (race 9/10/11, turn>=5):** при условиях выбирает желаемый hull (например 82 для race 9, 101 для 10/11), считает сколько таких кораблей уже на базе, при нехватке может заказать постройку (`call 0xf6f2`).
7. **`0xf6f2` (заказ постройки на базе, confirmed):** проверяет нет текущего build (`base.142==0`), валидирует hull/engine/beam/torp tech и наличие компонентов/ресурсов (hull cost minerals, engine/beam/torp tech, money/minerals на планете), подбирает допустимый engine/beam/torp при ограничениях, списывает ресурсы и выставляет build order (в теле дальше — установка полей базы build). При ошибке race/build печатает `!!Error...`.
8. **Снабжение/логистика базы (0x6433..0x6c6e):** много веток:
   - считает корабли/условия вокруг базы (`builtin20` по координатам базы), обрабатывает special hull 105.
   - если нет build и условия угрозы/дефицита — может строить hull 105 (freighter?) через `0xf6f2`.
   - если есть враги/нужда в колонизаторах — строит hull 17 (LARGE DEEP SPACE FREIGHTER) или 16 (MEDIUM) при лимитах (`11f71`, сравнение с `memo[19][300/350+var22]`).
   - вызывает `0xeda7` (выбор подходящего hull для защиты/атаки по карте кластера), затем пытается построить выбранный hull при достаточных tech/ресурсах (`f63d` для techH/techT до требуемых hullspec).
   - может строить fighters на базе при угрозе: если рядом враги (`race_relation==0`) и есть ресурсы (`money>=100, tri>=1`), увеличивает `base.fighters(134)++`, списывает `100 money, 1 tri`.
9. **Экономика планеты (через 0xddd7/0xe54e/0xdc2f):**
   - `0xe54e` (налоги, confirmed): вычисляет желаемый tax по формуле с `sqrt(colonists)`, factories/mines/temp, race special (Crystals race 7 / memo[0][149]). Для обычных планет (`species != 5`) подбирает `taxC` (65) и `taxN` (67) так, чтобы happiness оставалась приемлемой (пороги 70/40 по happinessN/happinessC/temp band 16..85 или особый Crystals).
   - `0xdc2f` (fcode планеты, confirmed): ищет ближайший вражеский armed ship в радиусе 2000 (`builtin20`), при наличии ставит `fcode='mkt'/'ATT'/'NUK'` случайно (random 1..100, пороги 25/50/75) с учётом условий; иначе для безопасных планет тоже может ставить `ATT/NUK` при высоком random. Сохраняет `SUR` если уже был.
   - `0xddd7` (строительство surface, strong): по `memo[10][planet]`/species/temp выбирает сколько factories/mines строить, вызывает `0x14bd9/0x14cac/0x14d75` (строительные helper'ы), затем при угрозе/условиях вызывает `0xe54e` и `0xdc2f`.
10. **Tech catch-up для конфликтов (race 7/9 relations):** если turn>5 и есть конфликт (`11a93`), поднимает techW/techT/techH до порогов `var25/var8/var7` через `0xf63d`, с запасом ресурсов.
11. **Race-specific ship builds (крупные ветки):**
    - Race 1/2: при отсутствии базы-строителя и условиях строит hull 7/8/3/24 и т.д.
    - Race 4: строит hull 39 (Banshee/фрет) по количеству ammo-planet (`species==5`) и существующих кораблей hull 39.
    - Race 5/11: строит hull 42 (Meteor) если нет.
    - Race 7: строит hull 64 (Vindicator/terraformer) по числу пригодных планет.
12. **Дозарядка кораблей на базе:** для своих кораблей в координатах базы вызывает `0xff6a` для торпед (`memo[35][hull]`) и для обычного боезапаса (`memo[34][hull]`), затем `0x106f8()`. Для `var29` вызывает `0x11c04`. Если turn>5 — доподнимает techW/techT при боевой необходимости.
13. **Финал фазы:** `call 0x122c8(...)` (остаточная логистика), выход из циклов, затем `call 0xdb7a()`, `call 0xea41()`.

**Что делает `0xea41` (confirmed):** если общее число кораблей < 400, ищет свою планету без базы с ресурсами >=402/120/340/900 и строит базу `call 0xf356`.

**Что делает `0xdb7a` (strong):** для каждой своей планеты выставляет/корректирует build-related состояние; вызывает `0xe54e`/`0xdc2f`/`0xddd7` при условиях.

**Что читает:** bases/planets/ships/specs, memo[0/1/2/3/5/6/10/12/19/33..], relation, turn, race globals.
**Что пишет:** base tech/build/stores/fighters/owner, planet minerals/money/factories/mines/defense/taxes/fcode, ship cargo/torps/fcode, memo.
**Стратегическая роль:** экономическое и производственное ядро The Q: построить базы, поднять tech, выбрать постройки, выставить налоги/fcode, подготовить корабли на базе. **Strong/confirmed по ключевым helper'ам**.

**Пример:** DOS-RE-THEQ 4.3: за 1 ход наблюдалось `techH 6->9`, `techW 1->5`; planet #194: `FACTORIES 38->39`, `NATIVETAX 10->1`, `COLTAX 23`, `HAPPY 60->70`; builds/clans/fighters списаны. Это напрямую соответствует `0xf63d`/`0xe54e`/`0xddd7`/`0xf356`.
## 9. Warship Missions

**Смещение/вход:** `Q Warship Missions...` @ `0x7b07`, до `0x8b38`.
**Условия входа:** цикл по всем кораблям (`var_next_ship`), только свои и помеченные `memo[36][ship]`.

**Пошагово:**
1. Для своего warship (`owner==race_id`, `memo[36]!=0`) берёт `targetPlanet=memo[37][ship]`.
2. **Колонизаторский unload на вражескую/чужую планету (colonize-assist):** если target есть и `memo[0][7+race_id] > 0` и `race_relation(planet.owner)==0` (враг), считает требуемое число колонистов по формуле: `need = planet.colonists * memo[0][19+planetOwner] * (20 + planet.mines) / (memo[0][7+race_id]*20) * 110/100 + 1`. Если `ship.colonists >= need` → ставит `ship.unplanet = targetPlanet` (87), `ship.unCol = need` (83). **Strong**.
3. **Ремонт/возврат повреждённого слабого warship:** если `turn > 5` и (`ship.mission==0` или `(beams+torp_banks+bays)==0`) и `ship.engine < (5 или 8 в зависимости от global_1cf)` и `memo[33][hull] <= 10` и `memo[36]==0` → вызывает `call 0x7949(ship)`.
4. Если корабль невооружённый (`beams+torp_banks+bays == 0`) — пропустить дальнейшее.
5. **Mission 3 markers:** если mission==3 и `ship.torps/4 > 10` → `fcode='md1'`, иначе `fcode='mdq'`.
6. **Privateer robbery support (race !=5, target exists, relation to race 5 enemy):** если на позиции есть приватирский корабль (owner==5, mission==10 rob) и вокруг нет более сильного своего warship — ставит своему `mission=11`, переводит топливо/ресурс: `planet.neu += ship.fuel - 1; ship.fuel = 1` (код: `planet.eleN += ship.fuel+1-?` — в AST видно `planet.13.3 += ship.65.2 + 1 sub`, затем `ship.65.2=1`). **Hypothesis по точной семантике передачи топлива**.
7. **Поиск цели для атаки:** если mission==0 или корабль — большой carrier/особый по `memo[0][145]`/`hullspec[44]>1`:
   - ищет ближайший вражеский корабль (`race_relation==0`, не mission 10, не memo[30], не memo[49]==1) с максимальным боевым рейтингом `memo[33][hull]`.
   - ищет ближайшую неиспользованную планету-цель в радиусе действия (`sqrt(engine^2*10)` с поправкой `+30` при memo[0][148] и engine>1) где `memo[39][planet]==0`.
   - если нашёл цель-корабль и планету: `mission=7` (tow/intercept), `enemy/target ship = var27` (37), waypoint в координаты планеты, `memo[30]=1`, `memo[30][target]=1`.
8. Если цель не найдена, но есть enemy-ship: ставит mission=8 (intercept), target=enemy ship, enemy race, waypoint в позицию цели.
9. Иначе если не race 5: `mission=2` (kill), `enemy=6` (жёстко заданный primary enemy id). Для race 5 очищает enemy (`0`).
10. Для слабого неготового корабля (`memo[20][ship]==0` и недостаточно сил, условие по hull/оружию) вызывает `0x7949` (сброс/возврат к базе/разгрузка).

**Что читает:** ship mission/owner/coords/hull/engine/beams/torps/bays/colonists/fuel, planet owner/mines/colonists, memo[0/20/30/31/32/33/36/37/39/49], race_relation.
**Что пишет:** ship mission/enemy/tow/xWay/yWay/fcode/unplanet/unCol/fuel, planet.neu, memo[30].
**Стратегическая роль:** назначить боевые миссии (intercept/tow/kill/rob-support/colonize unload), выбрать цель. **Strong**.

**Пример:** THEQ-DECISION-LOGIC R4: warships без enemy получают `enemy:=6`; R3 позже добивает mission 2. Здесь видно прямую установку mission 7/8/2 и enemy 6.

## 10. Utility Ship Assignments

**Смещение/вход:** `Q Utility Ship Assignments...` @ `0x8b38`, до `0x9f28`.
**Условия входа:** race-specific prepass для `race_id >= 9`; затем цикл по всем кораблям, только `memo[36][ship]==0`.

**Пошагово:**

### 10.1 Prepass для race >= 9 (роботы/кристаллы и т.п.)
- Помечает `memo[30][ship]=1` для всех 500 слотов.
- Для каждой своей базы определяет квоту `var25`: если `memo[3][base]==1` и planet species==2 (Bovinoid?) и natives>=40000 → 5; если memo[3]==1 → 3; иначе 1.
- Считает свои корабли специальных hull'ов 100/101/72/82 в точке базы; лишним снимает `memo[30]=0`; если меньше квоты — `memo[2][base] = quota - count`.

### 10.2 Основной цикл utility-кораблей
1. **Terraformers/colonizers hull 3/8/64 (terraform group):**
   - Выбирает целевой диапазон temp по hull: hull 8 → 51..100, hull 3 → 0..49, hull 64 → 0..49 (обычно) или 0..99 для race 7 + memo[0][149].
   - Ищет ближайшую планету (`builtin19`) с `memo[40]==0` и `memo[5]>=200` и подходящей temp (`100-planet.temp` в диапазоне).
   - Если не найдено, ищет с более широким радиусом/условием.
   - Если найдено: waypoint на планету (`memo[31/32]=obj_x/y`, `memo[45]=0`), иначе `call 0x7949(ship)`.
2. **Races >=9, hull 100/101/72/82 (special utility):** если `memo[30]` установлен — ищет ближайшую базу с `memo[2][base]>0`, направляет туда, уменьшает `memo[2][base]`, очищает `memo[14]`.
3. **Race 2, hull 24 (terraformer/colonizer variant):** ищет планету с `memo[5]>=200`, temp 51..100, где меньше 3 своих кораблей race2; ставит waypoint и `memo[30]=1`.
4. **Hull 42 (colonist transport):**
   - Если есть `memo[50][ship]` и это тот же planet что `memo[37]`: грузит колонистов с планеты в ship (`amount=min(freeCargo, planet.colonists-memo[6][planet])`), `planet.colonists-=amount`, `ship.colonists+=amount`.
   - Иначе ставит waypoint на `memo[50]`.
5. **Hull 39/41 (bioscanner/colonize utility):**
   - Если на текущей планете (`memo[37]`) species==5 (amorphous) — ставит fcode `pop`, очищает waypoint.
   - Иначе ищет ближайшую планету species==5 (`memo[40]`) и летит туда (`fcode trg`).
   - Если не найдено — летит к `memo[50]`.
6. **Hull 14/18/104/15 (freighters/utility):** вызывает `0x7949(ship)` (сброс/разгрузка/возврат).
7. **Post-pass для hull 105 (special):** назначает незанятым hull 105 ближайшую домашнюю планету (`memo[1][150+cluster]`) без `memo[2]`; если уже занят — может переназначить на более близкий.
8. **Колонизация пустых планет:** для своих кораблей с colonists>0 и planet target (`memo[37]`) где planet owner 0, species !=5, `memo[2]==0` — `ship.col--`, `ship.unCol++` (setup unload), `ship.unplanet=planet`, `memo[2][planet]=1`.
9. **Догрузка боевых кораблей над своей планетой:** если свой armed ship (`memo[36]==0`, имеет оружие) над своей планетой с ресурсами — может взять torps/fuel с планеты (учитывая base/tech/minerals/supplies) при дефиците.

**Что читает:** ship hull/coords/owner/colonists/torps, planet owner/temp/species/colonists/resources, base coords, memo[1/2/3/5/6/14/30/31/32/36/37/40/45/50].
**Что пишет:** memo[2/14/30/31/32/45], ship xWay/yWay/fcode/colonists/unColonists/unplanet/torps/fuel (частично), planet colonists/minerals.
**Стратегическая роль:** раздать утилитарные hull'ы по работам: терраформинг, колонизация, bioscan, доставка к базам. **Strong**.

**Пример:** THEQ-DECISION-LOGIC R6: utility dispatch — warp/waypoint/col/unplanet для colony/utility ships; runtime 19.12 показывает массовые waypoint изменения у утилитарных кораблей.

## 11. Ship Movement

**Смещение/вход:** `Q Ship Movement...` @ `0x9f28`, до `0xac9d`.
**Условия входа:** два прохода по всем кораблям; работает только с `ship.owner==race_id` и `warp>0`.

**Пошагово:**

### 11.1 Первый проход (расчёт waypoint/warp)
1. Пропускает чужие и `warp==0`.
2. **Hyperjump/гравитационный спец-случай (hull 51/77/87):** если расстояние от (0,0) до waypoint (`distance_x10(0,0,xWay,yWay)`) >= 2000 и `memo[2][ship]==0`:
   - добавляет fuel: `ship.fuel = min(ship.fuel + 51, hullspec[40])`.
   - `fcode='HYP'`, `warp=1`, continue.
3. Для обычного корабля берёт цель `memo[31/32]` (x,y). Вычисляет текущий `dist` от (0,0) до текущего waypoint (`ship.xWay,yWay`) и fuel/fly range (`var28 = warp^2*10`, *2 для hull 44..46; +9 если уже в гипере/условие). `var25` — бонус гравитационного колодца? (по коду при memo[0][148] и warp>1 = 30). Вызывает `call 0xa03f` для нормализации.
4. Если ходов до цели `var29>1`: пытается найти промежуточную планету (`builtin19` по текущей позиции, радиус var26) для перехвата/заправки/безопасного пути.
   - Проверяет кандидаты планет: не target `memo[37]`, planet не чужая враждебная (owner 0 или relation 1 или боевой рейтинг выше порога), расстояние до цели приемлемое.
   - Если подходит — перенаправляет цель на эту планету (`memo[20][ship]=planet`, target coords = planet coords, пересчитывает xWay/yWay, вызывает `0xa03f`).
   - Иначе при `memo[37]` и `warp/engine` условиях пытается обойти препятствие через `builtin26` (геометрический helper: ищет планету в коридоре, строит обходной waypoint).
5. `call 0xa194` — корректирует waypoint по текущему warp (ограничивает длину шага до `warp^2*10`).
6. Добавляет случайный джиттер waypoint: `xWay += random(-2..2)`, `yWay += random(-2..2)`, снова `0xa194`.
7. **Оптимизация warp по топливу:** если turn<=5 и `warp > engine` и расстояние позволяет снизить warp без потери хода — снижает warp. Затем считает fuel cost: `fuel = round(dist/10) min warp^2` (по коду), `*2` в обычном случае; если `memo[2][ship]==0` (не гравитоник?) — `ship.fuel = min(ship.fuel+fuelCost, hullspec.maxFuel40)`. Иначе дозаправляет с собственной планеты `memo[37]` (ограничено planet.neu и свободным баком).
8. **`0xa03f`** (подготовка расстояний/шага, confirmed): считает distance от (0,0) до xWay/yWay, учитывает гравитационный бонус, нормализует при слишком большом векторе, возвращает `var29` (оценка ходов/дальности).
9. **`0xa194`** (ограничение по warp, confirmed): если расстояние до waypoint больше `warp^2*10 (+9)`, масштабирует xWay/yWay пропорционально.
10. **`0x9c66`** helper используется для деления/оценки шагов.

### 11.2 Второй проход (финальная валидация)
- Для своих кораблей с warp>0 (кроме HYP hull 51/77/87 с fcode HYP): если цель далеко (`var29>1`), ищет дружественную планету рядом для промежуточной посадки/маршрута; может перенастроить waypoint на базу/планету, учитывая `memo[31/32]`, `memo[37]`, расстояния и fuel.

**Что читает:** ship x/y/xWay/yWay/warp/engine/hull/fuel/fcode, memo[2/20/31/32/37], planet coords/owner/neu, hullspec, turn.
**Что пишет:** ship xWay/yWay/warp/fuel/fcode, memo[20].
**Стратегическая роль:** преобразовать целевые координаты в реальные waypoint'ы и warp с учётом дальности, топлива, гравитации, обхода/промежуточных планет. **Strong**.

**Пример:** DOS-RE-THEQ 6.2: `Q Ship Movement...` читает X/Y, `distance`, обновляет XY-таблицу и вызывает host subroutines; наблюдались реальные изменения warp/waypoint в shipdiff.

## 12. Ships Default Mission Set

**Смещение/вход:** `Q Ships Default Mission Set...` @ `0xac9d`, до `0xaea2`.
**Условия входа:** все корабли; только свои (`owner==race_id`) и только если `mission==0`.

**Пошагово:**
1. Если корабль имеет боевой спец-hull/признак `mission_group(hull)==true` (`builtin27`):
   - проверяет условие на позицию/оружие: если `builtin24(ship.x,ship.y)` и `(beams * weapon^2 * memo[0][98] >= 500)` (оценка огневой мощи) → `mission=2` (kill).
   - иначе: если race==3 (Birdmen) → `mission=9` (cloak-like/special), иначе `mission=10` (special).
2. Если не mission_group hull → `mission=2`.
3. **Privateer override:** если race==5 и есть beam banks и (`memo[37]` есть или mission уже 10?) — ставит `mission=9` (rob). (Точная комбинация: `race_id==5 and ship.beams and (memo[37][ship] or ship.mission != 10)` по AST.)
4. **Lizard (race 2) бонус:** если `memo[0][74]` и race==2 и у корабля есть beam banks — на своей/связанной планете owner==2 и `memo[17][planet] < 4`: ставит mission=9, инкрементирует `memo[17][planet]`, увеличивает `planet.taxC += memo[0][100]`; если planet species не 5 и не amorphous-special — также `planet.taxN += memo[0][100]`.

**Что читает:** ship mission/owner/hull/coords/beams/weapon, memo[0/17/37], builtin24/27.
**Что пишет:** ship.mission, memo[17], planet.taxC/taxN.
**Стратегическая роль:** заполнить пропуски mission по умолчанию, чтобы корабли не оставались idle. **Confirmed/strong**.

**Пример:** THEQ-DECISION-LOGIC R3: `mission==0 -> mission:=2`, подтверждено 6/10 кораблей за прогон.

## 13. Ships Enemy Set

**Смещение/вход:** `Q Ships Enemy Set...` @ `0xaea2`, до `0xb070`.
**Условия входа:** все корабли; только свои, вооружённые (`beams+torp_banks+bays > 0`), и `memo[36]==0`.

**Пошагово:**
1. Пропускает если mission==10.
2. Если текущий `ship.enemy == race_id` (ошибочно указывает на себя) → обнуляет enemy.
3. Если есть `memo[20][ship]` (запомненная планета/цель):
   - если owner этой планеты — враг (`race_relation==0`) → `ship.enemy = planet.owner`.
   - иначе берёт координаты этой планеты как центр поиска.
4. Если центра нет — использует `ship.x + ship.xWay`, `ship.y + ship.yWay`.
5. Если enemy всё ещё не задан: ищет ближайший корабль (`builtin20`) в радиусе 870 от центра.
   - первый корабль с `race_relation(owner)==0` (враг) → `ship.enemy = that.owner`.

**Что читает:** ship owner/mission/beams/torps/bays/enemy/x/y/xWay/yWay, memo[20/36], planet owner/coords, relation.
**Что пишет:** ship.enemy.
**Стратегическая роль:** гарантировать, что вооружённый корабль имеет цель-врага для боевых миссий. **Confirmed**.

**Пример:** THEQ-DECISION-LOGIC R4: primary enemy назначается (warships получили enemy:=6 в наблюдении).

## 14. Spare Resources Utilized

**Смещение/вход:** `Q Spare Resources Utilized...` @ `0xb070`, до `0xb2cd`.
**Условия входа:** все планеты.

**Пошагово:**
1. Для своей планеты (`owner==race_id`), `memo[3][planet]!=1`, `planet.factories>20`, и есть supplies или money (`supplies+money > 0`):
2. Находит в точке планеты свои корабли (`builtin20`, radius 0):
   - кандидат: свой, `memo[14][ship]` задан, `call 0xe1c4(ship)` true (freighter hull 16/17) или `call 0xebad(planet)==0` (по условию), `call 0x1290d(ship)` true (есть beam/может грузить), и `memo[12][planet] == memo[14][ship]` (тот же кластер).
3. Если `memo[23][memo[12][planet]] > 0` (нужны supplies): переносит supplies с планеты на корабль `amount=min(planet.supplies, freeCargo(ship))`.
4. Переносит fuel/money как MC (fuel budget): `amount = min(planet.supplies+planet.money, 10000-ship.cash)`; сначала списывает из planet.money, остаток из planet.supplies; добавляет в `ship.cash` (105). **Strong по полям; точная бизнес-семантика «money/supplies -> cash» — hypothesis**.

**Что читает:** planet owner/factories/supplies/money/coords, ship owner/cargo/cash/supplies, memo[3/12/14/23].
**Что пишет:** ship.supplies/cash, planet.supplies/money.
**Стратегическая роль:** не оставлять лишние ресурсы на богатых планетах, догрузить freighter'ы. **Strong**.

**Пример:** наблюдаемо в экономических фазах The Q (ресурсы/деньги двигаются в конце хода; конкретный cash-transfer виден по коду).

## 15. Cyborg Economy Check

**Смещение/вход:** `Q Cyborg Economy Check...` @ `0xb2cd`, до `0xb3c8`.
**Условия входа:** только если `race_id == 6` (Cyborg) — внешняя проверка в конце предыдущего блока (`if builtin1==6 then run`).

**Пошагово:**
1. Для каждой планеты owner==6, `memo[0][82]` truthy, planet имеет natives (`species!=0`) и species != 5 (не amorphous):
2. Считает порог `var23 = planet.colonists * 100 / memo[0][82]`.
3. Если natives <= var23 → ставит `planet.taxN = 100`.
4. Иначе если `(natives - var23) <= (planet.colonists + var23) * 100 / memo[0][82]` и `planet.happinessN > 40` → снижает `planet.taxN = planet.happinessN - 40`.

**Что читает:** planet owner/colonists/natives/species/happinessN, memo[0][82], race_id.
**Что пишет:** planet.taxN.
**Стратегическая роль:** Cyborg-специфичная настройка native tax: выжимать максимум, но отпустить при риске unhappiness. **Confirmed by code + race gate**.

**Пример:** в run race A (не Cyborg) фаза не исполняется; в DOS-RE перечислена как условная `Cyborg Economy Check...`.

## 16. Final Economy Check

**Смещение/вход:** `Q Final Economy Check...` @ `0xb3c8`, до `0xb483`.
**Условия входа:** все планеты; только свои (`owner==race_id`) с `planet.taxN > 0`.

**Пошагово:**
1. Считает налоговую базу: `base = planet.natives * planet.SPI / 5000` (из кода: `natives * SPI / 5000`).
2. Пока `taxN > 1` и `(planet.colonists < base * (taxN*2 - 1) / 5)` (т.е. налог слишком тяжёл для текущего населения/условий) — уменьшает `taxN` на 1.
3. Останавливается, когда налог стал устойчивым или достиг 1.

**Что читает:** planet owner/taxN/natives/SPI/colonists.
**Что пишет:** planet.taxN.
**Стратегическая роль:** финальная страховка экономики — не допустить обвала из-за завышенного native tax. **Confirmed**.

**Пример:** THEQ-DECISION-LOGIC R8: после `planning minerals` native tax понижается в финальной экономике (`taxN 10 -> 1..4`); DOS-RE 6.2: planet #194 `NATIVETAX 10->1`.

## 17. Ship Final Fuel Check

**Смещение/вход:** `Q Ship Final Fuel Check...` @ `0xb483`, до EOF/следующих данных (`0xb6ce` далее служебный код).
**Условия входа:** все корабли.

**Пошагово:**
1. `builtin28(49)` — читает memo page 49.
2. **Дозаправка своих кораблей:**
   - Для каждого корабля owner==race_id:
     - `needBase = 1`; если `memo[2][ship] != 0` (особый/плановый маршрут) → `needBase = min(26, hullspec.maxFuel40)`.
     - Если `ship.fuel < needBase`:
       - `need = needBase - ship.fuel`; берёт `planet = memo[37][ship]`.
       - Если planet своя и `planet.neu >= need` — `ship.fuel += need`, `planet.neu -= need`.
3. **Отметка движущихся чужих/контактных кораблей:**
   - Для кораблей, где `race_relation(owner)==0` (враг/не-друг по проверке):
     - если warp>0 и (xWay!=0 или yWay!=0) — `memo[49][ship] = ship.x*10 + ship.y` (кодирует позицию).
     - иначе `memo[49][ship]=2`.
4. `builtin28(50)` — читает memo page 50.
5. Для своих кораблей с `mission != 4` ставит `memo[50][ship]=1`.
6. **Проверка валидности warp:**
   - Для всех кораблей: если `warp < 0` или `warp > 9` — печатает предупреждение `!!! ATTENTION !!! -- Ship <id> has warp <warp>`.
7. Сохраняет номер хода: `memo[1][1] = turn_number`.
8. EOF.

**Что читает:** ship owner/fuel/warp/x/y/xWay/yWay/mission, memo[2/37/49/50], hullspec.maxFuel, planet owner/neu, turn.
**Что пишет:** ship.fuel, planet.neu, memo[49/50/1], stdout warning.
**Стратегическая роль:** последний safety-pass: дозаправить свои корабли перед HOST-движением, обновить служебные memo-метки, проверить некорректный warp. **Confirmed**.

**Пример:** в 19.12 логах фаза `Q Ship Final Fuel Check...` присутствует в конце хода; warning про warp вне 0..9 в нормальном run не наблюдался (индикатор аномалии).

## 18. Итог: подтверждённое / сильное / гипотезы

| Уровень | Что |
|---|---|
| Confirmed | Порядок фаз по сообщениям/offset'ам; race-gate Cyborg; формулы Final Economy (`taxN` снижать пока colonists < natives*SPI/5000*(2*taxN-1)/5); Final Fuel дозаправка из planet.neu и проверка warp 0..9; Default Mission ставит mission 2/9/10 при mission==0; Enemy Set ставит enemy по relation; Starbase tech upgrade через `0xf63d`; build base `0xf356` списывает 402/120/340/900. |
| Strong | Семантика arming/armament (torp target по memo[34/35], перераспределение, догрузка 0xff6a); processing ship data выгружает колонистов/supplies и ставит mission 11; utility dispatch по hull 3/8/64/39/41/42/100+/105; movement нормализация waypoint/warp/fuel (`0xa03f/0xa194`); starbase economy/tax/fcode через `0xddd7/0xe54e/0xdc2f`. |
| Hypothesis | Точные названия части memo-страниц (кроме явно читаемых паттернов); полная семантика scoring в Warship Assignments/assigning ship orders; бизнес-смысл cash-transfer в Spare Resources (money/supplies -> ship.cash); точный смысл некоторых helper'ов (`0x11a93`, `0x1290d`, `0x127fc`, `0x14bd9/14cac/14d75`). |

## 19. Источники/якоря

- AST/offset'ы: `python3 -m bots.tournament.theq_native.qplayer /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q --summary|--listing` (локальный запуск в анализе).
- Кодовые якоря: `0xd6ce`, `0x2126`, `0x245e`, `0x2b6c`, `0x5745`, `0x57a9`, `0x5f93`, `0x7b07`, `0x8b38`, `0x9f28`, `0xac9d`, `0xaea2`, `0xb070`, `0xb2cd`, `0xb3c8`, `0xb483`.
- Документы: `arena/analysis/DOS-RE-THEQ.md`, `arena/analysis/THEQ-DECISION-LOGIC.md`, `arena/analysis/THEQ-BUILTINS.md`, `arena/analysis/THEQ-VM-GRAMMAR.md`.
- Runtime evidence: `arena/matches/19_dec_001_50t_theq6_mp5_std` (`turn_001/theq_A.log`, diffs/metrics).
