# План этапа M6-shiplists

**Этап:** `M6-shiplists`
**Дата:** 2026-12-10
**Спецификация:** `spec.md`

## 1. Technical Context

- Python 3.12 (`.venv`), FastAPI, Svelte 5 + Vite, unittest.
- PHost 4.1h Linux/x64: `assets/phost/phost`; VPA 3.67.6: `VPA/VPA`.
- Новый модуль ядра: `vgap_host/shiplists.py`.
- Настройка рабочего места: `vgap_host/workspace.py` (`shiplists_root`).
- Мастер: `vgap_host/master.py`; API: `web/backend/app.py`;
  UI: `web/frontend/src/lib/tabs/{Master,Settings,Host}Tab.svelte`.
- Клиентская синхронизация: `vgap_host/linking.py` (`SPEC_FILES`).
- Импорт библиотеки: `scripts/import_shiplists.py`.

## 2. Constitution Check

| Статья | Проверка |
|---|---|
| 1. PHost — движок хода | Не меняем игровую логику; только поставляем файлы ship-list'а, которые читает PHost. |
| 2. Проприетарные файлы | Библиотека — runtime-каталог `shiplists/` (в `.gitignore`), а не поставка; в репозитории только код, метаданные и документация. |
| 3. `games/` — runtime | Библиотека рядом, игры не трогаем вручную; тесты на временных каталогах. |
| 4. Один источник правды | `STATUS.md` и `specs/M6-shiplists/` обновляются вместе с кодом. |
| 5. Никаких догадок | Открытые вопросы закрыты ответами пользователя 2026-12-10. |
| 7. Простота | Новых инфраструктурных слоёв нет: JSON-библиотека + копирование файлов. |
| 8. Совместимость API | `/api/master` расширяется необязательным полем; существующие ответы сохраняются. |
| 9. Документация вместе с кодом | Задача T-DOC включает README/web/STATUS. |
| 10. Right-sizing | Full path: новый функционал, >3 файлов, есть неизвестность. |
| 11. Оркестрация | Код пишут субагенты; оркестратор пишет спеку/план/ТЗ и проверяет. |
| 12. Сначала DOS_F | Исследование выполнено по `!SHIPLST` и `FAQ&DOC` (отчёты A–E). |

Отступлений нет. Complexity Tracking не требуется: библиотека и
импорт-скрипт прямо требуются FR-001/FR-013.

## 3. Архитектура и структура файлов

```
vgap_host/
  shiplists.py          # NEW: библиотека, валидация, установка, client hullfunc
  workspace.py          # + shiplists_root
  master.py             # + shiplist=..., установка пакета, маркер игры
  linking.py            # SPEC_FILES: HULLFUNC.TXT вместо hullfunc.dat
web/backend/app.py      # + GET /api/shiplists, MasterRequest.shiplist, _detail
web/frontend/src/lib/api.js
web/frontend/src/lib/tabs/MasterTab.svelte   # секция Ship list
web/frontend/src/lib/tabs/SettingsTab.svelte # ShipLists DIR
web/frontend/src/lib/tabs/HostTab.svelte     # показ списка игры
scripts/import_shiplists.py                 # NEW: наполнение библиотеки
tests/test_shiplists.py                     # NEW
tests/test_master.py                        # + сценарии shiplist
tests/test_web.py                           # + API
tests/fixtures/shiplists/…                   # NEW: тестовый пакет
.gitignore                                  # + shiplists/
```

## 4. Модель данных библиотеки

Каталог `shiplists_root` (по умолчанию `<project>/shiplists`, env
`VGAP_SHIPLISTS_DIR`) содержит пакеты:

```
shiplists/<id>/
  shiplist.json     # метаданные проекта (format 1)
  hullspec.dat      # обязательные 5
  engspec.dat
  beamspec.dat
  torpspec.dat
  truehull.dat
  shiplist.txt      # опционально: конфиг PHost (% PHOST / % HULLFUNC)
  hullfunc.txt      # опционально: fallback/клиентская копия
  race.nm           # опционально
  planet.nm         # опционально
  pconfig.src       # опционально
```

`shiplist.json`:

```json
{
  "format": 1,
  "id": "plist32-standard",
  "name": "PLIST 3.2 Standard",
  "version": "3.2",
  "author": "PLIST team",
  "era": "PHost 4",
  "description": "…",
  "source": "DOS_F/!SHIPLST/plist32",
  "client_hullfunc": "shiplist.txt",
  "combat": "alternative",
  "warnings": []
}
```

- `id` = имя каталога, regex `^[a-z0-9][a-z0-9._-]*$`.
- Метаданные опциональны: без `shiplist.json` запись получает
  `name = id`, пустые поля; импорт-скрипт всегда пишет метаданные.
- Стандартный THOST/Tim's HOST список в библиотеке **не хранится**: это
  встроенное поведение проекта (`assets/specs`) и пустой выбор в UI.

## 5. Ядро `vgap_host/shiplists.py`

### 5.1 Константы и структуры

- `REQUIRED_SPECS = {hullspec.dat: 6300, engspec.dat: 598, beamspec.dat: 360,
  torpspec.dat: 470}`; `TRUEHULL = 440`; `RACE_NM = 682`;
  `PLANET_NM = 10000`.
- `@dataclass ShipListInfo`: `id, name, version, author, era, description,
  path, source, combat, valid, errors, warnings, files`.
- `shiplists_root()` читает `load_workspace().shiplists_root`.

### 5.2 Функции

- `list_shiplists(root=None) -> list[ShipListInfo]` — обход каталогов,
  сортировка по `name.lower()`.
- `get_shiplist(id, root=None) -> ShipListInfo` — защита от `..`/абсолютных
  путей через regex и `resolve()` внутри root.
- `validate_package(path) -> tuple[list[str], list[str]]` (errors,
  warnings):
  - размеры 5 `.DAT`; `TRUEHULL` ≥ 440 (иначе error);
  - `TRUEHULL`: 220 значений `u16`, все `0..105`; предупреждение, если у
    расы нет ни одного корпуса;
  - `HULLSPEC`: 105 записей по 60 байт; пустые имена корпусов, на которые
    ссылается `TRUEHULL` → warning;
  - `race.nm`/`planet.nm` — точные размеры, если есть;
  - `shiplist.txt`: есть хотя бы одна `%`-секция; `% hullfunc` без
    `Init/Initialize` → warning; `Init = Clear` → warning; отсутствие
    `% PHOST` → warning (нормально для pure-hullfunc списков);
  - `hullfunc.txt`: `Hull` и `Function` в допустимых диапазонах, термы
    `RacesAllowed`/`PlayersAllowed` после `Hull`+`Function`;
  - `pconfig.src`: предупреждения на `AllowIncompatibleConfiguration = Yes`,
    `MapTruehullByPlayerRace = Yes`, `PlayerRace` вне 1..11;
  - `XYPLAN.DAT`/`HCONFIG.HST`/`PATH.DAT`/`HULLFUNC.DAT` в пакете →
    warning «игнорируется».
- `install_shiplist(package, game_dir) -> dict`:
  1. копировать 5 `.DAT` (с обрезкой `TRUEHULL` до 440);
  2. `race.nm`, `planet.nm`, если есть;
  3. `shiplist.txt`, иначе `hullfunc.txt`;
  4. если есть `% hullfunc` и нет `hullfunc.txt` — записать производный
     `hullfunc.txt` для клиента (PHost его не читает при наличии
     `shiplist.txt`);
  5. `pconfig.src` пакета — поверх игры;
  6. вернуть манифест (какие файлы скопированы, предупреждения).
- `client_hullfunc_bytes(package) -> bytes | None`:
  - источник: `hullfunc.txt`, иначе секция `% HULLFUNC` из `shiplist.txt`;
  - обработка в байтах (сохраняем кодировку): убрать строки секции-заголовка,
    удалить строки `Level = …` (VPA 3.67.6 их не понимает);
  - если содержимое пустое → `None` + warning.
- `read_metadata(path)` / `write_metadata(path, data)`.

## 6. Настройки рабочего места

- `Workspace.shiplists_root: Path` (default `PROJECT_ROOT / "shiplists"`).
- env-override `VGAP_SHIPLISTS_DIR` (как у games/clients).
- `to_dict`, `_defaults`, `load_workspace`, `update_workspace` — по
  аналогии с `maps_root`.
- `PUT /api/workspace` создаёт каталог, если его нет.

## 7. Мастер вселенной

`create_universe(..., shiplist: str | None = None, shiplists_root: Path | None = None)`:

1. До очистки каталога: `get_shiplist(...)`, если выбран; невалидный →
   `ValueError`.
2. Копирование статических файлов:
   - `hullspec/engspec/beamspec/torpspec/truehull` — из пакета, иначе
     `assets/specs`;
   - `race.nm/planet.nm` — из пакета, иначе `assets/specs`;
   - `xyplan.dat` — всегда карта или `assets/specs` (пакет игнорируется);
   - `hconfig.hst`, `oldfig.hst` — всегда `assets/specs`.
3. После `pconfig.src` из `assets/phost` — `install_shiplist()`.
4. `_install_phost_support`: больше не копирует подкаталог `shiplist`
   (он был мёртвым грузом; PHost читает только `shiplist.txt` в корне).
   Подкаталог `config` оставляем как есть.
5. `ensure_game_marker(game_dir, shiplist={"id":…, "name":…, "version":…})`.
6. `TRUEHULL` читается уже из установленного пакета → стартовые корабли
   соответствуют списку.

## 8. Клиентская синхронизация

- `SPEC_FILES`: `"hullfunc.dat"` заменить на `"HULLFUNC.TXT"` (VPA читает
  только `.TXT`; для EchoView в проекте потребителя нет).
- `_spec_source` уже ищет в game dir регистронезависимо; производный
  `hullfunc.txt` пишется мастером, поэтому `HULLFUNC.TXT` находится.
- `deploy_client_directory`, `sync_client_from_host`, `download_bundle`
  автоматически начинают доставлять `HULLFUNC.TXT`.
- `PCONFIG.SRC`, `MISSION.INI`, `.DAT`, `.NM` уже в `SPEC_FILES`.

## 9. Web API и UI

### API

- `GET /api/shiplists` → `{"root": "...", "shiplists": [ShipListInfo…]}`.
- `MasterRequest.shiplist: str | None = None`.
- `_detail(game)` → `shiplist` из `.vgap-game.json`.
- `WorkspaceRequest/WorkspaceUpdate` → `shiplists_root`.

### MasterTab

- Загрузка `api.shiplists()` при `onMount`.
- Селект «Ship list» в панели «Новая галактика»:
  - первый пункт «Стандартный (THOST / Tim's HOST)» (`value=""`);
  - далее пакеты; невалидные `disabled` с пометкой;
  - под селектом справка: версия, автор, описание, предупреждения.
- `payload.shiplist = selectedShipList || null`.
- Выбор не сохраняется в `master.json` автоматически.

### SettingsTab

- Поле «Каталог ship-list'ов (ShipLists DIR)»; сохраняется в
  `workspace.shiplists_root`.

### HostTab

- В деталях игры строка «Ship list: <name> (<version>)», если маркер
  содержит сведения; иначе «стандартный».

## 10. Импорт библиотеки `scripts/import_shiplists.py`

- CLI: `--source` (по умолчанию `/home/max/DOS_F/!SHIPLST`),
  `--target` (по умолчанию `shiplists_root`), `--dry-run`, `--verify`,
  `--force`.
- Обход уникальных `.DAT`-наборов, дедупликация по SHA-256 набора,
  выбор канонического варианта (больше документации/полноты).
- Нормализация: обрезка `TRUEHULL`, извлечение hullfunc из HTML `<pre>`
  (PLIST24), выбор `shiplist.txt`/`hullfunc.txt`/`pconfig.src`.
- Запись `shiplist.json` (id/name/version/author/era/description/source).
- `--verify`: для каждого пакета создать временную вселенную и прокрутить
  ход 1 (PHost); неуспешные пакеты не попадают в библиотеку и
  перечисляются в отчёте.
- Библиотека в `.gitignore`; в репозитории только скрипт.

## 11. Тесты

- `tests/fixtures/shiplists/demo/` — небольшой реальный пакет (PLIST 3.2
  standard) с `shiplist.json`; используется для мастер-тестов.
- `test_shiplists.py`:
  - `list/get` и защита от path traversal;
  - валидация: неполный пакет, `TRUEHULL` 940 → warning, значения >105 →
    error, `Level` в клиентском hullfunc удаляется;
  - `install_shiplist`: копирует `.DAT`, `shiplist.txt`, `pconfig.src`,
    игнорирует `XYPLAN`, обрезает `TRUEHULL`;
  - `client_hullfunc_bytes` из `hullfunc.txt` и из `% HULLFUNC`;
  - метаданные.
- `test_master.py`: вселенная с fixture-пакетом содержит ожидаемые файлы
  и маркер; без shiplist'а — стандартные файлы.
- `test_web.py`: `GET /api/shiplists`, `POST /api/master` с
  `shiplist`, 400 для невалидного, `PUT/GET /api/workspace`
  с `shiplists_root`.
- Живая проверка: PLIST 3.2 → ход 1; deploy клиента расы 1 → VPA `/B`
  exit 0.

## 12. Порядок работ

1. T-DATA: импорт и нормализация библиотеки (E-манифест), отчёт.
2. T-CORE: `shiplists.py` + workspace.
3. T-MASTER: интеграция в `create_universe` + маркер.
4. T-CLIENT: `SPEC_FILES`/`HULLFUNC.TXT`.
5. T-API: эндпоинты.
6. T-UI: Master/Settings/Host.
7. T-TESTS: тесты и fixture.
8. T-DOC: документация, STATUS, архив спеки.
9. Converge: живой прогон + ревью.

Зависимости: T-CORE → T-MASTER/T-API/T-TESTS; T-DATA → T-MASTER;
T-UI после T-API; T-CLIENT независим.
