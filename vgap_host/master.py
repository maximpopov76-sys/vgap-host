"""Create a new VGA Planets universe in a directory.

This is the Linux replacement for the part of the old ``Testhost`` program
that built the initial ``TESTHOST`` data set (``RunHost.pas``).  The
original program expected a set of player ``*.dat`` files to already exist;
for a reproducible smoke test we can also master a complete universe from
scratch.

The generated files are the same binary structures that the classic host
and PHost expect:

``pdata.hst``, ``bdata.hst``, ``ship.hst``, ``mines.hst``, ``gen.hst``,
``lastturn.hst``, ``nextturn.hst``, ``shipxy.hst``, ``xyplan.hst``,
``grey.hst``, ``refdata.hst``, ``ufo.hst`` plus the static specification
files (``hullspec.dat``, ``engspec.dat``, ...).
"""

from __future__ import annotations

import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import formats as F
from . import shiplists

# Homeworlds used by the classic PHost master for the standard 500-planet
# galaxy.  They are well distributed and avoid the map edges.
DEFAULT_HOMEWORLDS = [17, 73, 201, 212, 235, 249, 255, 275, 281, 331, 350]

# Native government distribution for government 1..9.  This is the default
# PHost PMASTER weighting: the two extremes (1 and 9) are rarer.  Government 0
# is reserved for planets without natives.
NATIVE_GOV_WEIGHTS = (25, 50, 50, 50, 50, 50, 50, 50, 25)

ASSET_ROOT = Path(__file__).resolve().parent.parent / "assets"


@dataclass
class UniverseInfo:
    game_dir: Path
    races: int
    planets_per_race: int
    seed: int
    homes: list[int]


def _fcode(rng: random.Random) -> bytes:
    return f"{rng.randrange(0, 1000):03d}".encode("ascii")


def _climate(rng: random.Random) -> int:
    return rng.randrange(0, 101)


def _surface_minerals(rng: random.Random) -> tuple[int, int, int, int]:
    return (
        rng.randrange(0, 251),
        rng.randrange(0, 51),
        rng.randrange(0, 41),
        rng.randrange(0, 26),
    )


def _core_minerals(rng: random.Random) -> tuple[int, int, int, int]:
    return (
        rng.randrange(0, 12001),
        rng.randrange(0, 12001),
        rng.randrange(0, 12001),
        rng.randrange(0, 12001),
    )


def _easy_values(rng: random.Random) -> tuple[int, int, int, int]:
    return tuple(rng.randrange(1, 101) for _ in range(4))  # type: ignore[return-value]


def _read_true_hulls(path: Path) -> list[list[int]]:
    raw = path.read_bytes()
    return [list(__import__("struct").unpack_from("<20h", raw, race * 40)) for race in range(11)]


def validate_homes(homes: list[int]) -> list[int]:
    """Return the homeworld list as ints, rejecting anything PHost cannot use."""
    if not isinstance(homes, (list, tuple)):
        raise ValueError("homes: ожидается список номеров планет")
    result = []
    for value in homes:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"homes: {value!r} не является целым числом")
        result.append(value)
    if len(result) != F.MAX_RACE_NUMBER:
        raise ValueError(
            f"homes: нужно ровно {F.MAX_RACE_NUMBER} планет, получено {len(result)}"
        )
    if len(set(result)) != len(result):
        raise ValueError("homes: планеты не должны повторяться")
    bad = [home for home in result if not 1 <= home <= F.MAX_PLANET_NUMBER]
    if bad:
        raise ValueError(
            f"homes: планеты вне диапазона 1..{F.MAX_PLANET_NUMBER}: {bad}"
        )
    return result


def map_homes_from_json(map_path: str | Path) -> list[int] | None:
    """Read homeworlds (1-based planet numbers) from a map's sidecar JSON.

    Maps written by the generator store ``homes`` next to the ``.dat`` file.
    Anything unreadable or invalid is treated as "no homes": the map itself is
    still usable, only the race placement falls back to other settings.
    """
    metadata_path = Path(map_path).with_suffix(".json")
    try:
        data = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return validate_homes(data.get("homes"))
    except ValueError:
        return None


def resolve_map_path(
    map_path: str | Path, maps_root: str | Path | None = None
) -> Path:
    """Resolve a map file and make sure it lives inside the maps library."""
    path = Path(map_path).expanduser().resolve()
    if maps_root is None:
        from .workspace import load_workspace

        workspace = load_workspace()
        root = (workspace.maps_root or workspace.games_root).resolve()
    else:
        root = Path(maps_root).expanduser().resolve()
    if path != root and root not in path.parents:
        raise ValueError(f"карта должна лежать внутри {root}: {path}")
    if not path.exists():
        raise FileNotFoundError(f"файл карты не найден: {path}")
    if not path.is_file():
        raise ValueError(f"это не файл карты: {path}")
    if path.suffix.lower() != ".dat":
        raise ValueError(f"карта должна быть .dat файлом: {path.name}")
    return path


def create_universe(
    game_dir: str | Path,
    *,
    seed: int = 1,
    races: int = F.MAX_RACE_NUMBER,
    planets_per_race: int = 5,
    ships_per_race: int = 2,
    homes: list[int] | None = None,
    force: bool = False,
    assets: Path | None = None,
    map_path: str | Path | None = None,
    maps_root: str | Path | None = None,
    default_homes: list[int] | None = None,
    shiplist: str | None = None,
    shiplists_root: str | Path | None = None,
) -> UniverseInfo:
    """Master a new universe and return metadata about it.

    ``map_path`` selects a prepared XYPlan map from the maps library.  It is
    copied into the game directory before coordinates are read, so planets,
    ships and home worlds all come from that map.  Home worlds are chosen in
    this order: explicit ``homes``, the map JSON ``homes`` (when all 11 are
    valid), ``default_homes`` (the master settings), then the built-in list.

    ``shiplist`` selects an alternative ship-list package from
    ``shiplists_root``.  Without it the built-in ``assets/specs`` files are
    used, exactly as before.

    ``planets_per_race`` and ``ships_per_race`` shape the start: the arena
    uses one planet per race (just the home world) and no ships at all, so
    every race begins with the same single home world and a starbase.
    """
    source_map: Path | None = None
    map_homes: list[int] | None = None
    if map_path is not None:
        source_map = resolve_map_path(map_path, maps_root)
        map_homes = map_homes_from_json(source_map)
    if homes is not None:
        homeworlds = validate_homes(homes)[:races]
    elif map_homes is not None:
        homeworlds = map_homes[:races]
    elif default_homes is not None:
        homeworlds = validate_homes(default_homes)[:races]
    else:
        homeworlds = DEFAULT_HOMEWORLDS[:races]
    game_dir = Path(game_dir).resolve()

    # Resolve the ship list before the game directory is cleaned, so a bad
    # choice never leaves a half-mastered game behind.
    package: shiplists.ShipListInfo | None = None
    if shiplist is not None:
        try:
            package = shiplists.get_shiplist(shiplist, shiplists_root)
        except (OSError, ValueError) as exc:
            raise ValueError(
                f"не удалось выбрать ship-list {shiplist!r}: {exc}"
            ) from exc
        if not package.valid:
            details = "; ".join(package.errors) or "пакет не прошёл проверку"
            raise ValueError(f"ship-list {shiplist!r} невалиден: {details}")

    assets = assets or ASSET_ROOT
    if game_dir.exists() and any(game_dir.iterdir()):
        if not force:
            raise FileExistsError(
                f"{game_dir} is not empty; pass --force to overwrite game data"
            )
        for entry in game_dir.iterdir():
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
    game_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)

    # Static specification files -------------------------------------------
    specs = assets / "specs"
    for name in (
        "beamspec.dat", "engspec.dat", "hullspec.dat", "torpspec.dat",
        "truehull.dat", "race.nm", "planet.nm", "xyplan.dat",
        "hconfig.hst", "oldfig.hst",
    ):
        src = specs / name
        if not src.exists():
            # The repository keeps upper-case names to preserve the original
            # DOS files; match them case-insensitively on Linux.
            matches = [p for p in specs.iterdir() if p.name.lower() == name.lower()]
            if not matches:
                raise FileNotFoundError(f"missing asset {src}")
            src = matches[0]
        shutil.copyfile(src, game_dir / name)

    # PHost support writes the default pconfig.src, so it has to run before
    # the ship-list package: a package pconfig.src must win.  The package
    # also replaces the five .DAT files and the optional race/planet names;
    # its XYPLAN.DAT is deliberately ignored (the map section owns the map).
    _install_phost_support(game_dir, assets)
    if package is not None:
        shiplists.install_shiplist(package, game_dir)

    if source_map is not None:
        # The universe (planet positions, ship start points, home worlds) is
        # built from xyplan.dat, so the selected map must be in place before
        # the coordinates are read.
        shutil.copyfile(source_map, game_dir / F.FN_XYPLAN_DAT)

    coords = F.read_xyplan(game_dir / "xyplan.dat")
    planet_names = F.read_planet_names(game_dir / "planet.nm")

    # Planet list ----------------------------------------------------------
    home_set = set(homeworlds)
    free_ids = [i for i in range(1, F.MAX_PLANET_NUMBER + 1) if i not in home_set]
    rng.shuffle(free_ids)

    owner: dict[int, int] = {
        pid: race for race, pid in enumerate(homeworlds, start=1)
    }
    extra_slots = max(0, planets_per_race - 1)
    for race in range(1, races + 1):
        for _ in range(extra_slots):
            if not free_ids:
                break
            owner[free_ids.pop()] = race

    planets: list[F.Planet] = []
    for pid in range(1, F.MAX_PLANET_NUMBER + 1):
        p = F.Planet(Id=pid, fCode=_fcode(rng), climate=_climate(rng))
        sn, st, sd, sm = _surface_minerals(rng)
        p.eleN, p.eleT, p.eleD, p.eleM = sn, st, sd, sm
        p.resN, p.resT, p.resD, p.resM = _core_minerals(rng)
        p.easyN, p.easyT, p.easyD, p.easyM = _easy_values(rng)
        p.happinessC = 80
        p.happinessN = 80
        if rng.random() < 0.64:
            p.native = rng.randrange(25, 90001)
            p.species = rng.randrange(1, 10)
            p.SPI = rng.choices(range(1, 10), weights=NATIVE_GOV_WEIGHTS, k=1)[0]
        if pid in home_set:
            p.pNum = owner[pid]
            p.mines, p.factories, p.SDI = 100, 150, 100
            p.eleN, p.eleT, p.eleD, p.eleM = 2000, 300, 350, 150
            p.eleC, p.eleS, p.money = 10000, 400, 10000
            p.resN, p.resT, p.resD, p.resM = 3000, 1000, 2000, 650
            p.easyN, p.easyT, p.easyD, p.easyM = 20, 20, 15, 95
            p.taxC = 6
            p.climate = 50
        elif pid in owner:
            p.pNum = owner[pid]
            p.mines, p.factories, p.SDI = 10, 100, 5
            p.eleC, p.eleS = 1000, 0
        planets.append(p)

    F.write_planet_file(game_dir / "pdata.hst", planets)

    # Starbases ------------------------------------------------------------
    bases = [F.Base(ID=i) for i in range(1, F.MAX_PLANET_NUMBER + 1)]
    for pid in homeworlds:
        b = bases[pid - 1]
        b.pNum = owner[pid]
        b.defense = 10
        b.techE = b.techH = b.techW = b.techT = 1
    F.write_base_file(game_dir / "bdata.hst", bases)

    # Ships ----------------------------------------------------------------
    truehulls = _read_true_hulls(game_dir / "truehull.dat")
    ships = [F.Ship(ID=i) for i in range(1, F.MAX_SHIP_NUMBER + 1)]
    ship_index = 0
    for race in range(1, races + 1):
        home = homeworlds[race - 1]
        x, y, _ = coords[home - 1]
        allowed = [h for h in truehulls[race - 1] if h > 0]
        hull = allowed[0] if allowed else 1
        for n in range(max(0, ships_per_race)):
            ship_index += 1
            s = ships[ship_index - 1]
            s.ID = ship_index
            s.pNum = race
            s.fCode = _fcode(rng)
            s.xShip, s.yShip = x, y
            s.eng, s.hull, s.weapon = 1, hull, 1
            s.wbanks, s.crew = 1, 1
            s.nm = f"R{race} {planet_names[home - 1][:8]} {n + 1}".encode("cp1251", errors="replace")
    F.write_ship_file(game_dir / "ship.hst", ships)

    # Mines, galaxy and auxiliary files -----------------------------------
    F.write_mine_file(game_dir / "mines.hst", [F.Mine() for _ in range(F.MAX_MINES_NUMBER)])
    F.write_gen_hst(game_dir / "gen.hst", [1] * races + [0] * (F.MAX_RACE_NUMBER - races))
    F.write_turn_hst(game_dir / "lastturn.hst", 0, b"\x00" * 18)
    (game_dir / "nextturn.hst").write_bytes(b"")
    F.write_xyplan_hst(game_dir / "xyplan.hst", coords)
    F.write_shipxy_file(game_dir / "shipxy.hst", ships)
    F.write_grey_hst(game_dir / "grey.hst")
    (game_dir / "refdata.hst").write_bytes(bytes(166))
    (game_dir / "ufo.hst").write_bytes(bytes(7800))
    # A stable identity that links client directories to this game.  It is
    # deliberately independent of the directory name so copies and backups
    # keep working.  The chosen ship list is recorded there for the UI; when
    # no package was selected the field is simply absent.
    from .linking import GAME_MARKER, ensure_game_marker

    marker = ensure_game_marker(game_dir)
    if package is not None:
        marker["shiplist"] = {
            "id": package.id,
            "name": package.name,
            "version": package.version,
        }
        (game_dir / GAME_MARKER).write_text(
            json.dumps(marker, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return UniverseInfo(
        game_dir=game_dir,
        races=races,
        planets_per_race=planets_per_race,
        seed=seed,
        homes=homeworlds,
    )


def _install_phost_support(game_dir: Path, assets: Path) -> None:
    """Copy the native Linux PHost engine and its runtime files."""
    src = assets / "phost"
    shutil.copy2(src / "phost", game_dir / "phost")
    (game_dir / "phost").chmod(0o755)
    for name in ("plang4.hst", "mission.ini", "wormhole.txt", "pconfig.src"):
        shutil.copyfile(src / name, game_dir / name)
    # ``assets/phost/shiplist`` is dead weight: PHost only reads
    # ``shiplist.txt`` (installed by the ship-list package) in the game root,
    # never a ``shiplist`` subdirectory.  ``config`` is still runtime data.
    dst = game_dir / "config"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src / "config", dst)
