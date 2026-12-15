# PCONFIG.SRC: параметры ship-list'ов, версии PHost и дефолтные значения

> **Кратко.** Собрано 174 файла `pconfig*.src` (15 в проекте, 159 в DOS_F) — это 63 уникальных набора по md5 и 321 уникальный параметр PHOST. Все 321 встречаются в документации PHost. Текущий PHost 4.1h документирует 335 параметров, из них 15 помечены как устаревшие, то есть реально работают 320. Расширенные параметры можно использовать с любым ship-list'ом, включая старые PLIST: ограничение задаёт версия PHost, а не PLIST. Полный конфиг `bots/config-profiles/full-max.pconfig.src` (320 активных параметров) проверен на копии G1: PHost завершился успешно, без предупреждений о дефолтах. `MaxPlanetaryIncome` в G1 не задан, поэтому действует встроенный дефолт PHost 5000 (это прямо написано в `games/G1/host.log`); 8000 в `assets/phost/pconfig.src` — это выбор PLIST 3.2, а не дефолт.

## 1. Данные, охват и инструменты

### 1.1 Что собрано

| Источник | Файлов | Уникальных md5 |
|---|---|---|
| Проект (`shiplists/`, `games/`, `clients/`, `assets/phost/`, `backups/`) | 15 | 9 |
| DOS_F (прямые файлы + архивы) | 159 | 62 |
| **Всего** | **174** | **63** |

- В `shiplists/` ровно 25 каталогов ship-list'ов, но `PCONFIG.SRC` лежит только в 7 из них: `glist`, `plist-1`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `plist-32-work`. У `plist-31-*` и `plist-32-*` конфиги нашлись в архивах DOS_F и сохранены как профили.
- У `tlist-*`, `altlist*` и других каталогов нет `PCONFIG.SRC`, а их `shiplist.json` не содержит pconfig-параметров; их конфигурация целиком определяется дефолтами PHost.
- Из DOS_F распакованы все 202 записи `pconfig*.src` из индекса `specs/dosf-index/dosf-index.tsv`: 199 разархивировались штатно, 5 — через `7z` (старый метод сжатия в трёх копиях `PHOST.ZIP` и несовпадение регистра имени в двух копиях `MAXBULD.RAR`). Дубликаты схлопнуты по md5.
- Документация PHost извлечена во `/tmp/opencode/pconfig-study/docs`: `CONFIG.DOC` 2.13, `config.htm` 3.2/3.4/3.4e/3.4h, `config.html` 4.0a/4.0b/4.0d/4.0e/4.1h.
- `/home/max/DOS_F` только читался; всё распаковывалось во `/tmp/opencode`.

### 1.2 Утилита

`bots/tools/compare_pconfig.py` (только стандартная библиотека) понимает формат PHost: секции `% PHOST` / `% PCONTROL`, массивы через запятую, полные и inline-комментарии `#`, регистронезависимые имена.

```bash
python3 bots/tools/compare_pconfig.py inventory <dir>            # файл -> md5/размер/GameName/число ключей
python3 bots/tools/compare_pconfig.py matrix <dir> --format tsv  # ключ x файл
python3 bots/tools/compare_pconfig.py values MaxPlanetaryIncome <dir>
python3 bots/tools/compare_pconfig.py diff <dir>                 # параметры с разными значениями
python3 bots/tools/compare_pconfig.py docs config-4.1h.html      # параметры из документации
python3 bots/tools/compare_pconfig.py coverage config-4.1h.html --configs <dir>
python3 bots/tools/compare_pconfig.py json <dir>                 # полный дамп
```

Утилита проверена на всех 174 файлах: `inventory`, `matrix`, `diff`, `values`, `json` отрабатывают без ошибок; неразобранных строк (`unparsed`) нет ни в одном файле, дубликатов ключей внутри секции нет.

## 2. Набор параметров для каждой версии ship-list'а (вопрос 1)

Профили сохранены в `bots/config-profiles/` с шапкой (версия, источник, md5, дата) и описаны в `manifest.json`. Тело профиля — исходный файл без изменений.

| profile | ship-list | GameName | PHOST opts | PCONTROL | md5 | source |
|---|---|---|---|---|---|---|
| `glist-1.01` | GLIST 1.01 | GLIST1.01 | 282 | 55 | `8598dc4b` | `shiplists/glist/PCONFIG.SRC` |
| `glist-1.01-all` | GLIST 1.01 (glist-all) | GLIST1.01 | 282 | 55 | `f622e300` | `/home/max/DOS_F/ARCHIV/BASES/glist-all.rar::PCONFIG.SRC` |
| `glist-1.01-9` | GLIST 1.01 (glist_9) | GLIST1.01 | 282 | 55 | `f67afb4a` | `/home/max/DOS_F/ARCHIV/BASES/glist_9.rar::glist_9/PCONFIG.SRC` |
| `glist-3.1` | GLIST 3.1 | GLIST 3.1 | 303 | 56 | `3329f7d8` | `/home/max/DOS_F/GM.UTL/SCENARIO/4multiscore.rar::4multiscore/GameData/PCONFIG.SRC` |
| `plist-1` | PLIST (old, no GameName) | - | 140 | 0 | `611be0d7` | `shiplists/plist-1/PCONFIG.SRC` |
| `plist-2.12` | PLIST 2.12 Alternative Combat | PLIST 2.12 Alternative Combat Game | 220 | 50 | `f9c3a2ee` | `shiplists/plist-212/PCONFIG.SRC` |
| `plist-2.2` | PLIST 2.2 Alternative Combat | PLIST 2.2 Alternative Combat Game | 220 | 50 | `c9bcdc1b` | `shiplists/plist-22/PCONFIG.SRC` |
| `plist-2.2-lite` | PLIST 2.2 Alternative Combat (Lite) | PLIST 2.2 Alternative Combat Game | 220 | 50 | `f885095a` | `shiplists/plist-22-lite/PCONFIG.SRC` |
| `plist-2.2-lstar` | PLIST 2.2 Alternative Combat (lstar-4) | PLIST 2.2 Alternative Combat Game | 220 | 50 | `2cac5ba4` | `/home/max/DOS_F/ARCHIV/BASES/lstar-4.rar::lstar-4/PCONFIG.SRC` |
| `plist-2.4-min` | PLIST 2.3/2.4 minimal fragment | - | 83 | 0 | `26d6998c` | `shiplists/plist-24/PCONFIG.SRC` |
| `plist-2.4` | PLIST 2.4 (BANDE) | PLIST2.4 | 281 | 55 | `e89fbde7` | `/home/max/DOS_F/CLIENTS/VPA/vpa_sup/BANDE.zip::pconfig.src` |
| `plist-3.0` | PLIST 3.0 | PLIST 3.0 | 291 | 56 | `c0914427` | `/home/max/DOS_F/CLIENTS/PDV/pdv455fp.rar::VP/PHOST4/PCONFIG.SRC` |
| `plist-3.1` | PLIST 3.1 | PLIST 3.1 | 303 | 56 | `41bd1fd4` | `/home/max/DOS_F/!SHIPLST/PLIST/v3/plist31.zip::settings/pconfig.src` |
| `plist-3.2` | PLIST 3.2 | PLIST 3.2 | 306 | 56 | `f2221797` | `/home/max/DOS_F/!SHIPLST/PLIST/v3/pl32_std.zip::settings/pconfig.src` |
| `pleiades-9` | Pleiades 9 | Pleiades 9 | 211 | 0 | `e9eb78ed` | `shiplists/plist-32-work/PCONFIG.SRC` |

Соответствие каталогов `shiplists/` профилям:

| Каталоги `shiplists/` | Профиль |
|---|---|
| `glist` | `glist-1.01` |
| `plist-1` | `plist-1` |
| `plist-212` | `plist-2.12` |
| `plist-22` | `plist-2.2` |
| `plist-22-lite` | `plist-2.2-lite` |
| `plist-24` | `plist-2.4-min` |
| `plist-32-work` | `pleiades-9` |
| `plist-31-heavy`, `plist-31-lite`, `plist-31-std` | `plist-3.1` (конфиг из DOS_F) |
| `plist-32-heavy`, `plist-32-lite`, `plist-32-std` | `plist-3.2` (конфиг из DOS_F) |
| `altlist2`…`altlist6`, `clist2`, `fleet2`, `plist-1-lite`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original` | нет `PCONFIG.SRC` → дефолты PHost |

Наблюдения:

- **PLIST 1/2.x** (140–220 ключей) обычно задают боевые параметры одним скаляром на все расы. Это стирает расовые бонусы, заложенные в PHost.
- **PLIST 2.4 minimal** (`plist-2.4-min`, 83 ключа) — это и есть текущий конфиг G1. Он задаёт только базовые боевые, экономические и tow-параметры; остальные 99 параметров PHost берёт по умолчанию.
- **PLIST 3.x** (291–306 ключей) возвращают полные расовые массивы (11 значений) и добавляют PAL/PBP, опыт, EMod-параметры. `PLIST 3.2` — самый полный ship-list: 306 ключей PHOST и 56 стадий PCONTROL.
- **GLIST 1.01** имеет три разных варианта с одинаковым GameName (разные md5), а **GLIST 3.1** заметно отличается по балансу (например, `TorpHitBonus` 10/15 вместо 13/20, `CrewKillScaling` весь 30).
- **Pleiades 9** (211 ключей) — отдельная ветка, несмотря на каталог `plist-32-work`.
- Шаблоны дистрибутива PHost (`PCONFIG.SRC`…`PCONFIG5.SRC` в `phost34h.zip`) — это не версии ship-list'а, а стили игры: `PHOST Game`, `PHOST Alternative Combat Game`, `PLIST Alternative Combat Game`, `HOST-Compatible Game`, `PHOST Game (PBPs)`.

## 3. Какие ключи поддерживает какая версия PHost (вопрос 3, часть 1)

Число параметров, извлечённых из `config.html`/`config.htm`/`CONFIG.DOC` каждой версии:

| PHost docs | options | new | removed/renamed |
|---|---|---|---|
| PHost 2.13 (`config-2.13.doc`) | 148 | 148 | 0 |
| PHost 3.2 (`config-3.2.htm`) | 221 | 76 | 3 |
| PHost 3.4 (`config-3.4.htm`) | 238 | 17 | 0 |
| PHost 3.4e (`config-3.4e.htm`) | 246 | 8 | 0 |
| PHost 3.4h (`config-3.4h.htm`) | 247 | 1 | 0 |
| PHost 4.0a (`config-4.0a.html`) | 295 | 50 | 2 |
| PHost 4.0b (`config-4.0b.html`) | 296 | 1 | 0 |
| PHost 4.0d (`config-4.0d.html`) | 296 | 0 | 0 |
| PHost 4.0e (`config-4.0e.html`) | 299 | 3 | 0 |
| **PHost 4.1h (`config-4.1h.html`)** | **335** | **37** | **1** |

- Крупные скачки: 3.2 (+76), 4.0a (+50, опыт/EMod-система), 4.1h (+37: `EPTrainingScale`, `EPAcademyScale`, `EPCombatBoost*`, `StarbaseCost`, `MaximumFightersOnBase`, `UseBaseTorpsInCombat`, `UnitsPerWebRate` и др.).
- Подсчёт для 2.13 сделан по plain-text `CONFIG.DOC`, для 3.x/4.x — по HTML-якорям; единичные экзотические записи теоретически могут не попасть в счёт, но на выводах это не сказывается.
- «Removed» означает, что имя исчезло из документации; часть из них переименована (`BuildFighters` → `AllowBuildFighters`), часть устарела (`CPEnableJettison`, `AllowAdvancedCloaking`).
- В 4.1h 15 параметров вынесены в секцию **Unimplemented / Obsolete settings**: `DeleteOldMessages`, `RaceTaxRate`, `ColonialFighterSweepRate`, `ColonialFighterSweepRange`, `RobotsBuildFighters`, `RebelsBuildFighters`, `ColoniesBuildFighters`, `AllowDeluxeSuperSpy`, `CPEnableMessage`, `CPEnableBigTargets`, `CPEnableRumor`, `CPNumMinefields`, `AllowMeteorMessages`, `AllowNewNatives`, `AllowVPAFeatures`. То есть 335 документированы, 320 реально работают.
- Документация не всегда успевает за бинарником: например, `EPTrainingScale` используется в минимальном PLIST 2.4-конфиге (том самом, что стоит в G1), но впервые описан только в 4.1h. Поэтому «версия по докам» — приближение; окончательный ответ даёт запуск PHost.

## 4. Можно ли использовать расширенные параметры в старых PLIST (вопрос 2)

**Да.** PLIST — это ship-list (корабли, hull-функции и рекомендованный набор параметров), а не хостер. Поддержку ключей определяет версия PHost, которая читает `pconfig.src`. Старый PLIST-конфиг можно дополнить любыми ключами, которые понимает текущий PHost.

Проверено на копии G1 в `/tmp/opencode` (PHost 4.1h, запуск `./phost -k -Q . .`):

| Опыт | Результат |
|---|---|
| `shiplists/plist-1/PCONFIG.SRC` + `MaxPlanetaryIncome = 8000` + `WrmScanRange = 200` | завершение с кодом 0; для этих двух ключей нет ни «not recognized», ни «default value used» |
| G1 + `MaxPlanetaryIncome = 8000`, `WrmTravelWarpSpeed = 7`, `BorgAssimilationRate = 50` | код 0; все три приняты, дефолты для них не применяются |
| G1 + `TotallyUnknownOption = 1` | код 0; `WARNING: pconfig.src: Parameter 'TotallyUnknownOption' is not recognized` — ключ игнорируется |
| G1 + активные «устаревшие» ключи 4.1h | код 0; 7 приняты молча, 8 дали «not recognized» |

Практические следствия:

- Неизвестный ключ не фатален: PHost пишет предупреждение и продолжает.
- Старый PLIST может содержать ключи, которых 4.1h уже не знает. В `plist-1` это `ColonialFighterSweepRange`, `ColonialFighterSweepRate`, `RobotsBuildFighters`, `RebelsBuildFighters`, `ColoniesBuildFighters`, `CPEnableMessage`, `AllowNewNatives` (в G1 и других старых конфигах встречается то же подмножество; `AllowVPAFeatures` тоже отвергается, если присутствует).
- `RaceTaxRate` в 4.1h принимается молча, но помечен как устаревший: налоги задаются через `ColonistTaxRate`/`NativeTaxRate`.
- Ограничение «нельзя» относится только к самому старому PHost: если хост запущен старым бинарником, он не поймёт новые ключи. С современным PHost старый PLIST совместим.

## 5. Эмпирическая проверка ключей (вопрос 3, часть 2)

Все опыты — на копиях `games/G1` в `/tmp/opencode/pconfig-study/test`, запуск `./phost -k -Q . .` (та же команда, что в `host.log`: `-k -Q . .`).

| Опыт | Что добавлено | Код | host.log |
|---|---|---|---|
| `base` | ничего (текущий G1) | 0 | 99 строк `default value used`, ошибок нет |
| `ext` | `MaxPlanetaryIncome = 8000`, `WrmTravelWarpSpeed = 7`, `BorgAssimilationRate = 50` | 0 | для этих ключей дефолтных предупреждений нет |
| `old` | `RaceTaxRate`, `ColonialFighterSweepRange`, `ColonialFighterSweepRate` | 0 | `RaceTaxRate` принят молча; два `ColonialFighterSweep*` — «not recognized» |
| `bogus` | `TotallyUnknownOption = 1` | 0 | «not recognized» |
| `obsolete` | все 15 «устаревших» ключей 4.1h раскомментированы в full-max | 0 | 7 приняты молча, 8 «not recognized» |
| `plist1` | `plist-1` + `MaxPlanetaryIncome = 8000`, `WrmScanRange = 200` | 0 | современные ключи приняты; 7 ключей самого plist-1 «not recognized» |
| `fullmax` | `bots/config-profiles/full-max.pconfig.src` | 0 | **0** строк `default value used`, ошибок нет |

Какие именно 7 устаревших ключей 4.1h принимаются молча: `DeleteOldMessages`, `RaceTaxRate`, `AllowDeluxeSuperSpy`, `CPEnableBigTargets`, `CPEnableRumor`, `CPNumMinefields`, `AllowMeteorMessages`. Отвергаются с предупреждением: `ColonialFighterSweepRate`, `ColonialFighterSweepRange`, `RobotsBuildFighters`, `RebelsBuildFighters`, `ColoniesBuildFighters`, `CPEnableMessage`, `AllowNewNatives`, `AllowVPAFeatures`.

## 6. Максимальный полный конфиг (вопрос 3, итог)

`bots/config-profiles/full-max.pconfig.src` (md5 `5facf189a47a7090baaba82c4370b0e0`, 14 КБ):

- все **335** параметров, документированных для PHost 4.1h, с документированными дефолтными значениями;
- **320** активных параметров;
- **15** устаревших параметров оставлены закомментированными в конце секции `% PHOST` с пояснением;
- секция `% PCONTROL` — 61 стадия;
- `AllowIncompatibleConfiguration = Yes` принудительно, иначе клиентски-несовместимые опции (`StarbaseCost`, `MaximumFightersOnBase`, …) не примутся;
- проверен запуском на копии G1: PHost завершился с кодом 0, ни одного `default value used`, ни одной ошибки.

Оговорка: full-max задаёт явно в том числе ship-list-специфичные боевые параметры. Для реального старта вселенной с конкретным ship-list'ом лучше брать соответствующий профиль из `bots/config-profiles/`, а full-max использовать как эталон «все опции под контролем» и для проверки совместимости. Документация PHost сама рекомендует явно прописывать все значения, чтобы игроки видели конфигурацию.

## 7. Чем отличаются значения между версиями ship-list'ов (вопрос 4)

Из 321 общего параметра **238** имеют хотя бы два разных значения среди 174 файлов. Полные группы значений для 29 показательных параметров — в приложении B; ниже сжатая картина.

| Параметр | Старые PLIST 1/2.x | GLIST 1.01 | PLIST 3.x | Смысл изменения |
|---|---|---|---|---|
| `MaxPlanetaryIncome` | нет / 5000 / 9999 (2.12) | 6000 | 6000–8000 | лимит дохода планеты; 8000 только у PLIST 3.2 |
| `ProductionRate` | нет / 100 (скаляр или массив из 100) | скаляр 100 | `70,100,…` массив | 3.x возвращает штраф Federation (70) |
| `RaceMiningRate` | массив дефолта (кроме 2.4-min) | массив дефолта | массив дефолта | почти не меняется |
| `ShipCloneCostRate` | 32767 в 2.12/2.2-lite; 2000/1000 в 2.4-min | 500 у Privateers/Crystals | 1000 / 500 | 32767 = фактический запрет клонирования |
| `RecycleRate` | 75 | 80 | 80 | +5% возврата минералов |
| `MaxFightersLaunched` | 30 (45 в 2.12) | 30 | массив 30…32 | 2.12 сильно бафает истребители |
| `MineSweepRange` | 10 | 5 | массив 5…20 | траление мин |
| `WebMineSweepRange` | 5 | 0 | массив 3…15 | в GLIST 1.01 траление веб-мин отключено |
| `BeamHitFighterCharge` | 500/460 | у Evil Empire 330 | массив дефолта | GLIST ослабляет Evil Empire |
| `TorpHitBonus` | 13 | у Birds 20 | массив дефолта | GLIST усиливает Birds |
| `CrewKillScaling` | 30 | у Privateers 90 | массив дефолта | GLIST усиливает Privateers |
| `BuildQueue` | нет | PAL | PBP | PAL → PBP в новых списках |
| `PlanetsHaveTubes` | Yes (кроме 2.4-min) | Yes | No в 3.0/3.1, Yes в 3.2 | планеты с торпедами |
| `FighterSweepRange` | нет / 100 (2.x) | 80 | 80 | траление истребителей |
| `FreeFighters` | Evil Empire 10–15 | Evil Empire 15 | Evil Empire 15 | бесплатные истребители |
| `EPTrainingScale` | нет / массив (2.4-min) | 200 всем | массив по расам | опыт за тренировку |

Общая закономерность: старые PLIST'ы **выравнивают** расовые массивы одним скаляром (среднее), а PLIST 3.x **возвращают** расовую дифференциацию PHost. Отдельные варианты GLIST не следуют этой схеме и меняют баланс точечно.

## 8. MaxPlanetaryIncome: где 8000, где нет и что действует в G1 (вопрос 6)

| Конфиг | Значение | Примечание |
|---|---|---|
| Документация PHost 4.1h | `5000` (default) | `config.html`: Values 0..2*10^9, Default 5000 |
| Встроенный дефолт PHost 4.1h (G1) | `5000` | `games/G1/host.log`: `default value used: 'MaxPlanetaryIncome = 5000'` |
| `full-max` | `5000` | дефолт прописан явно |
| `glist-1.01`, `glist-1.01-all`, `glist-1.01-9`, `glist-3.1` | `6000` | |
| `plist-1` | отсутствует | действует 5000 |
| `plist-2.12` | `9999` | максимум среди профилей |
| `plist-2.2`, `plist-2.2-lite`, `plist-2.2-lstar` | `5000` | |
| `plist-2.4-min` | отсутствует | **это конфиг G1** |
| `plist-2.4` (BANDE) | `6000` | |
| `plist-3.0`, `plist-3.1` | `6000` | |
| `plist-3.2` | `8000` | **то же, что `assets/phost/pconfig.src`** |
| `pleiades-9` | `6000` | |

Для полноты: среди всех 174 файлов встречаются 3000 (шаблоны PHost 3.x Alternative Combat), 5000, 6000, 6500, 8000, 9999, 10000 и 25000; последние два — старые игровые конфиги, а не дефолты. Шаблоны PHost 3.x явно задают 5000 (`PHOST Game`) и 3000 (`Alternative Combat`).

Почему в G1 эффективно 5000:

1. `games/G1/pconfig.src` байт-в-байт совпадает с `shiplists/plist-24/PCONFIG.SRC` (PLIST 2.3/2.4 minimal, 83 ключа) и не содержит `MaxPlanetaryIncome`.
2. PHost при отсутствии ключа берёт встроенный дефолт. Он равен 5000, что подтверждают и `config.html`, и сам `host.log` G1.
3. `assets/phost/pconfig.src` = PLIST 3.2, где стоит 8000. Это значение действует только там, где этот файл реально скопирован в игру (G2, `clients/PL1_G2`), но не в G1.

В текущем дереве G1 и G2 различаются: G1 — минимальный PLIST 2.4-конфиг (83 ключа), G2 — PLIST 3.2 (306 ключей). Более ранний отчёт `pconfig-race-profiles` описывал оба как копии дефолта; для G1 текущее состояние уже другое.

Про «настройки Tlist»: в проекте `shiplists/tlist-original` и `shiplists/tlist-11` не содержат `PCONFIG.SRC`, а в их `shiplist.json` нет секции `% PHOST`. Значит, TList не может задавать `MaxPlanetaryIncome` в G1. Значение 5000 приходит из самого PHost, а не из TList и не из `assets/phost/pconfig.src`.

Если нужно 8000 в G1, достаточно добавить `MaxPlanetaryIncome = 8000` в `games/G1/pconfig.src` (проверено: ключ принимается, предупреждение о дефолте исчезает).

Побочное наблюдение по дефолтам: в G1 `host.log` сообщает о 99 дефолтах. При сравнении с документацией 4.1h большинство расхождений — только запись (`Yes`/`No` против `True`/`False`). Единственное числовое расхождение: `SBQBuildChangePenalty` — `host.log` печатает `2147483647`, документация `2*10^9`. Для практики авторитетнее `host.log` конкретного бинарника.

## 9. Выводы

1. **Набор параметров привязан к ship-list'у, а не к PHost.** В проекте 25 ship-list-каталогов, но `PCONFIG.SRC` есть только у 7; остальные либо не задают ничего (TList, altlist), либо их конфиг лежит в DOS_F (`plist-31-*`, `plist-32-*`). Все значимые версии собраны в `bots/config-profiles/`.
2. **Старые PLIST'ы совместимы с новыми параметрами.** Расширенные ключи (`MaxPlanetaryIncome`, `WrmScanRange`, `WrmTravelWarpSpeed`, `BorgAssimilationRate`, …) принимаются с `plist-1` и с конфигом G1 без ошибок. Ограничение накладывает только версия PHost.
3. **PHost 4.1h поддерживает 335 документированных имён, из них 320 реально работают.** 15 «устаревших»: 7 принимаются молча, 8 отвергаются с предупреждением. Неизвестные ключи не фатальны — PHost пишет `not recognized` и продолжает.
4. **`full-max.pconfig.src` собран и проверен.** 320 активных параметров, 61 стадия PCONTROL, запуск на копии G1 — код 0 и ни одного дефолтного предупреждения.
5. **Значения между версиями расходятся сильно:** 238 из 321 параметра. Главная ось — «старые PLIST'ы выравнивают расовые массивы скаляром → PLIST 3.x возвращает массивы».
6. **`MaxPlanetaryIncome`:** дефолт PHost 5000; 8000 в `assets/phost/pconfig.src` задан PLIST 3.2; G1 использует минимальный PLIST 2.4-конфиг без этого ключа, поэтому в G1 действует 5000. TList к этому значению отношения не имеет.

---

## Приложение A. Каталог уникальных наборов (63 md5)

`copies` — сколько файлов с этим md5 найдено среди 174; `PHOST opts` — число ключей в секциях `% PHOST` (включая несколько секций); `kind` — эвристика по расположению файла. Полный построчный каталог всех 174 файлов: `bots/config-profiles/catalog.tsv` (path, kind, md5, bytes, gamename, phost_options, pcontrol_stages).

| md5 | copies | PHOST opts | PCONTROL | GameName | kind | representative source |
|---|---|---|---|---|---|---|
| `41bd1fd4d273b68645b64858320b120f` | 1 | 303 | 56 | PLIST 3.1 | ship-list | `DOS_F:dosf-archive/plist31.zip-settings/pconfig.src` |
| `8598dc4b78a0dac6fb358314545c0784` | 3 | 282 | 55 | GLIST1.01 | ship-list | `shiplists/glist/PCONFIG.SRC` |
| `f622e3006c7525211c466e726b9e3fc5` | 3 | 282 | 55 | GLIST1.01 | ship-list | `DOS_F:dosf-archive/glist-all.rar-root/PCONFIG.SRC` |
| `f67afb4ac14f7d0db4aec25677e68bea` | 1 | 282 | 55 | GLIST1.01 | ship-list | `DOS_F:dosf-archive/glist_9.rar-glist_9/PCONFIG.SRC` |
| `c9bcdc1b8e89457ea209ef42cf0a583a` | 3 | 220 | 50 | PLIST 2.2 Alternative Combat Game | ship-list | `shiplists/plist-22/PCONFIG.SRC` |
| `f885095af4320b5ff9f56c17e480f892` | 3 | 220 | 50 | PLIST 2.2 Alternative Combat Game | ship-list | `shiplists/plist-22-lite/PCONFIG.SRC` |
| `f9c3a2ee7d2cf30861f0ab89e5fbd82d` | 3 | 220 | 50 | PLIST 2.12 Alternative Combat Game | ship-list | `shiplists/plist-212/PCONFIG.SRC` |
| `e9eb78ed7a3d1a58a2c85409801f9d8f` | 7 | 211 | 0 | Pleiades 9 | ship-list | `shiplists/plist-32-work/PCONFIG.SRC` |
| `611be0d7a15006c045f6bd73fc8fd5e1` | 3 | 140 | 0 | - | ship-list | `shiplists/plist-1/PCONFIG.SRC` |
| `b7812fb53239e21fa40253d956f23343` | 1 | 306 | 56 | PLIST 3.2 | distribution | `DOS_F:dosf/Ph41hw32/G1/PCONFIG.SRC` |
| `78dab29689c53f5a28c8191a30bda47e` | 1 | 240 | 52 | PLIST Alternative Combat Game | distribution | `DOS_F:dosf-archive/phost34e.zip-root/pconfig3.src` |
| `88a187b4ebd5154a10540569618b8380` | 1 | 240 | 52 | HOST-Compatible Game | distribution | `DOS_F:dosf-archive/phost34e.zip-root/pconfig4.src` |
| `d3f8665d973ed1f0f2e9034c3e4ecdf3` | 1 | 240 | 52 | PHOST Game | distribution | `DOS_F:dosf-archive/phost34e.zip-root/pconfig.src` |
| `db1c22a83d997e0b6aa9577564c084c4` | 1 | 240 | 52 | PHOST Alternative Combat Game | distribution | `DOS_F:dosf-archive/phost34e.zip-root/pconfig2.src` |
| `f1e8f6d94e02647635abd81d388832eb` | 1 | 240 | 52 | PHOST Game (PBPs) | distribution | `DOS_F:dosf-archive/phost34e.zip-root/pconfig5.src` |
| `a9f94e1ccfc7f2a4cfbb499b333cbd36` | 2 | 220 | 50 | HOST-Compatible Game | distribution | `DOS_F:dosf-archive/PHOST3.ZIP-root/PCONFIG4.SRC` |
| `bef73dd3223a3c52016cf1499d932b24` | 2 | 220 | 50 | PHOST Alternative Combat Game | distribution | `DOS_F:dosf-archive/PHOST3.ZIP-root/PCONFIG2.SRC` |
| `c2749ae3843cd267ae35180ef6579ced` | 2 | 220 | 50 | PHOST Game | distribution | `DOS_F:dosf-archive/PHOST3.ZIP-root/PCONFIG.SRC` |
| `ff005bdb333567845a6702f1d644f080` | 2 | 220 | 50 | PLIST Alternative Combat Game | distribution | `DOS_F:dosf-archive/PHOST3.ZIP-root/PCONFIG3.SRC` |
| `84a2669e3bd5fb81c67d06e665d1c875` | 1 | 182 | 0 | PHost tries to be HOST | distribution | `DOS_F:dosf/need2see/Ph41hw32/G1/PCONFIG.SRC` |
| `1f65dd909f1d9b776013a54f6554940c` | 1 | 181 | 0 | PHOST Game | distribution | `DOS_F:dosf-archive/PHOST213.ZIP-root/PCONFIG.SRC` |
| `3848361b3c1f0270cec0adb21ce4163e` | 3 | 181 | 0 | HOST-Compatible Game | distribution | `DOS_F:dosf/Phost/config/PCONFIG4.SRC` |
| `775a230ccede0abdd81e45ac97c5800a` | 7 | 181 | 0 | VPL, UMUTS GAME0 - FIRST WAR ! | distribution | `DOS_F:dosf/Phost/PCONFIG.SRC` |
| `9fba61b77d97e8f79528b282df5ca45e` | 1 | 181 | 0 | PLIST Alternative Combat Game | distribution | `DOS_F:dosf-archive/PHOST213.ZIP-root/PCONFIG3.SRC` |
| `a8f973f0db1a36aa69ce53581e151730` | 1 | 181 | 0 | Scramble scramble... | distribution | `DOS_F:dosf/Phost/config/PCONFIG.SRC` |
| `ec76c32ff874471f4836cadd2c1098a0` | 1 | 181 | 0 | PHOST Alternative Combat Game | distribution | `DOS_F:dosf-archive/PHOST213.ZIP-root/PCONFIG2.SRC` |
| `f222179725b5d83e14a233449a6b56bd` | 15 | 306 | 56 | PLIST 3.2 | game | `games/G2/pconfig.src` |
| `26d6998c99997cdfc7909f3d460c07f7` | 3 | 83 | 0 | - | game | `games/G1/pconfig.src` |
| `8490491dd984a770a67b9c74f4eaaca1` | 2 | 83 | 0 | - | client | `clients/PL1_G1/pconfig.src` |
| `3329f7d81349b35b44691cc0b4a381e9` | 1 | 303 | 56 | GLIST 3.1 | other | `DOS_F:dosf-archive/4multiscore.rar-4multiscore_GameData/PCONFIG.SRC` |
| `c0914427d36e3905de5842f699d0c1e8` | 1 | 291 | 56 | PLIST 3.0 | other | `DOS_F:dosf-archive/pdv455fp.rar-VP_PHOST4/PCONFIG.SRC` |
| `e89fbde72e5114bd09c4a4f63e14ead5` | 2 | 281 | 55 | PLIST2.4 | other | `DOS_F:dosf-archive/BANDE.zip-root/pconfig.src` |
| `104909dbd304a15034aa2308aa70e24a` | 5 | 240 | 53 | PHOST Alternative Combat Game | other | `DOS_F:dosf/Ph3/PCONFIG2.SRC` |
| `1f3ebcf83198a82fd1b715fceab9e848` | 5 | 240 | 53 | HOST-Compatible Game | other | `DOS_F:dosf/Ph3/PCONFIG4.SRC` |
| `40be04860ba344e0e9944e570c771158` | 5 | 240 | 53 | PHOST Game | other | `DOS_F:dosf/Ph3/PCONFIG.SRC` |
| `b1cf566c46984e086b7ed39e6ac0e3c2` | 5 | 240 | 53 | PHOST Game (PBPs) | other | `DOS_F:dosf/Ph3/PCONFIG5.SRC` |
| `f06c19daf4ae134a956d658ac31a2c13` | 5 | 240 | 53 | PLIST Alternative Combat Game | other | `DOS_F:dosf/Ph3/PCONFIG3.SRC` |
| `10d556b6a8aa376f44947291a3fcfb4e` | 1 | 220 | 50 | UKRAINE-2000 | other | `DOS_F:dosf-archive/ukr-6.rar-UKR-6/PCONFIG.SRC` |
| `1f2122ab5472563945b476ad0cd6ec8f` | 2 | 220 | 50 | FlagWar Test Game 1 | other | `DOS_F:dosf-archive/p3sim007.rar-sandbox/pconfig.src` |
| `2230e48e481188513817337e56d841a6` | 10 | 220 | 50 | — ©­ЁЄЁ Џе®бв  - 1 (k800) | other | `DOS_F:dosf-archive/K800_8.RAR-root/PCONFIG.SRC` |
| `2acf53291c1602a211cd2cd1b3a229f8` | 4 | 220 | 50 | 3D-World | other | `DOS_F:dosf-archive/3d-r7.rar-root/PCONFIG.SRC` |
| `2cac5ba436b7e2e35c8cb34684710aa2` | 1 | 220 | 50 | PLIST 2.2 Alternative Combat Game | other | `DOS_F:dosf-archive/lstar-4.rar-lstar-4/PCONFIG.SRC` |
| `78b62cb10be30506e885d780ef0f2df6` | 2 | 220 | 50 | 01NOV | other | `DOS_F:dosf-archive/01NOV3-3.RAR-root/PCONFIG.SRC` |
| `995aa7ed0f41ba4263097bd716923792` | 1 | 220 | 50 | 02NOV | other | `DOS_F:dosf-archive/02NCRYS.RAR-root/PCONFIG.SRC` |
| `b134deb964fada0ba8a3e2fdb0e8a07a` | 1 | 220 | 50 | K799 | other | `DOS_F:dosf-archive/K799-11.ZIP-K799-11/PCONFIG.SRC` |
| `2927721d17742592cdddffa279aacc78` | 1 | 219 | 50 | PHOST Game 3 (Flash Host) | other | `DOS_F:dosf-archive/G3P3FLSH.RAR-root/PCONFIG.SRC` |
| `35edd6d9a2be053e47e8ad0c796d06e5` | 1 | 219 | 50 | PHOST Game | other | `DOS_F:dosf-archive/GARZ.RAR-root/PCONFIG.SRC` |
| `4390789105a27c0a173bb097734917a8` | 1 | 219 | 50 | Wolfish-2 | other | `DOS_F:dosf-archive/W2PRIV.RAR-root/PCONFIG.SRC` |
| `5f84b40b7a925952c9e1ad5698a47b5f` | 1 | 219 | 50 | PHOST Game | other | `DOS_F:dosf-archive/MAXBULD.RAR-root/PCONFIG.SRC` |
| `ae6373a98bc7f3d8bdc8bdfde05deaa1` | 1 | 219 | 50 | PHOST Game | other | `DOS_F:dosf-archive/JOIN121.ZIP-root/PCONFIG.SRC` |
| `068426bf63109c5e4dabb446a27df22b` | 3 | 212 | 0 | North Star 1 | other | `DOS_F:dosf-archive/PLAYER_1.ZIP-root/pconfig.src` |
| `44175dd31362b0258d2e95df13f95771` | 2 | 211 | 0 | Pleiades 10 | other | `DOS_F:dosf/ARCHIV/PLANETS.wrk/PL10.PS/PCONFIG.SRC` |
| `51d576ba8b23111bf74f789c5561962f` | 5 | 211 | 0 | Pleiades 7 | other | `DOS_F:dosf-archive/GPL07P10.RAR-root/PCONFIG.SRC` |
| `dadff616ae88fb01aef79c96c6af2900` | 2 | 211 | 0 | Pleiades 11 | other | `DOS_F:dosf/ARCHIV/PLANETS.wrk/PL11.PS/PCONFIG.SRC` |
| `dfa3c3402d3e6c333f4585a7411cbabf` | 4 | 211 | 0 | Pleiades 6 | other | `DOS_F:dosf/ARCHIV/PLANETS.wrk/_HST_base.DAT/pconfig.src` |
| `257e7ee7e75adb1a0935053a0c3a439d` | 2 | 205 | 0 | Phoenix 5 | other | `DOS_F:dosf/ARCHIV/PLANETS.wrk/PH5.PS/PCONFIG.SRC` |
| `c27abe11e93eabc2156a2210629bd967` | 3 | 205 | 0 | Phoenix 4 | other | `DOS_F:dosf-archive/PL-FILES.ZIP-root/pconfig.src` |
| `a446ddf92c448e56d95198dde45dd0d7` | 2 | 196 | 0 | Titan 5 | other | `DOS_F:dosf/ARCHIV/PLANETS.wrk/TITAN5.PS/PCONFIG.SRC` |
| `322a51966b433511dbf5036983e7b022` | 5 | 182 | 0 | PHost tries to be HOST | other | `DOS_F:dosf/PHOST025/PCONFIG.SRC` |
| `18a5ab819966d70791f04beaa54d8c43` | 9 | 181 | 0 | HOST Game | other | `DOS_F:dosf-archive/pdv442.arj-HOSTTPL/PCONFIG.SRC` |
| `3039011e59496929b9ed5bc03e2dfd94` | 1 | 181 | 0 | VPL UMUTS GAME 1. | other | `DOS_F:dosf-archive/PH_DOCS1.RAR-root/PCONFIG.SRC` |
| `5dfe5c0e869f259244ac2735c4998bc6` | 1 | 181 | 0 | Crazy1-98 | other | `DOS_F:dosf-archive/CRAZY198.RAR-root/PCONFIG.SRC` |
| `b56a5580f1b65da499039e03562d6a3a` | 3 | 180 | 0 | PHOST Game | other | `DOS_F:dosf-archive/CSIM.ZIP-data32/PCONFIG.SRC` |

Примечания к каталогу:

- GameName в строке `2230e48e...` записан в CP866 и показан как есть; фактически это «Чайники Пхоста - 1 (k800)».
- В файлах без секции `% PHOST` (например, `plist-1`) колонка `PHOST opts` считает основную секцию.

---

## Приложение B. Группы значений для показательных параметров

Учитывались 15 профилей из `bots/config-profiles/`. `(absent)` означает, что ключа нет и действует дефолт PHost. Значения показаны как в исходных файлах.

**`MaxPlanetaryIncome`**

- `6000` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.4, plist-3.0, plist-3.1, pleiades-9
- `5000` — plist-2.2, plist-2.2-lite, plist-2.2-lstar
- `(absent)` — plist-1, plist-2.4-min
- `8000` — plist-3.2
- `9999` — plist-2.12

**`ProductionRate`**

- `100,100,100,100,100,100,100,100,100,100,100` — glist-3.1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, pleiades-9
- `100` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-2.4
- `70,100,100,100,100,100,100,100,100,100,100` — plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-1, plist-2.4-min

**`RaceMiningRate`**

- `70,200,100,100,100,100,100,100,100,100,100` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `(absent)` — plist-2.4-min

**`ColonistTaxRate`**

- `200,100,100,100,100,100,100,100,100,100,100` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `(absent)` — plist-1, plist-2.4-min

**`ShipCloneCostRate`**

- `300,300,200,200,1000,200,500,200,200,300,200` — plist-2.4, plist-3.0, plist-3.1, plist-3.2
- `200,200,200,200,32767,200,32767,200,200,200,200` — plist-2.12, plist-2.2-lite, plist-2.2-lstar
- `200,200,200,200,500,200,500,200,200,200,200` — glist-1.01, glist-1.01-all, glist-1.01-9
- `300,300,200,200,2000,200,1000,200,200,300,200` — plist-2.4-min, pleiades-9
- `(absent)` — plist-1
- `200,200,200,200,1000,200,500,200,200,200,200` — glist-3.1
- `300,300,200,200,1000,200,500,200,200,200,200` — plist-2.2

**`RecycleRate`**

- `80` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.4, plist-3.0, plist-3.1, plist-3.2
- `75` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, pleiades-9
- `(absent)` — plist-2.4-min

**`NumShips`**

- `500` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `(absent)` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min

**`NumMinefields`**

- `500` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.4, plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, pleiades-9

**`MaximumMinefieldRadius`**

- `200` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `150` — glist-3.1

**`MaximumMinefieldsPerPlayer`**

- `40,40,40,40,40,40,100,40,40,40,40` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.4, plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, pleiades-9

**`UnitsPerTorpRate`**

- `100,100,100,100,100,100,100,100,400,100,100` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4, plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-2.4-min, pleiades-9

**`MaxFightersLaunched`**

- `30` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `30,30,30,30,30,30,30,32,30,30,30` — plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `45` — plist-2.12

**`MineSweepRange`**

- `10` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar
- `5` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-2.4, pleiades-9
- `5,5,5,5,5,5,5,5,5,5,20` — plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-2.4-min
- `0,0,0,0,0,0,0,0,0,0,20` — glist-3.1

**`WebMineSweepRange`**

- `5` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4
- `0` — glist-1.01, glist-1.01-all, glist-1.01-9
- `3,3,3,3,3,3,3,3,3,3,15` — plist-3.0, plist-3.1, plist-3.2
- `(absent)` — plist-2.4-min
- `0,0,0,0,0,0,0,0,0,0,5` — glist-3.1
- `3` — pleiades-9

**`FighterSweepRange`**

- `0,0,0,0,0,0,0,0,0,0,80` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-2.4-min, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `0,0,0,0,0,0,0,0,0,0,100` — plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar
- `(absent)` — plist-1
- `0,0,0,0,0,0,0,0,0,0,84` — glist-3.1

**`BeamHitShipCharge`**

- `600` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `600,600,600,600,600,570,600,600,630,580,550` — plist-3.0, plist-3.1, plist-3.2, pleiades-9

**`BeamHitFighterCharge`**

- `460` — plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `460,460,460,460,460,440,460,460,450,500,430` — plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `460,460,460,460,460,460,460,330,460,460,460` — glist-1.01, glist-1.01-all, glist-1.01-9
- `500` — plist-1, plist-2.12
- `460,460,460,460,460,460,460,360,460,460,460` — glist-3.1

**`BeamHitOdds`**

- `70` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `70,70,70,70,70,70,70,70,66,71,70` — plist-3.1, plist-3.2, pleiades-9
- `60` — glist-3.1
- `70,70,70,70,70,70,70,70,65,71,70` — plist-3.0

**`TorpHitOdds`**

- `50` — glist-1.01, glist-1.01-all, glist-1.01-9, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `50,50,52,52,47,52,61,51,42,49,44` — plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `50,50,60,50,50,50,50,50,50,50,50` — glist-3.1

**`TorpHitBonus`**

- `13` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `13,13,20,13,13,13,13,13,13,13,13` — glist-1.01, glist-1.01-all, glist-1.01-9
- `13,13,14,13,10,13,13,13,7,12,11` — plist-3.2, pleiades-9
- `13,13,14,13,10,13,13,13,7,12,12` — plist-3.0, plist-3.1
- `10,10,15,10,10,10,10,10,10,10,10` — glist-3.1

**`TubeRechargeRate`**

- `30` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `30,29,31,30,31,30,27,29,34,29,31` — plist-3.1, plist-3.2, pleiades-9
- `30,28,31,30,31,30,27,29,34,29,31` — plist-3.0

**`ShieldDamageScaling`**

- `40` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `40,40,48,40,36,40,40,40,60,36,40` — plist-3.0, plist-3.1, plist-3.2, pleiades-9

**`CrewKillScaling`**

- `30` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `30,20,30,30,30,39,15,30,30,30,30` — plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `30,30,30,30,90,30,30,30,30,30,30` — glist-1.01, glist-1.01-all, glist-1.01-9
- `30,30,30,30,30,30,30,30,30,30,30` — glist-3.1

**`ShipMovementSpeed`**

- `100` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4
- `100,100,100,100,110,90,100,100,90,100,100` — plist-3.0, plist-3.1, plist-3.2, pleiades-9

**`AllowAlternativeCombat`**

- `Yes` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `YES` — plist-1

**`PlanetsHaveTubes`**

- `Yes` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1, plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-3.2, pleiades-9
- `No` — plist-2.4-min, plist-2.4, plist-3.0, plist-3.1

**`EPTrainingScale`**

- `(absent)` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4
- `200` — glist-1.01, glist-1.01-all, glist-1.01-9
- `45,50,40,55,45,50,48,50,55,70,50` — plist-3.1, plist-3.2, pleiades-9
- `50,0,0,0,0,0,0,0,0,0,0` — glist-3.1
- `50,40,40,40,55,50,45,50,65,65,60` — plist-3.0
- `55,48,55,55,80,52,55,48,71,67,67` — plist-2.4-min

**`BuildQueue`**

- `(absent)` — plist-1, plist-2.12, plist-2.2, plist-2.2-lite, plist-2.2-lstar, plist-2.4-min
- `PBP` — glist-3.1, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `PAL` — glist-1.01, glist-1.01-all, glist-1.01-9

**`FreeFighters`**

- `0,0,1,1,1,1,1,15,0,0,0` — plist-2.4-min, plist-2.4, plist-3.0, plist-3.1, plist-3.2, pleiades-9
- `1,1,1,1,1,1,1,10,0,0,0` — plist-1, plist-2.12, plist-2.2-lite, plist-2.2-lstar
- `1,1,1,1,1,1,1,15,0,0,0` — glist-1.01, glist-1.01-all, glist-1.01-9, glist-3.1
- `0,0,0,0,0,0,0,15,0,0,0` — plist-2.2

---

## Приложение C. Воспроизводимость и артефакты проверки

- Утилита: `bots/tools/compare_pconfig.py` (Python 3, только стандартная библиотека).
- Профили и манифест: `bots/config-profiles/` (15 профилей ship-list'ов + `full-max.pconfig.src` + `manifest.json` + `catalog.tsv`).
- Полный каталог исходных файлов: 174 `pconfig*.src`, 63 уникальных md5.
- Тестовые копии G1: `/tmp/opencode/pconfig-study/test/{base,ext,old,bogus,obsolete,plist1,fullmax}`.
- Запуск PHost: `./phost -k -Q . .` из каталога игры (совпадает с параметрами в `games/G1/host.log`).
- Извлечённая документация: `/tmp/opencode/pconfig-study/docs/config-{2.13.doc,3.2.htm,3.4.htm,3.4e.htm,3.4h.htm,4.0a.html,4.0b.html,4.0d.html,4.0e.html,4.1h.html}`.
