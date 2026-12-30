"""Exercise completion reminders using only synthetic hook events and a private job store."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]


class NotifyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tools").mkdir()
        shutil.copy(ROOT / "tools/agy-notify.py", self.root / "tools")
        (self.root / ".agy-test").mkdir(mode=0o700)
        self.db = sqlite3.connect(self.root / ".agy-test/jobs.sqlite3", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE jobs(job_id,agent,session,parent_id,conversation_id,status,deadline,response)")
        self.jid, self.cid, self.sid = (str(uuid.uuid4()) for _ in range(3))
        self.db.execute("INSERT INTO jobs VALUES(?,'test',?,NULL,?,'completed',?,'SECRET')",
                        (self.jid, self.sid, self.cid, time.time()+30))
        self.job = dict(agent="test", job_id=self.jid, conversation_id=None, parent_id=None, notify=True)
        self.event = dict(tool_name="mcp__agy__agy_submit", session_id=self.sid, hook_event_name="PostToolUse",
                          tool_input=dict(agent="test", prompt="SECRET", notify=True), tool_response=self.job)

    def invoke(self, client="claude", **overrides):
        return subprocess.run([sys.executable, "-IB", "tools/agy-notify.py", client],
                              cwd=self.root, capture_output=True, text=True, timeout=4,
                              input=json.dumps({**self.event, **overrides}))

    def test_optional_desktop_notice(self):
        send = runpy.run_path(str(self.root / "tools/agy-notify.py"))["desktop_notice"]
        for platform in ("darwin", "linux"):
            with patch.object(sys, "platform", platform), patch("subprocess.run", side_effect=OSError) as run:
                send(self.jid, "completed")
                command = str(run.call_args.args[0])
                self.assertIn(self.jid[:8], command)
                self.assertNotIn(self.jid, command)
                self.assertIn("completed", command)

    def test_claude_wake_with_safe_ids_only(self):
        for status in ("completed", "cancelled", "failed", "blocked", "timeout"):
            self.db.execute("UPDATE jobs SET status=?", (status,))
            text = json.dumps(self.job)
            result = self.invoke(tool_response={"content": [{"type": "text", "text": text}]})
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            for expected in (status, self.jid, self.cid, "agent=test", "agy_result"):
                self.assertIn(expected, result.stderr)
            self.assertNotIn("SECRET", result.stderr)

    def test_codex_follow_up(self):
        parent = str(uuid.uuid4())
        owner = f"stdio:{uuid.uuid4().hex}:threadId:{self.sid}"
        self.db.execute("UPDATE jobs SET session=?,parent_id=?", (owner, parent))
        self.job.update(parent_id=parent, conversation_id=self.cid)
        self.event.update(tool_name="mcp__agy__agy_follow_up")
        self.event["tool_input"].update(job_id=parent, conversation_id=self.cid)
        result = self.invoke("codex", tool_response={"structured_content": self.job})
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        out = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn(self.jid, out["additionalContext"])
        self.assertNotIn("SECRET", result.stdout)
        self.assertEqual(self.invoke("codex", session_id=str(uuid.uuid4())).stdout, "")
        self.assertEqual(self.invoke("codex", tool_response=dict(self.job, parent_id=self.jid)).stdout, "")
        self.assertEqual(self.invoke("claude", session_id=owner).stderr, "")
        self.db.execute("UPDATE jobs SET conversation_id=?", (parent,))
        self.assertEqual(self.invoke("codex").stdout, "")

    def test_reject_mismatches_and_malformed_events(self):
        for change in (dict(tool_name="mcp__other__agy_submit"), dict(hook_event_name="PreToolUse"),
                       dict(session_id=""), dict(session_id=str(uuid.uuid4())),
                       dict(tool_input=dict(agent="test")), dict(tool_response=dict(self.job, notify=False)),
                       dict(tool_response=dict(self.job, agent="other")), dict(tool_response=dict(self.job, job_id="bad")),
                       dict(tool_response=dict(self.job, conversation_id=str(uuid.uuid4()))),
                       dict(tool_response={"isError": True, "structuredContent": self.job}),
                       dict(tool_response="SECRET"), dict(tool_response=[])):
            r = self.invoke(**change)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_wait_then_complete_and_stale_worker(self):
        self.db.execute("UPDATE jobs SET status='running'")
        with subprocess.Popen([sys.executable, "-IB", "tools/agy-notify.py", "claude"], cwd=self.root,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            with self.assertRaises(subprocess.TimeoutExpired):
                p.communicate(json.dumps(self.event), timeout=0.2)
            self.db.execute("UPDATE jobs SET status='completed'")
            _, err = p.communicate(timeout=4)
            self.assertIn("completed", err)
        self.db.execute("UPDATE jobs SET status='starting',deadline=0,conversation_id=NULL")
        self.assertIn("worker_lost", self.invoke().stderr)
        self.assertEqual(self.db.execute("SELECT status FROM jobs").fetchone()[0], "starting")

    @unittest.skipUnless(os.environ.get("AGY_LONG_TEST") == "1", "Requires an 11-second lock")
    def test_notification_after_temporary_lock(self):
        self.db.execute("UPDATE jobs SET status='running'")
        self.db.execute("BEGIN EXCLUSIVE")
        with subprocess.Popen([sys.executable, "-IB", "tools/agy-notify.py", "claude"], cwd=self.root,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            with self.assertRaises(subprocess.TimeoutExpired):
                p.communicate(json.dumps(self.event), timeout=11)
            self.db.execute("UPDATE jobs SET status='completed'")
            self.db.commit()
            out, err = p.communicate(timeout=4)
        self.assertEqual((p.returncode, out), (2, ""))
        self.assertIn("completed", err)
        self.assertIn(self.jid, err)
        self.assertIn(self.cid, err)
        self.assertNotIn("SECRET", err)

    def test_hook_examples(self):
        for client, mode in (("claude", "asyncRewake"), ("codex", "async")):
            example = json.loads((ROOT / f"examples/{client}-hooks.json").read_text())
            spec, = example["hooks"]["PostToolUse"]
            hook, = spec["hooks"]
            self.assertIs(hook[mode], True)
            self.assertTrue(hook["command"].endswith(" " + client))
            for name in ("submit", "follow_up"):
                self.assertRegex("mcp__agy__agy_" + name, spec["matcher"])
            self.assertIsNone(re.search(spec["matcher"], "mcp__agy__agy_result"))
