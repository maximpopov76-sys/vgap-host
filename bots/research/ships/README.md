# Каталог кораблей ship-list'а

Полное описание всех 105 корпусов games/G1 для блока принятия решений бота.

## Файлы

| Файл | Что внутри |
|---|---|
| `SHIP-CATALOG.jsonl` | 105 записей, по одной на корпус (id 1..105, без пропусков) |
| `part1.jsonl` / `part1.md` | корпуса 1–53 |
| `part2.jsonl` / `part2.md` | корпуса 54–105 |

## Поля записи

```json
{
  "hull": 105,
  "name": "MERLIN ALCHEMY",
  "races": [1],
  "tech": {"hull": 8, "engine": 6},
  "cost": {"mc": 830, "T": 200, "D": 100, "M": 150},
  "stats": {"mass": 170, "cargo": 400, "bays": 0, "torps": 0, "beams": 4, "engines": 1},
  "special": ["alchemy"],
  "role": "utility",
  "sphere": "Основа экономики: перерабатывает суплаи в минералы...",
  "decision_hints": ["строить один на кластер", "..."]
}
```

- `special` — функции корпуса (alchemy, refinery, terraform, cloak, advanced
  cloak, anti-cloak, bioscan, glory device, imperial assault, hyperdrive,
  chunneling, ramscoop, advanced refinery и т.п.).
- `role` — warship / carrier / freighter / colony / tanker / minelayer /
  sweeper / utility / special.
- `sphere` — зачем корабль и как его применять.
- `decision_hints` — что бот должен учитывать при выборе.

## Все ship-list'ы

Каталог расширен на все 25 списков: `BY-SHIPLIST.md` (сводка отличий),
`HULL-FUNCTIONS.md`/`.json` (канонический справочник функций корпусов),
`by-shiplist/<name>.jsonl` (каталог по каждому списку). Генератор:
`bots/tools/catalog_ships.py`.

## Важные оговорки

- Спец-функции в PHost привязаны к **номеру корпуса**: в кастомном ship-list'е
  возможны «наследства» от стандартных корпусов. Такие места помечены в
  отчётах как «требует проверки».
- Статы взяты из `games/G1/*.dat` на момент генерации каталога. Для другого
  ship-list'а каталог нужно перегенерировать.
- Каталог описывает возможности, а не готовую политику: решение принимает
  `StrategyProfile` + планировщики.

## Ключевые спец-корабли

- **105 Merlin** — alchemy (supplies → минералы), основа экономики.
- **104 Miraculix** — refinery (минералы/supplies → топливо).
- **97 Rising Star** — advanced refinery без supplies.
- **56 Firecloud / 96 Cobol / 97** и др. — chunneling, ramscoop, bioscan.
- **69 / 91** — imperial assault (захват планеты десантом).
- **51 Heart of Gold** и 77/87/93 — hyperdrive.
- **29/31** — advanced cloak; **39/41** — glory device.
- **3/8** — терраформинг heat/cool; **48** — cloak (Birds).
