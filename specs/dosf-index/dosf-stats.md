# Статистика индекса DOS_F

- Корень: `/home/max/DOS_F`
- Скрипт: `scripts/index_dosf.py` (запускайте его для перегенерации)
- Источник только читается; архивы не распаковываются.

## Итоги

| Показатель | Значение |
|---|---:|
| Каталогов | 447 |
| Файлов на диске | 8220 |
| Архивов | 2216 |
| Записей внутри архивов | 34819 |
| Всего строк в `dosf-index.tsv` | 43486 |
| Размер файлов на диске | 937.7 MiB (983258057 B) |
| Суммарный размер записей архивов | 1.9 GiB (2087488326 B) |
| Архивов с ошибками листинга | 8 |
| Архивов без проиндексированных записей | 0 |
| Ошибок обхода диска | 0 |

## Форматы архивов

| Формат | Архивов |
|---|---:|
| ZIP | 1475 |
| RAR | 589 |
| ARJ | 76 |
| JAR | 70 |
| TGZ | 6 |

## Суммарный размер по расширениям (top-30)

Учитываются файлы на диске и записи внутри архивов; размер для
`archive-member` — исходный (не сжатый) размер из листинга.

| Расширение | Записей | Суммарный размер |
|---|---:|---:|
| `db` | 266 | 788.8 MiB |
| `exe` | 2548 | 315.0 MiB |
| `rar` | 597 | 278.3 MiB |
| `zip` | 1564 | 278.3 MiB |
| `jdt` | 26 | 269.7 MiB |
| `(none)` | 1429 | 178.9 MiB |
| `deb` | 2 | 116.9 MiB |
| `pas` | 2502 | 71.3 MiB |
| `pln` | 165 | 52.2 MiB |
| `jhr` | 26 | 42.5 MiB |
| `tpu` | 1056 | 38.6 MiB |
| `txt` | 3126 | 36.6 MiB |
| `tpp` | 840 | 34.2 MiB |
| `rst` | 517 | 30.5 MiB |
| `hst` | 711 | 28.4 MiB |
| `htm` | 1387 | 25.2 MiB |
| `html` | 874 | 24.8 MiB |
| `map` | 95 | 23.8 MiB |
| `jar` | 214 | 22.4 MiB |
| `ovr` | 75 | 21.9 MiB |
| `dat` | 3933 | 21.4 MiB |
| `doc` | 832 | 20.4 MiB |
| `arj` | 80 | 14.0 MiB |
| `class` | 4424 | 11.9 MiB |
| `rus` | 275 | 11.6 MiB |
| `res` | 47 | 10.0 MiB |
| `hlp` | 403 | 9.8 MiB |
| `gif` | 2380 | 9.0 MiB |
| `bmp` | 358 | 8.5 MiB |
| `hhh` | 231 | 7.6 MiB |

## Архивы с ошибками

- `/home/max/DOS_F/ARCHIV/BASES/REPORTS/G9TXT.RAR` — 7z: Headers Error
- `/home/max/DOS_F/ARCHIV/BASES/REPORTS/HHH11.RAR` — 7z: Headers Error
- `/home/max/DOS_F/ARCHIV/BASES/REPORTS/HHHDMB.RAR` — 7z: Headers Error
- `/home/max/DOS_F/BOTS/vpc/vpc_play.rar` — 7z: Unexpected end of archive
- `/home/max/DOS_F/need2see/!VGAP.DST/BASES/REPORTS/~G9TXT.RAR` — 7z: Headers Error
- `/home/max/DOS_F/need2see/!VGAP.DST/BASES/REPORTS/~HHH11~1.RAR` — 7z: Headers Error
- `/home/max/DOS_F/need2see/!VGAP.DST/BASES/REPORTS/~HHHDMB.RAR` — 7z: Headers Error
- `/home/max/DOS_F/need2see/!VGAP.DST/cplayers/vpc/vpc_play.rar` — 7z: Unexpected end of archive
