# План этапа M4.3 — Юзабилити панели

**Этап:** `m4.3-usability`  
**Дата:** 2026-12-08  
**Статус:** Planned

## 1. Technical Context

- Python 3.10+ / FastAPI / Svelte 5 + Vite.
- Новых зависимостей нет.
- Версия поставки: `vgap_host.__version__ = "1.4"`, показывается в шапке
  (`/api/health.version`).

## 2. Constitution Check

| Статья | Как соблюдается |
|---|---|
| 4. Один источник правды | Версия — `vgap_host/__init__.py`; путь корня игр — `Workspace` |
| 5. Никаких догадок | Неясное поле «по ширине как Ход» помечено допущением в `spec.md` §8 |
| 7. Простота | Без новых зависимостей; настройки мастера — маленький JSON |
| 8. API | Добавляются `POST /api/clients/deploy`, `GET/PUT /api/master/settings`; существующие не ломаются |
| 9. Документация | README/STATUS обновляются при сходимости |
| 11. Оркестрация | Код пишут субагенты; ТЗ и проверка — оркестратор |

## 3. Архитектура

### 3.1. Бэкенд

```
vgap_host/linking.py          # + deploy_client_directory(): копирование файлов, запуск VPA /B
vgap_host/workspace.py        # без изменений (пути)
vgap_host/master.py           # create_universe(..., homes=None)
vgap_host/master_settings.py  # NEW: чтение/запись config/master.json + валидация
web/backend/app.py            # POST /api/clients/deploy; GET/PUT /api/master/settings;
                              # версия 1.4; расширение /api/clients (turn, ready)
tests/test_web.py             # API-тесты
tests/test_master_settings.py # NEW: настройки мастера
```

Список файлов клиента (единый источник — `linking.SPEC_FILES`):

```
playerN.rst, XYPLAN.DAT, utilN.dat,
pconfig.src, mission.ini, hullspec.dat, hullfunc.dat, engspec.dat,
beamspec.dat, torpspec.dat, truehull.dat, race.nm, planet.nm, storm.nm
```

Поиск: сначала в каталоге игры, затем в `assets/specs/`, затем в `assets/phost/`.
RST и `utilN.dat` берутся только из игры.

`POST /api/clients/deploy`:

```json
// запрос
{"game": "game_1", "race": 3, "name": null, "force": false}
// ответ 201
{"ok": true, "path": "...", "name": "game_1-player3",
 "copied": ["player3.rst", "..."], "missing": [],
 "vpa": {"command": ["/path/VPA","3","/path","/B"], "exit_code": 0,
          "stdout_tail": "..."},
 "ready": true}
```

- если `vpa_bin` не задан → 400;
- нет RST → 404;
- каталог существует без `force` → 409;
- код выхода VPA ≠ 0 → 400 с `vpa.exit_code` и хвостом вывода (каталог остаётся
  для разбора);
- `.vgap-client.json` получает `deployed_from`, `race`, `host_turn`, `ready`.

`GET /api/master/settings` → `{"seed":42,"races":11,"planets_per_race":5,
"homes":[...]}`; `PUT` валидирует и сохраняет в `config/master.json`.
`POST /api/master` использует эти значения, если в запросе не заданы явно.

### 3.2. Фронтенд

```
App.svelte                    # + вкладка Settings
lib/tabs/SettingsTab.svelte    # NEW: группа «Рабочее место»
lib/tabs/HostTab.svelte        # − настройки; перестановка «Прокрутить ход»/«Ход»
lib/tabs/ClientTab.svelte      # + «Развернуть клиентский каталог»; состояние клиентов
lib/tabs/MasterTab.svelte      # − родительский каталог; + «Корень игр» и подсказка;
                              # + «Настройки мастера»
lib/api.js                    # + deployClient, getMasterSettings, saveMasterSettings
```

## 4. Порядок работ

| Волна | Агент | Задача | Файлы |
|---|---|---|---|
| 1 | BE | бэкенд: deploy, master settings, версия 1.4, тесты | `web/backend/app.py`, `vgap_host/linking.py`, `vgap_host/master.py`, `vgap_host/master_settings.py`, `vgap_host/__init__.py`, `tests/test_web.py`, `tests/test_master_settings.py` |
| 1 | FE | фронтенд: Settings, Host, Clients, Master, api.js | `web/frontend/src/App.svelte`, `lib/tabs/*.svelte`, `lib/api.js` |
| 2 | D | сходимость: полный прогон, сборка, перезапуск сервиса, документация | `README.md`, `STATUS.md`, `specs/m4.3-usability/*` |

## 5. Complexity Tracking

| Отступление | Зачем | Альтернатива |
|---|---|---|
| Новый модуль `master_settings.py` | не раздувать `workspace.py` и не смешивать понятия | поле в workspace.json — отвергнуто: разные сущности |
| VPA `/B` синхронно внутри deploy | код выхода нужен сразу для статуса готовности | отдельная кнопка «проверить» — отвергнуто: лишний шаг |
