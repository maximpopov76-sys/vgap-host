# XYPlan 1.13 — partial generated-map sets (2026-12-07)

Эти кейсы **не являются полными эталонами**. Они сохраняют всё, что реально получено и проверено, без достроения отсутствующих screenshot / `XYPLAN.DAT` / `HOMES.LST` / `.BMP`.

## Полнота

- `t02_spiral_default` в `reference/sets/` остаётся первым полным кейсом **кроме `.BMP`**: `.MAP` + `XYPLAN.DAT` + `HOMES.LST` + matching screenshot + settings, `.BMP` не снимался.
- `a0_random`, `a1_spiral`, `a2_circle`, `a3_star_clusters`, `a4_artificial`, `a5_branch`, `a6_domains`, `e1a_round_dance`: только raw `.MAP`, базовые header + 500 coordinates + type-specific trailer сохранены; matching `XYPLAN.DAT`, `HOMES.LST`, screenshot, `.BMP` для того же кейса отсутствуют; GUI Advanced/flags не подтверждены.
- `e1b_honeycomb`: matching raw `.MAP` base + `XYPLAN.DAT` + `HOMES.LST` + matching screenshot + saved type/ring/players; raw `.MAP` у `e1b.raw.map` имеет 6345 B из-за записи в неочищенный файл, поэтому **clean `.MAP` + exact trailer** не выделены; `.BMP`, explicit Advanced/flags check отсутствуют. Проверено offline: `XYPLAN.DAT` 500 записей ordered-match `.MAP` base; `HOMES.LST` match header+1; owner=0.
- `Cirrus` type8 и `Ripples` type9: кейсы не сохранены в этой серии.
- `Round dance` type11 `e1a_round_dance`: `.MAP`, в том числе type-specific trailer `[30,100]`, проверен; matching `XYPLAN.DAT`/screenshot не снимались. Ранее попытки `E1A`/`E1B` в controlled E1 имели сбои, и их не выдают за полные.
- Ранее снятые matching screenshots без matching `.MAP`/`XYPLAN.DAT` не смешиваются с этими кейсами.

## Что нужно для переноса функции в mapgen

Для каждой опции/типа/advanced-поля нужен чистый кейс:

1. `case.json`: Universe type, Ring size, Players, Adjust checksum, Mix up the numbers, viewer flags, **все Advanced options типа**; какие параметры менялись относительно дефолтов; исходные/результирующие значения.
2. `.MAP`, сохранённый XYPlan (`Save map`), raw + при необходимости clean; не обрезать type-specific trailer.
3. `XYPLAN.DAT`, `HOMES.LST`, `.BMP`, screenshot matching viewer с панелью настроек для того же generated map; убедиться, что `.MAP`, `.DAT`, `HOMES.LST`, screenshot от одного запуска.
4. Контрольные суммы ΣX/ΣY, `homes_1based`, min/max/center; при `Adjust checksum` — измеренные standard targets; при `Mix` вкл/выкл — diff `.MAP` + `XYPLAN.DAT` + `HOMES.LST`.
5. Отдельные вариации каждого флага и advanced-параметра от задокументированного дефолта; границы/auto-correction.
6. Решённый клавиатурный способ переключать checkboxes. Текущий E1 **не подтвердил пробел**; type-specific saved `.MAP`, если он есть, более надёжен для проверки результата, но для воспроизводимости нужна клавиатурная установка GUI.

## Формат `.MAP` (уточнено этой сессией)

- base `.MAP` = **32 B header + 500×(X,Y) u16 LE + optional type-specific trailer**; base ends at offset 2032.
- `[0]` = **bitmask** типа, не 1..11. Type N value = `1 << (N-1)`.
- type1 Random=1; type2 Spiral=2; type3 Circle=4; type4 Star clusters=8; type5 Artificial=16; type6 Branch=32; type7 Domains=64; type8 Cirrus=128; type9 Ripples=256; type10 Honeycomb=512; type11 Round dance=1024.
- `[1]=Ring size`, `[2]=Players`, `[3..13]=homes 0-based`, `[14]`, `[15]` = candidates Adjust/Mix, not independently verified.
- Advanced extra bytes, when present, are **trailer after points**, not longer header.
- Observed trailer lengths: Random 0; Spiral 0; Circle 6; Star clusters 6; Artificial 0; Branch 20; Domains 10; Round dance 4; Honeycomb type10 in matching `XYPLAN.DAT`+screenshot case, clean trailer length not proven from oversized raw `.MAP`. Type8/9 not observed.
- Circle trailer observed `[750,850,250]`; Star clusters `[5,20,100]`; Domains `[25,100,350,450,1]`; Round dance `[30,100]`; these match documented defaults in observed runs but were not independently varied. Branch raw 20 B preserved, not decoded. Honeycomb leading raw bytes after base include `b4 00 0a 00 90 01...`, not enough to prove full clean trailer.
