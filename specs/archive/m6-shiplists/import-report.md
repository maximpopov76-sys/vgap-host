# M6-shiplists: отчёт импорта библиотеки (T001) и стандарта THOST/Tim (T002)

**Дата:** 2026-12-10
**Исполнитель:** субагент T001+T002
**Скрипт:** `scripts/import_shiplists.py` (stdlib + subprocess, без новых зависимостей)
**Источник:** `/home/max/DOS_F/!SHIPLST` (только чтение; не изменялся)
**Манифест:** `specs/M6-shiplists/research/library-manifest.draft.json`
**Библиотека:** `shiplists/` (25 пакетов)

## 1. Что сделано

1. Написан `scripts/import_shiplists.py`:
   - CLI: `--source` (по умолчанию `/home/max/DOS_F/!SHIPLST`), `--target`
     (по умолчанию `shiplists_root` из `vgap_host.workspace`, если он есть,
     иначе `./shiplists`), `--manifest`, `--dry-run`, `--verify`, `--force`.
   - Источники манифеста разрешаются как обычные каталоги и как папки внутри
     ZIP (`path::member-dir`, `::.` — корень архива), с регистронезависимым
     поиском имён.
   - Дедупликация по `dat_set_sha256`: сигнатура пересчитывается из пятёрки
     `.DAT` каждого источника (`sha256` от отсортированных строк
     `ИМЯ:sha256`) и сверяется с манифестом; повторно проверяются и
     пофайловые хеши `host_files`.
   - Для каждой уникальной записи собирается `shiplists/<id>/`:
     - пять `.DAT` (имена в верхнем регистре), `TRUEHULL.DAT` всегда
       нормализуется до 440 байт;
     - `SHIPLIST.TXT`, если он есть в источнике;
     - `HULLFUNC.TXT` для клиента VPA по приоритету: `hullfunc.txt` (включая
       извлечение из HTML `<pre>`) → секция `%HULLFUNC` из `SHIPLIST.TXT` →
       бинарный `hullfunc.dat` (формат `0xB1297F35`); строки `Level = ...`
       удаляются;
     - `PCONFIG.SRC` из источника; если его нет, но в `SHIPLIST.TXT` есть
       `% PHOST` — шаблон `assets/phost/pconfig.src` плюс override-строки под
       комментарием `# --- ship list overrides ---`; иначе файл не создаётся;
     - `RACE.NM`/`PLANET.NM` только если они есть в источнике;
     - `shiplist.json` со схемой из ТЗ (format, id, name, version, author,
       era, description, source, dat_set_sha256, status, category,
       repair_notes, warnings, client_hullfunc, combat).
   - Исключаются `XYPLAN.DAT`, `HCONFIG.HST`, `PATH.DAT`, `HULLFUNC.DAT`
     (когда он не единственный источник hullfunc), документация.
   - `--dry-run` ничего не пишет; `--verify` создаёт временную вселенную в
     `/tmp/opencode/shiplist_verify/<id>` (`create_universe(seed=42,
     force=True)`), перезаписывает в ней пять `.DAT` и, если есть,
     `SHIPLIST.TXT`/`HULLFUNC.TXT`/`PCONFIG.SRC`, прогоняет один ход
     `PhostEngine` и фиксирует OK/fail + хвост `host.log`; при fail
     `status` в `shiplist.json` становится `broken` (пакет не удаляется).
2. Выполнен реальный импорт: `shiplists/` содержит 25 пакетов.
3. Выполнен `--verify` для всех 25 пакетов на финальном наборе
   `assets/specs` (TIM/TList): **25 OK, 0 fail**; ни один пакет не `broken`.
4. T002: пять файлов `assets/specs` заменены на `tlist-original`.

## 2. Таблица пакетов

«Источник» — строка манифеста относительно `!SHIPLST` (для ZIP-папок
`архив::папка`). «Операции» — что импортёр сделал дополнительно к
копированию пятёрки `.DAT`; `−ФАЙЛ` означает «есть в источнике, но
исключён».

| id | кат. | status | источник (относительно `!SHIPLST`) | операции | ход 1 |
|---|---|:-:|---|---|:-:|
| `altlist2` | A | ok | `ALTLIST2` | RACE.NM; PLANET.NM; −XYPLAN.DAT; −HCONFIG.HST | OK |
| `altlist3` | A | ok | `ALTLIST3` | RACE.NM; PLANET.NM | OK |
| `altlist4` | A | ok | `ALTLIST4` | RACE.NM; PLANET.NM; −XYPLAN.DAT; −HCONFIG.HST | OK |
| `altlist5` | A | ok | `ALTLIST5` | RACE.NM; PLANET.NM; −XYPLAN.DAT | OK |
| `altlist6` | B | repaired | `ALTLIST6` | TRUEHULL 940→440 | OK |
| `clist2` | A | ok | `C-LIST2` | — | OK |
| `fleet2` | B | repaired | `FLEET2` | TRUEHULL 940→440 | OK |
| `glist` | C | approx | `GLIST` | PCONFIG.SRC (GLIST); RACE.NM | OK |
| `psyborg` | A | ok | `ALIST/PSYBORG.ZIP::.` | — | OK |
| `ryo-trek` | A | ok | `ALIST/RYO_TREK.ZIP::.` | — | OK |
| `plist-1` | C | approx | `PLIST` | PCONFIG.SRC (PLIST); RACE.NM; PLANET.NM | OK |
| `plist-1-lite` | C | approx | `PLIST/LIGHT~` | RACE.NM; PLANET.NM | OK |
| `plist-212` | A | ok | `PLIST212` | HULLFUNC.TXT ← hullfunc.txt; PCONFIG.SRC (PLIST212); −PATH.DAT | OK |
| `plist-22` | A | ok | `PLIST22` | HULLFUNC.TXT ← hullfunc.txt; PCONFIG.SRC (PLIST22); −HULLFUNC.DAT | OK |
| `plist-22-lite` | A | ok | `PLIST22/LITE` | HULLFUNC.TXT ← hullfunc.txt; PCONFIG.SRC (PLIST22/LITE) | OK |
| `plist-24` | B | repaired | `PLIST24` | HULLFUNC.TXT ← hullfunc.txt (текст из `PLIST/v2/plist24.zip` вместо HTML); PCONFIG.SRC (PLIST24); −HULLFUNC.DAT | OK |
| `plist-31-heavy` | A | ok | `PLIST/v3/pl31_hvy.zip::.` | HULLFUNC −162 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-31-lite` | A | ok | `PLIST/v3/pl31_lit.zip::.` | HULLFUNC −162 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-31-std` | A | ok | `PLIST/v3/pl31_std.zip::.` | HULLFUNC −162 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-32-heavy` | A | ok | `PLIST/v3/pl32_hvy.zip::plist3.2 heavy version` | HULLFUNC −172 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-32-lite` | A | ok | `PLIST/v3/pl32_lit.zip::plist3.2 lite version` | HULLFUNC −172 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-32-std` | A | ok | `PLIST/v3/pl32_std.zip::plist3.2` | HULLFUNC −172 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; −HULLFUNC.DAT | OK |
| `plist-32-work` | A | ok | `plist32` | HULLFUNC −172 Level; HULLFUNC.TXT ← %HULLFUNC; SHIPLIST.TXT; PCONFIG.SRC (plist32); RACE.NM; PLANET.NM; −XYPLAN.DAT | OK |
| `tlist-original` | B | repaired | `T-LIST/TList.zip::.` | TRUEHULL 940→440 | OK |
| `tlist-11` | A | ok | `T-LIST/TLIST11.ZIP::.` | HULLFUNC.TXT ← hullfunc.txt | OK |

## 3. Итоговая статистика

| Показатель | Значение |
|---|---|
| Записей в манифесте / уникальных наборов / дублей | 25 / 25 / 0 |
| Пакетов в библиотеке | 25 |
| Категории A / B / C / D | 18 / 4 / 3 / 0 |
| status ok / repaired / approx / broken | 18 / 4 / 3 / 0 |
| Ход 1 (PHost): OK / fail | **25 / 0** |
| Пакетов с `SHIPLIST.TXT` | 7 |
| Пакетов с `HULLFUNC.TXT` (клиент VPA) | 12 |
| Пакетов с `PCONFIG.SRC` | 7 |
| Пакетов с `RACE.NM` / `PLANET.NM` | 8 / 7 |
| `TRUEHULL.DAT` обрезан 940→440 | 3 (`altlist6`, `fleet2`, `tlist-original`) |
| Пакетов из ZIP-папок / обычных каталогов | 10 / 15 |
| Суммарный размер файлов пакетов | 713 528 байт |
| Повторный `--dry-run` | 25 уникальных, 0 дублей, 25 «без изменений» |

Все пакеты содержат пять обязательных `.DAT`; `TRUEHULL.DAT` везде 440
байт; `RACE.NM`/`PLANET.NM` (где есть) ровно 682/10000 байт; ни в одном
пакете нет `XYPLAN.DAT`, `HCONFIG.HST`, `PATH.DAT`, `HULLFUNC.DAT`.

## 4. T002: стандарт THOST/Tim's HOST (`tlist-original`)

Источник: `/home/max/DOS_F/!SHIPLST/T-LIST/TList.zip`; `TRUEHULL.DAT`
обрезан до первых 440 байт. Остальные файлы `assets/specs` (`RACE.NM`,
`PLANET.NM`, `STORM.NM`, `XYPLAN.DAT`, `HCONFIG.HST`, `OLDFIG.HST`) не
тронуты.

| Файл | Размер | sha256 установленного | sha256 в манифесте (`tlist-original`) |
|---|---:|---|---|
| `HULLSPEC.DAT` | 6300 | `6c1232eff77b0b3e9bfc69106066dbddc5cc57bf29d7ea47240387b6d342b732` | `6c1232eff77b0b3e…` (совпадает) |
| `ENGSPEC.DAT` | 598 | `55f99efacd3cff7535637360e8cfde901850c0acfab67c92a5c6233e8a725e25` | `55f99efacd3cff75…` (совпадает) |
| `BEAMSPEC.DAT` | 360 | `c98164b99807cdddfbba99573faa6b1d5ed1ac99f7c49d741d7c51f4b0c0a1e3` | `c98164b99807cddd…` (совпадает) |
| `TORPSPEC.DAT` | 470 | `7862da21087a1adc454cec4bca6baab24f489c0a5c17157eaa988f22e27a97fb` | `7862da21087a1adc…` (совпадает) |
| `TRUEHULL.DAT` | 440 | `63cf7f5c83008db33755aea5833a9b6cba03bcced8923f58745428883535ba72` | см. ниже |

`TRUEHULL.DAT`: исходный 940-байтный файл имеет sha256
`5e3a9bdfe8b54b6cc73941220ea04fece97f15a89d9b2883e2abf5ce80f50aec` и
совпадает с записью `tlist-original` в манифесте. Установленный 440-байтный
файл имеет sha256 `63cf7f5c…`, что совпадает с `TRUEHULL.DAT` пакета
`tlist-11` в манифесте (исследование E §5.1: первые 440 байт валидны,
хвост — мусор сектора диска).

## 5. Проверки

- `PYTHONPATH=. .venv/bin/python scripts/import_shiplists.py --dry-run` →
  25 записей, 25 уникальных наборов, 0 дублей; повторный запуск после
  импорта: 25 «без изменений».
- `PYTHONPATH=. .venv/bin/python scripts/import_shiplists.py --force --verify`
  → создано/заменено 25, проверка хода 1: **OK 25, fail 0**.
- `PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q` →
  **253 теста, OK** (8.6 с), после замены `assets/specs` на TIM/TList.

## 6. Замечания и рекомендации

- Ни один пакет не помечен `broken`; причины отказа и рекомендации не
  требуются.
- Категория C (`glist`, `plist-1`, `plist-1-lite`): в источниках нет ни
  `hullfunc.txt`, ни секции `%HULLFUNC`, ни `hullfunc.dat` — спецфункции
  корпусов невыводимы из `.DAT`. Пакет работоспособен на умолчаниях PHost,
  но `HULLFUNC.TXT` клиенту не поставляется (VPA использует встроенные
  функции стандартного списка). Если понадобятся оригинальные способности,
  их придётся восстановить вручную по документации HOST-эпохи.
- `plist-31-*`/`plist-32-*`: `PCONFIG.SRC` не создан, потому что в
  источнике (папке версии внутри ZIP) его нет, а `SHIPLIST.TXT` содержит
  только `%HULLFUNC` (без `% PHOST`), т. е. по правилу ТЗ файл не
  собирается. Ход 1 проходит со стандартным `pconfig.src` из
  `assets/phost`. При желании PHost-4-настройки боя можно добавить позже из
  `settings/pconfig.src` того же ZIP (манифест помечает его как
  PHost-4-ориентированный).
- HOST-эпохи (`altlist*`, `clist2`, `fleet2`, `psyborg`, `ryo-trek`,
  `tlist-original`) не имеют PHost-конфига по своей природе; импорт включа-
  ет их `.DAT` (и `.NM`, где они есть), ход 1 проходит с умолчаниями.
- `plist-24`: HTML-обёртка `HULLFUNC.TXT` заменена настоящим текстом из
  `PLIST/v2/plist24.zip` (различие только в CRLF/LF); `PCONFIG.SRC` взят
  из каталога `PLIST24`.
