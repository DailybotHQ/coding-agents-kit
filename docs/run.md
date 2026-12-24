# `ak run` — one prompt, headless

```
ak run <kind> [@profile] [--cwd DIR] [--timeout SECONDS] [--output-format text|json] [--ask | --auto] [--trust-cwd] -- "<prompt>"
ak run <kind> [@profile] [--resume ID] [--image FILE]... [--prompt-file FILE] [the same options] [--with <the CLI's own options>] -- "<prompt>"
ak run <kind> --pick [--failover N] [--fallback KIND,KIND] [--owner ADDR] [--exclude @profile]... [--only @a,@b] [the same options] -- "<prompt>"
```

Runs one prompt non-interactively in `--cwd` (default: the current
directory) and exits. It is the headless half of interface 1: scripts, CI
and orchestrators (the DeepWorkPlan `agentkit` addon delegates through it)
can start any agent the same way and read one result. Running several
delegates over several accounts (worktrees, `ak pick`, failover on these
exit codes) is [Orchestration](orchestration.md).

- Words after `--` are joined with spaces into one prompt; `-- -` reads the
  prompt from stdin.
- `--prompt-file FILE` reads the prompt from a file instead (then without
  `--`).
- `ak <kind> [@profile] --headless …` is the same command, for those who
  think of the kind first: `ak claude @work --headless -- "<prompt>"`.
- `@profile` (or `AGENTKIT_PROFILE`) must already exist: `ak run` never asks
  questions and never creates a profile.
- Like every launch, a run adds the CLI's autonomy flag by default.
  `--ask` (or `AGENTKIT_PERMISSIONS=ask`) opts out for this run: the CLI runs
  in its own default posture, which for most headless CLIs means tools that
  need approval are refused rather than run. The opt-out wins over `--auto`;
  `--ask` with `--auto` on one command is a usage error.
- `--timeout SECONDS` kills the whole process tree when it expires (`0` =
  none). Cline also receives it as its own `-t`.
- `--trust-cwd` (or `AGENTKIT_TRUST_CWD=1`) marks `--cwd` as trusted in the
  profile's own config first, so a new account does not stop at its CLI's
  folder-trust screen ([Permissions → Trusting the launch folder](permissions.md#trusting-the-launch-folder---trust-cwd)).
  Opt-in only.

## The CLI's own options: `--with`

Everything between `--with` and the `--` before the prompt goes to the CLI
unchanged, after `ak`'s own options:

```bash
ak run claude @work --timeout 900 --with --effort high --max-budget-usd 2 -- "find the race in lib/state.py"
ak run codex --with --output-schema out.schema.json -- "list the public functions"
```

`ak` refuses there (exit 2) what it owns: the model (`--model`, `--class`),
the output format, `--cwd`, `--timeout`, sessions, and any permission option
the opt-out forbids. The first word must be an option: for another command of
the CLI use [`ak profiles run`](headless.md). The word `--` itself cannot be one of the CLI's options.

`--image FILE` (repeatable) attaches an image, for a CLI that takes one
headless: today Codex. For the others, name the file in the prompt. To
**generate** images or audio use [`ak image` and `ak audio`](media.md).

## Another turn: `--resume`

The JSON envelope carries `session_id`. `--resume ID` sends the next prompt
to that session:

```bash
ak run codex --cwd ~/src/api --output-format json -- "review the last commit"      # ... "session_id": "01a2…"
ak run codex --cwd ~/src/api --output-format json --resume 01a2… -- "now fix the first finding"
```

Every kind but Cline has it, where it is a usage error. A session belongs to one kind and one
account, so it does not combine with `--pick`; use the same `--cwd` too.
[Agents asking agents for work](agents.md) puts these pieces together, and
[Every coding agent, headless](headless.md) lists each CLI's options.

**Windows:** a program that calls `ak run` must start the python core
directly — `py -3 <install>\lib\ak.py run …` — not `ak.cmd`. A batch file
lets `cmd.exe` re-parse its arguments, so a prompt containing `"` and `&`
could run commands. (`ak.cmd` is for typing at a prompt.) The kit itself
starts npm-installed CLIs as `node <script>` and refuses cmd metacharacters
for any other batch target.

## Letting `ak` choose the account: `--pick`

`ak run <kind> --pick` runs on the account [`ak pick <kind>`](usage.md#choosing-an-account)
would name: the same policy, the same cache, the same answer. It replaces
`@profile` (both together is a usage error), and an inherited
`AGENTKIT_PROFILE` does not pin it. When no account of the kind has room the
run does not start: exit 3, and the error names the soonest reset.

| Option | Meaning |
| --- | --- |
| `--failover N` | up to N further attempts on another account (0–3, default 0) |
| `--fallback KIND,KIND` | further kinds, in priority order, tried when the kinds before them have no account left |
| `--owner ADDR` | hold an [`ak lease`](usage.md) on the account while an attempt runs, released when it ends — on success, failure, timeout and cancellation alike |
| `--exclude @profile` | leave an account out of the choice, for every kind (repeatable) — one already found spent, or busy |
| `--model NAME`, `--class C` | the model of every attempt, through the [model policy](models.md) — also without `--pick`; headless only for a CLI whose model flag `providers.toml` declares |
| `--only @a,@b` | choose only among these profiles, also when failing over ([the declared pool](usage.md#the-declared-pool---only-agentkit_pool)); default `AGENTKIT_POOL` |

All five need `--pick`.

### When a run moves to another account

Only with `--failover`, and only on one of two triggers:

1. **The attempt never started** — exit 3: the CLI is missing, the account is
   not logged in, its key or profile is missing, or the account is leased to
   someone else.
2. **The attempt ended with exit 1 or 4 and the account is spent** — a fresh
   reading of that account's usage (not the cache) shows a governing window
   with no room left, or the vendor answers "rate limited".

Nothing else moves a run: not a plain failure on an account that still has
room, not a plain timeout, not exit 2, not a cancellation. The decision rests
on the vendor's number; the agent's words are never matched. An account with
no readable quota is never judged spent.

**The workspace rule.** An attempt that started may have written files, and a
second attempt must not run on top of them. After a started attempt, the run
moves on only when `--cwd` is inside a git work tree whose `HEAD` and status
(tracked changes and untracked files; ignored files are not seen) are exactly
what they were before the attempt. Outside git, or without a `git`
executable, only trigger 1 moves a run. `ak run` never resets, stashes or
cleans anything: when the work tree changed, the run stops there and says
`cwd changed`. For retries that start from a clean copy each time, use a
worktree per task ([Orchestration](orchestration.md)).

**Inside a lane, `ak capacity --self` works.** Each attempt runs with the
account marker `ak` sets on every launch (`AGENTKIT_ACTIVE_ACCOUNT`), so an
agent started by `ak run --pick` — or by an `ak fanout` lane — can check its
own room at task boundaries, and after a failover it reads the account it was
moved to.

The failed account is left out of the next choice; `--ask` and
`AGENTKIT_PERMISSIONS=ask` apply to every attempt; each move is one line on
stderr (`ak: claude @work: account spent; trying another account`).

## Mapping (frozen, per CLI)

| Kind | Command |
| --- | --- |
| claude | `claude -p "<prompt>" [--output-format json]` |
| codex | `codex exec [--json] -C <cwd> "<prompt>"` |
| cursor | `agent -p "<prompt>" [--output-format json] --trust` |
| opencode | `opencode run [--format json] "<prompt>"` |
| pi | `pi -p "<prompt>" [--mode json]` |
| cline | `cline "<prompt>" [--json] -c <cwd> [-t <timeout>]` |
| grok | `grok -p "<prompt>" [--output-format json] --cwd <cwd>` |
| antigravity | `agy -p "<prompt>" [--output-format json]` |

`{auto}` (not shown) is the CLI's autonomy flag by default, or under the
opt-out its explicit ask flags where its headless mode has them (claude and
grok `--permission-mode default`, codex exec `--sandbox workspace-write`; see
[permissions](permissions.md)).

The CLI's process always starts in `<cwd>`. Provider kinds add their own
arguments (`codex exec -p azure …`, `opencode run -m xai/… …`) and
environment exactly as an interactive launch does; Cline variants run
`cline auth …` first (its output goes to stderr). The mapping lives in
`providers.toml` (`[clis.<cli>.run]`).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | the agent finished and reported success |
| 1 | the agent finished and reported failure (non-zero CLI exit, or an error in its JSON output) |
| 2 | usage error (bad option, missing `--` or prompt, `--cwd` not a directory, unknown kind) |
| 3 | the CLI is not installed, or not logged in for that profile, or its provider key or the profile is missing; with `--pick`, also when no account has room |
| 4 | timeout: the process tree was killed |
| 5 | cancelled: `ak run` received SIGTERM (or SIGINT) and killed the process tree |
| ≥ 64 | kit internal error |

"Not logged in" is decided from credential files only when the CLI's login
lives in files (Claude, Codex, Grok; or an API-key variable those CLIs
honour); for the others the run starts and the CLI's own error, if any, is
exit 1.

## `--output-format json`

Schema: [`schema/run-envelope-v1.json`](schema/run-envelope-v1.json). The
exit codes above are stable; a consumer may branch on 3 ("nothing started")
as distinct from 1 ("the agent failed"). The closed sets `attempts[].reason`
(`not ready`, `account spent`, `null`) and `failover` (`null`, `no account
left`, `limit reached`, `cwd changed`) only ever grow: a new value is a new
interface minor, listed in the CHANGELOG. Every identifier is a profile name
— never an e-mail, an account id or a token.

stdout is **exactly one JSON object**, also when the run never started; the
CLI's own output (its transcript, including its JSON stream) goes to stderr.

```json
{"interface": 1, "kind": "claude", "profile": "@default", "cwd": "/repo",
 "exit": 0, "duration_s": 41.207, "result_text": "Done: …", "cli_exit": 0, "truncated": false,
 "tokens": {"input": 1204, "output": 356, "cache_read": 0, "cache_write": 256, "total": null},
 "session_id": "5f0c…"}
```

| Field | Meaning |
| --- | --- |
| `interface` | `1` |
| `kind`, `profile`, `cwd` | what ran, where (`profile` is `@default` or `@name`) |
| `exit` | the exit code above (same as the process's) |
| `duration_s` | wall-clock seconds |
| `result_text` | the agent's final answer, extracted from the CLI's JSON (Claude/Cursor `result`, Grok's `text`, Codex's last `agent_message`, OpenCode's last `text` part, Pi's last assistant message, Cline's `completion_result`, Antigravity's `response` — or its `error` when `status` is not `SUCCESS`); the raw output when the shape is not recognised |
| `cli_exit` | the CLI's own exit status (`null` when it never started; negative = killed by that signal) |
| `truncated` | `result_text` was cut at 64 KiB, or the CLI's output exceeded the 8 MiB kept for extraction |
| `tokens` | present on `--output-format json` runs that started (a run that never started carries `error` instead): the run's **reported** token counts `{input, output, cache_read, cache_write, total}` extracted from the CLI's own JSON per the providers.toml `run.tokens` table (Claude's `usage`, Codex's last `turn.completed`) — a field the CLI does not report stays `null`, never imputed and never summed by ak; a CLI with no `run.tokens` table reports all-null fields. Fields mean what each CLI reports: Codex's `input` **includes** its cached input (`cache_read` is a subset of it), Claude's `input` excludes cache reads and writes, and Claude reports no `total`. Only `--output-format json` envelopes carry `tokens`. Advisory per-account sums of these observed values surface in `ak usage --json` (`advisory`); runs whose counts the CLI did not report are never counted |
| `session_id` | on `--output-format json` runs that started (since 1.8.0): the session the CLI reported, for `--resume`; `null` when it reported none |
| `error` | present only when the run never started: the one-line reason |
| `attempts` | **only with `--pick`** (additive): one entry per attempt, in order — `kind`, `profile`, `exit`, `cli_exit`, `duration_s`, and `reason`: why the run moved on from it (`not ready`, `account spent`), `null` on the last one. Empty when no account had room. The fields above describe the last attempt |
| `attempts[].lease` | **only with `--pick --owner`**: the lease the attempt held, `{owner, released}` — taken before the CLI started, released when the attempt ended, on every way out (success, failure, timeout, cancellation). `null` when it could not be taken: an exclusive account (Codex) leased to another owner is "not ready" and the run moves on. Two lanes with the same owner never share an exclusive account: the lease store refuses the second |
| `failover` | **only with `--pick`** (additive): `null`, or why the run stopped moving: `no account left`, `limit reached` (the `--failover` count is used up) or `cwd changed` (the workspace rule) |

A run without `--pick` has neither key: its envelope is exactly what it was.

The result is the agent's claim. A caller that needs proof runs its own
checks afterwards (DeepWorkPlan treats a delegate's result as `asserted`
evidence until its own gate runner observes it).

## Examples

```bash
ak run claude -- "summarise the README in one line"
ak run codex @work --cwd ~/src/api --timeout 900 --output-format json -- "fix the failing test in tests/test_auth.py"
{ echo "Review this diff:"; git diff; } | ak run pi --output-format json -- -
ak run claude --pick --failover 1 --fallback codex --output-format json -- "fix the failing test"
```
