"""MCP tools. All of them only read; upgrade commands are returned, never run."""

import platform
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from . import cleanup, detect, homebrew, leftovers, project, upgrade
from .latest import NO_SOURCE, latest, line_of

ToolName = Literal[
    "node", "npm", "pnpm", "yarn", "nvm", "pip", "bun", "deno", "typescript", "python", "go", "rust",
    "dotnet", "java", "lua", "luarocks", "php", "composer", "fnm", "corepack", "uv", "rustup", "cargo",
    "dotnetup", "sdkman", "maven", "gradle", "kotlin", "fvm", "dart", "flutter", "gcc", "perl",
    "ruby", "gem", "bundler", "rbenv",
]
OsName = Literal["linux", "mac", "windows"]

mcp = MCPServer(
    "programming-language-version",
    instructions=(
        "Cek versi bahasa pemrograman dan runtime di komputer ini, versi terbaru, "
        "dan perintah upgrade. Server tidak pernah menjalankan upgrade."
    ),
)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def check_versions(tools: list[ToolName] | None = None, check_updates: bool = True) -> list[dict]:
    """Cek versi terpasang, path, cara install, dan saran update. Kosongkan `tools` untuk cek semua.

    Saran update ada di `update` (butuh internet). Tampilkan SEMUA `update.options` ke user:
    `same_line` = patch di jalur yang sedang dipakai (misalnya tetap Node 24), `lts` = LTS terbaru,
    `latest` = rilis terbaru. `update.not_in_repo` = sudah rilis tapi belum bisa dipasang lewat apt, Homebrew, atau ruby-build. `update.current_line` = status dukungan jalur sekarang.
    `check_updates=false` untuk cek lokal saja.

    Cara melaporkan: SEMUA tool masuk tabel (termasuk yang tidak perlu update), dikelompokkan per
    `language`, dengan `kind` (runtime, package manager, version manager) dan `origin`
    (bawaan OS, dipasang user, atau ikut otomatis sebagai dependensi; tampilkan apa adanya).
    `warnings` = sisa yang tertinggal (link rusak, receipt installer); tampilkan beserta perintahnya.
    `note` = catatan penting, misalnya `gcc` di macOS sebenarnya Apple clang; tampilkan juga.
    `other_installs` (macOS) = salinan lain di komputer yang sama; tampilkan juga. Kalau ada `managed_versions`, sebutkan versi yang aktif
    berasal dari mana, misalnya Python sistem vs Python dari uv.
    Sertakan juga perintah hapus: `cleanup` = versi lama yang masih tersimpan (`superseded` = aman
    dihapus, ada patch lebih baru; selain itu mungkin dipakai project), dan `options[].remove_old` =
    hapus versi sekarang SETELAH versi baru terbukti jalan.
    """
    results = detect.inspect_all(list(tools or detect.TOOLS))
    for result in results:
        if old := cleanup.old_versions(result):
            result["cleanup"] = old
        if found := leftovers.warnings(result["tool"]):
            result["warnings"] = found
    if check_updates:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_add_update, results))
    return results


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _add_update(result: dict) -> None:
    """Add `update` to one check result. Tools that are not there are skipped."""
    current = result.get("version") or result.get("corepack", {}).get("default_version")
    if not current or result["tool"] in NO_SOURCE:
        return
    try:
        update = _suggest(result, current)
    except Exception as error:  # one unreachable source must not lose the local results
        update = {"error": str(error)[:200]}
    result["update"] = update


# Tools whose apt package trails upstream, so only offer what the repository has.
APT_PACKAGES = {
    "php": "php{line}-cli",
    "lua": "lua{line}",
    "ruby": "ruby{line}",
    "gem": "ruby-rubygems",
    "bundler": "ruby-bundler",
}


def _suggest(result: dict, current: str) -> dict:
    tool = result["tool"]
    info = latest(tool)
    lines = info.get("lines", {})
    line = line_of(tool, current)
    have = _numbers(current)
    update = {key: info[key] for key in ("latest", "lts") if key in info}
    if line in lines:
        update["current_line"] = {"line": line, **lines[line]}

    def newest(version: str) -> str:
        """Java gives only a major number, so take the full version from its line."""
        return lines.get(line_of(tool, version), {}).get("latest", version)

    wanted = []
    if line in lines:
        wanted.append(("same_line", lines[line]["latest"]))
    for kind in ("lts", "latest"):
        if kind in info:
            target = newest(info[kind])
            # A target on the current line is already covered by `same_line`.
            if line not in lines or line_of(tool, target) != line:
                wanted.append((kind, target))

    options = []
    from_apt = tool in APT_PACKAGES and result.get("manager") == "apt"
    buildable = detect.rbenv_versions() if tool == "ruby" and result.get("version_manager") == "rbenv" else []
    formula = None
    if result.get("manager") == "brew" and not result.get("version_manager"):
        formula = homebrew.formula_of(tool, result.get("path", ""))
    for kind, target in wanted:
        if from_apt and have[: len(_numbers(target))] < _numbers(target):
            package = APT_PACKAGES[tool].format(line=line_of(tool, target))
            offered = detect.apt_candidate(package)
            if not offered or _numbers(offered) <= have:
                update.setdefault("not_in_repo", []).append(
                    f"{target} sudah rilis, tapi repo apt belum punya yang lebih baru (paket {package}: {offered or 'tidak ada'})."
                )
                continue
            if _numbers(offered) < _numbers(target):
                target = offered
        if buildable and have[: len(_numbers(target))] < _numbers(target):
            same_line = [v for v in buildable if line_of(tool, v) == line_of(tool, target) and _numbers(v) > have]
            best = max(same_line, key=_numbers, default=None)
            if not best:
                update.setdefault("not_in_repo", []).append(
                    f"{target} sudah rilis, tapi ruby-build belum bisa memasangnya. Coba `brew upgrade ruby-build`."
                )
                continue
            if _numbers(best) < _numbers(target):
                target = best
        if formula and have[: len(_numbers(target))] < _numbers(target):
            name = formula
            if not detect.brew_upgrades(tool, formula, current, target):
                name = f"{homebrew.NAMES.get(tool, tool)}@{line_of(tool, target)}"
            offered = detect.brew_candidate(name)
            if offered and _numbers(offered) <= have:
                update.setdefault("not_in_repo", []).append(
                    f"{target} sudah rilis, tapi Homebrew belum punya yang lebih baru (formula {name}: {offered}). Coba `brew update`."
                )
                continue
            if offered and _numbers(offered) < _numbers(target):
                target = offered
        newer = have[: len(_numbers(target))] < _numbers(target)
        if newer and target not in (option["target"] for option in options):
            plan = _plan(tool, target, detect.current_os(), result)
            option = {"type": kind, "target": target, "commands": plan["commands"], "notes": plan["notes"]}
            if plan["commands"] and (remove := cleanup.remove_after_upgrade(result, target)):
                option["remove_old"] = remove
            options.append(option)
    update.update(available=bool(options), options=options)
    return update


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def check_project(path: str) -> dict:
    """Versi Node, pnpm, dan Yarn yang diminta satu project, plus ketidakcocokan. `path` = folder project (absolut).

    Hanya membaca file project. Tidak ada yang dijalankan dari folder itu.
    """
    return project.check(path)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def latest_version(tool: ToolName) -> dict:
    """Versi rilis terbaru (dan LTS kalau ada) dari internet, plus `lines`: patch terbaru tiap jalur yang masih didukung."""
    info = latest(tool)
    if lines := info.get("lines"):
        supported = [(k, v) for k, v in lines.items() if not v.get("eol")]
        info["lines"] = dict(sorted(supported, key=lambda item: _numbers(item[0]))[-6:])
    return info


def _arch(system: str) -> str:
    if system != detect.current_os():
        return "arm64" if system == "mac" else "amd64"
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "amd64"


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def upgrade_guide(tool: ToolName, version: str = "latest", target_os: OsName | None = None) -> dict:
    """Perintah untuk pindah ke versi tertentu, "latest", atau "lts". Hanya teks, tidak dijalankan.

    Isi `target_os` hanya kalau panduan untuk komputer lain.
    """
    system = target_os or detect.current_os()
    if version in ("latest", "lts"):
        info = latest(tool)
        if version not in info:
            raise ValueError(f"{tool} tidak punya rilis {version!r}.")
        version = info[version]

    current = detect.inspect(tool) if system == detect.current_os() else {}
    return _plan(tool, version, system, current)


def _plan(tool: str, version: str, system: str, current: dict) -> dict:
    detected = current.get("manager")
    manager = current.get("version_manager") or (
        detected if detected not in (None, "unknown", "system") else None
    )
    corepack = current.get("corepack", {})
    if current.get("installed") is False and corepack.get("available"):
        manager = "corepack"
    if current.get("origin") == "bawaan macOS" and tool in ("ruby", "gem", "bundler") and not current.get("version_manager"):
        manager = "macos"  # Apple's Ruby is left alone
    if tool == "pip" and current.get("origin") == detect.CLT_ORIGIN:
        manager = "macos"  # and Apple's pip too
    manager = manager or upgrade.DEFAULT_MANAGERS[system].get(tool, "self")
    # No pip here but uv is: `python3 -m pip` would only fail.
    if tool == "pip" and current.get("installed") is False and detect.has_manager("uv"):
        manager = "uv"
    path = current.get("path", "")
    brew = None
    if manager == "brew" and (formula := homebrew.formula_of(tool, path)):
        brew = (formula, detect.brew_upgrades(tool, formula, current.get("version") or "", version))
    commands, notes = upgrade.guide(tool, version, system, manager, _arch(system), brew)
    if tool == "rust" and manager == "rustup" and (channel := cleanup.rust_channel(current)):
        commands = [f"rustup update {channel}"]
        notes = [f"Toolchain {channel} mengikuti rilis terbaru di channel itu, tidak perlu menyebut versi."]
    if system == "mac" and system == detect.current_os():
        if current.get("installed") is False:
            commands = [c.replace("brew upgrade ", "brew install ") for c in commands]
        if any(c.startswith("brew ") for c in commands) and not detect.has_manager("brew"):
            notes = [*notes, "Homebrew belum terpasang di komputer ini: https://brew.sh"]
    if path.startswith("/") and path.rsplit("/", 1)[-1] == tool:
        # sudo may not search /usr/local/bin, and -H keeps root-owned files out of the user's home.
        commands, notes = ([t.replace(f"sudo {tool} ", f"sudo -H {path} ") for t in texts] for texts in (commands, notes))
    if manager == "corepack" and current.get("installed") is False:
        notes = [*notes, f"Supaya perintah `{tool}` jalan: corepack enable {tool}"]
    return {
        "tool": tool,
        "os": system,
        "manager": manager,
        "current_version": current.get("version"),
        "target_version": version,
        "commands": commands,
        "notes": notes,
        "executed": False,
    }
