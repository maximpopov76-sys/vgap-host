"""Workspace settings: root folders and the VPA client location.

The web panel is a local single-admin tool.  Settings live in a small JSON
file so the UI can change them without restarting the server.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKSPACE_FILE = PROJECT_ROOT / "config" / "workspace.json"


def workspace_file() -> Path:
    return Path(os.environ.get("VGAP_WORKSPACE_FILE", DEFAULT_WORKSPACE_FILE)).resolve()


@dataclass
class Workspace:
    games_root: Path
    clients_root: Path
    maps_root: Path | None = None
    vpa_bin: Path | None = None
    vpa_dir: Path | None = None
    shiplists_root: Path | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "games_root": str(self.games_root),
            "clients_root": str(self.clients_root),
            "maps_root": str(self.maps_root) if self.maps_root else None,
            "vpa_bin": str(self.vpa_bin) if self.vpa_bin else None,
            "vpa_dir": str(self.vpa_dir) if self.vpa_dir else None,
            "shiplists_root": (
                str(self.shiplists_root) if self.shiplists_root else None
            ),
        }


def _defaults() -> Workspace:
    games = Path(
        os.environ.get("VGAP_GAMES_DIR", PROJECT_ROOT / "games")
    ).resolve()
    clients = Path(
        os.environ.get("VGAP_CLIENTS_DIR", PROJECT_ROOT / "clients")
    ).resolve()
    maps_raw = os.environ.get("VGAP_MAPS_DIR")
    maps = Path(maps_raw).resolve() if maps_raw else None
    vpa_bin_raw = os.environ.get("VPA_BIN")
    vpa_dir_raw = os.environ.get("VPA_DIR")
    vpa_bin = Path(vpa_bin_raw).resolve() if vpa_bin_raw else None
    vpa_dir = Path(vpa_dir_raw).resolve() if vpa_dir_raw else (
        vpa_bin.parent if vpa_bin else None
    )
    shiplists = Path(
        os.environ.get("VGAP_SHIPLISTS_DIR", PROJECT_ROOT / "shiplists")
    ).resolve()
    return Workspace(games, clients, maps, vpa_bin, vpa_dir, shiplists)


def load_workspace() -> Workspace:
    ws = _defaults()
    path = workspace_file()
    if not path.exists():
        return ws
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ws
    if not isinstance(data, dict):
        return ws
    games = data.get("games_root")
    clients = data.get("clients_root")
    maps = data.get("maps_root")
    # Environment overrides win, which keeps tests and CI predictable.
    if games and not os.environ.get("VGAP_GAMES_DIR"):
        ws.games_root = Path(games).resolve()
    if clients and not os.environ.get("VGAP_CLIENTS_DIR"):
        ws.clients_root = Path(clients).resolve()
    if maps and not os.environ.get("VGAP_MAPS_DIR"):
        ws.maps_root = Path(maps).resolve()
    if data.get("vpa_bin") and not os.environ.get("VPA_BIN"):
        ws.vpa_bin = Path(data["vpa_bin"]).resolve()
    if data.get("vpa_dir") and not os.environ.get("VPA_DIR"):
        ws.vpa_dir = Path(data["vpa_dir"]).resolve()
    if data.get("shiplists_root") and not os.environ.get("VGAP_SHIPLISTS_DIR"):
        ws.shiplists_root = Path(data["shiplists_root"]).resolve()
    if ws.vpa_dir is None and ws.vpa_bin is not None:
        ws.vpa_dir = ws.vpa_bin.parent
    return ws


def save_workspace(ws: Workspace) -> None:
    path = workspace_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"format": 1, **ws.to_dict()}
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def validate_directory(value: str | Path, *, create: bool = False) -> Path:
    path = Path(value).expanduser().resolve()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        raise ValueError(f"каталог не существует: {path}")
    if not path.is_dir():
        raise ValueError(f"это не каталог: {path}")
    return path


def validate_vpa(vpa_bin: str | Path | None, vpa_dir: str | Path | None) -> tuple[Path | None, Path | None]:
    binary = Path(vpa_bin).expanduser().resolve() if vpa_bin else None
    directory = Path(vpa_dir).expanduser().resolve() if vpa_dir else (
        binary.parent if binary else None
    )
    if binary is not None and not binary.exists():
        raise ValueError(f"VPA не найден: {binary}")
    if directory is not None and not directory.is_dir():
        raise ValueError(f"каталог VPA не существует: {directory}")
    return binary, directory


def update_workspace(
    *,
    games_root: str | Path | None = None,
    clients_root: str | Path | None = None,
    maps_root: str | Path | None = None,
    vpa_bin: str | Path | None = None,
    vpa_dir: str | Path | None = None,
    shiplists_root: str | Path | None = None,
) -> Workspace:
    ws = load_workspace()
    if games_root is not None:
        ws.games_root = validate_directory(games_root, create=True)
    if clients_root is not None:
        ws.clients_root = validate_directory(clients_root, create=True)
    if maps_root is not None:
        ws.maps_root = validate_directory(maps_root, create=True)
    if shiplists_root is not None:
        ws.shiplists_root = validate_directory(shiplists_root, create=True)
    if vpa_bin is not None or vpa_dir is not None:
        ws.vpa_bin, ws.vpa_dir = validate_vpa(
            vpa_bin if vpa_bin is not None else ws.vpa_bin,
            vpa_dir if vpa_dir is not None else ws.vpa_dir,
        )
    save_workspace(ws)
    return ws
