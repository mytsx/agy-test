![agy-test — Parallel tests with Antigravity CLI. Each agent continues its own conversation under a new job ID.](docs/agy-test.svg)

**agy-test** runs parallel tests through Antigravity CLI from **Claude Code**, **Codex** or any stdio MCP client. Each agent can follow live steps, wait for results and resume its own conversation.

[Quick start](#quick-start) · [Existing projects](docs/usage.md#existing-projects) · [Project rules](#project-rules) · [Usage guide](docs/usage.md)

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

Launch `claude` or `codex` in this shell. Review the MCP server configuration and check for `agy` in `/mcp`. Try either prompt or run both in separate sessions.

| Test prompt | Expected |
| --- | --- |
| Claude Code · `/agy-test Check that 12 equals 12. Show live steps and wait.` | **PASS** |
| Codex · `$agy-test Check that 12 equals 11. Show live steps and wait.` | **FAIL** |

Both jobs can be `completed` even when one test fails. A follow-up gets a new job ID and keeps the same conversation ID.

## Project rules

Create `agy-test.local.md` in your project root. Give each workflow a name and a clear pass condition.

```md
## empty-cart
Open http://localhost:3000/cart as a guest.
Check that the cart is empty.
Checkout should be hidden or disabled.
```

Use `/agy-test Run empty-cart with project_instructions=true` in Claude Code or start with `$agy-test` in Codex. Git ignores the file. Enabling it sends the entire file to Antigravity, so keep secrets out.

[Starter workflow](examples/project-instructions.md) · [MCP tools](docs/usage.md#mcp-tools) · [Terminal](docs/usage.md#terminal) · [Playwright](docs/usage.md#browser-tests)
