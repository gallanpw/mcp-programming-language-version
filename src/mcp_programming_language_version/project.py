"""Read what one project asks for. Files are only read; nothing in the folder is run."""

import json
import re
from pathlib import Path

from . import detect

LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb")
CI_FILES = (".gitlab-ci.yml", "Dockerfile", ".github/workflows/*.yml", ".github/workflows/*.yaml")
# Only matched text is returned, never whole file contents.
VERSION = r"\d+\.\d+\.\d+(?:-[0-9a-z.]+)?"


def _read(path: Path) -> str:
    try:
        if not path.is_file() or path.stat().st_size > 2_000_000:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _package_json(folder: Path) -> dict:
    try:
        data = json.loads(_read(folder / "package.json"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _declared(root: Path) -> dict | None:
    """The nearest `packageManager`, looking upwards like Corepack does."""
    for folder in (root, *root.parents):
        if folder == Path.home():
            break
        value = _package_json(folder).get("packageManager")
        if isinstance(value, str) and (match := re.match(rf"(npm|pnpm|yarn)@({VERSION})", value)):
            return {"tool": match[1], "version": match[2]}
    return None


def _ci(root: Path) -> list[tuple[str, str, str]]:
    found = []
    for pattern in CI_FILES:
        for file in sorted(root.glob(pattern)):
            for tool, version in re.findall(rf"\b(pnpm|yarn)@({VERSION})", _read(file)):
                entry = (file.relative_to(root).as_posix(), tool, version)
                if entry not in found:
                    found.append(entry)
    return found


def _wanted_node(root: Path) -> dict:
    wanted = {}
    for name in (".nvmrc", ".node-version"):
        if match := re.match(r"\s*v?(\d+(?:\.\d+){0,2}|lts/[\w*-]+)", _read(root / name)):
            wanted[name] = match[1]
    engines = _package_json(root).get("engines")
    node = engines.get("node") if isinstance(engines, dict) else None
    if isinstance(node, str) and re.fullmatch(r"[\dxv.<>=^~|* -]{1,60}", node):
        wanted["engines.node"] = node
    return wanted


def check(path: str) -> dict:
    root = Path(path).expanduser()
    if not root.is_dir():
        raise ValueError(f"Bukan folder: {path!r}")
    root = root.resolve()
    declared = _declared(root)
    lockfiles = [name for name in LOCKFILES if (root / name).is_file()]
    ci = _ci(root)
    used = {
        "pnpm": ("node_modules", rf"packageManager\W+pnpm@({VERSION})", "node_modules/.modules.yaml"),
        "yarn": ("yarnPath", rf"yarnPath:.*yarn-({VERSION})\.c?js", ".yarnrc.yml"),
    }
    result = {"path": str(root), "declared": declared, "lockfiles": lockfiles}
    warnings = []

    for tool, (key, pattern, file) in used.items():
        match = re.search(pattern, _read(root / file))
        in_ci = [{"file": f, "version": v} for f, name, v in ci if name == tool]
        is_declared = bool(declared) and declared["tool"] == tool
        has_lock = any(name.startswith(tool) for name in lockfiles)
        if not (match or in_ci or is_declared or has_lock):
            continue
        entry = {}
        info = detect.corepack_info(tool)
        would_use = declared["version"] if is_declared else info["default_version"]
        if would_use:
            entry["corepack_would_use"] = would_use
        if match:
            entry[key] = match[1]
        if in_ci:
            entry["ci"] = in_ci
        result[tool] = entry
        versions = {would_use, match and match[1], *(item["version"] for item in in_ci)} - {None, ""}
        if len(versions) > 1:
            warnings.append(f"Versi {tool} tidak sama: {', '.join(sorted(versions))}.")
        if not declared:
            example = (match and match[1]) or would_use or "X.Y.Z"
            warnings.append(f'Tidak ada `packageManager` di package.json. Contoh: "{tool}@{example}".')

    if len(lockfiles) > 1:
        warnings.append(f"Lebih dari satu lockfile: {', '.join(lockfiles)}.")

    wanted = _wanted_node(root)
    if wanted:
        node = detect.inspect("node")
        result["node"] = {"wanted": wanted, "current": node.get("version")}
        pinned = wanted.get(".nvmrc") or wanted.get(".node-version")
        if pinned and pinned[0].isdigit():
            have = [node.get("version") or "", *node.get("managed_versions", [])]
            same = rf"(^|v){re.escape(pinned)}(\.|\s|$)"
            if not re.search(same, have[0]):
                extra = " Sudah ada di version manager." if any(re.search(same, v) for v in have[1:]) else ""
                warnings.append(f"Project minta Node {pinned}, yang aktif {have[0] or 'tidak ada'}.{extra}")

    result["warnings"] = warnings
    return result
