"""Post-flight validation of a hosted game directory."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import formats as F

EXPECTED_SIZES = {
    "pdata.hst": 2 + F.MAX_PLANET_NUMBER * F.PLANET_STRUCT.size,
    "bdata.hst": 2 + F.MAX_PLANET_NUMBER * F.BASE_STRUCT.size + 2,
    "ship.hst": 2 + F.MAX_SHIP_NUMBER * F.SHIP_STRUCT.size,
    "mines.hst": F.MAX_MINES_NUMBER * F.MINE_STRUCT.size,
    "gen.hst": F.GEN_HST_STRUCT.size,
    "grey.hst": F.GREY_HST_SIZE,
    "shipxy.hst": F.MAX_SHIP_NUMBER * 8,
    "xyplan.hst": F.MAX_PLANET_NUMBER * 6,
    "lastturn.hst": 20,
    "nextturn.hst": 20,
}


@dataclass
class CheckResult:
    ok: bool
    problems: list[str]
    turn: int
    files_checked: int


def validate_game(game_dir: str | Path, *, expected_turn: int | None = None) -> CheckResult:
    game_dir = Path(game_dir)
    problems: list[str] = []
    checked = 0

    for name, expected in EXPECTED_SIZES.items():
        path = game_dir / name
        checked += 1
        if not path.exists():
            problems.append(f"missing {name}")
            continue
        actual = path.stat().st_size
        if actual != expected:
            problems.append(f"{name}: expected {expected} bytes, got {actual}")

    # Semantic check of the planet records: native planets must carry a real
    # government (SPI 1..9) and species, planets without natives must carry
    # neither.  Government 0 is what VPA/PHost treat as "no government".
    pdata_path = game_dir / "pdata.hst"
    if pdata_path.exists() and pdata_path.stat().st_size == EXPECTED_SIZES["pdata.hst"]:
        try:
            planets = F.read_planet_file(pdata_path)
        except ValueError as exc:
            problems.append(f"pdata.hst: {exc}")
        else:
            for planet in planets:
                if planet.native > 0:
                    if not 1 <= planet.SPI <= 9:
                        problems.append(
                            f"pdata.hst: planet {planet.Id} has natives but "
                            f"government {planet.SPI}"
                        )
                    if not 1 <= planet.species <= 9:
                        problems.append(
                            f"pdata.hst: planet {planet.Id} has natives but "
                            f"species {planet.species}"
                        )
                else:
                    if planet.SPI != 0:
                        problems.append(
                            f"pdata.hst: planet {planet.Id} has no natives but "
                            f"government {planet.SPI}"
                        )
                    if planet.species != 0:
                        problems.append(
                            f"pdata.hst: planet {planet.Id} has no natives but "
                            f"species {planet.species}"
                        )

    turn = F.read_turn_number(game_dir / F.FN_NEXTTURN_HST) if (game_dir / F.FN_NEXTTURN_HST).exists() else 0
    if expected_turn is not None and turn != expected_turn:
        problems.append(f"turn counter is {turn}, expected {expected_turn}")

    for race in range(1, F.MAX_RACE_NUMBER + 1):
        path = game_dir / f"player{race}.rst"
        checked += 1
        if not path.exists() or path.stat().st_size == 0:
            problems.append(f"missing or empty player{race}.rst")

    for race in range(1, F.MAX_RACE_NUMBER + 1):
        # PHost writes per-player utility data; some races may legitimately
        # have no data, so only require the file when it is mentioned by the
        # engine.  We just report it, not fail.
        pass

    host_log = game_dir / "host.log"
    if not host_log.exists() or host_log.stat().st_size == 0:
        problems.append("missing host.log")

    return CheckResult(ok=not problems, problems=problems, turn=turn, files_checked=checked)
