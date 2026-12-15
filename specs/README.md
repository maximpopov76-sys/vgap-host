# Specs — активные материалы и архив

`specs/` следует процессу C-SDD (`PROCESS.md`). Здесь лежат только
шаблон, активные справочники и завершённые этапы в `archive/`.

## Активное

| Путь | Назначение |
|---|---|
| `_template/` | шаблон этапа: `spec.md`, `plan.md`, `tasks.md` |
| `dosf-index/` | индекс-база `/home/max/DOS_F` — первая точка поиска по VGA Planets (конституция, ст. 12) |

`specs/dosf-index/dosf-index.tsv` — дерево каталогов, файлов и содержимого
архивов DOS_F. Поиск: `rg -i "<имя>" specs/dosf-index/dosf-index.tsv`.
Перегенерация: `python3 scripts/index_dosf.py`.

## Архив

Завершённые этапы перенесены в `specs/archive/`; они сохранены для
истории и не являются источником правды о текущем поведении.

| Путь | Этап |
|---|---|
| `archive/m4-workspace/` | M4 — рабочее место хоста |
| `archive/m4.2-mapgen-xyplan/` | M4.2 — 11 типов XYPlan в продукте |
| `archive/m4.3-usability/` | M4.3 — юзабилити панели |
| `archive/m4.4-ui-tweaks/` | M4.4 — правки UI и установка VPA |
| `archive/m6-shiplists/` | M6 — сменные ship-list'ы (исследование, спека, отчёт импорта) |
| `archive/xyplan-dos/` | исследование DOS XYPlan 1.13 (паспорт, журнал) |

Историю этапов и сессий также см. в `../Archive.md`.

## Правило

- Новый этап начинается с `specs/<stage>/` по шаблону `_template/`.
- После завершения (`PROCESS.md` §4.9) спека переносится в
  `specs/archive/<stage>/`.
- Актуальное состояние фиксируется в `../STATUS.md`, а не в архивной спеке.
