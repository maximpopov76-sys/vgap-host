# bots/ — компьютерные игроки VGA Planets

Здесь собраны компьютерные игроки (AI-игроки) для VGA Planets 3, которые
используются как материал для разработки собственного бота.

## Основа

| Путь | Что | Источник |
|---|---|---|
| `romulus/` | Romulus — компьютерный игрок на Turbo Pascal 7 (~10.8k строк, 24 модуля) | https://github.com/Sparcie/Romulus (public domain) |

Romulus читает любые `RST` в каталоге, пишет `TRN` для найденных игроков,
хранит состояние в `ship?.rom` и `msgout.log`. Требует файлы данных VGA
Planets (`beamspec.dat`, `engspec.dat`, `torpspec.dat`, `hullspec.dat`,
`truehull.dat`, `xyplan.dat`, `fizz.bin`). Подробности — `romulus/README.md`.

## Референсные боты из DOS_F (только для идей)

Скопированы из `/home/max/DOS_F/BOTS` ради алгоритмов и приёмов; в сборку
не входят.

| Путь | Что | Источник |
|---|---|---|
| `dosf-reference/vpc/` | VPC — компьютерный игрок на C с полными исходниками (`vpc_play.c`, `vpc_move.c`, `vpc_plan.c`, `vpc_base.c`, `vpc_data.c`, `vpc_play.h`) | `DOS_F/BOTS/vpc/vpc_src.zip` |
| `dosf-reference/cplayer-basic/` | CPLAYER — BASIC-исходник `VPCPLAY.BAS` | `DOS_F/BOTS/Cplayer/cplay_b.zip` |

## Правила

- `bots/` — исследовательский материал, не runtime проекта. Не смешивать
  с `vgap_host/` и `web/`.
- Romulus — public domain. У референсных ботов лицензия неизвестна:
  использовать только как источник идей, не копировать код без проверки
  лицензии.
