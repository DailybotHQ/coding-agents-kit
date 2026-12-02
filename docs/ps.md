# `ak ps` — the sessions that are running

```
ak ps [--all] [--json]
```

Lists the agent sessions `ak` launched on this machine that are still
running, oldest first, each with its kind, profile, posture, Herdr pane and
the capacity of its account. It answers "which account is the agent in that
pane on, and how much room does it have" — for you, and for a tool that
watches many agents.

```text
$ ak ps
PID    KIND    PROFILE   POSTURE  PANE   CAPACITY                     UP      DIRECTORY
41872  claude  @work     auto     w1:p2  ok 62% free (read 3m ago)    2h 10m  ~/src/api
41990  codex   @default  ask      w1:p3  low 18% free (read 1m ago)   45m     ~/src/api
42310  grok    @default  auto     -      -                            4m      ~/src/site
```

It is read-only: no vendor is queried and no login is touched.

## What is listed

Every interactive `ak <kind> [@profile]` leaves a small record just before
it starts the CLI: the process id and that process's start time, the kind,
CLI, provider and profile, the directory, the time, the posture, and the
Herdr pane id when the launch runs inside Herdr. One file per session, in
the kit's state directory (`sessions/`, mode 0600). It never holds a key, a
token, a session id, an account identity or anything the CLI wrote.
Recording is best effort: if it cannot be written, the launch goes on
unchanged and says nothing.

A session is listed while its process is alive **with the start time
recorded at launch**. On macOS and Linux `ak` replaces itself with the CLI,
so that process is the CLI; on Windows `ak` stays the CLI's parent for as
long as it runs. Comparing the start time is what keeps a process id that
the system later gave to something else from bringing an old session back.
Where the start time cannot be read, the session is listed on the process id
alone: `pid_verified` is `false`, and the table shows a `?` after the id.

`ak ps` removes the records of sessions that have ended as it reads. Nothing
else tracks sessions — there is no daemon and no exit hook. When records pile
up because nobody ran `ak ps`, a later launch clears the ended ones.

Of several live sessions that name the same Herdr pane of the same Herdr
server, only the newest is listed. `herdr_server` is an opaque id of that
server (two servers on one host can give out the same pane ids); its socket
path is never recorded.

A record belongs to the host that wrote it. When the state directory is
shared between a machine and its containers, each side lists, ends and
removes only its own sessions: a process id means nothing across that
boundary.

## What is not listed

- **An agent started without `ak`** (a bare `claude`, an IDE) has no record.
  Read a missing session as *unknown*, never as "no account".
- **Headless `ak run` processes**, unless you pass `--all`: then every
  running `ak run` is listed too, `mode` `run`, with `run_id` (the `ak fanout`
  run it is a lane of) and `owner` (its `--owner`). A run's record is written
  when its attempt starts, rewritten when it moves to another account, and
  removed when it ends.
- **What changed inside the CLI.** `posture` is what `ak` launched with
  (`auto`: the CLI's autonomy flag; `ask`: the opt-out), not a mode switched
  later in the CLI.

## Capacity

`capacity` is the account's reading from the [usage cache](usage.md#the-usage-cache),
judged by [`ak capacity`](usage.md)'s rule: `ok`, `low`, `critical` or
`unknown`, with the free share and the reset time of the binding window. The
cache is filled by `ak usage`, `ak pick` and `ak capacity`; `ak ps` never
fills it. A reading up to one day old is used, so **look at its age**
(`age_s`; `read 3m ago` in the table): an old reading is what the account
looked like then. With no cached reading the value is `null` (`-` in the
table). A provider kind (`claude-glm`) is joined to the provider key's
reading, not the CLI subscription's.

## For programs

`ak ps --json` prints exactly one JSON object, schema `sessions-v1`
([`schema/sessions-v1.json`](schema/sessions-v1.json)), a versioned,
**additive** surface; interface 1 is unchanged. Check `schema` first; new
keys may appear in later minor versions. On Windows a program starts the
core directly: `py -3 <install>\lib\ak.py ps --json`.

```json
{"schema": "sessions-v1", "interface": 1, "generated_at": "2026-12-01T12:00:00Z", "sessions": [
 {"pid": 41872, "pid_verified": true, "mode": "interactive", "kind": "claude", "cli": "claude",
  "provider": null, "profile": "@work", "cwd": "/repo/api", "started_at": "2026-12-01T09:50:00Z",
  "posture": "auto", "herdr_pane": "w1:p2",
  "capacity": {"verdict": "ok", "headroom_pct": 62, "resets_at": "2026-12-01T14:00:00Z", "age_s": 180}}]}
```

Top level: `schema`, `interface`, `generated_at`, `thresholds` (the
`{low, critical}` every verdict was judged by — `AGENTKIT_CAPACITY_LOW` and
`_CRITICAL`, or 25 and 10; `null` when those settings are invalid) and
`sessions`. Per session:

| Key | Meaning |
| --- | --- |
| `pid`, `pid_verified` | the session's process id; whether its start time was compared |
| `mode` | `interactive`, or `run` for a headless `ak run` (only with `--all`) |
| `kind`, `cli`, `provider` | what was launched; `provider` is `null` for the CLI's own login |
| `profile` | `@default` or `@name` |
| `cwd` | the launch directory (the schema's one path) |
| `started_at` | ISO-8601 UTC |
| `posture` | `ask` or `auto` |
| `herdr_pane` | the Herdr pane id, or `null` |
| `capacity` | `null`, or `verdict`, `headroom_pct`, `resets_at` (ISO-8601 UTC or `null`), `age_s` |
| `herdr_server` | an opaque id of the Herdr server, or `null` |
| `run_id`, `owner` | `mode` `run` only (`--all`): the fan-out run and the lease owner, each or `null` |
| `leases` | the active [`ak lease`](usage.md#leases-ak-lease) records on the session's account: `[{owner, purpose}]`, empty when none — it ties a launched agent to the lead or daemon that leased its account |

No key, token or account identity (e-mail, organisation, id) is ever in it.

| Exit | Meaning |
| --- | --- |
| 0 | the list was printed (also when it is empty) |
| 2 | usage error |
