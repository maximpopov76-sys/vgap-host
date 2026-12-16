# Постмортем начальных фаз: `s6004-t50-self-r1-11-std` (раса 1, ходы 1–20)

## Короткий вывод

Это не «недонастройка параметров». В коде нет контракта трёх фаз
«разведка → колонизация → логистика»; вместо него конкурируют несколько
эвристик, и каждая перекрывает правила пользователя:

1. `hull_roles`-профиль считает «лучшим разведчиком/колонизатором» тяжёлый
   грузовик или терраформер, а `_first_wave_build` разрешает профильным
   корпусам обходить лимиты `LIGHT_SCOUT_MASS` и дешёвости.
2. Alchemy imperative на ходу 1 поднимает Htech 1→10 и Etech 1→7, открывая
   Large Freighter и Quantum Drive 7, и забирает почти все стартовые
   кредиты; при этом он же блокирует императив терраформеров на единственной
   базе, а его fallback до хода 20 штампует Medium Freighter.
3. Двигательная политика: у логистики цель Etech 10 (двигатель 9), но
   экономика навсегда останавливается на Etech 7 (`engine_tech_floor=7` и
   ранний `return` в alchemy-ветке), а `choose_engine` откладывает только
   scout/colonizer, но не transport. В результате все транспортники
   получают двигатель 7/6 вместо 9.
4. Топливо и warp считаются по массе без загруженного топлива и без 20 %
   запаса; после загрузки `_travel_warp` понижает warp 7→6, корабль летит
   два хода вместо одного и приходит на цель с нулём топлива. Для
   немаленьких кораблей (не first-wave hull) нет `beam up fuel` по
   прибытии: `idle_tasks` паркует сухой корабль на mission 5.
5. Пустые транспортники у родной планеты попадают в `scout_roles` и
   получают пустые разведочные маршруты вместо груза колонистов/ресурсов.

## Факты матча

### Ходы 1–4: четыре Large Deep Space Freighter вместо дешёвых разведчиков

- `p02` (после хода 1): у базы `Etech=7`, `Htech=10`; на ход 1 ушло
  `plan_base` alchemy-ветки (`0x29→7`, `0x2A→10`). Кредиты родной
  планеты: `10120 → 3014`, фабрики `150 → 200`.
- Ходы 1–4: база строит `hull 17 LARGE DEEP SPACE FREIGHTER` с engine 7
  (4 штуки). В логах он идёт как `role=scout`, причина:
  `first wave: build LARGE DEEP SPACE FREIGHTER as a scout-colonizer`.
- Почему выбран hull 17: в профиле расы 1 `max(scout, colonizer)`:
  - hull 17 LARGE DEEP SPACE FREIGHTER — `0.83287`;
  - hull 3 BOHEMIAN — `0.82308`;
  - hull 16 MEDIUM DEEP SPACE FREIGHTER — `0.74603`;
  - hull 1 OUTRIDER — `0.70197`.
  `_first_wave_build` сортирует по этому preference и разрешает hull 17,
  потому что он есть в профильных `initial-recon`/`initial-expansion`,
  обходя лимит массы `LIGHT_SCOUT_MASS=100` (масса hull 17 = 130).
  Hull 15 SMALL DEEP SPACE FREIGHTER расе 1 вообще недоступен (нет в
  `truehull`), поэтому дешёвый scout — hull 1 OUTRIDER (50 mc, 1 engine,
  cargo 40, mass 75).
- Hull 17 требует 85 duranium; поверхность родной планеты:
  `D 281 → 201 → 121 → 41` на ходах 2–5. На ходу 5 hull 17 уже не
  оплачивается, и `_first_wave_build` берёт следующего профильного
  кандидата — hull 3 BOHEMIAN.

### Ходы 5–10: шесть терраформеров Bohemian вместо первой волны

- Ходы 5–10: база строит 6 × `hull 3 BOHEMIAN` с engine 7 как
  `first wave: build BOHEMIAN CLASS SURVEY SHIP as a scout-colonizer`.
- `_first_wave_hull` считает first-wave кораблём любой корпус с
  `mass <= 100 и cargo > 0`; Bohemian (mass 32, cargo 30) проходит, а
  hull 17 (mass 130) — нет. Поэтому после 4 Large Freighter
  `first_wave_need` всё ещё равен 6, и база добирает ещё 6 мелких
  кораблей. Итого первая волна — 10 кораблей вместо 4–6, и все не те.
- Bohemian по `HULLFUNC` — терраформер (только нагрев: `dir=heat`).
  Вместо терраформинга 6 Bohemian возят 30 колонистов и сбрасывают по
  одному на планеты (ходы 7–20). На ходу 20–21 один из них (#423) всё ещё
  летает «scout planet #146 / поддержка», а не терраформит.
- Холодный терраформер EROS CLASS RESEARCH VESSEL (hull 8, `dir=cool`)
  не построен ни разу. На ходу 21 у расы 1 семь планет выше 50°:
  #36 (93°), #81 (57°), #117 (55°), #160 (91°), #193 (85°), #211 (83°),
  #282 (76°) — их некому охлаждать.
- Причина: в `_choose_build` при `hub_imperative=True` (единственная база —
  alchemy-хаб) `terraformer_hull` принудительно `None`; fallback
  `choose_fallback_hull` при `profile` и `max_cargo=1000` выбирает по
  logistics-рейтингу hull 16 (единственный невооружённый грузовик <1000
  у расы 1). Alchemy-императив замораживает и терраформеры, и разведку.

### Ходы 11–20: конвейер Medium Freighter с engine 7/6

- Ходы 11–20: ещё 9 × hull 16 MEDIUM DEEP SPACE FREIGHTER (engine 7 на
  ходах 11–13, 16, 20; engine 6 на ходах 14–15, 17–19, когда engine 7 не
  оплачивается). Причина в логах:
  `alchemy imperative: Merlin is not payable yet; build MEDIUM DEEP SPACE
  FREIGHTER so the hub does not idle`.
- Merlin стоит 840 mc + 8 beams + 10 engines и требует Htech 10; при
  доходах ~200–600 mc он не оплачивается никогда. Каждый ход fallback
  строит Medium Freighter и тратит кредиты/ресурсы.
- `_fill_alchemy_hub` пишет в reason «engine is the cheapest legal drive»,
  но затем `_prefer_scout_engine` в `player.py` переписывает двигатель на
  engine 7/6 по `ROLE_ENGINE_TECH["transport"]=LOGISTICS_ENGINE_TECH=10`.
  Это contradicts itself и жжёт 170/53 mc на двигатель у случайного
  fallback-корпуса.
- Etech за все 20 ходов не поднялся выше 7: alchemy-ветка `plan_base`
  возвращается после `engine_tech_floor=7`. Двигатель 9 (Transwarp Drive,
  tech 10) не построен ни разу. При этом `choose_engine` откладывает
  только `scout`/`colonizer` ниже цели, а для `transport` берёт лучший
  доступный (7, потом 6). Поэтому Large Freighter на ходу 1–4 получил 7
  (нарушение «большие грузовики только с максимальным двигателем 9»), а
  Medium Freighter на ходу 11 — тоже 7.

### Пустой трюм и утечка ролей

- В `plan_military` (район `scout_roles`) любой пустой `freighter`/
  `transport` на родной планете с топливом и назначенной ролью
  `refuel`/`hisser` добавляется в `scout_roles`. Expansion планирует ему
  `explore sector ...`; поэтому 4 Large Freighter полетели пустыми
  разведчиками. Только #108 получил 1 колониста на `secure planet #282`.
- На ходах 5–10 в логах видно: #83, #146, #34, #108 не грузят
  colonists/supplies/money, а летают по секторам или стоят пустыми.
  Первая волна колонизирует через 6 Bohemian по 1 колонисту, а не
  транспорты с полезным грузом.

### Топливо и warp: 6 kt «ровно на долёт» -> сухой корабль

Пример #83 на ходу 2 (hull 17, engine 7, fuel 0, home (2162,2497)):

- Цель #205: `Δ=(31,34)`, дистанция `sqrt(31²+34²)=46.01 ly`.
- `plan_leg_fuel` считает `one_way = fuel_usage(ship, 46.01, 7)` по массе
  без топлива: `mass=130`, `mass10=13`, `ceil(d)=47`,
  `13*47*5300/(10000*49)=6.6 → 6 kt`. Возвращает warp 7, target 6.
- В `expansion_tasks` загружается 6 kt, затем `_travel_warp` считается
  заново уже по `eleN=6`: `mass=136`, `mass10=14`,
  `14*47*5300/490000=7.11 → 7 kt > 6`. Функция понижает warp до 6.
- В приказе: `speed=6`, а в reason по-прежнему написано `warp 7,
  one-way 6 kt`. На warp 6 дистанция 46 ly занимает 2 хода; корабль
  сжигает 5+1=6 kt и на ходу 4 приходит на #205 с `fuel=0`.
- Так как hull 17 не проходит `_first_wave_hull` (mass 130>100), на
  цели не выставляется mission 11 `beam up fuel`; `idle_tasks` даёт
  `mission 5 sensor sweep` и корабль стоит сухим ходы 4–20. На ходу 4 в
  логе: `dry scout sweeps in place; tanker queue may deliver; nearest fuel
  source #17 at 46 ly`.
- Для neutral/unscouted цели `plan_leg_fuel` вообще не добавляет 20 %
  margin (только для known refuel). Пользователь прямо указал, что 6 kt
  ровно на долёт без margin — недопустимо.
- Дальше это лечится танкерами: на ходах 18–20 #83/#34 везут 98/202 kt
  топлива сухим кораблям, т.е. логистика занята спасением последствий
  ошибки планирования.

### Состояние к ходу 20–21

- 19 кораблей: 4 hull 17 engine 7, 6 hull 3 engine 7, 9 hull 16 engine 6/7.
- 15 своих планет, но все новые колонии — по 1 колонисту, 0 фабрик/шахт
  (на #282 появилась 1 фабрика); множество кораблей сухие/с низким
  топливом (#97, #227 — 0; #146, #300, #372 — 1; #423 — 3; #358 — 7).
- Дом: кредиты `181`, фабрики `150 → 219`, шахты `100 → 183`,
  молибден в грунте `588 → 5`, поверхность `D 130`, `T 407`, `M 743`.
  Экономика недоразвита, потому что ресурсы ушли в 4 тяжёлых грузовика,
  10 двигателей engine 7 и 9 Medium Freighter.

## Где именно в коде дыра

- `vgap_bot/military.py:_first_wave_build` (≈4263) — profile preferences
  обходят лимиты массы/цены; выбирает hull 17 из-за score колонизатора.
- `vgap_bot/military.py:_first_wave_hull` (≈6365) — любые `mass<=100,
  cargo>0`, включая терраформеров; hull 17 не считается, поэтому
  `first_wave_need` не уменьшается.
- `vgap_bot/military.py:plan_builds` (≈4420) — `wave_left` даёт строить
  новую first-wave волну каждый ход, пока счётчик не наберёт мелкие корпуса.
- `vgap_bot/military.py:_choose_build` (≈3702) — `hub_imperative`
  отключает `_terraformer_imperative`; fallback выбирает Medium Freighter.
- `vgap_bot/player.py:_fill_alchemy_hub` (≈2725) + `_prefer_scout_engine`
  (≈2576) — fallback-корпус получает дорогой engine 7/6.
- `vgap_bot/economy.py:plan_base` (≈1210–1295) — alchemy-ветка в первый же
  ход покупает Htech 10 и Etech 7 и навсегда возвращается на floor 7.
- `vgap_bot/expansion.py:ROLE_ENGINE_TECH` (≈1062) `LOGISTICS_ENGINE_TECH=10`
  vs `economy.py:engine_tech_floor=7`; `choose_engine` (≈1088) deferral
  только для scout/colonizer.
- `vgap_bot/military.py:plan_leg_fuel` (≈2311) — `fuel_usage` без
  `extra_fuel`; neutral target без +20 % margin; `_travel_warp` (≈2131)
  после загрузки понижает warp. `expansion_tasks` (≈8070) пересчитывает
  warp и не синхронизирует reason.
- `vgap_bot/military.py:plan_military` scout_roles (≈15075–15125) —
  пустые транспортники у дома попадают в разведчики.
- `vgap_bot/military.py:idle_tasks` (≈6900+) — сухой корабль на
  незнакомой планете получает mission 5, а не beam-up fuel mission 11.
- `vgap_bot/military.py:_terraformer_imperative` (≈3424) — покрытие
  считается по любому owned-hull с terraform-функцией, а не по выделенным
  support-кораблям; Bohemian покрывает только heat, cool никто не строит.

## План исправления: контракт трёх фаз

### P1. Волна 1: 4–6 дешёвых разведчиков-колонизаторов

- Ввести абсолютные критерии first-wave корпуса: `mass <=
  LIGHT_SCOUT_MASS`, `cargo > 0`, не `support`/`terraformer`/`alchemy`,
  цена корпуса + двигателя минимальна; профиль `hull_roles` не может
  отменять эти ограничения.
- Для расы 1 это должно дать hull 1 OUTRIDER (engine 7), а не hull 17/3.
  Hull 3 Bohemian и hull 8 Eros зарезервировать под терраформинг.
- `_first_wave_hull` не считает терраформеров/саппорт; счётчик волны
  должен учитывать фактические first-wave заказы и не давать строить
  больше 6 (4–6) кораблей.
- Убрать покупку Htech 10/Etech 7 на ходу 1 «под Merlin»: сначала
  4–6 разведчиков и базовая экономика, Htech под Merlin — после первой
  волны/по мере необходимости (или только до tech нужного корпуса).
- Запретить пустым транспортникам попадать в `scout_roles`; разведка —
  только scout-корпусам/назначенным разведчикам.

### P2. Топливо и warp: масса с загрузкой + margin + beam up

- Считать fuel target итеративно с учётом загруженного топлива (та же
  логика, что в `trip_fuel`), затем выбирать warp под фактическую массу;
  для one-way целей всегда добавлять +20 % margin (и для
  neutral/unscouted тоже — по правилу пользователя), проверять
  `fuel_usage(ship_with_load, distance, warp) <= fuel_target`.
- Reason и фактический `speed` должны совпадать; запретить молчаливое
  понижение warp в `expansion_tasks`.
- Для любого разведчика/колонизатора по прибытии на цель с малым
  топливом выставлять mission 11 `beam up fuel` (не mission 5), затем
  продолжать цикл; сухой корабль на планете не должен «sweep in place».
- Если топлива с margin не хватает на выбранный warp — не отправлять
  корабль, догрузить дома или выбрать достижимую цель; запрет прихода
  с нулём топлива.

### P3. Терраформеры и support

- Выделить отдельный пул terraformer/support: они никогда не попадают в
  first wave, колонизацию, разведку или логистику.
- `_terraformer_imperative` не отключать при `hub_imperative`: наоборот,
  при наличии горячих/холодных планет строить heat (Bohemian) и cool
  (Eros) по одному на направление; покрытие считать только по
  выделенным/свободным терраформерам, а не по всем owned-корпусам.
- После постройки сразу назначать терраформеру ближайшую планету вне 50°
  его направления.

### P4. Логистика и двигательная политика

- Разделить двигательные цели: first-wave scout/colonizer малого трюма —
  engine 7 (Etech 7); логистические Medium/Large Freighter — engine 9
  (Etech 10). Если Etech < 10, логистический транспорт не строится
  (defer), а не получает engine 7/6.
- Экономика должна уметь поднять Etech до 10 для логистики после
  первой волны/первых колоний; alchemy-ветка не должна навсегда
  фиксировать floor 7.
- Убрать fallback-конвейер Medium Freighter: fallback выбирает корпус по
  реальной потребности фазы (scout → terraformer → freighter под
  конкретный cargo mission) с лимитом на волну; не более N транспортников
  без миссии.
- Грузовые рейсы логистики обязаны грузить колонистов/supplies/кредиты
  (пакет bootstrap 100 colonists + 100 supplies + деньги, либо
  минимальный secure 1 колонист только для первой точки), а не летать
  пустыми.

### P5. Проверка

- Unit-тесты на:
  - `_first_wave_build` для профиля расы 1: hull 1 Outrider, engine 7;
    hull 3/8/17/16 не выбираются; `first_wave_need` останавливается на 4–6.
  - `plan_leg_fuel`/`expansion_tasks` для 46.01 ly: target учитывает
    загруженную массу и +20 %, speed равен запланированному warp и не
    понижается; топливо на прибытии > 0.
  - `_first_wave_hull` false для Bohemian/Eros; терраформеры не
    назначаются на колонизацию/разведку.
  - `hub_imperative` не подавляет постройку cool-терраформера при горячей
    планете; fallback не штампует Medium Freighter при отсутствии миссии.
  - логистический транспорт без Etech 10 откладывается; с Etech 10
    получает engine 9.
- Прогон self-play seeds 6001–6006 (50 ходов): проверить метрики
  `dry_fleet_pct`, `first_wave_empty_cargo_count`, `useful_mission_pct`,
  число новых планет, развитие колоний и MP против baseline.
- Контрольный прогон seed 6004 ходы 1–20: в логах ходов 1–6 только
  Outrider с engine 7, нет Large Freighter и Bohemian в первой волне; на
  ходах 5–20 нет сухих разведчиков и пустых рейсов; горячие планеты
  получают Eros.

## Роадмап

| Этап/пункт | Статус | Комментарий/зависимости |
|---|---|---|
| Разбор `s6004-t50-self-r1-11-std` (факты, логи, RST) | Done | 19 кораблей к t20, 4 hull17 + 6 hull3 + 9 hull16; причины найдены |
| Контракт фаз и критерии приёмки | Done | Этот документ, P1–P5 |
| P1: first-wave hull selection + запрет support/terraformer в волне | `Очередь` | `_first_wave_build`, `_first_wave_hull`, `plan_builds`; тесты |
| P2: масса+margin топлива, согласование warp/reason, beam-up по прибытии | `Очередь` | `plan_leg_fuel`, `expansion_tasks`, `idle_tasks`; тесты |
| P3: отдельный пул терраформеров heat/cool, не блокировать alchemy | `Очередь` | `_choose_build`, `_terraformer_imperative`; тесты |
| P4: engine 9 для логистики, запрет fallback Medium Freighter, загрузка грузов | `Очередь` | `economy.py`, `player.py`, `military.py`; зависит от P1/P3 |
| P5: unit-тесты + A/B seeds 6001–6006 | `Очередь` | после P1–P4; критерии выше |

**Где мы сейчас:** разбор и контракт фаз готовы; следующий шаг — P1/P2 через субагентов.
