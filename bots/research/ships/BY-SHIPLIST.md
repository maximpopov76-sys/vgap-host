# Сводка по ship-list'ам

Обработано 25 списков из `shiplists/`. Для каждого корпуса каталог лежит в `by-shiplist/<name>.jsonl`; функции описаны один раз в `HULL-FUNCTIONS.md`.

## Как читать

- `источник функций` - `HULLFUNC.TXT`, `%hullfunc` из `SHIPLIST.TXT` или `PHost defaults`.
- `спец. корпусов` - сколько корпусов получило хотя бы одну функцию (с учётом дефолтов).
- `Hull=*` - функции, развёрнутые на все корпуса (обычно IonShield для одной расы).
- `не строится` - корпуса, которых нет ни в одном слоте TRUEHULL.DAT.
- `дубли TRUEHULL` - один и тот же корпус в двух слотах одной расы (кроме пустых слотов 0).

## Таблица

| список | версия | статус | корпусов | источник функций | спец. корпусов | роли | примечания |
|---|---|---|---:|---|---:|---|---|
| `altlist2` | 2 | ok | 105 | PHost defaults | 35 | carrier:23, freighter:9, special:7, tanker:2, utility:4, warship:60 | HOST-only, no PHost pconfig/hullfunc by design; includes XYPLAN.DAT and HCONFIG.HST |
| `altlist3` | 3 | ok | 105 | PHost defaults | 35 | carrier:24, freighter:8, special:7, tanker:1, utility:9, warship:56 | HOST-only; RACE1-3/PLANET1-3 variants; RACE.NM=RACE3, PLANET.NM=PLANET3 |
| `altlist4` | 4 | ok | 105 | PHost defaults | 35 | carrier:23, freighter:7, special:7, tanker:3, utility:4, warship:61 | HOST-only; includes XYPLAN.DAT and HCONFIG.HST |
| `altlist5` | 1.0 | ok | 105 | PHost defaults | 35 | carrier:31, freighter:8, special:6, tanker:1, utility:2, warship:57 | не строится: 98; HOST-only; includes XYPLAN.DAT |
| `altlist6` | 1.2 | repaired | 105 | PHost defaults | 35 | carrier:32, freighter:8, special:6, tanker:1, utility:2, warship:56 | TRUEHULL.DAT 940 bytes in all copies; no RACE.NM/PLANET.NM (substitute standard assets/specs) |
| `clist2` | 2 | ok | 105 | PHost defaults | 35 | carrier:24, freighter:6, special:8, tanker:2, utility:8, warship:57 | дубли TRUEHULL: r3:h27x2; HOST-only; no RACE.NM/PLANET.NM (substitute standard assets/specs); full component tables in .TXT |
| `fleet2` | 2 | repaired | 105 | PHost defaults | 35 | carrier:28, freighter:6, special:6, sweeper:1, tanker:1, utility:4, warship:59 | TRUEHULL.DAT 940 bytes in all copies; no RACE.NM/PLANET.NM; full docs live in ALIST/FLT2_TXT.ZIP, FLT2_DOC.ZIP, FLT2_WRI.ZIP |
| `glist` | 1.0 | approx | 105 | PHost defaults | 35 | carrier:31, freighter:6, minelayer:1, special:7, tanker:2, utility:4, warship:54 | no hullfunc: special functions fall back to PHost defaults (approximation); no PLANET.NM/XYPLAN.DAT; no documentation beyond PCONFIG.SRC header |
| `plist-1` | 1.x | approx | 105 | PHost defaults | 35 | carrier:25, freighter:8, minelayer:1, special:7, tanker:1, utility:6, warship:57 | no hullfunc: custom abilities of PLIST 1.x not recoverable from DAT (design decision); PCONFIG.SRC is for PHost 1.6; PLISTRUS.ZIP = Russian translation (CP866) |
| `plist-1-lite` | 1.x Lite | approx | 105 | PHost defaults | 35 | carrier:25, freighter:8, minelayer:1, special:7, tanker:1, utility:6, warship:57 | no hullfunc (same as plist-1); no PCONFIG.SRC in LIGHT; LIGHT~ is an incomplete extraction: adds ENGINESL.TXT/HULLSL.TXT/TORPSL.TXT |
| `plist-212` | 2.12 | ok | 105 | HULLFUNC.TXT | 38 | carrier:25, freighter:9, minelayer:1, special:7, tanker:1, utility:5, warship:57 | no documentation; no RACE.NM/PLANET.NM; PATH.DAT is a 0-byte helper file (harmless); PCONFIG.SRC is PHost 3.x-era |
| `plist-22` | 2.2 | ok | 105 | HULLFUNC.TXT | 38 | carrier:25, freighter:9, minelayer:1, special:7, tanker:1, utility:5, warship:57 | no RACE.NM/PLANET.NM; PCONFIG.SRC targets PHost 3.x; revise for PHost 4.x |
| `plist-22-lite` | 2.2 Lite | ok | 105 | HULLFUNC.TXT | 38 | carrier:25, freighter:9, minelayer:1, special:7, tanker:1, utility:5, warship:57 | no RACE.NM/PLANET.NM; PCONFIG.SRC targets PHost 3.x |
| `plist-24` | 2.4 | repaired | 105 | HULLFUNC.TXT | 39 | carrier:25, freighter:10, minelayer:1, special:7, tanker:1, utility:5, warship:56 | HTML wrapper instead of HULLFUNC.TXT in the directory; PCONFI~1.FRA is an HTML fragment of a French pconfig, not a full config; no game pconfig.src in the package |
| `plist-31-heavy` | 3.1 Heavy | ok | 105 | HULLFUNC.TXT | 103 | carrier:27, freighter:9, minelayer:1, special:14, tanker:1, utility:9, warship:44 | Hull=*: 38; pconfig.src only in zip settings/ (PHost 4-oriented); no RACE.NM/PLANET.NM in the version dir itself |
| `plist-31-lite` | 3.1 Lite | ok | 105 | HULLFUNC.TXT | 103 | carrier:27, freighter:9, minelayer:1, special:14, tanker:1, utility:9, warship:44 | Hull=*: 38; pconfig.src only in zip settings/ |
| `plist-31-std` | 3.1 | ok | 105 | HULLFUNC.TXT | 103 | carrier:27, freighter:9, minelayer:1, special:14, tanker:1, utility:9, warship:44 | Hull=*: 38; pconfig.src only in zip settings/ |
| `plist-32-heavy` | 3.2 Heavy | ok | 105 | HULLFUNC.TXT | 105 | carrier:27, freighter:9, minelayer:1, special:15, tanker:1, utility:9, warship:43 | Hull=*: 38; pconfig.src only in zip settings/ |
| `plist-32-lite` | 3.2 Lite | ok | 105 | HULLFUNC.TXT | 105 | carrier:27, freighter:9, minelayer:1, special:15, tanker:1, utility:9, warship:43 | Hull=*: 38; pconfig.src only in zip settings/ |
| `plist-32-std` | 3.2 | ok | 105 | HULLFUNC.TXT | 105 | carrier:27, freighter:9, minelayer:1, special:15, tanker:1, utility:9, warship:43 | Hull=*: 38; this DAT set is identical to the project's assets/specs baseline |
| `plist-32-work` | 3.2 (edited) | ok | 105 | HULLFUNC.TXT | 105 | carrier:27, freighter:9, minelayer:1, special:15, tanker:1, utility:9, warship:43 | Hull=*: 38; HULLSPEC.DAT/ENGSPEC.DAT differ from every official PLIST archive (manual edits): provenance risk; BEAMSPEC/TORPSPEC/TRUEHULL equal pl32_std; has MAP.INI/MISSION.INI (VPA client files) |
| `psyborg` | (undated) | ok | 105 | PHost defaults | 35 | carrier:24, freighter:4, minelayer:2, special:7, sweeper:3, utility:4, warship:61 | не строится: 91; only documentation is OUTPUT.DOC (Word 6.0), no plain-text README; no RACE.NM/PLANET.NM |
| `ryo-trek` | (undated) | ok | 105 | PHost defaults | 35 | carrier:26, freighter:11, special:7, utility:6, warship:55 | не строится: 2,8,81,83,84,103; Treklist Documentation.txt mentions hconfig.hst, but it is not in the archive; no RACE.NM/PLANET.NM |
| `tlist-11` | 1.1 | ok | 105 | HULLFUNC.TXT | 38 | carrier:25, freighter:8, special:8, tanker:1, utility:6, warship:57 | no RACE.NM/PLANET.NM; STANDARD.TXT (shiplist config for the TIM list) is in T-LIST/ and SHIPLIST/ |
| `tlist-original` | original (1992-93) | repaired | 105 | PHost defaults | 35 | carrier:25, freighter:8, special:8, tanker:1, utility:6, warship:57 | TRUEHULL.DAT 940 bytes (tail = disk-sector garbage); no documentation in the archive |

## Заметные отличия

- **Без собственного конфига функций (только дефолты PHost):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `psyborg`, `ryo-trek`, `tlist-original`
- Во **всех** списках действуют дефолты PHost, поэтому Alchemy (105), Refinery (104), AdvancedRefinery (97), Chunneling (56), Hyperdrive (51/77/87), Ramscoop+Bioscan (96), клоаки и терраформеры (3/8/64) есть даже там, где HULLFUNC их не переопределяет.
- **не задан в конфиге: Alchemy (id 0):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: Refinery (id 1):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: AdvancedRefinery (id 2):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: Cloak (id 16):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: AdvancedCloak (id 15):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: chunnel-функции (12/26/27/28):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: Glory Device (18/19):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: Ramscoop (id 13):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `psyborg`, `ryo-trek`, `tlist-original`
- **не задан в конфиге: биосканеры (14/17):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **не задан в конфиге: терраформеры (3/4/5):** `altlist2`, `altlist3`, `altlist4`, `altlist5`, `altlist6`, `clist2`, `fleet2`, `glist`, `plist-1`, `plist-1-lite`, `plist-212`, `plist-22`, `plist-22-lite`, `plist-24`, `psyborg`, `ryo-trek`, `tlist-11`, `tlist-original`
- **Hull=*:** `plist-31-heavy`, `plist-31-lite`, `plist-31-std`, `plist-32-heavy`, `plist-32-lite`, `plist-32-std`, `plist-32-work`
- **Реальные дубли TRUEHULL:** `clist2`
- **Есть нестроящиеся корпуса:** `altlist5`, `psyborg`, `ryo-trek`

## Оговорки

- Функции в PHost привязаны к **номеру корпуса**. Дефолты `LoadDefaultHullfuncs` тоже заданы по номерам стандартного списка, поэтому в кастомном списке корпус с тем же номером наследует чужую функцию. Это главный источник «странных» спец-способностей.
- `HULLFUNC.TXT` - основной источник; если его нет, читается `%hullfunc` из `SHIPLIST.TXT`, иначе дефолты PHost. Сам PHost предпочитает `shiplist.txt`; в этих архивах привязки обоих файлов совпадают, отличается только информация об уровнях (`Level`).
- Роль `colony` выводится только по имени корпуса: в `.DAT` нет поля о колониальном модуле.
- Конкретные числа боевых и экономических эффектов могут зависеть от версии PHost и конфига игры; спорные места помечены в `HULL-FUNCTIONS.md` как «требует проверки».
