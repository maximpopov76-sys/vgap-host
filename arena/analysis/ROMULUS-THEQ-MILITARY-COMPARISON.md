# Военные корабли, миссии и оборона: Romulus vs The Q (сравнение логики)

Дата: 2026-12-19. Модуль 3 цели «RomQ_bot на базе Romulus».
Источники: `ROMULUS-MILITARY-LOGIC.md`, `THEQ-MILITARY-LOGIC.md`,
`ROMULUS-ECONOMY-LOGIC.md`, `THEQ-ECONOMY-LOGIC.md`, `19_dec_PROBES.md`.

## 1. Императивы

- **Romulus:** «экономика сначала, флот потом». Строит флот только на базах
  при тех/ресурсных воротах (`E>=5, H>=3, W>2`), `chooseHull` ставит
  freighter/alchemy выше обычных warship; `FleetModifier` включает военный
  спрос после turn>15 или при наличии целей; флот делится на классы/роли
  (`shipclas`), maintenance/tanker/terraform/transport/минзаградители/
  тральщики/обороны/BG; цели выбираются локально по firepower/дистанции с
  коротким перехватом, ответом на distress, оборонными зонами и BG.
- **The Q:** флот — часть централизованного MEMO-плана: глобальная оценка
  firepower/угроз (`Planetary Firepower Check`, радиусы 3600/850/1650/3400,
  `race_relation`), рейтинг корпусов `memo[33]` (>5 = warship), назначения
  целей/миссий (`Warship Assignments`/`Warship Missions`), боеготовность и
  торпедная логистика (`Warship Arming`/`Armament Check`), расовые корпуса и
  спецмиссии; всё это host-side через MEMO и правки HOST.

## 2. Сравнение по подзадачам

| Подзадача | Romulus | The Q | Решение |
|---|---|---|---|
| Роли/классы/рейтинги | Явная таксономия классов 0..11 (`shipclas`: mass, firepower, task-биты: minelayer/transport/cloaker/teraformer/alchemy/refinery/factory/special), отдельные селекторы `bestCruiser/BS/BC/carrier/fhunter/sweeper/layer/tanker/factory` | Кандидат = свой + `memo[30]==0, memo[36]==0, memo[33][hull]>5`; torp-цели `memo[34/35]`; hull 16/17 freighter, спец-корпуса 3/8/64/39/41/42/100/101/72/82/105/51/77/87 | **Romulus** по полноте ролей/селекторов; **The Q** по компактному рейтингу и явным расовым корпусам — берём как policy-слой |
| Постройка на базе | `doBases`: `hulldemand` + `FleetModifier` (turn>15/цели, расовые конверсии), `resourceState`, `chooseHull` (экономика > войны: freighter/alchemy приоритетнее обычных warship), проверка стоимости hull+engines+beams+tubes по складам, 150mc резерв, `checkSpecialShips`, `recycle` (score>500) | `Performing starbase functions`: база 402N/120T/340D/900mc, tech-апгрейды с бюджетом (сильнее Romulus по целям/резерву), `0xf6f2` build ship при валидных tech/components/resources, selector `0x11f71` (режимы 1..10), расовые билды (82/101, 39, 42, 64, defensive 105/16/17), threat-gated fighters | **Romulus** как конвейер закупки/склада/учёта/утилизации; **The Q** — tech-цели/бюджет (уже решено в экономике), расовые корпуса, threat-gated fighters/defense |
| Вооружение/боеготовность | `loadout` по классам (торпеды/истребители/носители), `loadTorps`, `loadFighters`, `loadSupplies` (≤50), `shipMaintenance`, `fixShips`, Fed refits; carrier/factory ship особые | `Warship Arming`: torp target `(memo35+memo34)/2`, перераспределение между своими с тем же `tube`, догрузка через `0xff6a`; `Armament Check`: torps < половины цели/полной цели → `memo[30]=1`/waypoint к снабжению, урон → supplies до `damage*5`, ремонт; threats/readiness | **Romulus** как база (шире: loadout, carrier/fighter factory, maintenance/refit); **The Q** — torp-target/redistribution/readiness/supply-to-damage правила — взять как улучшение |
| Назначения/цели/миссии | `doShips`: maintenance → tanker → terraformer/freighter/factory/alchemy/refinery → special → warships (BG/BS/BC/med/small) → defence → minesweep → mines/ion-storm → idle warfreighter; `shortIntercept` только если FP>цели, `nastyShip`, `targetShip` по FP/дистанции, planet attack, `respond` на distress (150 ly), BG синхронизирует только при физическом рандеву; мины/траление/ионные шторма — проработаны | `Warship Assignments`: фильтр кандидатов, Privateer rob/tow, поиск цели по relation==0/`memo[49]`/max `memo[33]`, mission 7; `Warship Missions`: colonize-assist, weak/damaged→`0x7949`, mission 3 fcode mdq/md1, Privateer support, intercept/tow, fallback mission 2/enemy 6; `Default Mission` по firepower-порогу; `Enemy Set` по ближайшему врагу ≤870 | **Romulus** как исполнимая боевая логика (богаче классами/миссиями/защитой/BG/минами/штормами); **The Q** — глобальный firepower/threat-план и координация назначений, readiness-цикл; взять как слой над Romulus |
| Оборона/огневая мощь | `defendBase` (<150 ly) влияет на базу; defense posts до 200, fighters/factory, defense zones из minefields/db/humanoid worlds, доля defenders, `respond` на distress, minefields как буфер | `Planetary Firepower Check` (distance/relation, радиусы 3600/850/1650/3400, MEMO); threat mark `memo[16]` ≤830; fcode ATT/NUK/mkt при враге ≤2000; fighters при враге рядом; defensive hulls | **Romulus** как оборонительная инфраструктура (зоны/мины/defenders/BG); **The Q** — глобальная оценка угроз/радиусы и threat-gated реакция — взять точечно |
| Дипломатия как военный вход | Богаче: `isEnemy/intendWar/attitude/dipstate`, `att`/`rBFP`, `warready`, ceasefires, `setLimits` (defense/aggressive), отношения меняются от атак/территории/силы | `race_relation` (0 враг / 1 друг), teams/флаги `0x24/0x27/global_1cf`, set_relation, alliance messages; enemy по relation | **Romulus** как дипломатическая модель (динамические отношения/лимиты); **The Q** — идея явных threat/relation фильтров и сообщений; отдельный модуль дипломатии впереди |
| Расовые ветки | Fed refits/Thor/Missouri/терраформеры, Privateer kill-beams/rob/tow/43/45, Borg self-repair/гуманоиды, Crystal web-mines/Onyx, Empire SSD, Robots/Colonies carriers, Lizard transports и др. | Race>=9 build 82/101, race4 hull39, race5/11 hull42, race7 hull64, defensive 105/16/17, race5 rob/tow, race2 mission9/налог, race3 fcode/mission9, race6 Cyborg tax | **Гибрид:** оставить Romulus расовые ветки/спецкорабли; добавить Q-правила корпусов/ролей как policy после A/B (часть уже есть у Romulus) |
| Слабые места/баги | `aggressive` объявлен, но нигде не присваивается → ветки атаки планет мертвы; цели локально жадные (FP/дистанция), без глобального плана/концентрации; короткий перехват; статичные `sLimits`; tech-upgrade ограничен | Scoring-helper'ы (`0x2af4/0x3103/0x35b9/0x4119`) непрозрачны/частично гипотезы; случайные jitter/fcode/fallback enemy 6; host-side правки не переносятся в TRN; в арене 4–13 кораблей, 1 база | **Romulus** база; **исправить баг `aggressive`** и усилить глобальным firepower/threat-слоем The Q; Q-случайность/непроверенные ветки не тащить |
| Эмпирика (probe2, 50 ходов) | 10–13 баз, ~32 корабля (10.8 warships, 20.5 freighter), 7433 score | 1 база, 6–13 кораблей (1.8 warships, 6.5 freighter), 616 score (мост неполный) | **Romulus** для нашей архитектуры |

## 3. Решение по модулю «Военные корабли / миссии / оборона»

1. **Верхнеуровневая логика-победитель — Romulus** как исполнимая военная
   система: экономически безопасная постройка, богатая таксономия
   классов/ролей, maintenance/refit/recycle, BG/defense zones/mines/storm
   evasion, локальные миссии и расовые ветки.
2. **Что берём из The Q точечно:**
   - **Глобальная оценка firepower/угроз** (`Planetary Firepower Check`:
     distance + relation, радиусы 3600/850/1650/3400, MEMO) как вход для
     приоритизации целей/обороны и распределения warships.
   - **Arming/readiness-правила:** цель торпед по hull
     `(memo[35]+memo[34])/2`, перераспределение торпед между своими с тем же
     `tube`, readiness check (половина/полная цель), догрузка supplies до
     `damage*5`, waypoint на ремонт/снабжение.
   - **Default Mission по firepower-порогу** и threat-gated fighters/
     defense/tech-пороги; threat-mark ≤830; **без случайных fcode
     ATT/NUK/mkt** до отдельного A/B.
   - **Расовые корпуса/квоты** (82/101, 39, 42, 64, 100/101/72/82) как
     policy-слой после проверки и A/B; не дублировать существующие ветки
     Romulus.
   - **Исправить мёртвую ветку атаки планет Romulus:** `aggressive` не
     присваивается (проверено grep); включить контролируемую агрессию/
     атаку планет при выгодном соотношении сил/приказе, используя
     Q-подобную оценку firepower/угроз; это отдельный патч с тестом/A/B.
3. **Что не берём:** host-side прямые правки боя/владения, непрозрачные
   scoring-helper'ы без подтверждения, случайный jitter/fcode, fallback
   enemy 6 без проверки, зависимость от непереносимых MEMO-меток.
4. **Формула модуля:** `флот = Romulus производство/роли/миссии/оборона +
   Q global firepower/threat layer + Q readiness/torp/supply rules +
   Q race-hull policy + Romulus planetary-attack fix`.

## 4. Дальше

Следующий модуль — **«Движение, топливо, маршруты и выбор целей»**
(waypoint/warp/route/fuel/intercept/retreat/evasion, hyperjump, tankers,
rescue, gravity/обход, целеуказание по расстоянию/топливу).
