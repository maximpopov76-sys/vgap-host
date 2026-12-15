"""Build a ship catalog for every ship list in ``shiplists/``.

For each list the tool

* loads the five ``.DAT`` files with :func:`vgap_bot.military.load_shiplist`
  (hulls, components, truehull race slots);
* parses the hull-function configuration (``HULLFUNC.TXT``, or the
  ``%hullfunc`` section of ``SHIPLIST.TXT`` when no ``HULLFUNC.TXT`` exists),
  honouring ``Initialize = Default`` and expanding ``Hull = *``;
* merges the result with the PHost default functions from
  ``vpa.src/CC/HULLFUNC.PAS``;
* maps function ids to the names/titles of ``HULLFUNC.INC``/``HULLFUNC.PAS``;
* writes one JSONL file per list under ``bots/research/ships/by-shiplist/``.

It also writes the canonical function reference
``bots/research/ships/HULL-FUNCTIONS.md`` / ``.json`` and the cross-list
summary ``bots/research/ships/BY-SHIPLIST.md``.

Everything is read-only outside ``bots/research/ships/``; only the standard
library and the existing ``vgap_bot`` package are used.

CLI examples::

    python bots/tools/catalog_ships.py
    python bots/tools/catalog_ships.py --only plist-32-work
    python bots/tools/catalog_ships.py --verify plist-32-work --verify plist-24
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve()
PROJECT_ROOT = _HERE.parents[2]
SHIPLISTS_DIR = PROJECT_ROOT / "shiplists"
RESEARCH_DIR = PROJECT_ROOT / "bots" / "research" / "ships"
OUTPUT_DIR = RESEARCH_DIR / "by-shiplist"
OLD_CATALOG = RESEARCH_DIR / "SHIP-CATALOG.jsonl"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from vgap_bot import military  # noqa: E402

# ---------------------------------------------------------------------------
# Hull-function model (mirrors vpa.src/CC/HULLFUNC.PAS)
# ---------------------------------------------------------------------------
ALL_LEVELS = (1 << 11) - 1
ALL_PLAYERS = (1 << 12) - 2
NUM_RACES = 11

#: Short canonical names, same spelling as the ``SPC_*`` constants.
FUNC_NAMES: dict[int, str] = {
    0: "Alchemy",
    1: "Refinery",
    2: "AdvancedRefinery",
    3: "HeatsTo50",
    4: "CoolsTo50",
    5: "HeatsTo100",
    6: "Hyperdrive",
    7: "Gravitonic",
    8: "ScansAllWormholes",
    9: "Gambling",
    10: "AntiCloak",
    11: "ImperialAssault",
    12: "Chunneling",
    13: "Ramscoop",
    14: "FullBioscan",
    15: "AdvancedCloak",
    16: "Cloak",
    17: "Bioscan",
    18: "GloryDeviceLow",
    19: "GloryDeviceHigh",
    20: "Unclonable",
    21: "CloneOnce",
    22: "Ungiveable",
    23: "GiveOnce",
    24: "Level2Tow",
    25: "Tow",
    26: "ChunnelSelf",
    27: "ChunnelOthers",
    28: "ChunnelTarget",
    29: "PlanetImmunity",
    30: "OreCondenser",
    31: "Boarding",
    32: "AntiCloakImmunity",
    33: "Academy",
    34: "Repairs",
    35: "FullWeaponry",
    36: "HardenedEngines",
    37: "Commander",
    38: "IonShield",
    39: "HardenedCloak",
    40: "AdvancedAntiCloak",
}

#: Titles from HULLFUNC.INC (index = function id).  The degree signs of the
#: original are replaced by plain ``F``.
FUNC_TITLES: dict[int, str] = {
    0: "Alchemy: 9 Supplies -> 1 Tri + 1 Dur + 1 Mol",
    1: "Alchemy: 1 Mineral + 1 Supply -> 1 Fuel",
    2: "Alchemy: 1 Mineral -> 1 Fuel",
    3: "Heats planets to 50F",
    4: "Cools planets to 50F",
    5: "Heats planets to 100F",
    6: "Experimental Hyperdrive",
    7: "Gravitonic Accelerators",
    8: "Scans all wormholes in range",
    9: "Gambling",
    10: "De-cloaking Tachyon field",
    11: "Imperial Assault",
    12: "Chunneling",
    13: "Ramscoop",
    14: "Bioscanner (100% chance)",
    15: "Advanced Cloaking Device",
    16: "Cloaking Device",
    17: "Bioscanner (20% chance)",
    18: "Glory Device (10% to own units)",
    19: "Glory Device (20% to own units)",
    20: "Unclonable",
    21: "Clonable once",
    22: "Ungiveable",
    23: "Giveable once",
    24: "Level 2 Tractor Beam",
    25: "Tractor Beam",
    26: "Chunneling: chunnels itself",
    27: "Chunneling: chunnels others",
    28: "Chunneling: chunnel target",
    29: "Immune to attacking planets",
    30: "Ore condenser",
    31: "Boarding",
    32: "Immune to Anti-Cloak ships",
    33: "Crew Academy",
    34: "Can repair other ships",
    35: "Full weaponry even if damaged",
    36: "Hardened engines",
    37: "Commander",
    38: "Ion shield",
    39: "Hardened cloaking device",
    40: "Advanced de-cloaking Tachyon field",
}


@dataclass(frozen=True)
class FuncInfo:
    """Human documentation of one hull function."""

    sphere: str
    summary: str
    description: str
    hints: tuple[str, ...]
    verify: bool = False


#: Canonical description of every function id (0..40).
FUNC_INFO: dict[int, FuncInfo] = {
    0: FuncInfo(
        "экономика",
        "9 суплаев -> 1 Tri + 1 Dur + 1 Mol.",
        "Экономическая функция: перерабатывает суплаи в три минерала. "
        "Это передвижной завод, который превращает избыток суплаев в "
        "дефицитные минералы.",
        (
            "Строить 1 на экономический кластер, где много суплаев.",
            "Держать в безопасном тылу: это не боевой корабль.",
            "Не отправлять в бой, пока не выработаны суплаи.",
        ),
    ),
    1: FuncInfo(
        "экономика",
        "Минералы (+ суплаи) -> топливо.",
        "Топливная функция: по формулировке PHost 1 минерал и 1 суплай "
        "дают 1 kt топлива. Позволяет заправлять флот без топливной базы "
        "ценой минералов.",
        (
            "Держать рядом с флотом или базой, где нужно топливо.",
            "Следить за запасом минералов: функция их съедает.",
            "Пара с Alchemy замыкает цикл суплаи -> минералы -> топливо.",
        ),
    ),
    2: FuncInfo(
        "экономика",
        "Минералы -> топливо без суплаев.",
        "Улучшенный refinery: 1 минерал -> 1 kt топлива, суплаи не нужны. "
        "Встречается у Rising Star и Aries.",
        (
            "Ставить на дальних базах и танкерах, где суплаев нет.",
            "Беречь минералы под конкретные нужды.",
            "Хороший источник топлива для дальних походов.",
        ),
    ),
    3: FuncInfo(
        "терраформинг",
        "Прогревает планету до 50F.",
        "Терраформинг: поднимает температуру планеты, но не выше 50F. "
        "Полезно для холодных миров с хорошим лимитом населения.",
        (
            "Применять на перспективных холодных планетах.",
            "Не тратить на планеты, которые уже теплее 50F.",
            "Держать корабль в тылу, он не боевой.",
        ),
    ),
    4: FuncInfo(
        "терраформинг",
        "Охлаждает планету до 50F.",
        "Терраформинг: снижает температуру, но не ниже 50F.",
        (
            "Применять на горячих планетах.",
            "Не тратить на уже холодные миры.",
            "Полезна расам с узким климатическим диапазоном.",
        ),
    ),
    5: FuncInfo(
        "терраформинг",
        "Прогревает планету до 100F.",
        "Терраформинг: поднимает температуру до 100F. Сильнее HeatsTo50, "
        "но может сделать планету непригодной для холодолюбивых рас.",
        (
            "Применять осознанно: 100F подходит не всем расам.",
            "Хороша для пустынных и тёплых предпочтений.",
            "Не боевой корабль, держать в безопасности.",
        ),
    ),
    6: FuncInfo(
        "движение",
        "Экспериментальный гиперпрыжок.",
        "Позволяет кораблю совершить гиперпрыжок (код HYP) на большое "
        "расстояние, минуя минные поля. Точная дальность, расход топлива "
        "и риск зависят от настроек хоста (в исследованиях: 340-360 ly, "
        "50 kt, после прыжка warp=0).",
        (
            "Использовать для глубокой разведки и внезапных рейдов.",
            "Держать полный бак: прыжок требует топлива.",
            "Проверять настройки хоста, не полагаться на фиксированную дальность.",
        ),
        verify=True,
    ),
    7: FuncInfo(
        "движение",
        "Больше дальность, меньше топлива, сильнее буксир.",
        "Гравитонные ускорители удваивают эффективную дальность, вдвое "
        "снижают расход топлива и удваивают силу буксировки "
        "(исследование рас Приватиров).",
        (
            "Идеально для курьеров, рейдеров и дальних разведчиков.",
            "Строить на корпусах с малым баком или большой массой.",
            "Использовать для буксировки тяжёлых целей.",
        ),
    ),
    8: FuncInfo(
        "информация",
        "Сканирует все червоточины в радиусе сенсоров.",
        "Информационная функция: вместо одной червоточины корабль видит все "
        "в радиусе сенсоров. Ускоряет построение карты и планирование "
        "логистики.",
        (
            "Отправлять в разведку в новые области.",
            "Держать при себе топливо для долгих маршрутов.",
            "В бою почти бесполезен.",
        ),
    ),
    9: FuncInfo(
        "экономика",
        "Приносит доход в зависимости от груза и обстановки.",
        "Экономическая функция: корабль приносит деньги. В исследованиях "
        "Lady Royale даёт 1 MC за клан на борту за ход, до 10 000 MC при "
        "AllowGamblingShips.",
        (
            "Загружать кланами и держать на безопасной базе.",
            "Не отправлять в бой: доход теряется.",
            "Проверять AllowGamblingShips в конфиге игры.",
        ),
        verify=True,
    ),
    10: FuncInfo(
        "стелс/боевые",
        "Рас-клокирует вражеские корабли в радиусе.",
        "Тактическая функция: тахионное поле снимает клоакинг с врагов "
        "рядом. Незаменима против клокеров.",
        (
            "Сопровождать флот и конвои.",
            "Искать вражеских клокеров и базы.",
            "Против AntiCloakImmunity/HardenedCloak работает слабее.",
        ),
    ),
    11: FuncInfo(
        "боевые/захват",
        "Позволяет штурмовать планету десантом.",
        "Корабль может проводить имперский штурм планеты: высаживать войска "
        "и захватывать население/базу. Точные требования (сколько кланов, "
        "бонусы) зависят от хоста.",
        (
            "Держать на борту кланы или войска.",
            "Использовать против слабооборонённых ключевых планет.",
            "Прикрывать боевыми кораблями.",
        ),
        verify=True,
    ),
    12: FuncInfo(
        "чунелинг",
        "Открывает гиперканал (chunnel) для переброски флота.",
        "Нужны два корабля с chunneling, одинаковая раса, оба warp=0, "
        "расстояние не меньше 100 ly и по 50 kt топлива. Протаскивает весь "
        "флот; на выходе корабли без щитов.",
        (
            "Держать минимум два таких корабля.",
            "Следить за топливом и кодом инициатора.",
            "Не буксировать участники канала.",
        ),
    ),
    13: FuncInfo(
        "движение",
        "Собирает топливо в полёте.",
        "Топливная ловушка: пополняет бак во время обычного полёта "
        "(в исследованиях 2 kt за ly). Не работает при интерцепте, "
        "буксировке, гиперпрыжке и chunnel.",
        (
            "Отличный дальний разведчик и рейдер.",
            "Не буксировать: теряется сбор.",
            "Планировать маршрут с запасом топлива на старт.",
        ),
    ),
    14: FuncInfo(
        "информация",
        "Биосканер со 100% шансом.",
        "Информационная функция: при миссии сканирования находит жизнь и "
        "аборигенов на планете со 100% шансом.",
        (
            "Использовать для поиска нативов и колоний.",
            "Держать в разведке, не в бою.",
            "Сравнивать с Bioscan (20%) при выборе корпуса.",
        ),
    ),
    15: FuncInfo(
        "стелс",
        "Улучшенный клоак.",
        "Продвинутое устройство невидимости: работает в большем числе "
        "ситуаций, чем обычный Cloak. Точные отличия зависят от версии хоста.",
        (
            "Использовать для скрытных рейдов и разведки.",
            "Помнить, что анти-клокеры могут снять маскировку.",
            "Следить за расходом топлива на клоак.",
        ),
        verify=True,
    ),
    16: FuncInfo(
        "стелс",
        "Обычный клоак.",
        "Корабль может стать невидимым для врагов. Тратит топливо и "
        "снимается после боя или определённых действий.",
        (
            "Хорош для разведки и внезапных ударов.",
            "Не полагаться на клоак против анти-клокеров.",
            "Не забывать про топливо.",
        ),
        verify=True,
    ),
    17: FuncInfo(
        "информация",
        "Биосканер с 20% шансом.",
        "Информационная функция: при сканировании находит жизнь и "
        "аборигенов на планете с шансом 20%.",
        (
            "Повторять сканирование: шанс невысок.",
            "Хорош как ранний разведчик.",
            "Не боевой корабль.",
        ),
    ),
    18: FuncInfo(
        "боевые/жертва",
        "Glory Device (10% урона своим).",
        "Взрывается по коду pop/trg. Враги получают урон как от мины, "
        "свои и союзники - 10%. Над планетой убивает население и разрушает "
        "постройки. Нужно топливо.",
        (
            "Держать вдали от своего флота.",
            "Использовать против вражеских стеков и баз.",
            "Помнить об иммунных расах.",
        ),
    ),
    19: FuncInfo(
        "боевые/жертва",
        "Glory Device (20% урона своим).",
        "То же, что low, но своим и союзникам достаётся 20%, врагам - "
        "полный минный урон. Сильнее, но опаснее для своих.",
        (
            "Применять только когда своих рядом нет.",
            "Хорош против крупных вражеских стеков.",
            "Нужно топливо.",
        ),
    ),
    20: FuncInfo(
        "ограничение",
        "Нельзя клонировать.",
        "Ограничение: корабль нельзя клонировать на базе.",
        (
            "Уникальный корабль: не рассчитывать на копии.",
            "Беречь от потери.",
        ),
    ),
    21: FuncInfo(
        "ограничение",
        "Можно клонировать один раз.",
        "Ограничение: допускает одно клонирование.",
        (
            "Клонировать в нужный момент, а не сразу.",
            "Помнить, что после клона лимит исчерпан.",
        ),
    ),
    22: FuncInfo(
        "ограничение",
        "Нельзя передать другой расе.",
        "Ограничение: корабль нельзя отдать другому игроку.",
        ("Планировать использование только своими силами.",),
    ),
    23: FuncInfo(
        "ограничение",
        "Можно передать один раз.",
        "Ограничение: корабль можно отдать другому игроку один раз.",
        ("Использовать для разовой передачи союзнику.",),
    ),
    24: FuncInfo(
        "буксировка",
        "Уровень 2 тракторного луча.",
        "Более сильная буксировка: тянет большие и тяжёлые корабли "
        "(level 2).",
        (
            "Применять для эвакуации тяжёлых кораблей и захвата.",
            "Проверять варп: слишком быстрая буксировка может быть запрещена.",
        ),
    ),
    25: FuncInfo(
        "буксировка",
        "Обычный тракторный луч.",
        "Может буксировать другие корабли.",
        (
            "Использовать для логистики и вытаскивания повреждённых.",
            "Следить за топливом буксира.",
        ),
    ),
    26: FuncInfo(
        "чунелинг",
        "Chunnel: тянет сам себя.",
        "Вариант chunnel: корабль участвует как инициатор или цель для "
        "себя.",
        (
            "Комбинировать с другими chunnel-функциями.",
            "Нужно топливо и вторая сторона.",
        ),
        verify=True,
    ),
    27: FuncInfo(
        "чунелинг",
        "Chunnel: тянет других.",
        "Вариант chunnel: корабль может перебрасывать другие корабли.",
        ("Использовать как мобильный портал для флота.",),
        verify=True,
    ),
    28: FuncInfo(
        "чунелинг",
        "Chunnel: может быть целью.",
        "Вариант chunnel: корабль может служить принимающей стороной "
        "канала.",
        ("Держать пару с инициатором.",),
        verify=True,
    ),
    29: FuncInfo(
        "защита",
        "Иммунитет к атаке планет.",
        "Корабль защищён от планетарной обороны или атаки планет. Точная "
        "семантика зависит от хоста.",
        (
            "Использовать для пролёта через обороняемые системы.",
            "Не заменяет боевую мощь.",
        ),
        verify=True,
    ),
    30: FuncInfo(
        "экономика",
        "Конденсатор руды.",
        "Экономическая функция, связанная с добычей или переработкой "
        "руды. Точная формула в PHost требует проверки по документации.",
        (
            "Проверять эффект в игре перед ставкой на него.",
            "Держать в тылу.",
        ),
        verify=True,
    ),
    31: FuncInfo(
        "боевые/захват",
        "Абордаж.",
        "Позволяет захватывать вражеские корабли абордажными партиями.",
        (
            "Применять против ослабленных или обездвиженных кораблей.",
            "Нужны экипаж и топливо.",
        ),
        verify=True,
    ),
    32: FuncInfo(
        "стелс",
        "Иммунитет к анти-клоаку.",
        "Корабль не рас-клокируется обычными анти-клокерами.",
        (
            "Хорош для скрытных кораблей против анти-клокерского флота.",
            "Проверять AdvancedAntiCloak.",
        ),
    ),
    33: FuncInfo(
        "поддержка",
        "Академия экипажа.",
        "Тренирует экипаж: повышает опыт или боеготовность кораблей рядом. "
        "Детали зависят от хоста.",
        (
            "Держать при флоте для роста опыта.",
            "Не отправлять в бой первым.",
        ),
        verify=True,
    ),
    34: FuncInfo(
        "поддержка",
        "Ремонтирует другие корабли.",
        "Может чинить повреждённые дружественные корабли в той же точке, "
        "расходуя ресурсы.",
        (
            "Держать при флоте или базе.",
            "Держать запас суплаев.",
        ),
        verify=True,
    ),
    35: FuncInfo(
        "боевые",
        "Полное оружие даже при повреждениях.",
        "Корабль сохраняет полную огневую мощь, несмотря на повреждения.",
        (
            "Отличный флагман или линкор: не теряет урон.",
            "Использовать в затяжных боях.",
        ),
    ),
    36: FuncInfo(
        "защита",
        "Укреплённые двигатели.",
        "Двигатели труднее повредить или уничтожить; корабль дольше "
        "сохраняет скорость.",
        (
            "Полезно быстроходным рейдерам и курьерам.",
            "Сочетать с большим числом двигателей.",
        ),
    ),
    37: FuncInfo(
        "поддержка",
        "Командный корабль.",
        "Даёт бонус флоту или опыту (командный мостик). Детали зависят от "
        "хоста.",
        (
            "Держать при крупных стеках.",
            "Не отправлять в одиночку.",
        ),
        verify=True,
    ),
    38: FuncInfo(
        "защита",
        "Ионный щит.",
        "Защищает корабль от ионных штормов (урон и потеря скорости).",
        (
            "Использовать для дальних перелётов через штормы.",
            "Полезен всем кораблям расы, если задан Hull=*.",
        ),
    ),
    39: FuncInfo(
        "стелс",
        "Укреплённый клоак.",
        "Клоак труднее снять анти-клокерами.",
        (
            "Сочетать с AdvancedCloak.",
            "Против сильного анти-клокерского флота.",
        ),
    ),
    40: FuncInfo(
        "стелс/боевые",
        "Улучшенный анти-клоак.",
        "Более сильное рас-клокирующее поле, чем AntiCloak.",
        (
            "Использовать против HardenedCloak.",
            "Сопровождать флот.",
        ),
    ),
}

#: PHost default hull functions (HULLFUNC.PAS: LoadDefaultHullfuncs).
#: Hull numbers refer to the standard list, so a custom list inherits these
#: by hull *number*, not by ship identity.
_CLOAKERS = (21, 22, 25, 26, 27, 28, 32, 33, 36, 38, 43, 44, 45, 46, 47)
DEFAULT_ASSIGNMENTS: tuple[tuple[int, int], ...] = (
    (3, 3),
    (3, 8),
    (7, 10),
    (8, 4),
    (9, 17),
    (29, 15),
    (31, 15),
    (39, 19),
    (41, 18),
    (42, 9),
    (44, 7),
    (45, 7),
    (46, 7),
    (51, 6),
    (56, 12),
    (64, 5),
    (69, 11),
    (77, 6),
    (84, 14),
    (87, 6),
    (96, 13),
    (96, 17),
    (97, 2),
    (104, 1),
    (105, 0),
) + tuple((hull, 16) for hull in _CLOAKERS)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _find_file(directory: Path, name: str) -> Path | None:
    """Case-insensitive file lookup inside *directory*."""
    wanted = name.lower()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return None
    for entry in entries:
        if entry.is_file() and entry.name.lower() == wanted:
            return entry
    return None


def _strip_comment(line: str) -> str:
    return line.split("#", 1)[0].replace("\t", " ").strip()


def _bits(mask: int, limit: int = NUM_RACES) -> list[int]:
    return [i for i in range(1, limit + 1) if mask & (1 << i)]


def _levels(mask: int) -> list[int]:
    return [i for i in range(11) if mask & (1 << i)]


def _levels_label(mask: int) -> str:
    if mask == ALL_LEVELS:
        return "all"
    return ",".join(str(i) for i in _levels(mask)) or "none"


def _format_mask(mask: int) -> str:
    if mask == ALL_PLAYERS:
        return "all"
    parts: list[str] = []
    for race in _bits(mask):
        parts.append(f"+{race}")
    for race in range(1, NUM_RACES + 1):
        if not mask & (1 << race):
            parts.append(f"-{race}")
    return " ".join(parts) or "none"


# ---------------------------------------------------------------------------
# Hull-function file parser
# ---------------------------------------------------------------------------
@dataclass
class HullAssignment:
    """One function attached to one hull (after merging repeated lines)."""

    func: int
    level_mask: int
    assign_to: str
    mask: int = 0
    sources: set[str] = field(default_factory=set)


Assignments = dict[int, dict[tuple[int, int, str], HullAssignment]]


def _blank_assignments() -> Assignments:
    return defaultdict(dict)


def _apply_defaults(target: Assignments, hull_count: int) -> None:
    for hull, func in DEFAULT_ASSIGNMENTS:
        if hull <= hull_count:
            _add_assignment(
                target, hull, func, ALL_LEVELS, "hull", ALL_PLAYERS, 0, "default"
            )


def _add_assignment(
    target: Assignments,
    hull: int,
    func: int,
    level_mask: int,
    assign_to: str,
    add_mask: int,
    rem_mask: int,
    source: str,
) -> None:
    key = (func, level_mask, assign_to)
    entry = target[hull].get(key)
    if entry is None:
        entry = HullAssignment(func, level_mask, assign_to)
        target[hull][key] = entry
    entry.mask = (entry.mask | add_mask) & ~rem_mask
    entry.sources.add(source)


def _parse_mask(text: str, race_mode: bool) -> tuple[int, int]:
    """Return ``(add, remove)`` for a RacesAllowed/PlayersAllowed value."""
    add = 0
    rem = 0
    for token in text.split():
        if token in ("*", "+"):
            add = ALL_PLAYERS
            rem = 0
            continue
        if token == "-":
            add = 0
            rem = ALL_PLAYERS
            continue
        neg = token.startswith("-")
        if token[0] in "+-":
            token = token[1:]
        if not token.isdigit():
            continue
        value = int(token)
        if race_mode:
            # Standard game: race number == player bit.
            bit = 1 << value if 1 <= value <= NUM_RACES else 0
        else:
            bit = 1 << value if 1 <= value <= NUM_RACES else 0
        if neg:
            add &= ~bit
            rem |= bit
        else:
            add |= bit
            rem &= ~bit
    return add, rem


def _parse_hull_selector(text: str, hull_names: dict[int, str]) -> set[int]:
    """Expand a ``Hull =`` value (comma list, ranges, names, ``*``)."""
    hull_count = max(hull_names) if hull_names else 0
    selected: set[int] = set()
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if token == "*":
            selected.update(range(1, hull_count + 1))
            continue
        if token[0].isdigit():
            match = re.match(r"^(\d+)(?:\s*-\s*(\d+))?", token)
            if not match:
                continue
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else start
            for hull in range(start, end + 1):
                if 1 <= hull <= hull_count:
                    selected.add(hull)
            continue
        prefix = token.upper()
        for hull, name in sorted(hull_names.items()):
            if name.upper().startswith(prefix):
                selected.add(hull)
                break
    return selected


def _parse_function(text: str) -> int:
    text = text.strip()
    match = re.match(r"^(\d+)", text)
    if match:
        value = int(match.group(1))
        return value if value in FUNC_NAMES else -1
    upper = text.upper()
    for func, name in FUNC_NAMES.items():
        if name.upper().startswith(upper) or FUNC_TITLES[func].upper().startswith(upper):
            return func
    return -1


@dataclass
class FunctionConfig:
    """Parsed hull-function configuration of one ship list."""

    assignments: Assignments
    source: str
    initialized: bool = False
    configured_ids: set[int] = field(default_factory=set)
    wildcard_ids: set[int] = field(default_factory=set)


def parse_function_config(
    path: Path,
    hull_names: dict[int, str],
    *,
    in_section: bool,
) -> FunctionConfig:
    """Parse one HULLFUNC.TXT / SHIPLIST.TXT hull-function section.

    ``in_section`` is true for a dedicated HULLFUNC.TXT (the whole file is the
    section) and false for SHIPLIST.TXT (only the ``%hullfunc`` part is read).
    """
    hull_count = max(hull_names) if hull_names else 0
    assignments = _blank_assignments()
    source = path.name
    section = in_section
    initialized = False
    configured_ids: set[int] = set()
    wildcard_ids: set[int] = set()

    current_func = -1
    current_hulls: set[int] = set()
    current_level = ALL_LEVELS
    assign_to = "hull"

    for raw_line in path.read_text(encoding="latin1", errors="replace").splitlines():
        line = _strip_comment(raw_line)
        if not line:
            continue
        if line.startswith("%"):
            section = line[1:].strip().upper() == "HULLFUNC"
            continue
        if not section or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().lower()
        value = value.strip()

        if key == "initialize" or key == "init":
            word = value.lower()
            if word == "clear":
                assignments = _blank_assignments()
                initialized = True
            elif word == "default":
                assignments = _blank_assignments()
                _apply_defaults(assignments, hull_count)
                initialized = True
        elif key == "function":
            current_func = _parse_function(value)
            current_level = ALL_LEVELS
            if current_func >= 0:
                configured_ids.add(current_func)
        elif key == "hull":
            current_hulls = _parse_hull_selector(value, hull_names)
            if "*" in value:
                wildcard_ids.add(current_func)
        elif key in ("racesallowed", "playersallowed"):
            add, rem = _parse_mask(value, race_mode=key == "racesallowed")
            if current_func < 0:
                continue
            for hull in current_hulls:
                _add_assignment(
                    assignments,
                    hull,
                    current_func,
                    current_level,
                    assign_to,
                    add,
                    rem,
                    source,
                )
        elif key == "level":
            match = re.match(r"^(\d+)(?:\s*-\s*(\d+))?$", value)
            if match:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else start
                if 0 <= start <= end <= 10:
                    current_level = 0
                    for level in range(start, end + 1):
                        current_level |= 1 << level
        elif key == "assignto":
            assign_to = "ship" if value.lower() == "ship" else "hull"

    return FunctionConfig(
        assignments=assignments,
        source=source,
        initialized=initialized,
        configured_ids=configured_ids,
        wildcard_ids=wildcard_ids,
    )


def load_function_config(list_dir: Path, hull_names: dict[int, str]) -> FunctionConfig:
    """Load the effective hull-function configuration of one list.

    PHost itself prefers ``shiplist.txt`` over ``hullfunc.txt``; here
    ``HULLFUNC.TXT`` is the primary source (as requested by the catalog task)
    and the ``%hullfunc`` section of ``SHIPLIST.TXT`` is the fallback.  With
    neither file the PHost defaults apply.
    """
    hullfunc = _find_file(list_dir, "hullfunc.txt")
    if hullfunc is not None:
        return parse_function_config(hullfunc, hull_names, in_section=True)

    shiplist = _find_file(list_dir, "shiplist.txt")
    if shiplist is not None:
        text = shiplist.read_text(encoding="latin1", errors="replace")
        if any(
            line.lstrip().lower().startswith("%hullfunc")
            for line in text.splitlines()
        ):
            return parse_function_config(shiplist, hull_names, in_section=False)

    assignments = _blank_assignments()
    _apply_defaults(assignments, max(hull_names) if hull_names else 0)
    return FunctionConfig(assignments=assignments, source="PHost defaults")


# ---------------------------------------------------------------------------
# Ship list loading
# ---------------------------------------------------------------------------
@dataclass
class ListData:
    """Everything parsed from one ship list."""

    name: str
    meta: dict
    hulls: dict[int, military.HullSpec]
    race_hulls: dict[int, tuple[int, ...]]
    functions: FunctionConfig
    races_by_hull: dict[int, list[int]]
    duplicate_slots: list[tuple[int, int, int]]


def load_list(list_dir: Path) -> ListData:
    if not military.load_shiplist(list_dir):
        raise RuntimeError(f"{list_dir}: cannot load the five .DAT files")
    try:
        hulls = dict(military.HULLS)
        race_hulls = {race: tuple(slots) for race, slots in military.RACE_HULLS.items()}
    finally:
        military.reset_shiplist()

    races_by_hull: dict[int, list[int]] = {hull: [] for hull in hulls}
    duplicates: list[tuple[int, int, int]] = []
    for race, slots in sorted(race_hulls.items()):
        counts = Counter(slots)
        for hull, count in counts.items():
            if hull == 0:
                continue
            if count > 1:
                duplicates.append((race, hull, count))
            if hull in races_by_hull and race not in races_by_hull[hull]:
                races_by_hull[hull].append(race)

    hull_names = {hull: spec.name for hull, spec in hulls.items()}
    functions = load_function_config(list_dir, hull_names)

    meta: dict = {}
    meta_path = _find_file(list_dir, "shiplist.json")
    if meta_path is not None:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}

    return ListData(
        name=list_dir.name,
        meta=meta,
        hulls=hulls,
        race_hulls=race_hulls,
        functions=functions,
        races_by_hull=races_by_hull,
        duplicate_slots=duplicates,
    )


# ---------------------------------------------------------------------------
# Role inference
# ---------------------------------------------------------------------------
_ECONOMY_FUNCS = {0, 1, 2, 9, 30}
_TERRAFORM_FUNCS = {3, 4, 5}
_SCAN_FUNCS = {8, 14, 17}
_CHUNNEL_FUNCS = {12, 26, 27, 28}
#: Functions that make a hull a support/utility ship rather than a pure warship.
_UTILITY_FUNCS = _TERRAFORM_FUNCS | _SCAN_FUNCS | {13}
#: Functions that are the hull's main purpose even on an armed ship.
#: Ramscoop and Gravitonic are deliberately not here: they support a role,
#: they do not define it.
_DEFINING_FUNCS = _CHUNNEL_FUNCS | {6, 9} | {0, 1, 2, 30}


def infer_role(hull: military.HullSpec, funcs: Iterable[int]) -> str:
    """Classify a hull from its name, stats and effective functions.

    The ``.DAT`` format has no colony-module field, so ``colony`` can only be
    recognised from a hull name.  Everything else is derived from stats and
    functions; ambiguous hulls fall back to ``utility``.
    """
    func_set = set(funcs)
    name = hull.name.upper()
    firepower = hull.weapon + 2 * hull.torp + 3 * hull.bays

    if "COLONY" in name:
        return "colony"
    if "TANKER" in name:
        return "tanker"
    if "MINELAYER" in name or "MINE LAYER" in name:
        return "minelayer"
    if "SWEEPER" in name:
        return "sweeper"
    if hull.bays > 0:
        return "carrier"
    if func_set & (_ECONOMY_FUNCS - {9, 30}):
        return "special"
    if hull.cargo >= 100 and firepower == 0:
        return "freighter"
    if "FREIGHTER" in name or "TRANSPORT" in name:
        return "freighter"
    # A research/terraform/chunnel hull stays utility even when it carries a
    # few guns; the function, not the gun, is what the bot will use it for.
    if func_set & _DEFINING_FUNCS:
        return "special"
    if func_set & _UTILITY_FUNCS and firepower <= 10:
        return "utility"
    if firepower >= 4 or hull.torp >= 2:
        return "warship"
    if func_set:
        return "utility"
    if firepower > 0:
        return "warship"
    if hull.cargo > 0:
        return "freighter"
    return "utility"


# ---------------------------------------------------------------------------
# Catalog records
# ---------------------------------------------------------------------------
def _assignment_ref(entry: HullAssignment) -> dict:
    return {
        "id": entry.func,
        "name": FUNC_NAMES.get(entry.func, f"<{entry.func}>"),
        "levels": _levels(entry.level_mask),
        "mask": _bits(entry.mask),
        "assign_to": entry.assign_to,
        "source": "+".join(sorted(entry.sources)),
    }


def build_records(data: ListData) -> list[dict]:
    """Build the per-hull JSON records of one ship list."""
    records: list[dict] = []
    for hull_id in sorted(data.hulls):
        hull = data.hulls[hull_id]
        races = sorted(data.races_by_hull.get(hull_id, []))
        entries = sorted(
            data.functions.assignments.get(hull_id, {}).values(),
            key=lambda e: (e.func, e.level_mask, e.assign_to),
        )
        refs = [_assignment_ref(entry) for entry in entries]

        # A function counts for the hull when at least one race that can build
        # it is allowed to use it (or when nobody can build the hull at all).
        effective: set[int] = set()
        for entry in entries:
            allowed = set(_bits(entry.mask))
            if not races or not allowed or allowed & set(races):
                effective.add(entry.func)

        special = [FUNC_NAMES.get(f, f"<{f}>") for f in sorted(effective)]
        records.append(
            {
                "hull": hull_id,
                "name": hull.name,
                "races": races,
                "tech": hull.tech,
                "cost": {
                    "mc": hull.cost,
                    "t": hull.ele_t,
                    "d": hull.ele_d,
                    "m": hull.ele_m,
                },
                "stats": {
                    "mass": hull.mass,
                    "cargo": hull.cargo,
                    "bays": hull.bays,
                    "torps": hull.torp,
                    "beams": hull.weapon,
                    "engines": hull.engines,
                    "fuel": hull.fuel,
                    "firepower": hull.weapon + 2 * hull.torp + 3 * hull.bays,
                },
                "special": special,
                "role": infer_role(hull, effective),
                "function_refs": refs,
            }
        )
    return records


# ---------------------------------------------------------------------------
# Canonical function reference
# ---------------------------------------------------------------------------
def collect_function_usage(
    datasets: Iterable[ListData],
) -> tuple[set[int], dict[int, set[str]], dict[int, set[str]]]:
    """Return ``(union_ids, present_in, configured_in)`` over all lists."""
    union: set[int] = set()
    present: dict[int, set[str]] = defaultdict(set)
    configured: dict[int, set[str]] = defaultdict(set)
    for data in datasets:
        for entries in data.functions.assignments.values():
            for entry in entries.values():
                union.add(entry.func)
                present[entry.func].add(data.name)
                if any(src != "default" for src in entry.sources):
                    configured[entry.func].add(data.name)
        union.update(data.functions.configured_ids)
    return union, present, configured


def build_function_reference(
    union: set[int],
    present: dict[int, set[str]],
    configured: dict[int, set[str]],
    datasets: list[ListData],
) -> dict:
    functions = []
    for func in sorted(FUNC_NAMES):
        info = FUNC_INFO.get(func)
        functions.append(
            {
                "id": func,
                "name": FUNC_NAMES[func],
                "title": FUNC_TITLES[func],
                "sphere": info.sphere if info else "требует проверки",
                "summary": info.summary if info else "Описание отсутствует.",
                "description": info.description if info else "Описание отсутствует.",
                "decision_hints": list(info.hints) if info else [],
                "requires_verification": bool(info.verify) if info else True,
                "in_union": func in union,
                "present_in_lists": sorted(present.get(func, ())),
                "configured_in_lists": sorted(configured.get(func, ())),
            }
        )
    return {
        "generated_from": "shiplists/* + HULLFUNC.PAS/HULLFUNC.INC",
        "ship_lists": [data.name for data in datasets],
        "union_ids": sorted(union),
        "functions": functions,
    }


def render_function_reference(reference: dict) -> str:
    lines: list[str] = []
    functions = reference["functions"]
    union = reference["union_ids"]
    used = [f for f in functions if f["in_union"]]
    unused = [f for f in functions if not f["in_union"]]
    lines.append("# Справочник функций корпусов")
    lines.append("")
    lines.append(
        "Каноническое описание hull-функций PHost. Один и тот же текст "
        "используется всеми ship-list'ами: в `by-shiplist/<name>.jsonl` "
        "функции записаны id и коротким именем, а здесь есть полное описание "
        "и подсказки для бота."
    )
    lines.append("")
    lines.append("Источники:")
    lines.append("")
    lines.append("- `vpa.src/CC/HULLFUNC.PAS` - константы `SPC_*`, парсер, дефолты `LoadDefaultHullfuncs`.")
    lines.append("- `vpa.src/CC/HULLFUNC.INC` - короткие заголовки функций.")
    lines.append("- `shiplists/*/HULLFUNC.TXT` и `%hullfunc` в `SHIPLIST.TXT` - привязка функций к корпусам.")
    lines.append("- `bots/research/dosf-phost-races/REPORT.md`, `bots/research/web-races/REPORT.md` - поведение в игре.")
    lines.append("")
    lines.append(
        f"Обработано списков: **{len(reference['ship_lists'])}**. "
        f"В объединённом наборе **{len(union)}** функций, "
        f"описано **{len(functions)}** id (0..40)."
    )
    lines.append("")
    lines.append("## Сводная таблица")
    lines.append("")
    lines.append("| id | имя | сфера | в скольких списках задана |")
    lines.append("|---:|---|---|---:|")
    for func in used:
        lines.append(
            f"| {func['id']} | `{func['name']}` | {func['sphere']} | "
            f"{len(func['configured_in_lists'])} |"
        )
    lines.append("")
    lines.append("## Функции объединённого набора")
    for func in used:
        lines.extend(_render_function_block(func))
    if unused:
        lines.append("## Определены в PHost, но не встречаются в этих списках")
        lines.append("")
        for func in unused:
            lines.append(
                f"- **{func['id']} `{func['name']}`** - {func['title']} "
                "(в объединённом наборе 25 списков не встречается)."
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_function_block(func: dict) -> list[str]:
    lines = [
        "",
        f"### {func['id']} - {func['name']}",
        "",
        f"**PHost:** {func['title']}",
        "",
        f"**Сфера:** {func['sphere']}",
        "",
        f"**Что делает.** {func['description']}",
        "",
    ]
    if func["requires_verification"]:
        lines.append("> Точные числа и взаимодействия помечены как «требует проверки».")
        lines.append("")
    lines.append("**Подсказки боту:**")
    lines.append("")
    for hint in func["decision_hints"]:
        lines.append(f"- {hint}")
    if func["configured_in_lists"]:
        lines.append("")
        lines.append(
            "**Задана в списках:** "
            + ", ".join(f"`{name}`" for name in func["configured_in_lists"])
        )
    lines.append("")
    return lines


# ---------------------------------------------------------------------------
# Cross-list summary
# ---------------------------------------------------------------------------
def build_list_summary(datasets: list[ListData], records: dict[str, list[dict]]) -> dict:
    rows = []
    for data in datasets:
        recs = records[data.name]
        configured = sorted(data.functions.configured_ids)
        present = sorted(
            {
                entry.func
                for entries in data.functions.assignments.values()
                for entry in entries.values()
            }
        )
        special_hulls = sum(1 for rec in recs if rec["special"])
        role_counts = Counter(rec["role"] for rec in recs)
        unbuildable = [rec["hull"] for rec in recs if not rec["races"]]
        warnings = list(data.meta.get("warnings") or [])
        rows.append(
            {
                "name": data.name,
                "title": data.meta.get("name", data.name),
                "version": data.meta.get("version", ""),
                "status": data.meta.get("status", ""),
                "category": data.meta.get("category", ""),
                "combat": data.meta.get("combat", ""),
                "hulls": len(recs),
                "races": len(data.race_hulls),
                "function_source": data.functions.source,
                "initialized": data.functions.initialized,
                "configured_ids": configured,
                "present_ids": present,
                "wildcard_ids": sorted(i for i in data.functions.wildcard_ids if i >= 0),
                "special_hulls": special_hulls,
                "role_counts": dict(sorted(role_counts.items())),
                "unbuildable": unbuildable,
                "duplicates": data.duplicate_slots,
                "warnings": warnings,
            }
        )

    def lists_without(funcs: set[int]) -> list[str]:
        return [row["name"] for row in rows if not funcs & set(row["configured_ids"])]

    def lists_with(funcs: set[int]) -> list[str]:
        return [row["name"] for row in rows if funcs & set(row["configured_ids"])]

    defaults_only = [row["name"] for row in rows if row["function_source"] == "PHost defaults"]
    differences = {
        "defaults_only": defaults_only,
        "no_alchemy": lists_without({0}),
        "no_refinery": lists_without({1}),
        "no_advanced_refinery": lists_without({2}),
        "no_cloak": lists_without({16}),
        "no_advanced_cloak": lists_without({15}),
        "no_chunnel": lists_without(_CHUNNEL_FUNCS),
        "no_glory": lists_without({18, 19}),
        "no_ramscoop": lists_without({13}),
        "no_bioscan": lists_without({14, 17}),
        "no_terraform": lists_without(_TERRAFORM_FUNCS),
        "with_wildcard": [row["name"] for row in rows if row["wildcard_ids"]],
        "with_duplicates": [row["name"] for row in rows if row["duplicates"]],
        "with_unbuildable": [row["name"] for row in rows if row["unbuildable"]],
    }
    all_ids = sorted({i for row in rows for i in row["configured_ids"]})
    return {"rows": rows, "differences": differences, "all_configured_ids": all_ids}


def render_list_summary(summary: dict) -> str:
    rows = summary["rows"]
    diff = summary["differences"]
    lines: list[str] = []
    lines.append("# Сводка по ship-list'ам")
    lines.append("")
    lines.append(
        f"Обработано {len(rows)} списков из `shiplists/`. Для каждого корпуса "
        "каталог лежит в `by-shiplist/<name>.jsonl`; функции описаны один раз "
        "в `HULL-FUNCTIONS.md`."
    )
    lines.append("")
    lines.append("## Как читать")
    lines.append("")
    lines.append("- `источник функций` - `HULLFUNC.TXT`, `%hullfunc` из `SHIPLIST.TXT` или `PHost defaults`.")
    lines.append("- `спец. корпусов` - сколько корпусов получило хотя бы одну функцию (с учётом дефолтов).")
    lines.append("- `Hull=*` - функции, развёрнутые на все корпуса (обычно IonShield для одной расы).")
    lines.append("- `не строится` - корпуса, которых нет ни в одном слоте TRUEHULL.DAT.")
    lines.append("- `дубли TRUEHULL` - один и тот же корпус в двух слотах одной расы (кроме пустых слотов 0).")
    lines.append("")
    lines.append("## Таблица")
    lines.append("")
    lines.append("| список | версия | статус | корпусов | источник функций | спец. корпусов | роли | примечания |")
    lines.append("|---|---|---|---:|---|---:|---|---|")
    for row in rows:
        roles = ", ".join(f"{k}:{v}" for k, v in row["role_counts"].items())
        notes: list[str] = []
        if row["wildcard_ids"]:
            notes.append("Hull=*: " + ",".join(str(i) for i in row["wildcard_ids"]))
        if row["unbuildable"]:
            notes.append("не строится: " + ",".join(str(i) for i in row["unbuildable"]))
        if row["duplicates"]:
            notes.append(
                "дубли TRUEHULL: "
                + ",".join(f"r{r}:h{h}x{n}" for r, h, n in row["duplicates"])
            )
        if row["warnings"]:
            notes.append("; ".join(row["warnings"]))
        lines.append(
            f"| `{row['name']}` | {row['version']} | {row['status']} | "
            f"{row['hulls']} | {row['function_source']} | {row['special_hulls']} | "
            f"{roles} | {'; '.join(notes) or '-'} |"
        )
    lines.append("")
    lines.append("## Заметные отличия")
    lines.append("")
    lines.append(
        "- **Без собственного конфига функций (только дефолты PHost):** "
        + (", ".join(f"`{n}`" for n in diff["defaults_only"]) or "нет")
    )
    lines.append(
        "- Во **всех** списках действуют дефолты PHost, поэтому Alchemy (105), "
        "Refinery (104), AdvancedRefinery (97), Chunneling (56), Hyperdrive "
        "(51/77/87), Ramscoop+Bioscan (96), клоаки и терраформеры (3/8/64) есть "
        "даже там, где HULLFUNC их не переопределяет."
    )
    for key, label in (
        ("no_alchemy", "не задан в конфиге: Alchemy (id 0)"),
        ("no_refinery", "не задан в конфиге: Refinery (id 1)"),
        ("no_advanced_refinery", "не задан в конфиге: AdvancedRefinery (id 2)"),
        ("no_cloak", "не задан в конфиге: Cloak (id 16)"),
        ("no_advanced_cloak", "не задан в конфиге: AdvancedCloak (id 15)"),
        ("no_chunnel", "не задан в конфиге: chunnel-функции (12/26/27/28)"),
        ("no_glory", "не задан в конфиге: Glory Device (18/19)"),
        ("no_ramscoop", "не задан в конфиге: Ramscoop (id 13)"),
        ("no_bioscan", "не задан в конфиге: биосканеры (14/17)"),
        ("no_terraform", "не задан в конфиге: терраформеры (3/4/5)"),
    ):
        names = diff[key]
        lines.append(
            f"- **{label}:** "
            + (", ".join(f"`{n}`" for n in names) if names else "во всех списках задан")
        )
    lines.append(
        "- **Hull=*:** "
        + (", ".join(f"`{n}`" for n in diff["with_wildcard"]) or "нет")
    )
    lines.append(
        "- **Реальные дубли TRUEHULL:** "
        + (", ".join(f"`{n}`" for n in diff["with_duplicates"]) or "нет")
    )
    lines.append(
        "- **Есть нестроящиеся корпуса:** "
        + (", ".join(f"`{n}`" for n in diff["with_unbuildable"]) or "нет")
    )
    lines.append("")
    lines.append("## Оговорки")
    lines.append("")
    lines.append(
        "- Функции в PHost привязаны к **номеру корпуса**. Дефолты "
        "`LoadDefaultHullfuncs` тоже заданы по номерам стандартного списка, "
        "поэтому в кастомном списке корпус с тем же номером наследует чужую "
        "функцию. Это главный источник «странных» спец-способностей."
    )
    lines.append(
        "- `HULLFUNC.TXT` - основной источник; если его нет, читается "
        "`%hullfunc` из `SHIPLIST.TXT`, иначе дефолты PHost. Сам PHost "
        "предпочитает `shiplist.txt`; в этих архивах привязки обоих файлов "
        "совпадают, отличается только информация об уровнях (`Level`)."
    )
    lines.append(
        "- Роль `colony` выводится только по имени корпуса: в `.DAT` нет поля "
        "о колониальном модуле."
    )
    lines.append(
        "- Конкретные числа боевых и экономических эффектов могут зависеть "
        "от версии PHost и конфига игры; спорные места помечены в "
        "`HULL-FUNCTIONS.md` как «требует проверки»."
    )
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Verification against the old G1 catalog
# ---------------------------------------------------------------------------
def verify_against_old(name: str, records: list[dict]) -> tuple[int, list[str]]:
    """Compare one generated catalog with SHIP-CATALOG.jsonl by hull id."""
    if not OLD_CATALOG.exists():
        return 0, [f"{OLD_CATALOG} не найден"]
    old: dict[int, dict] = {}
    with OLD_CATALOG.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rec = json.loads(line)
                old[int(rec["hull"])] = rec
    new = {rec["hull"]: rec for rec in records}
    common = sorted(set(old) & set(new))
    mismatches: list[str] = []
    for hull in common:
        o, n = old[hull], new[hull]
        checks = {
            "mass": (o["stats"].get("mass"), n["stats"]["mass"]),
            "cargo": (o["stats"].get("cargo"), n["stats"]["cargo"]),
            "bays": (o["stats"].get("bays"), n["stats"]["bays"]),
            "torps": (o["stats"].get("torps"), n["stats"]["torps"]),
            "beams": (o["stats"].get("beams"), n["stats"]["beams"]),
            "engines": (o["stats"].get("engines"), n["stats"]["engines"]),
            "fuel": (o["stats"].get("fuel"), n["stats"]["fuel"]),
            "tech": (o.get("tech"), n["tech"]),
            "mc": (o["cost"].get("mc"), n["cost"]["mc"]),
            "T": (o["cost"].get("t"), n["cost"]["t"]),
            "D": (o["cost"].get("d"), n["cost"]["d"]),
            "M": (o["cost"].get("m"), n["cost"]["m"]),
        }
        bad = [f"{key} {a}!={b}" for key, (a, b) in checks.items() if a != b]
        if bad:
            mismatches.append(f"hull {hull} ({n['name']}): " + ", ".join(bad))
    return len(common), mismatches


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _window_lists() -> list[Path]:
    return [
        path
        for path in sorted(SHIPLISTS_DIR.iterdir())
        if path.is_dir() and not path.name.startswith(".")
    ]


def build_catalog(
    *,
    only: Iterable[str] = (),
    verify: Iterable[str] = (),
    write: bool = True,
    quiet: bool = False,
) -> dict:
    only_set = set(only)
    list_dirs = [path for path in _window_lists() if not only_set or path.name in only_set]
    if not list_dirs:
        raise SystemExit("no ship list selected")

    datasets: list[ListData] = []
    records: dict[str, list[dict]] = {}
    for list_dir in list_dirs:
        data = load_list(list_dir)
        datasets.append(data)
        records[data.name] = build_records(data)
        if not quiet:
            print(f"{data.name}: {len(records[data.name])} hulls", file=sys.stderr)

    union, present, configured = collect_function_usage(datasets)
    reference = build_function_reference(union, present, configured, datasets)
    summary = build_list_summary(datasets, records)

    if write:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        for name, recs in records.items():
            path = OUTPUT_DIR / f"{name}.jsonl"
            with path.open("w", encoding="utf-8") as handle:
                for rec in recs:
                    handle.write(json.dumps(rec, ensure_ascii=False) + "\n")
        (RESEARCH_DIR / "HULL-FUNCTIONS.json").write_text(
            json.dumps(reference, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (RESEARCH_DIR / "HULL-FUNCTIONS.md").write_text(
            render_function_reference(reference), encoding="utf-8"
        )
        (RESEARCH_DIR / "BY-SHIPLIST.md").write_text(
            render_list_summary(summary), encoding="utf-8"
        )
        if not quiet:
            print(f"output: {OUTPUT_DIR}", file=sys.stderr)

    verifications: dict[str, dict] = {}
    for name in verify:
        if name not in records:
            verifications[name] = {"common": 0, "mismatches": [f"{name} не обработан"]}
            continue
        common, mismatches = verify_against_old(name, records[name])
        verifications[name] = {"common": common, "mismatches": mismatches}
        if not quiet:
            print(
                f"verify {name}: {common} hulls compared, "
                f"{len(mismatches)} mismatches",
                file=sys.stderr,
            )
            for line in mismatches[:10]:
                print(f"  {line}", file=sys.stderr)

    return {
        "datasets": [data.name for data in datasets],
        "records": records,
        "reference": reference,
        "summary": summary,
        "verifications": verifications,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build per-ship-list catalogs and the hull-function reference."
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="NAME",
        help="process only this ship list (repeatable)",
    )
    parser.add_argument(
        "--verify",
        action="append",
        default=[],
        metavar="NAME",
        help="compare the catalog of NAME with the old G1 catalog (repeatable)",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="parse and verify without writing the research files",
    )
    parser.add_argument("--quiet", action="store_true", help="no progress output")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    build_catalog(
        only=args.only,
        verify=args.verify,
        write=not args.no_write,
        quiet=args.quiet,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
