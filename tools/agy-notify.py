"""Opt-in PostToolUse reminder. Only a matched job's metadata reaches the client."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid

DB = Path(__file__).resolve().parents[1] / ".agy-test/jobs.sqlite3"


def receipt(value):
    # Hosts expose a structured result, a text block, or its JSON payload.
    if isinstance(value, str):
        value = json.loads(value)
    if isinstance(value, dict):
        if value.get("isError") or value.get("is_error"):
            return {}
        for key in ("structuredContent", "structured_content", "content"):
            if value.get(key) is not None:
                value = value[key]
                break
    if isinstance(value, list):
        value, = value
    if value.get("type") == "text":
        return json.loads(value["text"])
    return value


def canonical(value):
    return isinstance(value, str) and str(uuid.UUID(value)) == value


def desktop_notice(jid, status):
    # Only short IDs and fixed state names may appear on a lock screen.
    text = f"Job {jid[:8]} {status}"
    if sys.platform == "darwin":
        cmd = ["/usr/bin/osascript", "-e", f'display notification "{text}" with title "agy-test"']
    elif sys.platform.startswith("linux"):
        cmd = ["/usr/bin/notify-send", "agy-test", text]
    else:
        return
    try:
        subprocess.run(cmd, timeout=3, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass


def wait_for_job(client, event):
    tool = event["tool_name"]
    if event["hook_event_name"] != "PostToolUse" or tool not in (
            "mcp__agy__agy_submit", "mcp__agy__agy_follow_up"):
        return
    args = event["tool_input"]
    if args.get("notify") is not True:
        return
    job = receipt(event["tool_response"])
    agent, jid, sid = args["agent"], job["job_id"], event["session_id"]
    if (job.get("notify") is not True or job["agent"] != agent or not canonical(jid)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", agent)
            or not isinstance(sid, str) or not sid.strip()):
        return
    parent, conversation = job["parent_id"], job["conversation_id"]
    if conversation is not None and not canonical(conversation):
        return
    if tool == "mcp__agy__agy_follow_up":
        if (not canonical(parent) or parent == jid or parent != args["job_id"]
                or not conversation or conversation != args["conversation_id"]):
            return
    elif parent is not None:
        return
    if DB.is_symlink() or DB.parent.is_symlink() or DB.parent.stat().st_mode & 0o077:
        return

    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
        while True:
            row = db.execute("""SELECT session,conversation_id,status,deadline FROM jobs
                                WHERE job_id=? AND agent=? AND parent_id IS ?""",
                             (jid, agent, parent)).fetchone()
            if not row:
                return
            owner, cid, status, deadline = row
            if client == "claude":
                if owner != sid or sid.startswith("stdio:"):
                    return
            elif not re.fullmatch(r"stdio:[0-9a-f]{32}:(threadId|sessionId):" + re.escape(sid), owner):
                return
            if (cid is not None and not canonical(cid)) or (conversation and cid != conversation):
                return
            if status in ("starting", "running"):
                if time.time() <= deadline + 10:
                    time.sleep(0.5)
                    continue
                status = "worker_lost"
            elif status not in ("completed", "blocked", "failed", "timeout", "cancelled"):
                return
            if sys.argv[2:] == ["--desktop"]:
                desktop_notice(jid, status)
            message = f"agy-test job {status}. Call agy_result with agent={agent} and job_id={jid}."
            return message + (f" Verify conversation_id={cid}." if cid else "")


if (__name__ == "__main__" and sys.argv[1:2] in (["claude"], ["codex"])
        and sys.argv[2:] in ([], ["--desktop"])):
    try:
        message = wait_for_job(sys.argv[1], json.load(sys.stdin))
    except (AttributeError, KeyError, OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
        # A malformed event must never wake the client or expose its contents.
        sys.exit(0)
    if message:
        if sys.argv[1] == "claude":
            print(message, file=sys.stderr)
            sys.exit(2)  # asyncRewake sends the reminder to the originating Claude session.
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}))
