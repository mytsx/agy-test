#!/usr/bin/env python3
"""Install or update agy-test in one trusted project. Never modifies global settings."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import venv

SOURCE = Path(__file__).resolve().parents[1]
PYTHON = ".agy-test/venv/bin/python3"
SKILL = "skills/agy-test/SKILL.md"
TOOLS = ("agy-test.py", "agy-mcp.py", "agy-browser.cjs", "agy-notify.py")


def checked(root, name):
    path = root
    for part in Path(name).parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"Refusing symlink at {path}")
        if path != root / name and path.exists() and not path.is_dir():
            raise ValueError(f"Expected a directory at {path}")
    return path


def unique_keys(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("Duplicate JSON keys")
    return data


def merge_config(name, current):
    # Never export unrelated client settings or credentials from the source checkout.
    entry = {"command": PYTHON, "args": ["-I", "-B", "tools/agy-mcp.py"]}
    if name == ".mcp.json":
        data = json.loads(current or "{}", object_pairs_hook=unique_keys)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object in .mcp.json")
        servers = data.setdefault("mcpServers", {})
        entry["type"] = "stdio"
    else:
        servers = tomllib.loads(current).get("mcp_servers", {})
        entry.update(env_vars=["AGY_BIN"], tool_timeout_sec=3660)
    if not isinstance(servers, dict) or servers.get("agy", entry) != entry:
        raise ValueError(f"Conflicting agy configuration in {name}")
    if "agy" in servers:
        return current
    if name == ".mcp.json":
        servers["agy"] = entry
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    merged = current + ("\n\n" if current else "") + "[mcp_servers.agy]\n"
    merged += "".join(f"{key} = {json.dumps(value)}\n" for key, value in entry.items())
    tomllib.loads(merged)  # Inline TOML tables may forbid extensions.
    return merged


def dependencies(env, fresh):
    if fresh:
        venv.EnvBuilder(with_pip=True).create(env)
    subprocess.run([env / "bin/python3", "-I", "-m", "pip", "--isolated", "install",
                    "--disable-pip-version-check", "--no-cache-dir", "--no-user",
                    "-r", SOURCE / "requirements.txt"], check=True, cwd=SOURCE)


def verify_runtime(python, requirements):
    # Even an unchanged manifest can point to a broken interpreter or an old MCP.
    probe = "import runpy; from importlib.metadata import version; runpy.run_path('tools/agy-mcp.py'); print(version('mcp'))"
    result = subprocess.run([python, "-IB", "-c", probe], cwd=SOURCE, capture_output=True, text=True)
    if result.returncode or "mcp==" + result.stdout.strip() not in requirements.decode().splitlines():
        raise ValueError(f"Cannot load the required MCP server with {python}. Check .agy-test/venv.")


def write_changes(project, changes):
    def restore(dest, backup, written, mode):
        checked(project, dest.relative_to(project))
        if not dest.is_file() or dest.read_bytes() != written or dest.stat().st_mode & 0o777 != mode:
            return  # Preserve edits made after our replacement.
        if backup.exists():
            os.replace(backup, dest)
        else:
            dest.unlink()

    # Keep backups on the destination filesystem until the manifest is committed.
    with ExitStack() as temps, ExitStack() as undo:
        for dest, (previous, data) in changes.items():
            if previous == data:
                continue
            checked(project, dest.relative_to(project))
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(temps.enter_context(tempfile.TemporaryDirectory(dir=dest.parent)))
            backup, update = tmp / "previous", tmp / "update"
            mode = 0o700 if dest.name == "agy-test.py" else 0o600
            if previous is not None:
                mode = dest.stat().st_mode & 0o777
                backup.write_bytes(previous)
                backup.chmod(mode)
            update.write_bytes(data)
            update.chmod(mode)
            if (dest.read_bytes() if dest.exists() else None) != previous:
                raise ValueError(f"File changed during installation: {dest}")
            os.replace(update, dest)
            undo.callback(restore, dest, backup, data, mode)
        undo.pop_all()


def install(project, client):
    if project.is_symlink() or not project.is_dir():
        raise ValueError("Choose an existing project directory, not a symlink")
    project = project.resolve()
    store = checked(project, ".agy-test")
    if store.exists() and store.stat().st_mode & 0o077:
        raise ValueError(".agy-test permissions must be 0700")
    manifest = checked(project, ".agy-test/install.json")
    original_state = manifest.read_bytes() if manifest.exists() else None
    state = json.loads(original_state) if original_state is not None else {}
    if not isinstance(state, dict) or (original_state is not None and "requirements" not in state):
        raise ValueError("Invalid installation manifest")
    changes = {}

    def plan(name, source=None):
        dest = checked(project, name)
        previous = dest.read_bytes() if dest.exists() else None
        if source:
            data = checked(SOURCE, source).read_bytes()
            if previous is not None and previous != data and sha256(previous).hexdigest() != state.get(name):
                raise ValueError(f"Refusing to overwrite local changes in {name}")
            state[name] = sha256(data).hexdigest()
        elif name == ".gitignore":
            data = previous or b""
            for rule in (b"/.agy-test/", b"/agy-test.local.md", b"/test-results/"):
                if rule not in data.splitlines():
                    data += (b"\n" if data and not data.endswith(b"\n") else b"") + rule + b"\n"
        else:
            data = merge_config(name, (previous or b"").decode()).encode()
        if previous != data:
            changes[dest] = (previous, data)

    # The source checkout already has both configs and a linked Codex skill.
    if project != SOURCE:
        for tool in TOOLS:
            plan(f"tools/{tool}", f"tools/{tool}")
        if client in ("claude", "both"):
            plan(f".claude/{SKILL}", f".claude/{SKILL}")
            plan(".mcp.json")
        if client in ("codex", "both"):
            plan(f".agents/{SKILL}", f".claude/{SKILL}")
            plan(".codex/config.toml")
        plan(".gitignore")

    python = checked(project, PYTHON)
    env = store / "venv"
    fresh = not env.exists()
    if not fresh:
        if "requirements" not in state or not python.is_file() or not checked(env, "pyvenv.cfg").is_file():
            raise ValueError("Unmanaged or incomplete .agy-test/venv")
        if any(p.is_symlink() and not p.resolve().is_relative_to(env) for p in env.rglob("*")):
            raise ValueError("External symlink in .agy-test/venv")
    requirements = checked(SOURCE, "requirements.txt").read_bytes()
    version = sha256(requirements).hexdigest()
    store.mkdir(mode=0o700, exist_ok=True)
    if fresh:
        env.mkdir(mode=0o700)
    try:
        if fresh or version != state["requirements"]:
            dependencies(env, fresh)
        verify_runtime(python, requirements)
        state["requirements"] = version
        changes[manifest] = (original_state, (json.dumps(state, indent=2) + "\n").encode())

        # Installing dependencies can take a while. Don't overwrite intervening edits.
        for dest, (previous, _) in changes.items():
            checked(project, dest.relative_to(project))
            if (dest.read_bytes() if dest.exists() else None) != previous:
                raise ValueError(f"File changed during installation: {dest}")
        write_changes(project, changes)
    except BaseException:
        if fresh:
            shutil.rmtree(env, ignore_errors=True)
        raise
    if project == SOURCE:
        print("Activate the environment first with . .agy-test/venv/bin/activate")
    print(f"Start a new client in {project}. Review the agy server before trusting it.")
    print("Antigravity auto-approves tool actions. Only run trusted tasks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--client", choices=["claude", "codex", "both"], required=True)
    args = parser.parse_args()
    try:
        install(args.project, args.client)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Installation failed: {exc}\n")
