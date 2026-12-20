"""Old versions that stay behind, and the commands that remove them. Text only, nothing runs."""

import json
import os
import re
from pathlib import Path

from . import detect, homebrew
from .latest import line_of

SYSTEM_BIN = Path("/usr/bin")
GO_PARENT = Path("/usr/local")


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version.split("+")[0]))


def _fvm_versions() -> Path:
    return Path(os.environ.get("FVM_CACHE_PATH") or Path.home() / "fvm") / "versions"


def _cache_remove(tool: str, version: str, system: str) -> str:
    folder = detect.corepack_home(system) / "v1" / tool / version
    if system == "windows":
        return f'Remove-Item -Recurse -Force "{folder}"'
    return f'rm -rf "{folder}"'


def _go_version(folder: Path) -> str:
    try:
        return (folder / "VERSION").read_text(encoding="utf-8").split()[0].removeprefix("go")
    except (OSError, IndexError):
        return folder.name


def _dotnet_remove(result: dict, version: str) -> str | None:
    """`dotnetup sdk uninstall` takes an install spec, not any installed version.

    A version without its own spec goes away when dotnetup next removes a spec. Removing an exact
    pin that a channel such as `lts` also covers does that without losing an SDK.
    """
    manifest = Path(result.get("path", "")).parent.parent / "dotnetup_manifest.json"
    try:
        roots = json.loads(manifest.read_text(encoding="utf-8"))["dotnetRoots"]
        specs = [s["versionOrChannel"] for r in roots for s in r["installSpecs"] if s["component"] == "SDK"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if version in specs:
        return f"dotnetup sdk uninstall {version}"
    current = result.get("version")
    if version != current and current in specs and {"lts", "latest"} & set(specs):
        return f"dotnetup sdk uninstall {current}"
    return None


def _rbenv_versions(managed: list[str]) -> list[str]:
    """Versions from `rbenv versions`. The line for the system Ruby has no number."""
    return [m[1] for line in managed if (m := re.match(r"\*?\s*(\d+\.\d+\.\d+)(?:\s|$)", line))]


def _installed(result: dict) -> list[tuple[str, str]]:
    """(version, remove command) for every copy that is NOT the one in use."""
    tool = result["tool"]
    current = result.get("version")
    manager = result.get("version_manager") or result.get("manager")
    managed = result.get("managed_versions", [])
    system = detect.current_os()

    if tool == "node" and manager in ("fnm", "nvm"):
        found = []
        for line in managed:
            match = re.search(r"v(\d+\.\d+\.\d+)", line)
            if match and match[1] != current and "default" not in line:
                found.append((match[1], f"{manager} uninstall {match[1]}"))
        return found
    if tool == "ruby" and manager == "rbenv":
        return [(v, f"rbenv uninstall {v}") for v in _rbenv_versions(managed) if v != current]
    if tool == "python" and manager == "uv":
        versions = {
            match[1]
            for line in managed
            if "uv/python" in line.replace("\\", "/") and (match := re.match(r"cpython-(\d+\.\d+\.\d+)-", line))
        }
        return [(v, f"uv python uninstall {v}") for v in versions if v != current]
    if tool == "rust" and manager == "rustup":
        names = [line.split()[0] for line in managed if "active" not in line and "default" not in line]
        return [(name, f"rustup toolchain uninstall {name}") for name in names]
    if manager == "sdkman":
        root = detect.sdkman_root() / "candidates" / tool
        active = os.path.basename(os.path.realpath(root / "current"))
        return [(name, f"sdk uninstall {tool} {name}") for name in managed if name != active]
    if tool == "dotnet" and manager == "dotnetup":
        versions = [line.split()[0] for line in managed]
        return [(v, command) for v in versions if v != current and (command := _dotnet_remove(result, v))]
    if tool in ("pnpm", "yarn"):
        info = result.get("corepack", {})
        keep = {current, info.get("default_version")}
        return [(v, _cache_remove(tool, v, system)) for v in info.get("cached_versions", []) if v not in keep]
    if tool == "go":
        # The folder is named after the upgrade, but holds the version from before it.
        return [(_go_version(p), f"sudo rm -rf {p}") for p in sorted(GO_PARENT.glob("go.before-*"))]
    if tool in ("lua", "php", "ruby") and manager == "apt" and current:
        found = []
        for binary in sorted(SYSTEM_BIN.glob(f"{tool}[0-9].[0-9]")):
            version = binary.name.removeprefix(tool)
            info = detect.apt_package(str(binary))
            # Removing a dependency can take other packages with it, so leave those alone.
            if version != line_of(tool, current) and info and not (info["auto"] or info["essential"]):
                package = f"{tool}{version}" + ("-cli" if tool == "php" else "")
                found.append((version, f"sudo apt remove {package}"))
        return found
    if tool == "flutter" and manager == "fvm":
        active = Path(result.get("path", "")).parent.parent.name
        return [
            (p.name, f"fvm remove {p.name}")
            for p in sorted(_fvm_versions().glob("*"))
            if p.is_dir() and p.name not in (active, current)
        ]
    if manager == "brew":
        return [
            (version, f"brew uninstall {formula}")
            for formula, version in homebrew.other_kegs(tool, result.get("path", ""))
        ]
    return []


def rust_channel(result: dict) -> str | None:
    """`stable` when the active toolchain follows a channel, None when it is pinned to a version."""
    active = next((m for m in result.get("managed_versions", []) if "active" in m), "")
    match = re.match(r"(stable|beta|nightly)-(?!\d)", active)
    return match[1] if match else None


def old_versions(result: dict) -> list[dict]:
    """Copies that are not in use. `superseded` means a newer patch of the same line is installed."""
    tool = result["tool"]
    found = _installed(result)
    others = [version for version, _ in found] + [result.get("version") or ""]
    items = []
    for version, command in sorted(found):
        superseded = bool(numbers(version)) and any(
            line_of(tool, other) == line_of(tool, version) and numbers(other) > numbers(version)
            for other in others
            if other
        )
        items.append({"version": version, "superseded": superseded, "command": command})
    return items


def remove_after_upgrade(result: dict, target: str) -> str | None:
    """Command that removes the version in use now, once the new one works.

    None when the upgrade overwrites the old version.
    """
    tool = result["tool"]
    current = result.get("version") or result.get("corepack", {}).get("default_version")
    manager = result.get("version_manager") or result.get("manager")
    if not current:
        return None
    if tool == "node" and manager in ("fnm", "nvm"):
        return f"{manager} uninstall {current}"
    if tool == "ruby" and manager == "rbenv" and current in _rbenv_versions(result.get("managed_versions", [])):
        return f"rbenv uninstall {current}"
    if tool == "python" and manager == "uv" and "uv/python" in result.get("path", "").replace("\\", "/"):
        return f"uv python uninstall {current}"
    if tool == "rust" and manager == "rustup":
        # `rustup update stable` replaces the toolchain in place, so there is no old one to remove.
        active = next((m for m in result.get("managed_versions", []) if "active" in m), None)
        return None if rust_channel(result) or not active else f"rustup toolchain uninstall {active.split()[0]}"
    if manager == "sdkman":
        root = detect.sdkman_root() / "candidates" / tool
        return f"sdk uninstall {tool} {os.path.basename(os.path.realpath(root / 'current'))}"
    if tool == "dotnet" and manager == "dotnetup":
        return _dotnet_remove(result, current)
    if tool in ("pnpm", "yarn") and (manager == "corepack" or result.get("corepack")):
        return _cache_remove(tool, current, detect.current_os())
    if tool == "flutter" and manager == "fvm":
        return f"fvm remove {Path(result.get('path', '')).parent.parent.name}"
    if tool == "go" and manager == "manual" and detect.current_os() != "windows":
        return f"sudo rm -rf /usr/local/go.before-{target}"
    if tool in ("lua", "php", "ruby") and manager == "apt" and line_of(tool, target) != line_of(tool, current):
        info = detect.apt_package(result.get("path", ""))
        if not info or info["auto"] or info["essential"]:
            return None
        return f"sudo apt remove {tool}{line_of(tool, current)}" + ("-cli" if tool == "php" else "")
    if manager == "brew":
        path = result.get("path", "")
        formula = homebrew.formula_of(tool, path)
        if not formula or homebrew.is_dependency(path):
            return None
        action = "cleanup" if detect.brew_upgrades(tool, formula, current, target) else "uninstall"
        return f"brew {action} {formula}"
    return None
