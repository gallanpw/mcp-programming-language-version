"""Things left behind on macOS: dead links and installer receipts of programs that are gone.

Text only. The commands are returned for the user to read and run, never run here.
"""

import re
import shlex
from pathlib import Path

from . import detect

BIN = Path("/usr/local/bin")
FRAMEWORKS = Path("/Library/Frameworks/Python.framework/Versions")
GO_BINARY = Path("/usr/local/go/bin/go")
# Links named after a tool that are not one of its commands.
ALIASES = {"pnpx": "pnpm", "yarnpkg": "yarn", "npx": "npm"}


def _belongs_to(tool: str, name: str) -> bool:
    """`python3.13t` and `python3t-config` are Python's, `gemini` is not gem's."""
    if ALIASES.get(name) == tool:
        return True
    for command in map(re.escape, detect.TOOLS[tool].commands):
        if re.fullmatch(rf"{command}(?:[\d.]+t?|t)?(?:-\w+)*", name):
            return True
    return False


def dead_links(tool: str) -> list[Path]:
    try:
        entries = sorted(BIN.iterdir())
    except OSError:
        return []
    return [p for p in entries if p.is_symlink() and not p.exists() and _belongs_to(tool, p.name)]


def stale_receipts(tool: str) -> list[tuple[str, list[str]]]:
    """(what it was, receipt ids) for installer packages whose files are gone."""
    receipts = detect.RECEIPTS
    if tool == "python":
        versions = {m[1] for p in receipts.glob("org.python.Python.PythonFramework-*.plist") if (m := re.search(r"-(\d+\.\d+)\.plist$", p.name))}
        found = []
        for version in sorted(versions):
            if not (FRAMEWORKS / version).is_dir():
                label = f"Python.org {version}"
                if Path(f"/Applications/Python {version}").is_dir():
                    label += f" (folder /Applications/Python {version} juga masih ada, hapus sendiri kalau tidak dipakai)"
                found.append((label, sorted(p.stem for p in receipts.glob(f"org.python.Python.*-{version}.plist"))))
        return found
    if tool == "node":
        ids = sorted(p.stem for p in receipts.glob("org.nodejs.*.plist"))
        return [("Node.js .pkg", ids)] if ids and not (BIN / "node").is_file() else []
    if tool == "go":
        return [("Go .pkg", ["org.golang.go"])] if (receipts / "org.golang.go.plist").is_file() and not GO_BINARY.exists() else []
    return []


def warnings(tool: str) -> list[str]:
    if detect.current_os() != "mac":
        return []
    found = []
    if links := dead_links(tool):
        names = ", ".join(p.name for p in links)
        found.append(
            f"Link rusak di {BIN} ({names}): tujuannya sudah tidak ada. "
            f"Hapus: sudo rm {' '.join(shlex.quote(str(p)) for p in links)}"
        )
    for label, ids in stale_receipts(tool):
        forget = " && ".join(f"sudo pkgutil --forget {i}" for i in ids)
        found.append(f"Sisa installer {label}: programnya sudah tidak ada, receipt-nya masih tercatat. Lupakan: {forget}")
    return found
