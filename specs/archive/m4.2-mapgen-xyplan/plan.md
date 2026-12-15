# План этапа M4.2 — Map Generator: типы вселенных XYPlan

**Этап:** `m4.2-mapgen-xyplan`  
**Дата:** 2026-12-08  
**Статус:** Planned  
**Связанные документы:** `spec.md`, `tasks.md`, `agent-log.md`, `specs/xyplan-dos/passport.md` §14

## 1. Technical Context

- Язык: Python 3.10+ (ядро, `vgap_host`), FastAPI + Pydantic (веб-бэкенд),
  Svelte 5 + Vite (фронтенд).
- Зависимости ядра: **только stdlib** (нужны `math`, `random`, `struct`,
  `zlib`, `json`, `importlib`). Внешние пакеты не добавляем.
- Эталоны законов: паспорт §14.5 и прототипы `XYPlan3.13/<N>/gen_*.py`
  (они на numpy — это лишь референс, переносим в stdlib).
- Проверка: `.venv/bin/python -m unittest discover -s tests`,
  `./scripts/verify.sh`, сборка фронтенда `npm run build`.

## 2. Constitution Check

| Статья | Как соблюдается |
|---|---|
| 1. PHost — единственный движок хода | Генератор карт не касается правил хода, только `xyplan.dat` |
| 4. Один источник правды | Законы — паспорт §14.5; код реализует их, опции описаны один раз в каталоге типов |
| 5. Никаких догадок | Все неясности закрыты с пользователем 2026-12-08 (классический режим удаляется, mix = перемешивание записей, экспорт DAT+homes+JSON+PNG, checksum вкл) |
| 7. Простота | Без новых зависимостей, без БД, модули по одному типу |
| 8. Обратная совместимость API | Старые поля `/api/map/*` удаляются **осознанно** по FR-010/FR-012; `apply` не меняется; миграция описана в этом плане и README |
| 9. Документация вместе с кодом | README (раздел карт), STATUS.md обновляются в T007 |
| 11. Оркестрация | Код пишут субагенты; ТЗ и проверка — оркестратор |

## 3. Архитектура

### 3.1. Структура файлов

```
vgap_host/
  mapgen.py               # публичный API: MapSpec, MapResult, generate(), диспетчер типов,
                          # запись DAT/HOMES/JSON/PNG, каталог опций для UI
  universe/
    __init__.py           # пустой пакет (без общего реестра — меньше конфликтов)
    base.py               # общие типы и утилиты: Options, TypeContext, AdvancedField,
                          # TypeMap, равномерное поле, диск, кольцо, кольцевые дома,
                          # валидация, округление/уникальность, подгонка сумм, перемешивание
    t01_random.py
    t02_spiral.py
    t03_circle.py
    t04_clusters.py
    t05_artificial.py
    t06_branch.py
    t07_domains.py
    t08_cirrus.py
    t09_ripples.py
    t10_honeycomb.py
    t11_rounddance.py

web/backend/app.py        # Pydantic-модели и эндпоинты /api/map/*
web/frontend/src/lib/tabs/MapTab.svelte
web/frontend/src/lib/components/MapPreview.svelte
web/frontend/src/lib/api.js

tests/test_mapgen.py          # инфраструктура + типы 1..6
tests/test_mapgen_complex.py  # типы 7..11
tests/test_web.py             # API карт
```

### 3.2. Контракт модуля типа

Каждый модуль `tNN_*.py` обязан содержать:

```python
TYPE_NUMBER = 1                     # int, 1..11
TYPE_NAME_EN = "Random"
TYPE_NAME_RU = "Случайная"
ADVANCED: tuple[base.AdvancedField, ...] = ()   # описание advanced-опций для UI/валидации

def generate(ctx: base.TypeContext) -> base.TypeMap: ...
```

`base.TypeMap`:

```python
@dataclass
class TypeMap:
    points: list[tuple[float, float]]            # ровно 500 точек
    home_targets: list[tuple[float, float]] | None = None  # правило «ближайшая планета»
    home_indices: list[int] | None = None                  # точный выбор (тип 10)
```

`base.AdvancedField`:

```python
@dataclass
class AdvancedField:
    name: str            # ключ в API, snake_case
    label_en: str        # подпись XYPlan
    label_ru: str        # подпись для UI
    kind: str            # "int" | "float" | "bool"
    default: int | float | bool
    minimum: float | None = None
    maximum: float | None = None
```

### 3.3. Публичный API `mapgen.py`

```python
@dataclass
class MapSpec:
    universe_type: int = 1
    seed: int = 1
    ring_size: int = 800
    players: int = 11
    adjust_checksum: bool = True
    mix_numbers: bool = False
    advanced: dict[str, float | int | bool] = field(default_factory=dict)

@dataclass
class MapResult:
    entries: list[tuple[int, int, int]]     # 500 записей для xyplan.dat
    visible: list[tuple[int, int]]          # те же точки до перемешивания, в порядке формации
    homes: list[int]                       # 0-based индексы В ИТОГОВОМ (перемешанном) entries
    universe_type: int
    settings: dict                         # все использованные опции (для JSON)
    checksum_mode: str                     # "exact" | "none"
    sum_x: int
    sum_y: int

def generate(spec: MapSpec) -> MapResult: ...
def type_catalog() -> list[dict]: ...       # [{value, name_en, name_ru, advanced: [...]}]
def write_xyplan_dat(path, entries) -> None: ...
def write_homes_lst(path, homes) -> None: ...        # 1-based, CRLF
def render_map_png(path, visible, homes, size=800) -> None:  # чистый stdlib (zlib)
def write_metadata(path, result) -> None: ...
```

Диспетчеризация без общего реестра (чтобы несколько агентов не правили один файл):

```python
def _type_module(t: int):
    return importlib.import_module(f".universe.t{t:02d}_{NAMES[t]}", __package__)
```

### 3.4. Числовые константы

- Поле `[1000, 3000]`, координаты планет `[1001, 2999]`, центр `(2000, 2000)`.
- 500 планет, `owner = 0`.
- Целевые суммы `998681 / 1002633`.
- Координаты хранятся целыми; внутри генераторов допускаются float,
  округление в конце.

## 4. Ключевые алгоритмы

### 4.1. Подгонка контрольных сумм (`adjust_checksum`)

1. `dx = (998681 − ΣX)/500`, `dy = (1002633 − ΣY)/500`; прибавить ко всем точкам.
2. Округлить, зажать в `[1001, 2999]`.
3. Остаток по каждой оси добрать по `±1` на разных точках (не выходя за поле).
4. Гарантировать 500 уникальных точек: дубликаты раздвигать на 1 ly.

При `adjust_checksum = False` шаги 1–3 пропускаются (поле/уникальность
всё равно гарантируются).

### 4.2. Перемешивание (`mix_numbers`)

После подгонки сумм: случайная перестановка 500 записей; `homes`
пересчитываются (индекс дома = позиция его записи после перестановки).

### 4.3. Родные миры

- Типы 1–6, 8: точки кольца `R = ring_size`, углы `phase + k·360/players`;
  дом = ближайшая планета (уникальная).
- Тип 7: дом = ближайшая планета к центру домена.
- Тип 9: `n_in + n_out = players`, пропорция минимизирует
  `|2·R_in·sin(π/n_in) − 2·R_out·sin(π/n_out)|`.
- Тип 10: планеты на рёбрах, попарное расстояние `≥ minimal distance`.
- Тип 11: дома точно в точках кольца; дом = ближайшая планета.

### 4.4. Матрица advanced-опций

Реализуется ровно по §3.1 спецификации (значения из паспорта §14.2).
Дополнительно тип 2 получает нашу опцию `spiral_turns` (по умолчанию 4.75).

## 5. API (веб-бэкенд)

- `GET /api/map/types` → `type_catalog()`.
- `POST /api/map/preview` — тело: поля `MapSpec`; ответ: `visible`, `homes`,
  `count`, `sum_x`, `sum_y`, `checksum_mode`, `universe_type`, `settings`.
- `POST /api/map/generate` — тело: `MapSpec` + `name`, `parent`, `force`;
  пишет `xyplan.dat`, `homes.lst`, `.vgap-map.json`, `<name>.png`.
- `POST /api/map/apply` — без изменений.
- Старые поля (`count`, `shape`, `placement`, `mean_distance`, `tolerance`)
  удаляются из моделей.

## 6. Frontend

- `MapTab.svelte`: select типа (11), общие поля (Ring size, Players, Seed,
  Adjust checksum, Mix up numbers), динамическая секция advanced-полей из
  `GET /api/map/types` (label_ru, default, min/max, checkbox для bool),
  кнопка предпросмотра; превью с домами (другой цвет) и опциональным кольцом.
- `MapPreview.svelte`: новые пропсы `homes` и `ring` (рисовать кольцо).
- `api.js`: `mapTypes`, обновлённые `previewMap` / `generateMap`.

## 7. Тестовые фикстуры

Эталонные `XYPlan3.13/<N>/XYPLAN.DAT` **не** копируются в `tests/`:
тесты проверяют законы по свойствам (диапазоны, структура, статистика),
чтобы не зависеть от пользовательского корпуса. Дополнительно тест может
сравнивать с эталоном по относительному пути, если корпус присутствует
(skip при отсутствии).

## 8. Порядок работ и волны

| Волна | Агент | Задача | Файлы (единоличное владение) |
|---|---|---|---|
| 1 | A1 | T001–T003: инфраструктура + типы 1–6 + тесты | `vgap_host/mapgen.py`, `vgap_host/universe/{__init__,base,t01..t06}.py`, `tests/test_mapgen.py` |
| 1 | C | T006: фронтенд | `web/frontend/src/lib/tabs/MapTab.svelte`, `components/MapPreview.svelte`, `lib/api.js` |
| 2 | A2 | T004: типы 7–11 + тесты | `vgap_host/universe/t07..t11.py`, `tests/test_mapgen_complex.py` |
| 2 | B | T005: веб-бэкенд + тесты API | `web/backend/app.py` (секция карт), `tests/test_web.py` |
| 3 | D | T007: сходимость, документация, полный прогон | `README.md`, `STATUS.md`, `specs/m4.2-mapgen-xyplan/*` |

Правила для агентов: каждый правит только свои файлы; общие контракты
берёт из этого плана; о чужих файлах не трогает.

## 9. Complexity Tracking

| Отступление | Зачем | Альтернатива |
|---|---|---|
| Модуль на каждый тип вместо одного большого файла | параллельная работа нескольких субагентов без конфликтов; проще тесты | один файл — отвергнуто из-за конфликтов слияния |
| Собственный PNG-писатель на `zlib` | ядро без внешних зависимостей (CONSTITUTION ст. 7) | Pillow — отвергнуто: новая зависимость ядра |
| Классические формы удаляются | прямое указание пользователя 2026-12-08 | оставить отдельным режимом — отвергнуто |
