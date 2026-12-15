# Исправление невалидных заказов постройки кораблей в `vgap_bot`

## 1. Итог

* Причина Red Alert -- не PBP и не расхождение ship-list'а, а **неверная
  адресация заказов постройки в TRN**: бот писал *абсолютный id корпуса* там,
  где PHost/VPA ожидают *номер слота корпуса расы* (1..20 из `truehull.dat`),
  а в массивы частей склада писал *id детали как значение*, тогда как это
  массив `счётчиков по индексу id`.
* Исправлено в `vgap_bot/military.py`: слот корпуса, счётчики складов,
  проверка tech по каждому типу детали, повторное использование деталей со
  склада.
* Повторный dry-run G1 (полный раннер, с VPA): `errors=0`, в `host.log`
  **0 предупреждений** (было: Red Alert/Turn ignored у 7 рас из 10).
* Тесты: `tests/test_bot_military.py` -- 41 OK; весь набор -- 524 OK, 3 skipped.

## 2. Исходные предупреждения (dry-run до исправления)

Прогон `/tmp/opencode/g1_dryrun_runner2.log` (ход 4 -> 5, G1). У рас 2, 3, 5,
6, 8, 10, 11 PHost отбросил TRN:

| Раса | База | Заказан корпус | Реальный слот | Что писала TRN | Сообщения PHost |
| ---- | ---- | -------------- | ------------- | -------------- | --------------- |
| 2 | 82 | hull 24 (Serpent Escort) | 2 | `HH[1]=24`, build `cHl=24` | without hulls, Invalid ship build, YELLOW -> RED, Red Alert, Turn ignored |
| 3 | 95 | hull 27 (Swift Heart) | 2 | `HH[1]=27`, `cHl=27` | without hulls, Invalid ship build, YELLOW -> RED, Red Alert, Turn ignored |
| 5 | 214 | hull 44 (BR4 Gunship) | 3 | `HH[1]=44`, `cHl=44` | Techlevel too low x4, without hulls, Invalid ship build, Red Alert, Turn ignored |
| 6 | 273 | hull 57 (Watcher) | 3 | `HH[1]=57`, `cHl=57` | without hulls, Invalid ship build, YELLOW -> RED, Red Alert, Turn ignored |
| 8 | 328 | hull 71 (RU25 Gunboat) | 2 | `HH[1]=71`, `cHl=71` | Techlevel too low x2, without hulls, Invalid ship build, Red Alert, Turn ignored |
| 10 | 415 | hull 103 (Cygnus) | 3 | `HH[1]=103`, `cHl=103` | Techlevel too low x4, without hulls, Invalid ship build, Red Alert, Turn ignored |
| 11 | 483 | hull 103 (Cygnus) | 3 | `HH[1]=103`, `cHl=103` | Techlevel too low x4, without hulls, Invalid ship build, Red Alert, Turn ignored |

Пример (`/tmp/opencode/g1_dryrun_stdout2.log`, раса 10):

```
WARNING: Techlevel too low for newly built ship components at base 415!
WARNING: Player 10 trying to build a ship without hulls on base 415!
WARNING: Invalid ship build order at base 415. Order canceled.
WARNING: player10.trn : Red Alert!
    Turn ignored.
```

У рас 2, 3, 6 не было `Techlevel`, у 5, 8, 10, 11 -- было: это зависит от
того, какие id деталей попали в массивы склада (см. п. 3).

## 3. Причина

Формат TRN подтверждается исходниками VPA
(`/tmp/opencode/vpa-src/VPA/RST_TRN.PAS`, `BUILDING.PAS`, `VPADATA.PAS`):

* Запись базы (`BRec`): `EE: array[1..9]`, `HH: array[1..20]`,
  `WW,LL: array[1..10]` -- это **счётчики, индексированные id детали**
  (для корпусов -- номером слота в `truehull.dat` расы), а не список id.
* Заказ постройки `0x35`: `cHl,cEl,cWl,cWn,cTl,cTn,cBn`, где `cHl` -- тоже
  **номер слота** корпуса расы. VPA рисует заказ как
  `Hulls[RaceHull[myrace, cHl]]`.

`vgap_bot` же делал наоборот:

1. `hstore = [hull.id, 0, ...]` и `cHl = hull.id` вместо слота. Например, для
   расы 10 hull 103 лежит в слоте 3, а бот писал 103 в слот 1 и в заказ.
   PHost искал корпус в слоте 103, не находил его в Hstore слота 3 и писал
   `without hulls` / `Invalid ship build`.
2. `estore/bstore/tstore = [part_id, ...]` -- id деталей как значения. Для
   hull 103 бот писал `[1,1,1,1,0,...]` в beams и torps. PHost читает это как
   «1 beam1, 1 beam2, 1 beam3, 1 beam4»; tech у beam3/beam4 выше Wtech=1 ->
   `Techlevel too low` (4 сообщения: 2 по beams + 2 по torps). Для hull 44 --
   аналогично, для hull 71 -- 2 сообщения (beam3/beam4).
3. Проверка уже имеющихся деталей (`_count(store, id)`) тоже была неверной:
   считала совпадения значений, а не `store[id-1]`.

Почему у рас 1 и 4 «строилось»: их TRN писал не бот, а пользователь/VPA
(`games/G1/player1.trn`), т.е. корректные слоты. Для расы 1 hull 3 случайно
совпадает со слотом 3, что маскировало проблему.

## 4. Проверка гипотезы про ship-list

Встроенные таблицы `HULLS`/`RACE_HULLS` сравнены с `games/G1/*.dat`:

* `truehull.dat`: все 11 строк совпадают с `RACE_HULLS` (20 слотов, 0 --
  пустые);
* `hullspec.dat` (105 записей): tech, cost, T/D/M, engines -- **0
  расхождений** с `HULLS`;
* `engspec.dat`, `beamspec.dat`: расхождений нет;
* `torpspec.dat`: поле `cost` в `TORPS` -- это стоимость *трубы* (`tcost`),
  и она совпадает с DAT; отличается только стоимость самой торпеды, которая
  в заказе корабля не оплачивается.

То есть G1 фактически установлен на **исходный** VGA-лист: все пять DAT
(`truehull`, `hullspec`, `engspec`, `beamspec`, `torpspec`) побайтно
идентичны `shiplists/tlist-original/`, а имя игры `PLIST 3.2` вводит в
заблуждение -- каталог `shiplists/plist-32-std` содержит другие DAT
(DAEDALUS, APOLLO, ...). Для реального PLIST 3.2 встроенная таблица была бы
неверной -- см. ограничения.

## 5. Что изменено

`vgap_bot/military.py`:

* добавлен `hull_slot(race, hull_id)` -- 1-based слот в `truehull`;
* `HullBuild.hull_slot`; `build_commands` пишет в `0x35` слот, а не id;
* `_choose_build`:
  * корпус допускается только если он есть в слоте расы;
  * `hull.tech <= base.Htech`; engine/beam/torp выбираются через
    `_pick_component` с проверкой tech по соответствующему уровню
    (`Etech`/`Wtech`/`Ttech`) и предпочтением уже лежащих на складе деталей;
  * потребность считается как `store[id-1]` (или `Hstore[slot-1]`), а не
    поиском значения в массиве;
  * исходящие склады -- копия склада базы с увеличением нужного счётчика;
  * оплата -- полная стоимость недостающих hull/engine/beam/torp;
* удалены `_count`/`_store_with`.

`tests/test_bot_military.py`:

* `test_hull_parts_use_truehull_slot` -- hull 24 у расы 2 -> слот 2,
  `Hstore=[0,1,...]`, `0x35.params[0]==2`;
* `test_beam_and_torp_storage_hold_counts_not_ids` -- hull 103 у расы 10:
  счётчики 4 в `bstore[beam-1]`/`tstore[torp-1]`, а не id;
* `test_stored_parts_are_reused_not_reordered` -- готовые hull/engine/beams
  не заказываются повторно, стоимость 0;
* `test_hull_tech_above_base_is_skipped` -- Htech=0 -> постройки нет;
* `GameDataTests.test_builtin_tables_match_g1_dat_files` -- сверка
  встроенных таблиц с `games/G1/truehull.dat`/`hullspec.dat`.

## 6. Повторный dry-run

Полный раннер с VPA (games/ и clients/ не изменялись, работа на копии):

```bash
.venv/bin/python bots/tournament/run_g1_100.py --dry-run --turns 1 \
    --log /tmp/opencode/g1_dryrun_fixed_vpa.log
```

Результат: `bot_ok=10 bot_fail=0 vpa_ok=11 vpa_fail=0 errors=0`,
ход 4 -> 5. `host.log`: **0 строк с WARNING/Red Alert/Turn ignored/Invalid
ship build/without hulls/Techlevel**.

Построены корабли (RST после хода):

| Раса | Новый корпус |
| ---- | ------------ |
| 2 | 24 |
| 3 | 27 |
| 4 | 40 |
| 5 | 44 |
| 6 | 57 |
| 8 | 71 |
| 10 | 103 |
| 11 | 103 |
| 7, 9 | нет заказа (нет вооружённого корпуса с tech <= 1) |
| 1 | 3 (его TRN пишет пользователь, не бот) |

Дополнительно 5 ходов подряд с `--resume --no-vpa` (ходы 4 -> 9): `errors=0`
на каждом ходу. Единственное предупреждение в накопленном `host.log` после
первого хода -- `player1.trn is stale! Turn ignored` для расы 1: это
исходный пользовательский TRN, который устаревает после первого хода; к
ботам 2..11 отношения не имеет.

## 7. Тесты

```bash
.venv/bin/python -m unittest tests.test_bot_military -v   # 41 OK
.venv/bin/python -m unittest discover -s tests             # 524 OK, 3 skipped
```

## 8. Ограничения

1. Слот корпуса выбирается для расы `own_race(world)`, которая выводится из
   корпусов своих кораблей, а при отсутствии улик берётся номер игрока. В G1
   `PlayerRace = 1..11` и `MapTruehullByPlayerRace = No`, поэтому это верно.
   В игре, где место игрока не совпадает с расой, возможна ошибка.
2. Встроенный ship-list -- исходный VGA-лист, совпадающий с G1. Для реально
   другого листа (например, `shiplists/plist-32-std`) нужен динамический
   загрузчик `truehull.dat`/`hullspec.dat` (путь к каталогу листа), иначе
   бот снова будет заказывать чужие корпуса. В рамках этой задачи не
   требуется: G1 использует именно исходный лист.
3. PBP: если заказ уже стоит в очереди (`base.buildhull != 0`), планировщик
   его не трогает; очередь не отменяется и не перезаписывается. Проверено
   5 ходами.
