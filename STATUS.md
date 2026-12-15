# STATUS — текущее состояние системы

**Дата фиксации:** 2026-12-15  
**Версия поставки:** **0.1** (`ver.0.1` в шапке веб-панели и `GET /api/health`; новая нумерация с 0.1, см. `VERSIONING.md`; история 2.0 — `Archive.md`)  
**Стадия:** пре-релиз 0.1 (рабочий кандидат нового workflow обучения бота: хост + бот + TaskLedger/измерения/арена). Идёт подготовка к первому публичному пушу на GitHub (`arena/analysis/GITHUB-RELEASE.md`); следующий релиз 0.2 — интеграция JEV (`arena/analysis/JEV-PLAN.md`).

> **Точка входа для новой сессии.** Прочитайте `CONSTITUTION.md`,
> этот файл, `PROCESS.md` и `audit.md`. История этапов и исправлений —
> в `Archive.md`; завершённые спеки — в `specs/archive/`. Не начинайте
> с чтения архива: он нужен только для контекста «почему так».

---

## 0. Кратко о проекте

Linux-замена старой Delphi-обёртки `Test Host v1.2` для VGA Planets.
Проект **не содержит** движок разрешения хода: он создаёт мир, готовит
файлы, запускает нативный **PHost 4.1h for Linux/x64** и обслуживает
клиентов. Клиент игрока — **VPA-Linux 3.67.6** (FPC-порт VPA 3.67),
установленный в `VPA/`.

Веб-панель — локальный однопользовательский пульт хоста: FastAPI +
Svelte 5 + Vite, без аутентификации, игры в `games/`, клиенты в `clients/`,
библиотека ship-list'ов в `shiplists/`. Версия 0.1 — пре-релиз нового workflow (хост + бот); базовый хост-функционал 2.0 сохранён: ход
RST → VPA → TRN → ход, авто-передача TRN, Host-кнопки рас, RST-ARC, бэкапы,
генератор карт 11 типов и выбор ship-list'а при создании вселенной.

**Проверка сейчас:** `unittest discover` — **1714 OK, 6 skipped** (см. `arena/analysis/HANDOFF.md`); `npm run build` — успешно; `GET /api/health` — `version: 0.1`; живая игра `host_game_1_11` — см. текущее окружение.

---

## 1. Что работает

### 1.1. Backend `vgap_host`

| Возможность | Где |
|---|---|
| Создание мира: планеты, домашние миры, базы, корабли, нативы, spec-файлы | `vgap_host/master.py` |
| Бинарные форматы и проверки размеров | `vgap_host/formats.py` |
| Запуск ходов через PHost, логи, `run-turns` | `vgap_host/phost.py` |
| Проверка размеров файлов и счётчика хода | `vgap_host/validate.py` |
| Бэкапы `<game>.BAK<N>` и восстановление | `vgap_host/backup.py` |
| Настройки рабочего места (`config/workspace.json`) | `vgap_host/workspace.py` |
| Настройки мастера (`config/master.json`) | `vgap_host/master_settings.py` |
| Генератор карт 11 типов XYPlan | `vgap_host/mapgen.py`, `vgap_host/universe/t01..t11` |
| Библиотека ship-list'ов, установка в мир, клиентский `HULLFUNC.TXT` | `vgap_host/shiplists.py` |
| Связь host ↔ client, RST/TRN, RST-ARC | `vgap_host/linking.py` |
| Диагностика цепочки хода (`turn_chain.log`) | `vgap_host/turnlog.py` |
| Совместимость со старым `VGAP.ini` | `vgap_host/config.py` |
| CLI: `create`, `run-turns`, `status`, `check`, `verify`, `games` | `vgap_host/cli.py` |

### 1.2. Веб-панель

Вкладки: **Host**, **Client**, **Viewer**, **Тесты**, **Master**, **Map**,
**Settings**.

- **Host:** список игр; создание, удаление (с подтверждением и удалением
  `BAK`-копий), детали игры, «Прокрутить ход», карта, отчёт по TRN,
  11 цветных кнопок рас.
- **Client:** список клиентских каталогов, статусы, удаление с
  подтверждением, env-панель VPA (`localStorage: vgap-launch-env`).
- **Master:** создание вселенной (seed, расы, планеты на расу, homes),
  выбор готовой карты, выбор ship-list'а (стандартный THOST/Tim's HOST
  или пакет из библиотеки), настройки мастера.
- **Map:** 11 типов XYPlan, advanced-опции, автоматическое превью,
  сохранение `.dat/.png/.homes.lst/.json`.
- **Settings:** корни игр/клиентов/карт/ship-list'ов, пути к VPA,
  сохранение в `config/workspace.json`.
- **Viewer:** архив `VPA*.DB`, таблица «Scores by race» из `REPORT.md`,
  вердикт оркестратора и логи, запуск VPA по выбранной базе/расе.
- **Тесты:** плоский список всех `VPA*.DB` под корнем архива (раса из имени
  файла, ближайший `REPORT.md`, дата изменения, метрики базы из самого
  файла: ходы, MP, MP/раса, лидер, scores по расам — API
  `GET /api/viewer/databases` с полями `metrics`/`metrics_error`), фильтр,
  сортировка по заголовкам «База»/«Изменена»/«Ходов»/«MP» (по умолчанию
  сначала новые), кнопки «Просмотр» и «Запуск VPA» на каждую базу;
  запуск всегда реально запускает VPA, без режима «только показать
  команду».

### 1.3. API (актуальные эндпоинты)

| Группа | Эндпоинты |
|---|---|
| Служебное | `GET /api/health`, `GET/PUT /api/workspace` |
| Игры | `GET/POST /api/games`, `GET /api/games/{name}`, `DELETE /api/games/{name}?confirm=true` |
| Ход | `POST /api/games/{name}/prepare`, `POST /api/games/{name}/run` |
| Клиенты игры | `GET /api/games/{name}/clients` |
| RST/TRN | `GET …/players/{race}/rst`, `GET …/players/{race}/bundle`, `POST …/players/{race}/trn` |
| Бэкапы | `POST …/backup`, `GET …/backups`, `POST …/restore` |
| Клиенты | `GET /api/clients`, `GET /api/clients/detail?path=`, `POST /api/clients/deploy`, `POST /api/clients/launch`, `POST /api/clients/install-trn`, `POST /api/clients/link`, `POST /api/clients/unlink`, `POST /api/clients/autodetect`, `DELETE /api/clients?path=&confirm=true` |
| Мастер | `GET /api/shiplists`, `GET/PUT /api/master/settings`, `POST /api/master` (необязательный `shiplist`) |
| Карты | `GET /api/map/types`, `GET /api/map/list`, `GET /api/map/thumbnail?path=`, `GET /api/map/points?path=`, `POST /api/map/preview`, `POST /api/map/generate`, `POST /api/map/apply` |

### 1.4. Рабочий цикл host ↔ client

1. Хост прокручивает ход: PHost пишет `playerN.rst` для каждой расы.
2. `POST /api/games/{name}/run` рассылает новые RST во все связанные
   клиентские каталоги (`sync_client_from_host(..., force=True)`); старый RST
   клиента уходит в `RST-ARC/`.
3. Клиент расы запускается кнопкой на Host:
   - серый — клиента нет, клик создаёт `PL<раса>_<имя игры>` (`run=false`);
   - жёлтый — клиент ждёт запуска; клик выполняет `VPA <race> <dir> /B`,
     затем открывает интерактивный VPA в терминале;
   - зелёный — у клиента есть свежий TRN, клик открывает VPA для правки.
4. Перед `/B` RST копируется в `RST-ARC/<stem>_<N>.DAT`; после успешного
   `/B` RST удаляется из корня клиента (VPA уже распаковал его в GEN/DAT).
5. Watcher (`_start_trn_watcher`) каждые 2 с следит за `PLAYERx.TRN`:
   при изменении хеша и свежести относительно `lastturn.hst` копирует TRN
   на хост (`install_client_trn`), затем архивирует оставшийся RST.
   Дубликаты отсекаются по `auto_trn_sha256` и `_AUTO_SEEN`.
6. Перед ходом `prepare_turn` показывает отчёт по расам 1..11. Свежий TRN —
   зелёный; устаревший/битый — жёлтый и блокирует ход; отсутствие TRN
   блокирует только связанную расу (можно подтвердить `confirm_missing`).
7. После хода TRN хоста архивируются в `trn/playerN-turnT.trn`.

**Цвет кнопки расы** (`linking.game_client_races`) — итоговое правило:

- нет связанного клиента → **серый**;
- в клиенте есть `player<N>.rst`, а TRN клиента не свежий для текущего хода
  (или TRN нет) → **жёлтый**;
- иначе, если в клиенте есть TRN → **зелёный** (даже если RST остался);
- ни RST, ни TRN → **жёлтый**.

Свежесть клиентского TRN проверяется `trn_is_fresh()`: метка хода в TRN
сравнивается с `lastturn.hst`; ошибки чтения = «не свежий».

**Столбик цифр 1–11 в «Прокрутить ход»** — это TRN в каталоге **хоста**:
зелёный — свежий, жёлтый — устаревший/битый, серый — нет.

### 1.5. Генератор карт

- 11 типов XYPlan: Random, Spiral, Circle, Star clusters, Artificial,
  Branch, Domains, Cirrus, Ripples, Honeycomb, Round dance.
- Общие опции: `universe_type`, `ring_size`, `players`, `seed`,
  `adjust_checksum`, `mix_numbers`, `advanced`.
- Выход: `XYPLAN.DAT` (500×(X,Y,owner) u16), `homes.lst`, `.json`-метаданные,
  PNG-превью; координаты в `[1000, 3000]`, стандартные суммы
  `ΣX=998681`, `ΣY=1002633`.
- Скрытые заглушки при `N<500` (`X,Y > 6000`) отфильтровываются в
  `map_points` и превью.

---

## 2. Окружение и зависимости

| Что | Где / значение |
|---|---|
| Python | `.venv` (3.12), зависимости — `pyproject.toml` (`[web]`, `[test]`) |
| Веб-сервис | `127.0.0.1:8000`, запуск `./scripts/web.sh`; без `--reload` |
| PHost | `assets/phost/phost` (4.1h Linux/x64) + runtime в `assets/phost/` |
| VPA | `VPA/VPA` (3.67.6), рабочий каталог `VPA/` |
| Игры | `games/` (`VGAP_GAMES_DIR`) |
| Клиенты | `clients/` (`VGAP_CLIENTS_DIR`) |
| Ship-list'ы | `shiplists/` (`VGAP_SHIPLISTS_DIR`), библиотека 25 пакетов |
| Настройки | `config/workspace.json`, `config/master.json` (в `.gitignore`) |
| Логи | `host_vgap.log`, `turn_chain.log`, `games/<name>/host.log`, `logs/host-turn-NN.log` |
| Индекс DOS_F | `specs/dosf-index/dosf-index.tsv` — первая точка поиска по VGA Planets (конституция, ст. 12) |

Переменные окружения: `VGAP_GAMES_DIR`, `VGAP_CLIENTS_DIR`,
`VGAP_SHIPLISTS_DIR`, `VGAP_WORKSPACE_FILE`, `VGAP_MASTER_SETTINGS_FILE`,
`VGAP_LOG_FILE`, `VGAP_CHAIN_LOG`, `VPA_BIN`, `VPA_DIR`, `HOST`, `PORT`.

Ограничения и лицензии:
- `PLANETS.EXE`, `RESOURCE.PLN` и `REG.KEY`/`VPH35.DLL` — проприетарные /
  регистрационные файлы; не должны попадать в поставку (см. `audit.md`).
- `games/`, `clients/`, `shiplists/`, `config/`, `web/frontend/dist/`,
  `.venv/`, `node_modules/` — runtime, в `.gitignore`.
- `shiplists/` наполняется `scripts/import_shiplists.py` из коллекции
  `DOS_F/!SHIPLST`; в репозитории лежит только скрипт и метаданные
  исследования.
- `VPA/` содержит проприетарные файлы; при упаковке поставки их нужно
  исключать.

---

## 3. Проверка и запуск

```bash
# все тесты (ядро + API), ожидается 262 OK
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q

# сборка фронтенда
(cd web/frontend && npm run build)

# приёмка backend: создать мир и прокрутить 10 ходов
./scripts/verify.sh /tmp/opencode/vgap_verify 10   # PASS, turn=10

# запуск панели
./scripts/web.sh
curl -sS http://127.0.0.1:8000/api/health

# после правок backend — перезапуск (uvicorn без --reload)
fuser -k 8000/tcp
setsid .venv/bin/python -m uvicorn web.backend.app:app \
  --host 127.0.0.1 --port 8000 >> host_vgap.log 2>&1 &
```

После изменения фронтенда нужен `npm run build`; после изменения backend —
перезапуск uvicorn. Иначе старый процесс отвечает старым кодом, а браузер
может держать старый бандл.

---

## 4. Известные грабли

- **uvicorn без `--reload`.** После правок backend новые эндпоинты отдают
  404, а новые поля запроса молча игнорируются. Лечение: `fuser -k 8000/tcp`
  и снова `./scripts/web.sh`, затем `Ctrl+Shift+R`.
- **Svelte 5 legacy-реактивность.** Шаблонные выражения, вызывающие функции,
  компилятор оборачивает в `untrack`; он отслеживает только переменные,
  упомянутые в разметке напрямую. Поэтому view-model (`raceButtons`,
  `hostTrn`) строятся в `$:`-блоках, а разметка читает их напрямую. Не
  возвращайте хелперы, читающие `raceClients`/`report` из шаблона.
- **Старый `PLAYERx.TRN`** PHost помечает `is stale! Turn ignored`; после
  хода TRN переносятся в `trn/playerN-turnT.trn`.
- **VPA** требует `PLANETS.EXE` и `RESOURCE.PLN` рядом с бинарником; путь
  задаётся в настройках, а не хардкодится.
- **`vgap-host status`** требует `--dir` (не позиционный аргумент).
- **Карта N<500:** скрытые заглушки `X,Y > 6000` нельзя показывать игроку;
  API и превью их отфильтровывают.
- **Watcher TRN** живёт в памяти процесса: после перезапуска сервера
  авто-копирование для уже открытого VPA не восстановится. Это известное
  ограничение (см. `audit.md`).
- **Watcher может скопировать TRN, пока VPA ещё открыт**, если VPA
  перезаписал файл; это не ломает ход (TRN заменится), но создаёт лишние
  копии и записи в логе. См. `audit.md`.
- **Архив `RST-ARC/<stem>_<N>.DAT`** использует порядковый номер, а не номер
  хода; `_N` — счётчик файлов, не ход. Это зафиксировано в `audit.md`.
- **`turn_chain.log` и `host_vgap.log`** растут без ротации.

---

## 5. Состояние данных (на 2026-12-10)

- `games/host_game_1_11` — рабочая игра, ход **15**, 11 `player*.rst`,
  у расы 1 есть `player1.trn` (643 B); у остальных TRN нет.
- `clients/PL1_host_game_1_11` — клиент расы 1, связан с игрой; `GEN1.DAT`,
  `PLAYER1.TRN`; RST в корне нет; `RST-ARC/player1_1..8.DAT`.
- `games/MAPS/` — 5 сохранённых карт (Random, Spiral×2, Circle,
  Star clusters).
- `shiplists/` — 25 уникальных пакетов из `DOS_F/!SHIPLST`
  (18 ok, 4 repaired, 3 approx; все прошли тестовый ход 1). Каталог
  runtime и в `.gitignore`.
- `assets/specs/` — встроенный стандарт: настоящий THOST/Tim's HOST
  (`tlist-original`, `TRUEHULL` 440 B). Ранее там лежал PLIST 3.2 std; он
  остался в библиотеке как `plist-32-std`.
- `config/workspace.json`: `games_root`/`maps_root` = `games/`,
  `clients_root` = `clients/`, `shiplists_root` = `shiplists/`,
  `vpa_bin` = `VPA/VPA`, `vpa_dir` = `VPA/`.
- `host_vgap.log` и `turn_chain.log` — живые журналы.

Состояние может измениться после следующего хода; перед действиями
проверяйте `GET /api/games` и `GET /api/games/{name}/clients`.

---

## 6. Ограничения и открытые вопросы

Ограничения текущего MVP (осознанные, не баги):

- нет пользователей, паролей и изоляции игроков;
- ход выполняется синхронно в HTTP-запросе; нет очереди и фоновых задач;
- нет дедлайнов, расписания и уведомлений;
- содержимое TRN не валидируется по расe/ходу (только имя и размер);
- нет CI и фронтенд-тестов; проверка — unittest + сборка + живой прогон.

Открытые вопросы для следующего этапа:

1. **M5 (мультиплеер):** пользователи, роли, приватность RST, дедлайны,
   уведомления, очередь ходов. Спека ещё не создана.
2. **Упаковка:** включать ли VPA в поставку отдельным компонентом; как
   исключать проприетарные `PLANETS.EXE`/`RESOURCE.PLN`/`REG.KEY`.
3. **Набор правил:** встроенный стандарт теперь THOST/Tim's HOST;
   альтернативные списки (PLIST 3.2/2.2/1.x, GLIST, классика HOST) доступны
   из библиотеки при создании вселенной.
4. **Хостинг:** одна машина или контейнер с отдельным томом для `games/`.
5. **Надёжность watcher:** не копировать TRN, пока VPA открыт; переживать
   перезапуск сервера (см. `audit.md`).

Идеи расширения (не обязательства): варианты флагов `adjust`/`mix` в UI,
`.MAP`-совместимый файл настроек, просмотр сот/доменов в превью, экспорт
PNG игроку, ротация логов, `Cache-Control: no-store` для API, смена
ship-list'а в середине игры, редактор ship-list'ов.

---

## 7. Карта документации

| Файл | Что внутри |
|---|---|
| `README.md` | быстрый старт, структура, CLI, тесты |
| `CONSTITUTION.md` | принципы проекта (PHost, проприетарные файлы, оркестрация, DOS_F) |
| `PROCESS.md` | C-SDD, роли, шаги, оркестрация субагентов |
| `STATUS.md` | этот файл: актуальное состояние |
| `audit.md` | аудит 2.0: история/долги (для актуального workflow см. `arena/analysis/HANDOFF.md`) |
| `Archive.md` | история этапов, сессий, XYPlan и миграции |
| `specs/README.md` | активные спеки и архив |
| `specs/archive/` | завершённые спеки M4.x, M6-shiplists и паспорт XYPlan |
| `specs/dosf-index/` | индекс DOS_F — первая точка поиска |
| `web/README.md` | API и запуск веб-слоя |
| `host_vgap.log` | журнал backend |
| `turn_chain.log` | человекочитаемая цепочка хода |
