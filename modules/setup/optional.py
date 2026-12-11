"""Two independent tools for browsers in the open app."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

from core import catalog, fetch
from modules.setup import chrome, ownership

REPO = Path(__file__).resolve().parents[2]
MCP = REPO / "tools" / "package" / "mcp"


def managed_folder(state, *parts):
    folder = Path(state).resolve().joinpath("runtime", *parts)
    if folder.resolve() != folder:
        raise ValueError("the optional component destination is a symlink")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def mcp_pin(directory=MCP):
    data = json.loads((directory / "package-lock.json").read_text(encoding="utf-8"))
    packages = data["packages"]
    for name, spec in packages.items():
        if not name:
            continue
        url = urlsplit(spec.get("resolved", ""))
        if url.scheme != "https" or url.netloc != "registry.npmjs.org" or not spec.get("integrity", "").startswith("sha512-"):
            raise ValueError("browser MCP lock has an unpinned registry asset")
    return packages["node_modules/chrome-devtools-mcp"]


def mcp_missing(cfg):
    from modules.browser import browsers
    command = (cfg.get("browser") or {}).get("mcp")
    if isinstance(command, list) and len(command) >= 2 and isinstance(command[1], str):
        entry = Path(command[1])
        if entry.is_absolute() and "chrome-devtools-mcp" in entry.parts and not entry.is_file():
            return str(entry)
    return browsers.mcp_missing(cfg)


def install_mcp(state, run=subprocess.run):
    cfg = catalog.config_or_last(state)
    if not mcp_missing(cfg):
        return None
    pin = mcp_pin()
    version = pin["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("invalid browser MCP version")
    node_root = Path(state) / "app" / "runtime" / "node"
    node, npm = node_root / "bin/node", node_root / "lib/node_modules/npm/bin/npm-cli.js"
    if not node.is_file() or not npm.is_file():
        raise ValueError("the environment lacks Node or npm")
    root = managed_folder(state, "browser-mcp")
    dest = root / version
    rel = Path("node_modules/chrome-devtools-mcp") / pin["bin"]["chrome-devtools-mcp"]
    if not (dest / rel).is_file():
        if os.path.lexists(dest):
            raise ValueError("browser MCP folder already exists without a complete installation")
        with tempfile.TemporaryDirectory(prefix=".install-", dir=root) as td:
            temp = Path(td)
            package = temp / "package"
            package.mkdir()
            for name in ("package.json", "package-lock.json"):
                shutil.copy2(MCP / name, package / name)
            env = {"HOME": str(temp), "PATH": str(node.parent), "npm_config_cache": str(temp / "cache"),
                   "npm_config_update_notifier": "false", "PUPPETEER_SKIP_DOWNLOAD": "true"}
            r = run([str(node), str(npm), "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund",
                     "--userconfig", str(temp / "user.npmrc"), "--globalconfig", str(temp / "global.npmrc"),
                     "--loglevel=error"],
                    cwd=package, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
            if r.returncode or not (package / rel).is_file():
                raise ValueError("browser MCP installation failed: " + (r.stderr or "")[-400:])
            os.rename(package, dest)
        ownership.record(state, dest, None)
    with catalog.edit_settings(catalog.config_path(state)) as config:
        if mcp_missing(config):
            config.setdefault("browser", {})["mcp"] = [str(node), str(dest / rel)]
    return str(dest / rel)


def keep_bundled_mcp(state, old, new):
    """Keep an already configured bundled MCP available when the next environment no longer bundles it."""
    if not old or old == new:
        return
    from core import shellnext
    old_paths = shellnext._json(os.path.join(old, "paths.json"))
    new_paths = shellnext._json(os.path.join(new, "paths.json"))
    entry = old_paths.get("mcp")
    if not isinstance(entry, str) or not entry.startswith("runtime/mcp/") or new_paths.get("mcp"):
        return
    root = Path(old) / "runtime/mcp"
    script = Path(old) / entry
    if not script.is_file() or not script.resolve().is_relative_to(root.resolve()):
        return
    config_path = catalog.config_path(state)
    cfg = catalog.config_or_last(state)
    command = (cfg.get("browser") or {}).get("mcp")
    if not (isinstance(command, list) and len(command) == 2 and isinstance(command[1], str) and
            Path(command[1]).resolve() == script.resolve()):
        return
    destination = managed_folder(state, "browser-mcp")
    with tempfile.TemporaryDirectory(prefix=".migrate-", dir=destination) as td:
        stage = Path(td) / "bundle"
        shutil.copytree(root, stage, symlinks=True)
        dest = destination / Path(td).name.removeprefix(".")
        os.rename(stage, dest)
    ownership.record(state, dest, None)
    with catalog.edit_settings(config_path) as settings:
        if (settings.get("browser") or {}).get("mcp") == command:
            node = old_paths.get("node")
            node_cmd = command[0]
            if isinstance(node_cmd, str) and isinstance(node, str) and node.startswith("runtime/node/") and (
                    Path(node_cmd).resolve() == (Path(old) / node).resolve()):
                node_cmd = str(Path(state) / "app" / node)
            settings["browser"]["mcp"] = [node_cmd, str(dest / script.relative_to(root))]


def install_test_chrome(state, pin, run=subprocess.run):
    from modules.testchrome import chrome as detector
    found = detector.find(catalog.config_or_last(state))
    if found:
        return found
    if detector.sandbox_blocked():
        raise chrome.Refused(chrome.sandbox_help(), "sandbox")
    folder = managed_folder(state, "chrome", "headless")
    dest = folder / pin["version"]
    if os.path.lexists(dest):
        raise ValueError("test Chrome folder already exists without a complete installation")
    with tempfile.TemporaryDirectory(prefix=".install-", dir=folder) as td:
        temp = Path(td)
        archive = temp / "chrome-headless.zip"
        fetch.download(pin["url"], str(archive), pin["sha256"], pin["size"], "Chrome Headless Shell", "Setup")
        out = temp / "browser"
        out.mkdir()
        chrome.unpack(archive, out)
        binaries = [p for p in out.glob("*/chrome-headless-shell") if p.is_file() and not p.is_symlink()]
        if len(binaries) != 1 or chrome._wont_start(str(binaries[0]), run) is not None:
            raise ValueError("test Chrome did not start")
        rel = binaries[0].relative_to(out)
        os.rename(out, dest)
    ownership.record(state, dest, None)
    with catalog.edit_settings(catalog.config_path(state)) as config:
        if not detector.find(config):
            config.setdefault("testchrome", {})["path"] = str(dest / rel)
    return str(dest / rel)
