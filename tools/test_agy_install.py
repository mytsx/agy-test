"""Offline installer checks. All source and target writes go to disposable projects."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import venv

SPEC = importlib.util.spec_from_file_location("installer", Path(__file__).with_name("agy-install.py"))
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name).resolve() / "clone"
        self.target = self.source.parent / "a project"
        self.target.mkdir()
        for name in (".codex/config.toml", ".mcp.json", "requirements.txt", ".claude/" + installer.SKILL):
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(installer.SOURCE / name, self.source / name)
        (self.source / "tools").mkdir()
        for name in installer.TOOLS:
            (self.source / "tools" / name).write_text(name)
        self.enterContext(patch.object(installer, "SOURCE", self.source))
        self.enterContext(patch("builtins.print"))
        self.deps = self.enterContext(patch.object(installer, "dependencies",
                                     side_effect=lambda env, fresh: venv.EnvBuilder(with_pip=False).create(env)))

    def test_install_update_preserves_other_servers_and_local_files(self):
        cfg = self.target / ".codex/config.toml"
        cfg.parent.mkdir()
        original = '# keep\n[mcp_servers.other]\ncommand = "custom"'
        cfg.write_text(original)
        other = {"custom": {"command": "custom"}}
        mcp = self.target / ".mcp.json"
        mcp.write_text(json.dumps({"mcpServers": other, "settings": 1}))
        ignore = self.target / ".gitignore"
        ignore.write_text("private/")
        installer.install(self.target, "both")
        self.assertTrue(cfg.read_text().startswith(original))
        servers = tomllib.loads(cfg.read_text())["mcp_servers"]
        self.assertEqual(servers["other"], other["custom"])
        codex = tomllib.loads((self.source / ".codex/config.toml").read_text())
        self.assertEqual(servers["agy"], {**codex["mcp_servers"]["agy"], "command": installer.PYTHON})
        data = json.loads(mcp.read_text())
        self.assertEqual(data["settings"], 1)
        self.assertEqual(data["mcpServers"]["custom"], other["custom"])
        claude = json.loads((self.source / ".mcp.json").read_text())
        self.assertEqual(data["mcpServers"]["agy"], {**claude["mcpServers"]["agy"], "command": installer.PYTHON})
        self.assertTrue((self.target / installer.PYTHON).is_file())
        self.assertEqual((self.target / ".agy-test").stat().st_mode & 0o777, 0o700)
        for client in (".agents", ".claude"):
            self.assertTrue((self.target / client / installer.SKILL).is_file())
        self.assertFalse((self.target / ".claude/settings.json").exists())
        self.assertTrue(ignore.read_text().startswith("private/\n"))
        self.assertIn("/agy-test.local.md", ignore.read_text().splitlines())
        before = [p.read_bytes() for p in (ignore, cfg, mcp)]
        (self.source / "tools/agy-test.py").write_text("updated")
        installer.install(self.target, "both")
        self.assertEqual((self.target / "tools/agy-test.py").read_text(), "updated")
        self.assertEqual([p.read_bytes() for p in (ignore, cfg, mcp)], before)
        self.deps.assert_called_once()
        (self.target / "tools/agy-test.py").write_text("custom edits")
        with self.assertRaises(ValueError):
            installer.install(self.target, "both")
        self.assertEqual((self.target / "tools/agy-test.py").read_text(), "custom edits")

    def test_client_selection_and_checkout(self):
        installer.install(self.target, "codex")
        self.assertFalse((self.target / ".mcp.json").exists())
        self.assertFalse((self.target / ".claude").exists())
        links = self.source / ".agents/skills"
        links.mkdir(parents=True)
        (links / "agy-test").symlink_to("../../.claude/skills/agy-test")
        before = (self.source / ".mcp.json").read_bytes()
        installer.install(self.source, "both")
        self.assertEqual((self.source / ".mcp.json").read_bytes(), before)
        self.assertTrue((links / "agy-test").is_symlink())
        self.assertTrue((self.source / installer.PYTHON).exists())

    def test_conflicts_fail_before_writes(self):
        mcp = self.target / ".mcp.json"
        for text in ('{"mcpServers":{"agy":{"command":"mine"}}}', '{"a":1,"a":2}', 'malformed'):
            mcp.write_text(text)
            with self.assertRaises(ValueError):
                installer.install(self.target, "both")
            self.assertEqual(mcp.read_text(), text)
        mcp.unlink()
        for name in ("tools", ".agy-test", ".agents", ".gitignore", ".mcp.json"):
            link = self.target / name
            link.symlink_to(self.source)
            with self.assertRaises(ValueError):
                installer.install(self.target, "both")
            link.unlink()
        self.assertEqual(list(self.target.iterdir()), [])
        self.deps.assert_not_called()

    def test_config_edited_during_setup_is_preserved(self):
        cfg = self.target / ".mcp.json"
        self.deps.side_effect = lambda *_: cfg.write_text('{"edited":true}')
        with self.assertRaisesRegex(ValueError, "changed during"):
            installer.install(self.target, "claude")
        self.assertEqual(cfg.read_text(), '{"edited":true}')
        self.assertFalse((self.target / "tools").exists())
        self.assertFalse((self.target / ".agy-test/venv").exists())

    def test_dependency_failure_leaves_configs_untouched(self):
        self.deps.side_effect = subprocess.CalledProcessError(1, "pip")
        with self.assertRaises(subprocess.CalledProcessError):
            installer.install(self.target, "claude")
        self.assertFalse((self.target / ".mcp.json").exists())
        self.assertFalse((self.target / "tools").exists())
        self.assertFalse((self.target / ".agy-test/venv").exists())


if __name__ == "__main__":
    unittest.main()
