# D_client_vpa — что нужно клиенту VPA при нестандартном ship-list

**Этап:** M6-shiplists
**Дата:** 2026-12-10
**Роль:** исследование клиентской стороны VPA (subagent)
**Артефакт:** только этот отчёт; файлы проекта не изменялись. Все опыты —
на временных копиях в `/tmp/opencode`.

---

## 0. Краткий ответ

1. **Клиенту VPA нужен полный комплект spec-.DAT, совпадающий с хостом:**
   `HULLSPEC.DAT`, `TRUEHULL.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`,
   `TORPSPEC.DAT`, плюс `RACE.NM`, `PLANET.NM` (`STORM.NM` — опционально),
   `PCONFIG.SRC` (для PHost) и `MISSION.INI`. Без любого из обязательных
   `.DAT`/`.NM` VPA завершается с `Can't read file <имя>`.
2. **`HULLFUNC.DAT` клиенту VPA 3.67.6 не нужен: он его вообще не открывает.**
   Вместо него VPA читает текстовый `HULLFUNC.TXT` — ровно с таким именем
   (верхний регистр!), только из каталога игры. Если файла нет, VPA молча
   использует встроенный набор функций стандартного списка.
3. **`SHIPLIST.TXT` клиенту не нужен.** Это конфигурация хоста PHost;
   VPA 3.67.6 не открывает её ни в каталоге игры, ни в текущем каталоге
   (проверено strace).
4. В `VPA/` собственных копий spec-.DAT нет (только `DISTTABL.DAT` и
   `STORM.NM`). Проект доставляет их через `SPEC_FILES` из каталога игры или
   `assets/`; `HULLFUNC.TXT` в `SPEC_FILES` отсутствует, а `HULLFUNC.DAT` —
   присутствует.

---

## 1. Источники и метод

| Источник | Что использовано |
|---|---|
| `/home/max/Coding/VPA/test_host/VPA/` | живой клиент `VPA` 3.67.6 (Linux), `HOWTO.en.md`, `VPA.HLP`, `VPA_RUS.HLP`, `VPA.MSG`, `DISTTABL.DAT`, `EXAMPLES/VPA.INI` |
| `/home/max/DOS_F/VPA367/`, `VPA/`, `VPA351E/`, `VPA383/` | `DOC/VPAFAQ.TXT`, `DOC/WHATSNEW.*`, `DOC/VPAINI.TXT`, `DOC/EXTFEAT.TXT`, `HST.DAT/*.TXT`, `C2NU.PL` |
| `/home/max/DOS_F/CLIENTS/VPA/3_61/vpa-3.61b-src.zip` | исходники VPA 3.61b (распакованы в `/tmp/opencode/vpa-src`) — эталон логики чтения файлов |
| `/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML/` | документация PHost про `shiplist.txt`/`hullfunc.txt` |
| `/home/max/Coding/VPA/test_host/clients/PL1_host_game_1_11/` | живой клиентский каталог |
| `/home/max/Coding/VPA/test_host/vgap_host/linking.py` | `SPEC_FILES` и логика копирования |

Дополнительно поведение **фактического бинарника** `VPA` 3.67.6 проверено
экспериментально: запуск `./VPA 1 <game-dir> /B` под `strace -f -e trace=%file`
(в `/B` VPA работает без графики), а также интерактивный запуск под Xvfb.
Версия подтверждается баннером:
`-= VGA Planets Assistant 3.67.6 (c) 1993-98 Alex V. Ivlev, 2002-14 VPA Team (c) 2026 VPA-Linux Pablo Romano =-`.

Исходники 3.61b старше бинарника 3.67.6, поэтому они используются как
объяснение логики; все критичные утверждения ниже проверены на живом
бинарнике.

---

## 2. Что читает VPA и откуда

### 2.1 Порядок поиска: каталог игры → текущий каталог

`VPADATA.PAS` (VPA 3.61b), функция `OpenData`:

```pascal
function OpenData (var f:file; name:filename; mustbe:boolean) : boolean;
  begin
    OpenData:=No;
    FileMode:=0;
    Assign(f,addir+name);          { addir = каталог игры (2-й параметр) }
    Reset(f,1);
    if (IOResult<>0) or (FileSize(f)=0) then
    begin
      Assign(f,name);              { затем текущий каталог }
      Reset(f,1);
      if (IOResult<>0) or (FileSize(f)=0) then
        if mustbe then begin Writeln(#13#10'Can''t read file ',name); Halt end
                  else Exit;
    end;
    OpenData:=Yes;
  end;
```

То же словами в документации VPA:

> `VPAFAQ.TXT` (VPA367/DOC, «Custom game parameters»):
> «Just place custom data files into the current game directory (this
> directory is specified as the 2nd command line parameter for VPA). VPA
> first searches for data files in this directory, then in the current
> directory.»

> `HOWTO.en.md`, §2: «**In either the VPA directory or the game directory** —
> the **game directory is searched first**, so a copy there takes precedence
> over the one in the VPA directory (handy when your host uses a modified
> ship list)».

В проекте `launch_client()` делает `cd` в каталог VPA и передаёт клиентский
каталог вторым аргументом (`linking.py:1302-1306`), поэтому на практике
`addir` = клиентский каталог, а «текущий каталог» = `VPA/`.

Эксперимент подтвердил порядок: при наличии `hullspec.dat` в каталоге игры
VPA открывает именно его; если убрать его из каталога игры, VPA открывает
`HULLSPEC.DAT` из текущего каталога (каталога установки VPA):

```
open("/tmp/opencode/vpa-probe/gameP/hullspec.dat", O_RDONLY) = 3
open("/tmp/opencode/vpa-probe/gameQ/HULLSPEC.DAT", O_RDONLY) = -1 ENOENT
open("HULLSPEC.DAT", O_RDONLY) = 3
```

### 2.2 Обязательные файлы при старте

`VPAINIT.PAS`, `LoadPlanetsData` (VPA 3.61b), флаг `mustbe=Yes`:

```pascal
OpenData(f,'PLANET.NM',Yes);
...
if OpenData(f,'STORM.NM',No) then ...
OpenData(f,'RACE.NM',Yes);
...
OpenData(f,'BEAMSPEC.DAT',Yes);
...
OpenData(f,'TORPSPEC.DAT',Yes);
...
OpenData(f,'ENGSPEC.DAT',Yes);
...
OpenData(f,'TRUEHULL.DAT',Yes);
...
OpenData(f,'HULLSPEC.DAT',Yes);
```

`RESOURCE.PLN` и `VPA.HLP` тоже открываются как обязательные (`mustbe=Yes`):
`VPAINIT.PAS:1122` (`OpenFile(f,ResName,0,Yes)`) и `VPAINIT.PAS:1541`
(`OpenFile(helpfile,HelpName,0,Yes)`). `DISTTABL.DAT` обязателен по `HOWTO.en.md`
и коду (`disttabl.dat`).

Итого обязательные для клиента (не считая файлов хода): `HULLSPEC.DAT`,
`TRUEHULL.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `RACE.NM`,
`PLANET.NM` (эти .DAT/.NM ищутся в каталоге игры, затем в текущем каталоге),
`RESOURCE.PLN`, `VPA.HLP`, `DISTTABL.DAT` (эти три — в каталоге запуска VPA,
т.е. в `VPA/`). `STORM.NM`,
`PCONFIG.SRC`, `MISSION.INI`, `HULLFUNC.TXT`, `VPA.INI`, `VPA.MSG` — опциональны
(но без `PCONFIG.SRC`/`MISSION.INI` VPA не узнает настроек PHost и миссий).

`PCONFIG.SRC` читается из каталога игры (`CONFIG.PAS:678`:
`ReadConfigFile(addir+PCONFIG_SRC,sPHOST)`), `MISSION.INI` — тоже
(`CONFIG.PAS:563`).

### 2.3 HULLFUNC: читается `.TXT`, а не `.DAT`

`CONFIG.PAS`, `InitHullFunc` (VPA 3.61b):

```pascal
    DefaultInit;
    fnm:=addir+'HULLFUNC.TXT';
    Assign(f,fnm);
    Reset(f);
    if IOResult<>0 then Exit;
    ...
    OpenData(hs,'HULLSPEC.DAT',Yes);
    for hull:=1 to 105 do ...
    ClearInit;
```

Ключевые следствия:

- имя ищется **только** как `HULLFUNC.TXT` в каталоге игры (не через
  `OpenData`, поэтому нет fallback в текущий каталог и нет
  case-insensitive поиска);
- если файла нет — остаются встроенные функции (`DefaultHullFunc`);
- если файл есть — `ClearInit` полностью очищает встроенный набор и
  применяет только то, что написано в файле;
- в файле можно ссылаться на hull по номеру 1..105 или по имени из
  `HULLSPEC.DAT`.

Это подтверждено на живом VPA 3.67.6:

| Что положено в каталог игры | Что сделал VPA |
|---|---|
| `hullfunc.txt` (строчные) | `open(".../HULLFUNC.TXT") = -1 ENOENT` — файл не прочитан |
| `HULLFUNC.TXT` (верхний регистр) | `open(".../HULLFUNC.TXT") = 3` — прочитан |
| `HULLFUNC.DAT` (верхний регистр), без `.TXT` | снова только `open(".../HULLFUNC.TXT") = -1 ENOENT`; `.DAT` не открывался |
| `HULLFUNC.TXT` только в каталоге установки VPA | `open(".../<game>/HULLFUNC.TXT") = -1 ENOENT`; файл из каталога VPA не взят |

Документация при этом противоречива и отстаёт:

> `VPAFAQ.TXT` (Custom game parameters): «After finishing a game where you
> were using custom data files (like XYPLAN.DAT, HULLSPEC.DAT,
> **HULLFUNC.DAT**, etc.) don't forget to delete these files…»

> `WHATSNEW.351`: «- added HULLFUNC.DAT support. If you have this file in the
> game directory, VPA will use it;»

> `HOWTO.en.md`: «`HULLSPEC.DAT`, `HULLFUNC.DAT`, `TRUEHULL.DAT` | hull specs,
> their special functions, and which hull each race can build.»

Но фактический Linux-бинарник 3.67.6 (и исходники 3.61b) читают
`HULLFUNC.TXT`. `HULLFUNC.DAT` — это, судя по документации PHost, файл,
который пишет PHost по ключу `-l`:

> `hosting.html` (PHost 4): «This option also causes a **hullfunc.dat** file
> to be written.»

> `hullfunc.html` (PHost 4): «Hull functions are configured in a file
> **hullfunc.txt**. This file is usually provided by the ship list designer
> as a part of the ship list.»

Для клиента VPA важен именно `.TXT`.

### 2.4 SHIPLIST.TXT: конфигурация хоста, не клиента

`shiplist.txt` в PHost содержит параметры боёв, двигателей, истребителей и
секцию `% HULLFUNC`:

> `hosting.html` (PHost 4): «The shiplist.txt file contains ship-list
> specific configuration options and the special ship abilities and
> generally remains unchanged.»

> `hullfunc.html` (PHost 4): «(v4.0:) Alternatively, hull functions can be
> set up in the section hullfunc of the file shiplist.txt … When PHost finds
> a shiplist.txt file, it will not use hullfunc.txt.»

В VPA 3.67.6 `SHIPLIST.TXT` **не открывается**: в прогонах, где файл лежал и
в каталоге игры, и в текущем каталоге, ни одного `open` с этим именем не
было. Строка `shiplist.txt` в бинарнике присутствует, но в клиентском
сценарии (batch и интерактивный старт) не используется.

> В комплекте PLIST есть старое указание: «use the shiplist.txt file for
> VPA 3.63b, PCC, PHost, CCShips, CCBSim; use the hullfunc.dat file for
> EchoView» (`settings/hullfunc and shiplist info.txt`). Для фактического
> VPA 3.67.6 в этом проекте оно не подтверждается: VPA не читает ни
> `shiplist.txt`, ни `hullfunc.dat`.

Практический вывод: копировать `shiplist.txt` в клиентский каталог не нужно.
Он нужен хосту PHost. Если ship-list задаёт параметры только в
`shiplist.txt`, клиент VPA их не увидит (он видит `.DAT` и `PCONFIG.SRC`).

### 2.5 Картинки: HULLSPEC.DAT даёт номер, RESOURCE.PLN — саму картинку

`HULLSPEC.DAT` содержит запись 60 байт: 30 байт имени и 15 слов
характеристик, среди которых `Picture`. VPA читает их в `Hulls[]`
(`VPAINIT.PAS:283-320`, `VPADATA.PAS:473`). Картинку VPA берёт из
`RESOURCE.PLN` по номеру `Picture`:

```pascal
{ VCS.PAS:260 }
procedure LoadPicture (lr:LRType);
  begin
    ...
    pic:=v[lr].pic;
    if (pic<=0) or (pic>151) then pic:=111;
    LoadPic(lr,pic,...);
```

```pascal
{ TCOMBAT.PAS:1200 }
procedure LoadPic (...);
  begin
    if (pic<=0) or (pic>151) then begin pic:=111; rot:=No end;
    if OpenFile(f,ResName,0,No) then
    begin
      Seek(f,longint(pic-1)*RLen);
      BlockRead(f,rbuf^,RSize);
      CloseData(f);
    end;
```

То есть при `Picture = 0` или `> 151` рисуется картинка-заглушка 111, а
новые картинки можно получить только заменой/подменой `RESOURCE.PLN`:

> `VPAFAQ.TXT` («Using alternative picture sets»): «you can overwrite
> RESOURCE.PLN file in your Planets directory; … or you can rename it and
> specify the new name in [System] section of VPA.INI file (that can be
> created in the current game directory if you want to use that new picture
> set in this game only). VPA will use pictures from the new resource file in
> its combat simulator and construction yard.»

У стандартного `HULLSPEC.DAT` проекта номера Picture лежат в 5..149
(проверено разбором: 105 записей, min 5, max 149) — все в пределах
`RESOURCE.PLN`. Нестандартный список, который ссылается на новые номера
картинок, без соответствующего `RESOURCE.PLN` покажет заглушку 111.

---

## 3. Как VPA отображает корабли

- **Имена.** Из `HULLSPEC.DAT`: 30-байтовое имя читается и сокращается
  (`VPAINIT.PAS:283-320`): убираются ` CLASS`, ` TORPEDO`, ` DEEP SPACE`,
  ` VESSEL`, `BATTLE` и т.п., длина урезается до 18 символов. Собственное
  имя корабля игрока приходит из хода (RST/TRN) и хранится отдельно.
- **Характеристики.** `HULLSPEC.DAT` (масса, груз, топливо, экипаж,
  двигатели, оружие, ангары, пусковые трубы, tech, стоимость, T/D/M) —
  экран корабля (`VPA2.PAS:2037-2077`: `Hull mass`, `Engines`, `Max beams`,
  `Max bays`, `Max lunch`, `Max crew`, `Max cargo`, `Max fuel`, `Mine hit`,
  `Web hit`); `ENGSPEC.DAT` (названия/стоимость/расход двигателей);
  `BEAMSPEC.DAT` (лучи); `TORPSPEC.DAT` (торпеды); `TRUEHULL.DAT` (какие
  hull может строить каждая раса; используется в верфи:
  `BUILDING.PAS:939` `WriteXY(HX,PY,'Hulls:');`).
- **Hull functions.** Из `HULLFUNC.TXT`; просмотр — `Shift-F` на экране
  корабля. Справка (`VHLP/VPA.HHH`, 3.61b):

  > «- browse possible hull type list (for enemy ship with unknown hull
  > type) … - assume hull type for enemy ship of unknown type … - forget
  > assumed hull type of enemy ship»

- **Предел 105 hull.** В VPA 3.61b это жёстко зашито: `Hulls : array
  [0..105] of HullType` (`VPADATA.PAS:473`), циклы `for i:=1 to 105`
  (`SCREEN.PAS:880`, `CONFIG.PAS:812`), проверка `if (hull<1) or (hull>105)`
  в парсере `HULLFUNC.TXT` (`CONFIG.PAS:838`). На живом 3.67.6 проверено:
  `Hull = 105` принимается, `Hull = 106` даёт
  `Invalid value of "Hull" in line 7 ...`. Для сравнения, `C2NU.PL`
  (поставляется в `DOS_F/VPA383`) говорит:

  > `my $USE_Hulls = 220;` … «VPA V3.80 Can handle max. 220 Shiphulls (yet)»

  То есть 220 hull — это более поздняя версия, не наш 3.67.6.

- **Ограничение `Level`.** `HULLFUNC.TXT` из PLIST 3.1 содержит строки
  `Level = 4`. VPA 3.67.6 их не понимает:
  `Invalid keyword "Level" in line 7 ...` (и далее). Остальные строки
  (`Hull`, `Function`, `RacesAllowed`) применяются. Значит, per-level
  ограничения функций этим клиентом игнорируются, несмотря на заявление
  FAQ: «Since version 3.63, VPA supports the full feature set of hull
  function configuration … knows about the race/level restrictions».

---

## 4. Что будет при несовпадении списка хоста и клиента

В VPA нет проверки контрольных сумм или версии ship-list. Последствия:

1. **Отсутствует обязательный файл** → `OpenData(..., Yes)` печатает
   `Can't read file <имя>` и завершает работу (`Halt`). Это относится к
   `HULLSPEC.DAT`, `TRUEHULL.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`,
   `TORPSPEC.DAT`, `RACE.NM`, `PLANET.NM`.
2. **Файлы есть, но от другого списка** → VPA молча использует данные
   клиента: неверные имена, масса, стоимость, tech, оружие, груз, топливо,
   картинки и предсказания движения/боёв. Для вражеских кораблей VPA может
   показать предупреждение (`VPA2.PAS:2342`):
   `' WRONG HULL TYPE'`, `'   ASSUMPTION!'` — и предложить отменить
   предположение (`F`).
3. **Нет `HULLFUNC.TXT`** → используются встроенные функции стандартного
   списка; особые функции нестандартного списка теряются (или, наоборот,
   остаются функции, которых у списка нет).
4. **`HULLFUNC.TXT` неполный** → из-за `ClearInit` встроенные функции не
   сохраняются: применяется только содержимое файла.
5. **`HULLFUNC.TXT` ссылается на hull, которых нет в `HULLSPEC.DAT`** →
   предупреждения `Invalid value of "Hull"` и т.п.; соответствующие функции
   не применяются.
6. **Старые кастомные `.DAT` остались от другой игры** → FAQ прямо
   предупреждает: «otherwise you can confuse yourself and VPA about correct
   game settings. Even better, always create a new directory for a new game.»
   Проект уже использует отдельный каталог на клиента, так что это
   предупреждение закрыто архитектурой.

---

## 5. Текущее состояние проекта

### 5.1 VPA/ не содержит spec-.DAT

`find VPA -iname '*.dat' -o -iname '*.nm'` даёт только:

```
VPA/DISTTABL.DAT
VPA/STORM.NM
```

`HULLSPEC.DAT`, `TRUEHULL.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`,
`TORPSPEC.DAT`, `HULLFUNC.*`, `RACE.NM`, `PLANET.NM` в `VPA/` отсутствуют.

### 5.2 Как проект доставляет файлы

`vgap_host/linking.py`, `SPEC_FILES`:

```python
SPEC_FILES = (
    "player{race}.rst",
    "XYPLAN.DAT",
    "util{race}.dat",
    "pconfig.src",
    "mission.ini",
    "hullspec.dat",
    "hullfunc.dat",
    "engspec.dat",
    "beamspec.dat",
    "torpspec.dat",
    "truehull.dat",
    "race.nm",
    "planet.nm",
    "storm.nm",
)
```

`SPEC_FILES` используется в трёх местах:

- `deploy_client_directory()` (`linking.py:1457`) — первичная выкладка
  клиентского каталога;
- `sync_client_from_host()` (`linking.py:1023`) — копирование при каждом
  новом ходе;
- `download_bundle()` (`web/backend/app.py:1486`) — ZIP для игрока.

Источник файла (`_spec_source`, `linking.py:1412`): сначала каталог игры,
потом `assets/specs`, потом `assets/phost` (для `player{race}.rst` и
`util{race}.dat` — только каталог игры). В `assets/specs` лежат стандартные
`BEAMSPEC.DAT`, `ENGSPEC.DAT`, `HULLSPEC.DAT`, `PLANET.NM`, `RACE.NM`,
`STORM.NM`, `TORPSPEC.DAT`, `TRUEHULL.DAT`, `XYPLAN.DAT`; `HULLFUNC.DAT`
и `HULLFUNC.TXT` там нет.

### 5.3 Живой клиент `PL1_host_game_1_11`

Присутствуют: `hullspec.dat`, `engspec.dat`, `beamspec.dat`, `torpspec.dat`,
`truehull.dat`, `race.nm` + `RACE.NM`, `planet.nm`, `storm.nm`,
`pconfig.src`, `mission.ini`, `util1.dat`, `XYPLAN.DAT` и файлы хода
(`GEN1.DAT`, `SHIP1.DAT`, `PLAYER1.TRN` …). Отсутствуют:
`HULLFUNC.TXT`, `HULLFUNC.DAT`, `SHIPLIST.TXT`. `player1.rst` уже распакован
и лежит в `RST-ARC/`.

То есть для стандартного списка клиент укомплектован, но при переходе на
нестандартный список `HULLFUNC.TXT` в клиент не попадёт вообще.

---

## 6. Эксперименты (сводка)

Все прогоны — `VPA 3.67.6` из `VPA/`, временные каталоги в
`/tmp/opencode/vpa-probe`, RST и `.DAT` скопированы из живого клиента/игры.

| № | Условие | Наблюдение |
|---|---|---|
| A | стандартный набор, без `HULLFUNC.*` | `/B` успешен (отсутствие `HULLFUNC.*` не ошибка) |
| C | `hullfunc.txt` строчными | `open(.../HULLFUNC.TXT) = -1 ENOENT` |
| D | `HULLFUNC.DAT` | `open(.../HULLFUNC.TXT) = -1 ENOENT`; `.DAT` не открыт |
| E | `HULLFUNC.TXT` | `open(.../HULLFUNC.TXT) = 3`; разобран |
| F | `HULLFUNC.DAT` + `HULLFUNC.TXT` + `SHIPLIST.TXT` | открыт только `HULLFUNC.TXT`; `SHIPLIST.TXT` не открыт |
| I | `SHIPLIST.TXT` в каталоге игры и в каталоге VPA | ни одного `open` `SHIPLIST.TXT` |
| J | `hullspec.dat` 220 записей + `Hull = 200` | `Invalid value of "Hull" in line 3 ...` |
| K | `Hull = 105`, затем `Hull = 106` | 105 принят, 106 — `Invalid value of "Hull" in line 7` |
| M | `HULLFUNC.TXT` из PLIST 3.1 | множество `Invalid keyword "Level"`, остальное разобрано |
| N | `% HULLFUNC` первой строкой | `No "=" character in line 1 ...` (строка игнорируется, остальное читается) |
| P/Q | `hullspec.dat` в игре / только в каталоге VPA | приоритет у каталога игры, иначе fallback в текущий каталог |

Интерактивный запуск под Xvfb дал те же результаты по `HULLFUNC.*`, что и
`/B`.

---

## 7. Выводы для M6

1. **В клиентский каталог при выборе альтернативного списка должны попадать
   все spec-файлы, а не только часть:** `HULLSPEC.DAT`, `TRUEHULL.DAT`,
   `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `RACE.NM`, `PLANET.NM`,
   `STORM.NM`, `PCONFIG.SRC`, `MISSION.INI` и (при наличии) `HULLFUNC.TXT`.
   Это ровно тот набор, который VPA реально открывает в стартовом сценарии
   (см. трассировку §2.2).
2. **`HULLFUNC.TXT` нужно добавить в доставку** (сейчас в `SPEC_FILES` его
   нет). Имя файла в клиентском каталоге должно быть ровно `HULLFUNC.TXT`
   (верхний регистр): linux-порт ищет его обычным `Assign`, без
   case-insensitive fallback. `find_file` проекта регистронезависим, так что
   источник может называться `hullfunc.txt`; важно лишь имя цели.
3. **`HULLFUNC.DAT` для VPA не нужен.** Его можно оставить в `SPEC_FILES`
   только если он нужен другим инструментам (EchoView и т.п.); для VPA он
   бесполезен. Если список поставляет только `hullfunc.dat`, клиент VPA
   останется без функций — нужен `.TXT` (или конверсия). Пример: PLIST 3.2 в
   `DOS_F` кладёт в архив `hullfunc.dat` и `shiplist.txt`, но не
   `hullfunc.txt`; секцию `% HULLFUNC` из `shiplist.txt` можно перенести в
   `HULLFUNC.TXT` (строку-заголовок `% HULLFUNC` лучше убрать: опыт N даёт
   на неё `No "=" character`, остальное читается).
4. **`shiplist.txt` копировать клиенту не нужно.** VPA его не читает; это
   файл хоста PHost. Если параметры списка живут только в `shiplist.txt`,
   клиент VPA их не увидит.
5. **Учесть ограничения 3.67.6:** максимум 105 hull (106 → `Invalid value
   of "Hull"`), ключ `Level` в `HULLFUNC.TXT` игнорируется. Для списков с
   >105 hull или per-level функциями клиент 3.67.6 не подходит без обновления
   VPA.
6. **Картинки:** если список использует новые номера картинок, одного
   `HULLSPEC.DAT` недостаточно — нужен соответствующий `RESOURCE.PLN`
   (или [System] `ResourceFile` в `VPA.INI`). При `Picture = 0`/`> 151`
   VPA рисует заглушку 111.
7. **Согласованность:** VPA не проверяет, что клиентский список совпадает с
   хостом. Разумно хранить в `.vgap-client.json` (или отдельном манифесте)
   имя/хеш ship-list и сверять при выкладке; иначе ошибки будут молчаливыми.
8. **`VPA/` менять не обязательно.** Spec-файлы по умолчанию берутся из
   клиентского каталога (он в приоритете). Класть их в `VPA/` имеет смысл
   только как общий fallback для всех игр, но тогда они будут влиять на все
   клиенты сразу — для альтернативных списков это опасно.

---

## 8. Самопроверка

| Файл | Нужен клиенту VPA? | Где подтверждено |
|---|---|---|
| `HULLSPEC.DAT` | да, обязателен | `VPAINIT.PAS:283` (`mustbe=Yes`); `HOWTO.en.md` §2; `VPAFAQ.TXT` (custom parameters) |
| `TRUEHULL.DAT` | да, обязателен | `VPAINIT.PAS:279`; `HOWTO.en.md` §2 |
| `ENGSPEC.DAT` | да, обязателен | `VPAINIT.PAS:270`; `HOWTO.en.md` §2 |
| `BEAMSPEC.DAT` | да, обязателен | `VPAINIT.PAS:247`; `HOWTO.en.md` §2 |
| `TORPSPEC.DAT` | да, обязателен | `VPAINIT.PAS:255`; `HOWTO.en.md` §2 |
| `RACE.NM` | да, обязателен | `VPAINIT.PAS:236`; `HOWTO.en.md` §2 |
| `PLANET.NM` | да, обязателен | `VPAINIT.PAS:225`; `HOWTO.en.md` §2 |
| `STORM.NM` | опционален | `VPAINIT.PAS:229` (`mustbe=No`); `HOWTO.en.md` §2 |
| `PCONFIG.SRC` | нужен для PHost | `CONFIG.PAS:678`; `HOWTO.en.md` §2 |
| `MISSION.INI` | нужен для миссий | `CONFIG.PAS:563`; `HOWTO.en.md` §2 |
| `HULLFUNC.TXT` | нужен для нестандартных функций | `CONFIG.PAS:805`; strace-опыты C/D/E/F/L |
| `HULLFUNC.DAT` | **нет** для VPA 3.67.6 | strace-опыт D; `VPAFAQ.TXT`/`HOWTO` упоминают его, но фактический бинарник не открывает |
| `SHIPLIST.TXT` | **нет** | strace-опыты F/I; это конфиг PHost (`hosting.html`, `hullfunc.html`) |
| `RESOURCE.PLN` | да, обязателен (в каталоге запуска VPA) | `VPAINIT.PAS:1122`; `HOWTO.en.md` §2; `VPAFAQ.TXT` (picture sets) |
| `VPA.HLP`, `DISTTABL.DAT` | да, обязательны для старта | `VPAINIT.PAS:1541`; `HOWTO.en.md` §2 |

Все выводы по `HULLFUNC.*`/`SHIPLIST.TXT` сделаны на живом `VPA` 3.67.6
(Linux) из `VPA/`; исходники 3.61b использованы только как пояснение.
