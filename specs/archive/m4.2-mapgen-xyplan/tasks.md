# Задачи этапа M4.2

**Этап:** `m4.2-mapgen-xyplan`  
**Легенда:** `[P]` — можно параллельно; `[USn]`/`[FR-xxx]` — трассировка.

## Волна 1 (параллельно)

### T001 ✅ [P] [US1][US2] [FR-013] Ядро: инфраструктура `vgap_host/universe/base.py`
- `AdvancedField`, `Options`, `TypeContext`, `TypeMap`, константы поля.
- Утилиты: `uniform_field`, `disc`, `ring`, `ring_homes`, `validate_advanced`.
- Округление/клампинг/уникальность, `adjust_checksum`, `mix_entries`.
- Владелец: **A1**. Файлы: `vgap_host/universe/{__init__,base}.py`.

### T002 ✅ [P] [US1] [FR-001][FR-003][FR-004] Ядро: `vgap_host/mapgen.py`
- `MapSpec`, `MapResult`, `generate`, `type_catalog`, диспетчер через `importlib`.
- Писатели: `write_xyplan_dat`, `write_homes_lst`, `write_metadata`,
  `render_map_png` (stdlib: `zlib` + `struct`).
- Владелец: **A1**. Файл: `vgap_host/mapgen.py`.

### T003 ✅ [P] [US1][US5] [SC-001][SC-002] Типы 1–6 + тесты
- Модули `t01_random.py` … `t06_branch.py` по паспорту §14.5.
- `tests/test_mapgen.py`: инварианты (500 уникальных, поле, суммы при
  adjust) + закон каждого типа 1–6 + детерминизм + ошибки валидации.
- Владелец: **A1**. Файлы: `vgap_host/universe/t01..t06.py`, `tests/test_mapgen.py`.

### T006 ✅ [P] [US1][US2] [FR-001][FR-003][FR-007] Фронтенд Map Generator
- `MapTab.svelte`: select 11 типов, общие поля, динамические advanced-поля
  из `GET /api/map/types`, превью с домами и кольцом.
- `MapPreview.svelte`: пропсы `homes`, `ring`.
- `api.js`: `mapTypes`, обновлённые `previewMap`/`generateMap`.
- Владелец: **C**. Файлы: `web/frontend/src/lib/{tabs/MapTab.svelte,components/MapPreview.svelte,api.js}`.

## Волна 2 (после волны 1)

### T004 ✅ [P] [US1][US5] [SC-001][SC-002] Типы 7–11 + тесты
- Модули `t07_domains.py` … `t11_rounddance.py`.
- `tests/test_mapgen_complex.py`: законы типов 7–11 + инварианты.
- Владелец: **A2**. Файлы: `vgap_host/universe/t07..t11.py`, `tests/test_mapgen_complex.py`.

### T005 ✅ [P] [US3] [FR-008][FR-009][FR-012] Веб-бэкенд `/api/map/*`
- Модели запросов/ответов, `GET /api/map/types`, preview/generate.
- Запись DAT + homes.lst + JSON + PNG в каталог карты.
- `tests/test_web.py`: обновить секцию карт.
- Владелец: **B**. Файлы: `web/backend/app.py`, `tests/test_web.py`.

## Волна 3

### T007 ✅ [US5] [SC-003][SC-004][SC-005] Сходимость и документация
- Полный прогон: `.venv/bin/python -m unittest discover -s tests`,
  `npm run build`, `./scripts/verify.sh`.
- Проверить полноту UI против матрицы опций §3.1.
- Обновить `README.md` (типы карт), `STATUS.md` §0, при необходимости
  `specs/m4.2-mapgen-xyplan/agent-log.md`.
- Владелец: **D** (после проверки оркестратором).

## Зависимости

```
T001 ─┬─► T002 ─┬─► T005
      └─► T003 ─┘
T004 (после T001)      T006 (независим)      T007 (после T004, T005, T006)
```

## Журнал попыток

Ведётся оркестратором в `agent-log.md`: для каждого агента/задачи — что
пробовалось, что сработало, что отброшено (чтобы не повторять).

## Итог

Вторая доработка (T011-T015) закрыта 2026-12-08: 121 тест OK, npm build OK, сервис перезапущен, версия 1.3.

Основные задачи закрыты 2026-12-08. Полная проверка: 93 теста OK, `npm run build` OK, `verify.sh` PASS (ход 10).
Доработка (T008-T010) закрыта 2026-12-08: полный discover 96 тестов OK, `npm run build` OK, сервис перезапущен.

## Доработка 2026-12-08 (косметика Map Generator)

### T008 ✅ [P] [US2][US3] [FR-014][FR-015][FR-016][FR-018] Бэкенд: PNG высокого разрешения и новая раскладка каталогов
- `vgap_host/mapgen.py::render_map_png` — ≥3200×3200 из реальных координат.
- `web/backend/app.py` — сохранение в `parent/<Тип>/<имя>.{dat,png,homes.lst,json}`,
  автоимя `xyplan_<Inc>`, обновлённый apply.
- `tests/test_web.py`, `tests/test_mapgen.py` (PNG).
- Владелец: **B2**.

### T009 ✅ [P] [US1][US2] [FR-017] Фронтенд: автопревью вместо кнопки
- `MapTab.svelte` — дебаунс-пересчёт при изменении любых параметров,
  поле имени как «необязательное», применение по имени последней карты.
- Владелец: **C2**.

### T010 ✅ [US5] [SC-003][SC-004][SC-005] Сходимость доработки
- Полный discover, сборка фронтенда, verify.sh; обновить STATUS/спеку.
- Владелец: оркестратор.

## Доработка 2026-12-08 (вторая)

### T011 ✅ [P] [US2][US5] [FR-019][FR-021][FR-022][FR-023][FR-024] Ядро: ревизия Honeycomb, равномерные кластеры, overlay-геометрия
- `vgap_host/universe/base.py` — `TypeMap.overlays`, `Options.text`, kind `"text"`.
- `t10_honeycomb.py` — полная решётка без потерь рёбер.
- `t04`, `t07`, `t09`, `t11` — overlay-окружности.
- `vgap_host/mapgen.py` — `MapResult.overlays`, сдвиг при чексуммах.
- `tests/test_mapgen.py`, `tests/test_mapgen_complex.py`.
- Владелец: **A3a**.

### T012 ✅ [P] [US2] [FR-020] Фронтенд: Y-flip превью, overlay-рисование, текстовое advanced-поле
- `MapTab.svelte`, `MapPreview.svelte`.
- Владелец: **C3**.

### T013 ✅ [P] [US2] [FR-020] Ядро: пользовательский текст Artificial
- `vgap_host/universe/t05_artificial.py` + шрифт; дефолт «Planets» = эталонный bitmap.
- `tests/test_mapgen.py`.
- Владелец: **A3b** (после T011).

### T014 ✅ [P] [US3] [FR-019…FR-024] Бэкенд: overlays в ответе preview и в JSON карты
- `web/backend/app.py`, `tests/test_web.py`.
- Владелец: **B3** (после T011).

### T015 ✅ [US5] Сходимость второй доработки
- Полный discover, npm build, перезапуск сервиса, обновление STATUS.
- Владелец: оркестратор.
