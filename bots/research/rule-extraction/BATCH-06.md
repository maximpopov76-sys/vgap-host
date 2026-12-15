# BATCH-06: извлечение правил из 10 баз VPA (финальная партия)

**Дата:** 2026-12-11. **Статус:** draft (правила не проверены игрой).
**Вход:** `/tmp/opencode/mp_bases/b06` (выбранные базы из распаковки коллекции
`/home/max/DOS_F/ARCHIV/BASES`, каталог только для чтения).
**Выход базы знаний:** `bots/rules/manifest.json`, `bots/rules/cards/`,
`bots/rules/SUMMARY.md`.

## Вход и отбор

После BATCH-05 в каталоге оставалось 18 путей: 10 уникальных экземпляров и 8
дубликатов по md5. BATCH-06 обработал все 10 уникальных и пропустил 8
дубликатов.

| Пропущенный дубликат | Совпадает с обработанной базой |
|---|---|
| `002_01NOV3-3.zip_/VPA3.DB` | `001_01NOV3-3.RAR_/VPA3.DB` |
| `020_DMB98_4.zip_/DMB98-4/VPA4.DB` | `019_DMB98_4.RAR_/DMB98-4/VPA4.DB` |
| `032_FOR_9.RAR_/VPA6_LOC.DB` | `024_DUEL569.RAR_/VPA6.DB` |
| `032_FOR_9.RAR_/VPA6_OSN.DB` | `105_UMUT_98.RAR_/VPA6.DB` |
| `047_GAME74.RAR_/GAME7/VPA2.DB` | `018_DMB98_2.RAR_/DMB98-2/VPA2.DB` |
| `057_GJ6_BH.ZIP_/VPA6.DB` | `056_GJ6_BH.RAR_/VPA6.DB` |
| `061_HH_798_4.ZIP_/VPA4.DB` | `019_DMB98_4.RAR_/DMB98-4/VPA4.DB` |
| `064_HHH97B_A.RAR_/VPA10.DB` | `063_hhh97b-a.rar_/HHH97B-A/VPA10.DB` |

`032_FOR_9.RAR_/VPA6_LOC.DB` и `VPA6_OSN.DB` не матчатся шаблоном
`VPA<n>.DB`, поэтому в отборе учитывались по md5, а не по имени.

| Раса | База (относительно `/tmp/opencode/mp_bases/b06`) | Ходов | Действий |
| ---:|---|---:|---:|
| 5 | `039_g05duel.rar_/VPA5.DB` | 43 | 4 646 |
| 5 | `076_K800ZUEV.RAR_/k800zuev/VPA5.DB` | 28 | 804 |
| 6 | `039_g05duel.rar_/VPA6.DB` | 43 | 4 269 |
| 6 | `024_DUEL569.RAR_/VPA6.DB` | 14 | 428 |
| 6 | `105_UMUT_98.RAR_/VPA6.DB` | 10 | 265 |
| 6 | `076_K800ZUEV.RAR_/k800zuev/VPA6.DB` | 3 | 227 |
| 7 | `013_CHYDRAM.RAR_/VPA7.DB` | 22 | 1 122 |
| 7 | `076_K800ZUEV.RAR_/k800zuev/VPA7.DB` | 1 | 0 |
| 11 | `013_CHYDRAM.RAR_/VPA11.DB` | 22 | 1 016 |
| 11 | `076_K800ZUEV.RAR_/k800zuev/VPA11.DB` | 2 | 91 |

Покрытие рас в партии: 5, 6, 7, 11; баз на расу: 5:2, 6:4, 7:2, 11:2.
Расы 1, 4, 8, 9 в этой партии не пополнялись (уже исчерпаны), расы 2, 3, 10
исчерпаны с прошлых партий.

## Числа партии

| Показатель | Значение |
|---|---:|
| Баз | 10 (0 ошибок; 0 с восстановлением) |
| Ходов | 188 |
| Действий | 12 868 |
| Решений игрока | 10 992 |
| Исходов/наблюдений | 1 876 |
| Ходов с действиями | 178 |
| Время нормализации | 1,5 с |
| Время извлечения правил | 41,7 с (до) / 39,8 с (после) / 0,5 с (партия) |

Топ действий партии: `move_ship` 2 586, `fuel_change` 2 236,
`build_factories` 1 485, `foreign_owner_change` 810, `build_defense` 742,
`unload_cargo` 649, `set_native_tax` 587, `build_mines` 481, `colonize` 476,
`lose_factories` 455, `load_cargo` 393, `build_ship` 355.

## Накопленное покрытие (каталог закрыт)

После слияния с BATCH-00…05 (105 баз): **115 баз, 6 384 хода,
860 929 действий** (из них 735 504 решения игрока, 125 425 исходов), все
11 рас. Число баз по расам: 1:10, 2:7, 3:8, 4:10, 5:14, 6:16, 7:12, 8:9,
9:10, 10:5, 11:14.

Из 123 найденных путей обработано 115; оставшиеся 8 — все дубликаты по md5
(таблица выше). **Уникальных необработанных VPA*.DB не осталось, каталог
закрыт.**

Карточки после слияния: 27 карт в 14 файлах, 843 правила (включая новый
`cluster-capture.json`).

## Новые паттерны

Сравнение полных списков паттернов (прогон с `--top 10000`) до и после
партии, по идентичности `(kind, phase, items)`:

- **+46** новых паттернов в общем срезе: 46 n-грамм и 0 ассоциаций;
  одна старая ассоциация (`base_captured -> build_ship`, mid) перестала
  проходить пороги, n-граммы не удалились.
- Сырые счётчики общего среза: 7 200 → 7 245 (6 252 → 6 298 n-граммы,
  948 → 947 ассоциаций).
- По расам прирост: раса 5 (+129), раса 6 (+103), раса 11 (+35), раса 7
  (+27); расы 1, 2, 3, 4, 8, 9, 10 — +0 (новых баз не было).
- Кластеры на накопленных данных: `aggressive` (37 партий), `capture` (5),
  `economic` (40), `economic-2` (33). Прошлое разбиение: `aggressive` (34),
  `aggressive-2` (2), `economic` (37), `economic-2` (32). Впервые появился
  кластер `capture`; ярлыки стилей снова перетасовались.

## Топ новых правил (draft)

Новых ассоциаций в накопленном срезе нет: все 20 ассоциаций, прошедших
пороги на базах партии, уже были в прошлой выборке. Поэтому топ-5 составлен
из новых n-грамм; у n-грамм нет confidence/lift, только вхождения и партии.

| # | n-грамма | Фаза | Вхождений | Партий |
|---|---|---|---:|---:|
| 1 | `base_tech_up -> build_mines -> build_factories` | late | 3 | 3 |
| 2 | `fuel_change -> build_factories -> build_defense` | mid | 3 | 3 |
| 3 | `build_ship -> build_ship -> base_tech_up` | late | 3 | 2 |
| 4 | `build_ship -> ship_acquired -> build_ship` | late | 3 | 2 |
| 5 | `set_build_queue -> build_defense -> move_ship` | late | 3 | 2 |

Сильнейшие ассоциации локально на базах партии (все уже были в накопленной
выборке, поэтому это не «новые» правила, а подтверждение старых):

| Когда | Тогда | Фаза | Вхождений | Партий | Confidence | Lift |
|---|---|---|---:|---:|---:|---:|
| `set_native_tax` | `set_tax` | late | 45 | 9 | 0.818 | 21.80 |
| `build_defense` | `set_tax` | late | 45 | 9 | 0.804 | 21.41 |
| `set_native_tax` | `build_mines` | late | 54 | 9 | 0.982 | 15.30 |
| `build_mines` | `set_native_tax` | late | 53 | 9 | 1.000 | 15.02 |
| `unload_cargo` | `build_defense` | late | 59 | 9 | 1.000 | 14.75 |

Все 20 ассоциаций партии имеют фазу `late`, antecedent rate 0.68–0.76 и
общие триггеры (`build_defense`, `set_native_tax`, `unload_cargo`,
`colonize`, `build_mines`). Редких триггеров (antecedent rate < 0.2) в этой
партии нет. Это co-occurrence действий внутри хода, а не причинные правила.

## Проблемы и оговорки

- **Нулевой прирост ассоциаций.** Партия добавила только n-граммы; ни одна
  новая ассоциация не прошла пороги. Сильнейшие ассоциации партии целиком
  late-фазные и опираются на частые триггеры, то есть подтверждают уже
  известное, а не открывают новое.
- Одна ассоциация удалена: `base_captured -> build_ship` (mid). Правила
  нестабильны между партиями.
- Одна база содержит всего один ход и даёт 0 действий:
  `076_K800ZUEV.RAR_/k800zuev/VPA7.DB`.
- В этой партии не потребовался `recover`: все 10 баз прочитались обычным
  строгим разбором, ошибок нормализации нет.
- Коллекция `DOS_F` только читалась. Полная распаковка лежит в
  `/tmp/opencode/vpadb/extract`; выбранные 10 баз скопированы оттуда в
  `/tmp/opencode/mp_bases/b06`, JSONL и прогоны правил — в
  `/tmp/opencode/rules-b06`.
- Раса определяется по имени `VPA<n>.DB`; содержимое баз отдельно не
  сверялось.
- Кластеризация стилей неустойчива: ярлыки меняются от партии к партии,
  поэтому в `cards/` остаются альтернативные карты прошлых разбиений.
- Инструменты `bots/tools/*` не изменялись. Изменены только
  `bots/rules/{manifest.json,SUMMARY.md,cards/}` и этот отчёт.

## Воспроизведение

```bash
# отбор, нормализация, сравнение и слияние
python3 /tmp/opencode/rules-b06/select.py
python3 /tmp/opencode/rules-b06/run_batch.py
# cumulative-before = 105 JSONL из /tmp/opencode/rules-b05/cumulative;
# cumulative = cumulative-before + 10 JSONL из /tmp/opencode/rules-b06/jsonl
python3 -m bots.tools.rule_extract /tmp/opencode/rules-b05/cumulative \
    --out-dir /tmp/opencode/rules-b06/full-prior --top 10000 --quiet
python3 -m bots.tools.rule_extract /tmp/opencode/rules-b05/cumulative \
    /tmp/opencode/rules-b06/jsonl \
    --out-dir /tmp/opencode/rules-b06/full-new --top 10000 --quiet
python3 -m bots.tools.rule_extract /tmp/opencode/rules-b06/jsonl \
    --out-dir /tmp/opencode/rules-b06/extract-batch --quiet
python3 /tmp/opencode/rules-b06/analyze.py
python3 /tmp/opencode/rules-b06/update_manifest.py
python3 bots/rules/merge_cards.py \
    /tmp/opencode/rules-b06/full-new/cards.json \
    --batch BATCH-06 --manifest bots/rules/manifest.json
```

`select.py` выполняет дедупликацию по md5 относительно `manifest.json` и
копирует 10 выбранных баз в `/tmp/opencode/mp_bases/b06`.
