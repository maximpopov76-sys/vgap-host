# B. Альтернативные ship-list'ы: документация FAQ&DOC и механизм подключения

**Источник материалов:** `/home/max/DOS_F/FAQ&DOC` (только чтение; ничего не изменялось).
**Проект:** `/home/max/Coding/VPA/test_host` (код только читался).
**Артефакт:** этот отчёт; больше ничего не создавалось и не изменялось.
**Дата исследования:** 10.12.2026.

**Метод.** Архивы распакованы в `/tmp/opencode/faqdoc_work` (`unzip`, `unrar`, `7z`; `PHFAQ100.EXE` оказался RAR-SFX и распакован через `7z x`). Текст искался регулярным выражением по всем извлечённым файлам в нескольких кодировках (UTF-8, CP1251, CP866, KOI8-R) по терминам: `shiplist`, `ship list`, `шиплист`, `список кораблей`, `альтернативный список`, `PLIST`, `Tim list`, `HULLFUNC`, `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `TRUEHULL.DAT`. PDF (Planeteer 9/10) извлечены `pdftotext`. Windows-HLP (Planeteer 1–6, 7/8) разобраны собственным минимальным декомпилятором WinHelp (LZ77 + phrase compression) в `/tmp/opencode/faqdoc_work/hlp_extract.py`; HLP-текст может содержать артефакты разбора, но найденные места читаемы. FIDO-эхи распакованы и просмотрены; наиболее содержательные сообщения процитированы с указанием архива и файла.

**Обозначения:** `архив → член` означает файл внутри архива из `/home/max/DOS_F/FAQ&DOC`; для FIDO-эх указан файл базы сообщений.

---

## 0. Краткая сводка

1. **Ship list (шиплист, список кораблей) — это набор файлов, а не один файл.** Минимальный канонический набор: `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `TRUEHULL.DAT`. В PHost 3.x к нему может добавляться `HULLFUNC.TXT` (кастомные спецфункции корпусов), а с PHost 3.4b — `shiplist.txt` (конфигурация; при его наличии `hullfunc.txt` не читается).
2. **Хост PHost ищет эти файлы сначала в каталоге игры, затем в корневом каталоге.** Поэтому альтернативный список можно держать в каталоге конкретной игры, не трогая глобальные файлы. `PCONFIG.SRC`/`shiplist.txt` лежат только в каталоге игры.
3. **Клиенту нужны те же файлы, что и хосту** (HULLSPEC/ENGSPEC/BEAMSPEC/TORPSPEC/TRUEHULL, опционально HULLFUNC.TXT/DAT): VPA/WinPlan читают их из каталога игры и подменяют ими стандартные; при расхождении PHost выдаёт Red Alert.
4. **PLIST — альтернативный список, предназначенный специально для PHost и альтернативного боя.** Его документация (PLIST 2.2) требует заменить старые файлы новыми «как на стороне Хоста, так и на стороне игроков» и использовать соответствующий `pconfig`.
5. **Ограничения и подводные камни:** фиксированные размеры и контрольная сумма четырёх `*SPEC.DAT` для DOS `PLANETS.EXE`; максимум 105 корпусов; жёстко зашитые в `HOST.EXE`/`PLANETS.EXE` спецспособности (обходится только PHost через `HULLFUNC.TXT`); `TRUEHULL.DAT` индексируется по игроку или по расе в зависимости от `MapTruehullByPlayerRace`; пустой `HULLFUNC.TXT` отключает все спецфункции; `shiplist.txt` отменяет чтение `hullfunc.txt`.
6. **Термин «Tim list» в материалах FAQ&DOC не встречается.** Здесь стандартный список называют «original ship list» / «standard ship list» / «стандартный ship-list» (см. §1).

---

## 1. Терминология

В документах FAQ&DOC используются:

- **ship list / шиплист / список кораблей** — набор файлов с корпусами, двигателями, лучевым и торпедным оружием и распределением корпусов по игрокам.
- **original ship list / standard ship list / стандартный** — штатный список VGA Planets (в более новых документах PHost 4.1 его называют «Tim's list», но в этих материалах такого термина нет; см. отчёт C).
- **alternative ship list / alt ship list / альтернативный список** — модификация: ALTLIST2…6, C-List 2, Fleet 2, Heavy Ship List, PLIST, Psyborg Shiplist, Ryo_Trek и др. (каталог см. §2.6).
- **HULLFUNC** — механизм PHost 3+, задающий, какие корпуса какие спецфункции выполняют и каким расам/игрокам они доступны.

**Про «Tim list» и «TList».** В материалах FAQ&DOC эти термины как названия ship list'а не встречаются: поиск `Tim list`/`TList` не дал названий списков (единственное совпадение по словам Tim и ship — шутливое «Tim Continuum attacks a ship» в `FORMATS.RAR → FILEFMT.TXT`; в FIDO-обсуждениях встречается «Тим-Хост» — Tim Wisseman / оригинальный HOST). Стандартный список в этих документах называется `original ship list`, `standard ship list`, «стандартный ship-list». В документации PHost 4.1 (вне FAQ&DOC) он называется «Tim's list» — см. соседний отчёт `C_phost_semantics.md`.

---

## 2. (а) Состав ship-list пакета

### 2.1 Пять бинарных файлов

Канонический состав прямо перечислен в нескольких независимых источниках:

> «A ship list consists of the following files: hullspec.dat … truehull.dat … engspec.dat … beamspec.dat … torpspec.dat … shiplist.txt (optional)»
> — PHost 4.1 `glossary.html#shiplist` (не входит в FAQ&DOC; см. отчёт C).

Применительно к FAQ&DOC:

| Файл | Назначение | Формат/размер по документам |
|---|---|---|
| `HULLSPEC.DAT` | корпуса кораблей | 105 записей по 60 байт = 6300 байт (`FORMATS.RAR → FILEFMT.TXT`, «HULLSPEC.DAT - Starship Hulls») |
| `ENGSPEC.DAT` | двигатели | 9 записей по 66 байт = 594 + запас = 598 байт (`FILEFMT.TXT`) |
| `BEAMSPEC.DAT` | лучевое оружие | 10 записей по 36 байт = 360 байт (`FILEFMT.TXT`) |
| `TORPSPEC.DAT` | торпеды и пусковые установки | 10 записей по 38 байт = 380 + запас = 470 байт (`FILEFMT.TXT`) |
| `TRUEHULL.DAT` | какие корпуса может строить каждый игрок | 11 массивов по 20 WORD (`FILEFMT.TXT`; фактически может быть длиннее — в старых дистрибутивах встречается 940 байт, см. `dosf-index`) |

Та же пятёрка названа ship list'ом в:

- `DOCS.ZIP → files.htm`, раздел **Ship List Files**:
  > «These are the files that collectively describe a "ship list". PHOST will search for these files in either the game directory or the main directory. HULLSPEC.DAT … ENGSPEC.DAT … BEAMSPEC.DAT … TORPSPEC.DAT … TRUEHULL.DAT … HULLFUNC.TXT/HULLFUNC.DAT»
- `DOCS.ZIP → playing.htm`, раздел **Alternative Ship Lists**:
  > «Collectively, these files are referred to as "a ship list".»
- `PH_DOCS1.RAR → INSTALL.DOC`:
  > «Note that the first 5 files represent a "ship list" such as the original ship list, or ALTLIST3, or PLIST.»
- `vf190604.rar → plist22.1` (документация PLIST 2.2):
  > «- hullspec.dat * содержит информацию о корпусах кораблей … - truehull.dat * какая раса может строить какие корабли. ПРИМЕЧАНИЕ: Необходимо иметь все файлы одновременно.»
- `FIDO_ECH/VGA2002.RAR → VGA2002`, сообщение «phost 4.0a & vcr» (Roman Zhukov, 31.10.2003):
  > «beamspec.dat torpspec.dat engspec.dat hullspec.dat truehull.dat образуют т.н. шиплист. … Пятый файл представляет собой "карту" того, какие корпуса какая раса может строить.»

### 2.2 `HULLFUNC.TXT` / `HULLFUNC.DAT`

`HULLFUNC` — расширение ship list'а в PHost 3:

> «Custom hull functions are specified using a HULLFUNC.TXT file. If you received this file together with a ship list, simply keep this file together with the other ship list files (HULLSPEC.DAT, ENGSPEC.DAT, BEAMSPEC.DAT, TORPSPEC.DAT, TRUEHULL.DAT).»
> — `DOCS.ZIP → hullfunc.htm`, раздел **Hosting with Custom Hull Functions**

Ключевые свойства механизма (`DOCS.ZIP → hullfunc.htm`):

- `HULLFUNC.TXT` — обычный текстовый файл с assignment-строками (`Hull = …`, `Function = …`, `RacesAllowed = …`, `PlayersAllowed = …`, `Initialize = Default|Clear`); строки длиннее 255 символов не допускаются; файл интерпретируется последовательно, порядок важен.
- Имена корпусов сверяются с именами из `HULLSPEC.DAT`: «using a hull name is ship-list dependent, while using a hull number is not».
- PHost читает `HULLFUNC.TXT`, но **никогда не читает** `HULLFUNC.DAT`:
  > «PHOST reads the HULLFUNC.TXT file and writes to the HULLFUNC.DAT file. PHOST will never write to the HULLFUNC.TXT file, nor will it read from or otherwise make use of the HULLFUNC.DAT file. The HULLFUNC.DAT file is strictly for use by other programs.»
- `HULLFUNC.DAT` генерируется командой `phost -l` (нижняя L) и предназначен для утилит клиента.
- Пустой `HULLFUNC.TXT` эквивалентен `Initialize = Clear` и **отключает все спецфункции**:
  > «An empty HULLFUNC.TXT file means that there will be no special functions associated with any hulls … Do not leave the HULLFUNC.TXT file empty unless this is your intention.»

### 2.3 Конфигурационная часть: `PCONFIG.SRC` и `shiplist.txt`

- PHost 3.x: параметры игры и ship list'а задаются в `PCONFIG.SRC` в каталоге игры. В ранних 3.x для получения `PCONFIG.HST` использовался `PCONFIG.EXE` (`PH_DOCS1.RAR → INSTALL.DOC`, «How do I host a new game? (DOS ONLY)»); в PHost 3.2.3.2 PHost уже читает `PCONFIG.SRC` напрямую:
  > «PHOST now reads the PCONFIG.SRC file directly. Thus, the PCONFIG program is no longer used (and is not part of the PHOST 3.x distribution).»
  > — `DOCS.ZIP → new3.htm`
- В дистрибутивах PHost есть шаблоны под разные списки:
  > «PCONFIG.SRC     -- A sample configuration file for the original ship list
  > PCONFIG2.SRC    -- A sample configuration file with alternative combat
  > PCONFIG3.SRC    -- A sample config file with alt-combat and PLIST
  > PCONFIG4.SRC    -- A sample config file for maximal HOST emulation»
  > — `PH_DOCS1.RAR → README.DOC`
  Сам `PCONFIG3.SRC` в FAQ&DOC отсутствует (только упоминается).
- PLIST рекомендует свой `pconfig`:
  > «Конфигурация для PHOST v1.6 поставляется с PLIST. Вы можете менять любые параметры - однако ни в коем случае не меняйте параметры в разделе COMBAT.»
  > — `vf190604.rar → plist22.1`
- PHost 3.4b ввёл `shiplist.txt`:
  > «PHost now reads a file "shiplist.txt", a normal configuration file with two sections. … you can define pconfig parameters in section "phost". The contents of hullfunc.txt can go here, too, in section "hullfunc". If shiplist.txt exists, hullfunc.txt is *not* read.»
  > — `FIDO_ECH/VGA2002.RAR → VGA2002`, сообщение «[Phost 3.4b]» (Roman Zhukov, 18.10.2002)

### 2.4 Что кладут рядом, но что ship list'ом не является

- `RACE.NM`, `PLANET.NM`, `XYPLAN.DAT` — PHost ищет их там же (game → root), и в неформальных обсуждениях их причисляют к «шиплисту»:
  > «Помимо этого, в шиплист могут входить файлы planets.nm и race.nm содержащие измененные названия планет и рас.»
  > — `FIDO_ECH/VGA2002.RAR → VGA2002`, «phost 4.0a & vcr»
  Но формально `files.htm`/`hosting.htm` перечисляют их как отдельные «specification files», а не как ship list.
- `RESOURCE.PLN` — графика кораблей/планет; нужна клиенту и PVCR, но к механике ship list'а не относится (`DOCS.ZIP → pvcr.htm`).
- `HULLSPEC.CC` — расширенное описание корпусов для PCC (только отображение):
  > «This information is used only to display in the `Build Hull' and ship mission screens (`Cloak'). They don't affect the real ship behaviour, the Host uses it's own information.»
  > — `FORMATS.RAR → FILEFMT.TXT`, «HULLSPEC.CC - PCC - Extended Hull Specification»

### 2.5 PLIST 2.2 как пример пакета

Документация PLIST 2.2 (`vf190604.rar`/`vf120305.rar → plist22.1…plist22.4`) описывает:

- альтернативный список для PHost 3.15.x/3.2.x, рассчитанный на альтернативный бой;
- обязательные пять `.DAT`-файлов «одновременно»;
- вариант **PLIST light** (стоимость кораблей вдвое меньше);
- хостовый `pconfig` (в комплекте) и опциональный `hullfunc.txt` (в рекомендациях упомянут `RamScoopFuelPerLY = 1 (если использован hullfunc.txt)`);
- сами корабли, спецфункции и характеристики по расам (огромные таблицы в `plist22.1…4`).

Авторы PLIST (по FIDO):

> «This original PLIST was crafted by Carsten Pinnow, Thomas Voigt, Steffen Pietsch, and Matt Mueller. … For a basic PLIST introduction please read the original PLIST.TXT file document.»
> — `FIDO_ECH/VGA2002.RAR → VGA2002`, сообщение «plist 2.2» (Vladimir Leonov, 14.03.2002)

Историческая запись файла PLIST на BBS:

> «PLIST.ZIP │ 52,241│PHost Alternative Combat List»
> — `FIDO_ECH/VGAP1997.RAR → VGAP1997.JDT` (листинг файловой эхи, 17.03.1997)

### 2.6 Каталог альтернативных списков

Зеркало сайта Shaskov (`sites/Shaskov.rar → files.html`) перечисляет целый FTP-раздел `vgaplanets/ship-lists`:

| Пакет | Размер (по каталогу) |
|---|---|
| Alt List 2 | 22 566 |
| Alt List 3 | 26 321 |
| Alt List 4 | 23 762 |
| Alt List 5 | 14 625 |
| Alt List 6 | 9 307 |
| C List 2 | 15 497 |
| Fleet 2 Data / Doc / Text / Write | 7 361 / 22 646 / 9 483 / 14 537 |
| Heavy Ship List | 12 781 — «for PHost» |
| PHost Ship List (`plist.zip`) | 53 296 |
| Psyborg Shiplist | 26 107 |
| Ryo_Trek | 10 306 |

Там же есть «Ships98 - 119,945 bytes - graphic shiplist viewer» (`sites/Shaskov.rar → files.html`).

---

## 3. (б) Установка на хост

### 3.1 Порядок поиска файлов (главный механизм)

PHost 3.2:

> «PHOST is very friendly when it comes to using alternative ship lists or custom planet layouts. The key behind this is the order in which PHOST looks for its data files. The order is as follows: 1) All game-specific files are expected to be found in the game directory only. 2) All specification files (usually common to many games) are searched for: first in the game directory, and if not found second in the main directory. The specification files referred to in point 2. above are the following: HULLSPEC.DAT ENGSPEC.DAT BEAMSPEC.DAT TORPSPEC.DAT TRUEHULL.DAT RACE.NM PLANET.NM XYPLAN.DAT»
> — `DOCS.ZIP → hosting.htm`, раздел **Alternative Ship Lists and Maps**

То же в PH_DOCS1:

> «Before alternative ship lists and custom universes were born, all games shared the above files (and they all normally reside in the main directory). If a game wants to use an alternative ship list or a custom planet layout, there is no need to swap data files before and after hosting. Simply place all non-standard files in the game directory, where they will be found before their counterparts in the main directory. Games that do not use the non-standard files will still find the original files in the main directory.»
> — `PH_DOCS1.RAR → INSTALL.DOC`, раздел **Alternate Universes**

FAQ PHost 3.2:

> «11. How do I use an ALTLIST with PHOST? You simply place all non-standard data files in the game directory. PHOST searches for all global data files in the game directory first, and if not found, then in the main (root) directory. For example, if there is a HULLSPEC.DAT file in the game directory, PHOST will use it. If not, PHOST will look for a HULLSPEC.DAT file in the main directory.»
> — `PH_DOCS1.RAR → FAQ.DOC` (и `DOCS.ZIP → faq.htm`)

`HULLFUNC.TXT` ищется так же:

> «As is done for the other ship list files, PHOST will look for HULLFUNC.TXT in the game directory first, followed by the root directory if it is not found.»
> — `DOCS.ZIP → hullfunc.htm`

Краткая формулировка из русских материалов:

> «// ПХост сначала ищет требуемые файлы в игровой директории, если их там нет, тогда в корневом каталоге ПХОСТА»
> — `/home/max/DOS_F/FAQ&DOC/Files/pl_files.txt`

### 3.2 Куда физически класть

| Сценарий | `*.DAT`, `HULLFUNC.TXT` | `PCONFIG.SRC` / `shiplist.txt` | `PCONFIG.HST` |
|---|---|---|---|
| Одна игра, стандартный список | главный каталог Planets | каталог игры | каталог игры |
| Одна игра, альтернативный список | каталог игры (перекрывает главный) | каталог игры | каталог игры |
| Несколько игр с разными списками | каждый список в свой каталог игры | каждый в свой каталог игры | каждый в свой каталог игры |

Смысл: PHost берёт первый найденный файл, поэтому файл в каталоге игры «перекрывает» глобальный. Это же означает, что **забытый старый DAT в каталоге игры будет молча использоваться** вместо нового.

### 3.3 Порядок установки (по документам)

1. **Выбрать список** и убедиться, что он совместим с вашим хостом (для PLIST — PHost + альтернативный бой; см. §5).
2. **Положить пять `.DAT`** в каталог игры (или в главный каталог, если список общий для всех игр). Документация PLIST:
   > «Чтобы использовать PLIST - просто замените старые файлы новыми. Это необходимо сделать как на стороне Хоста, так и на стороне игроков.»
3. **Положить `HULLFUNC.TXT`** рядом с `.DAT` (если список его содержит). На PHost 3.4b+ вместо него можно положить `shiplist.txt` в каталог игры; тогда `hullfunc.txt` игнорируется.
4. **Положить `PCONFIG.SRC`** в каталог игры (для PLIST — соответствующий `pconfig`, например `PCONFIG3.SRC` для PLIST + alt-combat). В ранних PHost 3.x затем выполняется `PCONFIG game1` и получается `PCONFIG.HST`; в PHost 3.2.3.2+ `PCONFIG.SRC` читается PHost'ом напрямую (`DOCS.ZIP → new3.htm`).
5. **Задать режим боя:** для PLIST — `AllowAlternativeCombat = Yes`:
   > «Вы должны выбирать PHOST альтернативный бой. Этот список кораблей не имеет смысла при традиционном бое.»
   Для старых списков, сделанных под HOST-бой (например, ALTLIST3), наоборот, рекомендуют оставить альтернативный бой выключенным:
   > «It may be better to leave this option OFF when using an alternative ship list that is not designed to work with PHOST's alternative combat.»
   > — `PH_DOCS1.RAR → CONFIG.DOC`, `AllowAlternativeCombat`
6. **Настроить `PlayerRace`/`MapTruehullByPlayerRace`**, если нужны нестандартные назначения рас (см. §3.4).
7. **Проверить:** `phost -l game1 [каталог-списка]` выводит полный список и создаёт `HULLFUNC.DAT`:
   > «phost -l game1 plist.dat will look for ship list files first in the game1 directory, then in the plist.dat directory, and then display the full ship list to the screen.»
   > — `DOCS.ZIP → hullfunc.htm`
8. **Послать игрокам** те же `.DAT`, `HULLFUNC.TXT`/`HULLFUNC.DAT` и `PCONFIG.SRC` (см. §4).
9. **Сделать бэкап ship-list'а один раз** (файлы не меняются каждый ход):
   > «These are the files you only need to save once, at the beginning of the game or whenever they are modified: RACE.NM XYPLAN.DAT PCONFIG.HST PLANET.NM(*) HULLSPEC.DAT(*) BEAMSPEC.DAT(*) ENGSPEC.DAT(*) TORPSPEC.DAT(*) TRUEHULL.DAT(*)»
   > — `PH_DOCS1.RAR → INSTALL.DOC`, раздел **Backups**

### 3.4 `PlayerRace` и `MapTruehullByPlayerRace`

`TRUEHULL.DAT` содержит 11 слотов по 20 кораблей. Как они индексируются:

> «With MapTruehullByPlayerRace set to Yes, TRUEHULL.DAT is indexed by race number as set by PlayerRace. With MapTruehullByPlayerRace set to No, TRUEHULL.DAT is indexed by player number with no regard for the setting of PlayerRace.»
> — `DOCS.ZIP → faq.htm`

Ограничения:

> «NOTE: This option should only be enabled if all players in a game are using VPA.»
> «NOTE: If any players are playing without racial abilities (i.e., PlayerRace is set to 12 for that player) then MapTruehullByPlayerRace MUST be set to No.»
> — `DOCS.ZIP → config.htm`, `MapTruehullByPlayerRace`; `faq.htm`

Старая формулировка (PHost 3.2):

> «The list of ships available to each race is indexed by player number, not race number. So even if the race number has been modified by this config option, the list of available ships will not change. If a host wishes to truly transform one player into a different race, the TRUEHULL.DAT file will have to be modified accordingly.»
> — `PH_DOCS1.RAR → CONFIG.DOC`, `PlayerRace`

### 3.5 Не-DOS платформы: `PCONVERT`

> «HULLSPEC.DAT -- required, must be processed by PCONVERT; ENGSPEC.DAT -- required, must be processed by PCONVERT; BEAMSPEC.DAT -- required, must be processed by PCONVERT; TORPSPEC.DAT -- required, must be processed by PCONVERT; TRUEHULL.DAT -- required, must be processed by PCONVERT»
> — `PH_DOCS1.RAR → FAQ.DOC`, вопрос 6

`PCONVERT.DOC` перечисляет те же файлы как «not required but converted if found» при обычной конвертации, а в non-DOS инструкции `INSTALL.DOC` они входят в обязательный набор общих данных:

> «The files need to be converted to the platform-specific format. … pconvert -f -p tmpdir global»
> — `PH_DOCS1.RAR → INSTALL.DOC`, «How do I host a new game? (non-DOS platforms)»

### 3.6 HOST и PHOST

- Оригинальный HOST (DOS) и большинство DOS-утилит ищут `*.DAT` в текущем рабочем каталоге:
  > «These other programs all expect to find global data files (*.DAT and others) in the current working directory hence they all expect to be run from the main directory. PHOST programs all accept full pathname specifications …»
  > — `PH_DOCS1.RAR → INSTALL.DOC`
- PLIST требует именно PHost. В обсуждениях различают `AltList` (работал на HOST) и `PList` (PHost):
  > «Нет - там был AltList, а не PList.»
  > — `FIDO_ECH/VGA2002.RAR → VGA2002`, «Re: mc» (Ilya Lebedev, 14.03.2002)
- Хосты в правилах игр объявляют, какой список используется:
  > «- ShipList - стандартный.» (`HOSTLIST.ZIP → CB.RUL`)
  > «- shiplist - стандартный» (`HOSTLIST.ZIP → VVV.RUL`)
  > «Стандартный combat, стандартный ship-list.» (`HOSTLIST.ZIP → WE.RUL`)

---

## 4. (в) Установка на клиент

### 4.1 Что должен прислать хост

> «If you are playing in a game with a non-standard ship list, your host should have sent you the following files: HULLSPEC.DAT ENGSPEC.DAT BEAMSPEC.DAT TORPSPEC.DAT TRUEHULL.DAT HULLFUNC.TXT or HULLFUNC.DAT (optional)»
> — `DOCS.ZIP → playing.htm`, **Alternative Ship Lists**

PLIST-документация говорит то же: файлы нужны «на стороне Хоста, так и на стороне игроков» (`plist22.1`).

### 4.2 Куда класть

- **VPA / WinPlan:**
  > «If you are using the VPA or WinPlan client programs, simply place the ship list data files in your game subdirectory. VPA and WinPlan will recognize and use those files instead of the original ship list files.»
  > — `DOCS.ZIP → playing.htm`
- **VPA отдельно:**
  > «Just place custom data files into the current game directory (this directory is specified as the 2nd command line parameter for VPA). VPA first searches for data files in this directory, then in the current directory.»
  > «After finishing a game where you were using custom data files (like XYPLAN.DAT, HULLSPEC.DAT, HULLFUNC.DAT, etc.) don't forget to delete these files from the game directory before starting another game …»
  > — `DOCS.RAR → VPA.FAQ` (VPA 3.51)
- **PVCR:** каталог игры — боевые файлы, `PCONFIG.SRC`, `RACE.NM`; корневой каталог — `BEAMSPEC.DAT`, `HULLSPEC.DAT`, `RESOURCE.PLN`:
  > «The RootDir parameter specifies the master directory i.e., the directory in which the VGA Planets data files (e.g., BEAMSPEC.DAT, HULLSPEC.DAT, RESOURCE.PLN, etc.) are expected to be found.»
  > — `DOCS.ZIP → pvcr.htm`
- **Сторонняя утилита INCEPT:**
  > «UNIVERSAL DATA FILES (either in game directory or current directory): XYPLAN.DAT PLANET.NM RACE.NM HULLSPEC.DAT»
  > — `PIRATE.ZIP → INCEPT-1.ZIP → README.TXT`

### 4.3 `HULLFUNC.TXT` / `HULLFUNC.DAT` и `HULLSPEC.CC`

- Хост должен прислать `HULLFUNC.TXT` для справки и может прислать `HULLFUNC.DAT` для утилит (`DOCS.ZIP → hullfunc.htm`).
- VPA и EchoView поддерживают HULLFUNC-интерфейс; старые клиенты могут не знать о кастомных спецфункциях:
  > «With most client programs (such as DOS Planets) you will find that the client program will not let you select a Cloak mission unless the ship is one that the client program recognizes as being cloak-capable. … The VPA 3.51 program is an alternative DOS-based client program that is more flexible in letting you set missions.»
  > — `DOCS.ZIP → hullfunc.htm`
- Поддержка hull functions в VPA наращивалась сборками:
  > «vpa-3.62c+hullfunc.zip 304k Jan 16 2006 … vpa-3.63-beta2.zip 307k Jul 22 2007 VPA 3.63 Beta 2. - Includes full support for hull-functions a la PHost 4, configurable base/fighter costs, and countless bugfixes»
  > — `/home/max/DOS_F/FAQ&DOC/Files/pl_files.txt`
- PCC читает `hullfunc.txt`/`shiplist.txt` напрямую (сообщение о PCC 1.1.12 в `FIDO_ECH/VGAP2005.RAR → VGAP2005.JDT`: «It now reads hullfunc.txt/shiplist.txt directly»); `HULLSPEC.CC` нужен PCC для отображения (`FORMATS.RAR → FILEFMT.TXT`).

### 4.4 Просмотр боёв (PVCR)

- Для PLIST нужен PVCR, совместимый с PLIST:
  > «It allows the display of more than 24 fighters and up to 20 beams and tubes. This makes PVCR compatible with the new PLIST alternative ship list.»
  > — `PH_DOCS1.RAR → NEW32.DOC` (PVCR 2.11+)
- В эхе обсуждали, что игрокам нужно раздавать не только `*.dat`, но и текстовые файлы списка:
  > «Из архива плиста 2.2 я в хостовую директорию скинул и *.dat и *.txt файлы. Насколько я понимаю, игрокам достаточно раздать только *.dat? Или *.txt тоже надо? … Надо, а также не забудь HTML ;) … надо версию ПХоста тоже брать поновее.»
  > — `FIDO_ECH/VGA2003.RAR → vga2003`, «Просмотр боев (плист)» (Alex Sheludyakoff / Dmitriy Romanov, 20–21.10.2003)
- Свежая версия PVCR/PCC важна: «You should also upgrade to the latest version because the previous one has a severe bug (it does not read shiplist.txt correctly).» (`FIDO_ECH/VGAP2004.RAR → VGAP2004.JDT`, анонс PCC II).

### 4.5 После игры

Удалить из каталога игры временные `HULLSPEC.DAT`, `HULLFUNC.DAT`, `XYPLAN.DAT` и т. п., иначе следующий список будет читаться неправильно (`DOCS.RAR → VPA.FAQ`; та же мысль в `/home/max/DOS_F/FAQ&DOC/Files/pl_files.txt`: «Если игра на нестандартном шиплисте, то в файлах игрока должны быть все спецификации!»).

---

## 5. (г) Совместимость и подводные камни

### 5.1 PLIST совместим только с PHost (и с альтернативным боем)

> «Из-за этих особенностей его можно использовать только на PHOST (версии 3.15.*.* и 3.2.*.*).»
> «Вы должны выбирать PHOST альтернативный бой. Этот список кораблей не имеет смысла при традиционном бое.»
> — `vf190604.rar → plist22.1`

Обсуждения PLIST 2.2/2.31b/2.4 в эхах 2002–2003 гг. шли уже применительно к PHost 3.3/3.4/4.0, т. е. «версии 3.15/3.2» в документе 2.2 исторически устарели; важно, что PLIST остаётся PHost-специфичным.

### 5.2 Один и тот же список у хоста и игроков

> «If you do not correctly install the alternative ship list, you will get Red Alert errors from PHOST!»
> — `DOCS.ZIP → playing.htm`

> «Is your game using an alternative ship list or a custom planetary map? If so, make sure you've followed your host's instructions regarding the setup of the custom data files. Otherwise, if you are using one ship list and your host is using another, then when you build a ship it will cost a different amount from what PHOST thinks it should cost, and the difference in minerals and money is what triggers the red alert.»
> — `PH_DOCS1.RAR → FAQ.DOC`, вопрос 18 (и `DOCS.ZIP → faq.htm`)

Игроки должны получать точный список у хоста; пример объявления в эхе: «PLIST_22 NEED FOR THIS GAME.» (`FIDO_ECH/VGA2002.RAR → VGA2002`, «(Pantera) Нужна замена КОЛОНИСТА», Ilya Lebedev, 30.01.2002).

### 5.3 `HOST` жёстко зашивает спецфункции корпусов

> «Information whether a hull has a cloaking device is hard-coded in PLANETS.EXE / SHIPS.EXE / HOST.EXE. … Information on Gravitonic Accelerators and other 'bells and whistles' is also hard-coded and can't be changed in custom ship lists.»
> — `FORMATS.RAR → FILEFMT.TXT`, «HULLSPEC.DAT - Starship Hulls»

`HULLFUNC.TXT` PHost 3+ снимает это ограничение (`DOCS.ZIP → hullfunc.htm`), но только на PHost. Под HOST альтернативный список меняет характеристики, а не спецспособности.

### 5.4 Фиксированные размеры и контрольная сумма DOS `PLANETS.EXE`

> «The ship specification files need to have a fixed size: - BEAMSPEC.DAT 360 bytes - ENGSPEC.DAT 598 bytes (4 bytes too much) - HULLSPEC.DAT 6300 bytes - TORPSPEC.DAT 470 bytes (90 bytes too much). PLANETS.EXE calculates a checksum each time it is started to prevent using modified files. The sum of all bytes of these 4 files must be exactly 338817. Otherwise Planets refuses to run with the message "ERROR: Main data files have been tampered with."»
> — `FORMATS.RAR → FILEFMT.TXT`, «FIXED DATA»

Это ограничение DOS-клиента, а не PHost. Важно: `TRUEHULL.DAT` в эту контрольную сумму не входит.

### 5.5 Максимум 105 корпусов

> «The number of possible starship hulls needs to be 105 or less, although the game concept would allow up to 220 different hulls. The host simply refuses to build ships with a higher number.»
> — `FORMATS.RAR → FILEFMT.TXT`

`HULLSPEC.DAT` = 105 × 60 байт; `#define N_HULLS 105` также в `STRUCT` (FIDO-сообщение с C-структурами: `hullspec_t`, `vcr_hull_t`).

### 5.6 `HULLFUNC.TXT`: порядок, имена и пустой файл

- Файл интерпретируется последовательно; `Initialize = Default`/`Clear` стирают всё, что было выше.
- `Hull = <имя>` зависит от `HULLSPEC.DAT`; `Hull = <номер>` — нет.
- Пустой файл = все спецфункции выключены.
- `HULLFUNC.DAT` PHost не читает.
- На PHost 3.4b+ при наличии `shiplist.txt` файл `hullfunc.txt` **не читается**.

### 5.7 `shiplist.txt` vs `pconfig.src`

В 2003–2004 гг. в эхе описали болезненную миграцию: часть опций перенесли из `pconfig.src` в `shiplist.txt` без предупреждения, а в `pconfig.src` закомментировали. Симптом — предупреждения вида `WARNING: pconfig.src: default value used: 'EModBayRechargeRate = 1,2,3,4'` при просмотре боя. Рецепт: брать `pconfig` от самого PLIST'а или раскомментировать/перенести опции:

> «это весьма конкретные глюки в голове у разработчиков пхоста и плиста. … когда-то эти опции перенесли в shiplist.txt никого не предупредив. а в pconfig.src закомментировали. … раскомментируй (или перенеси) и все будет нормально.»
> — `FIDO_ECH/VGAP2004.RAR → VGAP2004.JDT` (04.05.2004)

> «Хинт: возьми стандартный pconfig от Plist'а (не тот, что идет в комплекте Пхоста, а имеено от Плиста) и экспериментируй с ним.»
> — `FIDO_ECH/VGA2003.RAR → vga2003`, «phost 4.0a & vcr»

### 5.8 Версии PLIST и PHost должны сочетаться

В эхе 2002–2003 гг. обсуждали PLIST 2.2 → 2.31b → 2.4 и соответствующие версии PHost; советовали «надо версию ПХоста тоже брать поновее» (`FIDO_ECH/VGA2003.RAR → vga2003`, «Просмотр боев (плист)»). Документация PLIST 2.2 при этом ссылается на PHost 3.15/3.2.

### 5.9 `MapTruehullByPlayerRace`

- `Yes` — `TRUEHULL.DAT` индексируется по эффективной расе (`PlayerRace`), но только если все игроки используют VPA.
- `No` — по номеру игрока; хост сам правит `TRUEHULL.DAT`.
- При `PlayerRace = 12` (без расовых способностей) обязательно `No`.

### 5.10 Прочие ловушки

- **Старые файлы в каталоге игры перекрывают новые глобальные.** PHost берёт первый найденный файл; чистить каталог после смены списка.
- **`HULLSPEC.CC` не влияет на поведение хоста**, но может заставить клиент предложить миссию Cloak для корабля, который на самом деле не cloaks; старые хосты могут разрешить, новые — заблокировать (`FORMATS.RAR → FILEFMT.TXT`, «HULLSPEC.CC»).
- **`ALTPLN18.ZIP` не содержит `HULLSPEC.DAT`**, хотя `FILE_ID.DIZ` его обещает: в архиве только `RESOURCE.PLN`, `TECH.MOF`, `FILE_ID.DIZ`. Нельзя считать графический пакет ship-list'ом.
- **Не менять файлы посреди хостинга:** «Add-on programs may change these files in the middle of hosting, although the effects of doing so are unpredictable at best.» / «The HULLFUNC.TXT file is closed. Add-on programs may change the set of special hull functions, although the effects of doing so in the middle of hosting may lead to surprises.» (`DOCS.ZIP → develop.htm`).
- **PLIST и PLIST light** различаются стоимостью кораблей вдвое; хост и игроки должны играть в один вариант (`plist22.1`).
- **`PCONFIG3.SRC` в FAQ&DOC отсутствует** — он упоминается в `README.DOC`/`NEW32.DOC`, но поставляется с PHOST/PLIST.

---

## 6. (д) Цитаты-выдержки

### 6.1 Определение и состав

> «These are the files that collectively describe a "ship list". PHOST will search for these files in either the game directory or the main directory.
> HULLSPEC.DAT — Data for all the ship hulls
> ENGSPEC.DAT — Data for all engines
> BEAMSPEC.DAT — Data for all beam weapons
> TORPSPEC.DAT — Data for all torpedos and tubes
> TRUEHULL.DAT — Data describing the ships which each player is allowed to build
> HULLFUNC.TXT/HULLFUNC.DAT — This optional file is used to indicate a custom hull function configuration to PHOST.»
> — `DOCS.ZIP → files.htm`

> «Collectively, these files are referred to as "a ship list". PLIST is one example of an alternative ship list, and is highly recommended for use with PHOST.»
> — `DOCS.ZIP → playing.htm`

> «Note that the first 5 files represent a "ship list" such as the original ship list, or ALTLIST3, or PLIST.»
> — `PH_DOCS1.RAR → INSTALL.DOC`

### 6.2 Размещение и поиск

> «The specification files referred to in point 2. above are the following: HULLSPEC.DAT ENGSPEC.DAT BEAMSPEC.DAT TORPSPEC.DAT TRUEHULL.DAT RACE.NM PLANET.NM XYPLAN.DAT»
> — `DOCS.ZIP → hosting.htm`

> «Simply place all non-standard files in the game directory, where they will be found before their counterparts in the main directory.»
> — `PH_DOCS1.RAR → INSTALL.DOC`

> «// Если хотите использовать отличные от стандартных шиплисты, то все нужные файлы нужно расположить в игровой директории … ПХост сначала ищет требуемые файлы в игровой директории, если их там нет, тогда в корневом каталоге ПХОСТА … Естессно те же файлы нужно положить в игровую директорию клиента обычно если игра стандартная они не высылаются. Если игра на нестандартном шиплисте, то в файлах игрока должны быть все спецификации!»
> — `/home/max/DOS_F/FAQ&DOC/Files/pl_files.txt`

### 6.3 PLIST

> «PLIST - альтернативный список кораблей для VGA Planets. В PLIST используются корабли с количеством до 20 отсеков для истребителей, единиц торпедного и лучевого оружия. Формулы боя в PLIST также отличаются от стандартных. Из-за этих особенностей его можно использовать только на PHOST (версии 3.15.*.* и 3.2.*.*).»
> «Чтобы использовать PLIST - просто замените старые файлы новыми. Это необходимо сделать как на стороне Хоста, так и на стороне игроков.»
> «Конфигурация для PHOST v1.6 поставляется с PLIST. Вы можете менять любые параметры - однако ни в коем случае не меняйте параметры в разделе COMBAT.»
> «RamScoopFuelPerLY = 1 (если использован hullfunc.txt)»
> — `vf190604.rar → plist22.1` (то же в `vf120305.rar`)

### 6.4 HULLFUNC

> «In PHOST 3, a new feature is introduced that removes this association between special functions and fixed hull numbers. A new ship list file, HULLFUNC.TXT, is used to specify these associations directly, allowing for total flexibility in ship list design or game customization.»
> «PHOST reads the HULLFUNC.TXT file and writes to the HULLFUNC.DAT file. PHOST will never write to the HULLFUNC.TXT file, nor will it read from or otherwise make use of the HULLFUNC.DAT file. The HULLFUNC.DAT file is strictly for use by other programs.»
> «An empty HULLFUNC.TXT file means that there will be no special functions associated with any hulls … Do not leave the HULLFUNC.TXT file empty unless this is your intention.»
> «using a hull name is ship-list dependent, while using a hull number is not.»
> — `DOCS.ZIP → hullfunc.htm`

> «PHost now reads a file "shiplist.txt", a normal configuration file with two sections. … If shiplist.txt exists, hullfunc.txt is *not* read.»
> — `FIDO_ECH/VGA2002.RAR → VGA2002`, «[Phost 3.4b]» (18.10.2002)

### 6.5 Определение шиплиста «из эхи»

> «beamspec.dat torpspec.dat engspec.dat hullspec.dat truehull.dat образуют т.н. шиплист. В первых четырех из этих пяти файлов хранятся данные об корпусах и оборудовании кораблей. Пятый файл представляет собой "карту" того, какие корпуса какая раса может строить. Дополнительно, на Пхосте в шиплист может входить файл hullfunc.txt … Помимо этого, в шиплист могут входить файлы planets.nm и race.nm …»
> «Существуют программы (пр: peng), позволяющие изменять шиплист. … редактор шиплиста декомпилирует двоичные файлы в текстовый вид … После правки, текстовые файлы компилируются обратно в двоичную форму с одновременной проверкой их корректности.»
> — `FIDO_ECH/VGA2002.RAR → VGA2002`, «phost 4.0a & vcr», Roman Zhukov, 31.10.2003

### 6.6 Клиент

> «If you are using the VPA or WinPlan client programs, simply place the ship list data files in your game subdirectory. VPA and WinPlan will recognize and use those files instead of the original ship list files. If you do not correctly install the alternative ship list, you will get Red Alert errors from PHOST!»
> — `DOCS.ZIP → playing.htm`

> «Just place custom data files into the current game directory … VPA first searches for data files in this directory, then in the current directory. After finishing a game where you were using custom data files (like XYPLAN.DAT, HULLSPEC.DAT, HULLFUNC.DAT, etc.) don't forget to delete these files from the game directory …»
> — `DOCS.RAR → VPA.FAQ`

> «The RootDir parameter specifies the master directory i.e., the directory in which the VGA Planets data files (e.g., BEAMSPEC.DAT, HULLSPEC.DAT, RESOURCE.PLN, etc.) are expected to be found.»
> — `DOCS.ZIP → pvcr.htm`

### 6.7 Ограничения

> «The sum of all bytes of these 4 files must be exactly 338817. Otherwise Planets refuses to run with the message "ERROR: Main data files have been tampered with."»
> «Information on Gravitonic Accelerators and other 'bells and whistles' is also hard-coded and can't be changed in custom ship lists.»
> «The number of possible starship hulls needs to be 105 or less …»
> — `FORMATS.RAR → FILEFMT.TXT`

### 6.8 История и каталог

> «In designing his alternative ship list Jan & his group set out with the following aims: To give each player the highest possible number of ships to choose from and to ensure that those ship list were balanced no mattter what host configuration was used.»
> «A Berlin group (Pinnow, Voigt, Pietsch & Mueller) has released an alternative ship list which attempts to put all races on a equal level, make torps and beams more valuable than fighters, delay the 500 ship limit …»
> — `PLN03H.ZIP → PLANET03.HLP` (Planeteer #3)

> «There are many alternate ships lists in circulation and hosts sometimes create their own. Some of these are really nice, but others really hose the Privateers. … If the ship list is non-standard and the host won't provide it before you select your race - go elsewhere.»
> — `PLN09P.ZIP → planet09.pdf`, «So You Wanna Be A Privateer - Part 1» (Mark R. Wilmot)

> «Here people can download Planeteer issues, Psyborg's alt-ship list and playing guides.»
> — `PLN10P.ZIP → planet10.pdf`

---

## 7. Самопроверка: что просмотрено

### 7.1 Архивы, перечисленные в задании

| Архив | Содержимое | Результат |
|---|---|---|
| `DOCS.ZIP` | PHost 3.2.3.2 HTML-доки | **Находки:** `hullfunc.htm`, `hosting.htm`, `playing.htm`, `files.htm`, `faq.htm`, `config.htm`, `features.htm`, `develop.htm`, `utildata.htm`, `new3.htm`, `readme.htm`, `pvcr.htm` |
| `DOCS.RAR` | VPA 3.51 FAQ/доки + `HOST320.DOC`, `PLANETS.DOC` | **Находка:** `VPA.FAQ` (custom data files в каталоге игры); `VPAFAQ.RUS` |
| `HOSTS.RAR` | `VVV & Grizzly hosts` (HTML) | Упоминаний ship list нет |
| `FORMATS.RAR` | `FILEFMT.TXT`, `plan_map.h`, PCC-format HTML | **Находки:** размеры/чек-сумма, `HULLSPEC.DAT`, `TRUEHULL.DAT`, `HULLSPEC.CC` |
| `PH_DOCS1.RAR` | PHost 3.2 plain-доки | **Находки:** `INSTALL.DOC`, `FAQ.DOC`, `CONFIG.DOC`, `README.DOC`, `UTILDATA.DOC`, `NEW32.DOC`, `CHANGES.DOC`, `PCONVERT.DOC`, `FORMULAS.DOC` |
| `PHFAQ101.RAR` | PDK + race docs PHost FAQ | **Находка:** `PDK/SHIPCOST.CPP` читает 5 DAT-файлов + `RACE.NM` |
| `PHFAQ100.EXE` | RAR-SFX с PDK/FAQ v100 | **Находка:** `PDK/SHIPCOST.CPP`; прочего ship-list текста нет |
| `PLN_FAQ1.ZIP` | VPA FAQ (PLN_FAQ.000/001) | Упоминаний ship list нет |
| `QREF200.ZIP` | `QREF2.TXT` — стандартный reference sheet (двигатели, оружие, корпуса) | Не документ о подключении; полезен как эталон стандартных характеристик |
| `PLN01H.ZIP` | Planeteer #1 (HLP) | Упоминаний ship list нет |
| `PLN02H.ZIP` | Planeteer #2 (HLP) | Упоминаний ship list нет |
| `PLN03H.ZIP` | Planeteer #3 (HLP) | **Находка:** статья об альтернативных ship list'ах (Jan's group, Berlin group) |
| `PLN04H.ZIP` | Planeteer #4 (HLP) | Упоминаний ship list нет |
| `PLN05H.ZIP` | Planeteer #5 (HLP) | Упоминаний ship list нет |
| `PLN09P.ZIP` | Planeteer #9 (PDF) | **Находка:** статья Privateer — вопрос об альтернативном ship list |
| `PLN10P.ZIP` | Planeteer #10 (PDF) | **Находка:** упоминание Psyborg's alt-ship list в разделе загрузок |
| `PLNTR7-8.ZIP` | Planeteer #7/8 (HLP + TXT readme) | Упоминаний ship list нет |
| `PLANET06.ZIP` | Planeteer #6 (HLP) | Упоминаний ship list нет |
| `PIRATE.ZIP` | `PIRATE.TXT` + `INCEPT-1.ZIP` | **Находка:** `INCEPT/README.TXT` требует `HULLSPEC.DAT` в каталоге игры или текущем |
| `FEDS.ZIP` | `FEDS.DOC` (Word 6) | Упоминаний ship list нет |
| `HITTABLE.ZIP` | `HITTABLE` — таблица оружие/щиты | Упоминаний ship list нет |
| `MOVEMENT.ZIP` | `movement_w9_*.txt`, `move.pas`, `plot.pl` | Упоминаний ship list нет |
| `PLAYERS.RAR` | Подборка доков 18 игроков | Упоминаний ship list нет |
| `ALTPLN18.ZIP` | `RESOURCE.PLN`, `TECH.MOF`, `FILE_ID.DIZ` | `FILE_ID.DIZ` обещает `HULLSPEC.DAT`, но в архиве его нет; реального ship-list контента нет |
| `vf120305.rar` | VPL3 FAQ (12.03.2005) | **Находка:** `plist22.1…4` |
| `vf190604.rar` | VPL3 FAQ (19.06.2004) | **Находка:** `plist22.1…4` |

### 7.2 Дополнительно просмотрено

| Источник | Содержимое | Результат |
|---|---|---|
| `HOSTLIST.ZIP` | Host-List Edward Pukhov + `.RUL` | **Находки:** `CB.RUL` «ShipList - стандартный», `VVV.RUL` «shiplist - стандартный», `WE.RUL` «стандартный ship-list», `SDS.RUL` `MapTruehullByPlayerRace = Yes` |
| `RULES.RAR` | Наборы правил хостов | Те же формулировки о стандартном ship list (`AH.RUL`, `CH.RUL`, `DDH.RUL`, `SDS.RUL`) |
| `STRAT.RAR` | Стратегические статьи | Упоминаний ship list нет |
| `VPAFAQ.ZIP` | VPA FAQ | **Находка:** `VPA.FAQ` — custom data files в каталоге игры |
| `VPFAQ666.RAR` | Коллекция FAQ (1998) | `VPLIST.BBS` — это индекс FAQ, а не PLIST; `VP_GAME_.FAQ` перечисляет 5 DAT-файлов; отдельных ship-list доков нет |
| `VPLFAQ.RAR` | VPL FAQ | `vp_game_.faq` перечисляет 5 DAT-файлов |
| `DNEPR.ZIP` | `DNEPR.TXT`, JPG | Упоминаний ship list нет |
| `SUNTZI.ZIP` | `SUNTZI.TXT` | Упоминаний ship list нет |
| `VGAPL3R.ZIP` | `VGAPL3R.DOC` | Упоминаний ship list нет |
| `VGACHALG.ZIP` | `RIFTWAR.TXT`, `PLANET.RFT`, `XYPLAN.RFT`, PCX | Упоминаний ship list нет |
| `VGASAVER.ZIP` | Screen saver | Не относится |
| `FWBMP.ZIP` | BMP-графика | Не относится |
| `CODES.RAR` | `CODES.TXT` | Упоминаний ship list нет |
| `TUT1234.ARJ` | Туториал PL3 (`TUTOR1-4.TXT`, `FCODE.TXT`) | Упоминаний ship list нет |
| `C070997.ZIP` | Лог конференции с Tim Wisseman (07.09.1997) | Упоминаний ship list нет |
| `HST321.HTM` | WinPlan 3.52.018 help | Упоминаний ship list нет |
| `VGAPHINT.TXT` | Hints v.9 (1994) | Упоминаний ship list нет |
| `STRUCT` | FIDO-сообщение с C-структурами (`hullspec_t`, `vcr_hull_t`, `#define N_HULLS 105`) | **Находка:** техническое описание бинарных структур |
| `PDK/SHIPCOST.CPP` | Пример PDK | **Находка:** требует `RACE.NM` + 5 DAT-файлов в GameDirectory |
| `Files/pl_files.txt` | Список файлов | **Находка:** раздел «SHIP LIST» с комментариями; порядок поиска ПХоста; VPA hullfunc-сборки |
| `FIDO_ECH/VGA2000.RAR … VGAP2005.RAR`, `VGAP19~1.RAR` (16 архивов) | Эхоконференции за 1995–2006 | **Находки:** обсуждения PLIST/PHost/hullfunc/shiplist.txt; процитированы `VGA2002`, `VGA2003`, `VGAP2004`, `VGAP2005`. В сообщениях с заголовками найдено около 840 PLIST/shiplist-сообщений; в отчёт вошли ключевые ветки |
| `sites/Shaskov.rar` | Зеркало сайта Shaskov (HTML) | **Находки:** каталог альтернативных ship list'ов (`files.html`), упоминания разных shiplist'ов у хостов (`hostlist.html`) |
| Корневые `*.TXT/*.SUX/*.HTM` (`RACE_*.TXT`, `FLEET.TXT`, `CLOAKING.TXT`, `TABLES.TXT`, `VGAPHINT.TXT` и др.) | Игровые доки | Упоминаний ship list нет |

### 7.3 Что не просматривалось

- Файлы, перечисленные в `FILES.BBS`, но отсутствующие в каталоге: `RLIST97.ARJ`–`RLIST99.ARJ`, `RLIST102.ARJ`–`RLIST106.ARJ`, `VCR5.ZIP`, `FEDPLN.ZIP` (их нет на диске).
- Внутренние сообщения `*.JHR/*.JDX/*.JLR` FIDO-эх — это индексы/заголовки; их текстовые копии в `VGA20xx`/`JDT` просмотрены (кроме `VGAP2006`, для которого есть только `vgap2006.jdt`; в нём найден только фрагмент про `HULLFUNC.TXT` и `SHIPLIST.TXT`).
- PHost 4.1 и его документы не входят в FAQ&DOC; они разобраны в соседнем отчёте `C_phost_semantics.md`.
- Из ~840 PLIST/shiplist-сообщений FIDO разобраны не все: отобраны ветки про установку, версии и совместимость; остальные касаются баланса, стратегий и конкретных кораблей PLIST.

---

## 8. Итог

Механизм подключения альтернативного ship list'а в документах FAQ&DOC выглядит так:

1. **Пакет** = пять бинарных `.DAT` (корпуса, двигатели, лучи, торпеды, распределение корпусов), опционально `HULLFUNC.TXT` (PHost 3.x) или `shiplist.txt` (PHost 3.4b+), плюс соответствующий `pconfig`.
2. **На хосте** все файлы кладутся либо в главный каталог, либо (для отдельной игры) в каталог игры; PHost ищет сначала в каталоге игры, затем в корневом. Конфигурация (`PCONFIG.SRC`/`shiplist.txt`) — только в каталоге игры. Проверка — `phost -l`.
3. **На клиенте** те же файлы (и `HULLFUNC.TXT`/`HULLFUNC.DAT` для справки/утилит) кладутся в каталог игры; VPA/WinPlan/PVCR сами находят их и используют вместо стандартных. При расхождении — Red Alert.
4. **Совместимость** определяется типом списка (PLIST — только PHost + alt-combat), версиями PHost/PLIST/PVCR, режимом `MapTruehullByPlayerRace` и точным совпадением файлов у хоста и игроков.
