"""Build upgrade commands as text. Nothing here runs them."""

import re

from .latest import line_of

# The version ends up inside shell commands the user may copy, so keep it strict.
VERSION = re.compile(r"\d+(\.\d+){0,3}(\+\d+)?(-[a-z]+(\.\d+)*)?")

DEFAULT_MANAGERS = {
    "linux": {
        "node": "fnm", "python": "uv", "java": "sdkman", "dotnet": "dotnetup",
        "rust": "rustup", "go": "manual", "lua": "apt", "luarocks": "manual", "php": "apt",
        "npm": "npm", "pnpm": "npm", "yarn": "npm", "nvm": "manual", "pip": "self", "ruby": "apt",
    },
    "mac": {
        # sdkman wins when it is there (version_manager); without it, `sdk` commands would fail.
        "node": "fnm", "python": "uv", "java": "brew", "maven": "brew", "gradle": "brew", "kotlin": "brew",
        "dotnet": "dotnetup", "rust": "rustup", "go": "brew", "lua": "brew", "luarocks": "brew", "php": "brew", "ruby": "brew",
        "npm": "npm", "pnpm": "npm", "yarn": "npm", "nvm": "manual", "pip": "self",
    },
    "windows": {
        "node": "fnm", "python": "uv", "java": "winget", "dotnet": "dotnetup",
        "rust": "rustup", "go": "winget", "lua": "winget", "luarocks": "manual", "php": "winget", "ruby": "winget",
        "npm": "npm", "pnpm": "npm", "yarn": "npm", "nvm": "winget", "pip": "self",
    },
}


def _need_full(version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Cara ini butuh versi lengkap X.Y.Z, bukan {version!r}.")


def _node(version: str, system: str, manager: str, major: str) -> tuple[list[str], list[str]] | None:
    if manager == "fnm":
        return [f"fnm install {version}", f"fnm default {version}"], [
            "Buka terminal baru. Paket npm global tidak ikut pindah versi.",
            "Shim pnpm/Yarn dipasang per versi Node: jalankan `corepack enable` lagi.",
        ]
    if manager == "nvm":
        use = f"nvm use {version}" if system == "windows" else f"nvm alias default {version}"
        return [f"nvm install {version}", use], []
    if manager == "brew":
        return [f"brew install node@{major}"], ["node@X keg-only: ikuti petunjuk PATH dari brew."]
    if manager == "winget":
        _need_full(version)
        return [f"winget install --id OpenJS.NodeJS --version {version}"], []
    return None


# Tools that update themselves: (command, winget id, brew formula).
SELF_UPDATE = {
    "uv": ("uv self update", "astral-sh.uv", "uv"),
    "rustup": ("rustup self update", "Rustlang.Rustup", "rustup"),
    "sdkman": ("sdk selfupdate", None, "sdkman-cli"),
    "dotnetup": ("dotnetup self update", None, "dotnetup"),
    "fnm": ("curl -fsSL https://fnm.vercel.app/install | bash -s -- --skip-shell", "Schniz.fnm", "fnm"),
    "fvm": ("curl -fsSL https://fvm.app/install.sh | bash", None, "fvm"),
    "rbenv": ('git -C "$(rbenv root)" pull', None, "rbenv ruby-build"),
}


def _extra(tool: str, version: str, system: str, manager: str) -> tuple[list[str], list[str]] | None:
    """Version managers, build tools, and languages that only need a short answer."""
    if tool in SELF_UPDATE:
        command, winget, formula = SELF_UPDATE[tool]
        if manager == "brew":
            return [f"brew upgrade {formula}"], []
        if system == "windows" and winget:
            return [f"winget upgrade --id {winget}"], []
        if system == "windows" and tool in ("fvm", "sdkman", "rbenv"):
            return [], [f"Lihat panduan install {tool} untuk Windows di situs resminya."]
        notes = ["Baca script-nya dulu."] if command.startswith("curl") else []
        return [command], notes
    if tool == "cargo":
        return ["rustup update stable"], ["cargo ikut toolchain Rust."]
    if tool == "corepack":
        return [f"npm install -g corepack@{version}"], []
    if tool in ("maven", "gradle", "kotlin"):
        if manager == "brew":
            return [f"brew upgrade {tool}"], []
        if system == "windows":
            return [], [f"Unduh {tool} {version} dari situs resminya."]
        return [f"sdk install {tool} {version}", f"sdk default {tool} {version}"], []
    if tool in ("flutter", "dart"):
        notes = ["Dart ikut versi Flutter."] if tool == "dart" else []
        if manager == "fvm" and tool == "flutter":
            return [f"fvm install {version}", f"fvm global {version}"], notes
        if manager == "fvm":
            return [], ["Dart ikut Flutter: update Flutter lewat FVM."]
        if tool == "flutter":
            return ["flutter upgrade"], notes
        if manager == "brew":
            return ["brew upgrade dart"], []
        return [], ["Unduh dari https://dart.dev/get-dart"]
    if tool in ("ruby", "gem", "bundler"):
        return _ruby(tool, version, system, manager)
    if tool in ("gcc", "perl"):
        if tool == "gcc" and system == "mac" and manager != "brew":
            return [], ["Apple clang ikut Command Line Tools: cek `softwareupdate --list`."]
        if manager == "apt":
            return ["sudo apt update", f"sudo apt install --only-upgrade {tool}"], ["Versi mengikuti isi repo apt."]
        if manager == "brew":
            return [f"brew upgrade {tool}"], []
        return [], [f"{tool} mengikuti update sistem operasi."]
    return None


def _ruby(tool: str, version: str, system: str, manager: str) -> tuple[list[str], list[str]]:
    minor = ".".join(version.split(".")[:2])
    if manager == "rbenv" and tool == "ruby":
        _need_full(version)
        return [f"rbenv install {version}", f"rbenv global {version}"], [
            "Versi belum ada di `rbenv install -l`? Perbarui ruby-build: brew upgrade ruby-build",
            "Project dengan .ruby-version tetap memakai versi itu. Kembali ke Ruby Apple: rbenv global system",
        ]
    if manager == "macos":
        if tool == "ruby":
            return ["brew install ruby"], [
                "Ruby bawaan macOS dibiarkan. Ikuti petunjuk PATH dari brew supaya `ruby` memakai versi baru.",
            ]
        return [], [f"Jangan ubah {tool} bawaan macOS. Pasang Ruby dari Homebrew dulu."]
    if manager == "apt":
        package = {"ruby": f"ruby{minor}", "gem": "ruby-rubygems", "bundler": "ruby-bundler"}[tool]
        return ["sudo apt update", f"sudo apt install {package}"], ["Versi mengikuti isi repo apt."]
    if tool == "gem":
        return [f"gem update --system {version}"], []
    if tool == "bundler":
        return [f"gem install bundler -v {version}"], []
    if manager == "brew":
        return ["brew upgrade ruby"], []
    if system == "windows":
        return [f"winget install --id RubyInstallerTeam.RubyWithDevKit.{minor}"], []
    return [], [f"Pasang Ruby {version} lewat paket OS atau https://www.ruby-lang.org/en/downloads/"]


def _java_cask(major: str) -> str:
    """Temurin casks exist per LTS line; `temurin` is the newest release."""
    number = int(major)
    lts = number in (8, 11, 17) or (number >= 21 and (number - 21) % 4 == 0)
    return f"temurin@{number}" if lts else "temurin"


def guide(
    tool: str, version: str, system: str, manager: str, arch: str, brew: tuple[str, bool] | None = None
) -> tuple[list[str], list[str]]:
    """Return (commands, notes).

    `brew` = the formula installed now, and whether `brew upgrade` on it reaches `version`.
    """
    if not VERSION.fullmatch(version):
        raise ValueError(f"Format versi tidak valid: {version!r}")
    parts = version.split("+")[0].split("-")[0].split(".")
    major = parts[0]
    minor = ".".join(parts[:2])
    sudo = "" if system == "windows" else "sudo "

    if manager == "brew" and brew:
        formula, in_place = brew
        if in_place:
            return [f"brew upgrade {formula}" + (" ruby-build" if tool == "rbenv" else "")], []
        notes = ["Formula berversi bisa keg-only: ikuti petunjuk PATH dari brew."]
        if tool == "node" and int(major) >= 25:
            notes.append("Node 25 ke atas tidak membawa Corepack. Untuk pnpm/Yarn: npm install -g corepack, lalu corepack enable.")
        return [f"brew install {formula.split('@')[0]}@{line_of(tool, version)}"], notes

    if extra := _extra(tool, version, system, manager):
        return extra

    if tool == "npm":
        if manager == "apt":
            return ["sudo apt update", "sudo apt install --only-upgrade npm"], [
                "Versi mengikuti isi repo apt.",
            ]
        prefix = sudo if manager == "manual" else ""
        return [f"{prefix}npm install -g npm@{version}"], []

    if tool in ("pnpm", "yarn"):
        if manager == "corepack":
            notes = ["Project dengan `packageManager` di package.json tetap memakai versi itu."]
            if system == "windows":
                notes.append("`corepack enable` bisa butuh terminal Administrator.")
            return [f"corepack install -g {tool}@{version}"], notes
        if manager == "brew":
            return [f"brew upgrade {tool}"], [f"Homebrew tidak bisa memilih versi {tool} tertentu."]
        if manager == "apt":
            return [], ["Paket apt sering tertinggal. Hapus dulu, lalu pasang lewat npm atau Corepack."]
        prefix = sudo if manager == "manual" else ""
        if tool == "pnpm":
            if manager == "pnpm":
                return [f"pnpm self-update {version}"], []
            return [f"{prefix}npm install -g pnpm@{version}"], []
        if major == "1":
            return [f"{prefix}npm install -g yarn@{version}"], []
        return [
            f"{prefix}npm install -g corepack",
            f"{prefix}corepack enable",
            f"corepack install -g yarn@{version}",
        ], [
            "Yarn 2 ke atas dipasang lewat Corepack, bukan paket npm `yarn`.",
            "Kalau Yarn 1 sudah terpasang lewat npm: npm uninstall -g yarn",
        ]

    if tool == "nvm":
        if system == "windows":
            return ["winget install --id CoreyButler.NVMforWindows"], [
                "nvm-windows project terpisah dengan nomor versi sendiri.",
            ]
        if manager == "brew":
            return ["brew upgrade nvm"], []
        _need_full(version)
        url = f"https://raw.githubusercontent.com/nvm-sh/nvm/v{version}/install.sh"
        return [f"curl -o- {url} | bash"], [
            "Baca script-nya dulu. Buka terminal baru setelahnya.",
            "Kalau sudah pakai fnm, nvm tidak perlu.",
        ]

    if tool == "pip":
        if manager == "apt":
            return ["sudo apt update", "sudo apt install --only-upgrade python3-pip"], [
                "Jangan upgrade pip sistem dengan pip. Versi mengikuti isi repo apt.",
            ]
        if manager == "brew":
            return ["brew upgrade python"], ["pip dari Homebrew ikut versi paket python."]
        if manager == "macos":
            return [], ["pip bawaan macOS jangan diubah. Pakai venv atau uv."]
        if manager == "uv":
            return [], ["Dengan uv, pip tidak perlu dipasang atau di-upgrade. Pakai `uv pip` atau `uv add`."]
        python = "py" if system == "windows" else "python3"
        return [f"{python} -m pip install --upgrade pip=={version}"], [
            "Kalau muncul `externally-managed-environment`, jangan dipaksa. Pakai venv atau uv.",
        ]

    if tool == "typescript":
        return [f"npm install -g typescript@{version}"], [
            f"Untuk satu project saja: npm install -D typescript@{version}",
        ]

    if tool == "bun":
        if manager == "brew":
            return ["brew upgrade bun"], ["Homebrew tidak bisa memilih versi Bun tertentu."]
        _need_full(version)
        if system == "windows":
            return [f"iex \"& {{$(irm https://bun.sh/install.ps1)}} -Version {version}\""], []
        return [f"curl -fsSL https://bun.sh/install | bash -s \"bun-v{version}\""], [
            "Untuk versi terbaru cukup: bun upgrade",
        ]

    if tool == "deno":
        if manager == "brew":
            return ["brew upgrade deno"], ["Homebrew tidak bisa memilih versi Deno tertentu."]
        _need_full(version)
        return [f"deno upgrade {version}"], []

    if tool == "composer":
        if manager == "brew":
            return ["brew upgrade composer"], []
        prefix = sudo if manager == "manual" else ""
        return [f"{prefix}composer self-update {version}"], [
            f"Batal: {prefix}composer self-update --rollback",
        ]

    if tool == "node" and (commands := _node(version, system, manager, major)):
        steps, notes = commands
        if int(major) >= 25:
            notes = [*notes, "Node 25 ke atas tidak membawa Corepack. Untuk pnpm/Yarn: npm install -g corepack, lalu corepack enable."]
        return steps, notes

    if tool == "python":
        if manager == "pkg":
            return [], [f"Python.org: unduh installer macOS versi {version} dari https://www.python.org/downloads/macos/ lalu buka."]
        if manager == "uv":
            return [f"uv python install {version}", f"uv python pin --global {version}"], [
                "python3 bawaan sistem tidak berubah. Jalankan lewat `uv run`.",
                "Project yang punya .python-version tetap memakai versi di file itu.",
            ]
        if manager == "brew":
            return [f"brew install python@{minor}"], []
        if manager == "winget":
            return [f"winget install --id Python.Python.{minor}"], []
        if manager == "apt":
            return [], ["Jangan ganti python3 bawaan sistem. Pasang uv, lalu pakai uv."]

    if tool == "java":
        if manager == "sdkman":
            return [
                "sdk list java",
                "sdk install java <IDENTIFIER>",
                "sdk default java <IDENTIFIER>",
            ], [f"Ganti <IDENTIFIER> dengan baris versi {version} dari `sdk list java`, misalnya yang berakhiran -tem."]
        if manager == "brew":
            return [f"brew install openjdk@{major}"], ["openjdk dari Homebrew keg-only: ikuti petunjuk symlink dari brew."]
        if manager == "pkg" and system == "mac":
            return [], [
                f"Unduh installer .pkg Java {version} dari https://adoptium.net/temurin/releases atau https://www.oracle.com/java/technologies/downloads/ lalu buka (minta password).",
                f"Atau lewat Homebrew: brew install --cask {_java_cask(major)} (kalau cask sudah ada: brew upgrade --cask ...).",
                "`java` memakai versi tertinggi yang terdaftar, atau yang ditunjuk JAVA_HOME.",
            ]
        if manager == "winget":
            return [f"winget install --id EclipseAdoptium.Temurin.{major}.JDK"], []
        if manager == "apt":
            return ["sudo apt update", f"sudo apt install openjdk-{major}-jdk"], []

    if tool == "dotnet":
        if manager == "dotnetup":
            return [f"dotnetup sdk install {version}"], [
                "SDK lama tetap ada. Cek dengan `dotnetup list`.",
                "Perbarui semua yang dilacak: dotnetup update",
            ]
        if manager == "winget":
            return [f"winget install --id Microsoft.DotNet.SDK.{major}"], []
        if manager == "brew":
            return ["brew upgrade --cask dotnet-sdk"], ["Cask hanya menyediakan versi terbaru."]
        if manager == "apt":
            return ["sudo apt update", f"sudo apt install dotnet-sdk-{major}.0"], [
                "Di Debian butuh repo paket Microsoft.",
            ]

    if tool == "rust":
        if manager == "rustup":
            return [f"rustup toolchain install {version}", f"rustup default {version}"], [
                "Untuk selalu ikut rilis stabil: rustup default stable && rustup update",
            ]
        if manager == "brew":
            return ["brew upgrade rust"], ["Homebrew tidak bisa memilih versi Rust tertentu."]

    if tool == "go":
        if manager == "pkg" and system == "mac":
            _need_full(version)
            archive = f"go{version}.darwin-{arch}.pkg"
            return [f"curl -fLO https://go.dev/dl/{archive}", f"shasum -a 256 {archive}", f"open {archive}"], [
                "Cocokkan hasil shasum dengan daftar di https://go.dev/dl/ sebelum membuka installer.",
                "Installer menimpa /usr/local/go, tidak ada yang perlu dihapus. Buka terminal baru, lalu `go version`.",
            ]
        if manager == "manual":
            if system == "windows":
                return [], ["Unduh installer .msi versi itu dari https://go.dev/dl/"]
            _need_full(version)
            goos = "darwin" if system == "mac" else "linux"
            archive = f"go{version}.{goos}-{arch}.tar.gz"
            return [
                f"curl -fLO https://go.dev/dl/{archive}",
                f"sudo mv /usr/local/go /usr/local/go.before-{version}",
                f"sudo tar -C /usr/local -xzf {archive}",
                "go version",
            ], [
                f"Cocokkan checksum dengan `{'shasum -a 256' if system == 'mac' else 'sha256sum'}` dan daftar di https://go.dev/dl/ sebelum ekstrak.",
                f"Pastikan /usr/local/go.before-{version} belum ada. Hapus setelah versi baru terbukti jalan.",
            ]
        if manager == "brew":
            return ["brew upgrade go"], [f"Versi tertentu: brew install go@{minor}"]
        if manager == "apt":
            return ["sudo apt update", f"sudo apt install golang-{minor}-go"], [
                f"Binary ada di /usr/lib/go-{minor}/bin. Repo apt sering tertinggal.",
            ]
        if manager == "winget":
            _need_full(version)
            return [f"winget install --id GoLang.Go --version {version}"], []

    if tool == "lua":
        if manager == "apt":
            return [
                "sudo apt update",
                f"apt-cache policy lua{minor}",
                f"sudo apt install lua{minor} liblua{minor}-dev",
                f"sudo update-alternatives --set lua-interpreter /usr/bin/lua{minor}",
            ], ["Versi patch mengikuti isi repo apt."]
        if manager == "brew":
            return ["brew install lua"], ["Versi lama tersedia sebagai lua@X.Y."]
        if manager == "winget":
            return ["winget install --id DEVCOM.Lua"], ["Versi mengikuti paket winget."]
        if manager == "manual" and system != "windows":
            _need_full(version)
            return [
                f"curl -fLO https://www.lua.org/ftp/lua-{version}.tar.gz",
                f"tar xzf lua-{version}.tar.gz",
                f"cd lua-{version}",
                "make all test",
                "sudo make install",
            ], ["Source Lua tidak punya ./configure."]

    if tool == "luarocks":
        if manager == "brew":
            return ["brew upgrade luarocks"], []
        if system == "windows":
            return [], ["Unduh binary dari https://luarocks.github.io/luarocks/releases/"]
        _need_full(version)
        return [
            f"curl -fLO https://luarocks.org/releases/luarocks-{version}.tar.gz",
            f"tar xzf luarocks-{version}.tar.gz",
            f"cd luarocks-{version}",
            "./configure && make && sudo make install",
            "hash -r",
        ], [
            "Butuh make, gcc, unzip, dan header Lua (liblua X.Y-dev).",
            "Kalau ada beberapa Lua: ./configure --lua-version=X.Y",
        ]

    if tool == "php":
        if manager == "apt":
            return [
                "sudo apt update",
                f"apt-cache policy php{minor}-cli",
                f"sudo apt install php{minor}-cli",
                f"sudo update-alternatives --set php /usr/bin/php{minor}",
            ], [
                "Kalau versi tidak ada di repo, perlu repo pihak ketiga: packages.sury.org/php (Debian) atau ppa:ondrej/php (Ubuntu).",
            ]
        if manager == "brew":
            return [f"brew install php@{minor}"], []
        if manager == "winget":
            return [f"winget install --id PHP.PHP.{minor}"], []

    if system == "mac" and manager in ("manual", "pkg"):
        how = "lewat installer .pkg" if manager == "pkg" else "manual"
        return [], [f"{tool} dipasang {how}. Unduh versi {version} dari situs resminya."]

    return [], [f"Belum ada panduan untuk {tool} dengan {manager!r} di {system}. Lihat situs resminya."]
