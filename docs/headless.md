# Every coding agent, headless

Three commands cover everything a script or another agent needs from a CLI
without its screen:

| You want | Command |
| --- | --- |
| **a prompt** answered by an agent | `ak run <kind> [@profile] -- "<prompt>"` |
| that prompt with **the CLI's own options** | `ak run <kind> [@profile] --with <options> -- "<prompt>"` |
| **any other command** of the CLI (its MCP servers, plugins, models, a review) as that account | `ak profiles run <cli> @profile -- <command>` |

`ak run` gives every CLI the same words for the things they all have, one
JSON result and the same exit codes ([`ak run`](run.md)). `--with` and
`ak profiles run` reach the rest. `ak profiles run` adds no permission flag
and no JSON of its own: it is the CLI, with that account's home.

## What `ak run` gives each kind

| Kind | `--output-format json` | `session_id` and `--resume` | `--image` | `--model`, `--class` | tokens |
| --- | --- | --- | --- | --- | --- |
| `claude` | yes | yes | name the file in the prompt | yes | yes |
| `codex` | yes | yes | yes | yes | yes |
| `cursor` | yes | yes | name the file in the prompt | yes | no |
| `opencode` | yes | yes | `--with --file` | `--with -m provider/model` | no |
| `pi` | yes | yes | `--with @file.png` | `--with --model` | no |
| `cline` | yes | no | no | `--with`, its own option | no |
| `grok` | yes | yes | name the file in the prompt | yes | yes |
| `antigravity` | yes | yes | name the file in the prompt | yes | no |
| `qwen` | yes | yes | name the file in the prompt | yes | yes |

Provider kinds (`claude-glm`, `codex-azure`, `pi-local` …) behave like their
CLI. Run live with 1.8.0: Claude, Codex, Grok and Pi, resume included. The
others are checked against their `--help` and the kit's fakes.

## An answer a program can read

`result_text` is prose unless you ask for a shape. Claude, Codex, Grok and
Antigravity can be held to a JSON Schema; `result_text` is then that JSON:

```bash
ak run codex --output-format json --with --output-schema answer.schema.json -- "Is lib/state.py safe under two writers?"
ak run claude --output-format json --with --json-schema "$(cat answer.schema.json)" -- "Is lib/state.py safe under two writers?"
ak run grok --output-format json --with --json-schema "$(cat answer.schema.json)" -- "Is lib/state.py safe under two writers?"
```

```json
{"type": "object", "additionalProperties": false, "required": ["status", "summary", "files"],
 "properties": {"status": {"enum": ["done", "partial", "blocked"]}, "summary": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}}}}
```

Codex wants every property in `required` and `additionalProperties: false`.
For the other CLIs, ask for "one line of JSON with the keys …" in the prompt,
and parse it with care.

## Per CLI

The options below are the ones worth knowing headless, as each CLI's
`--help` listed them in December 2026 (Cline and Qwen Code: from the kit's
own data only). They belong to the vendors and change:
`ak profiles run <cli> @default -- <cli> --help` is the authority.
Each CLI's "own commands" go through `ak profiles run`.

### Claude Code

```bash
ak run claude --with --effort high --max-budget-usd 2 -- "Find the race in lib/state.py"
ak run claude --with --tools "Read,Grep,Glob" -- "Explain how a lease is released"
ak run claude --with --append-system-prompt "Answer in Spanish" --add-dir ../api -- "Compare both error formats"
ak profiles run claude @work -- claude mcp list
ak profiles run claude @work -- claude agents --json
```

- Also: `--fallback-model`, `--mcp-config FILE` with `--strict-mcp-config`,
  `--agent NAME`, `--fork-session` (with `ak run --resume`: branch the
  session), `--no-session-persistence` (leaves nothing to resume),
  `--setting-sources`, `--restricted`.
- Its own commands: `mcp`, `plugin`, `agents`, `logs`, `stop`, `doctor`.

### Codex

```bash
ak run codex --with --effort high -- "Fix the failing test"
ak run codex --ask --with --sandbox read-only -- "Review the last commit. Change nothing."
ak run codex --with --skip-git-repo-check --ephemeral -- "Summarise notes.txt"
ak profiles run codex @work -- codex exec review --base main
ak profiles run codex @work -- codex mcp list
```

- Outside a git repository Codex stops unless it gets `--skip-git-repo-check`,
  also with `--resume`.
- Also: `--web-search live`, `--output-schema FILE`, `--add-dir DIR` (one more
  writable directory, so refused under `--ask`),
  `-o FILE` (the last message to a file), `--no-subagents`.
- Its own commands: `exec review` (`--uncommitted`, `--base`, `--commit`),
  `exec fork`, `mcp`, `plugin`, `doctor`, `features`. `exec review` runs in
  the current directory.
- Images and audio: [`ak image` and `ak audio`](media.md).

### Cursor

```bash
ak run cursor --with --mode plan -- "Plan the move to the new API"
ak run cursor --with --mode ask -- "Where is the retry logic?"
ak profiles run cursor @work -- agent models
```

- Also: `--add-dir`, `--sandbox enabled`, `--approve-mcps`.
- Its own commands: `mcp`, `plugin`, `models`, `status`, `create-chat`.

### OpenCode

```bash
ak run opencode --with --agent plan --title "api review" -- "Review the API layer"
ak run opencode --with -m provider/model --variant high -- "Find the race in lib/state.py"
ak profiles run opencode @work -- opencode models
```

- `--file` takes several values: put another option after it
  (`--with --file shot.png --title shot`), or it swallows the prompt.
- Its own commands: `models`, `session list`, `stats`, `export`, `mcp`,
  `providers`, `serve`.

### Pi

```bash
ak run pi --with --thinking high -- "Find the race in lib/state.py"
ak run pi --with --tools read,grep,find,ls -- "Explain how a lease is released"
ak profiles run pi @work -- pi --list-models
```

- Also: `--model provider/id`, `--append-system-prompt`, `--no-session`,
  `--skill PATH`, `--no-context-files`.
- Its own commands: `list`, `install`, `auth`.

### Cline

```bash
ak run cline --timeout 600 -- "Fix the failing test"
ak profiles run cline @work -- cline history --json
```

### Grok

```bash
ak run grok --with --max-turns 20 --effort high -- "Find the race in lib/state.py"
ak run grok --with --disable-web-search --no-subagents -- "Explain lib/lease.py"
ak profiles run grok @work -- grok sessions list
```

- Also: `--json-schema`, `--rules TEXT`, `--tools`, `--deny RULE`,
  `--fork-session` (with `ak run --resume`), `--add-dir`.
- Its own commands: `models`, `sessions`, `export`, `usage`, `mcp`, `plugin`.

### Antigravity

```bash
ak run antigravity --with --effort high -- "Find the race in lib/state.py"
ak profiles run antigravity @default -- agy models
```

- Also: `--json-schema`, `--mode plan`, `--add-dir`, `--sandbox`.
- Its own commands: `models`, `agents`, `mcp`, `plugin`, `conversations`,
  `usage`.

### Qwen Code

```bash
ak run qwen --output-format json -- "Fix the failing test"
ak profiles run qwen @work -- qwen --help
```

## Rules that hold for all of them

- **Read-only work** (a review, a question): add `--ask`, and the CLI's own
  read-only mode when it has one (Codex `--sandbox read-only`, Cursor
  `--mode ask`, Pi `--tools read,grep,find,ls`). Without `--ask` the run is
  autonomous ([Permissions](permissions.md)).
- **Nobody can answer a question.** A headless agent that needs one stops or
  is refused; say in the prompt what to do instead ("if unsure, answer
  blocked and why").
- **Give it a limit:** `--timeout`, and the CLI's own turn or budget limit.
- **Slash commands** belong to the interactive screen. Claude Code and
  Antigravity run a skill when the prompt starts with it
  (`ak run claude -- "/review-api"`); in the others, write what you want done.
- **`--with` is not a way around `ak`:** the model, the output format, the
  session, `--cwd`, the time limit and, under the opt-out, anything that
  loosens permissions are refused there (exit 2).
- **A key never goes on the command line** (`--api-key`): it belongs in
  `~/.config/agentkit/env`.
