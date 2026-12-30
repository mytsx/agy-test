"""Offline process tests with a fresh workspace and a fake agy per test."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

TOOLS = Path(__file__).resolve().parent

FAKE = r'''
import json, os, sys, time, uuid

args = sys.argv[1:]
case = os.environ['SCENARIO']
assert {'--dangerously-skip-permissions', '--no-server'} <= set(args)
assert not {'--sandbox', '--settings', '--disable-slash-commands', '--mode', '--continue', '-c', '-p'} & set(args)
resume = '--conversation' in args
cid = args[args.index('--conversation')+1] if resume else str(uuid.uuid4())
if case in ('collision', 'wrong_init'):
    cid = os.environ['OTHER']
if case == 'hang':
    time.sleep(10)
mode = 'request-review' if case == 'unsafe' else 'always-proceed'
print(json.dumps(dict(event='init', conversation_id=cid,
                      init=dict(cwd=os.getcwd(),permission_mode=mode))),flush=True)
message = json.loads(sys.stdin.read())
text = message['message']['content']
assert message['event']=='user' and text not in args
with open('received', 'a') as log:
    print(cid, file=log)
if case == 'slow':
    time.sleep(0.7)
if case == 'partial':
    import subprocess
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(2); open("leak", "w").close()'])
    print('{"partial":', end='', flush=True)
    time.sleep(10)
if case == 'long_wait':
    time.sleep(64)
if case == 'broken':
    print('invalid json')
    sys.exit(0)
def update(i, state, tool='run_command', cmd='PRIVATE', output=''):
    info = dict(parameters={'CommandLine':cmd}, output=output)
    step = dict(conversation_id=cid, step_type='tool', step_index=i, state=state,
                tool_name=tool, tool_info=info, text_delta='PRIVATE')
    print(json.dumps(dict(event='step_update',step_update=step)),flush=True)
if case in ('no_index', 'unindexed_retry', 'different_command'):
    index = 2 if case == 'different_command' else None
    update(index, 'ERROR', cmd='a')
    if case == 'no_index':
        update(index, 'ERROR', cmd='b')
    update(index, 'DONE', cmd='b' if index else 'a')
elif case == 'browser_error':
    import sqlite3
    job = os.environ['AGY_TEST_JOB_ID']
    with sqlite3.connect('.agy-test/jobs.sqlite3') as db:
        db.execute("INSERT INTO steps(job_id,seq,detail,issue) VALUES(?,1,?,'browser_error')",
                   (job, json.dumps(dict(type='browser',action='scenario',state='ERROR'))))
elif case == 'live':
    update(3,'ACTIVE')
    update(3,'ACTIVE')
    time.sleep(1.1)
    update(3,'DONE',output='Command exited with code 0.\nPRIVATE')
elif case == 'pages':
    for i in range(53):
        update(i,'DONE',tool='PRIVATE')
elif case in ('retry','unrelated','same_step','css_error','recovered_denied'):
    update(2,'DONE' if case in ('retry','css_error') else 'ERROR',
           output='Command exited with code 1.\nReferenceError: CSS is not defined PRIVATE')
    if case!='css_error':
        update(2 if case=='same_step' else 4,'DONE',cmd='other' if case=='unrelated' else 'PRIVATE',
               output='Command exited with code 0.')
step = dict(conversation_id='other' if case=='wrong_step' else cid,
            state='ERROR' if case=='error_step' else 'DONE')
if case not in ('live','pages','retry','unrelated','same_step','css_error','recovered_denied'):
    print(json.dumps(dict(event='step_update', step_update=step)))
if case == 'missing':
    sys.exit(0)
result = dict(conversation_id='other' if case=='wrong_result' else cid,
              status='ERROR' if case=='error' else 'SUCCESS',
              response='' if case=='empty' else text)
if case in ('denied','recovered_denied'):
    result['denied_actions']=[{'action':'command'}]
print(json.dumps(dict(event='result',result=result)))
if case=='late_exit':
    import sqlite3
    sys.stdout.flush()
    os.close(1)
    with sqlite3.connect('.agy-test/jobs.sqlite3') as db:
        deadline, = db.execute('SELECT deadline FROM jobs WHERE job_id=?', (os.environ['AGY_TEST_JOB_ID'],)).fetchone()
    time.sleep(max(0, deadline + .05 - time.time()))
    os._exit(0)
if case=='duplicate':
    print(json.dumps(dict(event='result',result=result)))
sys.exit(1 if case=='exit' else 0)
'''


class AgyFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "tools").mkdir()
        self.tool = self.root / "tools/agy-test.py"
        shutil.copy(TOOLS / self.tool.name, self.tool)
        agy = self.root / ".local/bin/agy"
        agy.parent.mkdir(parents=True)
        agy.write_text(f"#!{sys.executable}\n" + FAKE)
        agy.chmod(0o700)
        self.settings = self.root / ".gemini/antigravity-cli/settings.json"
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('{"toolPermission":"strict"}')
        self.session = str(uuid.uuid4())


class AgyTest(AgyFixture, unittest.TestCase):
    def call(self, *args, prompt="", agent="tester", session=None, case="ok", other="", codes=(0,), cwd=None):
        env = dict(os.environ, HOME=str(self.root), CLAUDECODE="1", SCENARIO=case, OTHER=other,
                   AGY_BIN=str(self.root / ".local/bin/agy"),
                   CLAUDE_CODE_SESSION_ID=self.session if session is None else session)
        r = subprocess.run([sys.executable, self.tool, "--agent", agent, *args],
                           cwd=cwd or self.root, env=env, input=prompt,
                           text=True, capture_output=True, timeout=12)
        self.assertIn(r.returncode, codes, (r.stdout, r.stderr))
        return json.loads(r.stdout or r.stderr)

    def result(self, job, codes=(0,)):
        return self.call("result", job["job_id"], "--wait", "6", codes=codes)

    def test_parallel_sessions_and_single_successor(self):
        prompts = ["--continue\n$(echo nope) ✓ " + str(i) for i in range(8)]
        with ThreadPoolExecutor(8) as pool:
            jobs = list(pool.map(lambda p: self.call("submit", prompt=p), prompts))
            rows = list(pool.map(self.result, jobs))
            self.assertEqual([j["response"] for j in rows], prompts)
            for key in ("job_id", "conversation_id"):
                self.assertEqual(len({j[key] for j in rows}), len(rows))
            one, two = rows[:2]
            jid, cid = one["job_id"], one["conversation_id"]
            for wrong in (dict(agent="other"), dict(session=str(uuid.uuid4()))):
                for cmd in (("status", jid), ("result", jid), ("progress", jid), ("follow-up", jid, cid)):
                    self.assertEqual(self.call(*cmd, prompt="x", codes=(2,), **wrong)["error"], "job_not_found")
            self.call("follow-up", jid, two["conversation_id"], prompt="x", codes=(2,))
            self.call("follow-up", "", cid, prompt="x", codes=(2,))
            self.call("follow-up", jid, cid, prompt="x", codes=(2,), cwd=self.tool.parent)
            def follow(i):
                return self.call("follow-up", jid, cid, prompt=str(i), codes=(0, 2))
            turns = list(pool.map(follow, range(8)))
            self.assertEqual(sum(t["error"] == "parent_already_used" for t in turns), 7)
            winner = next(i for i, t in enumerate(turns) if "job_id" in t)
            child = self.result(turns[winner])
            self.assertEqual((child["parent_id"], child["conversation_id"], child["response"]),
                             (jid, cid, str(winner)))
            self.assertNotEqual(child["job_id"], jid)
            self.assertEqual(self.result(one), one)

    def test_rejected_before_prompt(self):
        job = self.result(self.call("submit", prompt="only permitted input"))
        cid = job["conversation_id"]
        for case in ("unsafe", "collision"):
            r = self.call("submit", prompt="never", case=case, other=cid)
            self.assertEqual(self.result(r, (1,))["status"], "failed")
        r = self.call("follow-up", job["job_id"], cid, prompt="never", case="wrong_init",
                      other=str(uuid.uuid4()))
        self.assertEqual(self.result(r, (1,))["error"], "conversation_mismatch")
        self.assertEqual((self.root / "received").read_text().splitlines(), [cid])

    def test_protocol_and_permission_errors(self):
        def run(case):
            r = self.result(self.call("submit", prompt="do not expose", case=case), (1,))
            self.assertEqual(r["status"], "blocked" if case == "denied" else "failed", case)
            self.assertIsNone(r["response"])
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(run, ("denied", "error_step", "wrong_step", "wrong_result",
                                "error", "empty", "exit", "missing", "duplicate", "broken")))

    def test_progress_retries_and_redaction(self):
        for case, status in (("retry", "completed"), ("same_step", "completed"),
                             ("unrelated", "failed"), ("css_error", "failed"), ("recovered_denied", "blocked")):
            job = self.call("submit", prompt="PRIVATE", case=case)
            result = self.result(job, (0, 1))
            self.assertEqual((result["status"], result["step_errors"]), (status, 1))
            page = self.call("progress", job["job_id"], "--wait", "1")
            self.assertNotIn("PRIVATE", str(page))
            self.assertEqual(page["steps"][0]["error"], "css_not_defined")
            if status == "completed":
                self.assertEqual(page["steps"][1]["retry_of"], 2)
                self.assertEqual(result["response"], "PRIVATE")
        bad = self.call("submit", prompt="test", case="wrong_step")
        self.result(bad, (1,))
        self.assertEqual(self.call("progress", bad["job_id"])["steps"], [])

    def test_independent_errors_cannot_report_pass(self):
        for case in ('no_index', 'different_command', 'browser_error'):
            with self.subTest(case=case):
                job = self.call("submit", prompt="PASS", case=case)
                result = self.result(job, (0, 1))
                self.assertEqual((result["error"], result["verdict"]), ("step_failed", "BLOCKED"))
                self.assertEqual(result["step_errors"], 2 if case == "no_index" else 1)
        recovered = self.result(self.call("submit", prompt="PASS", case="unindexed_retry"))
        self.assertEqual(recovered["verdict"], "PASS")

    def test_exit_after_deadline(self):
        job = self.call("submit", "--timeout", "1", prompt="PASS", case="late_exit")
        result = self.result(job, (0, 1))
        self.assertEqual((result["status"], result["error"]), ("timeout", "deadline_exceeded"))

    def test_progress_paging(self):
        job = self.call("submit", prompt="test", case="pages")
        self.result(job)
        jid = job["job_id"]
        self.call("progress", jid, "--after", "-1", codes=(2,))
        numbers = []
        for offset in (0, 25, 50, 53):
            page = self.call("progress", jid, "--after", str(offset))
            numbers.extend(s["seq"] for s in page["steps"])
            self.assertEqual(page["next_cursor"], len(numbers))
            self.assertEqual(page["has_more"], len(numbers) < 53)
            self.assertNotIn("PRIVATE", str(page))
        self.assertEqual(numbers, list(range(1, 54)))
        with closing(sqlite3.connect(self.root / ".agy-test/jobs.sqlite3")) as db, db:
            db.execute("DROP TABLE steps")
        self.assertEqual(self.call("progress", jid)["steps"], [])
        self.assertEqual(self.result(job)["response"], "test")

    def test_timeout_and_poll(self):
        job = self.call("submit", "--timeout", "1", prompt="x", case="hang")
        self.assertEqual(self.call("result", job["job_id"], "--until-done", codes=(1,))["status"], "timeout")
        job = self.call("submit", prompt="case", case="slow")
        self.assertIn(self.call("result", job["job_id"], codes=(3,))["status"], ("starting", "running"))
        self.assertNotIn("response", self.call("status", job["job_id"]))
        self.assertEqual(self.result(job)["response"], "case")

    def test_cancel_partial_line_and_descendants(self):
        import time
        self.assertEqual(self.call("list"), {"jobs": [], "next_before": None})
        job = self.call("submit", case="partial", prompt="PRIVATE")
        jid = job["job_id"]
        for _ in range(20):
            if (self.root / "received").exists():
                break
            time.sleep(.1)
        self.assertTrue((self.root / "received").exists())
        for kw in (dict(session="other"), dict(agent="other")):
            self.assertEqual(self.call("cancel", jid, codes=(2,), **kw)["error"], "job_not_found")
            self.assertEqual(self.call("list", **kw)["jobs"], [])
        self.assertEqual(self.call("list", "--active-only")["jobs"][0]["job_id"], jid)
        self.assertEqual(self.call("cancel", jid)["status"], "cancelled")
        self.assertEqual(self.call("cancel", jid)["status"], "cancelled")
        self.assertIsNone(self.result(job, (1,))["verdict"])
        self.assertEqual(self.call("list", "--active-only")["jobs"], [])
        time.sleep(2.1)
        self.assertFalse((self.root / "leak").exists())

    def test_verdict_and_history(self):
        for response, expected in [("PASS", "PASS"), ("ok\nVERDICT: PASS", "PASS"),
                                   ("PRIVATE\nVERDICT: FAIL", "FAIL"), ("VERDICT: BLOCKED", "BLOCKED"),
                                   ("FAIL\nVERDICT: PASS", None), ("PASS or FAIL", None), ("VERDICT: FAIL\nVERDICT: PASS", None),
                                   ("VERDICT: PASS\nDo not accept VERDICT: PASS", None),
                                   ("VERDICT: PASS\nnot done", None), ("completed", None)]:
            result = self.result(self.call("submit", prompt=response))
            self.assertEqual(result["verdict"], expected)
            self.assertEqual(self.call("cancel", result["job_id"])["status"], "completed")
        first = self.call("list", "--limit", "3")
        self.assertNotIn("response", str(first))
        self.assertNotIn("PRIVATE", str(first))
        second = self.call("list", "--before", first["next_before"])
        self.assertEqual(len({j["job_id"] for j in first["jobs"] + second["jobs"]}), 10)
        self.assertIsNone(second["next_before"])
        self.call("list", "--limit", "0", codes=(2,))
        self.call("list", "--before", first["next_before"], session="other", codes=(2,))
        blocked = self.result(self.call("submit", case="denied", prompt="PASS"), (1,))
        self.assertEqual(blocked["verdict"], "BLOCKED")

    def test_active_page_ignores_expired_workers(self):
        older = self.result(self.call("submit", prompt="older"))
        newer = self.result(self.call("submit", prompt="newer"))
        with closing(sqlite3.connect(self.root / ".agy-test/jobs.sqlite3")) as db, db:
            db.execute("UPDATE jobs SET status='running', response=NULL")
            db.execute("UPDATE jobs SET deadline=0 WHERE job_id=?", (newer["job_id"],))
        page = self.call("list", "--active-only", "--limit", "1")
        self.assertEqual([j["job_id"] for j in page["jobs"]], [older["job_id"]])
        self.assertIsNone(page["next_before"])
        self.assertEqual(self.call("list")["jobs"][0]["error"], "worker_lost")

    def test_abandoned_job(self):
        job = self.result(self.call("submit", prompt="fixture"))
        with closing(sqlite3.connect(self.root / ".agy-test/jobs.sqlite3")) as db, db:
            db.execute("UPDATE jobs SET status='running', deadline=0, response=NULL WHERE job_id=?",
                       (job["job_id"],))
        self.assertEqual(self.result(job, (1,))["error"], "worker_lost")
        self.assertEqual(self.call("status", job["job_id"])["status"], "failed")
        self.call("follow-up", job["job_id"], job["conversation_id"], prompt="x", codes=(2,))

    def test_input_and_unchanged_profile(self):
        for kw in (dict(prompt="  "), dict(prompt="x", session=""), dict(prompt="x", agent="../outside")):
            self.call("submit", codes=(2,), **kw)
        self.call("submit", "--timeout", "0", prompt="x", codes=(2,))
        self.call("submit", prompt="x", codes=(2,), cwd=TOOLS)
        self.assertEqual(self.result(self.call("submit", prompt="test"))["response"], "test")
        self.assertEqual(self.settings.read_text(), '{"toolPermission":"strict"}')
        self.assertEqual((self.root / ".agy-test/jobs.sqlite3").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
