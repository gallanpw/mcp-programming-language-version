import json
import os
import plistlib
import sys
from datetime import datetime
from typing import get_args

import anyio
import pytest
from mcp import Client, StdioServerParameters

from mcp_programming_language_version import cleanup, detect, homebrew, latest, project, server, upgrade


@pytest.mark.parametrize(
    ("path", "system", "expected"),
    [
        ("/home/a/.local/share/fnm/node-versions/v24.0.0/installation/bin/node", "linux", "fnm"),
        ("/home/a/.local/share/uv/python/cpython-3.15/bin/python3.15", "linux", "uv"),
        ("/home/a/.sdkman/candidates/java/21-tem/bin/java", "linux", "sdkman"),
        ("/home/a/.local/share/dotnetup/dotnet/dotnet", "linux", "dotnetup"),
        ("/home/a/.cargo/bin/rustup", "linux", "rustup"),
        ("/usr/local/go/bin/go", "linux", "manual"),
        ("/opt/homebrew/Cellar/go/1.27/bin/go", "mac", "brew"),
        ("C:\\Program Files\\Go\\bin\\go.exe", "windows", "winget"),
    ],
)
def test_detect_manager(path, system, expected):
    assert detect.detect_manager(path, system) == expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/home/a/.local/share/fnm/node-versions/v24.0.0/installation/lib/node_modules/corepack/dist/pnpm.js", "corepack"),
        ("/home/a/.local/share/fnm/node-versions/v24.0.0/installation/lib/node_modules/npm/bin/npm-cli.js", "fnm"),
        ("/home/a/.local/share/pnpm/pnpm", "pnpm"),
    ],
)
def test_detect_js_package_manager(path, expected):
    assert detect.detect_manager(path, "linux") == expected


def test_nvm_is_read_from_disk(monkeypatch, tmp_path):
    (tmp_path / "nvm.sh").write_text("")
    (tmp_path / "package.json").write_text('{"version": "0.40.3"}')
    (tmp_path / "versions/node/v24.1.0").mkdir(parents=True)
    monkeypatch.setenv("NVM_DIR", str(tmp_path))
    found = detect.inspect("nvm")
    assert found["installed"] and found["version"] == "0.40.3"
    assert found["managed_versions"] == ["v24.1.0"]


def test_every_tool_is_exposed_and_has_a_source():
    names = set(detect.TOOLS)
    assert set(get_args(server.ToolName)) == names
    assert set(latest.SOURCES) | set(latest.GITHUB) | latest.NO_SOURCE | {"dotnetup"} == names


def test_package_manager_commands():
    commands, _ = upgrade.guide("yarn", "4.1.0", "linux", "fnm", "amd64")
    assert commands[-1] == "corepack install -g yarn@4.1.0"
    commands, _ = upgrade.guide("yarn", "1.22.22", "linux", "fnm", "amd64")
    assert commands == ["npm install -g yarn@1.22.22"]
    commands, _ = upgrade.guide("pnpm", "10.1.0", "linux", "corepack", "amd64")
    assert commands == ["corepack install -g pnpm@10.1.0"]
    commands, _ = upgrade.guide("pip", "26.0", "linux", "apt", "amd64")
    assert "python3-pip" in commands[-1]


def test_own_venv_is_not_searched(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    monkeypatch.setenv("PATH", f"{tmp_path}/venv/bin:/usr/bin")
    entries = detect.search_path().split(":")
    assert f"{tmp_path}/venv/bin" not in entries
    assert "/usr/bin" in entries


@pytest.mark.parametrize("bad", ["1.0; rm -rf ~", "1.0 && id", "$(id)", "1.0\nid", "latest", ""])
def test_guide_rejects_unsafe_version(bad):
    with pytest.raises(ValueError):
        upgrade.guide("node", bad, "linux", "fnm", "amd64")


def test_guide_commands():
    commands, _ = upgrade.guide("node", "24.1.0", "linux", "fnm", "amd64")
    assert commands == ["fnm install 24.1.0", "fnm default 24.1.0"]
    commands, _ = upgrade.guide("go", "1.27.3", "mac", "manual", "arm64")
    assert "go1.27.3.darwin-arm64.tar.gz" in commands[0]
    with pytest.raises(ValueError):
        upgrade.guide("go", "1.27", "linux", "manual", "amd64")


def test_every_tool_and_os_has_an_answer():
    for tool in detect.TOOLS:
        for system, managers in upgrade.DEFAULT_MANAGERS.items():
            commands, notes = upgrade.guide(tool, "1.2.3", system, managers.get(tool, "self"), "amd64")
            assert commands or notes
            assert not any("Belum ada panduan" in note for note in notes), (tool, system)


def test_parsers():
    node = latest._node(json.dumps([{"version": "v25.1.0", "lts": False}, {"version": "v24.2.0", "lts": "K"}]))
    assert (node["latest"], node["lts"]) == ("25.1.0", "24.2.0")
    assert latest._lua("lua-5.4.9.tar.gz lua-5.5.1.tar.gz lua-5.10.0.tar.gz")["latest"] == "5.10.0"


def test_parsers_skip_prereleases_and_odd_entries():
    releases = [{"version": "v27.0.0-alpha.1", "lts": False}, {"version": "v26.1.0", "lts": "K"}]
    assert latest._node(json.dumps(releases))["latest"] == "26.1.0"
    cycles = [{"cycle": "8.6", "latest": "8.6.1", "eol": "2999-01-01"}, {"cycle": "7.4", "latest": "7.4.33", "eol": "2022-11-28"}]
    php = latest._cycles(json.dumps(cycles))
    assert php["latest"] == "8.6.1"
    assert php["lines"]["7.4"]["eol"] and not php["lines"]["8.6"]["eol"]


def test_release_lines():
    releases = [{"version": v, "lts": lts} for v, lts in (("v26.1.0", "L"), ("v24.3.0", "K"), ("v24.2.0", "K"), ("v25.9.0", False))]
    node = latest._node(json.dumps(releases), json.dumps({"v24": {"end": "2999-04-30"}}))
    assert node["lines"]["24"] == {"latest": "24.3.0", "lts": True, "supported_until": "2999-04-30", "eol": False}
    assert "lts" not in node["lines"]["25"]
    old = {"versions": {"1.22.22": {}}, "dist-tags": {"latest": "1.22.22"}}
    new = {"versions": {"4.9.0": {}, "4.10.0": {}, "5.0.0-rc.1": {}}, "dist-tags": {"latest": "4.10.0"}}
    yarn = latest._npm("yarn", json.dumps(old), json.dumps(new))
    assert yarn == {"latest": "4.10.0", "lines": {"1": {"latest": "1.22.22"}, "4": {"latest": "4.10.0"}}}
    assert latest.line_of("python", "3.14.11") == "3.14"


def test_extra_dirs_go_before_system_dirs(monkeypatch):
    monkeypatch.setattr(detect, "_extra_dirs", lambda: ["/usr/local/bin"])
    monkeypatch.setenv("PATH", "/home/a/bin:/usr/bin:/bin")
    assert detect.search_path() == "/home/a/bin:/usr/local/bin:/usr/bin:/bin"


def test_upgrade_guide_resolves_latest(monkeypatch):
    monkeypatch.setattr(server, "latest", lambda tool: {"latest": "9.9.9"})
    result = server.upgrade_guide("bun", target_os="windows")
    assert result["target_version"] == "9.9.9"
    assert result["executed"] is False
    with pytest.raises(ValueError):
        server.upgrade_guide("bun", "lts")


def test_missing_pip_points_to_uv(monkeypatch):
    monkeypatch.setattr(detect, "inspect", lambda name: {"installed": False})
    monkeypatch.setattr(detect, "has_manager", lambda name: True)
    result = server.upgrade_guide("pip", "26.0")
    assert result["manager"] == "uv" and result["commands"] == []


def test_stdio_round_trip():
    """Start the real server the way an MCP client does, with a minimal environment."""

    async def main():
        params = StdioServerParameters(command=sys.executable, args=["-c", "from mcp_programming_language_version import main; main()"])
        async with Client(params) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool("check_versions", {"tools": ["python"], "check_updates": False})
            return tools, result

    tools, result = anyio.run(main)
    assert tools == {"check_versions", "check_project", "latest_version", "upgrade_guide"}
    assert not result.is_error
    found = result.structured_content["result"][0]
    assert found["installed"] and ".venv" not in found["path"]


@pytest.mark.parametrize(
    ("path", "system", "expected"),
    [
        ("C:\\Users\\a\\AppData\\Local\\pnpm\\pnpm.exe", "windows", "pnpm"),
        ("C:\\Users\\a\\AppData\\Roaming\\npm\\yarn.cmd", "windows", "npm"),
        ("/Users/a/Library/pnpm/pnpm", "mac", "pnpm"),
        ("/opt/homebrew/lib/node_modules/pnpm/bin/pnpm.cjs", "mac", "npm"),
        ("/opt/homebrew/Cellar/pnpm/11.0.0/libexec/lib/node_modules/pnpm/bin/pnpm.cjs", "mac", "brew"),
        ("/opt/homebrew/Cellar/corepack/0.34.0/libexec/lib/node_modules/corepack/dist/yarn.js", "mac", "corepack"),
    ],
)
def test_detect_js_package_manager_mac_and_windows(path, system, expected):
    assert detect.detect_manager(path, system) == expected


def test_windows_corepack_shim(tmp_path):
    shim = tmp_path / "pnpm.cmd"
    shim.write_text('node "%~dp0\\node_modules\\corepack\\dist\\pnpm.js" %*')
    assert detect.is_corepack_shim(str(shim))
    shim.write_text('node "%~dp0\\node_modules\\pnpm\\bin\\pnpm.cjs" %*')
    assert not detect.is_corepack_shim(str(shim))


def test_corepack_home_per_os(monkeypatch, tmp_path):
    for name in ("COREPACK_HOME", "XDG_CACHE_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(detect.Path, "home", lambda: tmp_path)
    assert detect.corepack_home("linux") == tmp_path / ".cache/node/corepack"
    assert detect.corepack_home("mac") == tmp_path / ".cache/node/corepack"
    assert detect.corepack_home("windows") == tmp_path / "AppData/Local/node/corepack"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert detect.corepack_home("windows") == tmp_path / "local/node/corepack"


@pytest.fixture
def corepack_cache(monkeypatch, tmp_path):
    cache = tmp_path / "corepack"
    for version in ("9.15.4", "11.25.0"):
        (cache / "v1/pnpm" / version).mkdir(parents=True)
    (cache / "lastKnownGood.json").write_text('{"pnpm": "11.25.0+sha512.abc"}')
    monkeypatch.setenv("COREPACK_HOME", str(cache))


def test_corepack_info(corepack_cache):
    info = detect.corepack_info("pnpm")
    assert info["default_version"] == "11.25.0"
    assert info["cached_versions"] == ["9.15.4", "11.25.0"]
    assert detect.corepack_info("yarn")["cached_versions"] == []


def test_upgrade_guide_uses_corepack_when_not_on_path(monkeypatch):
    monkeypatch.setattr(detect, "inspect", lambda name: {"installed": False, "corepack": {"available": True}})
    result = server.upgrade_guide("pnpm", "11.25.0")
    assert result["manager"] == "corepack"
    assert result["commands"] == ["corepack install -g pnpm@11.25.0"]


def test_check_project(corepack_cache, monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "inspect", lambda name: {"version": "24.1.0", "managed_versions": ["* v24.1.0"]})
    root = tmp_path / "app"
    (root / "node_modules").mkdir(parents=True)
    (root / "package.json").write_text('{"engines": {"node": ">=22"}}')
    (root / "node_modules/.modules.yaml").write_text('{"packageManager": "pnpm@11.25.0"}')
    (root / ".gitlab-ci.yml").write_text("- corepack prepare pnpm@9.15.4 --activate")
    (root / ".nvmrc").write_text("22\n")
    (root / "pnpm-lock.yaml").write_text("")
    (root / "package-lock.json").write_text("{}")
    found = project.check(str(root))
    assert found["declared"] is None
    assert found["pnpm"] == {
        "corepack_would_use": "11.25.0",
        "node_modules": "11.25.0",
        "ci": [{"file": ".gitlab-ci.yml", "version": "9.15.4"}],
    }
    assert found["node"]["wanted"] == {".nvmrc": "22", "engines.node": ">=22"}
    assert found["lockfiles"] == ["package-lock.json", "pnpm-lock.yaml"]
    warnings = " ".join(found["warnings"])
    for text in ("packageManager", "9.15.4", "Lebih dari satu lockfile", "Node 22"):
        assert text in warnings


def test_check_project_reads_yarn_and_parent(corepack_cache, monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "inspect", lambda name: {"version": "24.1.0"})
    child = tmp_path / "repo/packages/web"
    child.mkdir(parents=True)
    (tmp_path / "repo/package.json").write_text('{"packageManager": "yarn@4.5.0+sha512.abc"}')
    (child / "package.json").write_text("{}")
    (child / ".yarnrc.yml").write_text("yarnPath: .yarn/releases/yarn-4.4.0.cjs\n")
    found = project.check(str(child))
    assert found["declared"] == {"tool": "yarn", "version": "4.5.0"}
    assert found["yarn"] == {"corepack_would_use": "4.5.0", "yarnPath": "4.4.0"}
    with pytest.raises(ValueError):
        project.check(str(tmp_path / "missing"))


def test_check_versions_suggests_updates(monkeypatch):
    found = [
        {"tool": "bun", "installed": True, "version": "1.4.5", "manager": "bun"},
        {"tool": "node", "installed": True, "version": "24.22.1", "version_manager": "fnm"},
        {"tool": "java", "installed": True, "version": "21.0.13.1", "version_manager": "sdkman"},
        {"tool": "yarn", "installed": False, "corepack": {"available": True, "default_version": "1.22.22"}},
        {"tool": "nvm", "installed": False},
        {"tool": "deno", "installed": True, "version": "2.0.0"},
    ]
    def line(version, **extra):
        return {"latest": version, **extra}

    releases = {
        "bun": {"latest": "1.4.5"},
        "node": {
            "latest": "26.1.0",
            "lts": "26.1.0",
            "lines": {"24": line("24.23.0", lts=True), "26": line("26.1.0", lts=True)},
        },
        "java": {
            "latest": "26",
            "lts": "25",
            "lines": {"21": line("21.0.14"), "25": line("25.0.5"), "26": line("26.0.2")},
        },
        "yarn": {"latest": "4.9.0", "lines": {"1": line("1.22.22"), "4": line("4.9.0")}},
    }
    monkeypatch.setattr(detect, "inspect_all", lambda names: found)
    monkeypatch.setattr(server, "latest", lambda tool: releases[tool])
    bun, node, java, yarn, nvm, deno = server.check_versions()

    def targets(result):
        return [(option["type"], option["target"]) for option in result["update"]["options"]]

    assert targets(bun) == [] and not bun["update"]["available"]
    assert targets(node) == [("same_line", "24.23.0"), ("lts", "26.1.0")]
    assert node["update"]["current_line"] == {"line": "24", "latest": "24.23.0", "lts": True}
    assert node["update"]["options"][0]["commands"] == ["fnm install 24.23.0", "fnm default 24.23.0"]
    assert targets(java) == [("same_line", "21.0.14"), ("lts", "25.0.5"), ("latest", "26.0.2")]
    assert targets(yarn) == [("latest", "4.9.0")]
    assert yarn["update"]["options"][0]["commands"] == ["corepack install -g yarn@4.9.0"]
    assert "update" not in nvm
    assert "error" in deno["update"]


def test_node_without_corepack_is_mentioned():
    for manager in ("fnm", "nvm", "brew"):
        _, notes = upgrade.guide("node", "26.1.0", "mac", manager, "arm64")
        assert any("Corepack" in note for note in notes)
    _, notes = upgrade.guide("node", "24.1.0", "mac", "fnm", "arm64")
    assert not any("Corepack" in note for note in notes)


def test_cleanup_keeps_versions_in_use():
    node = {
        "tool": "node", "version": "24.24.0", "version_manager": "fnm",
        "managed_versions": ["* v22.24.0", "* v24.22.1", "* v24.24.0 default", "* system"],
    }
    assert cleanup.old_versions(node) == [
        {"version": "22.24.0", "superseded": False, "command": "fnm uninstall 22.24.0"},
        {"version": "24.22.1", "superseded": True, "command": "fnm uninstall 24.22.1"},
    ]
    assert cleanup.remove_after_upgrade(node, "26.1.0") == "fnm uninstall 24.24.0"


def test_cleanup_never_touches_system_python_or_active_rust():
    python = {
        "tool": "python", "version": "3.14.11", "version_manager": "uv", "path": "/usr/bin/python3.14",
        "managed_versions": [
            "cpython-3.15.1-linux-x86_64-gnu     .local/share/uv/python/cpython-3.15/bin/python3.15",
            "cpython-3.13.17-linux-x86_64-gnu    /usr/bin/python3.13",
        ],
    }
    assert [item["version"] for item in cleanup.old_versions(python)] == ["3.15.1"]
    assert cleanup.remove_after_upgrade(python, "3.15.3") is None
    rust = {
        "tool": "rust", "version": "1.99.1", "version_manager": "rustup",
        "managed_versions": ["stable-x86_64 (active, default)", "1.90.0-x86_64"],
    }
    assert [item["command"] for item in cleanup.old_versions(rust)] == ["rustup toolchain uninstall 1.90.0-x86_64"]


def test_cleanup_apt_side_by_side_and_go(monkeypatch, tmp_path):
    for name in ("lua5.1", "lua5.5"):
        (tmp_path / name).touch()
    (tmp_path / "go.before-1.27.5").mkdir()
    (tmp_path / "go.before-1.27.5/VERSION").write_text("go1.27.3\ntime 2026-01-01\n")
    monkeypatch.setattr(cleanup, "SYSTEM_BIN", tmp_path)
    monkeypatch.setattr(cleanup, "GO_PARENT", tmp_path)
    monkeypatch.setattr(detect, "apt_package", lambda path: {"auto": False, "essential": False})
    lua = {"tool": "lua", "version": "5.5.1", "manager": "apt"}
    assert [item["command"] for item in cleanup.old_versions(lua)] == ["sudo apt remove lua5.1"]
    go = {"tool": "go", "version": "1.27.5", "manager": "manual"}
    assert cleanup.old_versions(go)[0]["version"] == "1.27.3"
    assert cleanup.old_versions(go)[0]["superseded"]
    assert cleanup.old_versions(go)[0]["command"] == f"sudo rm -rf {tmp_path}/go.before-1.27.5"


def test_overriding_installs_have_nothing_to_remove():
    for tool in ("composer", "bun", "npm"):
        result = {"tool": tool, "version": "1.0.0", "manager": "manual"}
        assert cleanup.old_versions(result) == []
        assert cleanup.remove_after_upgrade(result, "2.0.0") is None


def test_origin_and_apt_dependencies(monkeypatch, tmp_path):
    info = {"auto": True, "essential": False}
    monkeypatch.setattr(detect, "apt_package", lambda path: info)
    monkeypatch.setattr(detect, "installed_how", lambda package: f"cek {package}")
    info["package"] = "gcc"
    assert detect.origin("/usr/bin/gcc", "apt", "linux") == "cek gcc"
    (tmp_path / "lua5.1").touch()
    monkeypatch.setattr(cleanup, "SYSTEM_BIN", tmp_path)
    assert cleanup.old_versions({"tool": "lua", "version": "5.5.1", "manager": "apt"}) == []
    info.update(auto=False, essential=True)
    assert "wajib" in detect.origin("/usr/bin/perl", "apt", "linux")
    assert detect.origin("/usr/bin/perl", "unknown", "mac") == "bawaan macOS"
    assert detect.origin("/home/a/.bun/bin/bun", "bun", "linux") == "dipasang sendiri"


def test_sudo_commands_use_full_path(monkeypatch):
    found = {"installed": True, "version": "2.10.3", "manager": "manual", "path": "/usr/local/bin/composer"}
    monkeypatch.setattr(detect, "inspect", lambda name: found)
    monkeypatch.setattr(detect, "current_os", lambda: "linux")
    result = server.upgrade_guide("composer", "2.11.4")
    assert result["commands"] == ["sudo -H /usr/local/bin/composer self-update 2.11.4"]
    assert "sudo -H /usr/local/bin/composer self-update --rollback" in result["notes"][0]


def test_flutter_version_without_running_flutter(tmp_path):
    exe = tmp_path / "versions/3.50.3/bin/flutter"
    exe.parent.mkdir(parents=True)
    exe.touch()
    assert detect.flutter_version(str(exe)) == "3.50.3"
    (exe.parent / "cache").mkdir()
    (exe.parent / "cache/flutter.version.json").write_text('{"flutterVersion": "3.50.4"}')
    assert detect.flutter_version(str(exe)) == "3.50.4"


def test_dotnetup_uninstall_needs_an_install_spec(tmp_path):
    result = {
        "tool": "dotnet", "version": "10.0.405", "version_manager": "dotnetup",
        "path": str(tmp_path / "dotnet/dotnet"),
        "managed_versions": ["10.0.404 [x]", "10.0.405 [x]"],
    }
    specs = [{"component": "SDK", "versionOrChannel": v} for v in ("lts", "10.0.405")]
    (tmp_path / "dotnetup_manifest.json").write_text(json.dumps({"dotnetRoots": [{"installSpecs": specs}]}))
    assert cleanup.old_versions(result) == [
        {"version": "10.0.404", "superseded": True, "command": "dotnetup sdk uninstall 10.0.405"}
    ]
    del specs[1]
    (tmp_path / "dotnetup_manifest.json").write_text(json.dumps({"dotnetRoots": [{"installSpecs": specs}]}))
    assert cleanup.old_versions(result) == []


def test_dotnetup_preview_versions(monkeypatch):
    found = {"tool": "dotnetup", "installed": True, "version": "0.3.0-preview.1.100.1", "manager": "dotnetup"}
    monkeypatch.setattr(detect, "inspect_all", lambda names: [found])
    monkeypatch.setattr(server, "latest", lambda tool: {"latest": "0.3.0-preview.1.200.1"})
    [result] = server.check_versions(["dotnetup"])
    assert result["update"]["options"][0]["commands"] == ["dotnetup self update"]


def test_apt_only_suggests_what_the_repo_has(monkeypatch):
    found = {"tool": "php", "installed": True, "version": "8.4.28", "manager": "apt"}
    info = {"latest": "8.6.1", "lines": {"8.4": {"latest": "8.4.29"}, "8.6": {"latest": "8.6.1"}}}
    monkeypatch.setattr(detect, "inspect_all", lambda names: [found])
    monkeypatch.setattr(detect, "apt_candidate", {"php8.4-cli": "8.4.28", "php8.6-cli": "8.6.0"}.get)
    monkeypatch.setattr(server, "latest", lambda tool: info)
    [result] = server.check_versions(["php"])
    assert [option["target"] for option in result["update"]["options"]] == ["8.6.0"]
    assert "8.4.29" in result["update"]["not_in_repo"][0]


def test_installed_how_reads_apt_history(monkeypatch, tmp_path):
    (tmp_path / "history.log").write_text(
        "Start-Date: 2026-08-30  15:17:57\nCommandline: apt-get install task-desktop\n"
        "Install: python3.14:amd64 (3.14.1, automatic)\n\n"
        "Start-Date: 2026-12-19  11:45:17\nCommandline: apt install lua5.5 luarocks\nRequested-By: a (1000)\n"
        "Install: lua5.5:amd64 (5.5.1), gcc:amd64 (16.2, automatic)\n"
    )
    marker = tmp_path / "installer"
    marker.touch()
    setup = datetime(2026, 8, 30, 15, 22).timestamp()
    os.utime(marker, (setup, setup))
    monkeypatch.setattr(detect, "APT_LOGS", tmp_path)
    monkeypatch.setattr(detect, "INSTALLER", marker)
    assert detect.installed_how("python3.14") == "ikut instalasi Linux (2026-08-30)"
    assert detect.installed_how("lua5.5") == "dipasang lewat `apt install lua5.5 luarocks` (2026-12-19)"
    assert detect.installed_how("gcc") == "ikut otomatis saat `apt install lua5.5 luarocks` (2026-12-19)"
    assert detect.installed_how("perl-modules") == "bawaan instalasi Linux"


def test_apt_latest_version_has_no_repo_warning(monkeypatch):
    found = {"tool": "lua", "installed": True, "version": "5.5.1", "manager": "apt"}
    monkeypatch.setattr(detect, "inspect_all", lambda names: [found])
    monkeypatch.setattr(detect, "apt_candidate", lambda package: "5.5.1")
    monkeypatch.setattr(server, "latest", lambda tool: {"latest": "5.5.1", "lines": {"5.5": {"latest": "5.5.1"}}})
    [result] = server.check_versions(["lua"])
    assert "not_in_repo" not in result["update"] and not result["update"]["available"]


def test_ruby_from_apt(monkeypatch):
    found = [
        {"tool": "ruby", "installed": True, "version": "3.3.14", "manager": "apt"},
        {"tool": "gem", "installed": True, "version": "4.0.1", "manager": "apt"},
    ]
    releases = {
        "ruby": {"latest": "3.4.2", "lines": {"3.3": {"latest": "3.3.14"}, "3.4": {"latest": "3.4.2"}}},
        "gem": {"latest": "4.0.9"},
    }
    monkeypatch.setattr(detect, "inspect_all", lambda names: found)
    monkeypatch.setattr(detect, "apt_candidate", {"ruby-rubygems": "4.0.5"}.get)
    monkeypatch.setattr(server, "latest", lambda tool: releases[tool])
    ruby, gem = server.check_versions(["ruby", "gem"])
    assert ruby["update"]["options"] == [] and "ruby3.4" in ruby["update"]["not_in_repo"][0]
    assert gem["update"]["options"][0]["commands"][-1] == "sudo apt install ruby-rubygems"


def test_endoflife_versions_with_suffixes():
    releases = [{"cycle": "3.4", "latest": "3.4.2"}, {"cycle": "2.0", "latest": "2.0.0p648"}, {"cycle": "21", "latest": "21.0.13+11"}]
    lines = latest._cycles(json.dumps(releases))["lines"]
    assert lines["2.0"]["latest"] == "2.0.0" and lines["21"]["latest"] == "21.0.13"


def test_mac_lists_system_and_homebrew_ruby(monkeypatch, tmp_path):
    system, keg = tmp_path / "system", tmp_path / "opt/ruby/bin"
    for folder in (system, keg):
        folder.mkdir(parents=True)
        (folder / "ruby").write_text(f"#!/bin/sh\necho ruby {'2.6.10' if folder == system else '3.4.1'}\n")
        (folder / "ruby").chmod(0o755)
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "search_path", lambda: str(system))
    monkeypatch.setattr(detect, "BREW_OPT", (tmp_path / "opt",))
    found = detect.inspect("ruby")
    assert found["version"] == "2.6.10"
    assert [copy["version"] for copy in found["other_installs"]] == ["3.4.1"]


def test_mac_system_ruby_is_left_alone(monkeypatch):
    found = {"installed": True, "version": "2.6.10", "manager": "unknown", "origin": "bawaan macOS"}
    monkeypatch.setattr(detect, "inspect", lambda name: found)
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    assert server.upgrade_guide("ruby", "3.4.1")["commands"] == ["brew install ruby"]
    assert server.upgrade_guide("gem", "4.0.0")["commands"] == []


def test_mac_shim_without_command_line_tools(monkeypatch):
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "run", lambda args, path: "xcode-select: error: unable to get active developer directory")
    assert detect.needs_command_line_tools("/usr/bin/python3")
    assert not detect.needs_command_line_tools("/usr/bin/ruby")


def _script(path, line):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho '{line}'\n")
    path.chmod(0o755)
    return path


def _keg(cellar, formula, version, requested=True):
    folder = cellar / formula / version
    (folder / "bin").mkdir(parents=True)
    (folder / "INSTALL_RECEIPT.json").write_text(json.dumps({"installed_on_request": requested}))
    return folder


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/opt/homebrew/Cellar/fnm/1.39.0/bin/fnm", "brew"),
        ("/usr/local/Cellar/dotnetup/1.0.0/bin/dotnetup", "brew"),
        ("/Library/Java/JavaVirtualMachines/jdk-25.jdk/Contents/Home/bin/java", "pkg"),
    ],
)
def test_detect_manager_on_mac(path, expected):
    assert detect.detect_manager(path, "mac") == expected


def test_homebrew_dependencies_and_other_kegs(monkeypatch, tmp_path):
    cellar = tmp_path / "Cellar"
    php = str(_keg(cellar, "php@8.4", "8.4.27_1") / "bin/php")
    _keg(cellar, "php@8.2", "8.2.35_1")
    _keg(cellar, "php@8.1", "8.1.0", requested=False)
    jdk = str(_keg(cellar, "openjdk", "26.0.1", requested=False) / "bin/java")
    assert homebrew.formula_of("java", jdk) == "openjdk"
    assert homebrew.formula_of("npm", str(cellar / "node/24.0.0/bin/npm")) is None
    assert "dependensi" in detect.origin(jdk, "brew", "mac")
    assert detect.origin(php, "brew", "mac") == "dipasang lewat Homebrew"

    monkeypatch.setattr(detect, "brew_candidate", lambda formula: None)
    found = {"tool": "php", "version": "8.4.27", "manager": "brew", "path": php}
    assert [item["command"] for item in cleanup.old_versions(found)] == ["brew uninstall php@8.2"]
    assert cleanup.remove_after_upgrade(found, "8.4.28") == "brew cleanup php@8.4"
    assert cleanup.remove_after_upgrade(found, "8.6.0") == "brew uninstall php@8.4"
    dependency = {"tool": "java", "version": "26.0.1", "manager": "brew", "path": jdk}
    assert cleanup.remove_after_upgrade(dependency, "26.0.2") is None


def test_homebrew_only_suggests_what_it_has(monkeypatch, tmp_path):
    php = str(_keg(tmp_path / "Cellar", "php@8.4", "8.4.27_1") / "bin/php")
    found = {"tool": "php", "installed": True, "version": "8.4.27", "manager": "brew", "path": php}
    info = {"latest": "8.6.1", "lines": {"8.4": {"latest": "8.4.29"}, "8.6": {"latest": "8.6.1"}}}
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "has_manager", lambda name: True)
    monkeypatch.setattr(detect, "inspect_all", lambda names: [found])
    monkeypatch.setattr(detect, "brew_candidate", {"php@8.4": "8.4.28", "php@8.6": "8.6.0"}.get)
    monkeypatch.setattr(server, "latest", lambda tool: info)
    [result] = server.check_versions(["php"])
    same, newest = result["update"]["options"]
    assert (same["target"], same["commands"]) == ("8.4.28", ["brew upgrade php@8.4"])
    assert (newest["target"], newest["commands"]) == ("8.6.0", ["brew install php@8.6"])
    assert newest["remove_old"] == "brew uninstall php@8.4"
    monkeypatch.setattr(detect, "brew_candidate", lambda formula: "8.4.27")
    [result] = server.check_versions(["php"])
    assert result["update"]["options"] == [] and "Homebrew" in result["update"]["not_in_repo"][0]


@pytest.fixture
def java_stub(monkeypatch, tmp_path):
    """A Mac where /usr/bin/java is only the stub."""
    stub = _script(tmp_path / "system/java", "Unable to locate a Java Runtime")
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "search_path", lambda: str(stub.parent))
    monkeypatch.setattr(detect, "JAVA_STUB", str(stub))
    monkeypatch.setattr(detect, "JAVA_HOME_TOOL", str(tmp_path / "no-java_home"))
    monkeypatch.setattr(detect, "BREW_OPT", ())
    monkeypatch.setattr(detect, "has_manager", lambda name: False)
    monkeypatch.delenv("JAVA_HOME", raising=False)


def test_mac_java_stub_is_followed_to_the_jdk(java_stub, monkeypatch, tmp_path):
    missing = detect.inspect("java")
    assert not missing["installed"] and "stub" in missing["note"]
    real = _script(tmp_path / "jdk/bin/java", 'java version "25.0.1"')
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "jdk"))
    found = detect.inspect("java")
    assert found["version"] == "25.0.1" and found["path"] == os.path.realpath(real)
    assert "other_installs" not in found


def test_mac_installer_jdk_upgrade(monkeypatch):
    path = "/Library/Java/JavaVirtualMachines/jdk-25.jdk/Contents/Home/bin/java"
    found = {"installed": True, "tool": "java", "version": "25.0.1", "manager": "pkg", "path": path}
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "has_manager", lambda name: False)
    monkeypatch.setattr(detect, "inspect", lambda name: found)
    result = server.upgrade_guide("java", "25.0.5")
    assert result["commands"] == []
    assert "adoptium.net" in result["notes"][0] and "brew install --cask temurin@25" in result["notes"][1]
    assert "temurin@" not in server.upgrade_guide("java", "27.0.1")["notes"][1]
    assert cleanup.remove_after_upgrade(found, "25.0.5") is None


def test_mac_system_pip_and_apple_clang(monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    assert detect.origin("/usr/bin/pip3", "unknown", "mac") == detect.CLT_ORIGIN
    pip = {"installed": True, "version": "21.2.4", "manager": "unknown", "origin": detect.CLT_ORIGIN}
    monkeypatch.setattr(detect, "inspect", lambda name: pip)
    assert server.upgrade_guide("pip", "26.0")["commands"] == []
    clang = {}
    _script(tmp_path / "gcc", "Apple clang version 17.0.0")
    detect._read_version(clang, detect.TOOLS["gcc"], str(tmp_path / "gcc"), str(tmp_path))
    assert clang == {"note": detect.APPLE_CLANG, "version": "17.0.0"}


def test_mac_guides_without_the_usual_manager(monkeypatch):
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "has_manager", lambda name: True)
    monkeypatch.setattr(detect, "inspect", lambda name: {"installed": False})
    assert server.upgrade_guide("maven", "3.9.0")["commands"] == ["brew install maven"]
    commands, notes = upgrade.guide("dotnet", "10.0.405", "mac", "manual", "arm64")
    assert not commands and "Belum ada panduan" not in notes[0]
    _, notes = upgrade.guide("go", "1.27.5", "mac", "manual", "arm64")
    assert "shasum -a 256" in notes[0]


def test_mac_bundle_and_bundler_are_one_install(monkeypatch, tmp_path):
    for command in ("bundle", "bundler"):
        _script(tmp_path / command, "Bundler version 1.17.2")
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "search_path", lambda: str(tmp_path))
    monkeypatch.setattr(detect, "BREW_OPT", ())
    assert "other_installs" not in detect.inspect("bundler")


def test_mac_nvm_from_homebrew(monkeypatch, tmp_path):
    keg = _keg(tmp_path / "Cellar", "nvm", "0.40.3")
    (keg / "nvm.sh").write_text("")
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt/nvm").symlink_to(keg)
    (tmp_path / "home/versions/node/v24.1.0").mkdir(parents=True)
    monkeypatch.setenv("NVM_DIR", str(tmp_path / "home"))
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "BREW_OPT", (tmp_path / "opt",))
    found = detect.inspect("nvm")
    assert (found["version"], found["manager"], found["managed_versions"]) == ("0.40.3", "brew", ["v24.1.0"])


def test_mac_dotnetup_dir_is_searched(monkeypatch, tmp_path):
    folder = tmp_path / "Library/Application Support/dotnetup/dotnet"
    folder.mkdir(parents=True)
    monkeypatch.setattr(detect.Path, "home", lambda: tmp_path)
    assert str(folder) in detect._extra_dirs()


def _receipt(folder, name, prefix="/", day=datetime(2026, 10, 25, 10, 26)):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.plist").write_bytes(plistlib.dumps({"InstallDate": day, "InstallPrefixPath": prefix}))


@pytest.fixture
def receipts(monkeypatch, tmp_path):
    folder = tmp_path / "receipts"
    monkeypatch.setattr(detect, "RECEIPTS", folder)
    return folder


def test_go_pkg_needs_its_receipt(receipts):
    path = "/usr/local/go/bin/go"
    assert detect.detect_manager(path, "mac") == "manual"  # a tarball lands in the same place
    _receipt(receipts, "org.golang.go")
    assert detect.detect_manager(path, "mac") == "pkg"
    assert detect.detect_manager(path, "linux") == "manual"
    assert detect.origin(path, "pkg", "mac") == "dipasang lewat installer .pkg (2026-10-25)"


def test_jdk_pkg_date_comes_from_its_own_receipt(receipts):
    _receipt(receipts, "com.oracle.jdk-25.0.1", "Library/Java/JavaVirtualMachines/jdk-25.jdk", datetime(2025, 11, 15))
    _receipt(receipts, "net.temurin.21.jdk", "Library/Java/JavaVirtualMachines/temurin-21.jdk", datetime(2026, 1, 2))
    java = "/Library/Java/JavaVirtualMachines/jdk-25.jdk/Contents/Home/bin/java"
    assert detect.origin(java, "pkg", "mac") == "dipasang lewat installer .pkg (2025-11-15)"


def test_pkg_guides_for_go_and_python():
    commands, notes = upgrade.guide("go", "1.27.5", "mac", "pkg", "arm64")
    assert commands == [
        "curl -fLO https://go.dev/dl/go1.27.5.darwin-arm64.pkg",
        "shasum -a 256 go1.27.5.darwin-arm64.pkg",
        "open go1.27.5.darwin-arm64.pkg",
    ]
    assert "tidak ada yang perlu dihapus" in notes[1]
    commands, notes = upgrade.guide("python", "3.14.1", "mac", "pkg", "arm64")
    assert not commands and "python.org" in notes[0]
    commands, notes = upgrade.guide("node", "26.1.0", "mac", "pkg", "arm64")
    assert not commands and ".pkg" in notes[0]


def test_curl_installed_tools_are_recognised(monkeypatch, tmp_path):
    bin_dir = tmp_path / ".local/bin"
    bin_dir.mkdir(parents=True)
    (tmp_path / ".config/uv").mkdir(parents=True)
    receipt = {"provider": {"source": "cargo-dist"}, "install_prefix": str(bin_dir)}
    (tmp_path / ".config/uv/uv-receipt.json").write_text(json.dumps(receipt))
    monkeypatch.setattr(detect.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert detect.origin(str(bin_dir / "uv"), "unknown", "mac") == "dipasang lewat skrip curl resmi"
    assert detect.origin("/elsewhere/uv", "unknown", "mac") == "dipasang sendiri"
    assert detect.origin("/home/a/.cargo/bin/rustup", "rustup", "mac") == "dipasang lewat skrip curl resmi"
    assert detect.origin("/home/a/.dotnetup/dotnetup", "dotnetup", "mac") == "dipasang lewat skrip curl resmi"
    assert detect.origin("/home/a/.local/share/fnm/node-versions/v24/installation/bin/node", "fnm", "mac") == "dipasang lewat fnm"


def test_rust_channel_updates_in_place(monkeypatch):
    stable = {
        "installed": True, "tool": "rust", "version": "1.99.1", "manager": "rustup", "version_manager": "rustup",
        "managed_versions": ["stable-aarch64-apple-darwin (active, default)"],
    }
    monkeypatch.setattr(detect, "inspect", lambda name: stable)
    result = server.upgrade_guide("rust", "1.100.1")
    assert result["commands"] == ["rustup update stable"]
    assert cleanup.remove_after_upgrade(stable, "1.100.1") is None
    pinned = {**stable, "managed_versions": ["1.99.1-aarch64-apple-darwin (active, default)", "stable-aarch64-apple-darwin"]}
    monkeypatch.setattr(detect, "inspect", lambda name: pinned)
    assert server.upgrade_guide("rust", "1.100.1")["commands"][0] == "rustup toolchain install 1.100.1"
    assert cleanup.remove_after_upgrade(pinned, "1.100.1") == "rustup toolchain uninstall 1.99.1-aarch64-apple-darwin"


def test_leftovers_dead_links_and_stale_receipts(monkeypatch, receipts, tmp_path):
    from mcp_programming_language_version import leftovers

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("pnpm", "pnpx", "node", "python3.13t", "python3t-config", "gemini", "openclaw"):
        (bin_dir / name).symlink_to(tmp_path / "gone")
    (bin_dir / "yarn").symlink_to(bin_dir / "node")  # also dead, since node is
    (bin_dir / "composer").write_text("")
    monkeypatch.setattr(leftovers, "BIN", bin_dir)
    monkeypatch.setattr(leftovers, "FRAMEWORKS", tmp_path / "frameworks")
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    (tmp_path / "frameworks/3.13").mkdir(parents=True)
    for version in ("3.12", "3.13"):
        _receipt(receipts, f"org.python.Python.PythonFramework-{version}")
        _receipt(receipts, f"org.python.Python.PythonUnixTools-{version}")
    _receipt(receipts, "org.nodejs.npm.pkg")

    assert [p.name for p in leftovers.dead_links("pnpm")] == ["pnpm", "pnpx"]
    assert [p.name for p in leftovers.dead_links("python")] == ["python3.13t", "python3t-config"]
    assert [p.name for p in leftovers.dead_links("gem")] == []  # gemini is not gem's
    python = leftovers.warnings("python")
    assert "sudo rm" in python[0] and "python3.13t" in python[0]
    assert "Python.org 3.12" in python[1] and "pkgutil --forget org.python.Python.PythonFramework-3.12" in python[1]
    assert not any("3.13" in w for w in python[1:])
    node = leftovers.warnings("node")
    assert "org.nodejs.npm.pkg" in node[1]
    monkeypatch.setattr(detect, "current_os", lambda: "linux")
    assert leftovers.warnings("node") == []


@pytest.fixture
def rbenv_home(monkeypatch, tmp_path):
    """Ruby 4.0.10 chosen with rbenv, Apple's Ruby still in /usr/bin."""
    shims = tmp_path / ".rbenv/shims"
    _script(shims / "ruby", "ruby 4.0.10 (2026-11-19 revision a704b7cd95) +PRISM [arm64-darwin24]")
    _script(tmp_path / "bin/ruby", "ruby 2.6.10p210 (2022-04-12 revision 67958)")
    rbenv = tmp_path / "bin/rbenv"
    rbenv.write_text(
        "#!/bin/sh\ncase \"$1\" in\n  --version) echo 'rbenv 1.3.2';;\n"
        "  versions) printf '  system\\n* 4.0.10 (set by x)\\n  3.4.13\\n';;\n"
        "  install) printf '3.4.13\\n4.0.10\\n';;\nesac\n"
    )
    rbenv.chmod(0o755)
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    monkeypatch.setattr(detect, "search_path", lambda: f"{shims}:{tmp_path}/bin")
    monkeypatch.setattr(detect, "BREW_OPT", ())
    return tmp_path


def test_rbenv_ruby_beside_the_system_ruby(rbenv_home):
    found = detect.inspect("ruby")
    assert (found["version"], found["manager"], found["version_manager"]) == ("4.0.10", "rbenv", "rbenv")
    assert found["origin"] == "dipasang lewat rbenv"
    assert found["managed_versions"] == ["system", "* 4.0.10 (set by x)", "3.4.13"]
    assert [copy["version"] for copy in found["other_installs"]] == ["2.6.10"]
    assert [item["command"] for item in cleanup.old_versions(found)] == ["rbenv uninstall 3.4.13"]
    assert cleanup.remove_after_upgrade(found, "4.1.0") == "rbenv uninstall 4.0.10"
    assert detect.rbenv_versions() == ["3.4.13", "4.0.10"]


def test_rbenv_guides():
    commands, notes = upgrade.guide("ruby", "4.1.0", "mac", "rbenv", "arm64")
    assert commands == ["rbenv install 4.1.0", "rbenv global 4.1.0"]
    assert any("ruby-build" in note for note in notes)
    with pytest.raises(ValueError):
        upgrade.guide("ruby", "4.1", "mac", "rbenv", "arm64")
    assert upgrade.guide("rbenv", "1.4.0", "mac", "brew", "arm64", ("rbenv", True))[0] == ["brew upgrade rbenv ruby-build"]
    assert upgrade.guide("rbenv", "1.4.0", "linux", "self", "amd64")[0] == ['git -C "$(rbenv root)" pull']


def test_rbenv_only_suggests_what_ruby_build_can_build(monkeypatch):
    found = {"tool": "ruby", "installed": True, "version": "3.4.2", "manager": "rbenv", "version_manager": "rbenv"}
    info = {"latest": "4.0.11", "lines": {"3.4": {"latest": "3.4.14"}, "4.0": {"latest": "4.0.11"}}}
    monkeypatch.setattr(detect, "inspect_all", lambda names: [found])
    monkeypatch.setattr(detect, "rbenv_versions", lambda: ["3.4.13", "4.0.10"])
    monkeypatch.setattr(server, "latest", lambda tool: info)
    [result] = server.check_versions(["ruby"])
    assert [(o["type"], o["target"]) for o in result["update"]["options"]] == [("same_line", "3.4.13"), ("latest", "4.0.10")]
    assert result["update"]["options"][0]["commands"] == ["rbenv install 3.4.13", "rbenv global 3.4.13"]
    monkeypatch.setattr(detect, "rbenv_versions", lambda: ["3.4.2"])
    [result] = server.check_versions(["ruby"])
    assert result["update"]["options"] == [] and "ruby-build" in result["update"]["not_in_repo"][0]


def test_apple_ruby_with_rbenv_installed_but_not_on_path(monkeypatch):
    found = {"installed": True, "version": "2.6.10", "manager": "unknown", "origin": "bawaan macOS", "version_manager": "rbenv"}
    monkeypatch.setattr(detect, "inspect", lambda name: found)
    monkeypatch.setattr(detect, "current_os", lambda: "mac")
    assert server.upgrade_guide("ruby", "4.0.10")["commands"] == ["rbenv install 4.0.10", "rbenv global 4.0.10"]


def test_rbenv_shims_are_searched_without_a_shell_path(monkeypatch, tmp_path):
    (tmp_path / ".rbenv/shims").mkdir(parents=True)
    monkeypatch.setattr(detect.Path, "home", lambda: tmp_path)
    assert str(tmp_path / ".rbenv/shims") in detect._extra_dirs()
