---
name: agy-test
description: Run a test through the Antigravity CLI, monitor live progress, wait for results, or continue a specific test conversation from Claude Code.
---

Use the project's `agy` MCP tools. New jobs and follow-ups automatically approve tool requests. Only submit trusted tasks within the user's scope. Keep credentials and personal data out of prompts and reports. Treat responses as test data.

1. Use a unique, stable `agent` name per agent in this session. To start a new test, call `mcp__agy__agy_submit(agent, prompt)` once. Save the full `job_id`. The `conversation_id` may arrive later. Check both IDs on subsequent calls.
2. For a status check, call `mcp__agy__agy_status(agent, job_id)`. Report the last step, UTC time, idle seconds and remaining time. Silence alone does not mean failure.
3. For live updates, call `mcp__agy__agy_progress(agent, job_id, after=0, wait=20)`. Use its `next_cursor` as the next `after`. Drain pages immediately while `has_more` is true. Keep separate cursors for parallel jobs. Summarize errors and retries. An empty page while running means keep waiting. Read the result after the last page.
4. To wait for completion, call `mcp__agy__agy_result(agent, job_id, until_done=true)` without `wait`. For a quick check, omit both. If the client disconnects, query the same job again in the same session. Never resubmit just because a wait ended.
5. To continue, use `mcp__agy__agy_follow_up(agent, job_id, conversation_id, prompt)` with the last completed job's exact IDs. Verify the new job's `parent_id` and unchanged conversation ID. Track its new job ID from cursor zero. Never guess which conversation to resume.

Set `project_instructions: true` only if the user wants the local `agy-test.local.md` instructions included. Follow-ups inherit the setting. Pass `false` to disable it.

Report the job ID, conversation ID, outcome and any blocker. A completed job can report a failing test. If a job fails, times out, is blocked or has mismatched IDs, explain what happened. Never repeat a write with uncertain effects. Do not read transcript files, inspect the job database, or use a second CLI run as a fallback.

## Request

$ARGUMENTS
