# Задачи этапа M4 — Рабочее место хоста

**Спецификация:** `specs/m4-workspace/spec.md`  
**План:** `specs/m4-workspace/plan.md`  
**Дата:** 2026-12-07

Легенда: `[P]` — можно параллельно; `[USn]` — user story; `[FR-xxx]` — требование.

## Фаза 1 — Ядро связи и настроек

- [x] **T001** [US3] [FR-001..003] `vgap_host/workspace.py`: загрузка/сохранение
  `workspace.json`, валидация корней.
- [x] **T002** [US3] [FR-060..061] `vgap_host/linking.py`: `.vgap-game.json`,
  `.vgap-client.json`, `ensure_game_marker`, `read_link`, `write_link`.
- [x] **T003** [US3] [FR-035] `vgap_host/linking.py`: определение расы по
  RST/TRN/UTIL/VPA, парсинг секции планет RST.
- [x] **T004** [US3] [FR-062..063] `vgap_host/linking.py`: время `LASTTURN.HST`,
  заголовок TRN, свежесть, sha256.
- [x] **T005** [US3] [FR-064] `vgap_host/linking.py`: сборка TRN из клиентов,
  отчёт по расам, архивация старых.
- [x] **T006** [US3] [FR-033] `vgap_host/linking.py`: синхронизация RST и
  вспомогательных файлов в клиентский каталог.
- [x] **T007** [US3] [FR-034] `vgap_host/linking.py`: автоопределение игры по
  owned-планетам RST и `PDATA.HST`.

## Фаза 2 — Бэкапы и генератор карт

- [x] **T008** [US2] [FR-017..019] `vgap_host/backup.py`: нумерация
  `game.BAK<N>`, список, restore со страховочным бэкапом.
- [x] **T009** [US6] [FR-050..054] `vgap_host/mapgen.py`: формы round/spiral/square.
- [x] **T010** [US6] [FR-050a] `vgap_host/mapgen.py`: среднее расстояние
  `D ± 20`, проверка сходимости.
- [x] **T011** [US6] [FR-052] `vgap_host/mapgen.py`: hidden-заглушки и
  контрольные суммы `ΣX/ΣY`.
- [x] **T012** [US6] `vgap_host/mapgen.py`: предпросмотр и запись
  `XYPLAN.DAT` + метаданных карты.

## Фаза 3 — Backend API

- [x] **T013** [US1] [FR-010..016] `web/backend/app.py`: workspace, список игр
  с превью, prepare/run с подтверждением.
- [x] **T014** [US2] [FR-017..019] `web/backend/app.py`: backup/list/restore.
- [x] **T015** [US4] [FR-030..036] `web/backend/app.py`: clients list/detail/
  link/unlink/autodetect/launch.
- [x] **T016** [US5] [FR-040..043] `web/backend/app.py`: master endpoint.
- [x] **T017** [US6] [FR-050..054] `web/backend/app.py`: map preview/generate.
- [x] **T018** [US1] [FR-011] `web/backend/app.py`: отдавать точки мини-карты
  (wrapped, без hidden).

## Фаза 4 — UI

- [x] **T019** [US7] [FR-001..003] `App.svelte`: горизонтальные вкладки,
  `localStorage`, общий layout.
- [x] **T020** [US1..2] `HostTab.svelte`: список, превью, ход, бэкапы.
- [x] **T021** [US3..4] `ClientTab.svelte`: список, связь, запуск.
- [x] **T022** [US5] `MasterTab.svelte`: создание вселенной.
- [x] **T023** [US6] `MapTab.svelte`: параметры, превью, генерация.
- [x] **T024** [US1] `lib/api.js`: новые вызовы и обработка 409.

## Фаза 5 — Тесты и Converge

- [x] **T025** [P] `tests/test_linking.py`.
- [x] **T026** [P] `tests/test_backup.py`.
- [x] **T027** [P] `tests/test_mapgen.py`.
- [x] **T028** `tests/test_web.py`: новые endpoint-ы.
- [x] **T029** `.venv/bin/python -m unittest discover -s tests` → OK.
- [x] **T030** `./scripts/verify.sh` → PASS.
- [x] **T031** Сверить код со `spec.md`, закрыть пробелы.
- [x] **T032** Обновить `STATUS.md` §0 и заархивировать спеку.
