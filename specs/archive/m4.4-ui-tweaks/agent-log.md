# Журнал попыток субагентов — этап M4.4 (правки UI)

Модель субагентов: `opencode-go/subq-savant-1.4-free` (единственная, см. `PROCESS.md` §8).

## FE / T002 — фронтенд: Settings, New Universe Master, Map Generator

- Попытка 1 (2026-12-08): ТЗ «переименовать поля Settings, добавить
  maps_root, убрать дубль корня игр в Master, поменять порядок блоков,
  поставить настройки мастера справа, убрать поле parent из Map».
  Результат: **принято**. `npm run build` OK (125 модулей).
  Сделано: `SettingsTab.svelte` (подписи «Корень игр/хостов (Server data)»,
  «Корень игр (Client data)», новое поле «Родительский каталог для карт»);
  `MasterTab.svelte` (удалена строка корня в группе, порядок имя→описание→
  подсказка→чекбокс, сетка `.master-layout` две колонки с breakpoint 900px);
  `MapTab.svelte` (поле parent убрано, `form.parent = maps_root ||
  games_root`); `App.svelte` fallback версии 1.5.
  Решения агента: placeholder поля карт = games_root; при сохранении
  `maps_root` уходит как null, если пусто.
## BE / T001 — бэкенд: maps_root в workspace + версия 1.5

- Попытка 1 (2026-12-08): ТЗ «maps_root в Workspace/WorkspaceRequest/
  payload, тесты, версия 1.5».
  Результат: **принято**. Полный discover → **140 тестов OK** (проверено
  оркестратором). Сделано: `Workspace.maps_root` (+ env `VGAP_MAPS_DIR`,
  чтение/запись JSON, `validate_directory(create=True)`),
  `WorkspaceRequest.maps_root`, `_workspace_payload`, `put_workspace`;
  `__version__ = "1.5"`; обновлён health-тест и workspace-roundtrip;
  новый `tests/test_workspace.py` (default None, env-override, roundtrip).
  Решения агента: старый workspace.json без maps_root читается без
  миграции; эндпоинты `/api/map/*` не менялись (parent по-прежнему явный
  или GAMES_ROOT — фронтенд передаёт maps_root сам).
- Живая проверка оркестратором: `/api/health` → version 1.5;
  `PUT /api/workspace {"maps_root": ...}` → сохранён в
  `config/workspace.json` и возвращается в GET; `verify.sh` PASS.

## FE / T003 — переверстка «Новой галактики» по макету пользователя

- Попытка 1 (2026-12-08): ТЗ «переверстать по `num-layout.txt`: подпись
  "Имя папки нового хоста", путь games_root инлайн перед input, версия 1.6».
  Результат: **принято**. `npm run build` OK, 140 тестов OK (проверено
  оркестратором).
  Сделано: `MasterTab.svelte` — `gamesRootLabel()` (games_root с
  завершающим `/`, заглушка `…` до загрузки), строка `.path-row`
  (flex + wrap, путь с `overflow-wrap:anywhere`, input `flex:1 1 180px`),
  отдельная подсказка «в корне игр» удалена; `vgap_host/__init__.py` и
  fallback в `App.svelte` → 1.6; health-тест обновлён.
  Решение агента: путь берётся из Settings «Корень игр/хостов (Server
  data)» (`workspace.games_root` из `/api/workspace`).
- Живая проверка оркестратором: `/api/health` → version 1.6 после
  перезапуска сервиса.

## BE+FE / T005 — пароль VPA в RST/GEN (ver.1.8)

- Попытка 1 (2026-12-08): нормализация только `player<race>.rst` (нулевой
  пароль → `NOPASSWORD`). Результат: **недостаточно** — живая проверка
  показала, что при наличии распакованных данных VPA читает пароль из
  `GEN<race>.DAT` (`VPAINIT.PAS: CheckPassword, Seek($6C)`), и запрос
  остался.
- Попытка 2 (2026-12-08): обобщённый `_decode_password(offset)` +
  `_normalize_password_field`, обёртки для RST (по gen-указателю) и GEN
  (0x6C, маркер 13 не трогается), `_normalize_client_passwords` в deploy и
  launch. Результат: **принято**. 154 теста OK, `npm run build` OK
  (проверено оркестратором). Живая проверка: после запуска RST и GEN
  клиента → `NOPASSWORD`, окно VPA открылось (wmctrl показывает окно
  `VPA/VPA`), без запроса пароля. Host-файлы не изменяются.


## BE+FE / T004 — запуск VPA в терминале (ver.1.7)

- Попытка 1 (2026-12-08): ТЗ «VPA интерактивно просит пароль в консоли;
  запускать в окне терминала, вернуть race и terminal_command, реапить
  дочерний процесс, тесты».
  Результат: **принято**. 145 тестов OK, `npm run build` OK (проверено
  оркестратором).
  Сделано: `linking.py` — `_find_terminal()`/`_terminal_command()`
  (x-terminal-emulator, gnome-terminal, xfce4-terminal, mate-terminal,
  konsole, xterm, kitty, alacritty; `--` для gnome-terminal, `-e` для
  остальных), внутренний скрипт `bash -c` с `shlex.quote`, daemon-поток
  `process.wait()` против зомби; `ClientTab.svelte` показывает расу и
  terminal_command; версия 1.7.
  Решения агента: после ненулевого кода VPA терминал остаётся открытым
  (`read -r -p`), чтобы был виден код ошибки.
- Причина бага (оркестратор): VPA без stdin бесконечно висел на
  «Enter the Fed password», GUI не появлялся; 5 зависших процессов
  жгли CPU. Живая проверка: терминал с VPA на `pts/0` открывается.


## BE+FE / T006 — баннер «TRN — ОК» и отправка TRN на хост (ver.1.9)

- Попытка 1 (2026-12-08): ТЗ «install-trn endpoint + баннер/бейдж TRN +
  кнопка копирования на хост, тесты, версия 1.9».
  Результат: **принято**. 161 тест OK, `npm run build` OK (проверено
  оркестратором).
  Сделано: `linking.install_client_trn` (+ `TrnInstallError`,
  `TRN_MIN_SIZE/MAX_SIZE`, `trn_size` в `client_status`),
  `POST /api/clients/install-trn`, в `ClientTab.svelte` зелёный баннер
  «TRN — ОК» с размером и primary-кнопкой «Скопировать TRN на хост»,
  приглушённая плашка без TRN, бейдж `TRN` в списке, `api.installTrn`;
  версия 1.9.
  Решения агента: старый TRN хоста сохраняется как `player<race>.trn.bak`;
  каталог игры никогда не создаётся; поиск TRN регистронезависим.
- Живая проверка оркестратором: `POST /api/clients/install-trn` для
  demo_plr → `games/demo/player1.trn` 541 б, содержимое совпало с
  клиентским TRN; тестовый TRN удалён, состояние игры не изменено.

## BE / T007 — native government в мастере (ver.1.10)

- Попытка 1 (2026-12-09): ТЗ «задавать government 1..9 с весами
  PMASTER при генерации нативов, инвариант в валидаторе, тесты, версия
  1.10».
  Результат: **принято**. 165 тестов OK, `npm run build` OK (проверено
  оркестратором).
  Сделано: `NATIVE_GOV_WEIGHTS` и `p.SPI = rng.choices(...)` в
  `master.py`; семантическая проверка `pdata.hst` в `validate_game`;
  `tests/test_master.py` (seed 42: нет gov 0 у нативов, нули без
  нативов, веса, валидатор ловит SPI=0).
  Решения агента: у планет без нативов SPI и species остаются 0;
  проверка валидатора встроена через существующий
  `F.read_planet_file`, без изменения архитектуры.

## BE+FE / T008 — ход/TRN UX: свежесть, колонка рас, RST клиентам (ver.1.11)

- Попытка 1 (2026-12-09): ТЗ «свежесть >=, отчёт по расам на хосте,
  колонка 1..11 вместо кнопки, баннер нового хода, рассылка RST после
  хода, версия 1.11».
  Результат: **принято**. 182 теста OK, `npm run build` OK (проверено
  оркестратором).
  Сделано: `trn_is_fresh` c `>=`; `prepare_turn.races`; `new_turn` в
  `client_status` (RST vs GEN); реaper/`synced` после run; HostTab
  `race-indicator`; ClientTab жёлтый баннер.
  Решение агента: блокировка хода — missing только для рас со связанным
  клиентом, stale/invalid всегда; сравнение RST/GEN учитывает хвостовой
  ASCII-штамп RST (первые 18 байт RST — бинарные указатели секций).

## BE+FE / T009 — выбор карты в мастере до генерации (ver.1.11)

- Попытка 1 (2026-12-09): ТЗ «/api/map/list + thumbnail, выбор карты в
  MasterTab с превью, map_path до read_xyplan, homes из карты».
  Результат: **принято**. 182 теста OK, `npm run build` OK (проверено
  оркестратором).
  Сделано: `map_path/maps_root/default_homes` в `create_universe`;
  эндпоинты `/api/map/list`, `/api/map/thumbnail`; `MasterRequest.map`;
  превью и выбор в MasterTab; `api.mapList/mapThumbnailUrl`;
  `tests/test_map_selection.py` (9 тестов).
  Решения агента: homes приоритет явный > JSON карты (если 11 валидных
  уникальных 1..500) > настройки мастера; thumbnail строго внутри
  maps_root.

## BE+FE / T010 — двухшаговый запуск VPA + env-опции (ver.1.12)

- Попытка 1 (2026-12-09): ТЗ «сначала `VPA ... /B` (распаковка RST и
  обновление базы), затем интерактивный запуск; чекбоксы env-переменных
  у кнопки; версия 1.12».
  Результат: **принято**. 197 тестов OK, `npm run build` OK (проверено
  оркестратором). `normalize_vpa_env` с белым списком и валидацией;
  `launch_client(..., env=)` возвращает `prep_command`, `prep`,
  `terminal_command`; `/B` синхронный (timeout 120), его окружение
  включает env; при коде != 0 → ValueError с хвостом лога.
  Решения агента: `vpa_fullscreen` побеждает `vpa_scale`; неизвестный
  env-ключ → 400 до проверки связи.

## BE+FE / T011 — превью карты со всеми 500 планетами (ver.1.12)

- Попытка 1 (2026-12-09): ТЗ «маленькое превью показывает ~15 объектов;
  отрисовать все 500».
  Результат: **принято**. 197 тестов OK, `npm run build` OK (проверено
  оркестратором).
  Причина: превью было сжатым PNG 1024→200 px, точки планет ~1 px
  сливались с фоном, видны были только 11 homes (+overlays).
  Сделано: `GET /api/map/points?path=` (500 точек из .dat + homes из
  JSON, путь строго внутри maps_root), SVG 150×150 в MasterTab
  (homes крупнее, Y инвертирован), тест в tests/test_map_selection.py.

## RESEARCH / T012 — регистрация VPA (REG.KEY, FIZZ.BIN, tech>6)

- Попытка 1 (2026-12-09): ТЗ «разобраться в механизме регистрации,
  искать в DOS_F через индекс reg.key/регистраторы, решить вопрос».
  Результат: **решено**. Исследовано по исходникам VPA
  (`RST_TRN.PAS:135-239`, `BUILDING.PAS:634-702`) и корпусу DOS_F.
  Вывод: ограничение снимает пара `REG.KEY` + `VPH35.DLL` (WinPlan 3.5);
  `FIZZ.BIN` — производный кэш, не ключ. В `VPA/` проекта лежат оба файла
  (REG.KEY #0025132, хэши = DOS_F/VPA). Проверено: лог «Registered
  version of VGA Planets 3.5 found», TRN содержит `VER3.500`.
  Кейгены из CRACKS не использовались (используется собственный ключ
  пользователя).
