# VGA Planets Host для Linux

Linux-замена старой Delphi-обёртки `Test Host v1.2`: создание мира VGA
Planets, подготовка файлов, запуск нативного **PHost 4.1h**, веб-панель
хоста и работа с клиентом **VPA-Linux 3.67.6**.

**Текущая версия:** 0.1 (новая нумерация с 0.1; прежняя версия 2.0 — история). Подробное состояние — `STATUS.md`; история —
`Archive.md`; аудит и план улучшений — `audit.md`.

## Что умеет

- Создавать новый мир (seed, число рас, планет на расу, homeworlds)
  со стандартным THOST/Tim's HOST списком кораблей или альтернативным
  ship-list'ом из библиотеки (`shiplists/`).
- Прокручивать ходы через настоящий PHost; вести `host.log` и
  `turn_chain.log`.
- Генерировать карты 11 типов XYPlan с homes, контрольными суммами и PNG.
- Вести клиентские каталоги: RST → VPA `/B` → TRN → хост, авто-передача
  TRN, архив `RST-ARC`, цветные кнопки рас.
- Делать бэкапы `<game>.BAK<N>` и восстанавливать их.
- Управлять всем из локальной веб-панели (FastAPI + Svelte 5).

## Требования

- Linux x86_64.
- Python 3.10+ (проект использует `.venv` с Python 3.12).
- Node.js/npm — для сборки фронтенда.
- PHost уже включён: `assets/phost/phost`.
- VPA-Linux — локально в `VPA/` (см. «Проприетарные файлы»).

## Быстрый старт

```bash
cd /home/max/Coding/VPA/test_host

# 1. Создать мир
python3 -m vgap_host create --dir /tmp/mygame --seed 42 --force

# 2. Прогнать 10 ходов
python3 -m vgap_host run-turns --dir /tmp/mygame --turns 10

# 3. Проверить
python3 -m vgap_host check --dir /tmp/mygame --expect-turn 10
python3 -m vgap_host status --dir /tmp/mygame
```

Всё важное пишется в `host_vgap.log` (append-only).

## Веб-панель

```bash
./scripts/web.sh              # http://127.0.0.1:8000
PORT=9000 ./scripts/web.sh
```

Скрипт создаёт `.venv`, ставит зависимости (`.[web]`, `httpx2`), собирает
фронтенд и запускает `uvicorn`. Для разработки:

```bash
# backend с автоперезагрузкой
.venv/bin/python -m uvicorn web.backend.app:app --reload --port 8000

# frontend с HMR (проксирует /api на :8000)
cd web/frontend && npm run dev
```

После изменения **backend** перезапустите uvicorn (`fuser -k 8000/tcp`,
затем снова `./scripts/web.sh`). После изменения **frontend** выполните
`npm run build`.

Вкладки панели:

| Вкладка | Назначение |
|---|---|
| **Host** | игры, ход, отчёт TRN, 11 кнопок рас, карта |
| **Client** | клиентские каталоги, статусы, env VPA, удаление |
| **Master** | новая вселенная (карта, ship list) и настройки мастера |
| **Map** | генератор карт 11 типов XYPlan |
| **Settings** | корни игр/клиентов/карт/ship-list'ов, пути к VPA |

Основной цикл: Host прокручивает ход → новые RST уходят клиентам → клиент
запускает VPA (`/B` + GUI) → TRN автоматически копируется на хост →
следующий ход. Подробности — `STATUS.md` §1.4.

## CLI

| Команда | Назначение |
|---|---|
| `create --dir DIR [--seed N] [--races N] [--planets-per-race N] [--force]` | создать мир и все файлы данных |
| `run-turns --dir DIR --turns N` | прогнать N ходов через PHost |
| `status --dir DIR` | номер хода и размеры файлов |
| `check --dir DIR [--expect-turn N]` | проверить полноту и целостность |
| `verify [--dir DIR] [--turns N]` | создать мир + N ходов + проверка |
| `games --ini VGAP.ini` | прочитать список игр из старого конфига |

## Приёмочная проверка

```bash
./scripts/verify.sh /tmp/opencode/vgap_verify 10
# PASS: ... advanced to turn 10
```

## Тесты

```bash
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q
# ожидается 262 OK

(cd web/frontend && npm run build)
```

Тесты веб-слоя используют `TestClient` на временном каталоге игр и не
трогают `games/`.

## Структура

```
vgap_host/          Python-пакет: форматы, мастер, PHost, linking, карты, CLI
web/backend/        FastAPI: игры, ходы, RST/TRN, клиенты, карты, бэкапы
web/frontend/       Svelte 5 + Vite
assets/specs/       эталонные spec-файлы VGA Planets
assets/phost/       нативный Linux PHost + runtime
VPA/                локальная установка VPA-Linux (не для поставки целиком)
games/              runtime-игры (в .gitignore)
clients/            клиентские каталоги (в .gitignore)
shiplists/          runtime-библиотека ship-list'ов (в .gitignore;
                    наполняется scripts/import_shiplists.py)
config/             workspace.json, master.json (в .gitignore)
tests/              unit + e2e + API
scripts/verify.sh   приёмка backend
scripts/web.sh      запуск панели
specs/              шаблон, dosf-index, архив завершённых спек
Archive.md          история этапов, сессий, XYPlan и миграции
STATUS.md           актуальное состояние и handoff
audit.md            аудит 2.0 и рекомендации
CONSTITUTION.md     принципы проекта
PROCESS.md          процесс C-SDD и оркестрация
```

## Проприетарные файлы

`PLANETS.EXE`, `RESOURCE.PLN`, `REG.KEY`, `VPH35.DLL` в `VPA/` —
локальные файлы, необходимые клиенту/стенду. Они **не входят** в поставку
проекта и не должны коммититься или распространяться (конституция, ст. 2).
Игрок берёт свои лицензионные файлы сам.

## Режим работы

Проект ведётся в режиме оркестрации: основной агент готовит ТЗ и проверяет
результат, код пишут субагенты. Единственная модель субагентов —
`opencode-go/subq-savant-1.4-free` (SubQ Savant 1.4 Free). Правила —
`CONSTITUTION.md` ст. 11 и `PROCESS.md` §8.

## Голосовые уведомления

Агент озвучивает ключевые события через локальный нейросетевой синтезатор
piper (женский голос `ru_RU-irina-medium`):

```bash
scripts/say.sh "Максим, задача завершена"      # в фоне
scripts/say.sh --wait "Проверка"               # дождаться окончания
say "работает и из любой папки"                # глобальная обёртка
```

Модель лежит в `~/.local/share/piper-voices`, окружение — в
`~/.local/share/piper-venv`; при их отсутствии скрипт молча
переключается на speech-dispatcher/espeak-ng. Правила озвучки —
`~/.config/opencode/AGENTS.md`.

## Документация

- `VERSIONING.md` — правила версионности (0.1.0 → 0.2.0 JEV и т.д.).
- `arena/analysis/HANDOFF.md` — актуальный контекст проекта/бот/арены для продолжения.
- `arena/analysis/GITHUB-RELEASE.md` — чек-лист подготовки к пушу релиза 0.1.0.
- `arena/analysis/JEV-PLAN.md`, `JEV-EVAL-PROTOCOL.md` — план/протокол оценки JEV (релиз 0.2.0).
- `arena/analysis/GOLDEN-GAMES-PLAN.md` — план вкладки Golden_Games (релиз 0.3.0).
- `arena/analysis/JARVIS-VISION.md` — долгосрочное видение ассистента-«Джарвиса» для игрока.
- `STATUS.md` — что работает сейчас, окружение, API, проверка, следующий шаг.
- `audit.md` — что неоптимально и что делать дальше.
- `Archive.md` — история M0–M4.8, сессии, XYPlan, миграция.
- `specs/README.md` — активные материалы и `specs/archive/`.
