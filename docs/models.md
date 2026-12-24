# The model policy — which model every launch gets

```
~/.config/agentkit/models.toml        (AGENTKIT_MODELS moves it)
ak <kind> [--model NAME | --class reasoning|execution] …
ak run <kind> [--model NAME | --class C] …
ak pick <kind> --class C · ak pick --kinds K,K --class C [--class-for K=C]
ak fanout run --class C   (or "class" per task)
```

Without the file nothing changes: every launch is what it was. With it, you
decide once which model each kind uses — for each kind of task — and which
models it must never use, and every way `ak` starts a CLI follows it: an
interactive `ak claude`, a headless `ak run` (each failover attempt
included), the launch line `ak pick --kinds` hands to a daemon, and every
`ak fanout` lane.

## The file

One table per kind or per CLI. A kind's own table (`[claude-glm]`) wins, key
by key, over its CLI's table (`[claude]`).

```toml
[claude]
default = "sonnet"
deny = ["haiku"]

[claude.classes]
reasoning = "opus"        # planning, design, hard debugging
execution = "sonnet"      # implementing a plan that is already decided

[claude-glm]
default = "glm-5.4"

[claude-glm.classes]
execution = "glm-5.3-flash"
```

| Key | Meaning |
| --- | --- |
| `default` | the model when the caller names neither a model nor a class |
| `classes` | a model per task class: `reasoning`, `execution` (the only two; a new one would be a new interface minor) |
| `deny` | model names or patterns (`claude-3-*`) that are never started, in any case |
| `floor` | a version such as `"4.5"`: a model whose version is lower — or that has no version in its name — is never started |

A model name is what the CLI itself accepts: `ak` passes it through the CLI's
own model flag and does not translate it.

## How a launch gets its model

1. **`deny` and `floor` decide first, and they refuse.** A forbidden model is
   a usage error (exit 2) that names the policy, and the CLI never starts.
   `ak` never swaps the model you asked for for another one.
2. An explicit `--model NAME`.
3. `--class C`: the class's model.
4. `default`.
5. Nothing: the CLI's own default — **unless** the table has a `deny` list or
   a `floor`. The CLI's own default is invisible to `ak`, so it cannot vouch
   for it, and the launch is refused until the table names a model.

Versions compare as numbers (`5.10` is above `5.9`), and a context suffix
such as Z.AI's `[1m]` does not hide the version.

## Where it applies, and how

- **`ak <kind>`** passes the model with the CLI's model flag, as `--model`
  always did.
- **`ak run`** puts the model first, as a global option of the CLI. It does
  so only for a CLI whose model flag `providers.toml` declares (Claude Code,
  Cursor, Grok and Antigravity: `--model`; Codex and Qwen Code: `-m`); any
  other is a usage error. With `--pick` each kind
  of the run — `--fallback` kinds included — gets its own table's model, all
  decided before the first attempt, so a refusal never happens half-way.
- **`ak pick --class C`** judges accounts by the class's model (its
  model-only weekly windows count). With `--kinds`, the launch argv carries
  `--class C`, not a model, so the policy decides at launch; a kind the
  policy refuses is skipped for the next one, and `pick-v2` says which class
  it carries.
- **`ak fanout run --class C`**, or `"class"` on a task, reaches every lane;
  a lane the policy would refuse stops the run before anything is created.

A daemon or an orchestrator should pass a class and never a raw model name,
so the choice of models stays in one file.

## What it cannot enforce

- **A CLI whose model flag `ak` does not know.** Today: OpenCode, Pi and
  Cline. A policy that needs to give one of them a model is refused with that
  reason rather than letting the CLI start its own default. Typing `--model`
  on an interactive launch behaves as before, and a `floor` still refuses a
  model below it. Without a policy for that CLI, `ak run <kind> --with` takes
  the CLI's own model option. Adding `model_flag` to its table in
  `providers.toml` makes the policy apply.
- **The CLI's own model picker** (a `/model` command inside the session) is
  outside what `ak` launches. The policy holds at launch only.
- **Names `ak` does not ship.** The kit writes no Codex or Grok model names for
  you: you write them in the file, as the CLI spells them.
