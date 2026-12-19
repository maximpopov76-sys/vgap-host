# The Q 1.52 — логика движения, топлива, маршрутов и выбора целей (для сравнения с Romulus)

Дата: 2026-12-19. Цель: извлечь **логику** (не код) The Q по движению/топливу/маршрутизации/геометрии целей. Источники (read-only): `THEQ-PHASES-DETAILED.md`, `THEQ-MILITARY-LOGIC.md`, `THEQ-BUILTINS.md`, `THEQ-VM-GRAMMAR.md`, `THEQ-DECISION-LOGIC.md` (старее, сверено), AST `QPLAYER.Q` через `qplayer.py --listing` (`/home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q`), `19_dec_PROBES.md`. Romulus Pascal не читался.

Обозначения: **confirmed** — AST/док + независимая опора; **strong** — код/AST согласован, семантика части полей вероятна; **hypothesis** — логика читается, но смысл/порог не подтверждён отдельным прогоном. Числа без опоры не выдуманы.

## 1. Императив и место в ходе

**Императив (strong):** движение в The Q — не автономная навигация корабля, а материализация уже принятого MEMO-плана. Цель: доставить utility/colonizer/warship к назначенной точке с допустимым расходом топлива, не ломая кластерную экономику и боевую готовность.

**Место в цепочке (confirmed by PHASES/AST offsets):** `Utility Ship Assignments` (0x8b38) и `Warship Missions/Assignments` (0x2b6c/0x7b07) выставляют цель/миссию/координаты (`memo[31/32]`, `memo[37/38/50]`, mission/tow/enemy). Затем `Ship Movement` (0x9f28) конвертирует цель в фактический `xWay/yWay/warp/fuel/fcode`. После него `Default Mission/Enemy Set` (0xac9d/0xaea2) добивают пропуски, `Spare Resources` (0xb070) и `Final Fuel Check` (0xb483) дозаправляют/валидируют.

**HOST-центричность (confirmed by probes):** оригинал The Q — host-side (правит HOST/PDATA/BDATA/SHIP). В PHost TRN-мосту движение/waypoint/fuel передаются, но часть unload/colonize/ownership-эффектов не эквивалентна оригиналу (19_dec_PROBES: 1–3 планеты, 4–13 кораблей у The Q). Это ограничение канала, не доказательство логики движения.

## 2. Модель данных движения (AST)

| Поле/memo | Смысл | Уверенность |
|---|---|---|
| `ship.x/y` (13/15) | текущая позиция | confirmed |
| `ship.xWay/yWay` (9/11) | относительный waypoint (смещение от позиции), не абсолютная точка | confirmed (AST movement + builtin 0x1a) |
| `ship.warp` (7), `ship.engine` (17), `ship.hull` (19) | скорость/двигатель/корпус | confirmed |
| `ship.fuel` (65), `hullspec.maxFuel` (40) | Нейтроний/бак | confirmed |
| `ship.fcode` (4) | спец-код (`HYP`, `mdq/md1`, `mkt/ATT/NUK/SUR` и др.) | strong |
| `memo[31/32][ship]` | целевые координаты X/Y для движения | strong |
| `memo[20][ship]` | выбранная промежуточная/маршрутная планета | strong |
| `memo[37][ship]` | назначенная планета/источник топлива/контекст | strong |
| `memo[2][ship]` | маршрутный/особый флаг (влияет на гиперпрыжок и финальную дозаправку) | hypothesis |
| `memo[0][148]` | глобальный флаг «гравитационный/бонусный» режим (+30 к дальности) | hypothesis (семантика), confirmed (использование) |
| `memo[45][ship]` | ограничение дальности/шага (используется в нормализации перед movement) | hypothesis |
| `memo[49][ship]` | отметка движущегося вражеского корабля (`x*10+y` или 2) | confirmed (Final Fuel AST) |
| `memo[50][ship]` | связка/флаг корабля (назначение/активность) | strong/hypothesis |

## 3. Пред-нормализация цели (блок 0x9c84 перед Ship Movement)

Перед печатью `Q Ship Movement...` есть проход по своим кораблям (0x9c84..0x9f25, strong):

1. Если `memo[31]==0 && memo[32]==0` → обнулить `xWay,yWay,warp` (корабль стоит).
2. Иначе `xWay = memo[31]-ship.x`, `yWay = memo[32]-ship.y` (абсолютная цель → относительный waypoint).
3. Если `warp==0`, взять `warp = engine`.
4. Если `turn<=5 && warp` (ранняя игра): `warp = max(min(engine+3,9, floor(hullspec.maxFuel/10)-1), warp)`.
5. Если `hullspec[46] < 100` (малый/спец корпус, hypothesis): минимум `warp=5`; если `engine>=5 && warp<7` → `warp=7`.
6. Если есть урон (`ship.damage`): уменьшить warp по формуле `var24 = damage - supplies/5` (для расы 2 дополнительно `-50`, с полом 0), `warp = min(warp, 10 - floor(var24/10))`.
7. Если `memo[45]` задан: масштабировать `xWay/yWay` до длины `memo[45]` (`xWay = xWay*memo[45]/dist`, округление через `div_round`), пересчитать `memo[31/32]=ship.x+xWay, ship.y+yWay`.

Смысл: движение работает уже с относительными waypoint'ами и «безопасным» warp до учёта маршрута.

## 4. Ship Movement (0x9f28): основной расчёт

### 4.1 Первый проход (каждый свой корабль, warp>0)

**A. Гиперпрыжковая ветка (confirmed AST):** hull 51/77/87 (Chunnel/гипер-корабли). Если `distance_x10(0,0,xWay,yWay) >= 2000` и `memo[2][ship]==0`:
- `fuel = min(fuel + 51, hullspec.maxFuel)`;
- `fcode = "HYP"`, `warp = 1`, переход к следующему кораблю.
Это не обычный полёт, а спец-режим «прыжок/канал» по длинному waypoint.

**B. Обычный маршрут:** берёт цель `var23=memo[31], var24=memo[32]`. Вызывает `0xa03f`.

**`0xa03f` (confirmed):**
- `var26 = distance_x10(0,0,xWay,yWay)` (длина текущего относительного waypoint).
- `var27 = nearest_planet(var23,var24,0,1)` (ближайшая планета к цели? аргументы как в builtin19; семантика точного вызова strong).
- Если `var25 && var27 && var26 > var25` (есть гравитационный бонус/ограничитель): уменьшить `xWay,yWay` на `var25/var26` долю, пересчитать `var26`.
- Если `var26==0` → `var29=0`, return.
- `var28 = warp*warp*10`.
- Для hull 44..46: `var28 *= 2` (быстрые/особые hull'ы, hypothesis по классу).
- Если waypoint ненулевой и `var26 <= var28+9` → `var28 += 9` (допуск «почти в пределах хода»).
- `var29 = ceil(var26/var28)` через `0x9c66`.

**`0x9c66` (confirmed):** `ceil(a/b) = max(a-1,0)/b + 1` (целочисленно). `var29` — оценка числа ходов/шагов до цели.

**C. Гравитационный бонус (confirmed use, semantics hypothesis):** если `memo[0][148] && warp>1` → `var25=30`, затем `0xa03f`.

**D. Поиск промежуточной планеты при дальнем маршруте (`var29>1`, strong):** перебирает ближайшие планеты к текущей позиции (`builtin19(ship.x,ship.y,var26,n)`), `n=1..`.
- Кандидат отбрасывается, если это `memo[37]` (уже назначенная планета) или планета враждебна/неподходящая (`planet.owner==0` или relation==1 или `memo[33][hull] > memo[41][planet]` — условие сложное, hypothesis).
- Считает расстояние от кандидата до финальной цели (`var32`); если `var32 > var25`, уменьшает на `var25`.
- Принимает планету, если суммарные ходы `ceil(dist(ship,planet)-var25 / var28) + ceil(var32/var28) <= var29` (не хуже по числу шагов).
- При успехе: `memo[20][ship]=planet`, цель `memo[31/32]=planet coords`, `xWay/yWay=planet-ship`, пересчёт `0xa03f`, выход к нормализации.

**E. Обход препятствия через builtin 0x1a / 0x26 (strong):** если промежуточная планета не выбрана, но есть `memo[37]` и `var28>250` (достаточно дальний ход), ищет планету в коридоре (`nearest_planet` вокруг текущей позиции, радиус `var34=(var28-100)*2`, оценка `var35=var28*var29-100`). Для кандидата не равного цели проверяет близость к отрезку/точке (`distance_x10(var32,var33,cand) <= var35`). Затем вызывает:
`builtin26(shipId, ship.x, ship.y, cand.x, cand.y, var28-50, var32, var33, var35-var28+50)`.
`builtin26` — это builtin 0x1a (hex) = waypoint-by-intersection (`THEQ-BUILTINS.md`, confirmed): строит окружность/пересечение (квадратика `A*z^2+B*z+C=0`), выбирает корень ближе к целевой точке, при допустимой дальности пишет `ship.xWay = px-ship.x`, `ship.yWay = py-ship.y` (относительные). Результат не возвращается через 0x6e0. Если waypoint изменился — повторяет поиск.

**F. Нормализация по максимальному шагу:** `0xa194` (confirmed) ограничивает waypoint до дальности одного хода: если `dist(0,0,xWay,yWay) > var28` (`var28=warp^2*10`, +9 если waypoint ненулевой), масштабирует `xWay/yWay = xWay*var28/dist`.

**G. Джиттер (confirmed AST):** `xWay += random(-2..2)`, `yWay += random(-2..2)`, затем снова `0xa194`. Это вносит небольшую случайность маршрута.

**H. Корректировка warp/fuel (confirmed/strong):** если `turn<=5 && warp>engine` и дистанция позволяет уменьшить warp без потери хода (`dist <= (warp-1)^2*10`), снижает warp на 1 итеративно и добавляет fuel `min(fuel+dist, maxFuel)`. Далее `var26 = min(round(dist/10), warp*warp)` — оценка расхода; если `>0`, `var26*=2`. Если `memo[2][ship]==0` — просто `fuel=min(fuel+var26,maxFuel)` (хост-side/спец-пополнение, hypothesis). Иначе при наличии своей `memo[37]` планеты берёт нейтроний из `planet.neu`: `take=min(var26*2, planet.neu, maxFuel-fuel)`, `ship.fuel+=take`, `planet.neu-=take`.

### 4.2 Второй проход (валидация, 0xa78c..~0xac9d, strong)

Для своих `warp>0`, кроме HYP-режима hull 51/77/87 с `fcode=='HYP'` и `memo[2]==0`: если маршрут дальний (`var29>1`), проверяет цель `memo[31/32]` по ближайшей планете (`nearest_planet` radius 30, затем 30000). При необходимости перенастраивает waypoint на дружественную планету/базу (`memo[3]` классы 1..3), учитывая fuel/range и избегая плохих случаев; иначе может очистить waypoint (`0,0`). Точная ветвящаяся семантика этого блока частично hypothesis, но назначение — safety-pass против недолетов/плохих waypoint'ов.

## 5. Топливо

| Механизм | Правило | Уверенность |
|---|---|---|
| Дальность хода | `var28 = warp^2*10`; hull 44..46: `*2`; если waypoint ненулевой и в пределах `var28+9` — допуск `+9` | confirmed/strong |
| Оценка ходов | `var29 = ceil(dist/var28)` (`0x9c66`) | confirmed |
| Ранний warp-up | turn<=5: warp поднимается до `max(min(engine+3,9,floor(maxFuel/10)-1), warp)` | strong |
| Урон снижает warp | `limit = 10 - floor((damage - supplies/5 [-50 race2]) / 10)` | strong (формула), hypothesis (race2 константа) |
| Расход/пополнение в движении | `cost = min(round(dist/10), warp^2)`; если >0 `*2`; при `memo[2]==0` `fuel=min(fuel+cost,maxFuel)`; иначе дозаправка из своей планеты `memo[37]`: `min(cost*2, planet.neu, maxFuel-fuel)` | strong |
| HYP | hull 51/77/87, длинный waypoint (`dist(0,0,xWay,yWay)>=2000`), `memo[2]==0` → `fuel=min(fuel+51,maxFuel)`, `fcode=HYP`, `warp=1` | confirmed |
| Final Fuel Check (0xb483) | если `fuel < need`: `need=1`, или `min(26,hullspec.maxFuel)` при `memo[2]!=0`; если планета `memo[37]` своя и `planet.neu>=need` → перелить | confirmed |
| Final Fuel отметки | враг/не-друг в движении (`warp>0` и waypoint ненулевой) → `memo[49]=x*10+y`, иначе `2`; свой не mission 4 → `memo[50]=1`; warp вне 0..9 → warning | confirmed |
| Spare Resources (0xb070) | богатая своя планета (factories>20, supplies/money>0) догружает подходящий freighter в точке: supplies и `ship.cash` из planet money/supplies, до 10000 cash | strong (код), hypothesis (бизнес-смысл cash) |
| Ограничитель по ресурсам | топлива/нейтрония нет — дозаправка не происходит; движение ограничено имеющимся fuel и пересчитанным warp/waypoint | strong |

Примечание: явной формулы «fuel per ly = warp^2» как отдельного поля нет; фактическая логика использует дальность `warp^2*10`, оценку `min(round(dist/10),warp^2)` и удвоение/пополнение по условиям.

## 6. Маршруты и навигация

**Источник маршрута (strong):** Utility/Warship/assignment фазы ставят `memo[31/32]` (координаты), `memo[37/38]` (планета/база), `memo[50]`, иногда mission/target/tow. Ship Movement сам выбирает только промежуточную планету/обход.

**Waypoint-представление (confirmed):** `xWay/yWay` — относительное смещение. `0x9c84` делает `memo31/32 - ship.x/y`; builtin 0x1a делает `px-ship.x, py-ship.y`.

**Обход/промежуточная точка (strong):**
- nearest-planet к цели (`builtin19`) + проверка пригодности/отношений/рейтинга.
- критерий приёмки: не увеличивает число шагов (`ceil` по `0x9c66`).
- при неудаче — геометрический обход через builtin 0x1a (0x2925): по двум точкам и радиусу строит пересечение окружности, выбирает корень ближе к цели (`tx,ty`), пишет относительный waypoint только если `dist <= maxd^2`.
- `0xa194` всегда режет шаг до доступного за текущий warp.

**Случайность (confirmed):** jitter `random(-2..2)` по X/Y после нормализации; Privateer robbery waypoint тоже случайный локальный (`+/-4..10`, см. военную логику).

**Возврат/сброс (confirmed 0x7949):** helper `0x7949(ship)` — если `memo[38]==memo[37]` и у базы свободна сборка, ставит base build/fix на этот корабль, выгружает колонистов/минералы/supplies/mc на планету, обнуляет грузы; иначе ставит `memo[31/32]=coords(memo[38])`, `memo[45]=0`, `memo[30]=1`. Используется для повреждённых/неподходящих warship'ов и некоторых utility.

## 7. Utility/colonizer routing (специфика)

- **Utility Ship Assignments (0x8b38, strong):** работает по `memo[36]==0`.
- **Race>=9 prepass:** выставляет квоты спец-hull 100/101/72/82 по базе (`5` при `memo[3]==1`, species 2, natives>=40000; иначе `3` при `memo[3]==1`; иначе `1`), лишним снимает `memo[30]`, недостающим пишет потребность в `memo[2][base]`.
- **Terraformers 3/8/64:** цель — ближайшая планета (`memo[40]==0`, `memo[5]>=200`) с подходящей температурой по hull (8→51..100, 3→0..49, 64→0..49; race 7 + `memo[0][149]` → 0..99). При успехе `memo[31/32]=planet`, `memo[45]=0`; иначе `0x7949`.
- **Race2 hull 24:** похожий поиск (temp 51..100), но учитывает <3 своих race2 кораблей рядом; waypoint ставится напрямую в `ship.xWay/yWay` к планете.
- **Hull 42:** если на своей связанной планете — грузит colonists `min(freeCargo, planet.colonists-memo[6])`; иначе летит к `memo[50]`.
- **Hull 39/41 (amorphous):** на species==5 ставит `fcode='pop'` и обнуляет waypoint; иначе ищет species==5 планету (`memo[40]`) → `fcode='trg'`, waypoint; иначе летит к `memo[50]`.
- **Hull 14/18/104/15:** сброс/возврат через `0x7949`.
- **Hull 105:** назначается к ближайшей home planet (`memo[1][150+cluster]`) без `memo[2]`.
- **Колонизация пустых:** свой корабль с colonists>0 на target planet owner 0, species!=5, `memo[2]==0` → `col--`, `unCol++`, `unplanet=planet`, `memo[2][planet]=1`.

Колонизатор получает не «умный маршрут», а цель/координаты и роль; фактический полёт делает общий movement.

## 8. Warship/target geometry

- **Warship Assignments (0x2b6c, strong/hypothesis по scoring):** фильтр `memo[33][hull]>5`, `memo[30]==0`, `memo[36]==0`. Для Privateer race 5 — локальная robbery геометрия (соседние корабли, ценность colonists, mission 9, случайный waypoint ±4..10; tow mission 7 к базе). Общий поиск цели использует nearest ship/planet, relation, `memo[33]` рейтинг, fuel/range helper `0x2785`.
- **`0x2785` (confirmed AST):** оценивает дальность/запас хода `range = engine^2*10`; hull 44..46 удваивает; при `memo[0][148] && engine>1` добавляет 30. Это бюджет дальности, не путь.
- **Warship Missions (0x7b07, strong):** выбирает боевую цель среди вражеских кораблей (`race_relation==0`, не mission 10, не memo[30], не memo[49]==1) с максимальным `memo[33]`; ищет свободную planet-target (`memo[39]==0`) в радиусе `sqrt(engine^2*10)` (+30 при `memo[0][148] && engine>1`). При успехе mission 7 (tow/intercept), target=ship, waypoint на planet. Иначе mission 8 на enemy ship; иначе mission 2 + enemy 6 (race 5 очищает enemy).
- **Enemy Set (0xaea2, confirmed):** если enemy==self — очистить. Если `memo[20]` указывает на вражескую планету — enemy=owner. Иначе ищет ближайший вражеский корабль в радиусе 870 от `ship.x+xWay, ship.y+yWay`.
- **Threat mark (0xe9a5, confirmed):** для каждого вражеского корабля берёт nearest planet к его waypoint (`builtin19(ship.xWay,ship.yWay,0,1)`) и если `distance_x10(planet, ship.x, ship.y, ship.xWay, ship.yWay) <= 830` → `memo[16][planet]=1`. Семантика аргументов distance здесь выглядит как проверка близости корабля/его waypoint к планете (точный геометрический смысл смешанных аргументов требует осторожности; факт порога 830 подтверждён).

## 9. Гравитация/карта/особые условия

- **Гравитационный бонус:** флаг `memo[0][148]` + `warp>1` даёт `var25=30` (в movement) и +30 к range в `0x2785`. Это не полноценная физика гравитационных колодцев, а условный бонус (**confirmed use, semantics hypothesis**).
- **Map/edge/wrap:** явной wrap-логики в просмотренных movement/target блоках не найдено; координаты обрабатываются как обычные числа/смещения (**not found in reviewed AST**).
- **Storm/ion:** отдельных storm/ion веток в movement не найдено (**not found**).
- **Mine avoidance:** прямого avoidance в Ship Movement нет; есть геометрический обход планеты/коридора через builtin 0x1a и поиск промежуточной планеты. `memo[48]` фигурирует в военных helper'ах (mine-related по контексту), но в movement не используется (**hypothesis/partial**).
- **Координатный cap:** встроен в waypoint limiting (`a194`) и пересчёт relative waypoint; специальных map-edge clamp'ов не видно.

## 10. Обратная связь и ограничения

**Адаптивность есть (strong):**
- недолёт/дальний маршрут → промежуточная планета или обход;
- повреждение → снижение warp;
- нехватка топлива → дозаправка от планеты в movement/final fuel;
- неготовый/повреждённый warship → `0x7949` к базе/разгрузке;
- отсутствие цели → waypoint/warp обнуляются (0x9c84);
- неверный warp → предупреждение в Final Fuel.

**Ограничения (confirmed/hypothesis):**
- Нет глобального path planner'а/A*: только ближайшая планета, лимит шага и одно геометрическое пересечение.
- Сильная зависимость от MEMO-целей: плохая цель сверху даёт плохой маршрут.
- Random jitter ухудшает воспроизводимость.
- Логика рассчитана на host-side данные; в TRN-мосту часть эффектов теряется.
- `0x1a` пишет waypoint только при успешном решении квадратного уравнения и допустимой дальности; иначе молча не меняет.

## 11. Декомпозиция «императив → подзадачи → правила»

| Императив | Подзадачи | Правила/механизмы |
|---|---|---|
| Доставить корабль к плановой точке | Нормализовать цель в waypoint | `xWay=memo31-x`, `yWay=memo32-y`; пустая цель → warp/xWay/yWay=0 |
| Не превысить ход/двигатель | Ограничить шаг | `maxStep=warp^2*10` (+9), `0xa194` масштабирует |
| Сохранить топливо/проходимость | Поднять/снизить warp, дозаправить | ранний подъём warp; урон снижает warp; fuel из planet.neu; Final Fuel min 1 / min(26,maxFuel) |
| Обойти дальность/препятствие | Промежуточная планета / пересечение | nearest planet + критерий числа шагов; builtin 0x1a (0x2925) intersection waypoint |
| Обслужить спец-роли | HYP, utility, colonizer, privateer | hull 51/77/87 HYP; hull-specific utility routing; 0x7949 return/reset |
| Не улететь в плохое состояние | Safety-pass | второй проход movement, Final Fuel warp check, threat marks |

## 12. Формулы/пороги/константы (сводка)

| Элемент | Формула/значение | Уверенность |
|---|---|---|
| Waypoint из цели | `xWay=memo[31]-ship.x`, `yWay=memo[32]-ship.y` | confirmed |
| Длина waypoint | `dist = distance_x10(0,0,xWay,yWay)` | confirmed |
| Шаг хода | `step = warp^2*10`; hull 44..46 `*2`; допуск `+9` если `dist<=step+9` и waypoint ненулевой | confirmed/strong |
| Число ходов | `turns = ceil(dist/step)` = `max(dist-1,0)/step+1` (0x9c66) | confirmed |
| Ранний warp | turn<=5: `warp=max(min(engine+3,9,floor(maxFuel/10)-1),warp)` | strong |
| Малый hull | `hullspec[46]<100` → warp>=5; если engine>=5 и warp<7 → 7 | hypothesis/strong |
| Урон | `limit=10-floor((damage - supplies/5 [-50 race2])/10)` | strong |
| Джиттер | `xWay+=rand(-2..2)`, `yWay+=rand(-2..2)`, затем clamp `0xa194` | confirmed |
| HYP | hull 51/77/87, `dist(0,0,xWay,yWay)>=2000`, `memo[2]==0` → `fuel=min(fuel+51,maxFuel)`, `fcode=HYP`, `warp=1` | confirmed |
| Fuel move | `cost=min(round(dist/10),warp^2)`; если cost>0 cost*=2; `memo[2]==0` => fuel+=cost capped; иначе берёт из planet.neu `min(cost*2,planet.neu,maxFuel-fuel)` | strong |
| Final fuel need | `need=1`; если `memo[2]!=0` → `need=min(26,maxFuel)` | confirmed |
| Threat mark | enemy ship, nearest planet to waypoint, `distance_x10 <= 830` => `memo[16][planet]=1` | confirmed |
| Enemy search radius | nearest enemy within 870 around `ship.x+xWay, ship.y+yWay` | confirmed |
| Range helper 0x2785 | `range=engine^2*10` (*2 hull 44..46) +30 при `memo[0][148] && engine>1` | confirmed |
| Builtin 0x1a / 0x2925 | решает пересечение для waypoint; при успехе пишет `xWay=px-ship.x`, `yWay=py-ship.y` | confirmed (THEQ-BUILTINS) |
| 45*var22+var23 формула | в просмотренном AST/док не найдена | not found |

## 13. Сильные/слабые стороны (для сравнения с Romulus)

**Сильные:** явная относительная геометрия waypoint'ов; единый пост-процесс целей (`0x9c84` → movement → final fuel); ограничение шага по `warp^2`; спец-HYP; промежуточная планета по критерию числа ходов; геометрический обход через builtin 0x1a; дозаправка из планеты; safety-pass по warp/цели.

**Слабые/риски:** нет настоящего поиска пути (только локальные эвристики); jitter случайный; зависимость от качества MEMO-целей; host-side допущения (`memo[2]==0` fuel-populate) плохо переносятся в TRN; часть смыслов memo/флагов не названа явно; movement не учитывает minefield/storm в явном виде.

## 14. Ограничения анализа

- Не декомпилированы полностью большие scoring/helper-блоки (`0x2af4/0x2810/0x3103/0x35b9/0x4119/0x127*`), только их роль по вызовам.
- Второй проход Ship Movement прочитан частично по структуре; назначение подтверждено, отдельные ветки — hypothesis.
- Семантика `memo[0][148]`, `memo[2]`, `memo[45]`, `memo[41]` выводится по использованию.
- Проверка проводилась статически (AST/доки) + косвенно probes; динамической трассировки этого прогона не делалось.
