# Журнал исследования XYPlan 1.13 (хронология)

**Назначение:** пошаговая летопись того, **что / где / когда** делалось в DOSBox,
чтобы позже можно было проверить выводы и дополнить их.
Каждая запись — автоматически из драйвера `/tmp/opencode/xyplan_lab/xyp6.py`
(функция `log()`), либо вручную добавлена как «ЗАМЕЧАНИЕ».

Формат записи:

```
HH:MM:SS | <этап/эксперимент> | <действие> | результат (состояние экрана/файлы)
```

Состояния экрана: `splash / viewer / desktop / menu(file|generator, N) /
dialog(options|plain) / dos`. Читаются по пикселям окна DOSBox
(Xlib GetImage, см. «Инструменты»).

Как читать этот журнал:

- блоки `=== ЭКСПЕРИМЕНТ ... ===` — постановка задачи и вывод;
- строки `drift`/`ASSERT` — шаги, где автоматизация повела себя не так, как
  ожидалось (эти места подлежат первой проверке при доработке);
- раздел «ВЫВОДЫ, ПОДТВЕРЖДЁнные ЖУРНАЛОМ» — что доказано и каким прогоном.

---

## Инструменты и окружение (зафиксировано в этой сессии)

| Что | Где / как |
|---|---|
| Лаборатория | `/tmp/opencode/xyplan_lab/` (копия `XYPLAN.EXE 1.13`, `8PRO.FON`, `XYTITLE.BMP`, `XYPLAN.CFG`), конфиг `dosbox.conf`: `machine=svga_s3`, `vmemsize=8`, `cycles=max`, `nosound`, `output=opengl` |
| Драйвер | `xyp6.py` (шаги + классификатор состояния) + `cap.py` (снимки) |
| Снимки экрана | **только** Xlib `GetImage` по id окна DOSBox |
| Окно | текст = 640×400, графика = 640×480 (по размеру кадра различаются) |
| Артефакты кейса | `<stem>.MAP`, `XYPLAN.DAT`, `HOMES.LST`, `<stem>.BMP`, снимок viewer |

### ЗАМЕЧАНИЕ (важное, из этой сессии)

`scrot -u` для окна DOSBox отдаёт **устаревшие кадры** (окно рендерится через
OpenGL, композитный пиксмап обновляется не всегда). Из-за этого раньше
казалось, что «клавиши не работают». Снимок через Xlib `GetImage` — корректный;
все выводы ниже получены им.

---

## Хронология

### 20:00–20:15 — разбор формата `.MAP` и связей меню (сессия 2026-12-07)

20:00 | context | перечитаны `STATUS.md` §0, `PROCESS.md`, `passport.md`, `reference/exe_strings.txt`, док автора | задача: дополнить паспорт §10.2 и собрать наборы «настройки→карта»
20:01 | boot | запущен DOSBox (`dosbox -conf dosbox.conf`), окно `71303204`, заставка+About 640×480 | `shots/cur.png`
20:03 | UI | `Return` закрывает About → открывается **File** меню с подсветкой на 0-м пункте | `shots/main0.png`
20:04 | UI | `Left/Right` в меню-баре **циклически переключают File↔Generator и всегда сбрасывают подсветку на первый пункт** (About / Options) → **уточнение к паспорту §3.2 «меню запоминает последний пункт» — не верно** | `shots/right1.png`, `shots/t_left_from_file.png`
20:05 | UI | `Esc` при открытом меню (без диалога) ** завершает XYPlan** (подтверждено повторным срабатыванием) | DOSBox вернулась на `C:\>`
20:06 | UI | в диалоге Options: `Return` = Ok, `Down/Up` = выбор Universe type, даже когда визуально подсвечено числовое поле | `shots/opt_down1.png` (Random→Spiral)
20:07 | gen | Generator ▸ Generate & View (Spiral, ring 800, players 11) | `shots/view_spiral.png`: панель `Universe type: SPIRAL`, `Players quantity 11`, `Ring size 800`, график ~400 in formation / 0 free, `Scale 1/5`, `Image for export Scale 2/1`
20:08 | UI | выход из viewer мышью: кнопка (480,465), клик срабатывает только после «разбужения» беспроводной мыши и захвата DOSBox → **3 клика** (wake / grab / action) | после выхода: `menu(generator, 1)`
20:10 | file | File ▸ Save map… ▸ имя `t02` ▸ `Return` → **`T02.MAP` 2032 B**; `Not saved!` из статуса исчез | `shots/savemap_dialog.png`, `shots/after_save.png`
20:11 | file | File ▸ Export map to XYPLAN.DAT → пишет **сразу оба файла**: `XYPLAN.DAT` 3000 B + `HOMES.LST` 54 B, диалога нет; подсветка меню остаётся на пункте | `shots/after_export.png`
20:12 | parse | разобран `T02.MAP`: 32 B заголовок + 500×(X,Y) u16 LE. Заголовок: `[type=2, ring=800, players=11, 11 индексов родных миров (0-based), 0, 1]` | **формат `.MAP` закрыт** (был открытым в паспорте §8/§10.2.2)
20:12 | parse | `HOMES.LST` = те же 11 чисел, но **1-based**, построчно, CRLF: `282 475 250 330 473 271 251 63 440 403 252` | **формат `homes.lst` закрыт**
20:13 | check | координаты родных миров из `XYPLAN.DAT` по номерам из `homes.lst`: расстояние до центра (2000,2000) = 758…796 ly при `Ring size = 800` | подтверждена §7.2 трактовка «родные миры по кольцу радиуса Ring size»

### 20:15–20:55 — почему «не работала автоматизация»: две настоящие причины

20:20 | tool | первая версия классификатора состояния по пикселям (`xy.py`): `gfx/text`, номер подсвеченного пункта = `(центр зелёной полосы − 39.5)/16` | совпало с 10 известными кадрами
20:25 | drift | серии клавиш давали «нет реакции», а через 10–40 с экран менялся сам | **причина 1: DOSBox копировал synthetic-события в очередь и XYPlan съедал их пачкой** → правило: **одна клавиша → пауза → сверка состояния**
20:30 | drift | кадры одного и того же момента имели размер 640×400 и 640×480 поочерёдно | **причина 2: `scrot -u` отдаёт устаревший пиксмап окна DOSBox** (OpenGL-рендер) → переписано на Xlib `GetImage` (`cap.py`)
20:33 | tool | классификатор `xyp6.state()` на валидном кадре: `splash/viewer` (по высоте кадра), `dos`, `desktop`, `menu(which, idx)`, `dialog(options|plain)` | проверен на corpus из 17 кадров, расхождений нет
20:36 | UI | **мышь в текстовом режиме не работает вообще** — проверено на диалоге Options: клики по числовому полю и чекбоксам (3 клика) не дают ни одного изменения пикселей | подтверждение §11 паспорта
20:40 | UI | цифры с клавиатуры в диалоге Options **не заменяли** значение Ring size, пока фокус был на радио-группе | не ошибка программы — фокус!
20:44 | UI | обход Tab-цикла диалога Options (12 остановок) + «печатанье» цифр на каждой остановке, с замером пиксельной разницы: | **порядок фокуса: radio → Generator checks → Viewer checks → Ring size → Players → Ok → Advanced → Cancel → (radio)**
20:44 | UI | на остановке «Ring size»: ввод `123456` принят, `BackSpace` удаляет по символу (границы изменений 320→312→305), ввод `5` **заменяет** значение (было 800 → стало 5) | числовые поля: ввод с заменой, не конкатенация
20:45 | UI | на остановках Ok/Advanced/Cancel цифры и стрелки не дают эффекта; `Return` в диалоге = активировать Ok (→ `menu(generator,0)`) | как в §4 паспорта
20:50 | UI | `Escape` внутри Options = Cancel, возврат **в то меню, откуда диалог открыли** (Generator), а не на чистый стол | важно для восстановления после сбоя
20:52 | note | в паспорте §11 сказано «viewer закрывается кликом, а не Esc» — в этом прогоне Esc в viewer **не проверялся**; проверить отдельно (в меню без диалога Esc убивает программу) | НЕ ПОДТВЕРЖДЕНО

### 20:53–21:00 — остановка сессии (по просьбе пользователя)

20:54 | tool | рабочий драйвер и снимки зафиксированы в проекте: `lab/{cap.py,xyp6.py,e1.py,probe_taborder.py,probe_fields.py,setup.sh,README.md}`; прежний `driver.py` переименован в `driver_scrot_deprecated.py` | в `/tmp/opencode/xyplan_lab` те же копии
20:55 | run | эксперимент **E1 не запускался**: DOSBox остановлен (`pkill dosbox`), состояние лаборатории не «подвешено» | следующий прогон начинается с нуля через `setup.sh`
20:56 | audit | исправлено в коде: `options_state()` помечен как **неоткалиброванный** (инвертирует номер типа, путает чекбоксы под курсором); в докстринге `xyp6.py` снято утверждение «Space переключает чекбокс» — оно НЕ подтверждено | журнал теперь не содержит неподтверждённых фактов без пометки

### Точка останова: что уже известно и что делать дальше

**Уже закрыто этим прогоном (см. записи выше):**

1. Формат `.MAP` (заголовок 32 B + 500×(X,Y)) и `HOMES.LST` (1-based, CRLF) — было `[не исследован]` в паспорте §8.
2. Механика UI: Tab-порядок диалога Options, поведение числовых полей (замена, BackSpace), `Return`=Ok, `Esc`=Cancel→меню.
3. Две корневые причины прошлых сбоев автоматизации (очередь клавиш + устаревшие кадры `scrot`), найден надёжный способ снимка.
4. Подтверждено: мышь в тексте игнорируется; клик в viewer = 3 клика (wake/grab/action); меню сбрасывает подсветку на 0-й пункт.

**Открытое (первый приоритет завтра — это ровно §10.2 паспорта):**

| # | Вопрос | Как закрывать |
|---|---|---|
| 1 | Чем переключаются чекбоксы (Adjust checksum / Mix up / Viewer-флаги)? Ни `space` (key), ни `type " "`, ни `+`/`-`/`Page_Up` не дали эффекта в области скобок | E1 (готов) + перебор: `KP_*`, `Ctrl+…`, стрелки+`Enter`, клик по позиции «мышиный» режим? Истина — слова 15/16 в заголовке `.MAP` |
| 2 | Слова 15/16 заголовка `.MAP` = `adjust`/`mix`? (наблюдение: `(0,1)` при дефолтах adjust=выкл, mix=вкл) | E1 A/B/C/D |
| 3 | Формат `XYPLAN.CFG` (14 B: `02 00 02 00 01 80 01 80 00 00 01 00 01 00`) — позиции диалогов и/или флаги? Сравнить с флагом `Adjust` | E1 + diff CFG до/после |
| 4 | Зажимается ли радио на `Up×12` в пункт 1 (нужно для абсолютной установки типа без OCR) | E1 A (`hdr[0]==1`) |
| 5 | Header для типов с Advanced (3,4,6,7,9,10,11): длина > 2032? где лежат advanced-параметры? | прогон 11 типов, `hdr_len` из `read_map` |
| 6 | `Adjust checksum`: какие «стандартные» ΣX/ΣY получаются и чем отличаются от наблюдённых (998681/1002633, 994649/1011630) | кейсы adjust=вкл/выкл, один тип |
| 7 | `Mix up the numbers` = выкл: как меняется порядок записей и `HOMES.LST` | кейс mix=выкл |
| 8 | Esc в viewer (закрывает ли графический режим безопасно) | 1 шаг, проверить до того как полагаться на него |
| 9 | Эталонные наборы по всем 11 типам + флагам + advanced-вариантам, с `.MAP`/`DAT`/`homes.lst`/`BMP`/кадром viewer в `reference/sets/<case>/` | `collect.py` (написать поверх `xyp6`: кейс = набор настроек → артефакты + JSON-запись) |

**Как продолжить (порядок действий):**

```bash
cd /home/max/Coding/VPA/test_host
bash specs/xyplan-dos/lab/setup.sh                     # DOSBox + XYPlan, состояние ('splash', None)
cd /tmp/opencode/xyplan_lab && python3 e1.py           # закрыт вопросы 1-4 (пишет журнал сам)
# затем: прогон 11 типов с дефолтами (вопрос 5) -> наборы в reference/sets/,
# затем варианты флагов (6,7) и advanced (по одному на тип), потом правка паспорта §4-§9.
```

**Параметры прогона, чтобы не словить прежние грабли:** `STEP=2.5`, одна клавиша за
шаг, сверка `X.state()` после каждого шага, артефакты сохранять **уникальными**
именами кейсов (8.3, заглавные), после любого `ASSERT` — не «дожимать» клавиши,
а перезапустить DOSBox через `setup.sh` (состояние XYPlan переживает выход:
статус после рестарта показывает `Generated: <тип>`, поэтому всегда перепроверять
по файлу, а не по экрану).

### 21:05–21:25 — упаковка первого набора и правка документов (DOSBox не трогали)

21:07 | data | создан первый эталонный набор `reference/sets/t02_spiral_default/`: `t02_spiral.map` (2032 B), `t02_spiral.dat` (3000 B), `t02_spiral_homes.lst` (54 B), `viewer.png`, `dialog_options.png`, `case.json` | инструмент `lab/mk_case.py`, работает без DOSBox (только разбор файлов)
21:08 | check | `case.json` зафиксировал: заголовок `.MAP` = [2, 800, 11, 281, 474, 249, 329, 472, 270, 250, 62, 439, 402, 251, 0, 1]; ΣX=994 649, ΣY=1 011 630; центр (1989.3, 2023.3); radii родных миров 758…859 ly при Ring size 800 | **кольцо не строгое, разброс ±6%** — учесть при переносе в mapgen
21:10 | audit | найдено и исправлено: в `reference/` лежал `sample_xyplan.dat` из прежнего (scrot) прогона; его md5 (5595803a…) отличается от md5 достоверного экспорта этого кейса (e75d61a8…) | паспорт §2 и §8 теперь помечают старый образец: «формат подтверждает, как эталон не годится»
21:12 | docs | `passport.md`: §2 (снимки — Xlib, не scrot), §3.2 (меню сбрасывает подсветку; мышь в диалогах игнорируется), **новый §4.1** (Tab-цикл из 8 остановок; числовые поля — ввод с заменой + BackSpace посимвольно; Return=Ok; Esc=Cancel→меню; способ переключения чекбоксов — НЕ НАЙДЕН), §7.3 (обе пары сумм), §8 (форматы `.MAP` и `homes.lst` подтверждены, `.CFG` — нет; состояние переживает выход), §10.1/§10.2 (что закрыто + новый пункт 2a), §11 (обе корневые причины сбоев, 3 клика для беспроводной мыши, Esc)
21:18 | docs | `STATUS.md` §0: зависимости (нужны python3-xlib и python3-pil; scrot непригоден), §0.7 грабли переписаны, §0.8 (1 набор из ~25, дублирующие пункты убраны), §0.9 (новый порядок шагов: сначала E1), §0.10 (промпт читает и журнал, и `lab/README.md`), §2.2 (три конкретных пробела)
21:22 | state | DOSBox **остановлен**; лаборатория в `/tmp/opencode/xyplan_lab` не «протухла»: следующий запуск — `bash specs/xyplan-dos/lab/setup.sh`, известное стартовое состояние `('splash', None)`. E1 (`lab/e1.py`) **не запускался** — это первый шаг завтра

21:30 | audit | тесты офлайн-разбора нашли **два реальных бага драйвера**: (1) `xyp6.geo()` суммировал `np.uint16` → переполнение (ΣX выходило 11609 вместо 994649); (2) `Cap()` требовал окно DOSBox уже при `import` | исправлено в `lab/xyp6.py`, `lab/cap.py` (ленивый поиск окна + повтор при смене режима); `/tmp`-копия синхронизирована
21:33 | verify | офлайн-проверка классификатора на 6 размеченных кадрах: options0→dialog(options), view_spiral→viewer, ab_closed→menu(file,0), t_desk2→dos, savemap_dialog→dialog(plain), cur→splash; без DOSBox `state()` даёт понятную ошибку «запусти lab/setup.sh» | расхождений нет
21:34 | verify | разбор `T02.MAP`/`XYPLAN.DAT`/`HOMES.LST` совпал с `case.json`: ΣX=994649, ΣY=1011630, центр (1989.3, 2023.3), radii 758…859, owner во всех 500 записях = 0 | числа в журнале и в наборе согласованы
21:36 | check | тесты проекта после правки документов: `Ran 38 tests ... OK` (код приложения не менялся — только `docs` + `specs/xyplan-dos/`) | Definition of Done по §6 конституции в силе

**=== E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом ===**

21:19:53 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | start | CFG=[2, 2, 32769, 32769, 0, 1, 1] | состояние настроек до эксперимента
21:19:55 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 0)
21:19:58 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'generator', 0)
21:20:01 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'options')
21:20:08 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:20:11 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'generator', 0)
21:20:13 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'generator', 1)
21:20:18 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('viewer', None)
21:20:22 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('viewer', None)
21:20:27 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('viewer', None)
21:20:31 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('viewer', None)
21:20:36 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('menu', 'generator', 1)
21:20:39 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key alt+f | ('menu', 'generator', 1)
21:20:39 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | ASSERT | got ('menu', 'generator', 1), want (('menu', 'file', 0),) | drift

**=== E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом ===**

21:21:26 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | start | CFG=[2, 2, 32769, 32769, 0, 1, 1] | состояние настроек до эксперимента
21:21:28 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 0)
21:21:31 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'generator', 0)
21:21:33 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'options')
21:21:41 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:21:44 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'generator', 0)
21:21:46 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'generator', 1)
21:21:51 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('viewer', None)
21:21:56 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('menu', 'generator', 1)
21:21:58 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'file', 0)
21:21:59 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 1)
21:22:00 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 2)
21:22:03 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'plain')
21:22:03 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | ASSERT | got ('dialog', 'plain'), want (('menu', 'file', 2),) | drift

**=== E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом ===**

21:22:53 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | start | CFG=[2, 2, 32769, 32769, 0, 1, 1] | состояние настроек до эксперимента
21:22:55 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 0)
21:22:58 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'generator', 0)
21:23:00 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'options')
21:23:08 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:23:11 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'generator', 0)
21:23:13 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'generator', 1)
21:23:18 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('viewer', None)
21:23:22 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('menu', 'generator', 1)
21:23:25 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'file', 0)
21:23:26 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 1)
21:23:27 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 2)
21:23:30 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'plain')
21:23:36 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:23:39 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | type 'E1A' | ('dialog', 'plain')
21:23:42 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 2)
21:23:43 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 3)
21:23:44 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 4)
21:23:46 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 4)
21:23:46 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | CASE E1A type=1 toggles=[] | MAP 2036B hdr=[1024, 800, 11, 297, 341, 203, 74, 380, 255, 472, 66, 165, 18, 106, 0, 1, 1503, 2578] cfg=[2, 2, 32769, 32769, 0, 1, 1] sums=(995711,1000060)
21:23:49 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'generator', 0)
21:23:51 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'options')
21:23:59 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:24:02 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Tab | ('dialog', 'options')
21:24:04 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | type ' ' | ('dialog', 'options')
21:24:07 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'generator', 0)
21:24:10 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'generator', 1)
21:24:15 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('viewer', None)
21:24:19 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | click 480,465 x3 | ('menu', 'generator', 1)
21:24:22 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('menu', 'file', 0)
21:24:23 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 1)
21:24:24 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 2)
21:24:27 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('dialog', 'plain')
21:24:33 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:24:35 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | type 'E1B' | ('dialog', 'plain')
21:24:38 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 2)
21:24:40 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 3)
21:24:41 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Down | ('menu', 'file', 4)
21:24:43 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Return | ('menu', 'file', 4)
21:24:43 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | CASE E1B type=1 toggles=['adjust'] | MAP 6345B hdr=[] cfg=[2, 2, 32769, 32769, 0, 1, 1] sums=(15163179,14734821)
21:24:46 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | key Left | ('desktop', None)
21:24:46 | E1 — зажатие радио на Up×12, слова флагов в .MAP, содержимое XYPLAN.CFG, переключение чекбоксов пробелом | ASSERT | got ('desktop', None), want (('menu', 'generator', 0),) | drift
21:25:48 | - | key Return | ('menu', 'file', 0)
21:25:50 | - | key Left | ('menu', 'generator', 0)
21:25:53 | - | key Return | ('dialog', 'options')
21:26:01 | - | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:26:03 | - | key Return | ('menu', 'generator', 0)
21:26:06 | - | key Down | ('menu', 'generator', 1)
21:26:10 | - | key Return | ('viewer', None)
21:26:15 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:26:18 | - | key Left | ('menu', 'file', 0)
21:26:19 | - | key Down | ('menu', 'file', 1)
21:26:20 | - | key Down | ('menu', 'file', 2)
21:26:22 | - | key Return | ('dialog', 'plain')
21:27:11 | - | key Return | ('menu', 'file', 0)
21:27:14 | - | key Left | ('menu', 'generator', 0)
21:27:16 | - | key Return | ('dialog', 'options')
21:27:24 | - | keys Up Up Up Up Up Up Up Up Up Up Up Up (x12) | ('dialog', 'options')
21:27:26 | - | key Return | ('menu', 'generator', 0)
21:27:29 | - | key Down | ('menu', 'generator', 1)
21:27:33 | - | key Return | ('viewer', None)
21:27:38 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:27:41 | - | key Left | ('menu', 'file', 0)
21:27:42 | - | key Down | ('menu', 'file', 1)
21:27:43 | - | key Down | ('menu', 'file', 2)
21:27:46 | - | key Return | ('dialog', 'plain')
21:27:52 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:27:55 | - | type 'E1A' | ('dialog', 'plain')
21:27:58 | - | key Return | ('menu', 'file', 2)
21:29:00 | - | key Return | ('menu', 'file', 0)
21:29:03 | - | key Left | ('menu', 'generator', 0)
21:29:05 | - | key Return | ('dialog', 'options')
21:29:07 | - | key Up | ('dialog', 'options')
21:29:08 | - | key Up | ('dialog', 'options')
21:29:09 | - | key Up | ('dialog', 'options')
21:29:10 | - | key Up | ('dialog', 'options')
21:29:11 | - | key Up | ('dialog', 'options')
21:29:12 | - | key Up | ('dialog', 'options')
21:29:13 | - | key Up | ('dialog', 'options')
21:29:14 | - | key Up | ('dialog', 'options')
21:29:15 | - | key Up | ('dialog', 'options')
21:29:16 | - | key Up | ('dialog', 'options')
21:29:17 | - | key Up | ('dialog', 'options')
21:29:18 | - | key Up | ('dialog', 'options')
21:29:21 | - | key Return | ('menu', 'generator', 0)
21:29:23 | - | key Down | ('menu', 'generator', 1)
21:29:28 | - | key Return | ('viewer', None)
21:29:32 | - | click 480,465 x3 | ('viewer', None)
21:29:37 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:29:39 | - | key Left | ('menu', 'file', 0)
21:29:40 | - | key Down | ('menu', 'file', 1)
21:29:41 | - | key Down | ('menu', 'file', 2)
21:29:44 | - | key Return | ('dialog', 'plain')
21:29:50 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:29:53 | - | type 'E1A' | ('dialog', 'plain')
21:29:56 | - | key Return | ('menu', 'file', 2)
21:31:00 | - | key Return | ('menu', 'file', 0)
21:31:02 | - | key Left | ('menu', 'generator', 0)
21:31:05 | - | key Return | ('dialog', 'options')
21:31:06 | - | key Up | ('dialog', 'options')
21:31:07 | - | key Up | ('dialog', 'options')
21:31:08 | - | key Up | ('dialog', 'options')
21:31:09 | - | key Up | ('dialog', 'options')
21:31:10 | - | key Up | ('dialog', 'options')
21:31:11 | - | key Up | ('dialog', 'options')
21:31:13 | - | key Up | ('dialog', 'options')
21:31:14 | - | key Up | ('dialog', 'options')
21:31:15 | - | key Up | ('dialog', 'options')
21:31:16 | - | key Up | ('dialog', 'options')
21:31:17 | - | key Up | ('dialog', 'options')
21:31:18 | - | key Up | ('dialog', 'options')
21:31:19 | - | key Up | ('dialog', 'options')
21:31:20 | - | key Up | ('dialog', 'options')
21:31:21 | - | key Up | ('dialog', 'options')
21:34:55 | - | key Down | ('dialog', 'options')
21:35:19 | - | key Down | ('dialog', 'options')
21:35:38 | - | key Down | ('dialog', 'options')
21:35:54 | - | key Down | ('dialog', 'options')
21:36:10 | - | key Down | ('dialog', 'options')
21:36:52 | - | key Down | ('dialog', 'options')
21:37:57 | - | key Down | ('dialog', 'options')
21:38:05 | - | key Down | ('dialog', 'options')
21:38:12 | - | key Up | ('dialog', 'options')
21:38:13 | - | key Down | ('dialog', 'options')
21:38:39 | - | key Return | ('menu', 'file', 0)
21:38:42 | - | key Left | ('menu', 'generator', 0)
21:38:45 | - | key Return | ('dialog', 'options')
21:38:46 | - | key Down | ('dialog', 'options')
21:38:55 | - | key Up | ('dialog', 'options')
21:38:57 | - | key Down | ('dialog', 'options')
21:38:58 | - | key Down | ('dialog', 'options')
21:39:43 | - | key Return | ('menu', 'file', 0)
21:39:45 | - | key Left | ('menu', 'generator', 0)
21:39:48 | - | key Return | ('dialog', 'options')
21:40:52 | - | key Return | ('menu', 'file', 0)
21:40:55 | - | key Left | ('menu', 'generator', 0)
21:40:57 | - | key Return | ('dialog', 'options')
21:41:00 | - | key Return | ('menu', 'generator', 0)
21:41:02 | - | key Down | ('menu', 'generator', 1)
21:41:07 | - | key Return | ('viewer', None)
21:41:11 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:41:14 | - | key Left | ('menu', 'file', 0)
21:41:15 | - | key Down | ('menu', 'file', 1)
21:41:16 | - | key Down | ('menu', 'file', 2)
21:41:19 | - | key Return | ('dialog', 'plain')
21:41:25 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:41:28 | - | type 'A0' | ('dialog', 'plain')
21:41:31 | - | key Return | ('menu', 'file', 2)
21:41:33 | - | key Left | ('menu', 'generator', 0)
21:41:36 | - | key Return | ('dialog', 'options')
21:41:37 | - | key Down | ('dialog', 'options')
21:41:39 | - | key Return | ('menu', 'generator', 0)
21:41:42 | - | key Down | ('menu', 'generator', 1)
21:41:46 | - | key Return | ('viewer', None)
21:41:51 | - | click 480,465 x3 | ('viewer', None)
21:41:55 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:41:58 | - | key Left | ('menu', 'file', 0)
21:41:59 | - | key Down | ('menu', 'file', 1)
21:42:00 | - | key Down | ('menu', 'file', 2)
21:42:05 | - | key Return | ('dialog', 'plain')
21:42:11 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:42:14 | - | type 'A1' | ('dialog', 'plain')
21:42:17 | - | key Return | ('menu', 'file', 2)
21:42:19 | - | key Left | ('menu', 'generator', 0)
21:42:22 | - | key Return | ('dialog', 'options')
21:42:23 | - | key Down | ('dialog', 'options')
21:42:26 | - | key Return | ('menu', 'generator', 0)
21:42:28 | - | key Down | ('menu', 'generator', 1)
21:42:33 | - | key Return | ('viewer', None)
21:42:37 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:42:40 | - | key Left | ('menu', 'file', 0)
21:42:41 | - | key Down | ('menu', 'file', 1)
21:42:42 | - | key Down | ('menu', 'file', 2)
21:42:45 | - | key Return | ('dialog', 'plain')
21:42:51 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:42:54 | - | type 'A2' | ('dialog', 'plain')
21:42:57 | - | key Return | ('menu', 'file', 2)
21:42:59 | - | key Left | ('menu', 'generator', 0)
21:43:02 | - | key Return | ('dialog', 'options')
21:43:03 | - | key Down | ('dialog', 'options')
21:43:05 | - | key Return | ('menu', 'generator', 0)
21:43:08 | - | key Down | ('menu', 'generator', 1)
21:43:13 | - | key Return | ('viewer', None)
21:43:17 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:43:20 | - | key Left | ('menu', 'file', 0)
21:43:21 | - | key Down | ('menu', 'file', 1)
21:43:22 | - | key Down | ('menu', 'file', 2)
21:43:25 | - | key Return | ('dialog', 'plain')
21:43:31 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:43:33 | - | type 'A3' | ('dialog', 'plain')
21:43:36 | - | key Return | ('menu', 'file', 2)
21:43:39 | - | key Left | ('menu', 'generator', 0)
21:43:42 | - | key Return | ('dialog', 'options')
21:43:43 | - | key Down | ('dialog', 'options')
21:43:45 | - | key Return | ('menu', 'generator', 0)
21:43:48 | - | key Down | ('menu', 'generator', 1)
21:43:52 | - | key Return | ('viewer', None)
21:43:57 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:43:59 | - | key Left | ('menu', 'file', 0)
21:44:01 | - | key Down | ('menu', 'file', 1)
21:44:02 | - | key Down | ('menu', 'file', 2)
21:44:04 | - | key Return | ('dialog', 'plain')
21:44:10 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:44:13 | - | type 'A4' | ('dialog', 'plain')
21:44:16 | - | key Return | ('menu', 'file', 2)
21:44:19 | - | key Left | ('menu', 'generator', 0)
21:44:21 | - | key Return | ('dialog', 'options')
21:44:22 | - | key Down | ('dialog', 'options')
21:44:25 | - | key Return | ('menu', 'generator', 0)
21:44:27 | - | key Down | ('menu', 'generator', 1)
21:44:32 | - | key Return | ('viewer', None)
21:44:36 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:44:39 | - | key Left | ('menu', 'file', 0)
21:44:40 | - | key Down | ('menu', 'file', 1)
21:44:41 | - | key Down | ('menu', 'file', 2)
21:44:43 | - | key Return | ('dialog', 'plain')
21:44:49 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:44:52 | - | type 'A5' | ('dialog', 'plain')
21:44:55 | - | key Return | ('menu', 'file', 2)
21:44:58 | - | key Left | ('menu', 'generator', 0)
21:45:00 | - | key Return | ('dialog', 'options')
21:45:01 | - | key Down | ('dialog', 'options')
21:45:04 | - | key Return | ('menu', 'generator', 0)
21:45:06 | - | key Down | ('menu', 'generator', 1)
21:45:11 | - | key Return | ('viewer', None)
21:45:15 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:45:18 | - | key Left | ('menu', 'file', 0)
21:45:19 | - | key Down | ('menu', 'file', 1)
21:45:20 | - | key Down | ('menu', 'file', 2)
21:45:22 | - | key Return | ('dialog', 'plain')
21:45:28 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')
21:45:31 | - | type 'A6' | ('dialog', 'plain')
21:45:34 | - | key Return | ('menu', 'file', 2)
21:45:37 | - | key Left | ('menu', 'generator', 0)
21:45:39 | - | key Return | ('dialog', 'options')
21:45:40 | - | key Down | ('dialog', 'options')
21:45:43 | - | key Return | ('menu', 'generator', 0)
21:45:45 | - | key Down | ('menu', 'generator', 1)
21:45:50 | - | key Return | ('viewer', None)
21:45:54 | - | click 480,465 x3 | ('menu', 'generator', 1)
21:45:57 | - | key Left | ('menu', 'file', 0)
21:45:58 | - | key Down | ('menu', 'file', 1)
21:45:59 | - | key Down | ('menu', 'file', 2)
21:46:01 | - | key Return | ('dialog', 'plain')
21:46:07 | - | keys BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace BackSpace (x12) | ('dialog', 'plain')

### 21:46+ — фиксация полученных результатов сессии

- **E1 не закрыт.** Controlled E1 A/B/C/D не завершился. Проверка «переключение чекбоксов пробелом» **не подтверждена**. Ранние автостроки `CASE E1A/E1B`, напечатанные скриптом, нельзя считать доказательством флагов: `want_type` в `e1.py` был параметром скрипта, а не сверкой фактически выбранного типа; ранние разборы `E1A/E1B` могли использовать неверный offset для Advanced. Приоритет — бинарные артефакты + `XYPLAN.CFG`/сохранённые `.MAP`, а не некалиброванный `options_state()`.
- **Фактический type word `.MAP[0]`.** Не номер `1..11`, а **bitmask**: `1,2,4,8,16,32,64,128,256,512,1024`; type N value=`1 << (N-1)`. Подтверждены type1 Random=1, type2 Spiral=2, type11 Round dance=1024; остальная mapping — по порядку меню + сохранённым картам A0…A6. Перед переносом проверить независимо type8/9/10 clean cases.
- **Реальная `.MAP`-структура.** Base 32 B +500×(X,Y) u16 LE =2032 B + optional **trailer**, не «longer header». Points start offset 32. Advanced trailer observed:
  - type3 Circle `.MAP` 2038 B; trailer `[750,850,250]`.
  - type4 Star clusters `.MAP` 2038 B; trailer `[5,20,100]`.
  - type6 Branch `.MAP` 2052 B; trailer raw 20 B `02 00 00 00 00 00 00 00 26 40 00 00 00 00 00 00 3e 40 f4 01`; fields not decoded.
  - type7 Domains `.MAP` 2042 B; trailer `[25,100,350,450,1]`.
  - type11 Round dance `.MAP` 2036 B; trailer `[30,100]`.
  - type10 Honeycomb matching generated base + `XYPLAN.DAT` + `HOMES.LST` + screenshot; raw saved `.MAP` len6345 B in non-clean pre-existing file; actual clean trailer len/fields not proven. First raw bytes after base begin `b4 00 0a 00 90 01 7b 00...`; don't treat them as decoded.
  - type5 Artificial `.MAP` 2032 B; no trailer. type1/type2 no trailer. type8/9 not reached.
- **Circle/clusters/Domains/Round dance trailer values.** Observed `[750,850,250]`, `[5,20,100]`, `[25,100,350,450,1]`, `[30,100]`, consistent with documented defaults; **not independently varied**, field names/order marked inferred from author docs until variation checks.
- **Generated partial sets.** `specs/xyplan-dos/reference/sets_partial/`. Saved raw `.MAP`: `a0_random` type1, `a1_spiral` type2, `a2_circle` type3, `a3_star_clusters` type4, `a4_artificial` type5, `a5_branch` type6, `a6_domains` type7, `e1a_round_dance` type11; `e1b_honeycomb` type10. Settings known from saved `.MAP`: ring=800, players=11, saved `w14/w15`, type. Screenshot/`XYPLAN.DAT`/`HOMES.LST`/`.BMP` mostly absent. Nothing reconstructed as original XYPlan output.
- **Matching Honeycomb verification.** `e1b_honeycomb`: `XYPLAN.DAT` 3000 B; all 500 `(X,Y)` ordered-match raw `.MAP` base; `owner=0`; `HOMES.LST` 11 CRLF 1-based lines match `.MAP[3..13]+1`; matching viewer screenshot `viewer.png` exists; type10, ring=800, players=11; saved `w14=1,w15=1`; ΣX=998681; ΣY=1002633; center=(1997.36,2005.27); `XYPLAN.DAT` + `HOMES.LST` + screenshot + saved `.MAP` base captured. `.BMP`, clean `.MAP`, explicit Advanced/flags check still missing.
- **Round dance E1A correction.** A separate verified test shows E1A `.MAP` type=1024 (Round dance), not type1; `E1A` failed inside controlled E1 because type rewind had not selected Random. `E1B` `.MAP` type=512 (Honeycomb), not type1 with Adjust toggled; any inference about Adjust from E1B header is invalid.
- **Driver fixes.** `file_item()` menu opening uses `Left`, not unsupported `Alt+F`; `Save map` expects `dialog(plain)`, not immediate menu return. `xyp6.read_map()` corrected for Advanced trailer; `mk_case.py::read_map()` corrected base + trailer reading. E1 script itself not repaired for checkbox state; no full rerun after stop.
- **DOSBox stopped.** No proprietary XYPlan binaries copied into repo; no `games/` touched.

---

## 2026-12-08 — разбор корпуса `XYPlan3.13/` и прототипы генераторов

Сессия без DOSBox: работали только с файлами корпуса и снимками диалогов.

### Закрытые вопросы

1. **DAT ↔ BMP (главный блокер §13.1) — решён.**
   Проекция поля `[1000,3000]²` в 100×100, 20 ly/пиксель, Y вверх:
   `col = floor((X-1000)/20)`, `row = 100 - floor((Y-1000)/20)`.
   Проверено на всех 11 парах: 0 расхождений, кроме постоянного пикселя
   `(row 99, col 0)` в 9 из 11 файлов (типы 2 и 8 его не содержат).
   Найден артефакт сериализации последнего байта строки: столбцы 96–99
   пишутся в биты 4..1 байта 12 (`byte12 = correct >> 3`), поэтому столбцы
   96–98 в картинке всегда пустые, а столбец 96 виден как 99.
   Палитра во всех BMP: `0 = чёрный`, `1 = белый` (точки белые на чёрном).

2. **Опции из снимков — распознаны** (7 Advanced-диалогов + главный диалог).
   Расхождения с документацией: Ripples external radius = **800** (не 900),
   Honeycomb minimal distance = **400** (не 100).

3. **Контрольные суммы.** `ΣX=998681`, `ΣY=1002633` во всех 11 файлах →
   `Adjust checksum` в корпусе был включён (на снимках диалога галка снята,
   снимки сделаны до генерации). Механизм: сдвиг всей карты + зажим
   вышедших за поле планет в `[1001..2999]` (измерено по кольцу домов
   Round dance, надписи Artificial, кольцу Circle).

4. **Правило родных миров — подтверждено на `.MAP` прежнего корпуса.**
   Родной мир = ближайшая существующая планета к геометрической точке
   (не двигается). Для типов 1–6 совпадение в 8–11 случаях из 11.
   Round dance — дома точно в геометрических точках (отклонение ≤ 1 ly).
   Domains — ближайшая планета к центру домена. Honeycomb — планеты на
   стенках сот с минимальным попарным расстоянием `Minimal distance`.

5. **Законы построения всех 11 типов восстановлены** (паспорт §14.5),
   включая: один рукав Spiral (4.5–5 витков, pitch ≈ 205–217 ly/виток);
   растровый шрифт Artificial (пиксель 30 ly, 91 точка); 100 одинаковых
   штампов Cirrus с точным глифом; гексагональная решётка Honeycomb
   (сторона 180, поворот 10°, отбор вершин `(k−m) mod 3 ≠ 0`).

6. **Трейлер `.MAP` типа 6 (Branch) декодирован:**
   `u32 angle_multiple`, `double branches_quantity`, `double branch_angle`,
   `u16 planets_per_branches` (20 байт).

### Прототипы

В `XYPlan3.13/<N>/` созданы: `TASK.md` (ТЗ), `gen_<тип>.py`,
`generated_<ts>.dat`, `<тип>_<ts>.png`, `REPORT.md`. Общие правила —
`XYPlan3.13/_COMMON.md`. Работа велась в режиме оркестрации
(`PROCESS.md` §8): ТЗ писал основной агент, код — субагенты модели
`opencode-go/subq-savant-1.4-free`.

Проверка оркестратором: все 11 DAT — 3000 байт, 500 уникальных точек,
суммы `998681/1002633`, PNG побитово соответствуют своим DAT.
По итогам проверки исправлены два дефекта **в ТЗ**:
- Spiral: поперечный разброс руки делается по радиусу, а не по углу
  (угловой шум смещал планеты вдоль руки: ширина ≈2 ly вместо ≈20);
- Branch: поперечный разброс одиночным `U[−45,45]` (сумма двух давала
  sd 36.7 вместо эталонных ≈26.7).

### Осталось открытым

- пиксель `(row 99, col 0)` в 9 из 11 эталонных BMP;
- правило выбора стартового угла `phase` (в двух прогонах Round dance
  он совпал: 18.6°);
- зависимость параметров Spiral/Branch от `Ring size`/`players`
  (в корпусе все прогоны с ring=800, players=11);
- смысл `Angle multiple` (фактически поворот луча = angle × multiple);
- распределение свободных планет при `Exclude case planets into domains`.
