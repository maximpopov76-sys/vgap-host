# M6-shiplists: сводка исследования (альтернативные ship-list'ы)

Источники: `A_shiplst_inventory.md`, `B_docs_installation.md`,
`C_phost_semantics.md`, `D_client_vpa.md` (эта же папка), материалы
`/home/max/DOS_F/!SHIPLST`, `/home/max/DOS_F/FAQ&DOC`,
`/home/max/DOS_F/!HOSTS/PHOST/phost4/doc/HTML`, `VPA/` и код проекта.

## 1. Что такое ship list

Ship list («список кораблей», «шиплист») — это **набор файлов**, а не один
файл. Канонический состав (PHost 4, `glossary.html#shiplist`):

| Файл | Что задаёт | Размер/лимит |
|---|---|---|
| `HULLSPEC.DAT` | 105 корпусов (характеристики, цены, tech, picture) | 6300 байт |
| `TRUEHULL.DAT` | какие корпуса может строить каждый игрок | 11 × 20 WORD = 440 байт |
| `ENGSPEC.DAT` | 9 двигателей | 598 байт |
| `BEAMSPEC.DAT` | 10 лучевых оружий | 360 байт |
| `TORPSPEC.DAT` | 10 торпед/труб | 470 байт |
| `shiplist.txt` (опционально) | ship-list-специфичные параметры PHost + hull functions | — |

Рядом кладут `RACE.NM`, `PLANET.NM` (имена рас/планет) и иногда
`XYPLAN.DAT` (карта). Текстом корабли, цены и техи **не задать** — только
бинарными `.DAT`; `shiplist.txt` управляет поведением (в основном боем),
способностями корпусов (`% HULLFUNC`) и некоторыми вспомогательными
ценами.

## 2. Как это подключается на хосте (PHost)

1. Пять `.DAT` и (опционально) `hullfunc.txt` кладутся в **каталог игры**
   или в корневой каталог PHost; поиск: game → root
   (`hosting.html#altlist`).
2. `shiplist.txt` и `pconfig.src` PHost ищет **только в каталоге игры**
   (`config.html#pconfig-fmt`). `shiplist.txt` обязан содержать корректные
   разделители секций (`% PHOST`, `% HULLFUNC`).
3. Приоритет текстовой части: `shiplist.txt` есть → `hullfunc.txt`
   игнорируется; иначе `hullfunc.txt`; иначе встроенные умолчания,
   совместимые с HOST (`hullfunc.html#format`).
4. `hullfunc.dat` PHost не читает никогда: он его **пишет** ключом
   `phost -l` для сторонних утилит (`tech.html#hullfuncdat`).
5. Контроль согласованности клиента и хоста: дайджесты
   `HULLSPEC/ENGSPEC/BEAMSPEC/TORPSPEC/TRUEHULL/XYPLAN/Configuration/RACE.NM`
   в `util.dat` record 13 (`utildata.html#13`). При расхождении — red/yellow
   status, PHost игнорирует такой TRN.
6. `TRUEHULL.DAT` индексируется по номеру игрока; при
   `MapTruehullByPlayerRace = Yes` — по эффективной расе (`PlayerRace`),
   но это поддерживают только VPA/PCC. В нашем проекте сейчас
   `MapTruehullByPlayerRace = No`, `PlayerRace = 1..11`.

## 3. Как это подключается на клиенте (VPA 3.67.6)

- VPA читает `HULLSPEC/TRUEHULL/ENGSPEC/BEAMSPEC/TORPSPEC.DAT`,
  `RACE.NM`, `PLANET.NM` из каталога игры (затем из текущего каталога =
  `VPA/`), `PCONFIG.SRC` и `MISSION.INI` — из каталога игры.
- **HULLFUNC: только `HULLFUNC.TXT`** (ровно такое имя, верхний регистр,
  только каталог игры). `HULLFUNC.DAT` и `SHIPLIST.TXT` VPA 3.67.6 не
  открывает вообще; при отсутствии `.TXT` молча используются встроенные
  функции стандартного списка, а при наличии `.TXT` встроенный набор
  очищается (`ClearInit`) и применяется только содержимое файла.
- Ограничения VPA 3.67.6: максимум 105 корпусов; ключ `Level`
  игнорируется (с предупреждением); картинки берутся из `RESOURCE.PLN`
  по номеру `Picture` из `HULLSPEC.DAT`.
- `shiplist.txt` клиенту не нужен; `hullfunc.dat` клиенту бесполезен.

## 4. Совместимость и подводные камни

- PLIST создан под PHost и альтернативный бой (`AllowAlternativeCombat`);
  классические ALTLIST/C-LIST/FLEET2 — HOST-эпохи, для PHost пригодны как
  набор `.DAT`, но без PHost-конфига.
- `Init = Clear` в hullfunc/sh apost может снести стартовые назначения
  (PlanetImmunity, Tow, Boarding, FullWeaponry) — см. `faq.html#nohullfunc`.
- Пустой `HULLFUNC.TXT` = все спецфункции отключены.
- DOS `PLANETS.EXE` проверяет сумму 4 файлов = 338817; PHost — нет, но
  фиксированные размеры `.DAT` полезно контролировать.
- Старый `TRUEHULL.DAT` встречается размером 940 байт: валидны первые
  440, «хвост» надо отсекать.
- Старые файлы в каталоге игры молча перекрывают новые глобальные.

## 5. Коллекция `!SHIPLST` (кратко)

16 каталогов, 227 файлов. Лучшие кандидаты для PHost 4 + VPA:
`plist32` (PLIST 3.2: полный `.DAT`, `SHIPLIST.TXT` с `%hullfunc`,
PHost-4 `PCONFIG.SRC`, `RACE/PLANET.NM`, VPA-файлы) и архивы
`PLIST/v3/pl32_{std,lit,hvy}.zip`; далее `PLIST22`, оригинальный `PLIST`,
`PLIST212`, `GLIST`. Классика (`ALTLIST2..6`, `C-LIST2`, `FLEET2`) полезна
как `.DAT`-наборы. Подробности и таблица пригодности — в
`A_shiplst_inventory.md`.

## 6. Что уже есть в проекте и чего не хватает

Есть:
- `create_universe()` копирует стандартные `.DAT` из `assets/specs` и
  текстовые конфиги в `game/shiplist/` (но PHost их там **не читает**:
  ему нужен `shiplist.txt` в корне игры);
- `SPEC_FILES` в `linking.py` доставляет клиенту `.DAT`, `pconfig.src`,
  `mission.ini`, но вместо `HULLFUNC.TXT` кладёт `hullfunc.dat`;
- `TRUEHULL.DAT` уже используется при создании стартовых кораблей.

Не хватает:
- каталога/библиотеки shiplist'ов и выбора при создании вселенной;
- установки `shiplist.txt` (и `pconfig.src` пакета) в каталог игры;
- генерации и доставки `HULLFUNC.TXT` клиенту;
- валидации пакетов и фиксации выбранного списка в маркере игры;
- UI-раздела Ship list в Master (и отображения в Host).
