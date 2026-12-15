# VGA Planets 3 / PHost: расовые особенности и стратегии

Интернет-исследование для проектирования ИИ-игрока (бота).
Дата: 2026-12-11. Метод: websearch + webfetch по FAQ, вики, гайдам и документации PHost.

---

## 0. Важное замечание о нумерации рас

В задании указано: 9 = Rebels, 10 = Robots, 11 = Colonies. Официальная нумерация
VGA Planets обратная:

- 9 = The Robotic Imperium (Robots)
- 10 = The Rebel Confederation (Rebels)
- 11 = The Missing Colonies of Man (Colonies)

Источники: список RST/TRN-файлов `player9.rst The Robots`, `player10.rst The Rebels`,
`player11.rst The Colonies`
(https://circus-maximus.com/vga-planets-faq/), официальный справочник
(https://thedickensfamily.net/Help/PlanetsMasterGuide_files/sheet003.html),
PHost: `Races 9,11 (Robot/Colony): Build Fighters`, `Race 10 (Rebel): Ground Attack`
(https://www.phost.de/phost4doc/missions.html).

Ниже расы идут по официальной нумерации; в заголовках отмечено, где задание
нумеровало иначе.

---

## 1. Источники (URL)

### Документация PHost / PlanetsCentral
- https://www.planetscentral.com/doc.cgi/phost-current/phost4-glo-racialabilities
- https://www.phost.de/phost4doc/rules.html
- https://www.phost.de/phost4doc/missions.html
- https://phost.de/phost4doc/config.html
- https://www.phost.de/phost4doc/new4.html

### Справочники и FAQ
- https://donovansvgap.com/newbie/races.htm (Donovan's, обзор рас)
- https://circus-maximus.com/the-reference/ (The Reference, C. Pirx)
- https://circus-maximus.com/vga-planets-faq/
- https://donovansvgap.com/help/friendlycodes.htm
- https://donovansvgap.com/help/hostorder.htm
- https://donovansvgap.com/help/minefields.htm
- https://donovansvgap.com/help/planets.htm
- https://donovansvgap.com/help/taxes.htm
- https://donovansvgap.com/help/buildships.htm
- https://donovansvgap.com/info/vgapqueue.htm
- https://help.planets.nu/host-order-commentary
- https://help.planets.nu/race-advantages
- https://help.planets.nu/adv-4x-mine-laying
- https://help.planets.nu/adv-fighter-mine-sweep
- https://help.planets.nu/adv-assimilation
- https://help.planets.nu/mis-super-spy
- https://help.planets.nu/mis-super-refit
- https://help.planets.nu/queue-pbp

### Вики
- https://vgaplanets.org/ (Cyborg, Colonies, Tow Capture, Rob Mission, Glory Device и др.)
- https://www.vgaplanets.org/index.php?title=Cyborg
- https://www.vgaplanets.org/index.php?title=Colonies
- https://vgaplanets.org/index.php?title=Tow_Capture
- https://vgaplanets.org/index.php/Rob_Mission
- https://www.vgaplanets.org/index.php?title=Glory_Device
- https://vgaplanets.org/index.php/The_Fascist_Empire

### Гайды и статьи
- https://www.gaming-strategy.com/computer-gaming/vga-planets/planets-races-overview/ (и подстраницы по расам)
- https://www.gaming-strategy.com/computer-gaming/vga-planets/tips-and-tricks/
- https://www.gaming-strategy.com/computer-gaming/vga-planets/ship-strategy/
- https://circus-maximus.com/strategy-the-birdmen-guide-to-the-galaxy/
- https://circus-maximus.com/strategy-classic-privateer-tactics/
- https://circus-maximus.com/strategy-the-privateer-treasury/
- https://circus-maximus.com/strategy-the-borg/
- https://circus-maximus.com/strategy-glittering-webs-a-guide-for-playing-the-crystals-in-vga-planets/
- https://circus-maximus.com/strategy-ruling-through-fear/
- https://circus-maximus.com/strategy-junipers-guide-to-fascists/
- https://circus-maximus.com/strategy-playing-the-federation-in-vga-planets/
- https://circus-maximus.com/strategy-the-lizards-guide-to-the-echo-cluster/
- https://circus-maximus.com/strategy-memoirs-of-rebel-high-commander/
- https://circus-maximus.com/strategy-the-lost-colonies-of-man/
- https://circus-maximus.com/cains-guide-to-playing-the-colonies/
- https://circus-maximus.com/strategy-distinctive-diodes-autarchs-guide-to-the-robots/
- https://circus-maximus.com/the-art-of-victory-playing-vga-planets-at-the-expert-level/
- https://www.donovansvgap.com/guides/... (гайды по каждой расе, см. ссылки в разделах)
- http://www.vgaplanets.de/tipps/wissemans-fighting-planets/ (Wisseman's Fighting Planets)
- https://tholianer.de/faq/rebel.html

---

## 2. Общие механики (кратко)

### 2.1 Порядок хода (Host Order)
Ключевые фазы, важные для расовых миссий
(https://donovansvgap.com/help/hostorder.htm, https://help.planets.nu/host-order-commentary):

1. Клонирование, лок тубуса, клоак, сенсорный скан / биoскан, первый деклоак Loki.
2. Super Spy Deluxe (смена friendly code) и ионный импульс.
3. Mission 9 расы в порядке ID корабля: Rob → Hiss → Build Fighters (`lfm`) →
   Self Repair (Cyborg) → Dark Sense.
4. Высадка груза и наземный бой, включая Imperial Assault.
5. Обмены корабль-корабль, `bum`, Gather, Alchemy.
6. Постановка обычных и web-мин.
7. Ионные бури, движение (сначала tow, потом обычное, потом intercept),
   Glory Device, Firecloud Chunnel.
8. Постройка/клонирование/Super Refit, Force Surrender.
9. Бой корабль-корабль, затем корабль-планета.
10. Pillage, Rebel Ground Attack, терраформинг, счастье, налоги, ассимиляция,
    рост населения, добыча минералов, вторая фаза постройки.

Вывод для бота: RGA и Pillage происходят ПОСЛЕ боя, значит их нельзя сделать на
планете, которую защищает корабль с PE/миссией Kill. Rob/Hiss/Dark Sense идут
рано и могут опередить другие действия по ID.

### 2.2 Friendly codes
Полный список: https://donovansvgap.com/help/friendlycodes.htm

Ключевые:
- `pop` — взорвать Glory Device вручную; `trg` — взрыв при наличии вражеского клоака.
- `msc` — scoop своей мины (нужен торпедный аппарат и миссия Mine Sweep).
- `mkt` — производить торпеды; `lfm` — загрузить минералы/припасы и строить
  истребители (Robots, Rebels, Colonies).
- `nbr` — не захватывать буксируемый корабль (Privateer, Crystal).
- `NTP` — не запускать истребители и не стрелять торпедами.
- `md1..md9`, `md0`, `mdh`, `mdq` — сколько торпед перевести в мины.
- `mi*` — ставить мины от имени другой расы.
- `bum` — планета отдаёт деньги кораблям; `mf#` — универсальный код минного поля.
- `ATT` / `NUK` — атака планетой кораблей с топливом / без топлива.
- `PB1..PB9` — приоритетная очередь постройки; `dmp` — слить детали со склада базы.

### 2.3 Минные поля и web-мины
- Обычные мины: попадание 1% за световой год (0,5% для клоака), урон зависит от
  массы; мины могут уничтожать мины, поле можно scoop/lay.
- Web-мины (Crystal): попадание 5% за ly для всех, урон 10% обычного, но
  обнуляют скорость и сжигают 50 kt топлива или 1/6 остатка (что больше);
  нахождение в поле перед ходом сжигает 25 kt за каждое поле.
  (https://donovansvgap.com/help/webmines.htm)
- Размер поля = корень из числа мин, максимум обычно 150 ly.
  Robots дают 4x мин за торпеду (https://help.planets.nu/adv-4x-mine-laying).

### 2.4 Лимит кораблей и Priority Build Points
- Максимум 500 кораблей. После 450 начинают работать PBP.
- PBP: 1 за каждые 100 kt уничтоженной массы в бою, 1 за рециклинг, 1 за
  активацию Glory Device; PBP не дают мины и бой с планетой.
  (https://donovansvgap.com/help/buildships.htm, https://help.planets.nu/queue-pbp)
- После лимита постройка идёт через priority queue (нужно >20 PBP) и обычную
  очередь; это определяет позднюю игру.

### 2.5 Экономика, налоги, счастье
- Налоги с нативов: `(кланы/100) * (taxlevel/10) * (government/5)`, множитель
  расы (у Federation 200%). Один клан нужен на 1 MC (у Federation на 2 MC).
- Счастье: формула зависит от населения, температуры, шахт/фабрик и налога;
  нативы не платят при счастье ≤30.
  (https://donovansvgap.com/help/taxes.htm, https://circus-maximus.com/the-reference/)
- Родные расы: Humanoid → hull tech 10; Siliconoid → torp tech 10; Amphibian →
  beam tech 10; Ghipsoldal → engine tech 10; Bovinoid → 1 supply на 100 кл;
  Reptilian → x2 добыча; Insectoid → x2 налоги; Avian → можно перетаксировать;
  Amorphous → едят колонистов, нельзя ассимилировать.
  (https://donovansvgap.com/help/planets.htm)

### 2.6 Прочие общие понятия
- Гиперпрыжок: 350 ly, только конкретными кораблями и кодом `HYP`.
- Chunnel: 50–5000 ly, нужны два Firecloud с ≥50 kt топлива.
- Tow capture: захват корабля без топлива (Privateer/Crystal), можно отключить `nbr`.
- Клоак: настраиваемый шанс отказа, Loki деклоачит, ионная буря запрещает
  клоак большинству (https://donovansvgap.com/help/cloak.htm).
- Defense posts: 20/26 и более могут скрывать планету от сканирования (кроме
  Dark Sense), см. гайды Crystal/Lizard.

---

## 3. Расы 1–11

### 3.1 Раса 1: Solar Federation (The Feds)

**Способности**
- Налоги 200% (Fed taxrate 200) (https://donovansvgap.com/help/taxes.htm,
  https://circus-maximus.com/the-reference/).
- Добыча минералов 70% (https://www.phost.de/phost4doc/rules.html).
- Super Refit (mission 9): заменяет двигатели, лучевое и торпедное вооружение на
  более высокотехнологичное из склада базы; пополняет экипаж; выполняется по ID,
  до движения; можно ставить неполный комплект через `refit` в v4.0h.
  (https://www.phost.de/phost4doc/missions.html, https://donovansvgap.com/help/refit.htm)
- Crew bonus: корабль считается на 50 kt массивнее, у carrier +3 fighter bay,
  оружие работает до полного уничтожения, щиты восстанавливаются на 25% между
  боями (https://www.phost.de/phost4doc/rules.html, The Reference).
- Может строить терраформеры и биoсканер.

**Стратегия**
- Экономическая раса: максимизировать нативов и базы, затем производить много кораблей.
- Строить «пустые корпуса» с дешёвыми двигателями и позже делать Super Refit;
  особенно выгодно после лимита кораблей (https://donovansvgap.com/guides/feds.htm,
  https://circus-maximus.com/strategy-playing-the-federation-in-vga-planets/).
- Использовать Nocturne/Nebula/Missouri как «вооружённые транспортники»
  (http://www.vgaplanets.de/tipps/wissemans-fighting-planets/).
- Nova — хороший линкор, но в одиночку проигрывает большому carrier; водить пачками.
- Super Refit можно предлагать союзникам как услугу.

**Слабости**
- Нет собственного сверхтяжёлого корабля; крупные корабли слабее, чем у других.
- 70% добычи минералов.
- Нужно много денег и координации, чтобы реализовать refit.

---

### 3.2 Раса 2: Lizard Alliance (Lizards / Gorns)

**Способности**
- Корабли выдерживают 150% урона (https://www.phost.de/phost4doc/rules.html;
  The Reference уточняет: бонус только для экипажей-ящеров).
- Наземная атака 30:1 по умолчанию в PHost (`GroundKillFactor`); в старых
  источниках 20:1, в классике встречается 10:1 (https://www.phost.de/phost4doc/rules.html,
  https://circus-maximus.com/the-reference/, https://www.gaming-strategy.com/computer-gaming/vga-planets/planets-races-overview/the-lizards/).
- Добыча 200% (https://www.phost.de/phost4doc/rules.html).
- Hiss (mission 9): +5 счастья (HConfig) нативам и колонистам за каждый корабль с
  лучами и топливом; срабатывает до налогов (https://donovansvgap.com/help/hiss.htm).
- Клоаки, Loki (деклаок), терраформер (охлаждение).
- Сильная наземная оборона: defense factor 10 в PHost, поэтому 20 DP дают +1 к фактору
  (https://www.phost.de/phost4doc/rules.html, https://donovansvgap.com/guides/lslizards.htm).

**Стратегия**
- Ранняя агрессия: ящеры слабеют к поздней игре, нужно побеждать до появления тяжелых carrier'ов
  (https://circus-maximus.com/strategy-the-lizards-guide-to-the-echo-cluster/).
- Hiss-корабли на нативных планетах позволяют держать налог 30–40% без бунта.
- LCC с кланами захватывает планеты и базы целиком: при 30:1 достаточно ~501 клана
  против 1 млн колонистов (http://www.vgaplanets.de/tipps/wissemans-fighting-planets/).
- T-Rex пачками, Madonzilla против carrier'ов; LCC для ground attack и мин.
- Старт: 2 LCC, клоакаясь в открытом космосе, искать соседей; второй starbase для hiss.

**Слабости**
- Самый слабый линкор (T-Rex) и посредственный carrier (Madonzilla).
- Дорогие истребители.
- Ионные бури убивают hiss-флот (у hiss нет ion experience).
- Поздняя игра слабая.

---

### 3.3 Раса 3: Empire of the Birds (Birdmen / Romulans)

**Способности**
- Super Spy (mission 9): после движения даёт структуры, ресурсы, минералы,
  friendly code планеты; есть шанс раскрытия шпионов
  (https://www.phost.de/phost4doc/missions.html).
- Super Spy Deluxe: до движения каждый корабль-шпион даёт 20% шанс сменить FC
  планеты на FC корабля с наименьшим ID; 5 кораблей = 100%; отключается FC,
  начинающимся с `x`/`X`; ионный импульс 20% при ≥30 DP (100% при смене на `mfX`),
  уничтожает 10 DP и деклоачит всех в орбите.
- Много клоаков, включая advanced cloaking.
- Вооружённые корабли без топлива иммунны к NUK (https://www.phost.de/phost4doc/rules.html).
- Super Spy-корабли иммунны к force surrender; Resolute и Dark Wing не тратят топливо
  на клоак (но нужно ≥1 kt для запуска).

**Стратегия**
- Стелс и информация, избегать боя. Ранняя экспансия клоаками.
- 5 кораблей для гарантированной смены FC; менять код на `mfX`, чтобы управлять
  минными полями, или на код, позволяющий снять деньги/груз с планеты.
- Resolute хорош в бою против средних кораблей; Dark Wing — единственный
  клоакающий дредноут; волчьи стаи.
- `x`-префикс FC, если не нужна смена кода: иначе риск ионного импульса.
  (https://donovansvgap.com/help/superspy.htm, https://donovansvgap.com/guides/lsbirds.htm)

**Слабости**
- Дорогие крупные корабли, слабая экономика.
- Шанс отказа клоака настраивается; высокий процент опасен.
- Super Spy может невольно предупредить врага и деклоачить корабль.

---

### 3.4 Раса 4: Fascist Empire (Klingons; ныне Fury/Hordes)

**Способности**
- Pillage (mission 9): убивает 20% нативов + 120 кланов и 20% колонистов + 20 кланов,
  даёт по 1 MC и 1 supply за каждые 100 кланов (нативы+колонисты), забирает деньги и
  припасы на корабль, счастье −10; один корабль на планету за ход.
  (https://donovansvgap.com/help/pillage.htm)
- Glory Device: Nefarious и Saber. Активация `pop` вручную или `trg` при вражеском
  клоаке; урон = одно попадание мины всем кораблям; дружественный splash 10–20%.
  Над чужой планетой убивает население и структуры.
  (https://www.vgaplanets.org/index.php?title=Glory_Device)
- Иммунитет кораблей к атаке планеты/базы (ATT/NUK)
  (https://www.phost.de/phost4doc/rules.html, https://vgaplanets.org/index.php/The_Fascist_Empire).
- Наземная атака 15:1, оборона 5:1 в PHost (классика/вики может указывать 10:1).
- 60 кланов на пустынных планетах (https://www.phost.de/phost4doc/rules.html).
- 3 клоака, много кораблей с 10 лучами; в NuHost/Planets.nu — двойная перезарядка лучей.

**Стратегия**
- Рейдерство и подрыв экономики: Pillage, перехват фрейтеров, блокада тыла.
- D7 для клоакающей экспансии: сеять кланы, грабить, строить торпеды кодом `mkt`.
- Glory Device пачки (Hull 6, Engine 1, X-Rays) буксировать к бою; «tow and kill»:
  D7 утаскивает цель к Victorious с Glory-кораблями.
- Захват баз: несколько ходов Pillage, потом высадка кланов.
  (https://circus-maximus.com/strategy-junipers-guide-to-fascists/, https://donovansvgap.com/newbie/fascists.htm)

**Слабости**
- Victoriuos — слабый линкор; нет сильного carrier'а.
- Дорогие истребители; нужен флот, а не одиночки.
- Если host разрешает планетам атаковать фaштистов, Pillage становится слабее.

---

### 3.5 Раса 5: Privateer Bands (Pirates / Orions)

**Способности**
- Rob Ship (mission 9): крадёт топливо, затем груз; жертвы по ID; выполняется
  до движения; корабль при этом деклоачится; есть 1% шанс провала в некоторых версиях.
  (https://www.phost.de/phost4doc/missions.html, https://vgaplanets.org/index.php/Rob_Mission)
- Захват кораблей буксировкой: захват корабля без топлива, можно `nbr` отключить.
  (https://vgaplanets.org/index.php?title=Tow_Capture)
- Лучи в 3 раза эффективнее против экипажа — можно захватывать корабли, а не уничтожать.
- Гравитационные ускорители на части кораблей (2x скорость).
- Не могут клонировать корабли.
- Несколько клоаков.

**Стратегия**
- «Don't fight – ROB»: MBR-пачки, отнимать топливо, затем буксировать и захватывать.
- «Snatch & Run»: несколько кораблей грабят цель досуха, другой в тот же ход утаскивает.
- Засады у планет, а не в открытом космосе (intercept нельзя держать в клоаке).
- `NTP` при захвате фрейтера: торпеды не будут добивать цель, лучи снимут щиты и экипаж.
- «Пиратское гнездо»: дешёвые BR4 с ROB и MBR на вероятных маршрутах врага.
  (https://circus-maximus.com/strategy-classic-privateer-tactics/, https://donovansvgap.com/guides/privateer2.htm)

**Слабости**
- Очень слабые собственные боевые корабли.
- Все знают про Rob и охотятся на Privateer.
- Минные поля и отказ клоака смертельны.
- Rob не различает своих и чужих: может обобрать союзника.

---

### 3.6 Раса 6: Cyborg (Borg)

**Способности**
- Assimilation: каждый клан Cyborg ассимилирует 1 клан нативов за ход; Amorphous
  иммунны; налог с нативов максимум 20%.
  (https://help.planets.nu/adv-assimilation)
- Self Repair (mission 9): до 10 единиц урона за ход, скорость становится 0
  (https://www.phost.de/phost4doc/missions.html).
- Chunnel: Firecloud у обоих концов, каждому ≥50 kt топлива, не буксируемы;
  переносит корабли в той же точке на 50–5000 ly; прибытие со снятыми щитами и
  незаряженными лучами; нужны 3 Firecloud для двусторонней сети.
  (https://donovansvgap.com/guides/borgnoysh.htm, https://circus-maximus.com/strategy-the-borg/)
- Гиперпрыгающий probe (350 ly).
- Кубические корабли: Annihilation (BB) и Biocide (carrier), одни из сильнейших.
- Собирают debris после уничтожения врага (https://www.phost.de/phost4doc/rules.html).

**Стратегия**
- Быстрая экспансия probe'ами (малые десанты 2 клана/1 supply или «dump and wait»),
  затем LDSF и экономика (https://www.donovansvgap.com/guides/cyborg.htm).
- Не строить кубы слишком рано: инфраструктура важнее.
- Firecloud в каждом starbase; chunnel для логистики и переброса флотов.
- Поздняя игра: ассимилированные миры дают 300+ фабрик/шахт, доминирование.
- Держать Firecloud в секрете: их захват врагом смертельно опасен.

**Слабости**
- Средние корабли очень слабые («cannonfodder»).
- Кубы дорогие, экономика требует минералов и денег.
- Медленный старт, все соседи объединяются против Cyborg.
- Chunnel требует топлива и незанятых концов.

---

### 3.7 Раса 7: Crystal Confederation (Tholians / Crystals)

**Способности**
- Web Mines: 5% попадания за ly для всех, урон 10% обычного, обнуление скорости,
  сжигание топлива; 25 kt за каждое поле перед ходом; Crystals иммунны.
  (https://donovansvgap.com/help/webmines.htm)
- Захват кораблей буксировкой, как у Privateer; не могут клонировать.
- Предпочитают жару/пустыню: формулы счастья для Crystals считаются от 100°C
  (https://donovansvgap.com/info/infolist32.htm); терраформер нагревает планету до 100.
- Большие грузовые отсеки под торпеды.

**Стратегия**
- Экономика прежде всего, скрытность в начале; web-поля после.
- Много маленьких перекрывающихся полей: каждое поле сжигает 25 kt, а не одно большое.
- Двигать поля: scoop одним кораблём, lay другим.
- Ловить обездвиженные корабли и буксировать к себе; вести «медленную войну».
- Не ставить поля только вокруг важных планет: это карта «вот мои сокровища».
  (https://circus-maximus.com/strategy-glittering-webs-a-guide-for-playing-the-crystals-in-vga-planets/, https://www.gaming-strategy.com/computer-gaming/vga-planets/planets-races-overview/the-crystal-people/)

**Слабости**
- Слабые малые и средние корабли, легко захватываются.
- Огромные расходы на web-мины и топливо.
- Медленный старт; большие carrier'ы врага опасны.

---

### 3.8 Раса 8: Evil Empire (Galactic Empire / Klingon-like)

**Способности**
- Dark Sense (mission 9): по всем планетам в радиусе (по умолчанию 200 ly;
  The Reference пишет 400 ly — настраивается) сообщает владельца, минералы, деньги,
  наличие базы. Не находит Rebels; это не биoсканер.
  (https://donovansvgap.com/help/darksense.htm, https://www.phost.de/phost4doc/missions.html)
- Super Star Destroyer: Imperial Assault — 10 кланов захватывают планету и starbase,
  если корабль не повреждён.
- Бесплатные истребители на starbase (5 за ход по умолчанию).
- PL21 probe с гиперпрыжком.
- Gorbie — самый тяжёлый carrier (10 лучей).
- Клонирование захваченных кораблей за 2x цену.
- Только один торпедный корабль (Star Frigate).

**Стратегия**
- Терпение и дипломатия до mid-game; много баз, чтобы кормить Gorbie истребителями.
- Probes для Dark Sense и «слушающих» колоний на чужих мирах; гиперпрыжок.
- SSD-рейды: втащить клоака к планете, высадить 10 кланов, уйти на другую планету
  с PE в тот же ход. Можно брать базу без боя.
- Покупать истребители, даже когда есть «бесплатные»: в нужный момент их не хватит.
- Клонировать захваченных клоаков/MBR/Firecloud; особенно до лимита.
  (https://www.donovansvgap.com/guides/empirefear.htm, https://www.donovansvgap.com/guides/empiremag.htm)

**Слабости**
- Слабая ранняя игра, очень дорогие и тяжёлые корабли.
- Один торпедный корабль → сложно ставить мины.
- Зависит от истребителей, топлива и логистики.
- Нужны союзники/дипломатия до поздней игры.

---

### 3.9 Раса 9: Robotic Imperium (Robots; в задании назван Rebels)

**Способности**
- 4x мин за торпеду (https://help.planets.nu/adv-4x-mine-laying).
- Build Fighters в космосе: 3 Tri, 2 Moly, 5 supplies за истребитель, код `lfm`
  (https://www.phost.de/phost4doc/missions.html).
- Bioscanner на Pawn (https://donovansvgap.com/help/planets.htm? / гайд).
- Клонирование кораблей.
- 60 кланов на пустынных планетах.
- Мощные carrier'ы: Instrumentality, Automa, Golem.
- Единственный торпедный корабль — Cat's Paw.

**Стратегия**
- Экономист: нужны деньги и особенно Duranium; корабли дорогие.
- Cat's Paw ставить большие минные поля (4x дешевле), прикрывать периметр.
- Ранний Instrumentality (tech 6, 7 bays) решает; поздний Golem.
- Q-Tanker и другие carrier'ы как «фабрики истребителей».
- Двигать свои поля кодом `msc`.
  (https://circus-maximus.com/strategy-distinctive-diodes-autarchs-guide-to-the-robots/, https://www.donovansvgap.com/guides/robotdj.htm)

**Слабости**
- Огромный расход Duranium, дорогие тяжёлые корабли.
- Только один минзаг (Cat's Paw), и он слабый боевой корабль.
- Медленные тяжёлые корабли, нужна логистика топлива.

---

### 3.10 Раса 10: Rebel Confederation (Rebels; в задании назван Robots)

**Способности**
- Rebel Ground Attack (RGA): уничтожает 30% денег, 40% supplies, 20% defense posts,
  60% шахт, 30% фабрик, убивает 20% колонистов; счастье колонистов −60,
  нативов +30; один RGA на планету; после боя; может быть на своей/союзной планете.
  (https://donovansvgap.com/help/rga.htm)
- Корабли не атакуются планетой (https://www.phost.de/phost4doc/rules.html).
- Falcon — гиперпрыгающий корабль.
- Максимум 9 млн колонистов, выживают на льду, 60 кланов на пустыне.
- Carrier'ы автоматически строят истребители из груза (service robots).
- Dark Sense не находит Rebels.
- Могут клонировать корабли (https://www.vgaplanets.de/die-11-rassen/).

**Стратегия**
- Быстрая экспансия Falcon'ами, затем экономика.
- RGA экономики врага; Falcon HYP-RGA.
- Self-RGA: поднять счастье нативов на 30, затем снова таксировать; держать
  колонистов на фрейтере, пока планета RGA'ется.
  (https://www.gaming-strategy.com/computer-gaming/vga-planets/planets-races-overview/the-rebel-alliance/)
- Rush carrier и мелкие Patriot-стаи.
- В бою ставить RGA-корабль первым в боевом порядке, чтобы он сработал до боя с планетой.

**Слабости**
- Нет хороших средних кораблей.
- RGA после боя: нужен корабль в орбите, иначе не сработает.
- Тяжёлый флот слабоват; RGA не даёт прямой победы.

---

### 3.11 Раса 11: Missing Colonies of Man (Colonies)

**Способности**
- Истребители тралят мины: 100 ly от carrier, не тралят web-мины; могут тралить в ионной буре.
  Количество мин на истребитель зависит от версии: классика/документация говорит
  меньше, Planets.nu — 20 на поле на истребитель
  (https://help.planets.nu/adv-fighter-mine-sweep, https://donovansvgap.com/guides/colonies.htm).
- Build Fighters в космосе (как Robots/Rebels).
- Cobol ramscoop: производит топливо (кроме небулы), биoсканер 20%.
- Aries alchemy ship.
- Virgo Battlestar — один из лучших тяжёлых carrier'ов, дешёвый по минералам.
- 60 кланов на ледяных планетах.

**Стратегия**
- Экономика и топливная независимость; Virgo + Cobol как самостоятельная боевая группа.
- Дальнее траление мин перед флотом (100 ly) — уникальная поддержка союзников.
- Gemini с кодом `lfm` как фабрика истребителей у бовиноидного мира.
- Patriot-рои: не летать кучей, атаковать несколько планет; избегать сильных точек.
- Оставлять корабли на Minesweep постоянно: траление идёт до «mines destroy mines».
  (https://circus-maximus.com/strategy-the-lost-colonies-of-man/, https://circus-maximus.com/cains-guide-to-playing-the-colonies/)

**Слабости**
- Нет способа захватывать starbase (кроме обычного боя/наземной атаки).
- Нет защиты от клоакеров, кроме обычных минных полей.
- Истребители требуют Tri/Moly; экономика минералов напряжённая.
- Fighter minesweep почти бесполезен против Crystal web-мин.

---

## 4. Сводная таблица «раса → стиль игры»

| # | Раса | Стиль игры | Ключевой ресурс / козырь | Главная слабость |
|---|------|------------|--------------------------|------------------|
| 1 | Solar Federation | Экономика + модернизация; поздняя игра | 200% налоги, Super Refit | Нет сверхтяжёлого корабля, 70% добычи |
| 2 | Lizard Alliance | Ранняя агрессия + наземный захват | 30:1 наземная атака, Hiss, 200% добыча | Слабый линкор, поздний упадок |
| 3 | Empire of the Birds | Стелс, разведка, точечные удары | Super Spy + клоаки | Дорогие тяжёлые корабли, слабая экономика |
| 4 | Fascist Empire | Рейды, грабёж, террор | Pillage, Glory Device, иммунитет к планетам | Слабый линкор, мало carrier'ов |
| 5 | Privateer Bands | Захват кораблей, пиратство | Rob + tow capture + 3x лучи против экипажа | Слабые боевые корабли |
| 6 | Cyborg | Экспансия → логистика → поздний доминион | Ассимиляция, Chunnel, кубы | Слабые средние корабли, медленный старт |
| 7 | Crystal Confederation | Оборона, контроль пространства, захват | Web mines + tow capture | Слабые корабли, дорогие мины |
| 8 | Evil Empire | Дипломатия → тяжёлый удар | Dark Sense, SSD, Gorbie | Слабый старт, дорогие тяжёлые корабли |
| 9 | Robotic Imperium | Минные поля + carrier'ы | 4x мины, истребители в космосе | Duranium, один минзаг |
| 10 | Rebel Confederation | Экономическая война, саботаж | RGA, Falcon HYP, автоистребители | Нет хороших средних кораблей |
| 11 | Missing Colonies of Man | Дальнее траление + carrier'ы | Fighter minesweep 100 ly, ramscoop | Нет захвата баз и защиты от клоака |

---

## 5. Топ-10 интересных трюков и идей (с источниками)

1. **Super Refit после лимита кораблей.** Fed строит «пустые» корпуса с дешёвыми
   двигателями, после лимита переоборудует их в боевые; `dmp` возвращает старые
   детали. Ещё сильнее: дешёвый клон Gorbie без оружия, потом refit.
   (https://circus-maximus.com/strategy-playing-the-federation-in-vga-planets/,
   https://donovansvgap.com/help/refit.htm)

2. **Hiss + перенапряжение налогов.** 4–6 hiss-кораблей позволяют держать налог
   30–40% без бунта; счастье планеты держат около 70, а не 100.
   (https://donovansvgap.com/help/hiss.htm, https://donovansvgap.com/guides/lslizards.htm)

3. **Захват starbase наземной атакой.** Lizard LCC с кланами (30:1) берёт базу
   целой: 501 клан против 1 млн колонистов; затем можно использовать технологии
   и оборону базы.
   (http://www.vgaplanets.de/tipps/wissemans-fighting-planets/, https://donovansvgap.com/guides/lslizards.htm)

4. **Пять Bird-Spy'ев = 100% смена friendly code.** Можно сменить код на код
   корабля и одновременно снять деньги/груз или поставить `mfX` для управления
   чужими минными полями. `x`-префикс отключает Deluxe; ионный импульс может
   деклоачить шпионов.
   (https://donovansvgap.com/help/superspy.htm,
   https://www.phost.de/phost4doc/missions.html)

5. **Privateer «Snatch & Run».** Несколько MBR грабят топливо цели досуха, а
   другой корабль в тот же ход буксирует цель домой. `NTP` отключает торпеды при
   захвате фрейтера.
   (https://donovansvgap.com/guides/privateer2.htm,
   https://circus-maximus.com/strategy-classic-privateer-tactics/)

6. **Chunnel-сеть Cyborg.** Три Firecloud'а дают двусторонний маршрут; Firecloud
   у каждой базы нужен даже в мирное время. «Frycutus maneuver»: заманить врага к
   Firecloud, в тот же ход chunnel'ить его на другой конец, где стоят корабли с
   полными щитами. «Crash Chunnel»: врезаться в web-поле, чтобы обнулить скорость,
   и chunnel'нуть тральщики в центр поля.
   (https://www.gaming-strategy.com/computer-gaming/vga-planets/tips-and-tricks/,
   https://circus-maximus.com/strategy-the-borg/, https://donovansvgap.com/guides/borgnoysh.htm)

7. **Crystal: перекрывающиеся маленькие web-поля.** Каждое поле сжигает 25 kt
   за ход; несколько полей быстро обездвиживают флот. Поля можно «двигать»
   scoop+lay, а постановка поля вокруг чужой планеты выявляет скрытый корабль.
   (https://donovansvgap.com/help/webmines.htm,
   https://circus-maximus.com/strategy-glittering-webs-a-guide-for-playing-the-crystals-in-vga-planets/)

8. **SSD Imperial Assault.** Неповреждённый Super Star Destroyer высаживает
   10 кланов и захватывает планету вместе со starbase. Трюк с клоаком:
   подтащить его к планете, высадить кланы, а следующим ходом уйти к другой
   планете с PE.
   (https://donovansvgap.com/guides/empiremag.htm,
   https://www.donovansvgap.com/guides/empirefear.htm)

9. **Robots: минное поле как оружие и логистика.** 4x мины за торпеду + `msc`
   для переноса поля; Q-Tanker/Instrumentality как фабрики истребителей (`lfm`).
   (https://help.planets.nu/adv-4x-mine-laying,
   https://www.donovansvgap.com/guides/robotdj.htm)

10. **Rebels: self-RGA для налогов.** Сделать RGA на своей планете: нативы получают
    +30 счастья, колонистов можно на время убрать. Повторять каждые 7–10 ходов;
    доход с нативов заметно растёт. В бою RGA-корабль ставить первым.
    (https://www.gaming-strategy.com/computer-gaming/vga-planets/planets-races-overview/the-rebel-alliance/,
    https://circus-maximus.com/strategy-memoirs-of-rebel-high-commander/)

**Бонус: Colonies.** Virgo + Cobol = автономная группа с бесконечным топливом и
дальним тралением мин (100 ly). Gemini с `lfm` на бовиноидном мире — бесплатная
фабрика истребителей.
(https://circus-maximus.com/cains-guide-to-playing-the-colonies/)

**Бонус: Fascists.** Pillage + высадка 1 клана позволяет грабить планету, даже если
на ней нет своих колонистов; само-пиллаж на бедных правительствах даёт деньги.
(https://circus-maximus.com/strategy-junipers-guide-to-fascists/)

---

## 6. Что осталось непроверенным / где источники противоречат

1. **Нумерация 9/10/11.** Задание: 9 Rebels, 10 Robots. Официальные RST/TRN и PHost:
   9 Robots, 10 Rebels, 11 Colonies. В отчёте использована официальная нумерация.
   (https://circus-maximus.com/vga-planets-faq/, https://www.phost.de/phost4doc/missions.html)

2. **Наземная атака Lizards.** PHost по умолчанию 30:1; The Reference и старые FAQ
   говорят 20:1; в некоторых описаниях классики 10:1. Значение настраивается
   `GroundKillFactor`.

3. **Наземная атака Fascists.** PHost rules: 15:1 атака и 5:1 оборона; вики:The
   Fascist Empire говорит 15:1/5:1; старые гайды иногда 10:1. Настраивается.

4. **Dark Sense радиус.** Donovan: 200 ly по умолчанию; The Reference: 400 ly.
   Вероятно, разные версии host/PHost или настройки `DarkSenseRange`.

5. **Fighter mine sweep у Colonies.** Классическая документация: 4 мины на
   истребитель (или меньше), Planets.nu: 20 мин на поле на истребитель.
   Зависит от host (классика / NuHost / PHost) и версии.

6. **Порядок груза при Rob.** PHost mission: Neutronium, Tritanium, Duranium,
   Molybdenum, Colonists, Supplies, Money. Вики Rob Mission: Molybdenum, Tritanium,
   Duranium, Supplies, Colonists. Это разные версии/документации; для бота нужно
   брать конкретную версию хоста.

7. **Шанс попадания web-мины.** Donovan и гайд Crystal: 5% за ly. Для обычных мин
   1% (0,5% клоак). Некоторые описания путают проценты; 5% подтверждается двумя
   независимыми источниками, но может быть host-config.

8. **Lizard 150% урона.** PHost rules говорят про «их корабли», The Reference
   уточняет «только с экипажем-ящерами». Для захваченного корабля поведение может
   отличаться.

9. **PHost vs Host vs NuHost.** Почти все числа (налоги, добыча, наземные бонусы,
   web-мины, клоак, бесплатные истребители) конфигурируются. В PHost можно
   переназначить `PlayerRace` и `PlayerSpecialMission`, поэтому «раса» в конкретной
   игре может не совпадать с классической. Для бота нужно читать HConfig/конфиг
   конкретного хоста, а не полагаться на дефолты.

10. **Free fighters у Empire.** По умолчанию 5 за ход на базу; в некоторых играх
    хост ставит 10. Точное число нужно брать из конфигурации.

11. **Информация о точных формулах боя и урона.** Часть деталей (Glory Device,
    порядок боя, tow capture) описана в вики и Planets.nu, но не в официальном
    руководстве; это реконструкция сообщества, возможны неточности.
