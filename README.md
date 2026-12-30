<picture>
  <source media="(max-width: 740px)" srcset="docs/agy-test-mobile.svg">
  <img width="100%" src="docs/agy-test.svg" alt="agy-test runs two Antigravity CLI tests in parallel. Claude Code gets PASS for the cart total. Codex gets FAIL because the empty cart still has one item.">
</picture>

**Run tests in parallel from Claude Code or Codex.** With the **agy-test** MCP server, each agent can watch its own Antigravity CLI jobs, get a verdict and resume the right conversation. Other stdio MCP clients work too.

[Quick start](#quick-start) · [Existing projects](#existing-projects) · [MCP tools](#track-parallel-jobs) · [Notifications](#completion-notifications) · [Project rules](#project-rules) · [Terminal](#terminal) · [Playwright](#optional-browser-tests) · [Usage guide](docs/usage.md)

> [!WARNING]
> `--dangerously-skip-permissions` is always on. Antigravity can run commands and edit shared files without approval. Use only trusted projects and prompts.

## Features

- ⚡ Run multiple tests in parallel.
- 🔒 Keep each agent’s jobs and conversations separate.
- 📡 Track live steps, last activity and idle time.
- 🔔 Get [optional completion notifications](#completion-notifications).
- ⏳ Wait for a final result with one call.
- 🛑 Cancel a specific job without stopping other tests.
- 📋 List active jobs and browse past results.
- 🔄 Resume the right conversation with a follow-up.
- 📊 Get structured `PASS`, `FAIL` or `BLOCKED` verdicts.
- 🌐 [Test in Chromium](#optional-browser-tests) and capture masked PNG screenshots.
- ⚙️ Define [custom workflows](#project-rules) for each project.
- 🤖 Use Claude Code, Codex or any stdio MCP client.
- 🔑 Reuse your Antigravity login without an API key.
- 📦 [Install or update](#quick-start) with one command.

## Quick start

You need Python 3.13 on a POSIX system and a signed-in `agy` CLI. The server uses your existing login.

```sh
git clone https://github.com/mytsx/agy-test.git
cd agy-test
```

**Install in your project** from the reviewed clone. Replace the path with your project root. Choose `claude`, `codex` or `both`.

```sh
python3.13 tools/agy-install.py /path/to/project --client both
```

<details>
<summary>Try it in the clone first</summary>

```sh
python3.13 tools/agy-install.py . --client both
. .agy-test/venv/bin/activate
```

Keep the environment active when launching your client in this clone. The bundled configs use `python3` from your shell. External projects use their own installed interpreter directly.

</details>

Start a new client in your project root. Review the project and server before trusting them. Check that `agy` is connected in `/mcp`.

### Claude Code

Run the skill with `/agy-test`. The expected verdict is **PASS**.

```text
/agy-test Check that 12 equals 12. Show live steps, wait for the result and report the verdict.
```

### Codex

Use `$agy-test` in a trusted project. This should also **PASS**.

```text
$agy-test Check that 6 + 6 equals 12. Show live steps, wait for the result and report the verdict.
```

Try both prompts at the same time. Each agent should report a different job ID and conversation ID.

> [!TIP]
> **Try a deliberate failure.** Ask one agent to continue its conversation and check whether 12 equals 11. Expect a new job ID, the same conversation ID and `status=completed` with `verdict=FAIL`. The other test stays unchanged.

### Other MCP clients

Add a stdio server named `agy` with the project root as its working directory. Use the absolute path to `.agy-test/venv/bin/python3` as the command and `["-I", "-B", "tools/agy-mcp.py"]` as the arguments. See the [JSON template](.mcp.json) and [manual setup](docs/usage.md#manual-setup). All MCP tools work without a skill.

## Existing projects

You can also give your coding assistant this prompt.

```text
Review https://github.com/mytsx/agy-test and install its MCP server and skill
in this project for my client. Preserve existing settings, use my signed-in
agy CLI and verify the connection with a passing test.
```

**To update**, pull the latest changes in your agy-test clone, review them and rerun the same install command. The [installer](tools/agy-install.py) preserves other MCP entries and stops on conflicting local edits. It leaves global settings and hooks alone. See [installation details](docs/usage.md#existing-projects).

The runner looks for `AGY_BIN`, then `agy` on PATH, then `~/.local/bin/agy`. Your CLI must support stream JSON and `--conversation`.

## Track parallel jobs

Use a distinct, stable `agent` name per agent. Keep the session, agent and working directory consistent throughout a conversation.

Claude Code supplies its session ID. Other clients get a separate namespace per stdio connection, further scoped by the request's `threadId` or `sessionId` metadata when present. Keep that connection open for follow-ups. If a client shares one server across chats without sending either identifier, start a separate server per chat. These checks prevent accidental mix-ups between cooperating clients on the same machine.

| MCP tool | What to do |
| --- | --- |
| `agy_submit` | Send `agent` and `prompt` once. Set `report=true` for a verdict. Save `job_id`. The `conversation_id` may arrive later. |
| `agy_status` | Pass `agent` and `job_id` to check the last step, UTC timestamp, idle time and remaining time. |
| `agy_progress` | Pass `agent`, `job_id`, `after=0` and `wait=20`. Keep a separate `next_cursor` per job and use it as the next `after`. Drain pages of up to 25 events while `has_more` is true. |
| `agy_result` | Pass `agent`, `job_id` and `until_done=true` to wait for a terminal state. Omit `wait` in this mode. |
| `agy_follow_up` | Send `agent`, the last completed job's `job_id` and `conversation_id`, and a new `prompt`. Each parent accepts one follow-up. Track the new job ID from cursor zero. |
| `agy_list` | List this agent’s jobs newest first. Use `active_only=true` to find tests still running. |
| `agy_cancel` | Pass `agent` and the full `job_id` to stop a test. Check for `cancelled`. Previous actions cannot be undone. |

Set `report=true` on each submit or follow-up for a **PASS**, **FAIL** or **BLOCKED** verdict. A null verdict means no clear verdict is available. See [how to interpret results](docs/usage.md#verdicts-and-cancellation).

Jobs default to a 300-second timeout. Set `timeout` from 1 to 3600 seconds when submitting or continuing. A bounded MCP `wait` of 0 to 60 seconds only controls polling. If a client stops waiting, query the same job again. Check for side effects before retrying any failed write.

### Follow a job without losing its place

- **Watch live.** Keep one cursor per job. An empty page while the job is running means no new events arrived during that wait.
- **Wait for the answer.** Set `until_done=true` when you only need the final response. Other agents can keep working during the wait.
- **Continue the conversation.** Use the latest completed job's IDs in the same session and directory. Check that the new job's `parent_id` matches the previous `job_id` and that its `conversation_id` stayed the same.

Parallel jobs can still share files and services. Use separate test accounts, fixtures and output paths when those resources could collide.

## Completion notifications

With the [optional hook](docs/usage.md#completion-notifications) configured, you can move on to another task while a test runs.

```text
/agy-test Check that the cart is empty. Run in the background with notify=true and report the verdict when ready.
```

Claude Code can wake an open, idle session. Codex receives the reminder in an active turn or at the next interaction. Use `until_done=true` to wait in either client without a hook.

## Project rules

Create `agy-test.local.md` in your project root. Give each workflow a name and a clear pass condition. Enabling it sends the entire file to Antigravity, so keep secrets out.

```md
## empty-cart
Open http://localhost:3000/cart as a guest.
Check that the cart is empty.
Checkout should be hidden or disabled.
```

Adapt the [sample workflow](examples/project-instructions.md) to your app. Run `/agy-test Run empty-cart with project_instructions=true` in Claude Code or use the `$agy-test` prefix in Codex.

Follow-ups inherit this setting. Set `project_instructions=false` or pass `--no-project-instructions` to stop prepending the file. Earlier messages remain in the conversation.

## Terminal

The standalone Python runner only needs the standard library and Antigravity. Run it from the project root. Standalone terminal calls share a local session, so use unique agent names.

```sh
printf '%s\n' 'Compare expected 12 with actual 11. Return PASS or FAIL.' |
  python3 tools/agy-test.py --agent example submit --report --timeout 120

# Set JOB_ID to the full job_id from the receipt.
python3 tools/agy-test.py --agent example progress "$JOB_ID" --after 0 --wait 20
python3 tools/agy-test.py --agent example result "$JOB_ID" --until-done

# Set CONVERSATION_ID from the completed result.
printf '%s\n' 'Now compare expected 12 with actual 12.' |
  python3 tools/agy-test.py --agent example follow-up "$JOB_ID" "$CONVERSATION_ID" --report
```

To run a named workflow with your project rules, pass `--project-instructions`.

```sh
printf '%s\n' 'Run empty-cart and report the verdict.' |
  python3 tools/agy-test.py --agent cart submit --project-instructions
```

See [terminal exit codes](docs/usage.md#terminal) when calling the runner from a script.

## Optional browser tests

With Node.js 24 or later, install Playwright and Chromium for the optional [browser helper](tools/agy-browser.cjs).

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
```

`withBrowser` opens a fresh Chromium instance at 2880 × 1800 by default. This example chooses a smaller viewport, checks whether a button is visible and enabled, and masks a sensitive element. Run it from the repository root.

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

## Local instructions and data

- **Project rules** live in `agy-test.local.md`. Git ignores this file. Keep credentials and personal data out of prompts and rules.
- **Progress** contains selected event labels and timestamps. It omits raw tool arguments and output.
- **Final responses** are stored verbatim in `.agy-test/jobs.sqlite3` and may contain sensitive data. Git ignores the job directory. Antigravity may also keep its own conversation history.

## Offline checks

From the full repository, run the Python suite in the active virtual environment. It uses a fake Antigravity executable in temporary workspaces. The MCP dependency enables the stdio tests. Set `AGY_LONG_TEST=1` for concurrent waits longer than a minute.

```sh
python -B -m unittest discover -s tools -p 'test_agy*.py' -v
```

With the browser dependencies installed, run the Chromium tests against local HTML.

```sh
node --test tools/test_agy_browser.cjs
```

## Help

[Open an issue](https://github.com/mytsx/agy-test/issues) with your client, OS, Python and `agy` versions, a minimal example and the sanitized error code. Keep private prompts, transcripts, job databases and credentials out of issues.
