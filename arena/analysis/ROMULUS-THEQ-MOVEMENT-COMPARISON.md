# Движение, топливо, маршруты и выбор целей: Romulus vs The Q

Дата: 2026-12-19. Модуль 4 цели «RomQ_bot на базе Romulus».
Источники: `ROMULUS-MOVEMENT-LOGIC.md`, `THEQ-MOVEMENT-LOGIC.md`,
`ROMULUS-MILITARY-LOGIC.md`, `THEQ-MILITARY-LOGIC.md`, `19_dec_PROBES.md`.

## 1. Императивы

- **Romulus:** движение как физика и безопасность: точный расход топлива по
  массе/двигателю/варпу, waypoint через свои планеты для дозаправки,
  симуляция перехвата до 19 ходов с возвратным плечом, топливный downshift
  и retreat, обработка minefields/web/ion storms, anti-stall, BG только при
  физическом рандеву. Цели локальны (FP/масса/дистанция/distress/target DB).
- **The Q:** движение как исполнение централизованного MEMO-плана:
  `memo[31/32]` цель → относительный waypoint, нормализация шага
  `warp^2*10` (+9, ×2 для hull 44..46), ETA/обрезка waypoint, jitter ±2,
  промежуточная планета/геометрический обход, гиперпрыжок 51/77/87,
  топливо от `planet.neu`, threat/range-семантика (engine^2*10, 830/870),
  хост-side; шторма/мины/гравитация в движении не обрабатываются.

## 2. Сравнение по подзадачам

| Подзадача | Romulus | The Q | Решение |
|---|---|---|---|
| Шаг/варп/геометрия | `warp^2` за ход, евклид, пеленг, `setWaypointP` через свою планету при конусе <45°, `setWaypointS` через планету у цели; ETA неявно | `warp^2*10` (+9, ×2 hull 44..46), `dist=distance_x10`, ETA `ceil`, обрезка waypoint `0xa194`, относительные waypoint `memo31-x` | **Romulus** база (реальный шаг/пеленг/через планету); **The Q** — явная ETA/обрезка и нормализация — взять |
| Перехват | `shortIntercept` 1 ход (прогноз heading+sqr(speed), `dist<pseed^2`, FP>цели), `distanceToIntercept` до 19 ходов с возвратом, `attackShip` rtd+fuel gate | Нет явной симуляции перехвата; назначение mission 7/8/2 и waypoint по range/target; `memo[49]` позиции врагов | **Romulus** (сильнее и точнее); Q-координация целей — как вход |
| Топливо | Точная формула `(dist*mass*eff)/(warp^2*100000)`, масса/оружие/груз/fuel, meteor /2, cloak-доплата; `fuelCheck`: снять cloak → минимальный warp → retreat к nearestOwnedWorld → speed0/action7; tanker/rescue/emergency | `cost=min(round(dist/10),warp^2)` (×2), при `memo[2]==0` fuel+=cost, иначе добор из `planet.neu` у `memo[37]`; Final Fuel: need=1 или min(26,maxFuel), враги → `memo[49]`, warp 0..9 warning; HYP +51 | **Romulus** база (физика/retreat/танкеры сильнее); **The Q** — HYP и финальный fuel safety-pass/валидация — взять |
| Маршрут/обход | Waypoint через свои планеты (дозаправка), `checkActions` 1..7, minefield/web/ion-storm escape, anti-stall, BG-синхронизация при рандеву | При `var29>1` промежуточная планета `nearest_planet` по числу шагов; иначе геометрический обход `builtin 0x1a/26` (пересечение, относительный waypoint); второй safety-проход | **Romulus** по опасностям/маршруту; Q-геометрический обход/ETA — кандидат на улучшение выбора промежуточной точки |
| Опасности/карта | Web mine → retreat speed 2 home; обычное поле → sweep mission 2 speed 4; deliberate minesweep (beams>=4, лимит); ion storm escape (вбок/против heading), mission 11; гравитации нет | Явных storm/mine/ion/wrap-веток в movement нет; gravity нет; jitter ±2 | **Romulus** (явное преимущество); Q-jitter не брать |
| Выбор целей | `findTargetShip` по FP/массе/дистанции; при своей планете ближе к цели — patrol к планете; `nastyShip` только если цель сильнее maxfp; distress/attackData; planet attack (баг `aggressive`) | `relation==0`, не mission10, не memo30/49, max `memo[33]` (hull rating); range `engine^2*10` (*2 hull44..46, +30 при memo[0][148]&engine>1); Enemy Set nearest ≤870; threat mark ≤830; глобальная оценка firepower | **Romulus** исполнение (перехват/FP-условия/патруль); **The Q** — relation/rating/range/threat-семантика и глобальная оценка целей — взять как слой выбора |
| Топливный pre-check цели | Почти отсутствует: отсечение post-factum в `attackShip/fuelCheck` | Range/`engine^2*10` и fuel-проверки при назначении | **The Q** идея — добавить pre-check достижимости/топлива до назначения цели |
| HYP/спец-движение | Hyperjump не найден; Meteor hull 46 (fuel/2, speed*2 в attackShip), cloak, Crystal web, Privateer mission9 | HYP hull 51/77/87 при `dist>=2000` и `memo[2]==0`: `fuel=min(fuel+51,maxFuel)`, fcode HYP, warp=1 | **The Q** — HYP взять в Romulus (для доступных корпусов) |
| Баги/квирки | В `attackShip` `dx=x-ix, dy=y-iy` (инверсия) и reuse `wf` в fuel-fail ветке — проверить/исправить в RomQ | Непрозрачные helper'ы/`memo[45]/memo[0][148]` — гипотезы; host-side | Проверить и исправить баги Romulus; Q-непроверенные ветки не тащить |
| Эмпирика | Флот двигается/воюет, 37–42 планеты; X/Z | В арене движение ограничено мостом; 1–3 планеты | **Romulus** база |

## 3. Решение по модулю «Движение, топливо, маршруты, цели»

1. **Победитель — Romulus:** физика топлива/массы/варпа, симуляция
   перехвата и возвратного плеча, топливный downshift/retreat/танкеры,
   обработка мин/веб-полей/ионных штормов, anti-stall и BG — сильнее и
   исполняется в TRN/RST-архитектуре.
2. **Берём из The Q точечно:**
   - **HYP** для hull 51/77/87 (`dist>=2000`, `fuel+=51` до max, fcode
     `HYP`, warp=1), если корпус доступен;
   - **явную ETA/обрезку waypoint** (`warp^2*10` +9, ×2 для hull 44..46,
     ETA `ceil`, нормализация относительного waypoint) — как уточнение
     планирования хода;
   - **range/rating/threat-семантику выбора целей** (`engine^2*10`,
     hull-rating `memo[33]`, relation==0, radius 870/830) и топливный
     pre-check достижимости до назначения цели;
   - **финальный fuel safety-pass** (нужен 1 или min(26,maxFuel) при
     маршруте; проверка warp 0..9) как завершающую валидацию после Romulus
     fuelCheck;
   - **идею геометрического обхода/промежуточной планеты по ETA** — только
     как кандидат A/B; не заменять обработку опасностей Romulus.
3. **Не берём:** случайный jitter, host-side правки, непроверенные
   `memo[45]/memo[0][148]`, отсутствие storm/mine-логики (у Romulus она
   лучше), непрозрачные scoring-helper'ы без тестов.
4. **Патчи-кандидаты для RomQ_bot:** HYP-ветка; ETA/waypoint
   нормализация; pre-check топлива/range при выборе цели; интеграция
   threat/rating-оценки в target selection; финальный fuel safety-pass;
   проверить/исправить `attackShip` dx/`wf` quirk; сохранить storm/mine/
   retreat/танкеры Romulus.

## 4. Дальше

Следующий модуль — **«Дипломатия, разведка/исследование и расовые
профили»** (отношения/альянсы/сообщения/лимиты; скауты/разведка/карта;
расовые бонусы и приоритеты), затем — список улучшений RomQ_bot, патчи,
сборка и пробы.
