# C. PHost 4.1: семантика ship-list'ов (по официальной документации)

**Источник:** PHost 4.1h, официальная документация `/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML/*.html` (последнее обновление страниц — 31 May 2015).
**Режим:** только чтение; отчёт является единственным артефактом.
**Метод:** HTML-страницы конвертированы в текст (`html2text`), затем прочитаны и процитированы. Ссылки в отчёте даны в виде `файл.html#якорь → Название раздела`; цитаты приведены дословно на английском, пояснения — по-русски. Переносы строк в цитатах склеены.

---

## 1. Что такое ship list и из чего он состоит

### 1.1 Определение

> «The list of ship types, weapons and engines available in the game. The choice of the ship list largely affects gameplay. There exist various ship lists trying to fix problems with the original list; some others just want to be different.»
> — `glossary.html#shiplist` → **Ship List**

Ключевое следствие: ship list — это не один файл, а **набор файлов**, определяющих корпуса, оружие, двигатели и то, кто что может строить.

### 1.2 Канонический состав ship list

> «A ship list consists of the following files:
> • hullspec.dat: all the ship types in the game (105).
> • truehull.dat: assigns to each player the hulls he can build (up to 20 types per player).
> • engspec.dat: the engine definitions (9).
> • beamspec.dat: the beam weapons (10).
> • torpspec.dat: the torpedoes and launchers (10).
> • shiplist.txt (optional): configuration and ship_function_settings.»
> — `glossary.html#shiplist` → **Ship List**

Итого:

| Файл | Что задаёт | Лимит по документации |
|---|---|---|
| `hullspec.dat` | типы кораблей (корпуса) | 105 |
| `truehull.dat` | какие корпуса может строить каждый игрок | до 20 типов на игрока |
| `engspec.dat` | двигатели | 9 |
| `beamspec.dat` | лучевое оружие | 10 |
| `torpspec.dat` | торпеды и пусковые установки | 10 |
| `shiplist.txt` | конфигурация и настройки ship functions | — (опционален) |

Те же пять бинарных файлов перечислены в `hosting.html#altlist` → **Special Maps and Ship Lists** как «Files affected»:

> «• hullspec.dat: starship hulls
> • engspec.dat: engines
> • beamspec.dat: beam weapons
> • torpspec.dat: torpedoes
> • truehull.dat: hull/player assignments
> • race.nm: race names
> • planet.nm: planet names
> • xyplan.dat: planet locations»

`race.nm`, `planet.nm`, `xyplan.dat` не входят в ship list по глоссарию, но лежат в том же наборе игровых данных и ищутся там же.

### 1.3 Где PHost ищет эти файлы

- `pconfig.src` и `shiplist.txt`:
  > «Both files are plain-text files. PHost looks for them in the game directory only.»
  > — `config.html#pconfig-fmt` → **The Configuration Files**

- Бинарные файлы ship list'а и `hullfunc.txt`:
  > «When looking for these files, PHost first looks into the game directory and, if they are not there, in the root directory.»
  > — `hosting.html#altlist` → **Special Maps and Ship Lists**

  > «PHost looks for this file first in the game directory, then in the root directory.»
  > — `hullfunc.html#format` → **Setting up Hull Functions** (про `hullfunc.txt`)

- Определения каталогов:
  > «Game Directory: The directory containing the game-specific files. […] Host Side: The directory in which hosting happens.»
  > — `glossary.html#gamedir` → **Game Directory**

  > «Root Directory: The directory containing the never-changing game files, such as programs, help files, and the standard ship list and starchart.»
  > — `glossary.html#rootdir` → **Root Directory**

  > «Most Planets programs look for the ship_list and starchart files in the game directory first, then in the root_directory. In games with non-standard ship lists or maps, you can thus just copy the relevant files into the game directory. One notable exception is DOS Planets which only looks for these files in the root directory.»
  > — `glossary.html#gamedir` → **Game Directory**

**Вывод:** `shiplist.txt` кладётся только в каталог игры; `.DAT`-файлы и `hullfunc.txt` можно держать в корневом каталоге и переиспользовать между играми.

### 1.4 PList, «Tim list» и альтернативные списки

> «PList: A Ship List designed especially for PHost and Alternate Combat.»
> — `glossary.html#plist` → **PList**

> «Alternate Combat: An (optional) combat ruleset offered by PHost. Differs from the original ruleset in that it the impact of weapons is computed way different. Alternative Combat should only be played with shiplists designed for it.»
> — `glossary.html#ac` → **Alternate Combat**

> «If you're using a standard ship list (Tim's list, or PList), chances are your host uses the recommended file from the PHost distribution.»
> — `faq.html#pvcrwarnings` → **PVCR displays lots of warnings about missing parameters…**

> «PHost does not contain a ship_list or starchart (i.e. the game universe definition). You can use the definition supplied with VGA Planets, or one of the many redesigns, such as PList.»
> — `readme.html` → **What PHost is not** (раздел «About PHost»)

> «A new kind of weapon introduced in PHost 4.0 and first used in PList 3.0.»
> — `glossary.html#deathray` → **Death Ray**

> «The PHost sample configuration files come pre-configured with experience configuration for four experience levels, for the standard ship list and for the PList.»
> — `config.html#exp` → **Experience**

**Вывод:** «Tim list» = стандартный список из VGA Planets, PList = альтернативный список, специально сделанный под PHost и Alternate Combat. PHost сам ship list не содержит.

---

## 2. `shiplist.txt`

### 2.1 Роль и место в конфигурации

> «PHost reads two configuration files: pconfig.src and shiplist.txt. These files are intended to contain the game-specific parameters and the ship-list specific parameters, respectively.»
> — `config.html#pconfig-fmt` → **The Configuration Files**

> «**shiplist.txt:** This file contains the ship-list-specific hosting parameters and the special ship abilities. It must contain correct section delimiters. For backward compatibility, PHost looks for a file hullfunc.txt with ship ability definitions in the game or root directory when this file does not exist.»
> — `config.html#shiplist` → **shiplist.txt & pconfig.src**

> «The decision which parameter goes where (pconfig.src or shiplist.txt) is arbitrary, but most likely, the ship-list-specific part will contain the combat settings.»
> — `config.html#shiplist` → **shiplist.txt & pconfig.src**

> «Configuration: PHost does not come with a "HConfig" program. Instead, PHost uses the plain-text file pconfig.src (and shiplist.txt) to define game parameters.»
> — `diffs.html#hosting` → **Hosting Differences**

> «Ship-list specific parts can be separated out into a separate file that goes with the ship list.»
> — `new4.html#config` → **Hosting Changes / Configuration Cleaned Up**

`shiplist.txt` — это **часть ship list'а**, а не только конфигурация хоста:

> «For PVCR displays lots of warnings about missing parameters, although I have the correct pconfig.src! […] Since version 4.0, the game configuration is split into two parts:
> • pconfig.src contains the game configuration.
> • shiplist.txt contains ship-list specific information. It belongs to the same set of files as hullspec.dat, torpspec.dat, and so on.
> Since people's habits are hard to change, most hosts include only the first file in the game's player files, although the second one should belong there as well. You must install a copy of the correct file before PVCR works correctly.»
> — `faq.html#pvcrwarnings` → **PVCR displays lots of warnings…**

> «Note 2: Before bugging us "why did you complicate matters by requiring two config files", consider that shiplist.txt is actually part of the ship list, and ideally it should be delivered with it. Like you have to install hullspec.dat, beamspec.dat and friends before starting a game, you also have to install shiplist.txt.»
> — `faq.html#pvcrwarnings` → **PVCR displays lots of warnings…**

### 2.2 Формат и секции

> «The files are structured in sections, where each section contains a series of assignments. Comments can be included almost anywhere by using the character # (number sign): everything from the # up to the end of the line is ignored. Blank lines are ignored as well. Case is ignored.»
> — `config.html#pconfig-fmt` → **The Configuration Files**

> «A section is started with a line
> `% section`
> PHost expects its configuration in section PHost (and PCONTROL for the PCONTROL settings). For example,
> `# Everything below this line will be interpreted by PHost`
> `% PHost`
> Add-ons can use other sections.»
> — `config.html#pconfig-fmt` → **Sections**

Для hull functions внутри `shiplist.txt` используется отдельная секция:

> «(v4.0:) Alternatively, hull functions can be set up in the section hullfunc of the file shiplist.txt, using the same format as described here.»
> — `hullfunc.html#format` → **Setting up Hull Functions**

Формат присваиваний и типы значений:

> «The basic format of an assignment is `Item = Value` […] Values can have different types: • Numbers. These are simply integers. PHost cannot deal with fractional numbers in the configuration. […] • Booleans, or other enumerated values. […] • Costs. These are specified in a similar format as cargo amounts for the beamup command […] • Arrays. Array options contain a sequence of values, separated by commas. […] • Arrayized options. Many things can be set individually for each player […]»
> — `config.html#pconfig-fmt` → **Assignments**

**Важно:** `pconfig.src` может не иметь разделителя секции (тогда PHost считает его набором hosting-параметров), а `shiplist.txt` **обязан** содержать корректные разделители:

> «pconfig.src: […] If this file does not start with a section delimiter, PHost assumes it contains hosting parameters.
> shiplist.txt: […] It must contain correct section delimiters.»
> — `config.html#shiplist` → **shiplist.txt & pconfig.src**

### 2.3 Что кладут в `shiplist.txt`

- ship-list-specific параметры хостинга (обычно combat; см. 2.1);
- назначения hull functions (секция `% HULLFUNC`);
- **не** player-modifiable параметры:
  > «Do not put these parameters into the ship-list specific file.»
  > — `config.html#playermod` → **Player Modifications**

  (речь о параметрах, которые игроки могут менять командами; PHost при этом перезаписывает `pconfig.src` и сохраняет `pconfig.bak`)

Конкретный пример из дистрибутива (файл проекта, не HTML-документация): `/home/max/Coding/VPA/test_host/assets/phost/shiplist/standard.txt` начинается с заголовка

> «Ship list configuration for the Standard Ship List ("Tim list") […] Instructions: copy this file into your game directory, and rename it to "shiplist.txt".»

и содержит секции `% PHOST` (combat-параметры: `AllowAlternativeCombat`, `BeamFiringRange`, `TorpHitOdds`, `TowStrength*`, `EMod*` для опыта) и `% HULLFUNC` с `Init = Default`. Аналогично `assets/phost/shiplist/plist.txt` (PList 2) содержит `% PHOST`, `% HULLFUNC` и, например:

```
Hull         = Corellian
Function     = 6 (Hyperjump)
RacesAllowed = +
```

### 2.4 Если `shiplist.txt` нет или есть `hullfunc.txt`

> «For backward compatibility, PHost looks for a file hullfunc.txt with ship ability definitions in the game or root directory when this file does not exist.»
> — `config.html#shiplist` → **shiplist.txt & pconfig.src**

> «When PHost finds a shiplist.txt file, it will not use hullfunc.txt.»
> — `hullfunc.html#format` → **Setting up Hull Functions**

> «If it did not find one, it uses built-in defaults compatible with the standard VGA Planets Host.»
> — `hullfunc.html#format` → **Setting up Hull Functions**

> «pconfig.src: main configuration file.
> shiplist.txt, hullfunc.txt: ship list configuration file, see Setting up Hull Functions. If shiplist.txt exists, hullfunc.txt is not read.»
> — `tech.html#additional` → **Additional Files**

Приоритет:

1. `shiplist.txt` (каталог игры) — если существует, `hullfunc.txt` игнорируется;
2. иначе `hullfunc.txt` (каталог игры, затем корневой);
3. иначе встроенные значения по умолчанию, совместимые со стандартным HOST.

Классический путь (без `shiplist.txt`) прямо описан в документации:

> «Alternatively, you can ignore shiplist.txt and put all PHost configuration options into pconfig.src, and the special ship abilities into hullfunc.txt -- like it used to be in PHost 3.x. We recommend you to use the above, "new" way, though […] Ideally, shiplist.txt is a never-changing part of the ship list, much like hullspec.dat.»
> — `hosting.html#config` → **Configuring the Game / The Classic Way**

### 2.5 Доставка игрокам

> «Currently, PHost uses this record for the following tasks:
> • to send the pconfig.src and shiplist.txt files, in response the send_config command or the con friendly code. These files are text files.»
> — `utildata.html#34` → **Record 34 - File Transfer**

> «'con' and 'noc' Friendly Codes: When asked for its configuration using the con friendly code, PHost does not respond with messages. Instead, it will include pconfig.src in your util.dat, as a file transfer record. Since PHost never sends its configuration when not asked to, the "noc" friendly code has no effect.»
> — `diffs.html#missing` → **Unsupported Features**

**Вывод:** `shiplist.txt` доставляется игрокам тем же механизмом, что и `pconfig.src` (команда `send_config` или friendly code `con`), но его нужно явно запросить/установить.

---

## 3. Hull functions: `hullfunc.txt` и секция `% HULLFUNC`

### 3.1 Общая модель

> «While the original HOST program and earlier versions of PHost had these functions keyed to certain hull types, PHost 3 and later allow you to assign these functions manually. PHost 4 even allows you to assign functions to individual ships, not just hull types.»
> — `hullfunc.html#intro` → **Introduction**

> «Some special ship abilities (cloaking, alchemy, ...) are keyed to various ship hull types. For example, in the standard ship list, only the Aries class ship can do advanced refinery. In the original host, these abilities are hardwired to ship types. In PHost 3.x, ship list designers can freely configure which ship does what. In addition, these abilities can be allowed to certain players/races only. PHost 4.x even allows hull functions tied to individual ships, and functions restricted by experience.»
> — `glossary.html#hullfunctions` → **Hull Functions**

### 3.2 Базовый синтаксис

> «Like pconfig.src, hullfunc.txt contains assignments of the form `item = value`. Comments (lines starting with #) and blank lines are ignored. The file is processed from top to bottom.»
> — `hullfunc.html#syntax` → **Basic Syntax**

### 3.3 `Initialize`

> «The first line of the hullfunc.txt file should be an Initialize statement. This statement initializes PHost with a default hull function set. Essentially, it cancels all assignments before it.
> • `Initialize = Default`: Provide default hull functions. Most ship lists will start with this one. The default assignments assign functions to certain hulls, available to all players. The defaults are listed among the descriptions above.
> • `Initialize = Clear`: Removes all hull functions. Use this for very special ship lists. It is recommended that you don't deviate from the standard settings too much, at least for the Gravitonic and Cloak settings, because the standard clients have these hardwired to particular hulls.»
> — `hullfunc.html#Initialize` → **The Initialize Assignment**

В FAQ и в поставляемом примере используется сокращение `Init`:

> «Probably your game is using `Init = Clear` in the shiplist.txt file.»
> — `faq.html#nohullfunc` → **My Rebel/Klingon ship was attacked by a planet!…**

> `% HULLFUNC`
> `Init = Default`
> — `assets/phost/shiplist/standard.txt` (файл проекта)

### 3.4 `Hull`

> «The Hull assignment defines the hulls which all subsequent assignments (up to the next Hull assignment) will apply to. The right-hand side of the assignment is a comma-separated list of hull specifications, where each hull specification can be one of the following:
> • A hull number, followed by an optional comment
> • A range of hull numbers
> • An asterisk to denote all hulls
> • A hull name, or the initial portion of a hull name»
> — `hullfunc.html#Hull` → **The Hull Assignment**

Примеры из того же раздела (таблица):

| Запись | Значение |
|---|---|
| `Hull = 57` | hull #57 |
| `Hull = 57 (Watcher)` | то же, комментарий |
| `Hull = 57, 99` | hulls #57 и #99 |
| `Hull = 1 - 10` | hulls 1–10 |
| `Hull = FIRECLOUD CLASS CRU` | Firecloud (#56) по имени |
| `Hull = Firecloud` | то же по аббревиатуре |
| `Hull = *` | все hulls, «same as Hull = 1-105» |

> «There is no distinction between uppercase and lowercase letters in hull names. Care must be taken, however, to spell the name correctly and to not use too few letters so that the name is ambiguous. For example, using a hull name of Super will select the Super Transport Freighter even though it may have been the intention to select the Super Star Destroyer.»
> — `hullfunc.html#Hull` → **The Hull Assignment**

> «Note, also, that the name of the hull will be compared against the names stored in the hullspec.dat file. Thus, using a hull name is ship-list dependent, while using a hull number is not.»
> — `hullfunc.html#Hull` → **The Hull Assignment**

> «The Hull assignment statement does nothing except set the hull number for subsequent assignments. The associations between special functions and hulls are not changed by such an assignment.»
> — `hullfunc.html#Hull` → **The Hull Assignment**

> «PHost versions up to 3.4j/4.0h only accept one hull in each Hull assignment.»
> — `hullfunc.html#Hull` → **The Hull Assignment**

### 3.5 `Function`

> «A line of the form `Function = 16` indicates that all subsequent assignments will apply to special function #16, up to the next Function assignment. Like for hull assignments, any amount of text may follow the number, as in `Function = 16 (Cloak)`. You may also specify the function by name […] Like for hulls, you can also abbreviate the name.»
> — `hullfunc.html#Function` → **The Function Assignment**

### 3.6 `Level`

> «Special functions can be limited to ships at a particular experience level. A line of the form `Level = 3` indicates that the following RacesAllowed or PlayersAllowed statement will apply only to ships at level 3 and above. You can also specify a range. A function defined with `Level = 0-2` applies to ships at levels 0 to 2, inclusive.
> [==>] This assignment only applies to the one following RacesAllowed or PlayersAllowed statement.»
> — `hullfunc.html#Level` → **The Level Assignment**

> «Level-restricted devices are managed by creating "virtual" special devices. […] • You can only define a limited number of modified devices. This limit is 256 as of PHost 4.1e. Previously, the limit was 64. If you try to define more functions than your PHost version supports, PHost will abort with an error message. […] • The modified devices are reported to client programs in util.dat record 57.»
> — `hullfunc.html#Level` → **The Level Assignment**

> «The Level statement only works in PHost 4.0h and later. Older versions reject it. For compatibility with PHost 4.x games, PHost 3.x versions since 3.4j accept this statement, too.»
> — `hullfunc.html#Level` → **The Level Assignment**

> «(v4.0i:) Hull_functions can be restricted to certain experience levels. Ships which have the appropriate experience level will behave as if they have the designated device. If they lose experience, they will also lose the ability to use the device. […] [==>] If a level-restricted Cloaking device is assigned to a ship, and you set mission Cloak on that ship without having the appropriate level, your turn file will receive a yellow status. […] at the time of this writing, no client can handle level-restricted devices and tell you in advance whether your ship can cloak.»
> — `exp.html#hf` → **Experience and Hull Functions**

### 3.7 `RacesAllowed`

> «An assignment of the form `RacesAllowed = 1 2 3 4 5` indicates that the current hull and special function should be associated and available to races 1 through 5. Unlike Hull and Function, this is an action statement. That is, it makes a connection between a hull and a special function.»
> — `hullfunc.html#RacesAllowed` → **The RacesAllowed Assignment**

Допустимые термы:

| Терм | Значение |
|---|---|
| `+N` | разрешить расе N (N = 1…12) |
| `-N` | запретить расе N |
| `+` | разрешить всем расам |
| `-` | запретить всем |
| `N` | то же, что `+N` |

> «This list of race number terms is interpreted sequentially from left to right. Some examples:
> `+ -6` Enable all races but disable race 6
> `- +3 +5` Disable all races but enable races 3 and 5
> `+3 +5` Allow to races 3 and 5 (note that PHost up to version 4.0h/3.4j would also automatically disallow it to everyone else)
> `7` Enable to race 7
> `+ - + - +` Enable all races, same effect as simply '+'»
> — `hullfunc.html#RacesAllowed` → **The RacesAllowed Assignment**

> «Note that the RacesAllowed assignment uses the PlayerRace config option to determine which players are given access to a special function on a hull. For example, with the following config setting: `PlayerRace = 1,1,1,1,1,5,3,3,3,3,3` then the assignment `Hull = Merlin` / `Function = Cloak` / `RacesAllowed = +1` will allow a Merlin to cloak if it is owned by players 1 through 5, since these players are all playing race #1.»
> — `hullfunc.html#RacesAllowed` → **The RacesAllowed Assignment**

> «RacesAllowed assignments are cumulative and will extend previous associations between the current hull and current special function. […] [==>] In PHost versions up to 3.4j/4.0h, only the last statement will take effect.»
> — `hullfunc.html#RacesAllowed` → **The RacesAllowed Assignment**

### 3.8 `PlayersAllowed`

> «An assignment of the form `PlayersAllowed = 1 2 3 4 5` indicates that the current hull and special function should be associated and available to players 1 through 5. Like the RacesAllowed assignment, this assignment is an action statement, making a new association between a special function and a hull. Unlike RacesAllowed, however, this one bypasses the PlayerRace configuration and assigns directly to the specified players.»
> — `hullfunc.html#PlayersAllowed` → **The PlayersAllowed Assignment**

### 3.9 `AssignTo`

> «This statement specifies whether PlayersAllowed and RacesAllowed statements assign their properties to hulls or ships. It affects only statements which follow the AssignTo. You can mix hull-specific and ship-specific abilities as you wish.
> • `AssignTo = Hull`: assigns functions to hulls (like it ever did). When you allow the Small Deep Space Freighter to hyperjump only when owned by race 10, Rebels can hyperjump with it, everyone else can not. When the Rebels give away an SDSF, it loses its Hyperjump device, when they capture/receive one, it will get one.
> • `AssignTo = Ship`: assigns functions to ships when they are built. When you allow the SDSF to hyperjump when built by race 10, all SDSFs built by the Rebels will be able to hyperjump, no matter who owns them. When the Rebels capture a foreign SDSF, that one will not jump.»
> — `hullfunc.html#AssignTo` → **The AssignTo Statement**

> «Note that, when you edit hullfunc.txt in mid-game (not recommended!), functions assigned to hulls will be upgraded/removed from existing ships; functions assigned to ships will not.
> This statement only works in PHost 4.x or better. PHost 3.4b ignores it, older ones reject it.»
> — `hullfunc.html#AssignTo` → **The AssignTo Statement**

> «(v4.0h:) In turn 1, PHost checks all ships for special functions. If they should have some according to shiplist.txt, but do not have any, PHost assigns them the standard set. This is to support Master programs that do not know about AssignTo=Ship-style functions.»
> — `pcontrol.html#phase1` → **Phase 1 - Turn Processing**

### 3.10 Каталог hull functions (стандартные числовые значения)

Все функции перечислены в `hullfunc.html#list` → **Hull Functions**. Числовые значения (поле «Numeric Value») и значения по умолчанию при `Initialize = Default`:

| Функция | Число | По умолчанию |
|---|---:|---|
| Alchemy | 0 | 105 (Merlin) |
| Refinery | 1 | 104 (Neutronic Refinery Ship) |
| AdvancedRefinery | 2 | 97 (Aries) |
| HeatsTo50 | 3 | 3 (Bohemian) |
| CoolsTo50 | 4 | 8 (Eros) |
| HeatsTo100 | 5 | 64 (Onyx) |
| Hyperdrive | 6 | 51 (B200), 77 (PL21), 87 (Falcon) |
| Gravitonic | 7 | 44 (BR4), 45 (BR5), 46 (Meteor) |
| ScansAllWormholes | 8 | 3 (Bohemian) |
| Gambling | 9 | 42 (Lady Royale) |
| AntiCloak | 10 | 7 (Loki) |
| ImperialAssault | 11 | 69 (Super Star Destroyer) |
| Chunneling | 12 | 56 (Firecloud) |
| Ramscoop | 13 | 96 (Cobol) |
| FullBioscan | 14 | 84 (Pawn) |
| AdvancedCloak | 15 | 29 (Darkwing), 31 (Resolute) |
| Cloak | 16 | 21, 22, 25–28, 32, 33, 36, 38, 43–47 |
| Bioscan | 17 | 9 (Brynhild), 96 (Cobol) |
| GloryDeviceLowDamage | 18 | 41 (Saber) |
| GloryDeviceHighDamage | 19 | 39 (D19b) |
| Unclonable | 20 | none |
| CloneOnce | 21 | none |
| Ungiveable | 22 | none |
| GiveOnce | 23 | none |
| Level2Tow | 24 | none |
| Tow | 25 | все корабли при `AllowOneEngineTowing`, иначе корабли с 2+ двигателями |
| ChunnelSelf | 26 | нет `Default` в описании (по умолчанию не назначается) |
| ChunnelOthers | 27 | нет `Default` в описании (по умолчанию не назначается) |
| ChunnelTarget | 28 | нет `Default` в описании (по умолчанию не назначается) |
| PlanetImmunity | 29 | 69 (Super Star Destroyer), все корабли рас 4 и 10 (зависит от `PlanetsAttackKlingons`/`PlanetsAttackRebels`) |
| OreCondenser | 30 | none |
| Boarding | 31 | Privateer при `AllowPrivateerTowCapture`; Crystal при `AllowCrystalTowCapture` (по `PlayerSpecialMission`) |
| AntiCloakImmunity | 32 | none |
| Academy | 33 | none |
| Repairs | 34 | none |
| FullWeaponry | 35 | все Fed-корабли при `AllowFedCombatBonus` |
| HardenedEngines | 36 | none |
| Commander | 37 | none |
| IonShield | 38 | none |
| HardenedCloak | 39 | none |
| AdvancedAntiCloak | 40 | none |

Источники строк таблицы: `hullfunc.html#list` → **Hull Functions** (разделы Cloaking/Alchemy/Terraforming/Scanner/Movement/Combat/Miscellaneous Functions), а также сопутствующие описания. Диапазон 0–40 подтверждается форматом record 52:

> «|0 to 40|Standard hull functions|»
> — `utildata.html#52` → **Record 52 - Ship Abilities**

### 3.11 Где функции выполняются

Описания функций содержат раздел «Relevant PControl Stages», например:

> «Relevant PControl Stage: AntiCloak_1 (before movement, Id order), GloryDevices (after movement), AntiCloak_2 (after movement, Id order).»
> — `hullfunc.html#list` → **AntiCloak**

> «Relevant PControl Stages: Terraforming (Id order)»
> — `hullfunc.html#list` → **HeatsTo50**

> «Relevant PControl Stage: Alchemy»
> — `hullfunc.html#list` → **Alchemy**

> «Relevant PControl Stage: Chunneling (Id order)»
> — `hullfunc.html#list` → **Chunneling**

То есть hull functions встроены в последовательность хостинга (`pcontrol.html`) отдельными стадиями (AntiCloak_1/2, GloryDevices, Alchemy, Terraforming, WormholeScan, Movement, Chunneling, GamblingShips, CargoDump и т.д.), а не являются отдельной подсистемой.

---

## 4. Бинарные `.DAT`-файлы и их связь с текстовой частью

### 4.1 Что задаёт каждый `.DAT`

Состав и лимиты — см. таблицу в 1.2 (`glossary.html#shiplist`). Документация PHost **не описывает внутренний бинарный формат** `hullspec.dat`, `engspec.dat`, `beamspec.dat`, `torpspec.dat`, `truehull.dat`; она отсылает к внешнему «File Format List»:

> «In any case, you should have a look at the File_Format_List[[Remote]]. This list contains a complete description of almost all Planets-related file formats, for HOST and PHost.»
> — `tech.html#general` → **General Tips**

Для сравнения, собственные форматы PHost описаны: `util.dat`/`utilx.dat` (`utildata.html`), `hullfunc.dat` (`tech.html#hullfuncdat`).

### 4.2 `truehull.dat` и `MapTruehullByPlayerRace`

> «Each race can build a unique set of ships; this set is defined in a file truehull.dat. When playing with non-standard race assignments, host and clients have to agree upon a consistent (and sensible) interpretation of that file. This is what PHost's MapTruehullByPlayerRace option is for.
> Normally, the truehull.dat is indexed by player number (MapTruehullByPlayerRace=No). All client programs can handle this interpretation. However, the host must modify the file accordingly; for the above example, it must contain five Federation ship sets, and six Cyborg ship sets.»
> — `advanced.html#raceshiplist` → **Ship List**

> «The MapTruehullByPlayerRace parameter defines how the truehull.dat file is to be interpreted. It should only be used when all players use a client which can handle this.»
> — `config.html#MapTruehullByPlayerRace` → **Overall Options**

> «Enabling the MapTruehullByPlayerRace option also makes your game incompatible with DOS Planets and Winplan. However, this option has always been available, thus it is not protected by AllowIncompatibleConfiguration.»
> — `config.html#MapTruehullByPlayerRace` → **Overall Options**

Инструменты для правки `truehull.dat` вручную:

> «In order to generate such a file, you need Penguin[[Remote]] (version 2 or higher) or its clone, Peng[[Remote]] (version 0.2 or higher).
> • Decompile the ship list (penguin -d);
> • Copy the PlayerRace assignment from pconfig.src into truedat.txt;
> • Recompile the ship list (penguin -r);
> • Send the newly-generated files to your players.»
> — `advanced.html#raceshiplist` → **Ship List**

Связь hull functions с `truehull.dat`:

> «The special ship abilities are sometimes considered racial abilities. However, it only depends on the truehull.dat file who can build which ships; if you allow the Fed player to build MCBRs, the Fed will have a gravitonic cloaker, although that is usually considered a Privateer ability.»
> — `advanced.html#raceshiplist` → **Ship List**

### 4.3 `hullfunc.dat` — генерируемый бинарный кэш abilities

> «The file hullfunc.dat is generated by PHost when you use the option -l (print ship list) to invoke PHost. It contains the special ship functions in an easily machine-readable binary format. Utility programs such as EchoView use this file instead of having to parse shiplist.txt resp. hullfunc.txt.»
> — `tech.html#hullfuncdat` → **hullfunc.dat**

Структура (там же): Header → Functions assigned to hulls → Level-restricted ship functions (optional) → Functions assigned to ships (optional) → Trailer.

- Magic Number `0xB1297F35`, версия PHost (Minor/Major), Game Name (32 байта), указатели на необязательные секции, 8 зарезервированных байт.
- Секция hulls: `WORD` число записей; каждая запись: `WORD` Hull Number, `WORD` число функций, затем по 4 байта: `WORD` Special Function, `WORD` Player bitfield (биты 1–11).
- Секция level-restricted: число функций, размер записи, записи `Function Id / Basic Function / Experience Level Mask` (совместимо с `util.dat` record 57).
- Секция ship-specific: тот же формат, что и hulls.
- Trailer: Signature `0x1F0C219A` + Checksum (сумма 16-битных little-endian слов файла без самого поля checksum).

> «The Function Ids reported in hullfunc.dat may differ from those in utilX.dat, because hullfunc.dat is generally generated only once at the beginning of the game, whereas utilX.dat represents the current state.»
> — `tech.html#hullfuncdat` → **hullfunc.dat**

> «This option also causes a hullfunc.dat file to be written.»
> — `hosting.html#options` → **Command Line Option Summary** (`-l`)

> «-ll (two lower-case "L") Print ship list. Like -l, but display ships with exactly one line per ship on long lines. This makes postprocessing easier. Special ship abilities are not displayed in this mode.»
> — `hosting.html#options` → **Command Line Option Summary**

### 4.4 `util.dat` record 13: контроль совпадения ship list у клиента и хоста

> «Record 13 - Control Record Since: PHost 1.0
> char[18] Host Run Time (Timestamp)
> word Turn Number
> word Player Number (1..11)
> byte PHost Version: Major (e.g. 4)
> byte PHost Version: Minor (e.g. 0)
> long HULLSPEC.DAT Digest
> long ENGSPEC.DAT Digest
> long BEAMSPEC.DAT Digest
> long TORPSPEC.DAT Digest
> long TRUEHULL.DAT Digest
> long XYPLAN.DAT Digest
> long Configuration Digest
> long RACE.NM Digest
> char[32] Game Name
> …
> The eight 32-bit digests are intended to allow player-side utilities to verify that the player-side ship list files are the same as the ones used on the host side.»
> — `utildata.html#13` → **Record 13 - Control Record**

Это главный технический механизм проверки «у клиента тот же ship list». Обратите внимание: `shiplist.txt` в этом списке дайджестов явно не назван; «Configuration Digest» покрывает конфигурацию, но документация не уточняет, входят ли туда оба текстовых файла.

### 4.5 `util.dat` record 52 и 57: ability-отчёты игрокам

> «Record 52 - Ship Abilities Since: PHost 4.0a
> word Ship Id
> word[N] Ship Abilities
> … This record reports the ship-specific special functions (see AssignTo=Ship statement) for one ship. […]
> This record reports only abilities specifically assigned to ships (AssignTo=Ship). Abilities assigned to a particular hull (AssignTo=Hull) are not reported this way, programs have to read hullfunc.txt to figure out these.»
> — `utildata.html#52` → **Record 52 - Ship Abilities**

> «Record 57 - Special Functions Report Since: PHost 4.0i
> word Function Id
> word Basic Function
> word Experience Level Mask
> … This entry reports the numbers PHost uses for modified special functions in record_52.»
> — `utildata.html#57` → **Record 57 - Special Functions Report**

### 4.6 Можно ли задавать корабли, цены и технологии текстом?

**Корабли, оружие, двигатели, их стоимость и tech-требования** задаются `.DAT`-файлами ship list'а; текстовой замены им в документации нет:

> «The ship types are defined by the person designing the ship list. You cannot design your own ships. […]»
> — `rules.html` → **Ships / Ship Specifications**

> «Some ships have special devices which are part of their hull. See Hull functions. Most of these devices are available to whoever owns the ship, but some only work for certain races, or require a certain amount of experience to operate. These devices are also assigned by the person designing the ship list, you cannot buy your own devices.»
> — `rules.html` → **Ships / Ship Specifications**

> «Every starbase has four tech levels, for the areas starship hulls, engines, beams, and torpedoes. You need an appropriate tech level to build starship components. […] Registered players can buy up to Tech 10, unregistered players can buy only Tech 6.»
> — `rules.html` → **Starbases / Starbase Specifications** (см. также `glossary.html#techlevel`)

Текстовая конфигурация PHost меняет **поведение и отдельные вспомогательные цены**, но не определяет корпуса/оружие/двигатели:

- боевые параметры, hull functions, опыт и т.п. — `pconfig.src`/`shiplist.txt` (`config.html#cfg-combat`, `config.html#ships`);
- `StarbaseCost`, `BaseTechCost`, `MaximumFightersOnBase`, `MaximumDefenseOnBase`, `BaseFighterCost` можно менять в `pconfig.src`, но только с `AllowIncompatibleConfiguration`:

> «This option can make your game incompatible to standard VGA Planets tools. As a safety measure, PHost only accepts assignments to this option if you also enable AllowIncompatibleConfiguration. Players must use updated client programs to be able to play in a game which has this option modified.»
> — `config.html` → **Starbases** (`StarbaseCost`, `BaseTechCost`, `MaximumFightersOnBase`, `MaximumDefenseOnBase`, `BaseFighterCost`)

> «PHost 4.0k and later allows hosts to configure certain costs that were previously hardwired (for example, StarbaseCost). These costs are also hardwired in current Planets clients. To submit a correct turn, the client must use the changed costs when it performs an action affected by this change. PHost implements no error recovery for these cases. If the configured starbase costs are higher than the standard 402T/120D/340M/900$, players receive a red status when handing in their turn. […] Essentially, this is the same behaviour as if you were using a modified ship list. It brings a new quality of the problem, though, because players cannot fix these problems by merely installing the correct data files - they have to get an updated client.»
> — `tech.html#costs` → **Modified Costs**

**Вывод:** список кораблей, их цена и tech-уровни компонентов задаются бинарными `.DAT`; текст даёт только настройки поведения, abilities и некоторые цены баз/истребителей/апгрейда теха (с ограничениями совместимости).

---

## 5. Ограничения, валидации и предупреждения

### 5.1 Ограничения парсера и версии

| Ограничение | Цитата/источник |
|---|---|
| `Initialize` должен быть первой строкой | `hullfunc.html#Initialize`: «The first line of the hullfunc.txt file should be an Initialize statement.» |
| До 3.4j/4.0h — один hull на `Hull` | `hullfunc.html#Hull` |
| `Hull` по имени зависит от `hullspec.dat` | `hullfunc.html#Hull` |
| `Hull = *` = hulls 1–105 | `hullfunc.html#Hull` |
| `Level` только с 4.0h | `hullfunc.html#Level` |
| `AssignTo` только в 4.x (3.4b игнорирует, старые отвергают) | `hullfunc.html#AssignTo` |
| Лимит level-restricted устройств: 256 с 4.1e (было 64), иначе abort | `hullfunc.html#Level`; `changes.html#42nf` |
| `RacesAllowed`/`PlayersAllowed` без предшествующих `Hull`/`Function` — ошибка (раньше assertion failure) | `changes.html#41bugs` |
| Комментарии в `hullfunc.txt` могли ломать парсер (исправлено в 4.0k) | `changes.html#41bugs` |
| `RacesAllowed`/`PlayersAllowed` кумулятивны с 4.0i | `changes.html#41nf`: «The Hull statement in shiplist.txt can now take a list of hulls so you can assign a function to many ships at once. RacesAllowed and PlayersAllowed are now cumulative. (v3.4k/4.0i)» |

> «When given a PlayersAllowed or RacesAllowed without preceding Hull and Function in hullfunc.txt, PHost would exit with an assertion failure. This has been replaced by a proper error message.»
> — `changes.html#41bugs` → **Bugs Fixed**

> «The limit on the number of level-restricted hull function combinations was raised from 64 to 256 to adjust to the growing demands of ship list makers. (v4.1e)»
> — `changes.html#42nf` → **PHost 4.1h / New Features**

### 5.2 Лимиты данных

- 105 корпусов (`glossary.html#shiplist`; `Hull = *` = 1–105).
- до 20 типов на игрока в `truehull.dat` (`glossary.html#shiplist`).
- 9 двигателей, 10 лучей, 10 торпед (`glossary.html#shiplist`).
- `NumShips` 100–999 (`config.html#NumShips`).
- функции 0–40 стандартные; 41–999 зарезервированы PHost; 1000–32767 для аддонов (`utildata.html#52`).
- в `hullfunc.dat` player bitfield: биты 1–11 (`tech.html#hullfuncdat`).

### 5.3 `Init = Clear`: скрытая потеря стартовых назначений

> «Probably your game is using `Init = Clear` in the shiplist.txt file. In PHost 4.0i and later, the PlanetsAttackKlingons, PlanetsAttackRebels, AllowOneEngineTowing, AllowCrystalTowCapture, and AllowPrivateerTowCapture options only describe the initial assignments of the PlanetImmunity, Tow and Boarding abilities, respectively. The same holds for the FullWeaponry part of AllowFedCombatBonus. Init = Clear will wipe out these assignments, so the Rebel/Klingon ships will not be immune, ships will not be able to tow and board.»
> — `faq.html#nohullfunc` → **My Rebel/Klingon ship was attacked by a planet!…**

Фрагмент восстановления из FAQ (там же):

```
AssignTo = Hull
Function = PlanetImmunity
  Hull = *
  RacesAllowed = 4 10
Function = Boarding
  Hull = *
  RacesAllowed = 5 7
Function = FullWeaponry
  Hull = *
  RacesAllowed = 1
```

Конфигурационные опции, задающие лишь **начальные** назначения abilities:

> «(v4.0i:) The PlanetsAttackXXX options define the initial assignment of the PlanetImmunity ship function. You can adjust it afterwards by assignments in shiplist.txt.»
> — `config.html` → **Planets / PlanetsAttackKlingons**

> «(v4.0i:) This option defines the initial assignment of the Tow ship function. You can adjust it afterwards by assignments in shiplist.txt.»
> — `config.html` → **Ships / AllowOneEngineTowing**

> «(v4.0i:) The AllowXXXTowCapture options define the initial assignment of the Boarding ship function. You can adjust it afterwards by assignments in shiplist.txt.»
> — `config.html` → **Ships / AllowPrivateerTowCapture**

> «(v4.0i:) This option also defines the initial assignment of the FullWeaponry ship function. When set, all Fed ships can always use all their weapons even when they're damaged.»
> — `config.html` → **AllowFedCombatBonus**

### 5.4 Клиентские ограничения

> «It is recommended that you don't deviate from the standard settings too much, at least for the Gravitonic and Cloak settings, because the standard clients have these hardwired to particular hulls.»
> — `hullfunc.html#Initialize` → **The Initialize Assignment**

> «When you are using a custom ship list where ships can cloak which can not in the standard list, some clients may refuse to let you set the cloak mission. You then have to use the cloak extended mission.»
> — `missions.html#setting` → **Setting Missions**

> «30 - Cloak: This mission is identical to the Cloak mission, see there for details. It is provided simply so that ships not recognized by client programs (DOS Planets, for example) as having cloaking devices can still cloak, assuming that PHost recognizes them as being able to cloak. This may occur when the hullfunc.txt interface is used to give cloaking capability to traditionally non-cloaking ships.»
> — `missions.html#30` → **30 - Cloak**

> «Remote Control and PlayerRace games, as well as extensive Hull function editing, can cause client programs to guess wrong about whether you are allowed to do your special mission (mission 9) or to cloak (mission 10). […] VPA […] support most of PHost's current hull functions. PCC […] PlayerSpecialMission and the new hull function abilities are supported in recent versions.»
> — `first.html#feat` → **PHost Features**

> «no client can handle level-restricted devices and tell you in advance whether your ship can cloak.»
> — `exp.html#hf` → **Experience and Hull Functions**

### 5.5 Несовместимые конфигурации

> «Some options are incompatible with standard VGA Planets programs. To avoid that you accidentally configure a game which your players cannot play in, PHost by default rejects these assignments. If you set this option to Yes, PHost will allow you to assign to these options. But be aware that players need updated client programs to be able to submit correct turn files.»
> — `config.html#AllowIncompatibleConfiguration` → **Overall Options**

> «Most of the incompatible options are protected by the AllowIncompatibleConfiguration meta-option. If that option is not set, PHost will refuse to accept these options. These options include BaseFighterCost, MaximumDefenseOnBase, MaximumFightersOnBase, StarbaseCost.»
> — `first.html#feat2` → **PHost Features II / Incompatible Configurations**

### 5.6 Host File Check: PHost проверяет и молча исправляет .DAT

> «Since version 4.1a, PHost starts implementing ship list file checks. If one of these files has an invalid value, PHost corrects the value internally and uses that for the host run. However, PHost never updates the disk files. For example, if a ship is stored in the hullspec.dat as having a maximum crew of 0, PHost uses a value of 1 internally, because a ship without crew cannot exist. You should correct the specification files in this case.»
> — `hosting.html#filecheck` → **Host File Check**

> «Currently, the game data files are only checked once, when PHost starts. PHost "trusts" all add-ons run through the Auxhost and PControl mechanisms.»
> — `hosting.html#filecheck` → **Host File Check**

### 5.7 Data Status: несовпадение ship list'а у клиента

> «The most common reason for a data status alert (red or yellow) is that a player is using the wrong ship_list: if the client bills 100 mc for a small freighter whereas Host thinks it costs 120 mc, it looks as if 20 mc magically appeared. With a bug-free client program and correct data files, it is impossible to produce a red alert.»
> — `glossary.html#datastatus` → **Data Status**

> «In PHost, the PHP Abyss does not trigger if a player submits a red_status turn file (i.e. cheating or shiplist mismatch). Instead, the offending turn file is simply ignored.»
> — `faq.html#abyss` → **What is the PHP Abyss?…**

### 5.8 Предупреждения о нестандартных списках

- `Init = Clear` — «Use this for very special ship lists», но не отходить далеко от стандарта (`hullfunc.html#Initialize`).
- Alternate Combat: «should only be played with shiplists designed for it» (`glossary.html#ac`).
- `AllowAlternativeCombat`: combat настраивается набором параметров, привязанным к ship list (`config.html#cfg-combat`).
- при загрузке `hullfunc.txt` PHost печатает строку «Using custom hull functions defined in 'hullfunc.txt'» (`hosting.html#upgrade`).
- `ConfigLevel` управляет строгостью предупреждений о конфигурации (`config.html#ConfigLevel`).

---

## 6. Практические выводы для хоста

### 6.1 Минимальный набор альтернативного ship list'а

По `glossary.html#shiplist` + `hosting.html#altlist` + `faq.html#pvcrwarnings`:

1. `hullspec.dat` — корпуса;
2. `truehull.dat` — кто что строит;
3. `engspec.dat` — двигатели;
4. `beamspec.dat` — лучи;
5. `torpspec.dat` — торпеды;
6. `shiplist.txt` — конфигурация и abilities (формально «optional» в глоссарии, но FAQ называет его частью ship list'а и требует для PVCR; без него PHost возьмёт `hullfunc.txt` или встроенные умолчания);
7. `pconfig.src` — общеигровая конфигурация (не часть ship list'а, но обязательна для игры);
8. опционально `hullfunc.txt` — только для обратной совместимости, если нет `shiplist.txt`.

### 6.2 Что положить в каталог игры

```
game_dir/
  pconfig.src          # конфигурация игры (обязательно, только game dir)
  shiplist.txt         # часть ship list'а (только game dir)
  hullspec.dat         # ship list (game dir или root)
  truehull.dat
  engspec.dat
  beamspec.dat
  torpspec.dat
  # опционально: hullfunc.txt (game dir или root, если нет shiplist.txt)
```

- `pconfig.src` и `shiplist.txt` — **только** в каталог игры (`config.html#pconfig-fmt`).
- `.DAT`-файлы и `hullfunc.txt` можно держать в корневом каталоге и переиспользовать (`hosting.html#altlist`, `hullfunc.html#format`).
- Имена файлов — в нижнем регистре:
  > «PHost strongly prefers file names in all-lowercase. […] Mixed-case names such as HullSpec.Dat are not supported at all.»
  > — `tech.html#filenames` → **A Word about File Names**
- Взять готовые `shiplist/standard.txt` или `shiplist/plist.txt` из дистрибутива и переименовать в `shiplist.txt` (`hosting.html#config`; примеры есть в проекте: `assets/phost/shiplist/`).
- `wormhole.txt`, `mission.ini`, `xtrfcode.txt`, `race.nm`, `planet.nm`, `xyplan.dat` и прочие игровые данные — по необходимости (`tech.html#additional`, `hosting.html#altlist`).

### 6.3 Что должно совпадать у клиента

1. **Все `.DAT` ship list'а.** Проверка: дайджесты `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `TRUEHULL.DAT`, `XYPLAN.DAT`, `RACE.NM` в `util.dat` record 13 (`utildata.html#13`).
2. **Конфигурация.** «Configuration Digest» там же; плюс `pconfig.src` и `shiplist.txt` должны быть у игрока установлены (FAQ про PVCR).
3. **`shiplist.txt`** — обязателен для PVCR и для корректного отображения abilities; PHost может отправить его через `send_config`/`con` (`utildata.html#34`).
4. **Поддержка клиентом PHost-особенностей:** `MapTruehullByPlayerRace` (только VPA и PCC; `config.html#MapTruehullByPlayerRace`, `advanced.html#raceshiplist`), PHost hull functions и extended missions (`first.html#feat`, `missions.html#setting`).
5. **Одинаковая трактовка `truehull.dat`:** либо host правит файл под `PlayerRace`, либо ставит `MapTruehullByPlayerRace = Yes` и требует поддерживающий клиент.
6. Клиенты DOS Planets ищут ship list только в корневом каталоге (`glossary.html#gamedir`) — для нескольких списков ставят несколько копий Planets.

### 6.4 Чек-лист хостинга

1. Скопировать `pconfig.src` и `shiplist.txt` из дистрибутива в каталог игры (`hosting.html#config`).
2. Положить `.DAT` ship list'а в каталог игры или root.
3. Прогнать `phost -l <game-dir>`: выводит ship list и **генерирует `hullfunc.dat`**; проверить, что abilities отображаются как ожидается (`hosting.html#options`).
4. Прогнать check-only режим с `-oConfigLevel=1` (`hosting.html#upgrade`; `config.html#ConfigLevel`).
5. Убедиться, что нет предупреждений о неизвестных параметрах и что `shiplist.txt` содержит корректные секции (`% PHOST`, `% HULLFUNC`).
6. Проверить, что стартовые назначения abilities не потеряны, если используется `Init = Clear` (`faq.html#nohullfunc`).
7. Если меняются цены баз/истребителей/теха — включить `AllowIncompatibleConfiguration` и убедиться, что клиенты игроков это поддерживают (`config.html#AllowIncompatibleConfiguration`, `tech.html#costs`).
8. Раздать игрокам `.DAT`-файлы, `pconfig.src` и `shiplist.txt`; при смене ship list'а в середине игры ожидать red/yellow status (`glossary.html#datastatus`).
9. Делать бэкапы каталога игры перед каждым хостингом (`hosting.html#backups`).

### 6.5 Чего документация явно не говорит

- Что произойдёт, если `shiplist.txt` существует, но не содержит секции `HULLFUNC` (описано только поведение при отсутствии файла целиком).
- Входит ли `shiplist.txt` в «Configuration Digest» record 13 (перечислены только имена `.DAT`, `XYPLAN.DAT`, `Configuration`, `RACE.NM`).
- Точные правила сокращения имён ключей: в hullfunc.html используется `Initialize`, в FAQ и примере `shiplist`'а — `Init`.
- Как именно PHost валидирует «нестандартные» значения полей `.DAT`, кроме примера с maximum crew = 0 (`hosting.html#filecheck`).
- Внутренний формат `.DAT` ship list'а в документации PHost отсутствует (отсылка к внешнему File Format List, `tech.html#general`).

---

## 7. Список просмотренных страниц

Все страницы каталога `phost4/doc/HTML` (26 HTML-документов) были сконвертированы и просмотрены; ниже отмечено, какие читались детально по теме, а какие — поиском по ключевым словам.

**Детально (по теме ship list):**
- `config.html` (#pconfig-fmt, #shiplist, #cfg-combat, #MapTruehullByPlayerRace, #NumShips, #AllowIncompatibleConfiguration, #ConfigLevel, #exp, #ships, #planets, #AllowFedCombatBonus и др.)
- `hullfunc.html` (#list, #format, #syntax, #Initialize, #Hull, #Function, #Level, #RacesAllowed, #PlayersAllowed, #AssignTo)
- `tech.html` (#general, #costs, #hullfuncdat, #additional, #unused, #filenames)
- `advanced.html` (#raceshiplist)
- `hosting.html` (#config, #altlist, #options, #filecheck, #upgrade)
- `glossary.html` (#shiplist, #plist, #hullfunctions, #gamedir, #rootdir, #datastatus, #ac, #deathray, #techlevel, #thost, #tim)
- `faq.html` (#convert, #swcompat, #abyss, #pvcrwarnings, #nohullfunc)
- `first.html` (#feat, #feat2)
- `readme.html` (раздел о том, что PHost не содержит ship list)
- `changes.html` (записи о Hull/RacesAllowed, hullfunc.dat, 256, parser bugs, PList)
- `utildata.html` (#13, #34, #52, #57)
- `pcontrol.html` (Phase 1 / Turn Processing; стадии хостинга)
- `new4.html` (#hullfunc, #config)
- `diffs.html` (#hosting, #missing)
- `commands.html` (addfunction / inhibitfunction / removefunction)
- `exp.html` (#hf)
- `missions.html` (Cloak extended mission)
- `rules.html` (Ships / Ship Specifications; Starbases / Starbase Specifications)
- `buildq.html` (упоминание PList)

**Просмотрены поиском по ключевым словам (shiplist, hullfunc, HULLSPEC, ENGSPEC, BEAMSPEC, TORPSPEC, TRUEHULL, RacesAllowed, PList, hull function, ship list):**
- `alliances.html`
- `base.html`
- `fcodes.html`
- `formulas.html`
- `index.html`
- `oob.html`
- `pvcr.html`

**Дополнительно (файлы проекта, не HTML-документация):**
- `assets/phost/shiplist/standard.txt` — пример `shiplist.txt` для стандартного/Tim list;
- `assets/phost/shiplist/plist.txt` — пример `shiplist.txt` для PList 2;
- `assets/phost/config/*.src` и `assets/phost/pconfig.src` — примеры `pconfig.src` (секции `% PHOST`, `% PCONTROL`).
