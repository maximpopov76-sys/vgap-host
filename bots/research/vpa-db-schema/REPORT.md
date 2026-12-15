# Формат данных VPA: `VPA3.DB` и `UTIL3.DAT`

Анализ исходников `/home/max/Coding/VPA/vpa.src` (Borland Pascal / Turbo Pascal, DOS).
Ссылки вида `VPA/VPADATA.PAS:368` даны относительно `/home/max/Coding/VPA/vpa.src`.
Файлы коллекции читались без распаковки: `unrar p` / `unzip -p` (в `/home/max/DOS_F/ARCHIV/BASES`
`VPA*.DB` и `UTIL*.DAT` лежат внутри RAR/ZIP, а не отдельными файлами).

---

## 1. Краткий вывод

* `VPA3.DB` — **собственный бинарный формат VPA**, не BDE/Paradox/dBase и не `TTable`.
  Поиск по исходникам не нашёл BDE/`TTable`/`DbiOpen`; работа идёт через `file`,
  `BlockRead`/`BlockWrite` (`VPA/VPADATA.PAS:1379-1700`, `VPA/VPAEXIT.PAS:32-415`).
* Имя файла: `VPA<номер игрока>.DB` (`VPA/VPAINIT.PAS:117`), т.е. `VPA3.DB` — база
  игрока/расы 3. Игроки 1..11 (`VPA/VPAINIT.PAS:119`).
* Формат: заголовок `"VPA Database\r\n"` + 1 байт версии (сейчас 6), затем
  последовательность **блоков ходов** `TURN`, внутри каждого — **тегированные блоки
  данных** `PLAN`, `BASE`, `SHIP`, `MINE`, `IMSG`, `OMSG`, … Описание формата есть
  прямо в комментарии `VPA/VPADATA.PAS:395-441`; чтение — `ReadTurnList`/`LoadTurnData`
  (`VPA/VPADATA.PAS:1379-1450`, `1511-1700`), запись — `SaveData` (`VPA/VPAEXIT.PAS:32-415`).
* `UTIL3.DAT` — не база и не VPA-формат, а **поток записей хост-программы**:
  4-байтный заголовок `rtype:int16, rsize:uint16` + `rsize` байт полезной нагрузки.
  Типы 0..57 описаны в `VPA/UTILFMT.PAS`. Это сообщения хоста (бои, разведка,
  минное поле, очереди строительства и т.д.), а не состояние игры.
* Порядок байтов — **little-endian** (x86/DOS). `int = integer` (16 бит),
  `long = longint` (32 бита) — `UNIT/AUXF.PAS:6-7`. Записи packed, без выравнивания:
  фактические размеры в файле совпали с суммой полей.

Проверено на реальных файлах:

* 111 `VPA*.DB` из RAR + 11 из ZIP = **122 файла**, у всех заголовок
  `VPA Database\r\n` и версия **6**.
* `01NOV3-3.RAR:VPA3.DB` — 5 359 279 байт, **64 блока ходов** (номера 1..64).
  Все границы файла/ходов/блоков сошлись байт в байт.
* `01NOV3-3.RAR:UTIL3.DAT` — 17 018 байт; поток записей разобран до конца,
  остаток 0 байт.

---

## 2. Базовые типы, порядок байтов, размеры

| понятие | определение | размер | где |
|---|---|---|---|
| `int` | `integer` (signed) | 2 байта | `UNIT/AUXF.PAS:6` |
| `long` | `longint` (signed) | 4 байта | `UNIT/AUXF.PAS:7` |
| `TimeStamp` | `array[1..18] of char` | 18 байт | `VPA/VPADATA.PAS:385` |
| `Score4` | `array[1..4] of int` | 8 байт | `VPA/VPADATA.PAS:292` |
| `ScoreList` | `array[1..11] of Score4` | 88 байт | `VPA/VPADATA.PAS:293` |

Все числа в файле little-endian (`<h`, `<i`, `<H`, `<I` в Python).
Теги записаны как 32-битные константы, но из-за little-endian в файле читаются
как обычный ASCII: `$4E525554` → байты `54 55 52 4E` → `"TURN"`
(`VPA/VPADATA.PAS:448-472`). Поэтому тег в Python удобно читать как 4 байта ASCII.

> Важно: константы `PRecordSize=85`, `BRecordSize=156`, `SRecordSize=107`
> (`VPA/VPADATA.PAS:372-374`) — это размеры записей **в игровых `.DAT`-файлах**,
> а не `SizeOf(PRec)` в памяти/БД. В БД пишутся структуры целиком:
> `SizeOf(PRec)=87`, `SizeOf(BRec)=154`, `SizeOf(SRec)=123`, причём у корабля
> сохраняются `SizeOf(SRec)-2` (без `ship_id`). Это подтверждено реальным файлом:
> `PLAN` = 89 байт/запись, `BASE` = 156, `SHIP` = 123.

---

## 3. Контейнер `VPA*.DB`

### 3.1 Заголовок

```
offset  size  содержание
0       14    "VPA Database\r\n"              (VPA/VPADATA.PAS:368)
14      1     версия формата = 6               (VPA/VPADATA.PAS:369)
15      ...   первый блок TURN
```

`DBHeadLen = 15` (`VPA/VPADATA.PAS:370`). Проверка заголовка и версии:
`VPA/VPADATA.PAS:1412-1415`; при несовпадении версии VPA пишет
`ERROR: Unknown version of VPA database` и завершается.

### 3.2 Блок хода `TBlock` (тег `TURN`)

`TBlock` (`VPA/VPADATA.PAS:386-393`) занимает **116 байт**:

```
0   4   tag       "TURN"
4   4   size      размер данных хода (без этих 116 байт)
8   2   number    номер хода
10  18   stamp     TimeStamp; stamp[1]=#0 означает "нет штампа"
28  88   score     ScoreList = 11 рас × 4 int16 (P,C,F,B)
```

Чтение: `VPA/VPADATA.PAS:1421-1440`; запись: `VPA/VPAEXIT.PAS:55-59`, размер
патчится в `VPA/VPAEXIT.PAS:410-413`.

`Score4` в коде помечен как `PCFB` (`VPA/VPADATA.PAS:293`): планеты, боевые
корабли, грузовые корабли, базы. Веса рейтинга: `kP=10, kC=10, kF=1, kB=120`
(`VPA/SCORES.PAS:26-33`). В `GENn.DAT` те же 88 байт лежат по смещению 18
(`VPA/VPAINIT.PAS:615-617`).

### 3.3 Блок данных `DBlock`

`DBlock` (`VPA/VPADATA.PAS:380-384`) занимает **10 байт**:

```
0  4  tag     тег блока (ASCII в файле)
4  4  size    размер полезной нагрузки
8  2  number  число записей / счётчик / номер версии (зависит от тега)
```

Данные хода идут подряд такими блоками: `[DBlock][payload]...` до `size` байт
(`VPA/VPADATA.PAS:1540-1696`). `number` и `size` не всегда связаны: например,
`EPLN` имеет `number=500, size=2000`, `VERS` — `size=0, number=<build>`,
`MARK` — `number=<число меток>`, а `size = number*12 + длина текста`.

### 3.4 Теги

Полный список констант: `VPA/VPADATA.PAS:448-472`. Основные:

| тег в файле | константа | смысл |
|---|---|---|
| `TURN` | `T_TAG` | блок хода |
| `PLAN` | `P_TAG` | планеты |
| `BASE` | `B_TAG` | базы |
| `SHIP` | `S_TAG` | корабли |
| `MINE` | `M_TAG` | минные поля |
| `IONS` | `I_TAG` | ионные бури |
| `UFOS` | `U_TAG` | UFO |
| `WORM` | `W_TAG` | червоточины |
| `EPLN` | `E_TAG` | видимость планет (500 записей) |
| `NPLN` | `N_TAG` | маска "новые данные" (500 байт) |
| `XYPL` | `XY_TAG` | координаты планет (500×2 int16) |
| `MARK` | `A_TAG` | метки на карте + текст |
| `IMSG` | `IM_TAG` | входящие сообщения |
| `OMSG` | `OM_TAG` | исходящие сообщения |
| `MSGO` | `MO_TAG` | объекты сообщений (смещения в `VPAMSGn.DAT`) |
| `VCRS` | `V_TAG` | записи боёв |
| `PBPS` | `PP_TAG` | PBP-лист |
| `PASS` | `PW_TAG` | пароль (обфусцированный) |
| `VERS` | `VE_TAG` | версия/билд VPA, писавшего ход |
| `PHST` | `PH_TAG` | строка версии PHost |
| `PEXP` | `PEXP_TAG` | опыт планет (500 shortint) |
| `SEXP` | `SEXP_TAG` | опыт кораблей (999 shortint) |
| `BLDQ` | `BQ_TAG` | очередь строительства (501 int16) |
| `SCOR`, `REFS` | `SC_TAG`, `RE_TAG` | известны, но текущий код их не пишет |

### 3.5 Порядок блоков, повторы, индексы

* Жёсткого порядка нет. `SaveData` пишет свои блоки в порядке
  `PBP, PLAN, BASE, SHIP, MINE, ION, UFO, WORM, EPLN, NPLN, XYPL, SEXP, PEXP, BQ,
  MARK, IMSG, MSGO, OMSG, VCR, PASS, VERS, PHST` (`VPA/VPAEXIT.PAS:100-410`),
  но старые/неизвестные блоки сохраняются и могут идти перед ними
  (`VPA/VPAEXIT.PAS:64-96`).
* **Один тег может встречаться несколько раз в одном ходе.** В реальном
  `VPA3.DB` встречаются повторные `IMSG`/`MSGO` (например, ходы 32, 42, 49, 58).
* **Он-дисковых индексов нет.** При старте VPA линейно сканирует все `TURN`
  и строит в памяти связный список `TRec` (`VPA/VPADATA.PAS:1379-1450`,
  `296-304`). Последний ход в файле считается текущим. Старые ходы можно
  обрезать утилитой `vpatrunc` (`vpadata/VPADATA.DOC`).
* Неизвестные теги не ломают чтение: VPA запоминает `t^.unk` и пропускает блок
  по `size` (`VPA/VPADATA.PAS:1688-1695`).
* `VPA*.DB1` — тот же формат (резервная копия); определять формат по содержимому,
  а не по расширению.

### 3.6 Шифрование, контрольные суммы

* В самом `VPA*.DB` **нет шифрования и нет контрольной суммы**. Целостность
  держится на тегах/размерах; VPA проверяет границы (`RunError(254)`).
* Блок `PASS` (`VPA/VPAEXIT.PAS:377-388`) — не шифрование, а обфускация:
  10 случайных байт `a[1,i]`, затем `a[2,11-i] = a[1,i] + 32 - password[i]`.
  Пароль также лежит в `GENn.DAT` по смещению `$8D` (длина 13 + 10 символов,
  каждый минус 50) — `VPA/VPAINIT.PAS:1616-1621`.
* `VCRS` содержит записи боёв с CRC: `CheckVcrCRC` считает контрольную сумму
  и сверяет с таблицей `VCRC` (`VPA/MSGREAD.PAS:650-670`, `1588-1600`).
* Текст сообщений не шифруется, а «упакован»: каждый байт символа увеличен на 13,
  `26` = перевод строки, `23` — служебный байт, который при чтении отбрасывается
  (`VPA/MESSAGES.PAS:351-382`, `394-425`).

---

## 4. Схема сущностей

### 4.1 Ход и рейтинги

| сущность | блок | поля | размер | код |
|---|---|---|---|---|
| ход | `TURN` | tag, size, number, stamp[18], score[11][4] | 116 + size | `VPA/VPADATA.PAS:386-393` |
| рейтинг | внутри `TURN` | 11 рас × (планеты, боевые, грузовые, базы), int16 | 88 | `VPA/VPADATA.PAS:292-293` |

`stamp` — строка вида `05-27-199819:14:10` (`MM-DD-YYYYHH:MM:SS`, без пробела);
первый байт `#0` означает отсутствие штампа (`VPA/VPADATA.PAS:395-405`).

### 4.2 Планеты — `PLAN`

Запись блока: `id:int16` (номер планеты 1..500) + `PRec` (87 байт) = **89 байт**
(`VPA/VPADATA.PAS:34-56`, чтение `1559-1572`, запись `VPA/VPAEXIT.PAS:130-142`).
Определение `PRec`:

```
off  поле        тип
  0  when0       int16   самое раннее известие
  2  when        int16   последнее известие
  4  owner       int16
  6  fcode       char[3]
  9  mines       int16
 11  factories   int16
 13  defense     int16
 15  N           int32   на поверхности
 19  T           int32
 23  D           int32
 27  M           int32
 31  colonists   int32
 35  supplies    int32
 39  funds       int32
 43  Nc          int32   в ядре
 47  Tc          int32
 51  Dc          int32
 55  Mc          int32
 59  Nm          int16   шахты (100 шахт = 1 ход)
 61  Tm          int16
 63  Dm          int16
 65  Mm          int16
 67  Ctax        int16
 69  Ntax        int16
 71  Cstat       int16
 73  Nstat       int16
 75  Ngovt       int16
 77  natives     int32
 81  Nrace       int16
 83  climate     int16
 85  build       int16
     итого 87
```

Семантика «неизвестно»: многие поля могут быть `-1`; `Nc..Mc = -2` зарезервировано
для `UTIL.DAT` (`VPA/VPADATA.PAS:47`). В реальном файле `owner` планет лежит
в 0..11, `climate` (температура) 0..100, `Nrace` -1..9.
`when0/when` помечены `{ dat---> }`-комментариями: в `.DAT` их нет, поэтому
`PRecordSize=85` = `owner(2)+id(2)+(PRec-4-2)=81`.

### 4.3 Базы — `BASE`

`id:int16` + `BRec` (154 байта) = **156 байт** (`VPA/VPADATA.PAS:58-72`,
чтение `1555-1560`, запись `VPA/VPAEXIT.PAS:145-157`).

```
off  поле       тип/размер
  0  owner      int16
  2  defense    int16
  4  damage     int16
  6  El         int16
  8  Hl         int16
 10  Wl         int16
 12  Tl         int16
 14  EE[1..9]   int16[9]   = 18
 32  HH[1..20]  int16[20]  = 40
 72  WW[1..10]  int16[10]  = 20
 92  LL[1..10]  int16[10]  = 20
112  TT[1..10]  int16[10]  = 20
132  fighters   int16
134  fShip      int16
136  fOp        int16
138  order      int16
140  cHl        int16
142  cEl        int16
144  cWl        int16
146  cWn        int16
148  cTl        int16
150  cTn        int16
152  cBn        int16
     итого 154
```

В `.DAT` перед `BRec` идёт `planet:id`, поэтому `BRecordSize=156`.

### 4.4 Корабли — `SHIP`

`id:int16` + `SizeOf(SRec)-2 = 121` байт = **123 байта** (`VPA/VPADATA.PAS:73-97`,
чтение `1563-1573`, запись `VPA/VPAEXIT.PAS:160-172`). `ship_id` в БД не хранится:
он восстанавливается из `id` (`VPA/VPADATA.PAS:1571`).

```
off  поле        off  поле        off  поле
  0  when         33  mission      75  CN ... CPl (7 × int16, 75..87)
  2  owner        35  enemy        89  TN ... TSh (7 × int16, 89..101)
  4  fcode[3]     37  tow_ship    103  intr_ship
  7  warp         39  damage      105  credits
  9  wx           41  crew        107  mass
 11  wy           43  colonists   109  mass1
 13  x            45  name[20]    111  mass2
 15  y            65  fuel        113  px1
 17  El           67  T           115  py1
 19  hull         69  D           117  px2
 21  Wl           71  M           119  py2
 23  weapons      73  Sup         121  ship_id (в БД не пишется)
 25  bays
 27  Tl
 29  TFnum
 31  launchers
```

`SizeOf(SRec)=123`; `SRecordSize=107` — это `.DAT`-запись: `id(2)+owner..credits(105)`,
без `when`, `mass*`, `px/py` и `ship_id`.

### 4.5 Минные поля, бури, UFO, червоточины

| блок | запись в БД | поля | код |
|---|---|---|---|
| `MINE` | `id` + 14 = 16 | `when,x,y,owner,units:int32,web` | `VPA/VPADATA.PAS:114-124` |
| `IONS` | `id` + 20 = 22 | `x,y,radius,voltage,heading,warp:byte,grow:boolean,px1..py2` | `VPA/VPADATA.PAS:127-135` |
| `UFOS` | `id` + 88 = 90 | `when,color,name[20],info[2][20],x,y,warp,heading,rangeP,rangeS,radius,parent,px1..py2` | `VPA/VPADATA.PAS:137-150` |
| `WORM` | `id` + 10 = 12 | `when,x,y,mass,stable` | `VPA/VPADATA.PAS:152-157` |

`MRecordSize/IRecordSize/URecordSize` (`VPA/VPADATA.PAS:376-378`) относятся
к `KOREn.DAT`, а не к `VPA.DB`.

### 4.6 Видимость, маска новых данных, координаты, метки

| блок | размер | содержание | код |
|---|---|---|---|
| `EPLN` | 500×4 = 2000 | `EPln`: `when:int16, owner:byte, activity:byte`; биты активности, `128` = база | `VPA/VPADATA.PAS:158-167`, `VPA/VPAEXIT.PAS:233-239` |
| `NPLN` | 500 | `newplan[1..500] of byte` — какие поля обновлены (`NP_*`) | `VPA/VPADATA.PAS:169-180`, `VPA/VPAEXIT.PAS:240-247` |
| `XYPL` | 500×2×2 = 2000 | координаты планет, `int16` | `VPA/VPADATA.PAS:279`, `1606`, `VPA/VPAEXIT.PAS:248-254` |
| `MARK` | `number*12 + текст` | `MapMark` (12 байт) + текстовые строки | `VPA/VPADATA.PAS:187-199`, `VPA/VPAEXIT.PAS:280-292` |

`MapMark`: `mtype` (enum, 1 байт), `color:byte`, `x,y:int16`, `bind:int16`,
вариант 4 байта (`text:word+xalg+yalg` / `radius:word` / `dx,dy:int16`) = **12 байт**.
Проверено: в реальном файле `MARK` с 11 метками имеет `size=132=11*12`.

### 4.7 Сообщения и записи боёв

* `IMSG` (входящие): заголовки по **6 байт**, затем данные
  (`VPA/VPADATA.PAS:425-432`, `VPA/MESSAGES.PAS:351-382`):
  `offset:uint32` (смещение+1), `length:uint16`.
* `OMSG` (исходящие): заголовки по **10 байт**
  (`VPA/MESSAGES.PAS:70-73`, `401-425`):
  `offset:uint32`, `length:uint16`, `from:int16`, `to:int16`.
* `MSGO` (объекты сообщений): `number` × 4 байта — смещения в `VPAMSGn.DAT`
  (`VPA/VPAEXIT.PAS:320-330`).
* `VCRS`: `number` × `VCRData` = **100 байт** на запись
  (`VPA/VPADATA.PAS:737-754`, `VPA/VPAEXIT.PAS:363-374`).
  `VCRData`: `K0,int0,plnpic,planet`, по 2 стороны `shpw`, `dd` (name[20],
  dam, crew, id, race, realrace, pic, wl, weaps, bays, tl, tfn, launs), `shld`;
  есть CRC.
* Абсолютное смещение текста сообщения в БД:
  `abs = payload_start - 2 + offset - 1 = payload_start + offset - 3`,
  где `payload_start` — первый байт после 10-байтного `DBlock`
  (`VPA/MESSAGES.PAS:360-364`, `VPA/VPADATA.PAS:1626-1643`).
* Текст: байты символов сдвинуты на +13; `26` = конец строки; `23` отбрасывается.
  VPA читает не более 840 байт на сообщение (`MsgBuf`, `VPA/MESSAGES.PAS:11`).
* В `OMSG` возможны **невалидные слоты заголовков**: при `PHOST` одно сообщение
  (PHOST-служебное) пропускается, а его слот остаётся мусором
  (`VPA/VPAEXIT.PAS:339-356`). В реальном файле первый слот `OMSG` имел
  бессмысленные `offset/length`, а остальные были корректны. Ридер должен
  проверять диапазон и пропускать невалидные слоты.

### 4.8 Прочие блоки

| блок | размер | смысл | код |
|---|---|---|---|
| `PBPS` | 22 | `PBPList = array[1..11] of int16` | `VPA/VPADATA.PAS:294`, `VPA/VPAEXIT.PAS:101-107` |
| `PASS` | 20 | обфусцированный пароль | `VPA/VPAEXIT.PAS:377-388` |
| `VERS` | 0 | `number` = `VerNum` (build VPA, напр. 351/358) | `VPA/VPAEXIT.PAS:393-396` |
| `PHST` | `size` | строка версии PHost (напр. `4.6`), `number=0` | `VPA/VPAEXIT.PAS:400-406` |
| `PEXP` | 500 | `array[1..500] of shortint` | `VPA/VPAEXIT.PAS:264-271` |
| `SEXP` | 999 | `array[1..999] of shortint` | `VPA/VPAEXIT.PAS:255-262` |
| `BLDQ` | 501×2 = 1002 | `array[0..500] of int16` | `VPA/VPAEXIT.PAS:273-280` |

### 4.9 Сопутствующие игровые `.DAT`-файлы

VPA хранит много данных не только в `VPA*.DB`, но и в `.DAT` (это полезно, если
в архиве есть весь набор):

| файл | формат | код |
|---|---|---|
| `GENn.DAT` | `stamp[18]`; offset `$6A` — номер игрока; `$99` — ход; `$8D` — пароль; offset 18 — `ScoreList` (88) | `VPA/VPAINIT.PAS:615-617`, `1437-1442`, `1616-1621` |
| `PDATAn.DAT` | `count:int16`, затем `owner:int16, id:int16, PRecordSize-4 = 81` (итого 85) | `VPA/VPAINIT.PAS:644-647` |
| `BDATAn.DAT` | `count:int16`, затем `id:int16 + BRecordSize-2 = 154` (итого 156) | `VPA/VPAINIT.PAS:734-736` |
| `SHIPn.DAT` | `count:int16`, затем `id:int16 + SRecordSize-2 = 105` (итого 107) | `VPA/VPAINIT.PAS:760-765` |
| `TARGETn.DAT` | `count:int16`, затем `id:int16 + STRec` (32) = 34 | `VPA/VPAINIT.PAS:790-800`, `VPA/VPADATA.PAS:99-112` |
| `MDATA n.DAT`, `MESS n.DAT`, `VCR n.DAT` | `count:int16` + заголовки сообщений + данные (6/10 байт; VCR 100) | `VPA/MESSAGES.PAS:431-433`, `VPA/MSGREAD.PAS:683-757` |

### 4.10 `UTIL3.DAT` — поток сообщений хоста

Формат: повторяющиеся записи

```
rtype : int16   (signed, тип события)
rsize : uint16  (размер payload)
payload : rsize байт
```

Определения типов: `VPA/UTILFMT.PAS:23-300`; чтение потока:
`VPA/MSGREAD.PAS:1255-1272` и далее `case uh.rtype of ...`;
создание/запись служебных записей: `VPA/MSGREAD.PAS:780-885`.
`UTILFMT.PAS` прямо говорит: «UTILx.DAT format definition. This file is shared
between VPA and PCC» (`VPA/UTILFMT.PAS:1-5`).

Тип 13 — управляющая запись `Util13Control` (**89 байт**,
`VPA/UTILFMT.PAS:113-120`, `VPA/MSGREAD.PAS:820-850`):

```
off size поле
  0  18  timestamp   строка "MM-DD-YYYYHH:MM:SS" (без пробела)
 18   2  turn        int16
 20   2  player      int16
 22   1  major       byte
 23   1  minor       byte
 24  32  digest      array[1..8] of longint
 56  32  game        array[1..32] of char (имя игры, напр. "01NOV3-3")
 88   1  release     char
```

Тип 30 (`rsize=0`) — конец файла (`VPA/MSGREAD.PAS:863-869`).

Эмпирически в `01NOV3-3.RAR:UTIL3.DAT` встречены типы (размер payload):

```
0:18  1:6  4:35  5:12  6:6  7:30  10:34  11:4  12:42  13:89
22:44  26:8  29:16  30:0  35:4  37:72  38:16  39:150
```

Тип 39 (очередь строительства) переменный: `rsize` не равен одной структуре
`Util39QueueEntry` (10 байт), внутри записи их может быть несколько.
Тип 7 (`Util7Battle`) в исходнике сейчас 32 байта (`16 × int16`,
`VPA/UTILFMT.PAS:75-87`), а в реальном файле `rsize=30` (15 int16) — старое
или иное поколение хоста. **Вывод: всегда пропускать запись по `rsize`, а не по
`SizeOf(record)`.**

Имя `UTIL3.DAT` = `UTIL<player>.DAT` (`VPA/MSGREAD.PAS:794`). Файл создаёт хост
(Tim-Host); PHost его не использует (`VPA/MSGREAD.PAS:791`).

---

## 5. План Python-ридера

### 5.1 Архитектура

1. **Источник**: путь к файлу или поток. Для архивов коллекции:
   `unrar p -inul archive VPA3.DB` / `unzip -p archive VPA3.DB` или
   `rarfile`/`pyunzip` с внешним `unrar`. Читать через `mmap` (файлы до многих МБ).
2. **Контейнер**: проверить заголовок/версию; идти по `TURN`-блокам; внутри —
   по `DBlock`; строго проверять, что каждый уровень заканчивается ровно там,
   где заявлено.
3. **Диспетчер блоков**: для известных тегов разобрать записи; для неизвестных
   просто пропустить `size` байт и запомнить тег.
4. **Модель**: `Turn(number, stamp, score, blocks)`, `Entity(tag, id, fields)`,
   `Message(index, sender, recipients, raw, text)`.
5. **Утилита `UTIL.DAT`**: отдельный простой цикл `rtype/rsize`; типы 0..57
   разбирать по `UTILFMT.PAS`, неизвестные пропускать.

### 5.2 Эскиз кода

```python
import struct, mmap

H = struct.Struct('<h')
I = struct.Struct('<i')
TURN_HDR = 116
DBLOCK = 10

REC_TOTAL = {          # id(2) + запись в БД
    b'PLAN': 89, b'BASE': 156, b'SHIP': 123,
    b'MINE': 16, b'IONS': 22, b'UFOS': 90, b'WORM': 12,
}

class VpaDB:
    def __init__(self, path):
        self.f = open(path, 'rb')
        self.b = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)

    def parse(self):
        b = self.b
        assert b[:14] == b'VPA Database\r\n'
        ver = b[14]
        if ver != 6:
            raise ValueError(f'unsupported VPA DB version {ver}')
        pos, prev_turn = 15, 0
        while pos < len(b):
            assert b[pos:pos + 4] == b'TURN', (pos, b[pos:pos + 4])
            size, number = struct.unpack_from('<IH', b, pos + 4)
            stamp = b[pos + 10:pos + 28]
            score = struct.unpack_from('<44h', b, pos + 28)
            assert number > prev_turn, 'turns must increase'
            prev_turn = number
            start = pos + TURN_HDR
            end = start + size
            assert end <= len(b)
            yield from self._turn(number, stamp, score, start, end)
            pos = end
        assert pos == len(b)

    def _turn(self, number, stamp, score, q, end):
        while q < end:
            tag = self.b[q:q + 4]
            size, count = struct.unpack_from('<IH', self.b, q + 4)
            payload = q + DBLOCK
            bend = payload + size
            assert bend <= end
            yield from self._block(tag, size, count, payload)
            q = bend
        assert q == end

    def _block(self, tag, size, count, p):
        b = self.b
        if tag in REC_TOTAL:
            per = REC_TOTAL[tag]
            if count * per != size:
                # версия формата могла измениться: доверяем size/count
                per = size // count
                yield ('warning', tag, size, count, per)
            for i in range(count):
                rid = H.unpack_from(b, p + i * per)[0]
                yield (tag, rid, b[p + i * per + 2:p + (i + 1) * per])
        elif tag == b'MARK':
            text = b[p + count * 12:p + size]
            yield ('MARK', count, text)
        elif tag == b'IMSG':
            yield from self._messages(p, size, count, 6)
        elif tag == b'OMSG':
            yield from self._messages(p, size, count, 10)
        elif tag == b'MSGO':
            assert size == 4 * count
            yield ('MSGO', struct.unpack_from(f'<{count}I', b, p))
        elif tag == b'VCRS':
            assert size == 100 * count
        elif tag == b'EPLN':
            assert count == 500 and size == 2000
        elif tag == b'NPLN':
            assert count == 500 and size == 500
        elif tag == b'XYPL':
            assert count == 500 and size == 2000
        elif tag == b'PEXP':
            assert size == 500
        elif tag == b'SEXP':
            assert size == 999
        elif tag == b'BLDQ':
            assert size == 1002
        elif tag == b'VERS':
            yield ('VERS', count)
        elif tag == b'PHST':
            yield ('PHST', b[p:p + size].decode('ascii', 'replace'))
        elif tag == b'PASS':
            yield ('PASS', b[p:p + size])
        else:
            yield ('unknown', tag, size, count)

    def _messages(self, p, size, count, hdr):
        b = self.b
        base = p - 2
        for i in range(count):
            if hdr == 6:
                off, ln = struct.unpack_from('<IH', b, p + i * 6)
                fr = to = None
            else:
                off, ln, fr, to = struct.unpack_from('<IHhh', b, p + i * 10)
            start = base + off - 1
            if not (p + hdr * count <= start and ln > 0 and start + ln <= p + size):
                continue          # невалидный слот (напр. PHOST)
            yield ('msg', i, fr, to, decode_msg(b[start:start + ln]))

def decode_msg(raw):
    lines, cur = [], []
    for c in raw:
        if c == 26:
            lines.append(''.join(cur).rstrip()); cur = []
        elif c == 23:
            pass
        else:
            cur.append(chr(c - 13))
    lines.append(''.join(cur).rstrip())
    return '\n'.join(lines).rstrip()
```

### 5.3 Проверки корректности

Обязательные (дешёвые и сильные):

1. `data[:14] == b'VPA Database\r\n'`, `data[14] == 6`.
2. Трёхуровневое «съедание» файла: после последнего хода `pos == len(file)`;
   после последнего блока хода `q == turn_end`; `payload + size <= turn_end`.
   Именно эти проверки прошли на 5,36 МБ / 64 ходах без единого расхождения.
3. `number` ходов строго возрастает (в выборке 1..64).
4. `size == count * expected` для `PLAN/BASE/SHIP/MINE/IONS/UFOS/WORM`;
   при несовпадении — вывести предупреждение и взять `size // count`.
5. `id` в диапазоне: планеты/базы/мины 1..500, корабли 1..999, бури 1..50,
   UFO 1..100, червоточины 0..199; в пределах хода `id` уникальны.
6. Сообщения: `offset/length` внутри блока, заголовки не пересекаются с данными,
   `len > 0`; невалидные слоты `OMSG` считать пропущенными.
7. `MARK`: `size >= count * 12`.
8. `stamp`: либо `stamp[0] == 0`, либо ASCII `MM-DD-YYYYHH:MM:SS`.
9. Санитарные диапазоны: `owner` 0..12 (0 = ничья), `hull` 0..105,
   `warp` 0..9, `x,y` 0..5000, `climate` 0..100, `N/T/D/M` = -1 или >= 0.
10. Сравнить `TURN.score` с количеством соответствующих сущностей в ходе
    (не как жёсткое равенство: счёт может быть неполным/устаревшим, но расхождение
    полезно логировать).

Для `UTIL.DAT`:

1. `p + 4 + rsize <= len(data)` на каждой записи; в конце `p == len(data)`.
2. Первая запись обычно типа 13, последняя — 30 (`rsize=0`).
3. `Util13Control.game` совпадает с именем игры/каталогом, `turn` совпадает
   с последним ходом `VPA*.DB` (если оба файла из одного архива).
4. Неизвестные `rtype` не ошибка: пропустить по `rsize`, собрать статистику.
5. Для известных типов проверять `rsize` по `UTILFMT`, но **не полагаться** на него
   для навигации (пример типа 7: 30 против 32).

---

## 6. Риски и версионные различия

* **Версия контейнера.** Сейчас `DBVersion=6` (`VPA/VPADATA.PAS:369`); проверено
  122 реальных DB — все версия 6. Более старые VPA могли писать другую версию;
  ридер должен явно отвергать неизвестную версию, а не угадывать.
  `VERS.number` — это билд приложения VPA (351, 358, …), а не версия формата;
  VPA использует его, чтобы перечитать ход при смене версии
  (`VPA/VPAINIT.PAS:592`).
* **Размеры записей могли меняться между версиями VPA.** В контейнере нет схемы:
  только `tag/size/number`. Поэтому `size/count` — единственный авторитетный
  источник; жёсткие константы нужны лишь как проверка. Если `size % count != 0`
  или не совпало с ожиданием — парсить общий префикс полей и логировать.
* **Повторные и неизвестные блоки.** Один тег может встречаться несколько раз
  в ходе; порядок не фиксирован; новые/старые теги надо пропускать по `size`
  (`VPA/VPAEXIT.PAS:64-96`, `VPA/VPADATA.PAS:1688-1695`).
* **`VPA3.DB` — это клиентский взгляд игрока 3, а не состояние хоста.** В нём
  только то, что игрок знает: поля могут быть `-1` («неизвестно»), данные старых
  ходов устареть, а часть ходов обрезана `vpatrunc`. Для извлечения правил игры
  сильных игроков это ценный, но не авторитетный источник; хостовые `.DAT` и
  `UTIL*.DAT` надёжнее по событиям.
* **`PHOST` vs `Tim-Host`.** Наличие `PHST`-блока означает PHost. `UTIL*.DAT`
  нужен только Tim-Host (`VPA/MSGREAD.PAS:791`). Форматы сообщений и `.DAT`
  у PHost могут отличаться; ориентироваться на теги и `size`, а не на предположения.
* **Смешение `.DAT` и БД.** `PRecordSize=85`, `BRecordSize=156`, `SRecordSize=107`
  относятся к `.DAT`; в БД `PRec=87`, `BRec=154`, `SRec=123` (хранится 121).
  Не использовать константы `*RecordSize` для разбора блоков БД.
* **Знаковые 16-битные поля.** `int16` может быть отрицательным (`-1` часто
  означает «неизвестно», координаты могут быть отрицательными в служебных
  значениях). Читать `<h`, а не `<H`, кроме `number`/`size`/`offset`.
* **Строки и кодировка.** Имена и тексты — DOS-кодировка (вероятно CP866 для
  русских имён); тексты сообщений дополнительно сдвинуты на +13 и разделены `26`.
  Декодировать после снятия сдвига.
* **Битые базы.** В `VPA/VPA2.PAS:2942` упомянуто, что проверка номеров планет
  исправила две сломанные `vpa.db`. Значит, реальные файлы могут быть
  повреждены; проверки диапазонов и границ обязательны.
* **`PASS` не является защитой.** Это обфускация, а не шифрование; не стоит
  считать пароль в БД «зашифрованным».
* **`UTIL.DAT` самоописателен, но структуры нестабильны.** Всегда идти по
  `rsize`; тип 39 может содержать массив элементов, тип 7 уже не совпал по размеру
  с текущим `UTILFMT.pas`.

---

## 7. Ключевые места в исходниках

```
VPA/VPADATA.PAS:34-199       PRec, BRec, SRec, STRec, MRec, IRec, URec, WRec, EPln, MapMark
VPA/VPADATA.PAS:268-304      TurnData, ScoreList, TRec
VPA/VPADATA.PAS:368-472      заголовок, версия, DBlock/TBlock, формат VPA.db, теги
VPA/VPADATA.PAS:737-754      VCRData
VPA/VPADATA.PAS:1379-1450    ReadTurnList (чтение списка ходов)
VPA/VPADATA.PAS:1511-1700    LoadTurnData (разбор блоков хода)
VPA/VPAEXIT.PAS:23-30        KnownTag
VPA/VPAEXIT.PAS:32-415       SaveData (запись БД)
VPA/VPAINIT.PAS:117          dbname := 'VPA'+plstr+'.DB'
VPA/VPAINIT.PAS:615-800      чтение GEN/PDATA/BDATA/SHIP/TARGET .DAT
VPA/VPAINIT.PAS:1431-1442    GEN.DAT: штамп, игрок, ход
VPA/VPAINIT.PAS:1616-1621    GEN.DAT: пароль
VPA/MESSAGES.PAS:8-73        Msg, OMsgH
VPA/MESSAGES.PAS:351-425     ReadMessage / WriteMessage
VPA/MSGREAD.PAS:780-885      UTIL.DAT: служебные записи
VPA/MSGREAD.PAS:1255-1272+   UTIL.DAT: чтение потока
VPA/UTILFMT.PAS:23-300       структуры записей UTIL.DAT
UNIT/AUXF.PAS:6-7           int = integer, long = longint
vpadata/VPADATA.DOC         описание vpaN.db/vpaN.new/vpatrunc (кодировка DOS)
```
