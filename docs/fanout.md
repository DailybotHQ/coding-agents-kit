# `ak fanout` — N tasks, N lanes, one result

```
ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF]
              [--max-parallel N] [--failover N] [--timeout SECONDS] [--owner ADDR]
              [--worktrees DIR] [--ask] [--trust-cwd] [--json]
ak fanout ls
```

`ak fanout run` takes a list of tasks and runs each one as its own agent, in
its own git worktree on its own new branch, on an account `ak` chooses, in
parallel. It prints one result with a line (or a JSON entry) per task. It is
the command form of the loop in [Orchestration](orchestration.md): pick an
account, lease it, give every writer a worktree, run, read the results.

What it does **not** do: it never merges, pushes, rebases or deletes a branch
that holds commits. A lane's result is the agent's claim. Running your gate
in each worktree and merging what passes is still yours.

## The task list

```json
{"tasks": [
  {"id": "auth", "prompt": "Fix the failing test in tests/test_auth.py", "kind": "codex"},
  {"id": "docs", "prompt": "Update docs/api.md for the new endpoint"}
]}
```

- 1 to 16 tasks. `id`: 1–32 lowercase letters, digits and `-`, unique — it
  names the lane's branch and worktree.
- `prompt` follows [`ak run`](run.md)'s rules (not empty, not starting with
  `-`).
- `kind` is optional per task; `--kind` is the kind of every task that names
  none.
- Any other key, and anything else wrong with the list, is a usage error
  (exit 2) **before anything is created**: no record, no worktree, no branch.

`--tasks -` reads the list from stdin.

## What a lane is

Run it inside a git repository. For each task, `ak fanout`:

1. creates a worktree on a new branch `ak/<run-id>/<task-id>`, from `--base`
   (default `HEAD`). One path, one writer: lanes never share a directory, and
   nothing is written into the repository you started from. Worktrees go
   under the kit's state directory (`fanout/<run-id>/wt/<task-id>`), or under
   `--worktrees DIR/<run-id>/<task-id>`;
2. runs `ak run <kind> --pick --owner <owner>` in that worktree — so the
   account is [`ak pick`](usage.md#choosing-an-account)'s choice, it is
   leased to the run while the lane works, and `--failover` and `--fallback`
   mean what they mean for [`ak run`](run.md#letting-ak-choose-the-account---pick);
3. reads what the agent left: the commit the worktree is on, how many commits
   it is ahead of the base, whether it holds uncommitted changes.

**Accounts.** Lanes start one after the other, each once the previous lane's
lease shows, so `ak pick`'s ranking (`headroom / (1 + leases)`) spreads them
over the accounts you have. An exclusive account (Codex: one writer per
`auth.json`) carries one lane at a time: a lane that finds every account busy
waits, tries again each time another lane ends, and gives up when none is
running. The owner of every lease is `fanout:<run-id>` unless you pass
`--owner`.

**Autonomy.** Like every launch, each lane adds the CLI's autonomy flag by
default; `--ask` (or `AGENTKIT_PERMISSIONS=ask`) opts every lane out, and the
opt-out always wins. A new worktree is a folder the CLI has not seen: pass
`--trust-cwd` to pre-trust it in the account's own config, as for `ak run`.

| Option | Meaning |
| --- | --- |
| `--max-parallel N` | lanes running at once (default: all of them, at most 16) |
| `--failover N` | further attempts a lane may make on another account, 0–3 (default 1) |
| `--fallback KIND,KIND` | further kinds a lane may fall back to, in priority order |
| `--timeout SECONDS` | per attempt |
| `--base REF` | the commit every lane starts from |

## The result

Without `--json`, one summary line and one line per lane:

```text
run 20261201-101500-3fa2  base 0fb2c7f1eef8  2 ok, 0 failed, 0 not started
  auth             exit 0  codex @work  +1 commit  /…/fanout/20261201-101500-3fa2/wt/auth
  docs             exit 0  claude @team  +0 commits, uncommitted changes  /…/wt/docs
```

`--json` prints exactly one JSON object, schema `fanout-v1`
([`schema/fanout-v1.json`](schema/fanout-v1.json)) — a versioned, additive
surface of its own; interface 1 is unchanged.

| Key | Meaning |
| --- | --- |
| `run_id`, `repo`, `base`, `owner` | the run, the repository's top level, the base commit, the lease owner |
| `exit` | the command's exit code |
| `summary` | `ok`, `failed`, `not_started` — lane counts |
| `lanes[]` | one entry per task, in the order given |
| `id`, `kind`, `profile` | the task, the kind and account of its last attempt (`profile` is `null` when no attempt was made) |
| `worktree`, `branch` | where the lane worked |
| `exit`, `duration_s`, `result_text`, `truncated`, `tokens` | as in the [`ak run` envelope](run.md#--output-format-json), for the last attempt |
| `attempts` | every attempt of the lane, as in the `ak run` envelope |
| `head`, `commits_ahead`, `dirty` | what the agent left: the commit, commits not on the base, uncommitted or untracked files |
| `log` | the file holding the lane's CLI transcript (mode 0600) |
| `error` | present when the lane never started: the one-line reason |

No key value and no account identity is ever in it; profiles are names.

| Exit | Meaning |
| --- | --- |
| 0 | every lane exited 0 |
| 1 | at least one lane failed |
| 2 | usage error (bad option, bad task list, `--base` is not a commit) |
| 3 | nothing could start: not a git repository, no `git`, or no lane found an account |
| ≥ 64 | kit internal error |

## The run record

Each run keeps a record in the kit's state directory
(`fanout/<run-id>/run.json`, mode 0600): the repository, the base commit and
each lane's worktree and branch, written before the worktree is created and
marked `created` once git made it. `ak fanout ls` lists the runs on record:

```text
20261201-101500-3fa2  finished  2 lanes, 2 worktrees  /repo/api
```

The worktrees and branches stay until you remove them: they are your lanes'
work.
