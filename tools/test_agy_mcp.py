"""Exercise the project MCP server with real stdio clients and a fake agy."""

import asyncio
from contextlib import asynccontextmanager
from importlib.util import find_spec
import json
import os
import shutil
import sys
import time
import unittest
import uuid

from test_agy import AgyFixture, TOOLS

HAS_MCP = find_spec("mcp") is not None
if HAS_MCP:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client


@unittest.skipUnless(HAS_MCP, "Install requirements.txt to run the MCP tests")
class AgyMcpTest(AgyFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        shutil.copy(TOOLS / "agy-mcp.py", self.root / "tools")
        self.config = json.loads((TOOLS.parent / ".mcp.json").read_text())["mcpServers"]["agy"]
        self.assertEqual(self.config["type"], "stdio")

    @asynccontextmanager
    async def connect(self, session, case="ok"):
        params = StdioServerParameters(
            command=sys.executable, args=self.config["args"], cwd=self.root,
            env={"HOME": str(self.root), "SCENARIO": case, "AGY_BIN": str(self.root / ".local/bin/agy"),
                 **({"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": session} if session is not None else {})},
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            yield client

    async def call(self, client, tool, *, error=False, meta=None, **kwargs):
        result = await client.call_tool(tool, {"agent": "shared", **kwargs}, meta=meta)
        self.assertEqual(result.isError, error, result.content)
        if result.structuredContent is None:
            self.assertTrue(error)
            return result.content[0].text
        self.assertEqual(result.structuredContent, json.loads(result.content[0].text))
        return result.structuredContent

    async def test_two_sessions(self):
        async with self.connect(self.session, "slow") as a, self.connect(str(uuid.uuid4())) as b:
            self.assertEqual({t.name for t in (await a.list_tools()).tools},
                             {"agy_list", "agy_cancel", "agy_submit", "agy_status", "agy_progress", "agy_result", "agy_follow_up"})
            first, second = await asyncio.gather(
                self.call(a, "agy_submit", prompt="A", timeout=10),
                self.call(b, "agy_submit", prompt="B"))
            aid, bid = first["job_id"], second["job_id"]
            self.assertNotEqual(aid, bid)
            pending = await self.call(a, "agy_result", job_id=aid)
            self.assertIn(pending["status"], ("starting", "running"))
            for tool in ("agy_status", "agy_progress", "agy_result"):
                wrong = await self.call(b, tool, job_id=aid, error=True)
                self.assertEqual(wrong, {"error": "job_not_found"})
            ra, rb = await asyncio.gather(self.call(a, "agy_result", job_id=aid, wait=5),
                                          self.call(b, "agy_result", job_id=bid, wait=5))
            self.assertEqual((ra["response"], rb["response"]), ("A", "B"))
            self.assertNotEqual(ra["conversation_id"], rb["conversation_id"])
            self.assertNotIn("response", await self.call(a, "agy_status", job_id=aid))
            follow = dict(job_id=aid, conversation_id=ra["conversation_id"], prompt="A2")
            await self.call(b, "agy_follow_up", error=True, **follow)
            await self.call(a, "agy_follow_up", error=True, **dict(follow, conversation_id=rb["conversation_id"]))
            child = await self.call(a, "agy_follow_up", **follow)
            self.assertEqual(child["parent_id"], aid)
            self.assertNotEqual(child["job_id"], aid)
            repeated = await self.call(a, "agy_follow_up", error=True, **follow)
            self.assertEqual(repeated["error"], "parent_already_used")
            self.assertIn("parent_id", repeated["hint"])
            result = await self.call(a, "agy_result", job_id=child["job_id"], wait=5)
            self.assertEqual((result["conversation_id"], result["response"]), (ra["conversation_id"], "A2"))
            for ident in (aid, child["job_id"]):
                progress = await self.call(a, "agy_progress", job_id=ident, after=0, wait=5)
                self.assertEqual((progress["job_id"], progress["conversation_id"]), (ident, ra["conversation_id"]))
                self.assertEqual(progress["next_cursor"], 1)
                self.assertNotIn("response", progress)

    async def test_generic_connections_and_codex_threads(self):
        async with self.connect(None) as a, self.connect(None) as b:
            scopes = [None, {"threadId": "one"}, {"threadId": "two"}, {"sessionId": "one"}]
            jobs = await asyncio.gather(*(self.call(a, "agy_submit", prompt=str(i), meta=scope)
                                          for i, scope in enumerate(scopes)))
            for i, (scope, job) in enumerate(zip(scopes, jobs)):
                jid = job["job_id"]
                for client, wrong in ((a, scopes[i-1]), (b, scope)):
                    denied = await self.call(client, "agy_result", job_id=jid, meta=wrong, error=True)
                    self.assertEqual(denied, {"error": "job_not_found"})
                result = await self.call(a, "agy_result", job_id=jid, meta=scope, until_done=True)
                self.assertEqual(result["response"], str(i))
            bad = await self.call(a, "agy_submit", prompt="never", meta={"threadId": 42}, error=True)
            self.assertIn("invalid_client_session", bad)

    async def test_live_progress(self):
        async with self.connect(self.session, "live") as client:
            job = await self.call(client, "agy_submit", prompt="PRIVATE")
            jid = job["job_id"]
            seen = await self.call(client, "agy_progress", job_id=jid, wait=5)
            self.assertEqual((seen["status"], seen["next_cursor"]), ("running", 1))
            self.assertEqual(seen["steps"][0]["state"], "ACTIVE")
            self.assertNotIn("PRIVATE", str(seen))
            status = await self.call(client, "agy_status", job_id=jid)
            self.assertEqual(status["last_step"], seen["steps"][0])
            self.assertIn("idle_seconds", status)
            async def next_steps():
                return await self.call(client, "agy_progress", job_id=jid, after=1, wait=4)
            a, b = await asyncio.gather(next_steps(), next_steps())
            self.assertEqual(a["steps"], b["steps"])
            self.assertEqual(a["steps"][0]["state"], "DONE")
            self.assertEqual(a["next_cursor"], 2)
            self.assertNotIn("PRIVATE", str(a))
            for bad in ({"after": -1}, {"wait": 61}, {"conversation_id": str(uuid.uuid4())}):
                await self.call(client, "agy_progress", job_id=jid, error=True, **bad)

    async def test_until_done(self):
        slow = os.environ.get("AGY_LONG_TEST") == "1"
        async with self.connect(self.session, "long_wait" if slow else "live") as client:
            job = await self.call(client, "agy_submit", prompt="waited", timeout=95)
            jid = job["job_id"]
            started = time.monotonic()
            async def wait():
                return await self.call(client, "agy_result", job_id=jid, until_done=True)
            waits = [asyncio.create_task(wait()) for _ in range(2)]
            await asyncio.sleep(0.2)
            status = await self.call(client, "agy_status", job_id=jid)
            self.assertIn(status["status"], ("starting", "running"))
            self.assertFalse(any(w.done() for w in waits))
            ra, rb = await asyncio.gather(*waits)
            self.assertEqual(ra, rb)
            self.assertEqual((ra["job_id"], ra["status"], ra["response"]), (jid, "completed", "waited"))
            if slow:
                self.assertGreater(time.monotonic() - started, 60)
            await self.call(client, "agy_result", job_id=jid, until_done=True, wait=2, error=True)
        for case, status in (("hang", "timeout"), ("denied", "blocked"), ("error", "failed")):
            async with self.connect(self.session, case) as client:
                job = await self.call(client, "agy_submit", prompt="stop", timeout=1 if case == "hang" else 10)
                result = await self.call(client, "agy_result", job_id=job["job_id"], until_done=True, error=True)
                self.assertEqual(result["status"], status)

    async def test_project_instructions(self):
        async with self.connect(self.session) as client:
            missing = await self.call(client, "agy_submit", project_instructions=True, prompt="first", error=True)
            self.assertEqual(missing, {"error": "missing_project_instructions"})
            (self.root / "agy-test.local.md").write_text("Use the private test fixture.")
            job = await self.call(client, "agy_submit", project_instructions=True, prompt="first")
            for prompt in ("first", "second"):
                result = await self.call(client, "agy_result", job_id=job["job_id"], wait=5)
                self.assertEqual(result["response"], "Use the private test fixture.\n" + prompt)
                if prompt == "first":
                    job = await self.call(client, "agy_follow_up", job_id=job["job_id"],
                                          conversation_id=result["conversation_id"], prompt="second")
                    self.assertTrue(job["project_instructions"])
            clean = await self.call(client, "agy_follow_up", job_id=job["job_id"], project_instructions=False,
                                    conversation_id=result["conversation_id"], prompt="plain")
            self.assertFalse(clean["project_instructions"])
            plain = await self.call(client, "agy_result", job_id=clean["job_id"], until_done=True)
            self.assertEqual(plain["response"], "plain")

    async def test_cancel_list_and_report(self):
        async with self.connect(self.session, "hang") as a, self.connect("other") as b:
            job = await self.call(a, "agy_submit", prompt="private", notify=True)
            self.assertTrue(job["notify"])
            jid = job["job_id"]
            self.assertEqual((await self.call(b, "agy_list"))["jobs"], [])
            await self.call(b, "agy_cancel", job_id=jid, error=True)
            active = await self.call(a, "agy_list", active_only=True, limit=1)
            self.assertEqual(active["jobs"][0]["job_id"], jid)
            self.assertNotIn("private", str(active))
            wait = asyncio.create_task(self.call(a, "agy_result", job_id=jid, until_done=True, error=True))
            other = await self.call(b, "agy_submit", prompt="PASS")
            cancel = await self.call(a, "agy_cancel", job_id=jid)
            self.assertEqual(cancel["status"], "cancelled")
            self.assertEqual((await wait)["status"], "cancelled")
            result = await self.call(b, "agy_result", job_id=other["job_id"], until_done=True)
            self.assertEqual(result["verdict"], "PASS")
            child = await self.call(b, "agy_follow_up", job_id=other["job_id"], notify=True,
                                    conversation_id=result["conversation_id"], prompt="next", report=True)
            self.assertTrue(child["notify"])
            result = await self.call(b, "agy_result", job_id=child["job_id"], until_done=True)
            self.assertIn("VERDICT: PASS", result["response"])
            self.assertIsNone(result["verdict"])
            page = await self.call(b, "agy_list", limit=1)
            older = await self.call(b, "agy_list", before=page["next_before"])
            self.assertEqual(older["jobs"][0]["job_id"], other["job_id"])
            await self.call(b, "agy_list", limit=101, error=True)
            await self.call(b, "agy_list", before="--help", error=True)

    async def test_cancel_with_many_waiters(self):
        # A one-CPU interpreter has five default executor threads.
        self.config["args"] = ["-X", "cpu_count=1", *self.config["args"]]
        async with self.connect(self.session, "hang") as client:
            job = await self.call(client, "agy_submit", prompt="wait", timeout=8)
            jid = job["job_id"]
            waits = [asyncio.create_task(self.call(client, "agy_result", job_id=jid,
                                                   until_done=True, error=True)) for _ in range(8)]
            await asyncio.sleep(.5)
            stopped = await self.call(client, "agy_cancel", job_id=jid)
            results = await asyncio.gather(*waits)
            self.assertEqual(stopped["status"], "cancelled")
            self.assertEqual({r["status"] for r in results}, {"cancelled"})

    async def test_validation_and_permissions(self):
        async with self.connect("") as client:
            reason = await self.call(client, "agy_submit", prompt="never", error=True)
            self.assertIn("missing_claude_session", reason)
        async with self.connect(self.session, "denied") as client:
            for extra in ({"session_id": "other"}, {"skipPermissions": True}, {"timeout": 0}):
                await self.call(client, "agy_submit", prompt="never", error=True, **extra)
            await self.call(client, "agy_follow_up", job_id="x", prompt="never", error=True)
            self.assertFalse((self.root / "received").exists())
            job = await self.call(client, "agy_submit", prompt="restricted")
            result = await self.call(client, "agy_result", job_id=job["job_id"], wait=5, error=True)
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["error"], "permission_denied")
            self.assertIn("permissions", result["hint"])
            self.assertIsNone(result["response"])


if __name__ == "__main__":
    unittest.main()
