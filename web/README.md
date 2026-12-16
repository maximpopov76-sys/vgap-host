# Веб-панель управления хостом

Локальный MVP: **FastAPI** (backend) + **Svelte 5 + Vite** (frontend).
Одна машина, один администратор, без аутентификации. Игры лежат в
`games/` (переопределяется `VGAP_GAMES_DIR`), клиенты — в `clients/`
(`VGAP_CLIENTS_DIR`), библиотека ship-list'ов — в `shiplists/`
(`VGAP_SHIPLISTS_DIR`), журнал — `host_vgap.log` (`VGAP_LOG_FILE`).

Актуальное состояние и правила работы — в `../STATUS.md`; история —
`../Archive.md`; аудит — `../audit.md`.

## Запуск

```bash
./scripts/web.sh              # http://127.0.0.1:8000
PORT=9000 ./scripts/web.sh
```

Скрипт идемпотентен: создаёт `.venv`, ставит `.[web]` + `httpx2`, собирает
фронтенд и запускает `uvicorn`. Для разработки:

```bash
# backend с автоперезагрузкой
.venv/bin/python -m uvicorn web.backend.app:app --reload --port 8000

# frontend с HMR (проксирует /api на :8000)
cd web/frontend && npm run dev
```

Production-режим: после `npm run build` FastAPI раздаёт
`web/frontend/dist` на `/`, API — на `/api/*`.

**После правок backend** перезапустите uvicorn (без `--reload` он держит
старый код): `fuser -k 8000/tcp`, затем снова `./scripts/web.sh`.
После правок frontend — `npm run build`.

## API

### Служебное

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/health` | состояние сервиса и версия |
| GET | `/api/workspace` | корни, пути VPA |
| PUT | `/api/workspace` | сохранить настройки рабочего места |

### Игры и ходы

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/games` | список игр с ходом и игроками |
| POST | `/api/games` | создать игру (`name`, `seed`, `races`, `planets_per_race`, `force`) |
| GET | `/api/games/{name}` | ход, игроки, файлы мира, хвост `host.log` |
| DELETE | `/api/games/{name}?confirm=true` | удалить игру и её `BAK`-копии |
| POST | `/api/games/{name}/prepare` | отчёт по TRN рас 1..11 |
| POST | `/api/games/{name}/run` | прогнать `{"turns": N}` ходов |
| GET | `/api/games/{name}/clients` | состояния 11 рас для Host-кнопок |
| GET | `/api/games/{name}/players/{race}/rst` | скачать `playerN.rst` |
| GET | `/api/games/{name}/players/{race}/bundle` | ZIP для VPA-Linux |
| POST | `/api/games/{name}/players/{race}/trn` | загрузить `playerN.TRN` |

### Бэкапы

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/games/{name}/backup` | создать `<game>.BAK<N>` |
| GET | `/api/games/{name}/backups` | список бэкапов |
| POST | `/api/games/{name}/restore` | восстановить (`{"backup": "<имя>"}`) |

### Клиенты

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/clients` | список клиентских каталогов |
| GET | `/api/clients/detail?path=` | статус одного клиента |
| POST | `/api/clients/deploy` | создать каталог из RST (`run` — запускать ли `/B`) |
| POST | `/api/clients/launch` | `/B` + интерактивный VPA; `dry_run`, `env` |
| POST | `/api/clients/install-trn` | вручную скопировать TRN на хост |
| POST | `/api/clients/link` | связать клиента с игрой |
| POST | `/api/clients/unlink` | отвязать |
| POST | `/api/clients/autodetect` | определить игру по owned-планетам RST |
| DELETE | `/api/clients?path=&confirm=true` | удалить клиентский каталог |

### Viewer (архив VPA-баз, метрики, логи)

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/viewer/dirs?path=` | один уровень архива: каталоги и `*.db`; без `path` — корень клиентов |
| GET | `/api/viewer/databases?path=&max_depth=` | плоский список всех `VPA*.DB` под корнем (вкладка «Тесты»): имя, каталог, размер, `mtime`, раса из имени, ближайший `REPORT.md`, `metrics` по базе |
| GET | `/api/viewer/mini-stand?path=` | read-only прогресс мини-стенда (`arena/matches/mini-stand`): `progress.json`, компактная лестница `runs/latest-ladder.json` (19 ходов) и список markdown-отчётов; `path` может быть корнем мини-стенда или родителем (`arena/matches`) |
| GET | `/api/viewer/report?path=&root=` | таблица «Scores by race» из `REPORT.md` рядом с базой или выше до `root` |
| GET | `/api/viewer/logs?path=&race=` | кандидаты логов оркестратора/бота для игры и расы |
| GET | `/api/viewer/log?path=` | прочитать выбранный лог (текст, до 512 КиБ) |
| POST | `/api/viewer/launch` | `vpa N <path>` для каталога базы (`race` 1..11, `dry_run`) |

Листинг не выходит за пределы переданного пути (symlink'и наружу
отбрасываются), отсутствующий каталог даёт пустое дерево, а не ошибку.
Запуск переиспользует `linking.launch_client` из Client-вкладки.

Для `GET /api/viewer/databases` по каждой базе считаются `metrics`
(парсинг самой базы через `bots.tools.vpadb.VpaDB` + `bots.arena.score`,
кэш по path+size+mtime): `turns`, `first_turn`, `last_turn`, `mp`
(сумма Tim score всех 11 рас на последнем ходу), `mp_per_race`,
`leader` (`{race, score}`), `scores` по расам последнего хода
(`race`, `score`, `planets`, `bases`, `combat_ships`, `freighters`).
Битая/нечитаемая база не ломает список: у неё `metrics: null` и
`metrics_error` с причиной. Вкладка «Тесты» показывает дату изменения
(`mtime`), колонки «Ходов»/«MP»/«Лидер», сортируется кликом по
заголовкам «База»/«Изменена»/«Ходов»/«MP» (по умолчанию сначала новые),
а в детальной панели — сводку метрик и таблицу scores по расам (ниже —
таблица `REPORT.md`, если есть). Кнопка «Запуск VPA» во вкладке «Тесты»
всегда реально запускает VPA (`dry_run=false` со стороны UI, отдельного
режима «только показать команду» в UI нет); параметр `dry_run`
эндпоинта оставлен для API/тестов.

### Мастер и карты

| Метод | Путь | Назначение |
|---|---|---|
| GET/PUT | `/api/master/settings` | настройки мастера (`config/master.json`) |
| POST | `/api/master` | создать вселенную (`shiplist` — id из библиотеки, необязательно) |
| GET | `/api/shiplists` | библиотека ship-list'ов с метаданными и предупреждениями |
| GET | `/api/map/types` | 11 типов XYPlan и их опции |
| GET | `/api/map/list` | сохранённые карты |
| GET | `/api/map/thumbnail?path=` | PNG карты (только внутри `maps_root`) |
| GET | `/api/map/points?path=` | 500 точек + homes для SVG-превью |
| POST | `/api/map/preview` | предпросмотр без записи |
| POST | `/api/map/generate` | сгенерировать `.dat/.png/.homes.lst/.json` |
| POST | `/api/map/apply` | применить карту к игре |

Ограничения: имя игры — `[A-Za-z0-9_-]{1,64}`; раса — 1..11; TRN до 2 МиБ,
только `.trn`; загруженный файл сохраняется как `playerN.trn` (старые
варианты регистра удаляются).

## Ship list

Библиотека `shiplists/` (путь меняется в Settings → «ShipLists DIR» или
через `VGAP_SHIPLISTS_DIR`) содержит пакеты кораблей: пять `.DAT`
(`HULLSPEC`, `ENGSPEC`, `BEAMSPEC`, `TORPSPEC`, `TRUEHULL`) и
опционально `SHIPLIST.TXT`, `HULLFUNC.TXT`, `PCONFIG.SRC`,
`RACE.NM`/`PLANET.NM`. В Master можно выбрать пакет при генерации
вселенной; без выбора используется встроенный THOST/Tim's HOST список.

Пакет, выбранный для игры, копируется в её каталог. Клиент VPA получает
те же `.DAT` и `HULLFUNC.TXT` (VPA 3.67.6 читает именно его, а не
`HULLFUNC.DAT`). Библиотека наполняется
`python3 scripts/import_shiplists.py` (источник по умолчанию
`/home/max/DOS_F/!SHIPLST`, есть `--dry-run` и `--verify`); каталог не
коммитится.

## Полный цикл с VPA-Linux

1. Создать игру в панели и прокрутить ход — PHost создаст
   `player1.rst … player11.rst`.
2. На Host нажать кнопку расы (серая → создаст `PL<раса>_<имя игры>`,
   жёлтая → запустит VPA).
3. VPA открывается в терминале (пароль игрока вводится там же). Перед GUI
   выполняется `/B`: распаковка RST, обновление базы VPA.
4. После выхода VPA watcher копирует `PLAYERx.TRN` на хост и архивирует RST
   в `RST-ARC/`.
5. Нажать «Прокрутить ход»; при необходимости подтвердить отсутствие TRN
   у несвязанных рас.

## Ограничения MVP

- Нет пользователей, паролей и изоляции игроков: любой, кто видит панель,
  видит все RST. Для локального использования это осознанное решение.
- Один ход обрабатывается синхронно в HTTP-запросе; очередь/воркеры — не
  входят в MVP.
- Нет дедлайнов, уведомлений и планировщика ходов.
- Нет валидации содержимого TRN (раса/ход) — только имя и размер; PHost
  сам отвергнет или проигнорирует некорректный файл.
- Watcher авто-копирования живёт в памяти процесса и не переживает
  перезапуск сервера.

## Тесты

```bash
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q
```

`tests/test_web.py` поднимает приложение через `TestClient` на временном
каталоге игр: создание, список, ход, ZIP, загрузка TRN, клиенты, бэкапы,
ошибки, удаление.
