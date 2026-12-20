"""Look up the newest released version of each tool."""

import json
import platform
import re
import tomllib
import urllib.request
from datetime import date

# A release line is what gets patches: 24 for Node, 3.14 for Python. Default is the major number.
LINE_PARTS = {"ruby": 2, "python": 2, "go": 2, "php": 2, "lua": 2, "dotnet": 2}
STABLE = re.compile(r"\d+(\.\d+)+")
NPM_SHORT = "application/vnd.npm.install-v1+json"  # much smaller than the full package document


def fetch(url: str, accept: str = "*/*") -> str:
    headers = {"User-Agent": "mcp-programming-language-version", "Accept": accept}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode()


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def line_of(tool: str, version: str) -> str:
    return ".".join(re.findall(r"\d+", version)[: LINE_PARTS.get(tool, 1)])


def _lines(tool: str, versions) -> dict:
    """Newest stable version of every release line."""
    lines = {}
    for version in sorted((v for v in versions if STABLE.fullmatch(v)), key=_key):
        lines[line_of(tool, version)] = {"latest": version}
    return lines


def _end(entry: dict, eol) -> None:
    """endoflife.date and vendors give a date, or a plain true/false."""
    if isinstance(eol, str):
        entry["supported_until"] = eol
        entry["eol"] = eol <= date.today().isoformat()
    elif isinstance(eol, bool):
        entry["eol"] = eol


def _endoflife(text: str) -> dict:
    lines = {}
    for release in json.loads(text):
        # Java versions carry a build number (21.0.13+11), old Ruby ones a patch level (2.0.0p648).
        lines[release["cycle"]] = entry = {"latest": re.match(r"\d+(\.\d+)*", release["latest"])[0]}
        if release.get("lts"):
            entry["lts"] = True
        _end(entry, release.get("eol"))
    return lines


def _cycles(text: str) -> dict:
    lines = _endoflife(text)
    return {"latest": max((e["latest"] for e in lines.values()), key=_key), "lines": lines}


def _npm(tool: str, *texts: str) -> dict:
    """npm registry documents. The last one decides what "latest" is."""
    documents = [json.loads(t) for t in texts]
    versions = [v for d in documents for v in d["versions"]]
    return {"latest": documents[-1]["dist-tags"]["latest"], "lines": _lines(tool, versions)}


def _github(repo: str, prefix: str) -> str:
    data = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases/latest"))
    return data["tag_name"].removeprefix(prefix)


def _node(text: str, schedule: str = "{}") -> dict:
    # Newest first. Alpha and nightly builds carry a "-" suffix.
    releases = [r for r in json.loads(text) if "-" not in r["version"]]
    lines = _lines("node", [r["version"].lstrip("v") for r in releases])
    for release in releases:
        if release["lts"]:
            lines[line_of("node", release["version"])]["lts"] = True
    for name, dates in json.loads(schedule).items():
        if entry := lines.get(name.lstrip("v")):
            _end(entry, dates.get("end"))
    lts = next(r for r in releases if r["lts"])
    return {
        "latest": releases[0]["version"].lstrip("v"),
        "lts": lts["version"].lstrip("v"),
        "lines": lines,
    }


def _dotnet(text: str) -> dict:
    channels = json.loads(text)["releases-index"]
    lines = {}
    for c in channels:
        lines[c["channel-version"]] = entry = {"latest": c["latest-sdk"]}
        if c["release-type"] == "lts":
            entry["lts"] = True
        _end(entry, c.get("eol-date"))
    supported = [c for c in channels if c["support-phase"] in ("active", "maintenance")]
    supported.sort(key=lambda c: _key(c["channel-version"]), reverse=True)
    result = {"latest": supported[0]["latest-sdk"], "lines": lines}
    lts = next((c for c in supported if c["release-type"] == "lts"), None)
    if lts:
        result["lts"] = lts["latest-sdk"]
    return result


def _java(text: str, cycles: str = "[]") -> dict:
    data = json.loads(text)
    return {
        "latest": str(data["most_recent_feature_release"]),
        "lts": str(data["most_recent_lts"]),
        "lines": _endoflife(cycles),
    }


def _go(text: str) -> dict:
    versions = [r["version"].removeprefix("go") for r in json.loads(text)]
    return {"latest": versions[0], "lines": _lines("go", versions)}


def _lua(text: str) -> dict:
    versions = re.findall(r"lua-(\d+\.\d+\.\d+)\.tar\.gz", text)
    return {"latest": max(versions, key=_key), "lines": _lines("lua", versions)}


def _pip(text: str) -> dict:
    data = json.loads(text)
    return {"latest": data["info"]["version"], "lines": _lines("pip", data["releases"])}


def _composer(text: str) -> dict:
    stable = [r["version"] for r in json.loads(text)["stable"]]
    return {"latest": stable[0], "lines": _lines("composer", stable)}


# Each entry: main source, parser, then extra sources the parser also reads.
def _flutter(text: str) -> dict:
    data = json.loads(text)
    stable = data["current_release"]["stable"]
    return {"latest": next(r["version"] for r in data["releases"] if r["hash"] == stable)}


_FLUTTER_OS = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), "linux")
_RUST = (
    "https://static.rust-lang.org/dist/channel-rust-stable.toml",
    lambda t: {"latest": tomllib.loads(t)["pkg"]["rustc"]["version"].split()[0]},
)

# No single upstream release to compare with: the OS or the tool itself decides.
NO_SOURCE = {"gcc", "perl"}

# dotnetup publishes no version file; its download link redirects to a folder named after the version.
DOTNETUP = "https://aka.ms/dotnet/dotnetup/preview/dotnetup-"


def _dotnetup() -> dict:
    system = {"Darwin": "osx", "Windows": "win"}.get(platform.system(), "linux")
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    url = f"{DOTNETUP}{system}-{arch}" + (".exe" if system == "win" else "")
    request = urllib.request.Request(url, method="HEAD")  # the binary itself is not downloaded
    with urllib.request.urlopen(request, timeout=20) as response:
        final = response.geturl()
    match = re.search(r"/dotnetup/([0-9][0-9a-z.-]*)/", final)
    if not match:
        raise ValueError(f"Versi dotnetup tidak terbaca dari {final}")
    return {"latest": match[1], "source": url}

SOURCES = {
    "node": (
        "https://nodejs.org/dist/index.json",
        _node,
        "https://raw.githubusercontent.com/nodejs/Release/main/schedule.json",
    ),
    "deno": (
        "https://dl.deno.land/release-latest.txt",
        lambda t: {"latest": t.strip().lstrip("v")},
    ),
    "typescript": ("https://registry.npmjs.org/typescript", lambda t: _npm("typescript", t)),
    "npm": ("https://registry.npmjs.org/npm", lambda t: _npm("npm", t)),
    "pnpm": ("https://registry.npmjs.org/pnpm", lambda t: _npm("pnpm", t)),
    # Yarn 1 is the `yarn` package, Yarn 2+ is `@yarnpkg/cli-dist`.
    "yarn": (
        "https://registry.npmjs.org/yarn",
        lambda old, new: _npm("yarn", old, new),
        "https://registry.npmjs.org/@yarnpkg/cli-dist",
    ),
    "pip": ("https://pypi.org/pypi/pip/json", _pip),
    # endoflife.date is third party, but lists every release line in one small file.
    "python": ("https://endoflife.date/api/python.json", _cycles),
    "go": ("https://go.dev/dl/?mode=json", _go),
    "rust": _RUST,
    "cargo": _RUST,  # ships with the Rust toolchain
    "rustup": (
        "https://static.rust-lang.org/rustup/release-stable.toml",
        lambda t: {"latest": tomllib.loads(t)["version"]},
    ),
    "uv": ("https://pypi.org/pypi/uv/json", lambda t: {"latest": json.loads(t)["info"]["version"]}),
    "corepack": (
        "https://registry.npmjs.org/corepack/latest",
        lambda t: {"latest": json.loads(t)["version"]},
    ),
    "sdkman": (
        "https://api.sdkman.io/2/broker/download/sdkman/version/stable",
        lambda t: {"latest": t.strip()},
    ),
    "maven": (
        "https://endoflife.date/api/apache-maven.json",
        lambda t: {"latest": max((r["latest"] for r in json.loads(t) if STABLE.fullmatch(r["latest"])), key=_key)},
    ),
    "gradle": (
        "https://services.gradle.org/versions/current",
        lambda t: {"latest": json.loads(t)["version"]},
    ),
    "dart": (
        "https://storage.googleapis.com/dart-archive/channels/stable/release/latest/VERSION",
        lambda t: {"latest": json.loads(t)["version"]},
    ),
    "flutter": (
        f"https://storage.googleapis.com/flutter_infra_release/releases/releases_{_FLUTTER_OS}.json",
        _flutter,
    ),
    "dotnet": (
        "https://builds.dotnet.microsoft.com/dotnet/release-metadata/releases-index.json",
        _dotnet,
    ),
    "java": (
        "https://api.adoptium.net/v3/info/available_releases",
        _java,
        "https://endoflife.date/api/eclipse-temurin.json",
    ),
    "lua": ("https://www.lua.org/ftp/", _lua),
    "php": ("https://endoflife.date/api/php.json", _cycles),
    "composer": ("https://getcomposer.org/versions", _composer),
    "ruby": ("https://endoflife.date/api/ruby.json", _cycles),
    "gem": (
        "https://rubygems.org/api/v1/versions/rubygems-update/latest.json",
        lambda t: {"latest": json.loads(t)["version"]},
    ),
    "bundler": (
        "https://rubygems.org/api/v1/versions/bundler/latest.json",
        lambda t: {"latest": json.loads(t)["version"]},
    ),
}

GITHUB = {
    "nvm": ("nvm-sh/nvm", "v"),
    "bun": ("oven-sh/bun", "bun-v"),
    "luarocks": ("luarocks/luarocks", "v"),
    "fnm": ("Schniz/fnm", "v"),
    "fvm": ("leoafarias/fvm", ""),
    "rbenv": ("rbenv/rbenv", "v"),
    "kotlin": ("JetBrains/kotlin", "v"),
}


def latest(tool: str) -> dict:
    if tool in GITHUB:
        repo, prefix = GITHUB[tool]
        return {
            "tool": tool,
            "latest": _github(repo, prefix),
            "source": f"https://github.com/{repo}/releases",
        }
    if tool == "dotnetup":
        return {"tool": tool, **_dotnetup()}
    if tool in NO_SOURCE:
        raise ValueError(f"{tool} mengikuti OS atau mengurus dirinya sendiri, tidak ada versi terbaru untuk dibandingkan.")
    url, parse, *extra = SOURCES[tool]
    accept = NPM_SHORT if url.startswith("https://registry.npmjs.org/") else "*/*"
    texts = [fetch(url, accept)]
    for other in extra:
        try:
            texts.append(fetch(other, accept))
        except OSError:
            if tool == "yarn":
                raise
    return {"tool": tool, **parse(*texts), "source": url}
