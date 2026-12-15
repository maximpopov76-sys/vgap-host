# Лаборатория XYPlan 1.13 — файлы и запуск

Здесь лежат **наши** инструменты исследования. Сами бинарники XYPlan
(`XYPLAN.EXE`, `8PRO.FON`, `XYTITLE.BMP`) — сторонние, в репозиторий не
кладутся; их копирует `setup.sh` из локального архива.

## Файлы

| Файл | Что это |
|---|---|
| `setup.sh` | создаёт `/tmp/opencode/xyplan_lab`, копирует бинарники, пишет `dosbox.conf`, запускает DOSBox |
| `dosbox.conf` | конфиг DOSBox для лаборатории (`svga_s3`, `vmemsize=8`, `cycles=max`, `nosound`, `output=opengl`, `windowresolution=original`) |
| `cap.py` | **единственный правильный способ снять экран**: Xlib `GetImage` по id окна DOSBox. Окно находится лениво — `import` работает и при выключенном DOSBox |
| `xyp6.py` | драйвер v6: классификатор состояния UI + пошаговые примитивы + разбор `.MAP`/`XYPLAN.DAT`/`HOMES.LST` + автожурнал в `../RESEARCH_LOG.md` |
| `mk_case.py` | оформить уже собранный кейс: парсит `.MAP`/`dat`/`homes.lst` и пишет `case.json` (запускался без DOSBox) |
| `e1.py` | эксперимент E1 (не выполнен): зажатие радио на `Up×12`, слова флагов в `.MAP`, формат `XYPLAN.CFG`, переключение чекбоксов пробелом |
| `probe_taborder.py` | эксперимент, которым снят Tab-порядок диалога Options (выполнен, результат в журнале) |
| `probe_fields.py` | эксперимент по редактированию числовых полей (выполнен, результат в журнале) |
| `driver_scrot_deprecated.py` | прежний драйвер на `scrot` — **оставлен только как история**: `scrot -u` для окна DOSBox отдаёт устаревшие кадры, из-за чего вся прежняя автоматизация давала ложные «не реагирует» |

## Быстрый старт

```bash
bash specs/xyplan-dos/lab/setup.sh          # DOSBox с XYPlan, окно определится само
python3 -c "import sys; sys.path.insert(0,'/tmp/opencode/xyplan_lab'); import xyp6 as X; print(X.state())"
```

Полезное состояние (проверено): после запуска — `('splash', None)`; один
`Return` закрывает About и открывает **File** меню (`('menu','file',0)`).

## Правила автоматизации (иначе чтения экрана будут неверные)

1. **Одно воздействие за шаг** → пауза 2.5 с → снять экран → сверить состояние.
   Пачки клавиш DOSBox обрабатывает позже рывками.
2. Снимать экран **только** `cap.py` (Xlib), не `scrot`.
3. Мышь трогать **только** в viewer (кнопка выхода 480,465). В текстовом режиме
   мышь игнорируется полностью.
4. Беспроводная мышь: реальный клик — это **3 клика** (разбудить / захват
   DOSBox / сработать).
5. `Esc` безопасен **только внутри диалога** (Cancel). В открытом меню или на
   чистом столе он завершает XYPlan.
6. Меню-бар: `Left/Right` циклически переключают File↔Generator и всегда
   сбрасывают подсветку на 0-й пункт.

## Разбор артефактов (подтверждено)

```
<NAME>.MAP   = 2032 B base + optional type-specific trailer
               base: 32 B header + 500×(X,Y) u16 LE; points start at offset 32
               header: [type_bitmask, ring_size, players, 11×homes(0-based), w14, w15]
               type N value = 1 << (N-1); type_bitmask powers of two 1,2,4,...,1024
XYPLAN.DAT   = 3000 B: 500×(X, Y, owner) u16 LE, owner=0 (пишется экспортом)
HOMES.LST    = `Players` строк decimal 1-based, CRLF (= w3..w13 заголовка + 1)
Экспорт dat   создаёт ОБА файла сразу, диалога не спрашивает
```
