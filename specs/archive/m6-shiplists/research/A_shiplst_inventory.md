# Инвентаризация коллекции ship-list'ов VGA Planets (`!SHIPLST`)

- Источник: `/home/max/DOS_F/!SHIPLST` (только чтение; ничего не изменялось и не распаковывалось внутрь)
- Объём: **227 файлов, 2,9 MB**, 16 каталогов верхнего уровня
- Дата инвентаризации: 2026-12-10
- Цель: каталогизация коллекции для проекта VPA (клиент) с оценкой пригодности для современного PHost 4.x

---

## 1. Краткая сводка

Коллекция покрывает почти всю историю альтернативных shiplist'ов VGA Planets: от классических HOST-наборов 1994-1996 гг. (ALTLIST2..6, FLEET2, C-LIST2, PSYBORG, RYO_TREK) до PHost-ориентированной линии PLIST (1995-2009, версии 1.x/2.x/3.x) и служебных конфигураций стандартного списка TIM (SHIPLIST, T-LIST).

Главные выводы:

1. **Самый современный и полный пакет - `plist32` (PLIST 3.2, 2009)**: полный набор `.DAT`, `SHIPLIST.TXT` с секцией `%hullfunc`, `PCONFIG.SRC` для PHost 4, `AMASTER.SRC`, `PLANET.NM`/`RACE.NM`/`XYPLAN.DAT`, плюс `MAP.INI`/`MISSION.INI` для клиента VPA.
2. Второй по полноте - `PLIST22` (PLIST 2.2, 1999): полный набор `.DAT`, `HULLFUNC.TXT`, `PCONFIG.SRC`, подробная документация (`PLIST2.TXT`) и Lite-вариант.
3. Оригинальный `PLIST` (1995) - историческая база всей серии, с полной документацией, Lite-вариантом и русским переводом (`PLISTRUS.ZIP`).
4. Классические HOST-наборы (`ALTLIST3`, `ALTLIST4`, `C-LIST2` и др.) хорошо документированы, но не имеют PHost-конфигурации; для PHost их можно использовать как источник `.DAT`.
5. Есть мусор/артефакты: `LIGHT~` (остаток распаковки), HTML-обёртки вместо текстовых файлов в `PLIST24`, 500 байт «хвоста» в трёх `TRUEHULL.DAT` (940 вместо 440).

---

## 2. Методика

- Полный обход дерева: `find` - 227 файлов, что совпадает с заявленным объёмом.
- Текстовые файлы (README, *.TXT, *.DOC, *.ME, DESCRIPT.ION, FILES.BBS, PCONFIG.SRC, SHIPLIST.TXT) прочитаны напрямую.
- ZIP-архивы просматривались через `unzip -l`; их содержимое читалось через `unzip -p` **без распаковки**; временная распаковка для сверки контрольных сумм выполнялась только в `/tmp/opencode/shiplst_work`.
- Для каждого пакета проверялись размеры HULLSPEC/ENGSPEC/BEAMSPEC/TORPSPEC/TRUEHULL.DAT относительно эталона (6300/598/360/470/440 байт).
- Наличие/отсутствие файлов определялось по каталогам верхнего уровня; для `PLIST` отдельно учтены подкаталоги `LIGHT`, `LIGHT~`, `v2`, `v3`.

---

## 3. Общая таблица по 16 каталогам верхнего уровня

| Каталог | Файлов | Пакет / версия | Автор(ы) | Эпоха (по датам файлов) | Ориентация | Документация |
|---|---:|---|---|---|---|---|
| `ALIST` | 14 | FTP-сборник архивов shiplist'ов + `DESCRIPT.ION`, `FILES.BBS` | разные | 1994-1997 | смешанная | `DESCRIPT.ION`, `FILES.BBS` |
| `ALTLIST2` | 15 | Altlist 2 | Jan Peter Dijkstra (Sysma Automatisering) | 1994-04 | HOST 3.x | `README` |
| `ALTLIST3` | 18 | Altlist 3 | Carsten Pinnow, Thomas Voigt, Steffen Pietsch, Matthias Mueller | 1994-08/09 | HOST 3.x | `ALTLIST3.DOC` |
| `ALTLIST4` | 15 | Altlist 4 | Jan Peter Dijkstra (Sysma Automatisering) | 1994-08 | HOST 3.x | `README` |
| `ALTLIST5` | 9 | Team-Shiplist 1.0 | L. Schoonhoven | 1994-10/11 | HOST 3.1 | `READ.ME` |
| `ALTLIST6` | 6 | Alt-Shiplist 1.2 | L. Schoonhoven | 1995-01 | HOST 3.1 | `READ.ME` |
| `C-LIST2` | 11 | C-List 2 | не указан | 1996-10 | HOST | `CLIST2.DOC` |
| `FLEET2` | 6 | Fleet 2 | Bob Duchesneau, Ed Hawkes | 1994-09 | HOST 3.0 | `README` (+ `FLEET2.TXT` в `ALIST/FLT2_TXT.ZIP`) |
| `GLIST` | 7 | GLIST 1.0 | Goroh (goroh@ucr.kiev.ua) | PHost 4 era | PHost 4 | только шапка `PCONFIG.SRC` |
| `PLIST` | 52 | PLIST (оригинал) + LIGHT + PLISTRUS + архивы v2/v3 | PLIST team (Pinnow, Voigt, Pietsch, Mueller), позже «Degi» | 1995-2009 | PHost | `PLIST.DOC`, `HULLS.TXT`, `PLISTRUS.ZIP` |
| `PLIST212` | 13 | PLIST 2.12 (распаковка `PLIST/v2/PLIST212.ZIP`) | «Degi» (PLIST2 team) | 1998-11 | PHost 3.x | нет (только `PCONFIG.SRC`, `HULLFUNC.TXT`) |
| `PLIST22` | 36 | PLIST 2.2 (standard + Lite) | «Degi» (PLIST2 team) | 1999-04 | PHost 3.x | `PLIST2.TXT`, `PLIST.TXT`, `HULL22.TXT` |
| `PLIST24` | 8 | PLIST 2.4 (частично, сохранено с web) | «Degi» (PLIST2 team) | 2002 | PHost 3.x/4 | `PCONFIG.SRC` + HTML-фрагменты |
| `plist32` | 13 | PLIST 3.2 (рабочий набор) | PLIST team / Vagabund-Team | 2009 | **PHost 4** | `SHIPLIST.TXT`, `PCONFIG.SRC` |
| `SHIPLIST` | 1 | Конфиг стандартного списка TIM для PHost | - | PHost 4 era | PHost | `STANDARD.TXT` |
| `T-LIST` | 3 | TList 1.1 + оригинальные TIM `.DAT` + `STANDARD.TXT` | автор TList не указан | 1992-2001 | HOST (DAT) / PHost (конфиг) | `STANDARD.TXT`, HTML в `TLIST11.ZIP` |

Сумма по каталогам: 14+15+18+15+9+6+11+6+7+52+13+36+8+13+1+3 = **227 файлов** ✅

---

## 4. Наличие ключевых файлов по пакетам

Обозначения: ✓ - есть в каталоге верхнего уровня, — - нет, (z) - только внутри ZIP-архивов, (h) - есть, но в виде HTML-обёртки.

| Каталог | HULLSPEC | ENGSPEC | BEAMSPEC | TORPSPEC | TRUEHULL | HULLFUNC | SHIPLIST.TXT | PCONFIG.SRC | RACE.NM | PLANET.NM | XYPLAN |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `ALTLIST2` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | — | ✓ | ✓ | ✓ |
| `ALTLIST3` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | — | ✓ | ✓ | — |
| `ALTLIST4` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | — | ✓ | ✓ | ✓ |
| `ALTLIST5` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | — | ✓ | ✓ | ✓ |
| `ALTLIST6` | ✓ | ✓ | ✓ | ✓ | ✓ (940) | — | — | — | — | — | — |
| `C-LIST2` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | — | — | — | — |
| `FLEET2` | ✓ | ✓ | ✓ | ✓ | ✓ (940) | — | — | — | — | — | — |
| `GLIST` | ✓ | ✓ | ✓ | ✓ | ✓ | — | — | ✓ | ✓ | — | — |
| `PLIST` | ✓ | ✓ | ✓ | ✓ | ✓ | (z) | (z) | ✓ | ✓ | ✓ | — |
| `PLIST212` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | — | ✓ | — | — | — |
| `PLIST22` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | — | ✓ | — | — | — |
| `PLIST24` | ✓ | ✓ | ✓ | ✓ | ✓ | (h) | — | ✓ | — | — | — |
| `plist32` | ✓ | ✓ | ✓ | ✓ | ✓ | в `SHIPLIST.TXT` | ✓ | ✓ | ✓ | ✓ | ✓ |
| `SHIPLIST` | — | — | — | — | — | — | конфиг `STANDARD.TXT` | — | — | — | — |
| `T-LIST` | (z) | (z) | (z) | (z) | (z) | (z) | конфиг `STANDARD.TXT` | — | — | — | — |

Примечания: `PLIST/LIGHT` и `PLIST/LIGHT~` содержат полный Lite-набор `.DAT`; архивы `PLIST/v2` и `PLIST/v3` содержат `.DAT` + `hullfunc`/`shiplist.txt`/`pconfig.src` (см. раздел 5).

---

## 5. Детальный разбор

### 5.1 `ALIST` - FTP-сборник (14 файлов)

Содержит ZIP-архивы и каталог-описание:

- `DESCRIPT.ION`, `FILES.BBS` - описания пакетов с указанием происхождения (ftp.demon.co.uk, teleport.com и др.);
- `ALTLIST2.ZIP` … `ALTLIST6.ZIP`, `C-LIST2.ZIP`, `FLT2_DAT.ZIP`, `FLT2_DOC.ZIP`, `FLT2_TXT.ZIP`, `FLT2_WRI.ZIP`, `PSYBORG.ZIP`, `RYO_TREK.ZIP`.

Проверено по контрольным суммам: распакованные каталоги `ALTLIST2`..`ALTLIST6`, `C-LIST2`, `FLEET2` **побайтно совпадают** с соответствующими ZIP (15/15, 18/18, 15/15, 9/9, 6/6, 11/11, 6/6 файлов).

Уникальные архивы без распакованных копий: `PSYBORG.ZIP` (5 `.DAT` + `OUTPUT.DOC` - Word 6.0, текстового README нет; внутри документа заголовок «EXPERIMENTAL SHIP DESIGNS FOR VGAP - By The Psyborg, Email: PSYBORG@UCLA.EDU»), `RYO_TREK.ZIP` (5 `.DAT` + `Treklist Documentation.txt`, автор Ryo Nakamura, основа - Star Trek Alt-race list от Biomenaced, для HOST 3.20.x; в документации упоминается `hconfig.hst`, но в архиве его нет), `FLT2_*` (данные и документация Fleet 2).

### 5.2 `ALTLIST2` (15) и `ALTLIST4` (15) - Altlist 2/4, Dijkstra

- Автор: Jan Peter Dijkstra, Sysma Automatisering (Enschede, Нидерланды); контакты в `README`.
- Эпоха: апрель 1994 (`ALTLIST2`) и август 1994 (`ALTLIST4`), HOST 3.x.
- Набор: HULLSPEC/ENGSPEC/BEAMSPEC/TORPSPEC/TRUEHULL.DAT + `HCONFIG.HST` (готовая конфигурация HOST) + `XYPLAN.DAT` (новая карта) + `PLANET.NM`/`RACE.NM` + отчёты `SHIPS.TXT`, `OWNERS.TXT`, `ENGINES.TXT`, `WEAPONS.TXT`, `TORPEDOS.TXT`.
- `README` (12 и 15 KB) - подробная философия дизайна: баланс 11 рас, реалистичные цены, борьба с лимитом 500 кораблей, переработанные двигатели/пушки/торпеды.
- `SHIPS.TXT`/`OWNERS.TXT` сгенерированы утилитой «VGA Planets client support utility v2.30» (та же Sysma).
- Особенности: `ALTLIST4` - переработанная версия с ещё более подробным `README`; оба меняют звёздную карту (`XYPLAN.DAT`), что редкость для альтернативных списков.

### 5.3 `ALTLIST3` (18) - Altlist 3

- Авторы: Carsten Pinnow, Thomas Voigt, Steffen Pietsch, Matthias Mueller (Берлин); e-mail в `ALTLIST3.DOC`.
- Эпоха: август-сентябрь 1994, HOST 3.1.
- Набор: 5 основных `.DAT` + `HULLS.TXT` (26 KB), `BEAMS.TXT`, `ENGINES.TXT`, `TORPS.TXT` + три варианта `RACE1..3` и `PLANET1..3` (`RACE.NM` = `RACE3`, `PLANET.NM` = `PLANET3`).
- `ALTLIST3.DOC` - полное описание, включая инструкцию по установке (заменить старые файлы у хоста и игроков), предупреждение о несовместимости с engine tech shield bonus, рекомендации по настройкам.
- Особенности: описания планет из Perry Rhodan/Star Trek/Star Wars/Dune и имена великих математиков; шуточные имена рас. Это «дедушка» линии PLIST (те же авторы).

### 5.4 `ALTLIST5` (9) / `ALTLIST6` (6) - Team-Shiplist 1.0 и Alt-Shiplist 1.2

- Автор: L. Schoonhoven.
- `ALTLIST5/READ.ME` - «TEAM-SHIPLIST V. 1.0», октябрь-ноябрь 1994; `ALTLIST6/READ.ME` - «ALT-SHIPLIST V. 1.2», январь 1995.
- Оба для VGA Planets 3.1, HOST; содержат рекомендации по настройкам HOST (отключить web mines, hiss, Fed crew bonus, jump drives и т.д.), таблицы налогов/шахт/бойцов/ground attack по расам.
- `ALTLIST5`: 5 `.DAT` + `PLANET.NM` + `RACE.NM` + `XYPLAN.DAT` + `READ.ME`.
- `ALTLIST6`: только 5 `.DAT` + `READ.ME` (без `.NM`, без `XYPLAN`); **`TRUEHULL.DAT` 940 байт** (440 валидных + 500 нулевых байт).
- Назначение: сбалансированные командные игры 11 рас (Team A/Team B).

### 5.5 `C-LIST2` (11) - C-List 2

- Автор не указан; эпоха - октябрь 1996.
- `CLIST2.DOC` (8 KB) - единственная документация: инструкция по установке (копировать 5 `.DAT` в каталог VGA Planets или в `vpwork` для Winplan), описание рас и целей (усиление торпедных рас против fighter-рас, дешёвые торпеды, минеральная стоимость = масса).
- Набор: 5 `.DAT` + `HULLDAT.TXT` (52 KB), `BEAMDAT.TXT`, `ENGDAT.TXT`, `TORPDAT.TXT`, `TRUEDAT.TXT`.
- Классический HOST-набор, 11 рас, без PHost-настроек.

### 5.6 `FLEET2` (6) - Fleet 2

- Авторы: Bob Duchesneau, Ed Hawkes (Канада), сентябрь 1994.
- `README`: «Fleet 2 is an alternate set of racial fleets for use with VGA Planets 3.0»; 5 `.DAT` файлов.
- Полная документация - `FLEET2.TXT` (63 KB) в `ALIST/FLT2_TXT.ZIP`, плюс `FLEET2.DOC` (Word, 116 KB) и `FLEET2.WRI` (93 KB) в отдельных архивах.
- Особенности: ожидается выключенный engine shield bonus; `TRUEHULL.DAT` 940 байт (440 валидных + 500 байт мусора от сектора диска: читаются строки `AUTOEXECBAT`, `CONFIG SYS`, даты `7101201` и т.п.).

### 5.7 `GLIST` (7) - GLIST 1.0

- Автор: Goroh (goroh@ucr.kiev.ua), ориентировано на PHost 4 («PHost 4 Configuration File -- Alternative Combat/Alternative Shiplist 'GLIST 1.0'»).
- Набор: 5 `.DAT` + `RACE.NM` + `PCONFIG.SRC` (16 KB). Нет `README`, нет `HULLFUNC.TXT`/`SHIPLIST.TXT`, нет `PLANET.NM`/`XYPLAN.DAT`.
- Шапка `PCONFIG.SRC`: «Detailed informations at: <not available now>»; используются PBP build queue, alternative towing, experience. Конфиг редактировался под PHost 4 (`MapTruehullByPlayerRace = Yes`, `NumShips = 500`).
- Ограничение: документация отсутствует; назначение можно понять только по конфигу и `.DAT`.

### 5.8 `PLIST` (52) - оригинальный PLIST и архивы серии

- `PLIST.DOC` (идентичен `PLIST22/PLIST.TXT`, md5 `41fbbd…`) - описание оригинального PLIST 1995 года, для PHost 3.15.x/3.2.x, альтернативный бой.
- Основной набор: 5 `.DAT` + `PCONFIG.SRC` (6 KB, PHost 1.6-эпохи) + `HULLS.TXT` (34 KB), `BEAMS.TXT`, `ENGINES.TXT`, `TORPS.TXT`, `HULLS.DSN`, `EQUIPMNT.DSN`, `PLANET.NM`, `RACE.NM`, `PLANETS/PLANET1-4.NM`, `RACES/RACE1-3.NM`.
- `LIGHT/` - Lite-версия (дешевле корабли): 5 `.DAT` + `PLANET.NM`, `RACE.NM`, `BEAMSL.TXT`; `LIGHT~/` - **остаток распаковки**: те же `.DAT` (побайтно) плюс три текста, которых нет в `LIGHT` - `ENGINESL.TXT`, `HULLSL.TXT`, `TORPSL.TXT` (HULL REPORT BY RACES, 1995, Carsten Pinnow).
- `PLISTRUS.ZIP` - русский перевод PLIST 2.2: `plist22.rus` + 11 файлов `r01plist.vpl`…`r11plist.vpl` (описание кораблей по расам, кодировка CP866).
- `v2/` - архивы PLIST (1995), PLIST 2.12 (1998), PLIST 2.2 (1999, с Lite, Excel-таблицами `hull22.xls`/`hull22l.xls` и `hullfunc.dat`), PLIST 2.4 (2002).
- `v3/` - архивы PLIST 3.1 (2007) и PLIST 3.2 (2009) в вариантах standard/lite/heavy; внутри `shiplist.txt` с `%hullfunc`, `hullfunc.dat`, `pconfig.src`, `amaster.src`, `planet.nm`, `race.nm`, HTML/PDF-таблицы, файлы «Main differences PLIST…».

### 5.9 `PLIST212` (13) - PLIST 2.12

- Распаковка `PLIST/v2/PLIST212.ZIP` (ноябрь 1998): 5 `.DAT` + `HULLFUNC.TXT` (166 байт) + `PCONFIG.SRC` (11,5 KB) + текстовые таблицы `HULLDAT.TXT` (41 KB), `BEAMDAT.TXT`, `ENGDAT.TXT`, `TORPDAT.TXT`, `TRUEDAT.TXT` + **пустой `PATH.DAT`** (0 байт).
- Документации нет; версия определяется по `PCONFIG.SRC` и составу файлов.
- `HULLFUNC.TXT` (PHost 3.x): hull 15 → function 6, hull 85 → 10, hull 99 → 13.

### 5.10 `PLIST22` (36) - PLIST 2.2 standard + Lite

- `PLIST2.TXT` (14 KB) - главный документ: что изменено в 2.2, проблемные места оригинального PLIST, рекомендации по установке (копировать `.DAT` в `VPWORKx`), настройки PHost (`AlternativeAntiCloak = Yes`, `MaxPlanetaryIncome = 5000`, `RamScoopFuelPerLY = 1` и т.д.).
- `PLIST.TXT` = `PLIST.DOC`; `HULL22.TXT` - таблица кораблей по расам; `HULL22.XLS` - Excel.
- Standard: 5 `.DAT` + `HULLFUNC.TXT` (167 байт) + `HULLFUNC.DAT` (388 байт - **бинарный hullfunc** PHost, заголовок «PList2.2») + `PCONFIG.SRC` (12,6 KB).
- `LITE/`: 5 `.DAT` + `HULLFUNC.TXT` + `PCONFIG.SRC` (11,5 KB) + таблицы.
- Ориентация: PHost 3.x, альтернативный бой; для PHost 4 формат `HULLFUNC.TXT`/`PCONFIG.SRC` в основном совместим, но конфиг требует ревизии.

### 5.11 `PLIST24` (8) - PLIST 2.4 (частично)

- 5 `.DAT` (июль 2002) + `PCONFIG.SRC` + `HULLFUNC.TXT` + `PCONFI~1.FRA`.
- `HULLFUNC.TXT` - **не текст, а сохранённая HTML-страница PlanetsCentral** (5 KB), внутри `<pre>` реальный hullfunc: `Hull = 93 → Function 6`, `Hull = 48 → 16`, `Hull = 80 → 10`, `Hull = 102 → 13`.
- `PCONFI~1.FRA` - тоже HTML-страница (`pconfig.src.frag`), французская локализация параметров PCONFIG (фрагмент, не полный конфиг).
- `PCONFIG.SRC` - текстовый, «This file should work with PList 2.3 and PList 2.4».
- Версия неполная: нет README, нет настоящего `HULLFUNC.TXT`, нет `shiplist.txt`; HTML-файлы нужно «распечатать» из `<pre>` перед использованием.

### 5.12 `plist32` (13) - PLIST 3.2

Самый современный рабочий набор:

- `HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT`, `TRUEHULL.DAT` - PLIST 3.2;
- `SHIPLIST.TXT` (26 KB) - файл конфигурации списка с секцией `%hullfunc` и комментариями по каждому кораблю (идентичен `plist3.2/shiplist.txt` из `PLIST/v3/pl32_std.zip`);
- `PCONFIG.SRC` - конфигурация PHost 4 («PHost 4 Configuration File -- Simple Version», `GameName = Pleiades 9`);
- `AMASTER.SRC` (43 KB) - конфигурация генератора вселенной Amaster 3.10g;
- `MAP.INI` (`Explore = No`, `Size = 2000`, `Wrap = Yes`) и `MISSION.INI` (список нестандартных миссий PHost 4) - **файлы клиента VPA**;
- `PLANET.NM`, `RACE.NM`, `XYPLAN.DAT`.

Особенность: `HULLSPEC.DAT`/`ENGSPEC.DAT` этого каталога не совпадают ни с одним из архивов `pl31_*`/`pl32_*` (видимо, отредактированы вручную), остальные `.DAT` совпадают с `pl32_std.zip`.

### 5.13 `SHIPLIST` (1) - конфиг стандартного списка TIM

`STANDARD.TXT` - «Ship list configuration for the Standard Ship List ("Tim list")» для PHost: секции `% PHOST` и `% HULLFUNC` (101 строка). Это не альтернативный список, а эталонная конфигурация совместимости с TIM-списком. Идентичен `T-LIST/STANDARD.TXT`.

### 5.14 `T-LIST` (3) - TList 1.1 и оригинальные TIM `.DAT`

- `STANDARD.TXT` - см. выше.
- `TList.zip` - самые первые TIM `.DAT` (1992-1993): `TRUEHULL.DAT` 940 байт (с «хвостом» мусора), остальные эталонных размеров.
- `TLIST11.ZIP` - TList 1.1 (2001): 5 `.DAT` + `Hullfunc.txt` (166 байт) + таблицы `ENGDAT.TXT`, `HULLDAT.TXT` (41 KB), `BEAMDAT.TXT`, `TORPDAT.TXT`, `TRUEDAT.TXT` + HTML `hulls_ori-11.html` («Differences between version 1.1 and Tim's original shiplist») и `hulls_101-11.html` («…1.1 and 1.01»).

---

## 6. Проверка размеров `.DAT`

Эталон: HULLSPEC 6300, ENGSPEC 598, BEAMSPEC 360, TORPSPEC 470, TRUEHULL 440 байт.

В файловой системе: по 16 файлов каждого из пяти основных `.DAT` (плюс ещё внутри ZIP-архивов), всего 86 `*.dat`.

| Файл | Эталон | Отклонения | Комментарий |
|---|---:|---|---|
| `HULLSPEC.DAT` | 6300 | нет | все 16 совпадают |
| `ENGSPEC.DAT` | 598 | нет | все 16 совпадают |
| `BEAMSPEC.DAT` | 360 | нет | все 16 совпадают |
| `TORPSPEC.DAT` | 470 | нет | все 16 совпадают |
| `TRUEHULL.DAT` | 440 | **3 файла по 940** | `ALTLIST6/TRUEHULL.DAT` (+500 нулей), `FLEET2/TRUEHULL.DAT` (+500 мусора), `T-LIST/TList.zip → TRUEHULL.DAT` (+500 мусора) |
| `PATH.DAT` | - | 0 | `PLIST212/PATH.DAT` - пустой вспомогательный файл |
| `HULLFUNC.DAT` | - | 388 | `PLIST22/HULLFUNC.DAT` - бинарный hullfunc PHost, не стандартный `.DAT` |

Пояснение по 940: валидная часть `TRUEHULL.DAT` - первые 440 байт (11 рас × 20 слотов × 2 байта). «Хвост» 500 байт - остатки сектора дискеты (в `FLEET2` видны строки `AUTOEXECBAT`, `CONFIG SYS`, даты) или нули. HOST читает только первые 440 байт, но конвертеры/утилиты могут ругаться - при импорте в проект хвост надо отсекать.

---

## 7. Дубли и связи

- `ALIST/*.ZIP` ↔ одноимённые каталоги `ALTLIST2..6`, `C-LIST2`, `FLEET2` - побайтные дубли (проверено по md5 для всех 7 пар).
- `PLIST/LIGHT` ↔ `PLIST/LIGHT~` - одинаковые `.DAT`; `LIGHT~` - незавершённая распаковка с текстами `ENGINESL.TXT`/`HULLSL.TXT`/`TORPSL.TXT`.
- `PLIST` (каталог) - распаковка `PLIST/v2/PLIST.ZIP` (33 файла), в которой три текста LIGHT (`ENGINESL.TXT`, `HULLSL.TXT`, `TORPSL.TXT`) лежат в `LIGHT~`, плюс `PLISTRUS.ZIP` и архивы `v2/` (4) и `v3/` (7).
- `PLIST212` = `PLIST/v2/PLIST212.ZIP`; `PLIST22` = `PLIST/v2/PLIST22.ZIP` (36 из 37 файлов, отсутствует `Lite/hull22l.txt`); `PLIST24` - частично `plist24.zip` (DAT-файлы совпадают, `HULLFUNC.TXT` заменён HTML-версией).
- `PLIST/v2/PLIST22.ZIP` и `PLIST212` делят одинаковые `BEAMSPEC.DAT` и `TORPSPEC.DAT`.
- `PLIST/PLIST.DOC` = `PLIST22/PLIST.TXT`.
- `SHIPLIST/STANDARD.TXT` = `T-LIST/STANDARD.TXT`.
- Во всех остальных случаях `HULLSPEC.DAT` разных пакетов различаются - это самостоятельные списки.

---

## 8. Пригодность для современного PHost 4.x и клиента VPA

Критерий: полный набор `.DAT` + текстовое описание + желательно `shiplist`/`hullfunc`, плюс совместимость форматов PHost 4 и удобство для VPA.

| Пакет | PHost 4.x | VPA | Оценка |
|---|---|---|---|
| `plist32` | **Да**: `SHIPLIST.TXT` с `%hullfunc`, `PCONFIG.SRC` PHost 4, `AMASTER.SRC` | **Да**: `MAP.INI`, `MISSION.INI`, `SHIPLIST.TXT` (VPA 3.63b), `.NM`, `XYPLAN` | ★★★★★ лучший кандидат |
| `PLIST/v3/pl32_*.zip` | Да: те же данные + `hullfunc.dat`, таблицы, «Main differences» | Да (через извлечение) | ★★★★★ канонический источник PLIST 3.2 |
| `PLIST22` | Частично: `HULLFUNC.TXT` совместим, `PCONFIG.SRC` - PHost 3.x, требует ревизии | Да: `.DAT` + `HULLFUNC.TXT` + таблицы | ★★★★☆ |
| `PLIST` (оригинал) | Частично: старый `PCONFIG.SRC` (PHost 1.6), `HULLFUNC` нет | Да: `.DAT` + `HULLS.TXT`/`BEAMS.TXT` | ★★★☆☆ историческая ценность |
| `PLIST212` | Частично: есть `HULLFUNC.TXT` и `PCONFIG.SRC` 3.x | Да | ★★★☆☆ нет документации |
| `PLIST24` | Частично: `PCONFIG.SRC` + hullfunc в HTML | После очистки | ★★☆☆☆ требуется ремонт |
| `GLIST` | Да: `PCONFIG.SRC` PHost 4 | Да: `.DAT` + `RACE.NM` | ★★★☆☆ нет документации |
| `ALTLIST3` | Нет конфига PHost, но полный `.DAT` + подробный `ALTLIST3.DOC` | Да | ★★★☆☆ |
| `ALTLIST2`/`ALTLIST4` | Нет, HOST-only | Да: + `XYPLAN`, `HCONFIG` | ★★★☆☆ |
| `ALTLIST5`/`ALTLIST6` | Нет | Да | ★★☆☆☆ |
| `C-LIST2` | Нет | Да: + таблицы | ★★☆☆☆ |
| `FLEET2` | Нет | Да (после обрезки TRUEHULL) | ★★☆☆☆ |
| `RYO_TREK` | Нет | Да: Trek-тематика | ★★☆☆☆ |
| `PSYBORG` | Нет | Да | ★☆☆☆☆ только Word-документ |
| `SHIPLIST` | Да: `STANDARD.TXT` | - | ★★★☆☆ справочный конфиг |
| `T-LIST` | `STANDARD.TXT` + `Hullfunc.txt` | Да | ★★★☆☆ исторический TIM |

---

## 9. Что включить в проект первыми (топ-10)

1. **`plist32`** - единственный пакет, где сразу есть PHost 4-конфиг, `SHIPLIST.TXT` с hullfunc, `.NM`/`XYPLAN` и VPA-файлы `MAP.INI`/`MISSION.INI`. Эталон современного списка.
2. **`PLIST/v3/pl32_std.zip`**, **`pl32_lit.zip`**, **`pl32_hvy.zip`** - канонические архивы PLIST 3.2 (standard/lite/heavy) с таблицами и настройками; источник для вариантов.
3. **`PLIST22`** - PLIST 2.2: полная документация (`PLIST2.TXT`), `HULLFUNC.TXT`, Lite-вариант и Excel-таблицы (`HULL22.XLS`); лучший пример «средней» эпохи.
4. **`PLIST`** - оригинальный PLIST 1995 г. с `PLIST.DOC`, `HULLS.TXT`, Light-версией и `PLISTRUS.ZIP`; база для сравнения версий.
5. **`PLIST212`** - PLIST 2.12: переходная версия с `HULLFUNC.TXT` и `PCONFIG.SRC`; полезна для истории линейки.
6. **`ALTLIST4`** - самый документированный HOST-список с новой картой (`XYPLAN.DAT`) и `HCONFIG.HST`.
7. **`ALTLIST3`** - классика HOST 3.1 с `ALTLIST3.DOC` и вариантами имён планет/рас; прямой предшественник PLIST.
8. **`C-LIST2`** - HOST-список с таблицами `.TXT` на все компоненты и понятным `CLIST2.DOC`.
9. **`T-LIST`** - оригинальные TIM `.DAT` + TList 1.1 + `STANDARD.TXT`: полезно как эталон совместимости со стандартным списком.
10. **`PLIST24`** - если нужна версия 2.4: после извлечения реального `HULLFUNC.TXT` и `PCONFIG.SRC` из HTML-обёрток и проверки комплектности.

Почему именно так: первые пять пунктов (PLIST 3.2/2.2/1.x/2.12) дают непрерывную линейку одного дизайна с готовыми PHost-конфигами и hullfunc-файлами; ALTLIST4/ALTLIST3/C-LIST2/T-LIST покрывают классические HOST-списки и стандарт TIM, что важно для тестов совместимости клиента VPA с разными форматами `.DAT`.

---

## 10. Самопроверка

- Все **16 каталогов верхнего уровня** покрыты: `ALIST`, `ALTLIST2`, `ALTLIST3`, `ALTLIST4`, `ALTLIST5`, `ALTLIST6`, `C-LIST2`, `FLEET2`, `GLIST`, `PLIST`, `PLIST212`, `PLIST22`, `PLIST24`, `plist32`, `SHIPLIST`, `T-LIST`.
- Число файлов по каталогам сходится с `find`: 14+15+18+15+9+6+11+6+7+52+13+36+8+13+1+3 = **227**; объём - 2,9 MB.
- В отчёте есть ссылки на конкретные документы: `ALTLIST2/README`, `ALTLIST4/README`, `ALTLIST3.DOC`, `ALTLIST5/READ.ME`, `ALTLIST6/READ.ME`, `C-LIST2/CLIST2.DOC`, `FLEET2/README` и `FLEET2.TXT`, `PLIST/PLIST.DOC`, `PLIST22/PLIST2.TXT`, `PLIST24/PCONFIG.SRC`, `plist32/SHIPLIST.TXT`, `SHIPLIST/STANDARD.TXT`, `ALIST/RYO_TREK.ZIP → Treklist Documentation.txt`.
- Материалы в `/home/max/DOS_F/!SHIPLST` не изменялись; распаковка выполнялась только в `/tmp/opencode/shiplst_work`.
