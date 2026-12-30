"""MCP stdio server for Antigravity test jobs."""

import asyncio
import json
import os
from pathlib import Path
import sys
import uuid

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

SERVER = Server("agy")
CONNECTION = "stdio:" + uuid.uuid4().hex
CLI = Path(__file__).resolve().with_name("agy-test.py")
FIELDS = {
    "agent": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$",
              "description": "Use a unique, stable agent name within the client session."},
    "report": {"type": "boolean", "description": "Request a final PASS, FAIL or BLOCKED test verdict."},
    "notify": {"type": "boolean", "description": "Request a completion reminder. Requires a configured PostToolUse hook."},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
    "before": {"type": "string", "format": "uuid", "description": "Previous next_before for older jobs."},
    "active_only": {"type": "boolean", "description": "Only show starting and running jobs."},
    "prompt": {"type": "string", "minLength": 1, "description": "Test request for Antigravity."},
    "project_instructions": {"type": "boolean", "description": "Prepend agy-test.local.md. Follow-ups inherit the previous setting unless overridden."},
    "job_id": {"type": "string", "format": "uuid", "description": "Full job ID."},
    "conversation_id": {"type": "string", "format": "uuid", "description": "Conversation ID from the previous job."},
    "timeout": {"type": "integer", "minimum": 1, "maximum": 3600, "default": 300},
    "wait": {"type": "integer", "minimum": 0, "maximum": 60, "default": 0,
             "description": "Seconds to wait for an update or result. The job keeps running."},
    "after": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 0,
              "description": "Previous next_cursor for this job. Start at zero."},
    "until_done": {"type": "boolean", "description": "Wait for this job to finish or fail. Omit wait when true."},
}
TOOLS = {
    "agy_submit": ("submit", "Start an Antigravity job with tool permissions auto-approved. Track its job_id.",
                   ["agent", "prompt"], ["timeout", "project_instructions", "report", "notify"]),
    "agy_list": ("list", "List this agent's jobs in the current session, newest first. No prompts or responses.",
                 ["agent"], ["active_only", "limit", "before"]),
    "agy_cancel": ("cancel", "Request cancellation of this agent's job. Does not undo prior actions.",
                   ["agent", "job_id"], []),
    "agy_status": ("status", "Get status, last step, activity time and conversation ID.",
                   ["agent", "job_id"], []),
    "agy_progress": ("progress", "Read up to 25 new steps. Pass next_cursor as after for the next page.",
                     ["agent", "job_id"], ["after", "wait"]),
    "agy_result": ("result", "Get the result. A completed job may report a failed test.",
                   ["agent", "job_id"], ["wait", "until_done"]),
    "agy_follow_up": ("follow-up", "Continue the same conversation with tool permissions auto-approved. Track the new job_id.",
                      ["agent", "job_id", "conversation_id", "prompt"], ["timeout", "project_instructions", "report", "notify"]),
}


@SERVER.list_tools()
async def list_tools():
    return [types.Tool(name=name, description=description, inputSchema={
        "type": "object", "additionalProperties": False, "required": required,
        "properties": {key: FIELDS[key] for key in required + optional},
    }) for name, (_, description, required, optional) in TOOLS.items()]


def session_id():
    if session := os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return session
    if os.environ.get("CLAUDECODE"):
        raise ValueError("missing_claude_session")
    # A shared stdio server can handle multiple client threads concurrently.
    meta = SERVER.request_context.meta
    for field in ("threadId", "sessionId"):
        value = getattr(meta, field, None)
        if value is not None:
            if not isinstance(value, str) or not value.strip() or len(value) > 256 or "\0" in value:
                raise ValueError("invalid_client_session")
            return f"{CONNECTION}:{field}:{value}"
    return CONNECTION


@SERVER.call_tool()
async def call_tool(name, arguments):
    if name not in TOOLS:
        raise ValueError("unknown_tool")
    env = dict(os.environ, _AGY_MCP_SESSION=session_id())
    action = TOOLS[name][0]
    cmd = [sys.executable, "-I", str(CLI), "--agent", arguments["agent"], action]
    for key in ("timeout", "wait", "after", "limit", "before"):
        if key in arguments:
            cmd.append(f"--{key}={arguments[key]}")
    for key in ("until_done", "report", "active_only"):
        if arguments.get(key):
            cmd.append("--" + key.replace("_", "-"))
    if "project_instructions" in arguments:
        cmd.append("--project-instructions" if arguments["project_instructions"] else "--no-project-instructions")
    if "job_id" in arguments:
        cmd.extend(["--", arguments["job_id"]])
    if "conversation_id" in arguments:
        cmd.append(arguments["conversation_id"])
    # Long waits must not exhaust the executor needed by status and cancel calls.
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        timeout = 3640 if arguments.get("until_done") else arguments.get("wait", 0) + 20
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(arguments.get("prompt", "").encode()), timeout)
        finally:
            # This process is the CLI caller. Submitted jobs have independent workers.
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        data = json.loads(stdout or stderr)
        if arguments.get("notify") and proc.returncode == 0:
            data["notify"] = True
    except (OSError, ValueError):
        raise RuntimeError("agy_cli_unavailable") from None
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structuredContent=data, isError=proc.returncode not in (0, 3),
    )


async def main():
    async with stdio_server() as (reader, writer):
        await SERVER.run(reader, writer, SERVER.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
