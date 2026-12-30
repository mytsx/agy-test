# agy-test

Run Antigravity CLI tests from Claude Code or a terminal. Each request gets a job ID. Follow a job live, wait for its final answer, or continue its exact conversation without picking up another agent's work.

> [!WARNING]
> Every submission and follow-up runs `agy --no-server --dangerously-skip-permissions`. Antigravity can run commands, modify files and use connected tools without asking for approval. Use only trusted prompts and projects in an environment you control. Job tracking does not sandbox commands or isolate shared files, accounts or services.

## Start in Claude Code

Use a POSIX system with Python 3.13, Claude Code and an authenticated Antigravity CLI that supports stream JSON and `--conversation`. The runner uses your existing CLI login. It looks for `AGY_BIN`, then `agy` on PATH, then `~/.local/bin/agy`.

Run these commands from the repository root. Keep the virtual environment active when starting Claude so the [MCP configuration](.mcp.json) finds the right `python3`.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
claude
```

Check that `agy` is connected in `/mcp`. Try the [skill](.claude/skills/agy-test/SKILL.md) with a small test.

```text
/agy-test Compare expected 12 with actual 11. Show live steps, wait for the result and report PASS or FAIL.
```

The expected verdict is **FAIL**. A job marked `completed` means Antigravity returned an answer. Read the answer for the test verdict.

To use this in another project, copy the runner and server from `tools/`, the skill directory and optionally the browser helper, keeping their relative paths. Merge the `agy` entry into the project's existing MCP configuration and include the local exclusions from [this .gitignore](.gitignore). Install the Python dependency in that project's environment.

## Track parallel jobs

Use a distinct, stable `agent` name per agent. MCP calls require the session ID supplied by Claude Code. Keep the session, agent and working directory consistent throughout a conversation.

| MCP tool | What to do |
| --- | --- |
| `agy_submit` | Send `agent` and `prompt` once. Save `job_id`. The `conversation_id` may arrive later. |
| `agy_status` | Pass `agent` and `job_id` to check the last step, UTC timestamp, idle time and remaining time. |
| `agy_progress` | Pass `agent`, `job_id`, `after=0` and `wait=20`. Keep a separate `next_cursor` per job and use it as the next `after`. Drain pages of up to 25 events while `has_more` is true. |
| `agy_result` | Pass `agent`, `job_id` and `until_done=true` to wait for a terminal state. Omit `wait` in this mode. |
| `agy_follow_up` | Send `agent`, the last completed job's `job_id` and `conversation_id`, and a new `prompt`. Each parent accepts one follow-up. Track the new job ID from cursor zero. |

Jobs default to a 300-second timeout. Set `timeout` from 1 to 3600 seconds when submitting or continuing. A bounded MCP `wait` of 0 to 60 seconds only controls polling. If a client stops waiting, query the same job again. Check for side effects before retrying any failed write.

## Terminal

The Python runner also works without Claude or the MCP package. Run it from the project root. Outside Claude, terminal calls share a local session, so use unique agent names.

```sh
printf '%s\n' 'Compare expected 12 with actual 11. Return PASS or FAIL.' |
  python3 tools/agy-test.py --agent example submit --timeout 120

# Set JOB_ID to the full job_id from the receipt.
python3 tools/agy-test.py --agent example progress "$JOB_ID" --after 0 --wait 20
python3 tools/agy-test.py --agent example result "$JOB_ID" --until-done

# Set CONVERSATION_ID from the completed result.
printf '%s\n' 'Now compare expected 12 with actual 12.' |
  python3 tools/agy-test.py --agent example follow-up "$JOB_ID" "$CONVERSATION_ID"
```

## Local instructions and data

Put optional test conventions in `agy-test.local.md` at the project root. Set `project_instructions=true` or use `--project-instructions` to send the file contents with a prompt. Follow-ups inherit the setting. Disable it with `false` or `--no-project-instructions`. Never put credentials in instructions or prompts.

Progress contains selected event labels and timestamps. Final responses are stored verbatim in `.agy-test/jobs.sqlite3` and may contain sensitive data. Both the job directory and the local instructions file are ignored by Git. Antigravity may also retain its own conversation history.

## Optional browser tests

With Node.js 24 or later, install Playwright and Chromium in the project to use [the browser helper](tools/agy-browser.cjs).

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
node --test tools/test_agy_browser.cjs
```

`withBrowser` opens a fresh Chromium instance at 2880 × 1800 by default. Use locators or `page.evaluate` for DOM access. `capturePng` checks the actual PNG dimensions and refuses to overwrite files. Pass sensitive locators to mask them.

```js
const { withBrowser, buttonState, capturePng } = require('./tools/agy-browser.cjs')

withBrowser(async page => {
  await page.setContent('<button>Save</button><span>Private</span>')
  const save = await buttonState(page.getByRole('button', { name: 'Save' }))
  if (!save.visible || !save.enabled) throw new Error('Save unavailable')
  await capturePng(page, 'example.png', [page.locator('span')])
}, { viewport: { width: 1440, height: 900 } })
```

## Offline checks

The Python tests use a fake Antigravity executable in temporary workspaces. Install the MCP dependency above to include the stdio tests. Set `AGY_LONG_TEST=1` to exercise concurrent waits lasting over a minute.

```sh
python -B -m unittest discover -s tools -p 'test_agy*.py' -v
```
