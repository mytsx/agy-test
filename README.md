<picture>
  <source media="(max-width: 740px)" srcset="docs/agy-test-mobile.svg">
  <img width="100%" src="docs/agy-test.svg" alt="agy-test runs two Antigravity CLI tests in parallel. Claude Code gets PASS for the cart total. Codex gets FAIL because the empty cart still has one item.">
</picture>

**agy-test** is an MCP server for parallel testing with Antigravity CLI. Use **Claude Code**, **Codex** or any stdio MCP client to watch live steps, wait for results and continue each agent’s own conversation.

[Quick start](#quick-start) · [Existing projects](#existing-projects) · [MCP tools](#track-parallel-jobs) · [Project rules](#project-rules) · [Terminal](#terminal) · [Playwright](#optional-browser-tests) · [Usage guide](docs/usage.md)

> [!WARNING]
> `--dangerously-skip-permissions` is always on. Antigravity can run commands and edit shared files without approval. Use only trusted projects and prompts.

## Quick start

Use Python 3.13 on a POSIX system with `agy` installed and signed in.

```sh
git clone https://github.com/mytsx/agy-test.git
cd agy-test
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Keep the virtual environment active when you launch your client. Both bundled MCP configurations use `python3` from your shell.

### Claude Code

Launch `claude` in the repository root. Review the [project MCP config](.mcp.json), check that `agy` is connected in `/mcp` and run the skill with `/agy-test`. This check should **PASS**.

```text
/agy-test Check that 12 equals 12. Show live steps, wait for the result and report PASS or FAIL.
```

### Codex

Launch `codex` in the repository root. Review the project before trusting it. Codex loads the [project MCP config](.codex/config.toml) in trusted projects. Check `/mcp` for `agy` and invoke the skill with `$agy-test`. This check should **FAIL** on purpose.

```text
$agy-test Check that 12 equals 11. Show live steps, wait for the result and report PASS or FAIL.
```

The [Codex skill](.agents/skills/agy-test) links to the shared [skill instructions](.claude/skills/agy-test/SKILL.md). Preserve the symlink when copying, or copy the skill directory itself. See the [Codex MCP guide](https://developers.openai.com/codex/mcp/) and [skill locations](https://developers.openai.com/codex/skills/).

Try both prompts in separate sessions at the same time. Each agent should report its own job ID, conversation ID and verdict.

> [!TIP]
> A job marked `completed` means Antigravity returned an answer. Read the answer for the test verdict. Both examples can complete even though only one passes.

### Other MCP clients

Add a stdio server named `agy`. Set its working directory to the repository root. Use the absolute path to `.venv/bin/python3` as the command and `["-I", "-B", "tools/agy-mcp.py"]` as the arguments. If the client supports JSON `mcpServers`, use [.mcp.json](.mcp.json) as a template. Set a tool timeout longer than the job timeout for blocking waits, or poll with `wait`. All five tools work without a skill.

## Existing projects

Open the target project in your assistant and give it this prompt.

```text
Review https://github.com/mytsx/agy-test and install its MCP server and skill
in this project. Preserve existing settings, use my signed-in agy CLI and
verify that all five MCP tools are available.
```

To install manually, copy the [runner](tools/agy-test.py) and [server](tools/agy-mcp.py) into `tools/`. Install the [Python dependency](requirements.txt), copy the [skill](.claude/skills/agy-test/SKILL.md) into your client's skills directory and merge just the `agy` server entry. Include the local exclusions from [.gitignore](.gitignore). See [per-client setup](docs/usage.md#existing-projects) for exact paths.

The runner looks for `AGY_BIN`, then `agy` on PATH, then `~/.local/bin/agy`. Your CLI must support stream JSON and `--conversation`.

## Track parallel jobs

Use a distinct, stable `agent` name per agent. Keep the session, agent and working directory consistent throughout a conversation.

Claude Code supplies its session ID. Other clients get a separate namespace per stdio connection, further scoped by the request's `threadId` or `sessionId` metadata when present. Keep that connection open for follow-ups. If a client shares one server across chats without sending either identifier, start a separate server per chat. These checks prevent accidental mix-ups between cooperating clients on the same machine.

| MCP tool | What to do |
| --- | --- |
| `agy_submit` | Send `agent` and `prompt` once. Save `job_id`. The `conversation_id` may arrive later. |
| `agy_status` | Pass `agent` and `job_id` to check the last step, UTC timestamp, idle time and remaining time. |
| `agy_progress` | Pass `agent`, `job_id`, `after=0` and `wait=20`. Keep a separate `next_cursor` per job and use it as the next `after`. Drain pages of up to 25 events while `has_more` is true. |
| `agy_result` | Pass `agent`, `job_id` and `until_done=true` to wait for a terminal state. Omit `wait` in this mode. |
| `agy_follow_up` | Send `agent`, the last completed job's `job_id` and `conversation_id`, and a new `prompt`. Each parent accepts one follow-up. Track the new job ID from cursor zero. |

Jobs default to a 300-second timeout. Set `timeout` from 1 to 3600 seconds when submitting or continuing. A bounded MCP `wait` of 0 to 60 seconds only controls polling. If a client stops waiting, query the same job again. Check for side effects before retrying any failed write.

### Follow a job without losing its place

- **Watch live.** Keep one cursor per job. An empty page while the job is running means no new events arrived during that wait.
- **Wait for the answer.** Set `until_done=true` when you only need the final response. Other agents can keep working during the wait.
- **Continue the conversation.** Use the latest completed job's IDs in the same session and directory. Check that the new job's `parent_id` matches the previous `job_id` and that its `conversation_id` stayed the same.

Parallel jobs can still share files and services. Use separate test accounts, fixtures and output paths when those resources could collide.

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
  python3 tools/agy-test.py --agent example submit --timeout 120

# Set JOB_ID to the full job_id from the receipt.
python3 tools/agy-test.py --agent example progress "$JOB_ID" --after 0 --wait 20
python3 tools/agy-test.py --agent example result "$JOB_ID" --until-done

# Set CONVERSATION_ID from the completed result.
printf '%s\n' 'Now compare expected 12 with actual 12.' |
  python3 tools/agy-test.py --agent example follow-up "$JOB_ID" "$CONVERSATION_ID"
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
