"""Find installed tools, their versions, and who manages them."""

import gzip
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import homebrew
from .latest import line_of


@dataclass(frozen=True)
class Tool:
    language: str
    commands: tuple[str, ...]
    version_args: tuple[str, ...]
    pattern: str


TOOLS = {
    # sdkman is a shell function and fvm/flutter are read from disk, see inspect().
    "fnm": Tool("JavaScript", ("fnm",), ("--version",), r"fnm (\d+\.\d+\.\d+)"),
    "corepack": Tool("JavaScript", ("corepack",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "uv": Tool("Python", ("uv",), ("--version",), r"uv (\d+\.\d+\.\d+)"),
    "rustup": Tool("Rust", ("rustup",), ("--version",), r"rustup (\d+\.\d+\.\d+)"),
    "cargo": Tool("Rust", ("cargo",), ("--version",), r"cargo (\d+\.\d+\.\d+)"),
    "dotnetup": Tool("C#", ("dotnetup",), ("--version",), r"(\d+\.\d+\.\d+(?:-[a-z]+(?:\.\d+)+)?)"),
    "sdkman": Tool("Java", ("sdk",), ("version",), r"(\d+\.\d+\.\d+)"),
    "maven": Tool("Java", ("mvn",), ("--version",), r"Apache Maven (\d+\.\d+\.\d+)"),
    "gradle": Tool("Java", ("gradle",), ("--version",), r"Gradle (\d+\.\d+(?:\.\d+)?)"),
    "kotlin": Tool("Kotlin", ("kotlinc",), ("-version",), r"kotlinc-jvm (\d+\.\d+\.\d+)"),
    "fvm": Tool("Dart", ("fvm",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "dart": Tool("Dart", ("dart",), ("--version",), r"Dart SDK version: (\d+\.\d+\.\d+)"),
    "flutter": Tool("Dart", ("flutter",), ("--version",), r"Flutter (\d+\.\d+\.\d+)"),
    "rbenv": Tool("Ruby", ("rbenv",), ("--version",), r"rbenv (\d+\.\d+\.\d+)"),
    "ruby": Tool("Ruby", ("ruby",), ("--version",), r"ruby (\d+\.\d+\.\d+)"),
    "gem": Tool("Ruby", ("gem",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "bundler": Tool("Ruby", ("bundle", "bundler"), ("--version",), r"(\d+\.\d+\.\d+)"),
    "gcc": Tool("C/C++", ("gcc",), ("--version",), r"(?:gcc|clang).*?(\d+\.\d+\.\d+)"),
    "perl": Tool("Perl", ("perl",), ("--version",), r"\(v(\d+\.\d+\.\d+)\)"),
    "node": Tool("JavaScript", ("node",), ("--version",), r"v(\d+\.\d+\.\d+)"),
    "npm": Tool("JavaScript", ("npm",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "pnpm": Tool("JavaScript", ("pnpm",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "yarn": Tool("JavaScript", ("yarn",), ("--version",), r"(\d+\.\d+\.\d+)"),
    # On Linux and macOS nvm is a shell function, so inspect() reads its files instead.
    "nvm": Tool("JavaScript", ("nvm",), ("version",), r"(\d+\.\d+\.\d+)"),
    "bun": Tool("JavaScript/TypeScript", ("bun",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "deno": Tool("JavaScript/TypeScript", ("deno",), ("--version",), r"deno (\d+\.\d+\.\d+)"),
    "typescript": Tool("TypeScript", ("tsc",), ("--version",), r"Version (\d+\.\d+\.\d+)"),
    "python": Tool("Python", ("python3", "python"), ("--version",), r"Python (\d+\.\d+\.\d+)"),
    "pip": Tool("Python", ("pip3", "pip"), ("--version",), r"pip (\d+\.\d+(?:\.\d+)?)"),
    "go": Tool("Go", ("go",), ("version",), r"go(\d+\.\d+(?:\.\d+)?)"),
    "rust": Tool("Rust", ("rustc",), ("--version",), r"rustc (\d+\.\d+\.\d+)"),
    "dotnet": Tool("C#", ("dotnet",), ("--version",), r"(\d+\.\d+\.\d+)"),
    "java": Tool("Java", ("java",), ("-version",), r"version \"([^\"]+)\""),
    "lua": Tool("Lua", ("lua",), ("-v",), r"Lua(?:JIT)? (\d+\.\d+\.\d+)"),
    "luarocks": Tool("Lua", ("luarocks",), ("--version",), r"luarocks(?:\.\w+)? (\d+\.\d+\.\d+)"),
    "php": Tool("PHP", ("php",), ("--version",), r"PHP (\d+\.\d+\.\d+)"),
    "composer": Tool("PHP", ("composer",), ("--version",), r"Composer version (\d+\.\d+\.\d+)"),
}

# Everything not listed here is a language or runtime.
KINDS = {
    **dict.fromkeys(("fnm", "nvm", "rustup", "dotnetup", "sdkman", "fvm", "corepack", "rbenv"), "version manager"),
    **dict.fromkeys(("npm", "pnpm", "yarn", "pip", "cargo", "maven", "gradle", "composer", "luarocks", "gem", "bundler"), "package manager"),
    "uv": "version + package manager",
    "bun": "runtime + package manager",
}

# Version manager that wins over the detected install method when it is present.
PREFERRED_MANAGERS = {
    "node": "fnm",
    "python": "uv",
    "java": "sdkman",
    "dotnet": "dotnetup",
    "rust": "rustup",
    "kotlin": "sdkman",
    "maven": "sdkman",
    "gradle": "sdkman",
    "flutter": "fvm",
    "ruby": "rbenv",
}


def sdkman_root() -> Path:
    return Path(os.environ.get("SDKMAN_DIR", Path.home() / ".sdkman"))


def current_os() -> str:
    return {"Linux": "linux", "Darwin": "mac", "Windows": "windows"}.get(platform.system(), "linux")


def _extra_dirs() -> list[str]:
    """Usual install folders. MCP clients often start with a minimal PATH."""
    home = Path.home()
    fnm_dirs = [
        home / ".local/share/fnm",
        home / "Library/Application Support/fnm",
        Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "fnm",
    ]
    pnpm_home = os.environ.get("PNPM_HOME")
    local_app = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
    roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
    if os.environ.get("FNM_DIR"):
        fnm_dirs.insert(0, Path(os.environ["FNM_DIR"]))
    dirs = [d / "aliases/default/bin" for d in fnm_dirs]
    dirs += [d / "aliases/default" for d in fnm_dirs]  # Windows layout
    dirs += [d for d in fnm_dirs]  # the fnm binary itself
    dirs += [
        home / ".local/bin",
        home / ".local/share/pnpm",
        home / ".local/share/pnpm/bin",
        home / "Library/pnpm",
        home / "Library/pnpm/bin",
        local_app / "pnpm",  # Windows
        local_app / "pnpm/bin",
        local_app / "Yarn/bin",
        roaming / "npm",  # Windows global npm packages
        home / ".yarn/bin",
        home / ".bun/bin",
        home / ".deno/bin",
        home / ".cargo/bin",
        home / ".dotnetup",
        home / ".local/share/dotnetup/dotnet",
        home / "Library/Application Support/dotnetup/dotnet",  # macOS
        Path("/usr/local/share/dotnet"),  # Microsoft's macOS installer
        home / ".rbenv/shims",
        home / ".rbenv/bin",
        *(home / f".sdkman/candidates/{c}/current/bin" for c in ("java", "kotlin", "maven", "gradle")),
        home / "fvm/bin",
        home / "fvm/default/bin",
        Path("/usr/local/go/bin"),
        Path("/usr/local/bin"),
        Path("/opt/homebrew/bin"),
    ]
    if pnpm_home:
        dirs.append(Path(pnpm_home))
    return [str(d) for d in dirs if d.is_dir()]


def search_path() -> str:
    """PATH without this server\x27s own virtualenv, plus the usual install folders."""
    entries = os.environ.get("PATH", os.defpath).split(os.pathsep)
    if sys.prefix != sys.base_prefix:
        # `uv run` puts our venv first, which would report the wrong Python.
        own = {Path(sys.prefix) / "bin", Path(sys.prefix) / "Scripts"}
        entries = [e for e in entries if Path(e) not in own]
    # Missing folders go before the system ones, as in a normal shell, so that
    # /usr/local/bin and version managers still win over /usr/bin.
    system = next((i for i, e in enumerate(entries) if e in ("/usr/bin", "/bin")), len(entries))
    extra = [d for d in _extra_dirs() if d not in entries]
    merged = entries[:system] + extra + entries[system:]
    return os.pathsep.join(dict.fromkeys(e for e in merged if e))


def run(args: list[str], path: str) -> str:
    """Run a fixed command (never user input) and return stdout plus stderr."""
    env = {**os.environ, "PATH": path, "GOTOOLCHAIN": "local"}  # no toolchain downloads
    env.update(COREPACK_ENABLE_NETWORK="0", COREPACK_ENABLE_DOWNLOAD_PROMPT="0")  # same for Corepack
    env["HOMEBREW_NO_AUTO_UPDATE"] = "1"  # `brew info` must not update anything
    env.pop("VIRTUAL_ENV", None)
    done = subprocess.run(
        args,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=20,
        env=env,
        cwd=Path.home(),  # ignore project files such as global.json or rust-toolchain
        stdin=subprocess.DEVNULL,
    )
    return f"{done.stdout}\n{done.stderr}"


def detect_manager(path: str, system: str) -> str:
    p = path.replace("\\", "/").lower()
    rules = (
        # Before fnm and nvm: these live inside a Node install.
        ("corepack", ("/corepack/",)),
        # Before the rest: `/cellar/fnm/` is a Homebrew formula, not something fnm manages.
        ("brew", ("/cellar/",)),
        ("pnpm", ("/share/pnpm/", "/library/pnpm/", "/appdata/local/pnpm/")),
        ("fnm", ("/fnm/", "fnm_multishells")),
        ("nvm", ("/.nvm/", "/nvm/")),
        ("rbenv", ("/.rbenv/",)),
        # Global npm packages. Homebrew formulas live under /cellar/ instead.
        ("npm", ("/opt/homebrew/lib/node_modules/", "/appdata/roaming/npm/")),
        ("uv", ("/uv/python/",)),
        ("sdkman", ("/.sdkman/",)),
        ("fvm", ("/fvm/",)),
        ("dotnetup", ("dotnetup",)),
        ("rustup", ("/.cargo/bin/",)),
        ("bun", ("/.bun/",)),
        ("deno", ("/.deno/",)),
        ("brew", ("/opt/homebrew/", "/linuxbrew/")),
    )
    for name, needles in rules:
        if any(needle in p for needle in needles):
            return name
    if system == "mac" and pkg_place(path) is not None:
        return "pkg"
    if system == "windows":
        return "winget" if "program files" in p else "unknown"
    if p.startswith(("/usr/local/", "/opt/")):
        return "manual"
    if system == "linux" and p.startswith(("/usr/bin/", "/bin/", "/usr/lib/", "/usr/share/")):
        return "apt" if shutil.which("apt-get") else "system"
    return "unknown"


RECEIPTS = Path("/var/db/receipts")
# macOS installer packages: what they fill, their receipt, and whether the receipt must exist.
# It must where a tarball lands in the same place, such as /usr/local/go.
PKG_PLACES = (
    ("/usr/local/go/", "org.golang.go", True),
    ("/usr/local/bin/node", "org.nodejs.node.pkg", True),
    ("/Library/Java/JavaVirtualMachines/", "*jdk*", False),
    ("/Library/Frameworks/Python.framework/", "org.python.Python.PythonFramework-*", False),
    ("/usr/local/share/dotnet/", "com.microsoft.dotnet*", False),
)


def pkg_place(path: str) -> list[Path] | None:
    """Receipts of the installer that fills this path. None when no installer package owns it."""
    for prefix, pattern, needs_receipt in PKG_PLACES:
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
            found = sorted(RECEIPTS.glob(f"{pattern}.plist"))
            if found or not needs_receipt:
                return found
    return None


def pkg_day(path: str) -> str | None:
    for receipt in pkg_place(path) or []:
        try:
            data = plistlib.loads(receipt.read_bytes())
        except (OSError, ValueError):
            continue
        day = data.get("InstallDate")
        if hasattr(day, "date") and str(data.get("InstallPrefixPath", "")).strip("/") in path:
            return day.date().isoformat()
    return None


def installer_script(path: str, manager: str) -> str | None:
    """Tools that came from the vendor's curl script, which leave a receipt or a known place."""
    name = Path(path).name
    if (manager, name) in (("rustup", "rustup"), ("dotnetup", "dotnetup")):
        return "dipasang lewat skrip curl resmi"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:  # cargo-dist installers (uv) write <config>/<name>/<name>-receipt.json
        data = json.loads((config / name / f"{name}-receipt.json").read_text(encoding="utf-8"))
        same_folder = Path(data["install_prefix"]) == Path(path).parent
        return "dipasang lewat skrip curl resmi" if data["provider"]["source"] == "cargo-dist" and same_folder else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def apt_package(path: str) -> dict | None:
    """Which apt package owns a file, and whether someone asked for that package."""
    search = search_path()
    try:
        owner = run(["dpkg", "-S", path], search).strip().split(":")[0]
        if not owner or " " in owner:
            return None
        essential = run(["dpkg-query", "-W", "-f=${Essential} ${Priority}", owner], search).split()
        auto = run(["apt-mark", "showauto", owner], search).strip() != ""
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {"package": owner, "essential": "yes" in essential or "required" in essential, "auto": auto}


def apt_candidate(package: str) -> str | None:
    """Upstream version apt can install now. It often trails the newest release."""
    try:
        output = run(["apt-cache", "policy", package], search_path())
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"Candidate: (?:\d+:)?(\d+\.\d+\.\d+)", output)
    return match[1] if match else None


APT_LOGS = Path("/var/log/apt")
# Left behind by the Debian and Ubuntu installers, so its date is the day Linux was installed.
INSTALLER = Path("/var/log/installer")


def apt_history() -> list[dict]:
    """Install transactions from apt's logs, oldest first."""
    entries = []
    for file in APT_LOGS.glob("history.log*"):
        try:
            opener = gzip.open if file.suffix == ".gz" else open
            with opener(file, "rt", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        for block in text.split("\n\n"):
            fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
            if "Start-Date" in fields:
                entries.append(
                    {
                        "day": fields["Start-Date"].split()[0],
                        "command": fields.get("Commandline", ""),
                        "by_user": "Requested-By" in fields,
                        "installed": set(re.findall(r"(?:^|\), )([^\s:]+):", fields.get("Install", ""))),
                    }
                )
    return sorted(entries, key=lambda e: e["day"])


def installed_how(package: str) -> str:
    """Came with Linux, asked for by the user, or pulled in by something else."""
    history = apt_history()
    try:
        setup_day = date.fromtimestamp(INSTALLER.stat().st_mtime).isoformat()
    except OSError:
        setup_day = None
    entry = next((e for e in reversed(history) if package in e["installed"]), None)
    if not entry:
        # Base packages are unpacked before apt starts logging.
        if setup_day and history and history[0]["day"] <= setup_day:
            return "bawaan instalasi Linux"
        return "tidak tercatat di log apt"
    day, command = entry["day"], entry["command"]
    if day == setup_day and not entry["by_user"]:
        return f"ikut instalasi Linux ({day})"
    short = command if len(command) <= 80 else command[:77] + "..."
    if package in command.split():
        return f"dipasang lewat `{short}` ({day})"
    return f"ikut otomatis saat `{short}` ({day})"


def brew_candidate(formula: str) -> str | None:
    """Version Homebrew can install now, from its local metadata. It can trail the newest release."""
    path = search_path()
    brew = shutil.which("brew", path=path)
    if not brew:
        return None
    try:
        output = run([brew, "info", "--json=v2", "--formula", formula], path)
        data, _ = json.JSONDecoder().raw_decode(output[output.index("{") :])  # warnings may follow
        return data["formulae"][0]["versions"]["stable"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError, TypeError):
        return None


def rbenv_versions() -> list[str]:
    """Ruby versions ruby-build knows how to build. It trails the newest release."""
    path = search_path()
    exe = shutil.which("rbenv", path=path)
    if not exe:
        return []
    try:
        return re.findall(r"^\s*(\d+\.\d+\.\d+)\s*$", run([exe, "install", "-l"], path), re.MULTILINE)
    except (OSError, subprocess.TimeoutExpired):
        return []


# Tools where Homebrew keeps one formula per release line, such as php@8.4.
BREW_LINES = ("node", "python", "java", "go", "php", "ruby", "lua")


def brew_upgrades(tool: str, formula: str, current: str, target: str) -> bool:
    """True when `brew upgrade <formula>` gets to `target`, false when it needs another formula."""
    if tool not in BREW_LINES or line_of(tool, current) == line_of(tool, target):
        return True
    if "@" in formula:
        return False
    offered = brew_candidate(formula)
    return bool(offered) and line_of(tool, offered) == line_of(tool, target)


# /usr/bin/java only forwards to a registered JDK.
JAVA_STUB = "/usr/bin/java"
JAVA_HOME_TOOL = "/usr/libexec/java_home"


def java_behind_stub() -> str | None:
    """The `java` the macOS stub would start: JAVA_HOME first, then java_home. None without a JDK."""
    homes = [os.environ.get("JAVA_HOME")]
    if not homes[0]:
        try:
            homes = run([JAVA_HOME_TOOL], search_path()).splitlines()
        except (OSError, subprocess.TimeoutExpired):
            return None
    for home in homes:
        if home and home.startswith("/") and (Path(home) / "bin/java").is_file():
            return str(Path(home) / "bin/java")
    return None


def registered_jdk_bins() -> list[str]:
    """bin folders of every JDK macOS knows about."""
    try:
        output = run([JAVA_HOME_TOOL, "-V"], search_path())
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [f"{home}/bin" for home in re.findall(r'" (/.+)$', output, re.MULTILINE)]


# Keg-only Homebrew formulas are not linked into bin, so look for them directly.
BREW_OPT = (Path("/opt/homebrew/opt"), Path("/usr/local/opt"))
KEGS = ("ruby", "ruby@*", "python@*", "openjdk", "openjdk@*", "node@*", "php@*", "lua@*", "go@*")
# On macOS these only open an install dialog until the Command Line Tools are there.
CLT_SHIMS = {"python3", "pip3", "gcc"}
CLT_ORIGIN = "bawaan Command Line Tools Apple"
APPLE_CLANG = "Ini Apple clang dari Command Line Tools, bukan GCC."


def keg_dirs() -> list[str]:
    return [str(d) for root in BREW_OPT for keg in KEGS for d in sorted(root.glob(f"{keg}/bin"))]


def needs_command_line_tools(exe: str) -> bool:
    if current_os() != "mac" or not exe.startswith("/usr/bin/") or Path(exe).name not in CLT_SHIMS:
        return False
    try:
        return "error" in run(["xcode-select", "-p"], search_path()).lower()
    except (OSError, subprocess.TimeoutExpired):
        return True


def other_installs(tool: Tool, active: str | None) -> list[dict]:
    """Further copies next to the one in use, such as the macOS Ruby beside Homebrew's."""
    seen = {os.path.realpath(active)} if active else set()
    path = search_path()
    folders = [*path.split(os.pathsep), *keg_dirs()]
    if "java" in tool.commands:
        seen.add(JAVA_STUB)  # not an install of its own
        folders += registered_jdk_bins()
    # One command per folder: `bundle` and `bundler` side by side are the same install.
    skip = os.path.dirname(active) if active else None
    candidates = [
        next((exe for c in tool.commands if (exe := shutil.which(c, path=folder))), None)
        for folder in folders
        if folder != skip
    ]
    if "gcc" in tool.commands:  # Homebrew GCC is installed as gcc-15, gcc-14, ...
        candidates += [str(p) for root in BREW_OPT for p in sorted(root.glob("gcc*/bin/gcc-[0-9]*"))]
    found = []
    for exe in candidates:
        if not exe or (real := os.path.realpath(exe)) in seen or needs_command_line_tools(exe):
            continue
        seen.add(real)
        copy = {"path": real, "origin": origin(real, detect_manager(real, current_os()), current_os())}
        _read_version(copy, tool, exe, path)
        found.append(copy)
    return found


def origin(path: str, manager: str, system: str) -> str:
    """Tell what came with the computer apart from what the user added."""
    if manager == "apt" and (info := apt_package(path)):
        if info["essential"]:
            return "bawaan instalasi Linux (wajib, jangan dihapus)"
        return installed_how(info["package"])
    if system == "mac" and path.startswith(("/usr/bin/", "/bin/")):
        return CLT_ORIGIN if Path(path).name in CLT_SHIMS else "bawaan macOS"
    if manager == "brew":
        return homebrew.origin(path)
    if manager == "pkg":
        day = pkg_day(path)
        return "dipasang lewat installer .pkg" + (f" ({day})" if day else "")
    if script := installer_script(path, manager):
        return script
    if manager in ("fnm", "uv", "sdkman", "dotnetup", "rustup", "nvm", "fvm", "rbenv"):
        return f"dipasang lewat {manager}"
    return "dipasang sendiri"


def is_corepack_shim(exe: str) -> bool:
    """Windows shims are .cmd files, not links, so the path alone does not show Corepack."""
    if not exe.lower().endswith(".cmd"):
        return False
    try:
        text = Path(exe).read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return False
    return "corepack" in text.lower()


def corepack_home(system: str) -> Path:
    """Same lookup order as Corepack itself."""
    if custom := os.environ.get("COREPACK_HOME"):
        return Path(custom)
    fallback = Path.home() / ("AppData/Local" if system == "windows" else ".cache")
    base = os.environ.get("XDG_CACHE_HOME") or os.environ.get("LOCALAPPDATA") or fallback
    return Path(base) / "node/corepack"


def corepack_info(name: str) -> dict:
    """pnpm and Yarn versions Corepack already holds. Read from disk, nothing is run."""
    home = corepack_home(current_os())
    try:
        default = json.loads((home / "lastKnownGood.json").read_text(encoding="utf-8"))[name].split("+")[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        default = None
    cached = [p.name for p in (home / "v1" / name).glob("[0-9]*")]
    return {
        "available": shutil.which("corepack", path=search_path()) is not None,
        "default_version": default,
        "cached_versions": sorted(cached, key=lambda v: [int(n) for n in re.findall(r"\d+", v)]),
    }


def has_manager(name: str) -> bool:
    if name == "sdkman":  # a shell function, not an executable
        return (sdkman_root() / "bin/sdkman-init.sh").is_file()
    return shutil.which(name, path=search_path()) is not None


def managed_versions(manager: str, tool: str = "java") -> list[str]:
    """Versions the version manager already holds, when it is cheap to ask."""
    if manager == "sdkman":
        root = sdkman_root() / "candidates" / tool
        return sorted(d.name for d in root.glob("*") if d.name != "current")
    commands = {
        "fnm": ["fnm", "ls"],
        "uv": ["uv", "python", "list", "--only-installed"],
        "rustup": ["rustup", "toolchain", "list"],
        "dotnetup": ["dotnet", "--list-sdks"],
        "rbenv": ["rbenv", "versions"],
    }
    if manager not in commands:
        return []
    path = search_path()
    exe = shutil.which(commands[manager][0], path=path)
    if not exe:
        return []
    try:
        output = run([exe, *commands[manager][1:]], path)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in output.splitlines() if line.strip()]


def inspect_nvm() -> dict | None:
    """nvm for Linux and macOS, read from disk. None if it is not installed there."""
    configured = os.environ.get("NVM_DIR")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    roots = [Path(configured)] if configured else [Path.home() / ".nvm", config / "nvm"]
    root = next((r for r in roots if (r / "nvm.sh").is_file()), None)
    brewed = None
    if not root and current_os() == "mac":
        brewed = next((o / "nvm" for o in BREW_OPT if (o / "nvm/nvm.sh").is_file()), None)
    if not root and not brewed:
        return None
    if root:
        script, manager = root / "nvm.sh", "manual"
        try:
            version = json.loads((root / "package.json").read_text())["version"]
        except (OSError, ValueError, KeyError):
            version = None
    else:
        script, manager = Path(os.path.realpath(brewed / "nvm.sh")), "brew"
        found = homebrew.keg(str(script))
        version = found[2].split("_")[0] if found else None
    return {
        "installed": True,
        "version": version,
        "path": str(script),
        "manager": manager,
        "managed_versions": sorted(p.name for p in ((root or roots[0]) / "versions/node").glob("v*")),
    }


def inspect_sdkman() -> dict | None:
    """SDKMAN! is a shell function, so read its version files."""
    script = sdkman_root() / "bin/sdkman-init.sh"
    if not script.is_file():
        return None
    try:
        version = (sdkman_root() / "var/version").read_text(encoding="utf-8").strip()
    except OSError:
        version = None
    return {"installed": True, "version": version, "path": str(script), "manager": "manual"}


def flutter_version(exe: str) -> str | None:
    """Read from disk: running `flutter --version` can rebuild the tool."""
    bin_dir = Path(os.path.realpath(exe)).parent
    try:
        return json.loads((bin_dir / "cache/flutter.version.json").read_text(encoding="utf-8"))["flutterVersion"]
    except (OSError, ValueError, KeyError):
        # A fresh FVM install has no cache yet, but its folder is named after the version.
        folder = bin_dir.parent.name
        return folder if re.fullmatch(r"\d+\.\d+\.\d+", folder) else None


def _read_version(result: dict, tool: Tool, exe: str, path: str) -> None:
    try:
        output = run([exe, *tool.version_args], path)
    except (OSError, subprocess.TimeoutExpired) as error:
        result["error"] = str(error)
        return
    if "Apple clang" in output:
        result["note"] = APPLE_CLANG
    if match := re.search(tool.pattern, output):
        result["version"] = match.group(1)
    else:
        result["error"] = output.strip()[:300]


def inspect(name: str) -> dict:
    tool = TOOLS[name]
    path = search_path()
    kind = KINDS.get(name, "runtime")
    result = {"tool": name, "language": tool.language, "kind": kind, "installed": False}
    if name == "sdkman" and (found_sdkman := inspect_sdkman()):
        return {**result, **found_sdkman}
    if name == "nvm" and (found_nvm := inspect_nvm()):
        return {**result, **found_nvm}
    exe = next((found for c in tool.commands if (found := shutil.which(c, path=path))), None)
    if exe and needs_command_line_tools(exe):
        result["note"] = "Hanya shim macOS. Pasang Command Line Tools: xcode-select --install"
        exe = None
    if name == "java" and current_os() == "mac" and exe == JAVA_STUB:
        exe = java_behind_stub()
        if not exe:
            result["note"] = "Hanya stub macOS, belum ada JDK."
    if current_os() == "mac" and (others := other_installs(tool, exe)):
        result["other_installs"] = others
    if exe:
        real = os.path.realpath(exe)
        # ~/.cargo/bin/rustc is a link to rustup; show the command, not the proxy.
        shown = exe if Path(real).stem == "rustup" else real
        result.update(installed=True, version=None, path=shown)
        result["manager"] = "corepack" if is_corepack_shim(exe) else detect_manager(real, current_os())
        result["origin"] = origin(real, result["manager"], current_os())
        if name == "flutter":
            result["version"] = flutter_version(exe)
            if not result["version"]:
                result["error"] = "Versi belum tercatat. Jalankan `flutter --version` sekali."
        else:
            _read_version(result, tool, exe, path)
    if name in ("pnpm", "yarn"):
        info = corepack_info(name)
        if info["available"] or info["cached_versions"]:
            result["corepack"] = info
            if not exe and info["available"]:
                result["note"] = f"Tidak ada di PATH. Jalankan lewat `corepack {name}`, atau `corepack enable {name}`."
    preferred = PREFERRED_MANAGERS.get(name)
    if preferred and has_manager(preferred):
        result["version_manager"] = preferred
        result["managed_versions"] = managed_versions(preferred, name)
    return result


def inspect_all(names: list[str]) -> list[dict]:
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(inspect, names))
