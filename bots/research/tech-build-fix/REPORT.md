# Исправление построек на низком tech после пересоздания G1

## 1. Итог

* Причина новых Red Alert после пересоздания G1 -- **неверный ship list**:
  `vgap_bot/military.py` использовал встроенный каталог `tlist-original`,
  а G1 создана на **PLIST 3.2**. Не совпадали строки `truehull.dat`, tech,
  цены, число лучей/труб и масса корпусов, tech/цены двигателей, лучей и
  торпед.
* Исправлено: бот в рантайме читает пять `.DAT` из каталога игры
  (`hullspec.dat`, `truehull.dat`, `engspec.dat`, `beamspec.dat`,
  `torpspec.dat`) с откатом на встроенный список, если файлов нет.
* Дополнительно устранено смешивание апгрейда tech базы и постройки в одном
  ходу (приоритет у постройки, кредиты в cargo возвращаются).
* Повторный dry-run на новой G1: 3 хода подряд по всем 10 расам,
  `errors=0`, в `host.log` **0 предупреждений** (было 10 рас из 10 с
  Red Alert / Turn ignored / materialized).
* Тесты: новый `tests/test_bot_shiplist.py` -- 6 OK; `test_bot_military.py`
  -- 59 OK; весь набор -- 556 OK, 3 skipped.

## 2. Воспроизведение

Скопировал `games/G1` в `/tmp/opencode/techfix/games/G1` (и клиент в
`/tmp/opencode/techfix/client`), прогнал `python -m vgap_bot play` для рас
2..11 и один ход PHost. Предупреждения повторились один в один с
`/tmp/opencode/g1_dryrun`.

```
WARNING: Techlevel too low for newly built ship components at base 125!
WARNING: Player 2 trying to build a ship without engines on base 125!
WARNING: Invalid ship build order at base 125. Order canceled.
WARNING: 15 kt tritanium materialized on planet 125!
...
WARNING: player2.trn : Red Alert!
    Turn ignored.
```

## 3. Причина по расам

### 3.1 Расы 2, 8, 9, 11: неверный слот `truehull`

`own_race()` угадывает расу по корпусам кораблей из RST. У всех этих рас
стартовые корабли -- hull 98 (TAURUS). Во встроенном `RACE_HULLS` hull 98
есть только у рас 10 и 11, поэтому бот считал себя расой 10 (у расы 11
тай-брейк по месту игрока давал 11) и брал **чужую строку `truehull`**:

| Раса | `own_race` до | Заказан слот | Hull во встроенной строке | Реальный hull слота (PLIST) |
| ---- | ------------- | ------------ | ------------------------- | -------------------------- |
| 2 | 10 | 3 | 103 CYGNUS | 14 DEAD PARROT (tech 3, 2 двигателя) |
| 8 | 10 | 3 | 103 CYGNUS | 2 NOCTURNE (tech 2) |
| 9 | 10 | 3 | 103 CYGNUS | 84 PAWN BASESHIP |
| 11 | 11 | 3 | 103 CYGNUS | 42 LADY ROYALE (tech 5) |

Отсюда «Techlevel too low», «illegal torp number or type»,
«without engines» и отмена заказа. В TRN при этом уходили лучи/трубы,
которых у реального корпуса нет или которые выше tech базы.

### 3.2 Расы 3, 4, 5, 6, 7, 10: неверная цена -> недоплата

Слот был правдоподобным (обычно 1), но цена корпуса бралась из встроенного
списка. Пример для расы 3 (база 160, слот 1):

* реальный корпус PLIST: 59 SIRIUS CYBERNETICS FREIGHTER -- 75 mc,
  15 T / 25 D / 10 M, 1 двигатель;
* двигатель 1 Impulse Drive -- 2 mc, 1 T / 0 D / 1 M;
* итого PHost списывает 77 mc, 16 T, 25 D, 11 M;
* бот оплатил по встроенным данным 11 mc, 7 T, 3 D, 3 M;
* разница -- ровно **66 mc, 9 T, 22 D, 8 M**, то есть те самые
  «materialized» значения из `host.log`.

PHost строит корабль по реальным данным, видит, что заявленный cargo
меньше фактической стоимости, возвращает разницу на планету и помечает ход
RED. Для рас 8/9/11 к этому добавлялась отмена невалидного заказа.

## 4. Что исправлено

`vgap_bot/military.py`:

* `load_shiplist(directory)` -- читает `HULLSPEC.DAT`, `TRUEHULL.DAT`,
  `ENGSPEC.DAT`, `BEAMSPEC.DAT`, `TORPSPEC.DAT` и заменяет `HULLS`,
  `RACE_HULLS`, `ENGINES`, `BEAMS`, `TORPS`, `ENGINE_FUEL`, `BEAM_MASS`,
  `TORP_MASS`. Загрузка all-or-nothing: если хотя бы одного файла нет или
  он битый, остаётся встроенный стандартный список (нельзя смешивать
  корпуса одного списка с деталями другого).
* `shiplist_from(directory)` -- контекст: `PlayerBot.plan()` подхватывает
  каталог игры как `rst.path.parent` и всегда восстанавливает предыдущие
  таблицы (тесты и вложенные вызовы не загрязняются).
* Разбор форматов повторяет уже используемые загрузчики
  (`vgap_host/turnlog.py`, `bots/romulus/src/HULL.PAS`,
  `bots/romulus/src/parts.pas`): 60 байт на корпус, 40 байт на строку
  `truehull`, 66 байт на двигатель, 36 на луч; размер записи
  `torpspec.dat` определяется автоматически (38 или 47 байт).
* `plan_military()`: если экономика запланировала апгрейд tech базы, бот
  временно возвращает кредиты в cargo, планирует постройку по **текущему**
  tech, и восстанавливает апгрейд только для баз, где постройки не будет.
  Одна база больше не получает одновременно апгрейд tech и зависимый заказ.
* `_choose_build()` уже проверял tech корпуса по `Htech`, а деталей -- по
  `Etech/Wtech/Ttech`; теперь эти проверки работают на реальных данных
  PLIST. Если валидного корпуса нет, не пишется ни корпус, ни детали, ни
  cargo-оплата.

## 5. Было / стало

| Раса | Было (ход 1 -> 2) | Стало (3 хода, 2..11) |
| ---- | ----------------- | -------------------- |
| 2 | Techlevel too low x2, without engines, Invalid build, RED | чисто |
| 3 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 4 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 5 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 6 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 7 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 8 | Techlevel too low, illegal torp, Invalid build, materialized, RED | чисто |
| 9 | Techlevel too low, illegal torp, Invalid build, materialized, RED | чисто |
| 10 | 9 T / 22 D / 8 M / 66 mc materialized, RED | чисто |
| 11 | Techlevel too low, without engines, Invalid build, materialized, RED | чисто |

Проверка раннером `bots/tournament/run_g1_100.py --dry-run` на свежей копии
G1 (3 последовательных хода, `--no-vpa`): `errors=0`, `bot_ok=30`,
`bot_fail=0`. В `host.log` за это время нет ни `Red Alert`, ни
`Turn ignored`, ни `Invalid ship build`, ни `Techlevel too low`, ни
`materialized` по расам 2..11.

## 6. Тесты

* Новый `tests/test_bot_shiplist.py`:
  * загрузка реального G1-списка (слоты, цена/tech/масса корпуса, цена
    двигателя, цена пусковой трубы) и восстановление встроенных таблиц;
  * отсутствие файлов -> `False` и таблицы не меняются;
  * `shiplist_from` восстанавливает состояние после блока;
  * регрессия низкотехнологичной базы: нет одновременного апгрейда tech и
    постройки; все заказанные корпус/двигатель/луч/торпеда не выше текущего
    tech базы; если постройка недоступна, апгрейд tech сохраняется.
* `tests/test_bot_military.py` -- 59 OK (файл параллельно обновлён под новую
  G1; я его не ломал).
* Полный набор: 556 OK, 3 skipped.

## 7. Ограничения

* Загрузка списка all-or-nothing: каталог без любого из пяти `.DAT`
  использует встроенный стандартный список; частичного смешивания нет.
* Бот читает файлы из каталога, где лежит RST (в раннере это каталог игры).
  Если RST передан без пути или из каталога без `.DAT`, остаётся встроенный
  список.
* `torpspec.dat` бывает с записями 38 и 47 байт; размер определяется по
  правдоподобности имён/tech. Для G1 (38 байт) проверено.
* Стоимость пусковой трубы берётся как `costtube` (второе слово записи);
  трёхходовой прогон с постройкой торпедных кораблей (расы 7 и 10) прошёл
  без materialized, что подтверждает выбор.
* Один ход/одна постройка на базу и порядок команд (`0x2C..0x2F`, затем
  `0x35`, затем cargo) остаются прежними: они уже совместимы с PHost.
* `player1.trn` -- ход человека, не бота; в многоходовой песочнице он может
  дать «stale / Turn ignored». К расам 2..11 отношения не имеет; в финальной
  проверке файл убран из копии.
