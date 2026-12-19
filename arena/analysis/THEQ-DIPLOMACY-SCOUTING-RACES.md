# The Q 1.52 — дипломатия, отношения, сообщения, разведка/идентификация и расовые профили

Дата: 2026-12-19. Цель: извлечь **логику** (не код) The Q по дипломатии/отношениям/сообщениям, «разведке»/идентификации/целеуказанию и расовым профилям для сравнения с Romulus. Код/архивы не менялись.

Источники (read-only): `THEQ-PHASES-DETAILED.md`, `THEQ-MILITARY-LOGIC.md`, `THEQ-MOVEMENT-LOGIC.md`, `THEQ-COLONIZATION-LOGIC.md`, `THEQ-ECONOMY-LOGIC.md`, `THEQ-BUILTINS.md`, `THEQ-DECISION-LOGIC.md` (старее, сверено), `19_dec_PROBES.md`, AST `QPLAYER.Q` через `qplayer.py --listing` (`/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q`), строки Q.DOC (`/home/max/DOS_F/BOTS/Q/Q/Q.DOC`). Romulus Pascal не читался.

Обозначения: **confirmed** — AST/док + независимая опора; **strong** — код/AST согласован, семантика части полей вероятна; **hypothesis** — логика читается, но эффект/смысл не подтверждён прогоном.

## 1. Картина целиком (императив)

**Императив (strong):** The Q — host-side планировщик с полной видимостью HOST-данных. Он не «разведывает» карту в смысле тумана войны, а нормализует/классифицирует объекты, вычисляет угрозы и цели по координатам/отношениям, рассылает дипломатические сообщения и поддерживает отношения через битовую маску GREY/HOST. Дипломатия и идентификация — сервисные фазы перед экономикой/боем.

Ограничение канала (confirmed, 19_dec_PROBES): нативный порт исполняет QPLAYER.Q и отдаёт валидные TRN, но оригинал правит HOST напрямую; в PHost-арене часть эффектов (колонизация/часть unload/host-side действия) теряется. Это не меняет логику решений, но меняет наблюдаемый результат.

## 2. Дипломатия и отношения

### 2.1 Модель отношений

| Элемент | Логика | Уверенность |
|---|---|---|
| Битовая маска | `race_relation(race)` = builtin 0x24 (helper 0x1008): если `race==0` или `race==current_race` → 1; иначе бит `([0x1b6 + current_race*2] >> ((race-1)&31)) & 1`. Положительное = своя/нейтрал(0)/бит установлен. | confirmed (THEQ-BUILTINS) |
| Запись отношения | `set_relation(race,flag)` = builtin 0x27 (0x319f): обновляет слово `DGROUP:0x1b6 + current_race*2` (маска по race bit), затем открывает `GREY.HST`, `seek(0x71e)`, пишет 22 байта из `DGROUP:0x1b8` (слова рас 1..11), закрывает. Вне 1..11 только снимает args. | confirmed (THEQ-BUILTINS) |
| Инициализация | Начальное значение читается из HOST/GREY (`GREY.HST` offset 0x71e, блок 22 байта). Q.DOC: союз настраивается QCONFIG/ally switch; команда/конфиг также пишет `global_1ce/global_1cf` (0x22/0x23). | strong (Q.DOC + builtins) |
| Всегда дружественен к себе | `race_relation(self)==1` по helper. | confirmed |
| Neutral race 0 | helper возвращает 1 для race==0. | confirmed |

**Смысл бита (важная оговорка):** THEQ-BUILTINS фиксирует, что «смысл бита (враг/союзник) из данных не следует однозначно»; битовая маска обновляется set_relation. По использованию в AST: проверки вида `race_relation==0` трактуются как «враждебный/не-дружественный» (например, firepower/targeting/enemy logic), а ненулевое — дружественный/допустимый. В отчёте ниже «relation==0» = не-друг/враг по коду, «relation!=0» = друг/свой/нейтрал по helper. **hypothesis на метку союзник/враг, confirmed на механику бита.**

### 2.2 Флаги команды/режима

| Флаг | Источник | Использование | Уверенность |
|---|---|---|---|
| `global_1ce` (0x22) | builtin 0x22 читает `[0x1ce]` | команда/режим; в Q.DOC ally/aggro/shareware через QCONFIG/AUXHOST1. Точное битовое значение не декодировано. | strong (builtin confirmed, семантика hypothesis) |
| `global_1cf` (0x23) | builtin 0x23 читает `[0x1cf]` | выбирает вариант `var13` в расовой таблице (две ветки на race). | confirmed (AST 0x84+) |
| `flag_dd` (0x20) | `[0xdd]` | используется как режимный флаг (не diplomacy-specific). | confirmed (builtin) |
| `var12` | не в инициализационном блоке 0x84..0x6cd | упоминается как tech target; источник отдельно. | hypothesis |

Q.DOC подтверждает switches: Aggressiveness (Default Aggressive; Non-Aggressive защищает дома), ShareWare (ограничение рас 1,2,10,11), Ally Switch (5 team slots, трактует членов команды как allies через Host 3.22.007+ ally features). **confirmed as product behavior by Q.DOC**; точная привязка к `0x1ce/0x1cf` — hypothesis.

### 2.3 Alliance Status Check (AST 0x866..0xd4a)

Фаза печатает `Q Alliance Status Check...` (0x879). Наблюдение 19_dec: в пробах/MH-001 не наблюдалась как активная (DECISION-LOGIC: «conditional, skipped when there is nothing to check»). **strong (код есть, запуск условный).**

Логика по AST (strong/hypothesis на имена полей memo):

1. **Гейт входа (0x866):** сложное условие с `race_id`/`race_relation`/`global_1cf` — фаза не всегда выполняется (условная).
2. **Чтение состояния:** `memo_read(17)` (0x898); цикл по 2 слотам (`var21` от 1, условие по builtin38). Для каждого слота читает запись из memo page 2: поля `[2][20],[2][19],[2][41],[2][40],[2][4]` — похоже на пару/запись альянса (участники + флаг/причина). **hypothesis на раскладку memo[2].**
3. **Проверка разрыва (0x936):** если есть партнёр `var22` и `race_relation(var23)` истинно, но `table_235(var23)==0` (второй признак не подтверждает союз) — рассматривается конфликт/разрыв.
4. **Классификация причины (0x956..0x9bd):** `var25=2` (разрыв/эскалация) если `var24` и фкод планеты партнёра `ATT` или `NUK`; либо если `memo[50][var22]` установлен; иначе `var25=1`.
5. **Разрыв (0x9bd):** при `var25==2` отправляет сообщение «In furthering attempts to maintain... considered X as allies... due to your recent hostile actions, we have been forced to break this alliance... The Q comes for you....» (builtin15/16/17 msg_begin/append/flush), затем `set_relation(var23,0)` (0xb14, builtin39=0x27), очищает `memo[17][var23]=0`.
6. **Пометка ожидания (0xb31):** при `var25!=2` и `memo[17][var23]==0` ставит `memo[17][var23]=1`.
7. **Напоминание о взаимности (0xb6a..0xd37):** цикл по расам 1..11; если `memo[17][race]` установлен — отправляет «consider X as allies... you have not reciprocated... insist that you reciprocate the alliance...» (без `set_relation` в этом блоке).

**Что подтверждено:** есть реальный код проверки/разрыва, используется `set_relation(race,0)`, пишет сообщение о разрыве и «comes for you». **Что не подтверждено:** точная семантика memo[2] slots/table_235/builtin38; запуск в реальной игре (не наблюдался).

### 2.4 Новые альянсы

Q.DOC: союз задаётся конфигом (Ally Switch / team slots) и через Host ally features; «THE Q will break an alliance that is abused by a human allied race». В AST нет явного цикла «предложить новый альянс»; есть только поддержка/разрыв существующего и приветствие уже дружественных (`relation!=0`) на первом запуске. **Вывод (strong):** The Q не инициирует новые альянсы сам; он обслуживает заданные отношения и может разорвать их при нарушении условий.

## 3. Сообщения

### 3.1 Механизм

| builtin | Роль | Уверенность |
|---|---|---|
| 0x0f msg_begin(race) | Начало сообщения, валидирует адрес/расу | confirmed |
| 0x10 msg_append | Перенос строк в буфер | confirmed |
| 0x11 msg_flush | Запись в `MESS.TMP`/`MESSPNT.TMP` | confirmed (A/B) |
| 0x21 race_name(race) | Имя расы в строку | confirmed |
| 0x0e (QT/strings) | Чтение случайной строки из QT-индекса сообщений | B (разобран, не проверялся пробой) |
| `QNAMES.TXT` | Источник имён кораблей (не дипломатия) | confirmed (Q.DOC + AST) |

Сообщения собираются как последовательность `msg_begin(race) + msg_append(text/strfrag/race_name) + msg_flush()`.

### 3.2 Когда и кому шлёт

| Момент/условие | Получатель | Содержание | Уверенность |
|---|---|---|---|
| Первый запуск хода инициализации (`turn_number != memo[1][1]+1`, 0xd4d) | Все расы `1..11`, кроме self, где `table_235(race)==0` (фильтр) | Если `race_relation==0`: «In the interests of maintaining the uniform space-time continuum... The Q has assumed control of <self>... The Q comes for you...». Если relation!=0: «Greetings Ally! Government control of <self> has been assumed by The Q Continuum... shall carry on cooperate efforts with <race>... Let us conquer together!» | confirmed (AST strings) |
| Alliance Status Check, разрыв | Конкретная раса-партнёр `var23` | «...considered <race> as allies... forced to break this alliance... The Q comes for you....» + `set_relation(var23,0)` | confirmed |
| Alliance Status Check, напоминание | Расы 1..11 с `memo[17][race]` | «...consider <race> as allies... you have not reciprocated... insist that you reciprocate the alliance...» | confirmed |

### 3.3 Входящие сообщения

Прямого парсинга входящих сообщений в просмотренных фазах не видно. `0x0e` в builtin-таблице — чтение строки из QT-индекса (служебное), не inbox. Решения опираются на HOST/GREY/объекты (`race_relation`, поля планет/кораблей, memo), а не на текст входящих сообщений. **Вывод (strong):** Q, вероятно, не читает/не парсит входящие дипломатические сообщения; он реагирует на состояние отношений/действия (fcode ATT/NUK, relation bits, memo flags).

## 4. Разведка, исследование, карта

### 4.1 Полная видимость (omniscience)

Q.DOC (confirmed): «THE Q makes many of its decisions based on sensed planetary contents and sensed enemy presence. This information is gathered by THE Q not unlike Dark Sense. This is also a racial ability.»

Технически (strong/confirmed by architecture): Q — host-side программа, читает HOST-данные (`HCONFIG, PDATA, BDATA, SHIP, MINES, XYPLAN`, GREY и др.) и имеет прямой доступ к объектам через VM-поля (`planet[...]`, `ship[...]`, `base[...]`, `mine[...]`). В нашем native runner он тоже работает на HOST-файлах game dir (полные HOST-данные) — то есть фактически всевидящ. В PHost/arena RST ограничивает игрока, но Q в этом порте не является обычным RST-only клиентом. **Для честной игры это важное отличие.**

### 4.2 Что значит «разведка» у The Q

| Механизм | Что делает | Это разведка? | Уверенность |
|---|---|---|---|
| `Q Starship Identification...` (0x10a0) | Нормализует/классифицирует корабли, обнуляет mission/enemy/warp-контекст для своих спец-кейсов, переназначает fcode/имена, ставит `memo[49]/memo[36]`. | Идентификация/классификация, не туман войны. | confirmed (phase exists), strong (детали) |
| `Q Planetary Firepower Check...` (0x175a) | Считает рейтинг планет/угроз по дистанциям, relation, базам, кораблям; пишет memo (`memo[46]`, др.). | Оценка угроз/целей по полной карте. | strong |
| `Q Starship Location Identification...` (0x1d55) | Для чужих кораблей находит ближайшую планету (`memo[37]`); для своих — ближайшую свою базу/дом (`memo[38]`, `memo[50]`). | Привязка к карте/логистике, не исследование неизвестного. | strong |
| `Starship Unloading...` / Utility/Warship assignments | Используют memo целей/локаций для разгрузки, миссий, колонизации. | Эксплуатация известной карты. | strong |

**Вывод:** отдельного «explore fog» контура нет. «Разведка» у Q — это вычисление индексов/угроз/ближайших объектов по уже видимым HOST-данным.

### 4.3 Starship Identification (0x10a0..)

Наблюдаемые действия AST (strong):
- Считывает memo pages 16,45,39,40,42,48,46,47.
- Для расы 7 (Crystals) спец-обход мин (блок 0x10c1): ищет свои мины с чётным/особым признаком, рядом находит корабль (`builtin20`) и ставит `memo[49][ship]=1` при `fuel==0`.
- Для враждебных/чужих кораблей (`race_relation(ship.owner)==0`) ставит/очищает `memo[49]` по признакам: чужой свойственный контекст, наличие/отсутствие cargo/fuel относительно hull cargo (`hullspec[50]`), сравнение координатного маркера (`memo[49] == x*10+y`), warp/state. Логика нормализует «идентифицированность/активность» цели.
- Для своих кораблей (0x14ae..): определяет utility/special hull set (8,3,24,39,41,64,72,82,101,100,42,104,105,14,18,15) → `memo[36]=1`; иначе считает warship counter по `memo[33][hull]`/порогу.
- Ставит временный/генерируемый fcode через `shortstr4`/random.
- Обнуляет enemy/mission/warp/target-related поля (`33,35,7,37` offsets в ship record — по listing) для своих кораблей.
- Переименование по `QNAMES.TXT`: для кораблей с дефолтным именем/условием берёт случайный adjective + race noun, иногда добавляет `The ...` (Q.DOC подтверждает формат).

**Смысл:** это housekeeping/классификация флота и целей перед планированием, не recon-приказы.

### 4.4 Location Identification и целеуказание

- **Location Identification (0x1d55):** `memo[37][ship] = nearest_planet(ship.x,ship.y,0,1)` для чужих кораблей; для своих подбирает ближайшую свою базу (`memo[38]`) и предпочтительную базу с `memo[3]==1` (`memo[50]`). Используется дальше для логистики/возврата/атак.
- **Planetary Firepower Check (0x175a):** базовый рейтинг планеты по колонистам/оборонным порогам (5/10/15/20/25/30/35 по числу colonists), +50 если у базы relation==0 (вражеская база), -10 если своя, 0 если дружественная relation==1, *1.25 при owner==2 (особый случай). Затем детальный проход по кораблям в радиусах 3600/850/1650/3400 с учётом relation/типов; результаты в memo (`memo[46]` и др.). **strong**.
- **Threat mark (0xe9a5, из военной/эконом логики):** вражеский корабль (`race_relation==0`) в radius <=830 от планеты возле waypoint → `memo[16][planet]=1`. **confirmed.**
- **Enemy set (0xaea2):** если enemy==self — очистить; если `memo[20]` указывает на вражескую планету — enemy=owner; иначе ближайший вражеский корабль в радиусе 870 от `ship.x+xWay, ship.y+yWay`. **confirmed.**

## 5. Расовые профили (var1..var14 и ветки)

### 5.1 Таблица var1..var14 (AST 0x84..0x6cd, confirmed)

`var13` выбирается по `global_1cf` (builtin35/0x23) — два режима. `var7` у Fed зависит от `memo[0][94] and memo[0][95]>=45`.

| Race | Имя (обычное) | var1 | var2 | var3 | var4 | var5 | var6 | var7 | var8 | var9 | var10 | var11 | var13 (1cf=1 / 0) | var14 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | Fed | 600 | 250 | 1000 | 4000 | 2000 | 3000 | 9/8* | 5 | 5 | 5 | 1 | 5 / 20 | 4 |
| 2 | Lizard | 600 | 250 | 1000 | 4000 | 3000 | 3000 | 10 | 5 | 6 | 5 | 1 | 22 / 23 | 4 |
| 3 | Birdmen | 600 | 250 | 1500 | 4000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 33 / 29 | 1 |
| 4 | Fascist | 600 | 250 | 1500 | 4000 | 3000 | 3000 | 10 | 5 | 5 | 5 | 1 | 33 / 35 | 6 |
| 5 | Privateer | 600 | 250 | 1400 | 3000 | 1500 | 2500 | 6 | 5 | 5 | 5 | 1 | 46 / 50 | 5 |
| 6 | Cyborg | 600 | 250 | 2500 | 4000 | 2000 | 3000 | 9 | 5 | 5 | 5 | 1 | 56 / 53 | 1 |
| 7 | Crystal | 600 | 250 | 1500 | 5000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 61 / 67 | 1 |
| 8 | Empire | 600 | 250 | 2000 | 5000 | 2500 | 3000 | 10 | 5 | 5 | 5 | 1 | 69 / 70 | 1 |
| 9 | Robot | 600 | 250 | 1500 | 4000 | 3000 | 3000 | 10 | 5 | 2 | 5 | 1 | 78 / 79 | 1 |
| 10 | Rebel | 600 | 250 | 1400 | 4000 | 3000 | 3000 | 10 | 5 | 5 | 5 | 1 | 92 / 94 | 1 |
| 11 | Colony | 600 | 250 | 1500 | 4000 | 4000 | 3000 | 10 | 5 | 5 | 5 | 1 | 92 / 99 | 1 |

`*` Fed: `var7=9` если `memo[0][94] and memo[0][95]>=45`, иначе 8. `var12` не виден в инициализации 0x84..0x6cd (**hypothesis: 0/отдельно вычисляется**).

### 5.2 Семантика параметров (ограниченная)

| Параметр | Наблюдаемая роль | Уверенность |
|---|---|---|
| var1,var2 | одинаковы у всех (600,250) — общие веса/пороги | hypothesis |
| var3..var6 | используются в оценке кораблей/угроз (условия с `*2`, сравнения) | strong (DECISION-LOGIC) |
| var7 | tech/боевой порог (starbase/военные ветки) | strong |
| var8 | tech/порог | strong |
| var9 | особый малый у Robot=2, Lizard=6 | hypothesis (роль точная не доказана) |
| var10,var11 | почти константы 5,1 | hypothesis |
| var12 | tech target в starbase контексте | hypothesis |
| var13 | режимный/race-specific селектор (зависит от global_1cf) | strong |
| var14 | tech target (`techH` при отсутствии контекста) | strong |

### 5.3 Расовые ветки (логика)

| Race | Особенности в логике | Уверенность |
|---|---|---|
| 1 Fed | `var7` зависит от memo[0][94/95]>=45; в starbase/build есть Fed-ветка (hull 7/8/3/24 при условиях). Crew bonus в боевой оценке (+20% при crew==1). | strong |
| 2 Lizard | `var9=6`, `var5=3000`. Lizard ground-attack tax bonus: при своём вооружённом корабле на своей планете `memo[17]<4` увеличивает `planet.taxC += memo[0][100]` и для non-amorphous `taxN += memo[0][100]`, mission=9 (default mission). В movement урон-штраф warp имеет `-50` для race 2. Hull 24 в utility/terraform-поиске. | strong |
| 3 Birdmen | `var3=1500`, `var13` 33/29. Спец-боевых/клаоакинг веток в просмотренном срезе не выделено отдельно, кроме общей военной логики. | hypothesis/limited |
| 4 Fascist | `var14=6` (выше techH target). Glory-device/hull 39 (Deth Specula) ветка: ammo planets (species==5) и лимиты; utility/mission для hull 39. | strong |
| 5 Privateer | Низкие var4/5/6/7 (3000/1500/2500/6). Сильная спец-экономика: robbery/mission 9/10, tow mission 7, случайный локальный waypoint ±4..10, выбор ценного чужого корабля. Race5 очищает enemy в warship missions. | strong (MILITARY) |
| 6 Cyborg | `var3=2500` (макс). `Cyborg Economy Check`: если natives <= `colonists*100/memo[0][82]` → `taxN=100`; иначе если `happyN>40` и в пороге → `taxN=happyN-40`. Саморемонт/assimilation в этом отчёте не распаковывался детально. | confirmed (economy) |
| 7 Crystal | `var4=5000`. Crystals tax/temp ветка: специальный расчёт `taxC` по temp (`<=70`/иначе) и `memo[0][149]`; desert-terraform hull 64 до temp 100 (особый режим при `memo[0][149]`). В Starship Identification спец-обработка своих мин/кораблей. | strong/confirmed |
| 8 Empire | `var3=2000`, `var4=5000`. SSD/hyperspace спец-признаки в данных возможны, но отдельная diplomacy/logic ветка в просмотренных срезах не выделена. | hypothesis |
| 9 Robot | `var9=2` (уникально низкий). Build/utility спец для race>=9: hull 100/101/72/82 квоты (5/3/1 по базе), постройка 82/101 при `turn>=5`. | strong |
| 10 Rebel | Параметры близки к Colony; Rebel-спец ветки в просмотренном срезе ограничены общей логикой. | hypothesis/limited |
| 11 Colony | `var5=4000` (макс). Race>=9 utility/build ветки применяются (hull 100/101/72/82). | strong |

### 5.4 Сообщения/отношения по расам

Расовой персонализации текста сообщений по расе получателя не видно: шаблоны общие, подставляется `race_name()`. Персонализация поведения — через race params/ветки (налоги, миссии, hull roles), а не через diplomacy text. **strong.**

## 6. Скаутинг/флот ролей (что считать «scout»)

| Признак | Наблюдение | Уверенность |
|---|---|---|
| Utility hull set | 8,3,24,39,41,64,72,82,101,100,42,104,105,14,18,15 помечаются `memo[36]=1` | strong (AST 0x14d1) |
| Warship criterion | `memo[33][hull] > 5` (и не utility/assigned) | strong |
| Hull 14/18/104/15 | сброс/возврат через `0x7949` | strong |
| Hull 3/8/64 | терраформеры по температурным окнам | strong |
| Hull 39/41 | special (amorphous/sensor-like role), fcode `pop/trg` | strong |
| Hull 42 | колонизатор/перевозчик колонистов | strong |
| Hull 105 | назначается к home planet | strong |
| Явный «scout mission» | Не выделен как отдельная миссия разведки; ближайшее — location identification + nearest target scans. | strong (absence in reviewed phases) |

## 7. Сильные и слабые стороны (фокус дипломатия/разведка/профили)

### Сильные
- **Детерминированная host-side видимость:** решения принимаются по полным HOST-данным (позиции, базы, грузы, owner, relation bits). 
- **Единая модель отношений:** один битовый механизм (`race_relation`/`set_relation`) используется в firepower, target, defense, colonize/assignment.
- **Автоматическая нормализация флота:** identification/location phases чистят поля и строят рабочие memo-индексы до планирования.
- **Реакция на abuse альянса:** при условиях разрыв + сообщение + `set_relation(race,0)`.
- **Расовая параметризация:** 11 профилей `var1..var14` + точечные ветки (Cyborg/Lizard/Crystal/Privateer/Robot-Colony/Fascist).

### Слабые / ограничения
- **Не fog-of-war разведка:** нет настоящего exploration loop; «Dark Sense» реализован как доступ к данным хоста.
- **Дипломатия примитивная:** нет переговоров/оценки входящих сообщений; только preset relation + break/reminder + стартовые объявления.
- **Зависимость от GREY/HOST/конфига:** отношения пишутся в `GREY.HST` (0x71e) и зависят от host-окружения.
- **Alliance Status Check условный:** в пробах не наблюдался; реальные условия активации до конца не подтверждены.
- **TRN-мост искажает эффект:** host-side намерения не равны PHost-наблюдаемому результату.
- **Семантика части memo/битов не названа:** table_235/memo[2] slots/точный смысл relation bit требуют дополнительной верификации.

## 8. Декомпозиция (императив → подзадачи → правила)

| Императив | Подзадачи | Правила/механизмы |
|---|---|---|
| Поддержать дипломатический режим | Загрузить relation bits; учитывать team/aggro config | `race_relation` читает `DGROUP:0x1b6+race*2`; `set_relation` пишет бит и GREY.HST 0x71e; `global_1ce/1cf` из config/command |
| Объявить контроль/союз | Сообщить всем на первом запуске | при первом turn gate: всем races с `table_235==0` шлёт «comes for you» или «Greetings Ally» |
| Не терпеть abuse альянса | Проверить слоты альянса; разорвать при нарушении | Alliance Status Check: если relation есть, но table_235 конфликтует и есть триггер (ATT/NUK/memo flag) → break message + `set_relation(race,0)` |
| Добиться взаимности | Напомнить о неответном союзе | `memo[17][race]==1` → reminder message |
| Понять карту без тумана | Идентифицировать объекты и привязать к ближайшим точкам | Starship Identification + Location Identification (`nearest_planet`, nearest base, memo markers) |
| Выбрать цели/угрозы | Оценить firepower/дистанции/отношения | Planetary Firepower Check (radii 3600/850/1650/3400, 830 threat mark, 870 enemy search), `memo[16/46/49/37/38/50]` |
| Учесть расовую специализацию | Применить профиль расы | `var1..var14` из race table; race-specific economy/mission/build/utility ветки |

## 9. Таблица констант/offset'ов/формул

| Константа/offset | Значение/формула | Контекст | Уверенность |
|---|---|---|---|
| `race_relation` | builtin 0x24, helper 0x1008; self/0 → 1; иначе bit `([0x1b6+cur*2] >> ((race-1)&31)) & 1` | отношения | confirmed |
| `set_relation` | builtin 0x27, 0x319f; обновляет `0x1b6+cur*2`, пишет GREY.HST seek 0x71e, 22 bytes from 0x1b8 | отношения | confirmed |
| GREY relation block | offset `0x71e`, length `0x16` (22 bytes) | сохранение отношений | confirmed |
| `global_1ce/1cf` | `[0x1ce]` / `[0x1cf]` (builtin 0x22/0x23) | режим/команда/выбор var13 | confirmed (поля), hypothesis (семантика 1ce) |
| Ally/team config | QCONFIG ally switch, 5 teams, Host 3.22.007+ ally features | дипломатия | confirmed (Q.DOC) |
| Aggressive switch | Aggressive default; Non-Aggressive prioritises home defense | стратегия | confirmed (Q.DOC) |
| Shareware | races 1,2,10,11 only | доступность рас | confirmed (Q.DOC) |
| Alliance Status Check | AST 0x866..0xd4a, message strings 0x87c+ | проверка/разрыв/напоминание | strong |
| Turn init messages | AST 0xd4d..0xfec | «The Q comes for you» / «Greetings Ally» | confirmed |
| Break alliance trigger | ATT/NUK fcode или `memo[50]` flag в alliance slot context | разрыв | strong/hypothesis (memo semantics) |
| `memo[17][race]` | 0/1 флаг ожидания/уведомления по альянсу | diplomacy state | strong |
| `memo[2][...]` slots | хранит alliance record (`[20],[19],[41],[40],[4]` в коде) | diplomacy state | hypothesis |
| `memo[16][planet]` | threat mark = 1 | угроза | confirmed |
| Threat radius | distance <= 830 от планеты до вражеского ship/waypoint context | firepower/targeting | confirmed |
| Enemy search | ближайший враг в радиусе 870 от `ship.x+xWay, ship.y+yWay` | enemy set | confirmed |
| Firepower radii | 3600/850/1650/3400 | Planetary Firepower Check | strong (DECISION/MILITARY) |
| Planet rating | +5..+35 по colonists thresholds 10/30/90/110/150/210; +50 enemy base; own -10; friendly 0; owner==2 *1.25 | firepower | strong (AST) |
| Location ID | чужой: `memo[37]=nearest_planet`; свой: `memo[38]=nearest own base`, `memo[50]=preferred base (memo[3]==1)` | логистика/цели | strong |
| Utility hulls | 3,8,14,15,18,24,39,41,42,64,72,82,100,101,104,105 | роль/assignment | strong |
| QNAMES | `QNAMES.TXT` sections `[Adjectives]`, `[RaceX]`, random adjective+noun, optional `The` | имена кораблей | confirmed (Q.DOC+AST) |
| Race params | var1..var14 table at 0x84..0x6cd; var13 by `global_1cf`; Fed var7 by memo[0][94/95] | расовые профили | confirmed |

## 10. Ограничения анализа

- Не декодированы полностью `memo[2]` alliance record layout, builtin38, и точная семантика `table_235` в alliance gate.
- Точная битовая семантика `global_1ce/1cf` не восстановлена из бинаря; связь с QCONFIG switches — по Q.DOC/поведению.
- Не доказано динамически, что Alliance Status Check активируется в современном PHost/runner окружении (в MH-001 probe не наблюдался).
- «Dark Sense» подтверждён Q.DOC как способность, но технически реализован доступом к HOST-данным; это не клиентская разведка.
- Части больших фаз (Firepower/Identification) разобраны по AST-срезам и существующим отчётам, не полным пошаговым аудитом каждой ветки.
