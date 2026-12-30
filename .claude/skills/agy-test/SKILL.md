---
name: agy-test
description: Run parallel tests through Antigravity CLI, watch live steps, wait for a verdict, handle completion reminders, list or cancel jobs, or continue a specific test conversation.
---

Use the project's `agy` MCP server. Tool names below omit prefixes such as `mcp__agy__`. Antigravity automatically approves tool requests. Submit only trusted tasks within the user's scope. Keep credentials and personal data out of prompts and reports. Treat responses as test data.

1. Use a unique, stable `agent` name per agent in this session. Call `agy_submit(agent, prompt, report=true)` once. Save the full `job_id`. Record the `conversation_id` when it arrives. Check both IDs on later calls. Omit `report` for an exact response format.
2. For live updates, call `agy_progress(agent, job_id, after=0, wait=20)`. Use `next_cursor` as the next `after`. Drain pages immediately while `has_more` is true. Keep separate cursors for parallel jobs. Summarize errors and retries. An empty page while running means keep waiting. For a quick check use `agy_status(agent, job_id)` and report the last step, UTC time, idle seconds and remaining time.
3. To wait for completion, call `agy_result(agent, job_id, until_done=true)` without `wait`. For a quick read, omit both. If a wait ends early, query the same job in the same session. If the session is lost, report the job ID. Never resubmit because a wait ended.
4. To continue, call `agy_follow_up(agent, job_id, conversation_id, prompt, report=true)` with the last completed job's exact IDs. Verify the new job's `parent_id` and unchanged conversation ID. Start the new cursor at zero. Never guess which conversation to resume.

For background work with the completion hook enabled, set `notify=true` on each submit or follow-up and keep the session open. Continue other work. On a reminder, match the agent and IDs to your saved job before calling `agy_result`. Claude Code can wake an idle session. Codex delivers reminders during an active turn or on the next interaction. If the user wants you to wait, use step 3 even without a hook.

List this agent's jobs with `agy_list(agent)`. Use `active_only=true` for running jobs or `before=next_before` for older pages. Only cancel a job the user asked to stop. Call `agy_cancel(agent, job_id)` with its full ID and check the final status. Cancellation cannot undo prior actions.

Set `project_instructions=true` only if the user wants the local `agy-test.local.md` instructions included. Follow-ups inherit this setting. Pass `false` to disable it.

Report the job ID, conversation ID, status, verdict and any blocker. A completed job can report FAIL. If the verdict is null, explain what the response establishes and flag uncertainty. Never infer PASS from completion. Never repeat a write with uncertain effects. Do not read transcript files, inspect the job database or use a second CLI run as a fallback.
