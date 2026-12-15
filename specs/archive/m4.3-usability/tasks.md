# Задачи этапа M4.3

**Этап:** `m4.3-usability`  
**Версия поставки:** ver.1.4

## Волна 1 (параллельно)

### T001 ✅ [P] [US-3][US-4] [FR-003][FR-004][FR-006][FR-007] Бэкенд
- `vgap_host/linking.py`: `deploy_client_directory(...)` — копирование файлов
  из игры/`assets`, запуск `vpa <N> <dir> /B`, возврат команды, кода и хвоста лога.
- `vgap_host/master_settings.py` (новый): `load_master_settings`,
  `save_master_settings` в `config/master.json`, валидация.
- `vgap_host/master.py`: `create_universe(..., homes=None)`.
- `vgap_host/__init__.py`: `__version__ = "1.4"`.
- `web/backend/app.py`: `POST /api/clients/deploy`, `GET/PUT /api/master/settings`,
  `/api/clients` с `turn`/`ready`, master использует настройки.
- `tests/test_web.py`, `tests/test_master_settings.py`.
- Владелец: **BE**.

### T002 ✅ [P] [US-1][US-2][US-3][US-4] [FR-001][FR-002][FR-005] Фронтенд
- `App.svelte` + `SettingsTab.svelte`: новая вкладка Settings.
- `HostTab.svelte`: убрать настройки; «Прокрутить ход» над «Ход», отчёт вниз.
- `ClientTab.svelte`: группа развёртывания каталога, состояние клиентов.
- `MasterTab.svelte`: без родительского поля, «Корень игр», подсказка с путём,
  «Настройки мастера».
- `api.js`: новые методы.
- Владелец: **FE**.

## Волна 2

### T003 ✅ [US-1..4] Сходимость
- Полный discover, npm build, перезапуск сервиса, проверка вживую,
  обновление README/STATUS/спеки.
- Владелец: оркестратор.

## Журнал попыток

Ведётся в `specs/m4.2-mapgen-xyplan/agent-log.md` (общий журнал субагентов
проекта) и в `specs/m4.3-usability/agent-log.md`.

## Итог

Все задачи закрыты 2026-12-08. Полный discover: 136 тестов OK; `npm run build` OK; `verify.sh` PASS; сервис перезапущен, версия 1.4.
