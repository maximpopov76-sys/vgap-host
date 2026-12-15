# E. Полнота и унификация ship-list'ов VGA Planets (`!SHIPLST`)

**Роль:** subagent-исследователь данных VGA Planets.
**Источник материалов (только чтение):** `/home/max/DOS_F/!SHIPLST` — 16 каталогов верхнего уровня, 227 файлов, 2,9 MB.
**Проект:** `/home/max/Coding/VPA/test_host`.
**Дата:** 2026-12-10.
**Артефакты:** этот отчёт и `library-manifest.draft.json` (рядом). Больше ничего не создавалось и не изменялось.
**Рабочая папка:** `/tmp/opencode/shiplst_work` (скрипты `analyze.py`, `aux.py`, `decode.py`, `make_manifest.py`, `gen_tables.py`; промежуточные `sets.json`, `aux.json`). Материалы `DOS_F` не распаковывались и не изменялись; ZIP читались потоково через `zipfile`.

**Метод.** Полный обход дерева; для каждого каталога и каждой внутренней папки ZIP, содержащей основные `.DAT`, вычислялся SHA-256 по каждому файлу и сигнатура набора
`sha256(отсортированные строки "ИМЯ:sha256")`. Одинаковые сигнатуры = побайтно одинаковый набор пятёрки. Дополнительно анализировались вспомогательные файлы (`shiplist.txt`, `hullfunc.txt/.dat`, `pconfig.src`, `.NM`, документация), размеры, HTML-обёртки, пустые файлы, а бинарные `hullfunc.dat` декодировались и сверялись с текстовыми источниками. Слово «пакет» ниже означает конкретное физическое место набора (каталог или папку внутри ZIP), «набор»/«группа» — уникальную комбинацию пятёрки.

---

## 1. Краткий итог

1. **Все 42 физических пакета содержат полную пятёрку основных `.DAT`** (`HULLSPEC`, `ENGSPEC`, `BEAMSPEC`, `TORPSPEC`, `TRUEHULL`). Ни один набор не является принципиально неполным по ядру.
2. После дедупликации остаётся **25 уникальных наборов** (42 − 25 = 17 избыточных копий). Большинство дублей — это ZIP-архивы `ALIST/*.ZIP` и `PLIST/v2`, `PLIST/v3`, побайтно повторяющие распакованные каталоги или друг друга.
3. Размеры всех `.DAT` номинальные (6300/598/360/470/440 байт), **кроме трёх `TRUEHULL.DAT` по 940 байт** (`ALTLIST6`, `FLEET2`, `T-LIST/TList.zip`). Во всех трёх первые 440 байт валидны (220 слов, ни одного > 105) и обрезаются детерминированно.
4. **Основная проблема коллекции — не `.DAT`, а текстовая часть PHost:** `hullfunc` и `pconfig`. У PLIST-линейки они в большинстве версий есть (в тексте, в `shiplist.txt` или в бинарном `hullfunc.dat`), у классических HOST-списков их нет и не должно быть, а у `PLIST` (оригинал), `PLIST/LIGHT` и `GLIST` `hullfunc` отсутствует безвозвратно.
5. `PLIST24` — единственный пакет, где `HULLFUNC.TXT` подменён HTML-страницей; настоящий текст лежит в `PLIST/v2/plist24.zip`, извлечение из `<pre>` даёт тот же текст (различие только в CRLF).
6. **Классификация 25 уникальных наборов: A = 18, B = 4, C = 3, D = 0.** Полный набор файлов восстановим для всех, кроме трёх случаев, где спецфункции придётся брать по умолчанию (`PLIST` оригинал, его Lite и `GLIST`).
7. `standard`/`lite`/`heavy` у PLIST 3.x и PLIST 2.2/1.x Lite — **не дубли, а разные наборы `.DAT`**; объединять их в один набор с параметром нельзя. Удивительно, но все варианты PLIST 3.x делят один и тот же `TRUEHULL.DAT`, а варианты PLIST 3.2 — ещё и один и тот же `hullfunc.dat`.

Попутная находка: **`assets/specs` проекта побайтно совпадает с PLIST 3.2 standard** (`pl32_std.zip`), т. е. текущий «стандарт» проекта в действительности является PLIST 3.2 standard, а не списком TIM.

---

## 2. Канонический набор файлов пакета (унификация)

Определён по документации PHost 4.1 (отчёт `C_phost_semantics.md`), FAQ&DOC (отчёт `B_docs_installation.md`) и фактическому поведению VPA 3.67.6 (отчёт `D_client_vpa.md`).

| Роль | Файл | Обязательность | Эталон | Примечания |
|---|---|:-:|---|---|
| Ядро | `HULLSPEC.DAT` | обязательно | 6300 B | 105 корпусов × 60 B |
| Ядро | `ENGSPEC.DAT` | обязательно | 598 B | 9 двигателей |
| Ядро | `BEAMSPEC.DAT` | обязательно | 360 B | 10 лучей |
| Ядро | `TORPSPEC.DAT` | обязательно | 470 B | 10 торпед/труб |
| Ядро | `TRUEHULL.DAT` | обязательно | 440 B | 11 игроков × 20 слотов × 2 B; **940 B обрезать до 440** |
| Клиент/имена | `RACE.NM` | обязательно для VPA | 682 B | имена рас |
| Клиент/имена | `PLANET.NM` | обязательно для VPA | 10000 B | имена планет |
| Клиент/имена | `STORM.NM` | опционально | 1000 B | имена штормов |
| PHost | `SHIPLIST.TXT` | предпочтительно | — | секции `% PHOST` и `% HULLFUNC`; при наличии `hullfunc.txt` не читается |
| PHost | `HULLFUNC.TXT` | иначе | — | только текст; **имя для VPA строго `HULLFUNC.TXT` (верхний регистр)** |
| PHost | `hullfunc.dat` | генерируемый | — | пишет PHost (`-l`); PHost его не читает, VPA 3.67.6 игнорирует |
| PHost | `PCONFIG.SRC` | для игры | — | только в каталоге игры; шаблон проекта `assets/phost/pconfig.src` (PHost 4.1C) |
| Опционально | `XYPLAN.DAT` | опционально | 3000 B | карта |
| Опционально | `MAP.INI`, `MISSION.INI` | клиент VPA | — | есть только в `plist32`/`pl32_*.zip` |
| Опционально | таблицы/доки | — | — | `.TXT`, `.HTML`, `.PDF`, `.XLS` |

**Правила унификации:**
- основные `.DAT` и `.NM` — имена традиционно в верхнем регистре;
- `HULLFUNC.TXT` для клиента — обязательно верхний регистр (Linux-порт VPA ищет имя буквально, `D_client_vpa.md` §2.3);
- `SHIPLIST.TXT` и `PCONFIG.SRC` в клиентский каталог не копировать (VPA их не читает; `shiplist.txt` нужен только хосту);
- `HULLFUNC.DAT` не считать заменой `HULLFUNC.TXT`;
- `TRUEHULL.DAT` всегда нормализовать до 440 байт.

---

## 3. Дедупликация: 42 пакета → 25 уникальных наборов

Сигнатура набора — SHA-256 от строк `ИМЯ:sha256` пяти файлов в алфавитном порядке. Полные SHA-256 каждого файла лежат в `library-manifest.draft.json` (`host_files`), здесь для читаемости — первые 16 hex-символов.

| # | set SHA-256 (первые 16) | Копий | Источники (дубли) | TRUEHULL | id / категория |
|---|---|---:|---|---:|---|
| G01 | `b9c48c8bab999a74` | 2 | `PLIST24`<br>`PLIST/v2/plist24.zip::.` | 440 | `plist-24` / B |
| G02 | `f4331b00d2132307` | 2 | `PLIST22`<br>`PLIST/v2/PLIST22.ZIP::.` | 440 | `plist-22` / A |
| G03 | `5c3e785c566eff6e` | 2 | `PLIST22/LITE`<br>`PLIST/v2/PLIST22.ZIP::Lite` | 440 | `plist-22-lite` / A |
| G04 | `0d4061cbaec30765` | 2 | `ALTLIST2`<br>`ALIST/ALTLIST2.ZIP::.` | 440 | `altlist2` / A |
| G05 | `39867a2af6db93c2` | 2 | `C-LIST2`<br>`ALIST/C-LIST2.ZIP::.` | 440 | `clist2` / A |
| G06 | `d722cdac1ddea127` | 2 | `FLEET2`<br>`ALIST/FLT2_DAT.ZIP::.` | **940** | `fleet2` / B |
| G07 | `643f07d73c0ebb0e` | 2 | `ALTLIST6`<br>`ALIST/ALTLIST6.ZIP::.` | **940** | `altlist6` / B |
| G08 | `dd3c1453ce0e7694` | 2 | `ALTLIST3`<br>`ALIST/ALTLIST3.ZIP::.` | 440 | `altlist3` / A |
| G09 | `3bb5943eac91d178` | 2 | `PLIST`<br>`PLIST/v2/PLIST.ZIP::.` | 440 | `plist-1` / C |
| G10 | `cbd7e2b6c2e90adb` | 3 | `PLIST/LIGHT~`<br>`PLIST/LIGHT`<br>`PLIST/v2/PLIST.ZIP::LIGHT` | 440 | `plist-1-lite` / C |
| G11 | `1899a695b6fc3506` | 2 | `ALTLIST5`<br>`ALIST/ALTLIST5.ZIP::.` | 440 | `altlist5` / A |
| G12 | `8f1bb556d50d0232` | 2 | `ALTLIST4`<br>`ALIST/ALTLIST4.ZIP::.` | 440 | `altlist4` / A |
| G13 | `284787f03e414794` | 1 | `plist32` | 440 | `plist-32-work` / A |
| G14 | `720b45a1568c5fcc` | 2 | `PLIST212`<br>`PLIST/v2/PLIST212.ZIP::.` | 440 | `plist-212` / A |
| G15 | `49244bc5385a5029` | 1 | `GLIST` | 440 | `glist` / C |
| G16 | `6202153131c64dbf` | 1 | `ALIST/PSYBORG.ZIP::.` | 440 | `psyborg` / A |
| G17 | `3e8ad8f4227de218` | 1 | `ALIST/RYO_TREK.ZIP::.` | 440 | `ryo-trek` / A |
| G18 | `63d3f2f91c22ff65` | 2 | `PLIST/v3/pl31_hvy.zip::.`<br>`PLIST/v3/plist31.zip::plist3.1 heavy version` | 440 | `plist-31-heavy` / A |
| G19 | `383820a71f9a08c3` | 2 | `PLIST/v3/pl31_lit.zip::.`<br>`PLIST/v3/plist31.zip::plist 3.1 lite version` | 440 | `plist-31-lite` / A |
| G20 | `e1f50da9aef52303` | 2 | `PLIST/v3/pl31_std.zip::.`<br>`PLIST/v3/plist31.zip::plist3.1` | 440 | `plist-31-std` / A |
| G21 | `75cfc84e3e5663b9` | 1 | `PLIST/v3/pl32_hvy.zip::plist3.2 heavy version` | 440 | `plist-32-heavy` / A |
| G22 | `820ad31990b935e4` | 1 | `PLIST/v3/pl32_lit.zip::plist3.2 lite version` | 440 | `plist-32-lite` / A |
| G23 | `5815113a63324e3d` | 1 | `PLIST/v3/pl32_std.zip::plist3.2` | 440 | `plist-32-std` / A |
| G24 | `b850d7498fe46241` | 1 | `T-LIST/TLIST11.ZIP::.` | 440 | `tlist-11` / A |
| G25 | `06e3c9829207190a` | 1 | `T-LIST/TList.zip::.` | **940** | `tlist-original` / B |

**Дубли с доказательствами (побайтные повторы):**
- `ALIST/ALTLIST2..6.ZIP`, `ALIST/C-LIST2.ZIP`, `ALIST/FLT2_DAT.ZIP` ≡ одноимённые каталоги `ALTLIST2..6`, `C-LIST2`, `FLEET2` — все пять хешей каждого набора совпадают (G04, G08, G12, G11, G07, G05, G06).
- `PLIST/v2/PLIST.ZIP` ≡ `PLIST` (G09), его `LIGHT/` ≡ `PLIST/LIGHT` ≡ `PLIST/LIGHT~` (G10, три копии).
- `PLIST/v2/PLIST212.ZIP` ≡ `PLIST212` (G14), `PLIST/v2/PLIST22.ZIP` ≡ `PLIST22` (G02) и его `Lite/` ≡ `PLIST22/LITE` (G03), `PLIST/v2/plist24.zip` ≡ `PLIST24` (G01).
- `PLIST/v3/pl31_std/lit/hvy.zip` ≡ соответствующие папки внутри `PLIST/v3/plist31.zip` (G18–G20).
- `SHIPLIST/STANDARD.TXT` ≡ `T-LIST/STANDARD.TXT` (`sha256 7c579dacd595211b…`); `PLIST/PLIST.DOC` ≡ `PLIST22/PLIST.TXT` (`sha256 e0148e8b3261feb3…`). Это дубли документов, а не `.DAT`.

### 3.1 Общие `.DAT` между разными наборами (родственные связи версий)

Приведены только файлы, встречающиеся в более чем одном уникальном наборе (внутригрупповые дубли опущены).

| Файл | SHA-256 (16) | Уникальные наборы |
|---|---|---|
| BEAMSPEC.DAT | `4d81b7973da08856` | `plist-32-work`, `plist-32-std`, `plist-31-std` |
| BEAMSPEC.DAT | `6f30a8f2306129a0` | `plist-212`, `plist-22` |
| BEAMSPEC.DAT | `c98164b99807cddd` | `tlist-original`, `ryo-trek`, `tlist-11` |
| BEAMSPEC.DAT | `e379f16d87a1e1fb` | `plist-31-lite`, `plist-32-lite` |
| TORPSPEC.DAT | `41e16eac00272fd3` | `plist-32-work`, `plist-32-std`, `plist-31-std` |
| TORPSPEC.DAT | `5d85c88cde4706fc` | `plist-212`, `plist-22` |
| TORPSPEC.DAT | `c6b0ec0690bec439` | `plist-31-lite`, `plist-32-lite` |
| TORPSPEC.DAT | `febdd4cb825aa6d1` | `plist-31-heavy`, `plist-32-heavy` |
| TRUEHULL.DAT | `31a4875bc8f54e0b` | `plist-32-work`, `plist-31-lite`, `plist-32-std`, `plist-31-heavy`, `plist-32-heavy`, `plist-32-lite`, `plist-31-std` |
| TRUEHULL.DAT | `984ac7bb9a099b0e` | `plist-22-lite`, `plist-22` |
| TRUEHULL.DAT | `b85facbdff51243f` | `plist-1`, `plist-1-lite` |

Выводы: вся линейка PLIST 3.x использует **один и тот же `TRUEHULL.DAT`** (`31a4875b…`); PLIST 2.2 и 2.12 делят `BEAMSPEC`+`TORPSPEC`; PLIST 1.x и его Lite тоже делят `TRUEHULL`; а `BEAMSPEC.DAT` стандартного списка TIM `c98164b9…` встречается у TIM-оригинала, TList 1.1 и Ryo Trek.

---

## 4. Полнота по каждому уникальному набору

`HULLFUNC` — число найденных источников (`txt` — текстовый `HULLFUNC.TXT`, `dat` — бинарный PHost `hullfunc.dat`, `HTML` — HTML-обёртка вместо текста). `SHIPLIST`/`PCONFIG`/`RACE.NM`/`PLANET.NM` — наличие в пакете. «Доки» — число файлов с расширениями документации. «Проблемы» — TRUEHULL 940, пустые файлы, HTML.

| id | HULLFUNC | SHIPLIST | PCONFIG | RACE.NM | PLANET.NM | Доки | Проблемы |
|---|---|:-:|:-:|:-:|:-:|---|---|
| `altlist2` | — | — | — | ✓ | ✓ | 12 | — |
| `altlist3` | — | — | — | ✓ | ✓ | 10 | — |
| `altlist4` | — | — | — | ✓ | ✓ | 12 | — |
| `altlist5` | — | — | — | ✓ | ✓ | 2 | — |
| `altlist6` | — | — | — | — | — | 2 | TRUEHULL 940 |
| `clist2` | — | — | — | — | — | 12 | — |
| `fleet2` | — | — | — | — | — | 2 | TRUEHULL 940 |
| `glist` | — | — | ✓ | ✓ | — | 0 | — |
| `psyborg` | — | — | — | — | — | 1 | — |
| `ryo-trek` | — | — | — | — | — | 1 | — |
| `plist-1` | — | — | ✓ | ✓ | ✓ | 14 | — |
| `plist-1-lite` | — | — | — | ✓ | ✓ | 8 | — |
| `plist-212` | txt×2 | — | ✓ | — | — | 12 | пустых 2 |
| `plist-22` | txt×2, dat×2 | — | ✓ | — | — | 26 | — |
| `plist-22-lite` | txt×2 | — | ✓ | — | — | 21 | — |
| `plist-24` | txt×1, dat×1, HTML×1 | — | ✓ | — | — | 2 | — |
| `plist-31-heavy` | dat×2 | ✓ | — | — | — | 2 | — |
| `plist-31-lite` | dat×2 | ✓ | — | — | — | 2 | — |
| `plist-31-std` | dat×2 | ✓ | — | — | — | 2 | — |
| `plist-32-heavy` | dat×1 | ✓ | — | — | — | 1 | — |
| `plist-32-lite` | dat×1 | ✓ | — | — | — | 1 | — |
| `plist-32-std` | dat×1 | ✓ | — | — | — | 1 | — |
| `plist-32-work` | — | ✓ | ✓ | ✓ | ✓ | 1 | — |
| `tlist-original` | — | — | — | — | — | 0 | TRUEHULL 940 |
| `tlist-11` | txt×1 | — | — | — | — | 6 | HTML 2 |

Замечания к таблице:
- «пустых 2» у `plist-212`: один и тот же `PATH.DAT` = 0 байт посчитан дважды — в каталоге `PLIST212` и в его ZIP-копии. Это вспомогательный файл, безвредный; в манифесте отражено предупреждением.
- «HTML 2» у `tlist-11` — это осмысленные HTML-таблицы `hulls_ori-11.html`/`hulls_101-11.html`, а не подмена текстового файла.
- `plist-24` в каталоге `HULLFUNC.TXT` = HTML, но `plist24.zip` содержит настоящий `hullfunc.txt` (210 B) и `hullfunc.dat` (396 B).
- `plist-32-work` не имеет отдельного `HULLFUNC.TXT`/`hullfunc.dat` в каталоге, но `%HULLFUNC` есть в `SHIPLIST.TXT`.
- `plist-31-*`/`plist-32-*`: `pconfig.src` лежит не в каталоге версии, а в `settings/` соответствующего ZIP.

---

## 5. Восстановление недостающего (главный вопрос)

### 5.1 `TRUEHULL.DAT` 940 → 440

Три случая: `ALTLIST6`, `FLEET2`, `T-LIST/TList.zip` (в `T-LIST/TList.zip` и в распакованном `ALTLIST6`/`FLEET2`; в `ALIST`-ZIP то же самое).

Проверка структуры (первые 440 байт = 220 WORD):

| Пакет | max WORD | слов > 105 | хвост 500 B | sha256(first 440) |
|---|---:|---:|---|---|
| `ALTLIST6` | 105 | 0 | 500 нулевых байт | `e0e88961c5fdfef3…` |
| `FLEET2` | 105 | 0 | мусор сектора диска (`AUTOEXECBAT`, `CONFIG SYS`, даты) | `29aeed4cd40906b9…` |
| `T-LIST/TList.zip` | 105 | 0 | мусор сектора диска | `63cf7f5c83008db3…` |

**Операция:** `head -c 440 TRUEHULL.DAT > TRUEHULL.DAT.new` — детерминированно и безопасно. Для `TList.zip` есть прямое доказательство: `sha256(first 440)` в точности равен `TRUEHULL.DAT` из `T-LIST/TLIST11.ZIP` (`63cf7f5c83008db3…`). HOST и PHost читают только первые 440 байт; хвост отсекается при импорте.

### 5.2 `HULLFUNC` / спецфункции корпусов

Приоритет источников (от лучшего к худшему):

1. **текстовый `HULLFUNC.TXT`** — `PLIST22`, `PLIST22/LITE`, `PLIST212`, `T-LIST/TLIST11.ZIP`;
2. **секция `%HULLFUNC` в `SHIPLIST.TXT`** — `plist32`, `PLIST/v3/pl31_*.zip`, `pl32_*.zip`, `plist31.zip`;
3. **бинарный `hullfunc.dat`** (PHost) — `PLIST22`, `plist24.zip`, `PLIST/v3/*`;
4. **HTML `<pre>`** — только `PLIST24/HULLFUNC.TXT`;
5. **родственная версия с тем же DAT-набором** — `PLIST24` (каталог) ← `PLIST/v2/plist24.zip`.

**Формат `hullfunc.dat` (проверен на всех 6 бинарниках коллекции):**

```
0x00  DWORD magic = 0xB1297F35            (LE: 35 7F 29 B1)
0x04  WORD  версия PHost (minor, major)
0x08  char[32] имя игры (PLIST версии)
0x28  служебные поля/указатели (16 B)
0x36  WORD  число записей корпусов
      повтор: WORD hull, WORD nfunc,
              nfunc × { WORD function, WORD player-bitfield }
      [необязательные секции: level-restricted и ship-specific]
      DWORD trailer = 0x1F0C219A, WORD checksum
```

`player-bitfield`: бит `N−1` = раса `N`. Совпадение с текстом проверено: в `PLIST22/HULLFUNC.DAT` hull 15 → function 6, bitfield `0x400` (раса 10), hull 85 → 10 / `0x200` (раса 9), hull 102 → 13 / `0x800` (раса 11) — ровно `RacesAllowed = - +10 / +9 / +11` из `PLIST22/HULLFUNC.TXT`. В `plist24.zip/hullfunc.dat`: hull 93 → 6 / `0xFFFF` (все), 48 → 16 / `0x0008` (раса 3), 80 → 10 / `0x200`, 102 → 13 / `0x800` — ровно текст PLIST 2.4.

Особенности:
- В `plist31`/`plist32` корпусная секция использует 105 записей и **виртуальные function id ≥ 133** (level-restricted устройства); их определения лежат в отдельной секции (`pl32_std`: корпусная секция кончается на 3608, trailer на 3996). Поэтому из одного `hullfunc.dat` нельзя без потерь восстановить исходный текст с `Level = …`; для PLIST 3.x авторитетен `shiplist.txt`.
- `PLIST24` из HTML: содержимое `<pre>` после снятия тегов и `html.unescape` совпадает с настоящим `hullfunc.txt` из ZIP с точностью до CRLF/LF. Операция детерминированная.

**Что из `.DAT` принципиально не выводится.** Пять основных `.DAT` содержат только характеристики корпусов, двигателей, оружия и распределение корпусов по игрокам. Назначения спецфункций (`Cloak`, `Hyperdrive`, `Alchemy`, `Ramscoop`, …), их привязка к расам/игрокам и уровням опыта — **дизайнерское решение**, оно не закодировано в `.DAT`. Если в пакете нет ни `hullfunc.txt`, ни `%HULLFUNC`, ни `hullfunc.dat`, восстановить их невозможно; остаётся только встроенный набор PHost по умолчанию. Это относится к `PLIST` (оригинал), `PLIST/LIGHT` и `GLIST`, а для классических HOST-списков является нормой (HOST жёстко зашивал способности в `HOST.EXE`/`PLANETS.EXE`).

### 5.3 `PCONFIG.SRC`

| Пакет | Что есть | Совместимость / что делать |
|---|---|---|
| `plist32` | `PCONFIG.SRC` — «PHost 4 Configuration File -- Simple Version», `% PHOST`×2 | готова для PHost 4.x |
| `PLIST/v3/pl32_*` и `pl31_*` | `settings/pconfig.src` — с `% PHOST`, основа PHost 4.1C | готова (совпадает по духу с шаблоном проекта) |
| `PLIST22`, `PLIST22/LITE` | `PCONFIG.SRC` для PHost 3.x | формат совместим, параметры требуют ревизии под PHost 4 |
| `PLIST212` | `PCONFIG.SRC` для PHost 3.x | то же |
| `PLIST` | `PCONFIG.SRC` эпохи PHost 1.6 | требует полной замены на шаблон PHost 4 |
| `PLIST24` | `PCONFIG.SRC` — фактически shiplist-конфиг PList 2.3/2.4 с секцией `% PHOST` (11 параметров) | все 11 ключей есть в `assets/phost/pconfig.src` (PHost 4.1C) → совместима; игровой `pconfig.src` собирается как шаблон + эта секция `% PHOST` |
| `GLIST` | `PCONFIG.SRC` PHost 4 «Alternative Combat/Alternative Shiplist GLIST 1.0» | готова |

Итог: `PCONFIG.SRC` восстановим/совместим для всех PHost-пакетов; для `PLIST` его нужно пересобрать из шаблона проекта, для `PLIST24` — достроить шаблоном.

### 5.4 `RACE.NM` / `PLANET.NM`

Есть в: `ALTLIST2/3/4/5`, `PLIST`, `PLIST/LIGHT(/~)`, `plist32`, `GLIST` (только `RACE.NM`). У остальных отсутствуют.
Стандартная замена: `assets/specs/RACE.NM` (682 B) и `assets/specs/PLANET.NM` (10000 B), плюс `STORM.NM` (1000 B) и `XYPLAN.DAT` (3000 B). Это влияет только на отображаемые имена; риск — если список задумывал собственные имена (как `ALTLIST3` с вариантами `RACE1..3`/`PLANET1..3`). Для пакетов без собственных `.NM` подстановка стандартных — разумная норма.

### 5.5 `SHIPLIST.TXT`

- `plist32/SHIPLIST.TXT` уже есть (`%hullfunc` + комментарии по каждому кораблю; VPA 3.67.6 не читает, но хост PHost читает).
- Для `PLIST24`: `PCONFIG.SRC` из каталога сам имеет формат shiplist-конфига (см. 5.3) → использовать как `shiplist.txt`.
- Для остальных PHost-пакетов: `SHIPLIST.TXT` собирается как `% HULLFUNC` (из `hullfunc.txt`/`hullfunc.dat`/`<pre>`) + `% PHOST` (из их `pconfig.src` или шаблона проекта).
- Для HOST-списков `SHIPLIST.TXT` не нужен.

### 5.6 Документация и таблицы

Восстанавливается из ZIP-вариантов и смежных каталогов:
- `FLEET2.TXT`/`FLEET2.DOC`/`FLEET2.WRI` — из `ALIST/FLT2_TXT.ZIP`, `FLT2_DOC.ZIP`, `FLT2_WRI.ZIP`;
- таблицы PLIST — `HULLDAT.TXT`, `BEAMDAT.TXT`, `ENGDAT.TXT`, `TORPDAT.TXT`, `TRUEDAT.TXT`, HTML/PDF/XLS в `PLIST/v3`;
- русский PLIST 2.2 — `PLIST/PLISTRUS.ZIP` (CP866);
- PLIST 3.x «Main differences PLIST…» и `hullfunc and shiplist info.txt` — в `settings/` архивов v3.

---

## 6. Классификация

**Критерии (для целевого использования «VPA-клиент + PHost 4, где пакет PHost-ориентирован»):**
- **A (ok)** — пятёрка `.DAT` валидна и полна, `hullfunc`/`pconfig` присутствуют и валидны (или по природе пакета не требуются, как у HOST-списков).
- **B (repaired)** — что-то отсутствует/повреждено, но восстанавливается детерминированно (обрезка TRUEHULL, извлечение hullfunc из ZIP/HTML, подстановка стандартных `.NM`).
- **C (approx)** — восстановить можно только приближением: специальные функции неизвестны и берутся по умолчанию, либо конфиг несовместим без переписывания.
- **D (broken)** — набор `.DAT` несогласован/нечитаем.

| id | Кат. | Обоснование |
|---|:-:|---|
| `altlist2` | A | полный HOST-набор + `RACE/PLANET.NM` + `XYPLAN` + `HCONFIG` + доки |
| `altlist3` | A | полный HOST-набор + `.NM`-варианты + подробный `ALTLIST3.DOC` |
| `altlist4` | A | полный HOST-набор + `.NM` + `XYPLAN` + `HCONFIG` + подробный README |
| `altlist5` | A | полный HOST-набор + `.NM` + `XYPLAN` |
| `altlist6` | B | `TRUEHULL` 940 → 440 (хвост нулевой); нет `.NM` → стандартные |
| `clist2` | A | полный HOST-набор + таблицы + `CLIST2.DOC`; нет `.NM` → стандартные |
| `fleet2` | B | `TRUEHULL` 940 → 440 (мусорный хвост); доки в `FLT2_*`; нет `.NM` |
| `glist` | C | `hullfunc` отсутствует и не выводим из DAT → только умолчания PHost; нет `PLANET.NM`/доков |
| `psyborg` | A | полная пятёрка `.DAT`; документация только Word `OUTPUT.DOC`; нет `.NM` |
| `ryo-trek` | A | полная пятёрка `.DAT` + `Treklist Documentation.txt`; нет `.NM` |
| `plist-1` | C | `hullfunc` отсутствует и не выводим; `PCONFIG.SRC` от PHost 1.6 |
| `plist-1-lite` | C | то же, без `PCONFIG.SRC` |
| `plist-212` | A | `HULLFUNC.TXT` + `PCONFIG.SRC` + таблицы; нет `.NM` → стандартные |
| `plist-22` | A | `HULLFUNC.TXT` + `HULLFUNC.DAT` + `PCONFIG.SRC` + куча документации |
| `plist-22-lite` | A | `HULLFUNC.TXT` + `PCONFIG.SRC` + таблицы |
| `plist-24` | B | HTML → настоящий `hullfunc.txt` из ZIP; `% PHOST` совместим с шаблоном; нет `.NM` |
| `plist-31-heavy` | A | `.DAT` + `hullfunc.dat` + `shiplist.txt` + `settings/pconfig.src` |
| `plist-31-lite` | A | то же |
| `plist-31-std` | A | то же |
| `plist-32-heavy` | A | `.DAT` + `hullfunc.dat` + `shiplist.txt` + `settings/pconfig.src` |
| `plist-32-lite` | A | то же |
| `plist-32-std` | A | то же; совпадает с `assets/specs` проекта |
| `plist-32-work` | A | всё есть (`SHIPLIST.TXT`, `PCONFIG.SRC`, `.NM`, `XYPLAN`, VPA-файлы); предупреждение о ручной правке `HULLSPEC`/`ENGSPEC` |
| `tlist-original` | B | `TRUEHULL` 940 → 440; hullfunc = умолчания, что для TIM-стандарта корректно |
| `tlist-11` | A | `.DAT` + `Hullfunc.txt` + таблицы; `STANDARD.TXT` в `T-LIST/` |

**D = 0:** все наборы ядра валидны и читаемы.

---

## 7. `standard` / `lite` / `heavy`: это разные `.DAT` или дубли?

| Продукт | Набор | Отличия от соседей | Общие файлы |
|---|---|---|---|
| PLIST 2.2 std | G02 | `HULLSPEC`, `ENGSPEC`, `TRUEHULL` свои | с Lite: `TRUEHULL` `984ac7bb…`; с 2.12: `BEAMSPEC` `6f30a8f2…`, `TORPSPEC` `5d85c88c…` |
| PLIST 2.2 Lite | G03 | другой `HULLSPEC/ENGSPEC/BEAM/TORP` | см. выше |
| PLIST 3.1 std | G20 | `HULLSPEC bf17699d…`, `ENGSPEC 9419180c…` | `TRUEHULL 31a4875b…`; `BEAMSPEC/TORPSPEC` c pl32 std |
| PLIST 3.1 Lite | G19 | свои `HULLSPEC/ENGSPEC` | `BEAMSPEC/TORPSPEC` c pl32 Lite |
| PLIST 3.1 Heavy | G18 | свои `HULLSPEC/ENGSPEC` | `TORPSPEC` c pl32 Heavy |
| PLIST 3.2 std | G23 | `HULLSPEC d8fec456…`, `ENGSPEC f3097f1f…` | `TRUEHULL`; `BEAMSPEC/TORPSPEC` c pl31 std |
| PLIST 3.2 Lite | G22 | свои `HULLSPEC/ENGSPEC` | `BEAMSPEC/TORPSPEC` c pl31 Lite |
| PLIST 3.2 Heavy | G21 | свои `HULLSPEC/ENGSPEC` | `TORPSPEC` c pl31 Heavy |
| plist32 (рабочий) | G13 | вручную изменены `HULLSPEC/ENGSPEC` | `BEAMSPEC/TORPSPEC/TRUEHULL` c pl32 std |

Вывод: **все варианты различаются хотя бы `HULLSPEC`/`ENGSPEC`, поэтому это отдельные записи; параметризовать одним набором нельзя.** При этом:
- `TRUEHULL.DAT` у всех PLIST 3.x одинаков;
- `hullfunc.dat` у PLIST 3.2 std/lite/heavy одинаков (`sha256 90e15ef1715da5ed…`) — функции не зависят от варианта, различаются только характеристики корпусов;
- `plist32` — не отдельный релиз, а рабочая копия PLIST 3.2 std с ручной правкой двух `.DAT`.

---

## 8. Итоговая статистика и рекомендации

| Категория | Кол-во | Доля | Что значит |
|---|---:|---:|---|
| A (ok) | 18 | 72 % | использовать как есть |
| B (repaired) | 4 | 16 % | точные операции: TRUEHULL → 440; HTML → hullfunc; `.NM` из стандарта |
| C (approx) | 3 | 12 % | только умолчания PHost (hullfunc неизвестен) |
| D (broken) | 0 | 0 % | неисправимых нет |
| **Итого** | **25** | 100 % | |

**Шансы восстановления полного набора:** 88 % наборов (A+B) восстанавливаются без приближений; 12 % (C) остаются рабочими только на умолчаниях спецфункций. Ядро `.DAT` восстановимо на 100 % (единственная правка — обрезка трёх `TRUEHULL`).

**Рекомендованный состав библиотеки (по убыванию приоритета):**
1. `plist-32-std/lite/heavy` + `plist-32-work` — современный эталон PHost 4; для каждого есть `.DAT`, `hullfunc.dat`, `shiplist.txt`, `settings/pconfig.src`, таблицы.
2. `plist-22` и `plist-22-lite` — лучшая полнота документации и готовый текстовый `hullfunc.txt` для PHost 3-эпохи.
3. `plist-212` и `plist-24` (после ремонта HTML → текст) — историческая линейка.
4. `plist-1` и `plist-1-lite` — только как история; `hullfunc` не восстановить.
5. `glist` — только если нужен PHost-4-конфиг; `hullfunc` нет.
6. Классические HOST-наборы (`altlist2..6`, `clist2`, `fleet2`, `psyborg`, `ryo-trek`) и `tlist-original`/`tlist-11` — как источник `.DAT` и тесты совместимости клиента.

**Что отдавать клиенту VPA:** пятёрку `.DAT` (TRUEHULL 440), `RACE.NM`, `PLANET.NM`, при наличии `HULLFUNC.TXT` (строго верхний регистр), `PCONFIG.SRC`, `MISSION.INI`. `SHIPLIST.TXT` и `hullfunc.dat` клиенту не нужны.

---

## 9. Самопроверка

- **Покрытие:** все 42 физических пакета (16 каталогов с `.DAT` + 26 групп внутри ZIP) распределены по 25 уникальным наборам; сумма копий 42 сходится.
- **Каждый уникальный набор** имеет: источник(и), сигнатуру SHA-256, размеры файлов, полноту (`HULLFUNC`/`SHIPLIST`/`PCONFIG`/`.NM`/доки/проблемы) и категорию A/B/C/D.
- **Дубли перечислены с хешами:** 16 групп содержат повторные копии; внутригрупповые и межгрупповые совпадения `.DAT` приведены в §3–3.1.
- **Проверенные утверждения:** 940-байтные TRUEHULL валидны в первых 440 байтах; первый 440-байтный фрагмент TList.zip равен TRUEHULL TList 1.1; все бинарные hullfunc имеют magic `0xB1297F35` и trailer `0x1F0C219A`; декодированные назначения совпадают с текстовыми `HULLFUNC.TXT`; HTML `<pre>` PLIST24 совпадает с `hullfunc.txt` из ZIP; `% PHOST` PLIST24 совместима с шаблоном проекта.
- **Ограничения:** категория C для `PLIST`/`LIGHT`/`GLIST` — принципиальная (назначения спецфункций не выводятся из `.DAT`); для пакетов без `.NM` использован стандарт `assets/specs`, что влияет только на имена.
- **Целостность:** `/home/max/DOS_F/!SHIPLST` не изменялся; запись велась только в `/tmp/opencode/shiplst_work` и в два артефакта этой папки.
