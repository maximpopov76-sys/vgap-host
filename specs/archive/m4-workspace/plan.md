# План этапа M4 — Рабочее место хоста

**Спецификация:** `specs/m4-workspace/spec.md`  
**Research:** `specs/m4-workspace/research.md`  
**Дата:** 2026-12-07

## 1. Technical Context

- **Стек:** Python 3.12 + FastAPI, Svelte 5 + Vite, PHost 4.1h, VPA-Linux.
- **Затрагиваемые модули:**
  - новый `vgap_host/linking.py` — метки игры/клиента, RST, TRN, свежесть;
  - новый `vgap_host/backup.py` — бэкапы и восстановление;
  - новый `vgap_host/mapgen.py` — генерация `XYPLAN.DAT`;
  - новый `vgap_host/workspace.py` — корни и настройки;
  - `web/backend/app.py` — API;
  - `web/frontend/src/App.svelte` + компоненты вкладок;
  - `tests/` — новые тесты.
- **Внешние зависимости:** PHost уже в `assets/phost`; VPA остаётся внешним.
- **Ограничения:** без БД, без фоновых очередей; локальный однопользовательский
  режим; `games/` не коммитится.

## 2. Constitution Check

| Статья | Касается | Проходит | Примечание |
|---|---|---|---|
| 1. PHost — движок хода | да | ✅ | ход по-прежнему выполняет PHost |
| 2. Проприетарные файлы | да | ✅ | VPA/PLANETS.EXE только читаются по пути |
| 3. `games/` — данные | да | ✅ | бэкапы и карты не коммитятся |
| 4. Один источник правды | да | ✅ | настройки в workspace.json, метки в каталогах |
| 5. Никаких догадок | да | ✅ | все вопросы закрыты в §9 спеки |
| 6. Definition of Done | да | ✅ | тесты + verify + STATUS |
| 7. Простота | да | ✅ | файловые метки вместо БД |
| 8. Обратная совместимость API | да | ✅ | старые `/api/games*` сохраняются |
| 9. Документация вместе с кодом | да | ✅ | спека и STATUS обновляются |
| 10. Right-sizing | да | ✅ | полный путь, этап крупный |

## 3. Структура файлов

```text
vgap_host/
  linking.py        # метки, RST/TRN, автоопределение, сборка TRN, синк RST
  backup.py         # game.BAK<N>, restore
  mapgen.py         # формы, среднее расстояние, контрольные суммы
  workspace.py      # games_root, clients_root, vpa_dir, vpa_bin
web/backend/app.py  # новые endpoint-ы, старые без изменений
web/frontend/src/
  App.svelte        # оболочка и вкладки
  lib/api.js        # новые вызовы
  lib/tabs/HostTab.svelte
  lib/tabs/ClientTab.svelte
  lib/tabs/MasterTab.svelte
  lib/tabs/MapTab.svelte
tests/
  test_linking.py
  test_backup.py
  test_mapgen.py
  test_web.py       # дополнить API-тестами
config/
  workspace.json    # создаётся во время работы, в .gitignore
```

## 4. Модель данных

### 4.1. `config/workspace.json`

```json
{
  "format": 1,
  "games_root": "/abs/path/games",
  "clients_root": "/abs/path/clients",
  "vpa_bin": "/abs/path/VPA",
  "vpa_dir": "/abs/path/vpa"
}
```

Путь можно переопределить переменной `VGAP_WORKSPACE_FILE`. Если
`VGAP_GAMES_DIR` задан (тесты), он имеет приоритет для `games_root`.

### 4.2. `.vgap-game.json`

```json
{"format": 1, "game_id": "<uuid4>", "name": "...", "created_at": "..."}
```

Создаётся при `create_universe` и лениво для старых игр.

### 4.3. `.vgap-client.json`

```json
{
  "format": 1,
  "game_id": "<uuid4>",
  "host_dir": "/abs/path/game",
  "race": 1,
  "last_turn_installed": 5,
  "last_rst_sha256": "...",
  "last_trn_sha256": "..."
}
```

## 5. API

### Настройки

- `GET /api/workspace` — текущие корни и путь VPA.
- `PUT /api/workspace` — сохранить корни/пути (валидация каталогов).

### Host

- `GET /api/games` — дополнить `game_id`, `map` (точки для превью).
- `POST /api/games/{name}/backup` — создать бэкап, вернуть имя.
- `GET /api/games/{name}/backups` — список бэкапов.
- `POST /api/games/{name}/restore` `{backup}` — восстановить.
- `POST /api/games/{name}/prepare` — отчёт по TRN без запуска.
- `POST /api/games/{name}/run` — принимает `{turns, confirm_missing}`;
  при отсутствии свежих TRN и `confirm_missing=false` возвращает 409 с
  отчётом.

### Client

- `GET /api/clients` — список клиентских каталогов.
- `GET /api/clients/detail?path=...` — связь, раса, ход, статус.
- `POST /api/clients/link` `{path, game, race?}` — связать вручную.
- `POST /api/clients/unlink` `{path}` — удалить метку.
- `POST /api/clients/autodetect` `{path}` — кандидаты.
- `POST /api/clients/launch` `{path, dry_run?}` — синк RST + запуск VPA.

### Master

- `POST /api/master` `{name, parent, seed, races, planets_per_race}` —
  создать вселенную в выбранном пустом каталоге.

### Map

- `POST /api/map/preview` — вернуть точки и проверку сумм без записи.
- `POST /api/map/generate` `{name, parent, count, shape, placement, mean_distance, seed}`
  — создать каталог с `XYPLAN.DAT` и метаданными карты.

## 6. Алгоритмы

### 6.1. Свежесть TRN

```text
lastturn = 18 байт LASTTURN.HST
trn = date(+6,10) + time(+16,8)
fresh = parse(trn) > parse(lastturn)
```

Если `lastturn` пустой/нулевой — любой непустой TRN свежий. Дополнительно
сравнивается sha256 с `last_trn_sha256`, чтобы не применить дубль.

### 6.2. Автоопределение связи

1. Раса: имя `PLAYER{R}.RST/TRN`, `UTIL{R}.DAT`, `VPA{R}.DB`.
2. Если не найдено — первая owned-планета RST (`Player Id`).
3. Для каждой игры в `games_root`:
   - прочитать `PDATA.HST`;
   - получить набор планет расы;
   - проверить, что все стартовые планеты игры входят в owned-набор RST;
   - учесть совпадение `GameName` как усилитель, не как обязательное условие.
4. Один кандидат → предложить; несколько/ноль → ручной выбор.

### 6.3. Сборка TRN

1. Найти клиентов с `game_id` текущей игры в `clients_root`.
2. Для каждого: найти `PLAYER{R}.TRN`, проверить свежесть и хеш.
3. Свежие скопировать в игру, старые — в `trn/`.
4. Вернуть отчёт.

### 6.4. Запуск клиента

1. Проверить связь и расу.
2. Если `host_turn > last_turn_installed` или RST нет — скопировать RST и
   вспомогательные файлы, обновить метку.
3. Проверить `vpa_bin`, `vpa_dir`, `PLANETS.EXE`, `RESOURCE.PLN`,
   `VPA.HLP`, `DISTTABL.DAT`.
4. `subprocess.Popen([vpa_bin, race, client_dir], cwd=vpa_dir,
   start_new_session=True)`.
5. `dry_run=true` возвращает команду без запуска (для тестов).

### 6.5. Бэкапы

- Следующий номер: максимальный существующий `game.BAK<N>` + 1.
- `shutil.copytree(game, backup)`.
- Restore: страховочный бэкап текущей игры, затем замена каталога.
- Бэкапы не попадают в `list_games` (нет `pdata.hst`? есть; фильтровать по
  имени `*.BAK*`).

### 6.6. Генератор карт

- Вход: `count` 1..500, `shape` round/spiral/square, `placement`
  random/average, `mean_distance` (для average), `seed`.
- Канонические координаты: `1000..3000`, перенос 2000.
- Формы:
  - round: rejection sampling в круге радиуса ~900;
  - spiral: 2–3 рукава, `r = a·θ`, jitter;
  - square: равномерно в квадрате.
- Average: отбраковка с минимальным расстоянием `D-20`; проверка, что у
  каждой планеты ближайший сосед ≤ `D+20`; при неудаче — релаксация/повтор.
- Заглушки для N < 500: `X,Y > 6000` (скрыты), сумма подбирается сдвигом
  видимых координат на `±2000·k` (см. research §1).
- Контроль: `ΣX = 998681`, `ΣY = 1002633`, все видимые точки в каноническом
  диапазоне после wrap.

## 7. UI

- Оболочка: горизонтальные вкладки, активная вкладка в `localStorage`.
- Host: список игр + превью, карточка выбранной игры, бэкапы.
- Client: список клиентов, связь, кнопка запуска.
- Master: имя, каталог, seed, расы, планет на расу.
- Map: count, shape, placement, mean distance, seed, превью.
- Стиль: сохранить текущую тёмную тему и типографику.

## 8. Тесты

- `test_linking.py`: метки, race detection, свежесть TRN, сборка, автоопределение.
- `test_backup.py`: нумерация, restore, страховочный бэкап.
- `test_mapgen.py`: count, суммы, hidden-заглушки, формы, average-допуск.
- `test_web.py`: workspace, backup/restore, prepare/run 409, clients, map preview.

## 9. Риски

| Риск | Митигация |
|---|---|
| VPA не любит большие отрицательные X | проверить на реальном клиенте; уменьшить `k` |
| Average-раскладка не сходится при больших N/D | вернуть понятную ошибку и рекомендацию |
| Автоопределение ошибается | всегда показывать кандидатов и просить подтверждение |
| Долгий запуск VPA блокирует HTTP | `Popen` без ожидания, `dry_run` для тестов |
| Бэкап во время хода | блокировка операций на время run (простой флаг) |

## 10. Complexity Tracking

| Отступление | Причина | Альтернатива |
|---|---|---|
| Новый файл настроек | нужны две корневые папки и путь VPA | env-переменные неудобны в UI |
| Метки в каталогах | связь должна переживать перенос | только глобальный реестр теряется |
| Hidden-координаты >6000 | сохранить N и контрольную сумму | видимые заглушки портят карту |

## 11. Результат реализации (converge)

- Реализованы модули `workspace.py`, `linking.py`, `backup.py`, `mapgen.py`.
- API: workspace, backup/list/restore, prepare/run с 409, clients
  list/detail/link/unlink/autodetect/launch, master, map preview/generate/apply.
- UI: горизонтальные вкладки Host / Client / New Universe Master / Map
  Generator; настройки корней; превью карт; бэкапы; отчёт TRN; запуск VPA.
- `New Universe Master` прогоняет один чистый ход PHost, поэтому игра сразу
  открывается на ходу 1 с RST всех рас.
- Генератор карт вместо медленной релаксации из случайных точек использует
  hex-решётку с подбором шага и короткой релаксацией. Это укладывается в
  доли секунды на 500 планет и гарантирует NN-расстояние в `[D−20, D+20]`
  там, где раскладка вообще возможна; иначе возвращается понятная ошибка.
- Для N < 500 заглушки уходят в `X,Y > 6000`; при невозможности сохранить
  суммы hidden-режимом используется видимый fallback, помеченный в
  `checksum_mode`.
- Проверки: `38` unit/API тестов, `npm run build`, `./scripts/verify.sh`
  (10 ходов, turn=10, files=21) — PASS.
- Ручная проверка SC-005: карта `spiral/random/100` (hidden-режим) записана
  в тестовую игру; VPA-Linux 3.67.6 `/B` прочитала карту, создала
  `PLAYER1.TRN` и вышла с кодом 0; следующий ход PHost прошёл (1 → 2).
