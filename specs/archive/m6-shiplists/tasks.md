# Задачи этапа M6-shiplists

**Этап:** `M6-shiplists`
**Спецификация:** `spec.md` · **План:** `plan.md`
**Легенда:** `[P]` — можно параллельно; `[USn]`/`[FR-xxx]` — трассировка.

## Волна 1 (параллельно, разные файлы)

- [x] **T001 [P] [US1] [FR-001, FR-013] Импорт библиотеки ship-list'ов**
  - Владелец: субагент.
  - Файлы: `scripts/import_shiplists.py` (NEW), `shiplists/` (runtime,
    в `.gitignore`), `specs/M6-shiplists/import-report.md` (NEW).
  - Источник: `/home/max/DOS_F/!SHIPLST` + `specs/M6-shiplists/research/library-manifest.draft.json`.
  - Сделать: CLI (`--source`, `--target`, `--dry-run`, `--verify`, `--force`);
    дедупликация по `dat_set_sha256`; нормализация (`TRUEHULL` → 440,
    HTML `<pre>` → текст, `hullfunc.dat` → текст, `%HULLFUNC` из
    `SHIPLIST.TXT` → `hullfunc.txt`); `shiplist.json` по схеме плана §4;
    категории A/B/C; пропуск/пометка невосстановимого; `--verify` =
    временная вселенная + ход 1 PHost, отчёт по каждому пакету.
  - Приёмка: 25 записей, 0 ошибок валидации; отчёт содержит хеши и категории;
    DOS_F не изменён.

- [x] **T002 [P] [US1] [FR-010] Стандарт THOST/Tim's HOST**
  - Владелец: субагент (та же сессия, что T001, после T001).
  - Файлы: `assets/specs/HULLSPEC.DAT`, `ENGSPEC.DAT`, `BEAMSPEC.DAT`,
    `TORPSPEC.DAT`, `TRUEHULL.DAT`.
  - Сделать: взять `tlist-original` (T-LIST/TList.zip), `TRUEHULL` обрезать
    до 440; остальные `assets/specs` (`RACE.NM`, `PLANET.NM`, `XYPLAN.DAT`,
    `HCONFIG.HST`, `OLDFIG.HST`, `STORM.NM`) не трогать.
  - Приёмка: `sha256` пяти файлов = `tlist-original` из манифеста;
    `PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q` проходит.

- [x] **T003 [P] [US1] [FR-001, FR-005, FR-007, FR-012] Ядро библиотеки**
  - Владелец: субагент.
  - Файлы: `vgap_host/shiplists.py` (NEW), `vgap_host/workspace.py`,
    `tests/test_shiplists.py` (NEW), `tests/test_workspace.py`.
  - Сделать: константы и `ShipListInfo`; `shiplists_root()`;
    `list_shiplists()`; `get_shiplist()` с защитой от path traversal;
    `validate_package()` (размеры, TRUEHULL, HULLSPEC, `.NM`, `shiplist.txt`,
    `hullfunc.txt`, `pconfig.src`); `install_shiplist()`;
    `client_hullfunc_bytes()` (удаление `Level = …`); метаданные;
    `Workspace.shiplists_root` + env `VGAP_SHIPLISTS_DIR` + сохранение.
  - Тесты: синтетический fixture в `tests/fixtures/shiplists/`, без
    зависимости от `shiplists/` и `/home/max/DOS_F`.
  - Приёмка: `unittest tests.test_shiplists tests.test_workspace` OK.

- [x] **T004 [P] [US3] [FR-004] Клиентская доставка HULLFUNC.TXT**
  - Владелец: субагент.
  - Файлы: `vgap_host/linking.py`, `tests/test_linking.py`.
  - Сделать: в `SPEC_FILES` заменить `hullfunc.dat` на `HULLFUNC.TXT`;
    убедиться, что `deploy_client_directory`, `sync_client_from_host` и
    bundle копируют его из каталога игры.
  - Приёмка: тест «в игре есть hullfunc.txt → в клиенте HULLFUNC.TXT»;
    `unittest tests.test_linking` OK.

## Волна 2 (после T003; T001/T002 желательно завершены)

- [x] **T005 [US1] [FR-002, FR-003, FR-008, FR-009, FR-014, FR-015] Интеграция в мастер**
  - Владелец: субагент.
  - Файлы: `vgap_host/master.py`, `tests/test_master.py`.
  - Сделать: `create_universe(..., shiplist=None, shiplists_root=None)`;
    установка пакета (`install_shiplist`) вместо стандартных пяти `.DAT`;
    `race.nm`/`planet.nm` из пакета; `XYPLAN.DAT` пакета игнорируется;
    `pconfig.src` пакета поверх; убрать копирование мёртвого
    `assets/phost/shiplist/`; маркер игры с `shiplist {id,name,version}`.
  - Приёмка: тест «вселенная с fixture-пакетом содержит его файлы и
    маркер»; тест «без shiplist'а — стандартные файлы»; `unittest
    tests.test_master` OK.

- [x] **T006 [US1] [FR-005, FR-012] API ship-list'ов и рабочего места**
  - Владелец: субагент.
  - Файлы: `web/backend/app.py`, `tests/test_web.py`.
  - Сделать: `GET /api/shiplists`; `MasterRequest.shiplist`;
    `_detail()` отдаёт `shiplist` из маркера; `_workspace_payload` и
    `PUT /api/workspace` принимают `shiplists_root`; в `download_bundle`
    имя члена ZIP брать из шаблона `SPEC_FILES` (канонический
    `HULLFUNC.TXT`), а не из имени источника.
  - Приёмка: API-тесты на список, создание с shiplist, 400 для
    невалидного id, сохранение `shiplists_root`; `unittest tests.test_web` OK.

## Волна 3 (после T006)

- [x] **T007 [US2] [FR-006, FR-012] UI: Master / Settings / Host**
  - Владелец: субагент.
  - Файлы: `web/frontend/src/lib/api.js`,
    `web/frontend/src/lib/tabs/MasterTab.svelte`,
    `web/frontend/src/lib/tabs/SettingsTab.svelte`,
    `web/frontend/src/lib/tabs/HostTab.svelte`.
  - Сделать: `api.shiplists()`; селект Ship list в «Новая галактика»
    (первый пункт «Стандартный (THOST / Tim's HOST)», невалидные disabled,
    справка/предупреждения); поле ShipLists DIR в Settings; строка
    Ship list в деталях Host.
  - Приёмка: `npm run build` успешен; ручная проверка в браузере
    описана в отчёте.

## Волна 4 (после всех)

- [x] **T008 [FR-011] Документация и закрытие**
  - Владелец: субагент + оркестратор.
  - Файлы: `README.md`, `web/README.md`, `STATUS.md`, `specs/README.md`,
    `Archive.md`, `.gitignore` (если ещё нет `shiplists/`).
  - Сделать: описание ShipLists DIR, API, раздела Master, факта смены
    встроенного стандарта на THOST/Tim; обновить `STATUS.md` §0/§1/§2/§5;
    отметить этап и перенести спеку в `specs/archive/` после Converge.

- [x] **T009 Converge (оркестратор)**
  - Полный `unittest discover`, `npm run build`, `./scripts/verify.sh`,
    живой прогон: создать игру с реальным пакетом PLIST 3.2, ход 1,
    deploy клиента расы 1, VPA `/B` exit 0.
  - Проверить FR/SC, обновить статус спеки, написать handoff.

## Зависимости

```
T001 ─┐
T002 ─┼─> T005 ─┐
T003 ─┼─> T006 ─┴─> T007 ─> T008 ─> T009
T004 ─┘
```
