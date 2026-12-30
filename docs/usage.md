# agy-test usage guide

[Quick start](../README.md#quick-start) · [Project rules](#custom-workflows) · [MCP tools](#mcp-tools) · [Notifications](#completion-notifications) · [Troubleshooting](#troubleshooting) · [Terminal](#terminal) · [Browser tests](#browser-tests) · [Offline checks](#offline-checks)

## Existing projects

From a reviewed [agy-test checkout](https://github.com/mytsx/agy-test), use Python 3.13 on a POSIX system. Point the installer at an existing trusted project directory.

```sh
python3.13 tools/agy-install.py /path/to/project --client both
```

- Choose `claude`, `codex` or `both`. Start a new client from the target root and check `/mcp`. The installer creates `.agy-test/venv`, installs [the Python dependency](../requirements.txt), copies the tools and skill, merges the selected server entries and adds project-local Git exclusions. Playwright and hooks are optional and installed separately.
- To upgrade, run `git pull --ff-only` in the source checkout, review the changes and rerun the same command. The installer checks managed files against `.agy-test/install.json`. If it reports a conflict, compare your local version with the source before merging manually. Keep project-specific instructions in `agy-test.local.md`.
- To try the repository itself, use `.` as the target. The bundled configs and skills stay in place. Run `. .agy-test/venv/bin/activate` before starting a client there.

### Manual setup

For a manual installation, keep the same paths relative to the project root.

1. Copy [the runner](../tools/agy-test.py) and [MCP server](../tools/agy-mcp.py) into `tools/`. For reminders, also copy [the hook script](../tools/agy-notify.py). Add the [browser helper](../tools/agy-browser.cjs) if you use Playwright.
2. Install the [MCP dependency](../requirements.txt) in your virtual environment. Merge the local exclusions from [.gitignore](../.gitignore).
3. Add the configuration and skill for your client. Merge only the `agy` server entry into an existing config. Start the client from the project root with the virtual environment active, or configure the absolute path to its Python interpreter.

| Client | Server configuration | Skill |
| --- | --- | --- |
| Claude Code | [.mcp.json](../.mcp.json) | Copy the [skill folder](../.claude/skills/agy-test) to `.claude/skills/agy-test/`. Invoke `/agy-test`. |
| Codex | [.codex/config.toml](../.codex/config.toml) | Copy the [same folder](../.claude/skills/agy-test) to `.agents/skills/agy-test/`. Invoke `$agy-test`. |
| Other stdio clients | Run `python3 -I -B tools/agy-mcp.py` from the project root. | Call the MCP tools directly. |

In this repository the Codex skill is a symlink to the Claude Code skill. When copying only the Codex integration, copy the actual folder. Review the project before trusting it. See the [Codex MCP guide](https://developers.openai.com/codex/mcp/) and [skill locations](https://developers.openai.com/codex/skills/).

The runner looks for `AGY_BIN`, then `agy` on PATH, then `~/.local/bin/agy`. Use an authenticated CLI that supports stream JSON and `--conversation`. New jobs and follow-ups use `--no-server --dangerously-skip-permissions`. Only use this setup with trusted code and inputs.

## Custom workflows

Copy the [starter workflow](../examples/project-instructions.md) into `agy-test.local.md` at the project root. Adjust the local address, the action to take and the expected outcome. You can add more named sections to the same file.

```text
/agy-test Run empty-cart with project_instructions=true. Show live steps and wait for the result.
```

```text
$agy-test Run empty-cart with project_instructions=true. Show live steps and wait for the result.
```

The workflow name is part of the prompt. The runner prepends the **whole file** when enabled. The runner requires a regular file and rejects symlinks. Follow-ups inherit the setting. Set `project_instructions=false` to stop sending the file on later turns. Earlier messages remain in the conversation.

Keep credentials and personal data out of instructions and prompts. Git ignores the local file and `.agy-test/`. Progress contains selected labels and timestamps. The database at `.agy-test/jobs.sqlite3` stores final responses verbatim. Antigravity may also retain conversation history.

## MCP tools

Use a stable, unique `agent` name per agent in a session. Pass it on every call.

| Tool | Inputs besides `agent` | Behavior |
| --- | --- | --- |
| `agy_submit` | `prompt` | Returns a new `job_id`. The `conversation_id` may arrive later. |
| `agy_status` | `job_id` | Shows the last step, UTC timestamp, idle time and remaining time while running. |
| `agy_progress` | `job_id`, `after=0`, `wait=20` | Returns up to 25 steps. Use `next_cursor` as the next `after` and drain pages while `has_more` is true. |
| `agy_result` | `job_id`, `until_done=true` | Waits for a terminal state. Omit `wait` in this mode. |
| `agy_follow_up` | `job_id`, `conversation_id`, `prompt` | Continues a completed job in the same directory. Each parent accepts one follow-up. Start the new job's cursor at zero. |
| `agy_list` | `active_only`, `limit`, `before` (all optional) | Lists only this agent's jobs in this session, newest first. Default 20, range 1–100. Pass `next_before` as `before` until null. Omits prompts and responses. |
| `agy_cancel` | `job_id` | Requests cancellation. Returns the current state if already finished. |

**Timing.** Submit and follow-up accept `timeout` from 1 to 3600 seconds, default 300. An MCP `wait` of 0 to 60 seconds only limits polling. For a blocking wait, set the client's tool timeout longer than the job timeout. If the wait ends early, query the same job again. Check for side effects before retrying a write.

**Parallel jobs.** Keep each job's IDs and cursor together. Claude Code supplies a session ID. Other clients get a separate namespace per stdio connection, further scoped by `threadId` or `sessionId` metadata when available. Keep the connection open. If your client shares a server between chats without either identifier, use a separate server per chat. Jobs share the host's filesystem and services.

## Verdicts and cancellation

Set `report=true` on each `agy_submit` or `agy_follow_up` to request a final line such as `VERDICT: PASS`. Omit it for tasks that require an exact response. The server also recognizes a bare verdict. Read `status` and `verdict` together.

| Status | Verdict | Meaning |
| --- | --- | --- |
| `completed` | `PASS` or `FAIL` | Antigravity reported success or a confirmed mismatch. |
| `completed` | `BLOCKED` or null | The reply reported a blocker or lacked a single clear verdict. Inspect the response. |
| `blocked`, `failed`, `timeout` | `BLOCKED` | The run could not provide a reliable test answer. Check `error`. |
| `starting`, `running`, `cancelled` | null | There is no test verdict. |

Only the worker that started the job signals its Antigravity process group. If cancellation returns `cancel_requested` in `error`, read the final state with `agy_result`. A job can finish before cancellation takes effect. Detached processes can survive. Check for writes or external actions before retrying.

## Completion notifications

Reminders are opt-in. Review [the script](../tools/agy-notify.py) and add the matching `PostToolUse` entry once to the target project's hooks. Duplicate entries can send duplicate reminders. Keep other entries intact. Use the server name `agy`, start from the project root and keep the client open.

| Client | Example and destination | Delivery |
| --- | --- | --- |
| Claude Code | [claude-hooks.json](../examples/claude-hooks.json) → `.claude/settings.local.json` | [asyncRewake](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background) uses exit code 2 intentionally to wake the session. |
| Codex | [codex-hooks.json](../examples/codex-hooks.json) → `.codex/hooks.json` | Review and trust the hook in `/hooks`. [Background hooks](https://developers.openai.com/codex/hooks/#how-background-hooks-run) deliver context at the next opportunity in an active turn or the next user turn. An idle session stays idle. |

Start a fresh session. Use `notify=true` on each submit or follow-up you want to watch. A receipt with `notify=true` confirms the request only. An enabled hook checks job ownership and sends the state and identifiers to the originating client. It omits prompts, raw steps and answers. Fetch the result with the same `agent` and `job_id`.

```text
$agy-test Run empty-cart with project_instructions=true, notify=true and report=true.
Continue other work. When reminded, get the result of that same job.
```

For an optional desktop alert, append ` --desktop` to the hook command after `claude` or `codex`. The alert shows a short job ID and state only. Delivery depends on the OS notification settings and the availability of macOS `osascript` or Linux `/usr/bin/notify-send`.

If a hook is unavailable, use `agy_result(until_done=true)` with the same agent and job ID. Avoid submitting a second job.

## Troubleshooting

Use the stable `error` code in scripts. Some errors include a `hint` with the next step. Check `agy_result` for the final answer even if a reminder never arrives.

| Symptom | What to check |
| --- | --- |
| Installation failed | Check the reported file or interpreter. The installer tries to restore files it replaced and preserves later edits. Package changes inside a pre-existing virtual environment can remain. Review any conflicts before rerunning. |
| `agy_unavailable` or `agy_start_failed` | Check `agy --help`, the CLI login and the executable path seen by the MCP client. |
| `job_not_found` | Use the original client session, connection, agent and full job ID. Run `agy_list` there. A new connection can have an empty history. |
| `parent_already_used` | Find the existing follow-up by `parent_id` in `agy_list`. Continue from the latest completed job. |
| `step_failed` | Review `agy_progress` for a command or browser error. The browser helper cannot link separate attempts. A browser error blocks a passing verdict for that job, even if a later run succeeds. Check for side effects before starting a separate test. |
| `deadline_exceeded` or `worker_lost` | Check for side effects before attempting the task again. Increasing the polling wait cannot extend a job deadline. |
| Missing reminder | Check hook trust, `notify=true` and the original client session. A closed session or a database lock lasting over 30 seconds can prevent delivery. Fetch the same job without resubmitting. |

## Terminal

The standalone runner uses Python's standard library and Antigravity. Run from the project root. Standalone calls share a local session, so choose distinct agent names.

```sh
printf '%s\n' 'Compare 12 with 11. Return PASS or FAIL.' |
  python3 tools/agy-test.py --agent example submit --report --timeout 120

# Set JOB_ID to the full job_id from the receipt.
python3 tools/agy-test.py --agent example progress "$JOB_ID" --after 0 --wait 20
python3 tools/agy-test.py --agent example result "$JOB_ID" --until-done

# Set CONVERSATION_ID from the completed result.
printf '%s\n' 'Now compare 12 with 12.' |
  python3 tools/agy-test.py --agent example follow-up "$JOB_ID" "$CONVERSATION_ID" --report
```

Use `--report` with `submit` or `follow-up` for a verdict. To list or stop a job, use the same agent name and the full ID of the intended job.

```sh
python3 tools/agy-test.py --agent example list --active-only
python3 tools/agy-test.py --agent example list --limit 10
# Only if you want to stop this job
python3 tools/agy-test.py --agent example cancel "$JOB_ID"
```

To include the local workflow file, append `--project-instructions` to `submit` or `follow-up`. Use `--no-project-instructions` to opt out.

```sh
printf '%s\n' 'Run empty-cart and report the verdict.' |
  python3 tools/agy-test.py --agent cart submit --project-instructions
```

For `result`, exit code `0` means the job returned an answer, `1` means failed, blocked, timed out or cancelled, `2` indicates a local error and `3` means the job is still active. Read the verdict and answer to determine whether the test passed.

## Browser tests

With Node.js 24 or later, install Playwright and Chromium for the optional [browser helper](../tools/agy-browser.cjs).

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
```

`withBrowser` opens a fresh Chromium instance at 2880 × 1800 by default. This example chooses a smaller viewport, checks button visibility and availability and masks a sensitive element. Run it from the repository root.

```js
const { withBrowser, buttonState, capturePng } = require('./tools/agy-browser.cjs')

withBrowser(async page => {
  await page.setContent('<button>Save</button><span>Private</span>')
  const save = await buttonState(page.getByRole('button', { name: 'Save' }))
  if (!save.visible || !save.enabled) throw new Error('Save unavailable')
  await capturePng(page, `example-${Date.now()}.png`, [page.locator('span')])
}, { viewport: { width: 1440, height: 900 } })
```

Use locators or `page.evaluate` for DOM access. `capturePng` checks the PNG dimensions and refuses to overwrite existing files. Pass locators explicitly for anything you want masked.

## Offline checks

From the full repository, run the Python suite in the active virtual environment. It uses a fake Antigravity executable in temporary workspaces. The MCP dependency enables the stdio tests. Set `AGY_LONG_TEST=1` for concurrent waits longer than a minute.

```sh
python -B -m unittest discover -s tools -p 'test_agy*.py' -v
```

With the browser dependencies installed, run the Chromium tests against local HTML.

```sh
node --test tools/test_agy_browser.cjs
```
