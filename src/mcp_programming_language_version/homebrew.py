"""Read what Homebrew recorded about its kegs. Nothing here runs anything."""

import json
import re
from datetime import date
from pathlib import Path

# Formulas named differently from the tool.
NAMES = {"java": "openjdk"}


def keg(path: str) -> tuple[Path, str, str] | None:
    """(folder, formula, version) for a path inside the Cellar."""
    match = re.match(r"(.*/Cellar/([^/]+)/([^/]+))/", path)
    return (Path(match[1]), match[2], match[3]) if match else None


def formula_of(tool: str, path: str) -> str | None:
    """The formula that IS this tool. npm inside the `node` keg is not the `node` tool."""
    found = keg(path)
    return found[1] if found and found[1].split("@")[0] == NAMES.get(tool, tool) else None


def receipt(path: str) -> dict:
    found = keg(path)
    if not found:
        return {}
    try:
        data = json.loads((found[0] / "INSTALL_RECEIPT.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_dependency(path: str) -> bool:
    """Pulled in by another formula, not asked for."""
    return receipt(path).get("installed_on_request") is False


def origin(path: str) -> str:
    data = receipt(path)
    time = data.get("time")
    day = f" ({date.fromtimestamp(time).isoformat()})" if isinstance(time, (int, float)) else ""
    if data.get("installed_on_request") is False:
        return f"ikut otomatis sebagai dependensi Homebrew{day}"
    return f"dipasang lewat Homebrew{day}"


def other_kegs(tool: str, path: str) -> list[tuple[str, str]]:
    """(formula, version) of the same tool in other formulas the user asked for."""
    found = keg(path)
    if not found or not formula_of(tool, path):
        return []
    cellar, base = found[0].parent.parent, NAMES.get(tool, tool)
    others = []
    for folder in sorted([*cellar.glob(base), *cellar.glob(f"{base}@*")]):
        if folder.name == found[1]:
            continue
        versions = [v for v in folder.iterdir() if v.is_dir() and not is_dependency(f"{v}/")]
        if versions:
            newest = max(versions, key=lambda v: [int(n) for n in re.findall(r"\d+", v.name)])
            others.append((folder.name, newest.name.split("_")[0]))  # "8.2.35_1" is a rebuild
    return others
