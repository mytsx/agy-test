#!/usr/bin/env python3
"""Track Antigravity jobs by session and conversation. Tool permissions are auto-approved."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / ".agy-test"
AGY = Path(os.environ.get("AGY_BIN") or shutil.which("agy") or Path.home() / ".local/bin/agy")
SESSION = os.environ.get("_AGY_MCP_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
ACTIVE = ("starting", "running")
PAGE_SIZE = 25
TOOLS = frozenset("""
    run_command command_status send_command_input wait wait_5_seconds call_mcp_tool
    find_by_name grep_search list_dir view_file write_to_file replace_file_content
    multi_replace_file_content read_url_content open_browser_url browser_subagent
    browser_click_element browser_get_dom browser_input browser_press_key browser_refresh_page
    capture_browser_screenshot execute_browser_javascript read_browser_page list_browser_pages
    ask_permission ask_question invoke_subagent run_workflow search_web finish
""".split())


class JobError(Exception):
    pass


def database():
    db = sqlite3.connect(STORE / "jobs.sqlite3", timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS steps (
        job_id TEXT, seq INTEGER, at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        detail TEXT NOT NULL, issue TEXT, PRIMARY KEY(job_id,seq))""")
    return db


def lookup(db, agent, job_id):
    row = db.execute("SELECT * FROM jobs WHERE job_id=? AND session=? AND agent=?",
                     (job_id, SESSION, agent)).fetchone()
    if not row:
        raise JobError("job_not_found")
    job = dict(row)
    if job["status"] in ACTIVE and time.time() > job["deadline"] + 10:
        db.execute("UPDATE jobs SET status='failed', error='worker_lost' "
                   "WHERE job_id=? AND status IN ('starting','running')", (job_id,))
        return lookup(db, agent, job_id)
    return job


def safe_step(data):
    # Only store known labels. Tool arguments and output can contain secrets.
    index = data.get("step_index")
    if type(index) is not int or not 0 <= index < 2**31:
        index = None
    kind = data.get("step_type")
    state = data["state"]
    step = {"step_index": index,
            "type": kind if kind in ("user_input", "agent_response", "tool") else "step",
            "state": state if state in ("ACTIVE", "DONE", "ERROR", "PENDING", "CANCELED") else "UNKNOWN"}
    info = data.get("tool_info") or {}
    params = info.get("parameters") or {}
    tool = data.get("tool_name") or info.get("name")
    if tool:
        step["tool"] = tool if tool in TOOLS else "other"
    if tool == "call_mcp_tool":
        method = params.get("ToolName")
        if method in ("puppeteer_navigate", "puppeteer_evaluate", "puppeteer_click",
                      "puppeteer_screenshot", "execute_sql"):
            step["action"] = method
    if tool == "run_command":
        command = params.get("CommandLine", "")
        if "playwright" in command.lower() or "agy-browser.cjs" in command:
            step["action"] = "playwright"
    if state == "ERROR" or info.get("error"):
        step["error"] = "tool_error"
    if tool in ("run_command", "command_status") and state in ("DONE", "ERROR"):
        output = info.get("output")
        if isinstance(output, str):
            match = re.match(r"\s*Command exited with code (-?\d{1,10})\.", output)
            if match:
                step["exit_code"] = int(match[1])
                if step["exit_code"]:
                    step["error"] = "command_exit"
            if "error" in step:
                for marker, code in (("CSS is not defined", "css_not_defined"),
                                     ("document is not defined", "dom_unavailable"),
                                     ("window is not defined", "dom_unavailable"),
                                     ("strict mode violation", "ambiguous_locator"),
                                     ("TimeoutError", "tool_timeout"),
                                     ("Cannot find module", "module_not_found")):
                    if marker in output:
                        step["error"] = code
                        break
    return step


def progress(db, job_id, after):
    rows = db.execute("SELECT seq,at,detail FROM steps WHERE job_id=? AND seq>? ORDER BY seq LIMIT ?",
                      (job_id, after, PAGE_SIZE + 1)).fetchall()
    steps = [dict(seq=r["seq"], at=r["at"], **json.loads(r["detail"])) for r in rows[:PAGE_SIZE]]
    return {"steps": steps, "next_cursor": steps[-1]["seq"] if steps else after,
            "has_more": len(rows) > PAGE_SIZE}


def exchange(db, job, prompt, timeout, tmp):
    cmd = [AGY, "--no-server", "--dangerously-skip-permissions",
           "--log-file", tmp / "agy.log",
           "--input-format", "stream-json", "--output-format", "stream-json",
           "--print-timeout", f"{timeout}s"]
    expected = job["conversation_id"]
    if expected:
        cmd.extend(["--conversation", expected])

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            env=dict(os.environ, AGY_TEST_JOB_ID=job["job_id"]))
    try:
        line = proc.stdout.readline()
        if not line:
            raise JobError("agy_start_failed")
        start = json.loads(line)
        if start["event"] != "init":
            raise JobError("missing_init")
        cid, init = start["conversation_id"], start["init"]
        if not isinstance(cid, str) or str(uuid.UUID(cid)) != cid or (expected and cid != expected):
            raise JobError("conversation_mismatch")
        if init["permission_mode"] != "always-proceed" or init["cwd"] != job["cwd"]:
            raise JobError("unsafe_init")
        # Claim the conversation before sending any user input.
        try:
            claimed = db.execute("UPDATE jobs SET conversation_id=?, status='running' "
                                 "WHERE job_id=? AND status='starting'", (cid, job["job_id"]))
            if claimed.rowcount != 1:
                raise JobError("job_inactive")
        except sqlite3.IntegrityError:
            raise JobError("conversation_in_use")

        message = {"event": "user", "message": {"content": prompt}}
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        proc.stdin.close()
        result = None
        previous = {}
        errors = {}
        for line in proc.stdout:
            event = json.loads(line)
            kind = event["event"]
            if kind not in ("step_update", "result") or result is not None:
                raise JobError("unexpected_event")
            data = event[kind]
            if data["conversation_id"] != cid or event.get("conversation_id", cid) != cid:
                raise JobError("conversation_mismatch")
            if kind == "result":
                result = data
                continue
            if data.get("step_type") == "system_message" and data.get("state") == "DONE":
                continue
            step = safe_step(data)
            index = step["step_index"]
            if previous.get(index) == step:
                continue
            previous[index] = step.copy()
            # Only a matching step or identical tool call can clear a previous error.
            params = (data.get("tool_info") or {}).get("parameters")
            key = (data["tool_name"], params) if data.get("tool_name") and params else None
            for failed, signature in list(errors.items()):
                if (index is not None and index == failed) or (key and key == signature):
                    step["retry_of"] = failed
                    if step["state"] == "DONE" or "error" in step:
                        del errors[failed]
            if "error" in step:
                errors[index] = key
            # Browser events can arrive concurrently. Assign the sequence atomically.
            db.execute("""INSERT INTO steps(job_id,seq,detail,issue)
                          SELECT ?,coalesce(max(seq),0)+1,?,? FROM steps WHERE job_id=?""",
                       (job["job_id"], json.dumps(step), step.get("error"), job["job_id"]))

        code = proc.wait()
        if result is None:
            raise JobError("missing_result")
        if result.get("denied_actions"):
            return "blocked", "permission_denied", None
        if code or result["status"] != "SUCCESS" or result.get("error"):
            raise JobError("agy_failed")
        if errors:
            raise JobError("step_failed")
        response = result["response"]
        if not isinstance(response, str) or not response.strip():
            raise JobError("empty_response")
        return "completed", None, response
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def expire(signum, frame):
    raise TimeoutError


def worker(db, job, prompt, timeout):
    with open(os.devnull, "r+b") as null:
        for fd in (0, 1, 2):
            os.dup2(null.fileno(), fd)
    signal.signal(signal.SIGALRM, expire)
    signal.alarm(timeout)
    try:
        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            outcome = exchange(db, job, prompt, timeout, Path(tmp))
    except TimeoutError:
        outcome = "timeout", "deadline_exceeded", None
    except JobError as exc:
        outcome = "failed", str(exc), None
    except (ValueError, KeyError, TypeError, AttributeError):
        outcome = "failed", "invalid_protocol_or_settings", None
    except (OSError, sqlite3.Error):
        outcome = "failed", "worker_error", None
    finally:
        signal.alarm(0)
    db.execute("UPDATE jobs SET status=?, error=?, response=? "
               "WHERE job_id=? AND status IN ('starting','running')",
               (*outcome, job["job_id"]))


def submit(db, args):
    cwd = Path.cwd()
    if not cwd.is_relative_to(ROOT) or cwd.is_relative_to(STORE):
        raise JobError("outside_worktree")
    if not AGY.is_file() or not os.access(AGY, os.X_OK):
        raise JobError("agy_unavailable")
    if not 1 <= args.timeout <= 3600:
        raise JobError("invalid_timeout")
    if args.action == "follow-up":
        parent = lookup(db, args.agent, args.job_id)
        if parent["status"] != "completed" or parent["conversation_id"] != args.conversation_id:
            raise JobError("invalid_parent_or_conversation")
        if str(cwd) != parent["cwd"]:
            raise JobError("workspace_mismatch")
        if args.project_instructions is None:
            args.project_instructions = parent["project_instructions"]
    prompt = sys.stdin.read() if not sys.stdin.isatty() else ""
    if not prompt.strip():
        raise JobError("empty_prompt")
    if args.project_instructions:
        local = ROOT / "agy-test.local.md"
        if local.is_symlink() or not local.is_file():
            raise JobError("missing_project_instructions")
        prompt = local.read_text(encoding="utf-8") + "\n" + prompt
    job_id = str(uuid.uuid4())
    try:
        db.execute("""INSERT INTO jobs
            (job_id,session,agent,parent_id,conversation_id,cwd,status,deadline,project_instructions)
            VALUES (?,?,?,?,?,?,'starting',?,?)""",
            (job_id, SESSION, args.agent, args.job_id, args.conversation_id,
             str(cwd), time.time() + args.timeout, bool(args.project_instructions)))
    except sqlite3.IntegrityError:
        raise JobError("parent_already_used")
    return lookup(db, args.agent, job_id), prompt


def launch():
    # Avoid opening SQLite after fork on macOS.
    child = subprocess.Popen([sys.executable, __file__, "--worker", *sys.argv[1:]],
                             stdout=subprocess.PIPE, start_new_session=True)
    with child.stdout:
        receipt = child.stdout.readline()
    if not receipt:
        return child.wait() or 2
    sys.stdout.buffer.write(receipt)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--agent", required=True, help="Stable agent name within a client session")
    parser.set_defaults(job_id=None, conversation_id=None, wait=0, after=0, until_done=False)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("submit", "follow-up", "status", "progress", "result"):
        cmd = sub.add_parser(action)
        if action != "submit":
            cmd.add_argument("job_id")
        if action == "follow-up":
            cmd.add_argument("conversation_id")
        if action in ("submit", "follow-up"):
            cmd.add_argument("--timeout", type=int, default=300)
            cmd.add_argument("--project-instructions", action=argparse.BooleanOptionalAction)
        if action in ("progress", "result"):
            cmd.add_argument("--wait", type=int, default=0)
        if action == "result":
            cmd.add_argument("--until-done", action="store_true", help="Wait for the job to finish")
        if action == "progress":
            cmd.add_argument("--after", type=int, default=0)
    args = parser.parse_args()
    submitting = args.action in ("submit", "follow-up")
    if submitting and not args.worker:
        return launch()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", args.agent):
        raise JobError("invalid_agent")
    if os.environ.get("CLAUDECODE") and not SESSION:
        raise JobError("missing_claude_session")
    if not 0 <= args.wait <= 3600 or (args.until_done and args.wait):
        raise JobError("invalid_wait")
    if not 0 <= args.after < 2**31:
        raise JobError("invalid_cursor")
    os.umask(0o077)
    STORE.mkdir(exist_ok=True)
    if STORE.is_symlink() or STORE.stat().st_mode & 0o077 or (STORE / "jobs.sqlite3").is_symlink():
        raise JobError("unsafe_store")
    if not submitting and not (STORE / "jobs.sqlite3").is_file():
        raise JobError("job_not_found")
    db = database()
    extra = {}
    if submitting:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY, session TEXT, agent TEXT, parent_id TEXT UNIQUE,
                conversation_id TEXT, cwd TEXT, status TEXT, deadline REAL, error TEXT, response TEXT,
                project_instructions INTEGER NOT NULL DEFAULT 0);
            CREATE UNIQUE INDEX IF NOT EXISTS new_conversation
                ON jobs(conversation_id) WHERE parent_id IS NULL;
        """)
        job, prompt = submit(db, args)
        extra["project_instructions"] = bool(args.project_instructions)
    else:
        until = time.monotonic() + args.wait
        while True:
            job = lookup(db, args.agent, args.job_id)
            if args.action == "progress":
                extra = progress(db, args.job_id, args.after)
                if extra["steps"] and job["conversation_id"]:
                    break
            if job["status"] not in ACTIVE or (not args.until_done and time.monotonic() >= until):
                break
            time.sleep(0.5 if args.until_done else 0.2)
        last = db.execute("""SELECT seq,at,detail,strftime('%s',at) AS ts FROM steps
                             WHERE job_id=? ORDER BY seq DESC LIMIT 1""", (args.job_id,)).fetchone()
        extra["last_step"] = dict(seq=last["seq"], at=last["at"], **json.loads(last["detail"])) if last else None
        extra["step_errors"] = db.execute("SELECT count(issue) FROM steps WHERE job_id=?",
                                          (args.job_id,)).fetchone()[0]
        if job["status"] in ACTIVE:
            extra["remaining_seconds"] = max(0, int(job["deadline"] - time.time()))
            extra["idle_seconds"] = max(0, int(time.time()) - int(last["ts"])) if last else None
    fields = ["job_id", "agent", "parent_id", "conversation_id", "status", "error"]
    if args.action == "result":
        fields.append("response")
    print(json.dumps({**{key: job[key] for key in fields}, **extra}, ensure_ascii=False), flush=True)
    if submitting:
        worker(db, job, prompt, args.timeout)
    if args.action == "result" and job["status"] != "completed":
        return 3 if job["status"] in ACTIVE else 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (JobError, OSError, sqlite3.Error, UnicodeError) as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, JobError) else "local_error"}), file=sys.stderr)
        sys.exit(2)
