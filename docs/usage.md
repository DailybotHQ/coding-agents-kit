# `ak usage` — quota and usage of every account

```
ak usage [<kind-or-cli>] [@profile] [-v | --verbose] [--json] [--timeout SECONDS] [--no-color]
ak status …     # the same command
```

One command, one list: the quota windows of every account the kit can see —
each profile of each CLI — so you know which account has room before you
start a long task. It is a list, not a dashboard: no graphics, no daemon,
always **live**, and **read-only** for your accounts (it never refreshes a
login, never prints a token and never writes under a profile or the env file).
The one file it writes is the kit's own [usage cache](#the-usage-cache), which
`ak capacity` and `ak pick` reuse.

```text
  PROFILE   PLAN             WINDOW            USED             RESET

claude · Claude Code
  @default  max              5-hour            ████░░░░░░  42%  in 2h 14m
                             7-day all models  █░░░░░░░░░  13%  in 4d 1h
                             7-day Fable only  ███░░░░░░░  31%  in 4d 1h
  @work     team             5-hour            ██████████  97%  in 38m
                             7-day Fable only  ███████░░░  70%  in 1d 3h
  @old      -                expired           open ak claude @old once to renew

codex   resets: use one with /usage in codex
  @default  plus             5-hour            ████░░░░░░  35%  in 1h 20m
                             7-day             █░░░░░░░░░  14%  in 4d 9h
                             resets            3 available

zai · Z.AI GLM Coding Plan
  @default  pro              5-hour            ███░░░░░░░  27%  in 3h 28m  3.27K/12K
                             7-day             ██████░░░░  58%  in 5d 4h   35.22K/60K

cursor · Cursor Agent
  @default  -     n/d               web session only
  @work     -     no login          log in: ak cursor @work · web session only

grok · Grok CLI
  @default  -     n/d               logged in: per-session only

antigravity · Antigravity CLI
  @acc1     AI Pro  5-hour Gemini          ███▍░░░░░░  34%  in 1h 17m
                    7-day Gemini           ▊░░░░░░░░░   7%  in 2d 23h
                    5-hour Claude and GPT  ░░░░░░░░░░   0%  in 5h 0m
                    7-day Claude and GPT   ░░░░░░░░░░   0%  in 6d 23h
  @acc2     -       no login               log in: ak antigravity @acc2

xai · xAI
  @default  -     n/d               XAI_API_KEY set: needs a management key
```

One block per CLI or provider: its id and name on a title line, its
accounts indented under one shared header, a blank line between blocks. A
tip that applies to the whole block (how to spend a Codex reset) is said
once, on the title line.

**Every account is listed under its CLI**, whether or not its quota can be
read, so the table also answers which accounts are connected. An account with
no readable quota shows `n/d` and how it is **connected**: a login found for
it (`logged in`: a login file, a credential variable, or — on macOS, for the
CLI's default home — its Keychain item, of which only the presence is asked)
or its provider key set (`XAI_API_KEY set`), then the few-word reason. One
with no login shows `no login` and how to log in (`log in: ak cursor @work`).
In `--json` such a row carries `"connected": true` (or `false`; the key is
absent when it cannot be told).

On a terminal the table fits its width: a row with a problem shows its status
and a few-word note (`log in: ak claude @work`). Nothing wraps; a note too
long for the width ends in `…`. `-v` lists every row with its full note
instead. A pipe or a file gets the whole text (no width).

## Reading the table

A real table with several Claude accounts on two plans, a Codex account with
resets, a Z.AI coding plan and two connected accounts (profile names are
generic):

```text
  PROFILE   PLAN  WINDOW            USED             RESET
claude · Claude Code
  @default  max   5-hour            █░░░░░░░░░  10%  in 1h 38m
                  7-day all models  ████████░░  80%  in 1d 22h
                  7-day Fable only  ░░░░░░░░░░   0%  in 1d 22h
  @team    team  5-hour            ░░░░░░░░░░   0%  in 4h 8m
                  7-day all models  ██░░░░░░░░  24%  in 3d 3h
                  7-day Fable only  █░░░░░░░░░  11%  in 3d 3h
  @work1    team  5-hour            █░░░░░░░░░  10%  in 38m
                  7-day Fable only  ░░░░░░░░░░   0%  in 1h 28m
codex   resets: use one with /usage in codex
  @default  plus  5-hour            ░░░░░░░░░░   0%  in 4h 59m
                  7-day             ░░░░░░░░░░   0%  in 6d 23h
                  resets            3 available
zai · Z.AI GLM Coding Plan
  @default  pro   5-hour            ████░░░░░░  36%  in 1h 51m  4.36K/12K
                  7-day             ██████░░░░  60%  in 5d 3h   36.31K/60K
cursor · Cursor Agent
  @default  -     n/d               logged in: web session only
xai · xAI
  @default  -     n/d               XAI_API_KEY set: needs a management key
```

| Column | What it says |
| --- | --- |
| PROFILE | the account: `@default` is the CLI's own home, `@name` a profile ([Accounts](accounts.md)). Shown once; the lines under it belong to the same account |
| PLAN | the vendor's own plan label (`max`, `team`, `plus`, `pro`); `-` when not reported |
| WINDOW | one of the vendor's own limits: `5-hour` (the short rolling window), `7-day all models` (the weekly cap), `7-day Fable only` (a weekly cap that counts one model) |
| USED | percent of that window already used, as a bar and a number; the room left is 100 minus it |
| RESET | when that window starts over; after it, Z.AI shows the credits used out of the limit |

What the example says:

- **Plans differ in their windows.** `@default` (Max) has a global weekly
  cap and is at 80% of it: room for a short task, not a long one. `@team`
  and `@work1` are on Team. `@work1` has no global weekly cap at all: only
  the 5-hour window and a model-only weekly window, so work that does not
  use that model is bounded by the 5-hour window alone.
- **Model-only windows** (`7-day Fable only`) limit work on that model only.
- **Resets** (`codex … resets  3 available`) are not a window: they are the
  limit resets the account holds. Only you spend one, with `/usage` inside
  Codex; the kit never does, and the title line says how.
- **Credits** (`zai`): Z.AI reports absolute credits; `4.36K/12K` is used
  out of the limit. Its 5-hour window has 64% left, its week 40%: the week
  binds.
- **`n/d` rows** (`cursor`, `xai`) are accounts with no quota to read that
  work anyway: a login found (`logged in`) or a provider key set
  (`XAI_API_KEY set`). Their headroom is unknown. An account with no login
  shows `no login` and the command that logs it in; `ak usage -v` gives
  every row its full reason.

## What it shows

One **row per credential identity**, not per kind: `claude-glm @2` and
`codex-glm @2` read the same Z.AI key, so they are one `zai @2` row that lists
the kinds sharing it. Each row carries the provider's **own windows** (5-hour,
weekly, per model, tokens, MCP, …); `ak` never merges them into an invented
quota. No account identity (e-mail, organisation, id) is read or shown.

Rows may also carry an **`advisory`** block: the sums of this account's
observed `ak run` token samples (the kit records what each run's CLI itself
reported — a run that reported nothing is not counted, and nothing is ever
imputed). `advisory` is `{runs, tokens, coverage}`: each field of `tokens`
sums only the runs that reported that field, `coverage` says how many did,
and a field no run reported is `null`, never `0` (an explicit zero is a
report). Claude reports no total, so a Claude account's `total` stays `null`;
totals are never built from the components. The sums cover the newest 5000
observed runs of that account with **no time window** — they are not a
quota window and not comparable to the vendor's 5-hour or weekly numbers. A
provider kind's run (`claude-glm`, `codex-azure`, …) counts toward that
provider key's row, not the CLI subscription's. Advisory sums never touch the vendor's quota windows, the
capacity verdict or pick eligibility.

Rows appear for: the CLI's own home (`@default`) when the CLI is installed,
every profile directory, and every provider key that is set (`ZAI_CODING_API_KEY`
and `ZAI_CODING_API_KEY_<SUFFIX>`). A provider with no key set has no row.
Order: the CLI order of `providers.toml`, then `@default`, then profile names.
The table lists first the blocks whose quota `ak` can read (at least one
account whose quota was read, or whose read failed: `error`, `timeout`,
`expired`, …), then the blocks where every account is `n/d` or `no login`;
each part keeps that order, and so does `--json`, which is not reordered.

| Source | Where the number comes from | Notes |
| --- | --- | --- |
| Claude Code subscription | `api.anthropic.com` usage endpoint, with the profile's login (`.credentials.json`; on macOS the profile's Keychain item) | needs the `user:profile` permission; a plan without a global weekly cap (Team) shows its per-model weekly windows only; each window is its own line: `5-hour`, `7-day all models`, `7-day <model> only` |
| Codex (ChatGPT login) | `chatgpt.com` usage endpoint, with the profile's `auth.json` | an API-key login has no quota: `n/d`; the limit resets the account holds show as a `resets` line (`resets_available` in `--json`) |
| Z.AI coding plan | `api.z.ai` quota endpoint, with the profile's `ZAI_CODING_API_KEY[_SUFFIX]` | global host only; the windows are named by their period (`5-hour`, `7-day`) and show the credits used out of the limit |
| Antigravity (Google login) | `cloudcode-pa.googleapis.com`, agy's own quota source (its `/usage` panel): the account's tier (`loadCodeAssist`) then its quota summary (`retrieveUserQuotaSummary`), with the profile's login file (`antigravity-oauth-token` in agy's home — Linux and containers) | the plan is the account's Google AI subscription when it has one (`AI Pro`, `AI Ultra`: the paid tier), else the base tier (`free`); the quota is shared by a family of models, not per model: one group for the Gemini models and one for the Claude and GPT models, each with a five-hour and a weekly bucket, so the windows are `5-hour Gemini`, `7-day Gemini`, `5-hour Claude and GPT`, `7-day Claude and GPT`. On macOS the login is a Keychain item in a format ak does not read: `n/d`, `logged in`. A `GEMINI_API_KEY` profile is `n/d` |
| Cursor, Grok, xAI, Azure OpenAI, Gemini API | — | `n/d` with the reason (browser session only, per-session usage only, needs a management key, nothing to read) |
| OpenCode, Pi, Cline | the provider behind the kind (`opencode-glm` → Z.AI, `pi-xai` → xAI) | an `n/d` row only when no provider key covers the profile |

**These endpoints are vendor-internal and unofficial.** They can change
without notice; when one does, that row says `error: unexpected response
shape` and the rest of the list is unaffected.

## Options

| | |
| --- | --- |
| `<kind-or-cli>` | only the rows of a CLI (`claude`), a kind (`claude-glm` selects the Z.AI rows) or a provider (`zai`) |
| `@profile` | only that profile (`@default` and `@1` are the CLI's own home) |
| `-v`, `--verbose` | every row with its full reason or error (the table never cuts a note) |
| `--json` | exactly one JSON object, schema `usage-v1` ([`schema/usage-v1.json`](schema/usage-v1.json)), no ANSI |
| `--timeout SECONDS` | per request, 1-60 (default 10) |
| `--no-color` | and `NO_COLOR`; colour is also off when stdout is not a terminal |

Rows are fetched in parallel (at most 8 at once); one slow or failing row does
not delay or hide the others.

## Statuses and exit codes

| Status | Meaning | What to do |
| --- | --- | --- |
| `ok` | the windows are the provider's current numbers | — |
| `expired` | the login is past its own expiry (no request is made) | open that profile once; its CLI renews the login |
| `no_login` | no readable login for that profile (the message says why) | log in as that profile (`ak profiles run <cli> @name -- <login command>`) |
| `no_scope` | the login lacks the permission, or was rejected (HTTP 401/403) | sign in again with a full login |
| `rate_limited` | the endpoint answered HTTP 429 | retry later |
| `unsupported` | `n/d`: there is no readable quota; the reason is on the row | — |
| `error` | network failure, timeout, HTTP error, or a response of an unexpected shape | the message is one line and never holds a secret |

| Exit | Meaning |
| --- | --- |
| 0 | every row is `ok` or `unsupported` |
| 1 | at least one row is `expired`, `no_login`, `no_scope`, `rate_limited` or `error` |
| 2 | usage error (unknown option, unknown kind, bad `--timeout`) |
| 3 | nothing to report for that filter |
| ≥ 64 | kit internal error |

### The last known reading

An account that cannot be read now does not go blank. When a row is
`expired`, `no_scope`, `no_login` or `error` and the [usage cache](#the-usage-cache)
still holds an earlier reading of that account, at most seven days old, the
table lists that reading's windows under the status line, dimmed and dated:

```text
claude · Claude Code
  @work  -  expired           open ak claude @work once to renew
            5-hour            reset since   last read 3h 0m ago
            7-day all models  █▍░░░░░░░░  14%  last read 3h 0m ago
```

A window whose reset time has passed prints `reset since` and no percentage:
what was read belongs to a window that is over. `--json` carries the same
thing as `last_known` on that row (below). It is for reading, not for
deciding: the row is still a problem row, the exit code is still 1, and
`ak pick` and `ak capacity` never choose an account or report room from it.
Showing it makes no request and writes nothing. After seven days, or when no
reading was ever stored, the row is the status line alone.

## For programs

`ak usage --json` is a versioned, **additive** surface: `"schema": "usage-v1"`
and `"interface": 1`. Interface 1 (`ak doctor --json`, `ak env`, `ak run`) is
unchanged. Check `schema` before reading anything else; new top-level keys may
appear in later minor versions. On Windows a program starts the core directly:
`py -3 <install>\lib\ak.py usage --json` (as with `ak run`; `ak.cmd` is for
typing at a prompt).

```json
{"schema": "usage-v1", "interface": 1, "generated_at": "2026-10-10T12:00:00Z", "rows": [
 {"cli": "claude", "profile": "@default", "kinds": ["claude"], "plan": "max", "status": "ok",
  "source": "anthropic-oauth", "error": null, "reason": null,
  "windows": [{"id": "5h", "label": "5-hour", "used_pct": 42, "resets_at": "2026-10-10T17:00:00Z", "window_seconds": 18000}]}]}
```

Since 0.5.2 the row a bare `ak <cli>` launches by
`AGENTKIT_DEFAULT_PROFILE_<CLI>` carries `"default": true` (absent on every
other row), and the table shows it as `@work3 (ak claude)`. For
`AGENTKIT_DEFAULT_PROFILE_<CLI>=pick` it is the portable-login account `ak
pick` ranks first. See [Profiles](profiles.md#a-default-profile-per-cli).

A row whose status is `expired`, `no_scope`, `no_login` or `error` may carry
`last_known` (additive; absent when no reading of the last seven days is
stored — absence is unknown, not zero):

```json
{"cli": "claude", "profile": "@work", "status": "expired", "windows": [], "plan": null,
 "error": "the login has expired; open this profile once to renew it",
 "last_known": {"read_at": "2026-10-10T09:00:00Z", "age_s": 10800, "plan": "max", "windows": [
   {"id": "5h", "label": "5-hour", "used_pct": null, "resets_at": "2026-10-10T11:14:00Z", "window_seconds": 18000, "reset": true},
   {"id": "7d", "label": "7-day all models", "used_pct": 13.5, "resets_at": "2026-10-11T10:00:00Z", "window_seconds": 604800, "reset": false}]}}
```

`read_at` and `age_s` date the reading; each window has the usual keys plus
`reset`, which is `true` when its reset time had passed (then `used_pct` is
`null` and `used` is absent). Never read `last_known` as the account's
current room.

## Choosing an account

```
ak pick <kind-or-cli> [@profile] [--model NAME] [--need WIN:PCT]... [--reserve PCT]
        [--count N] [--exclude @profile]... [--allow-unknown] [--owner ADDR [--reuse @profile]...]
        [--max-age S] [--json] [--timeout SECONDS]
```

`ak pick` reads the same rows as `ak usage` — same enumeration, filter and
parallel requests, equally **read-only** for your accounts (no login is
refreshed, no reset is spent, nothing is written under a profile or the env
file); a reading younger than `--max-age` comes from the
[usage cache](#the-usage-cache) — and returns the account with the most usable
room for a kind. `<kind-or-cli>` resolves as in `ak usage` (`claude-glm`
selects the Z.AI rows); `@profile` turns it into a check of one account.
Since 0.6.1 each profile is **one account**, the one the launch uses — the
same resolution as `ak capacity` and `ak lease`: when several rows match
(an xAI key makes `grok @default` match the grok login and the key), the
row of the named CLI or provider itself wins (`grok @default` is the grok
login; `ak pick xai` reaches the key), else, for a kind served by a provider
key, the provider's row (`claude-glm @work` is `zai @work`).

The policy, in plain words:

1. **Only `ok` rows are eligible.** `expired`, `no_login`, `no_scope`,
   `rate_limited` and `error` rows are left out with that status as the
   reason. `unsupported` rows are left out (`no readable quota`) unless
   `--allow-unknown`, which admits the connected ones after every measured
   account (verdict `unknown`). When only such accounts were refused, the
   warning names `--allow-unknown`. This is the path for Grok and Cursor lanes
   (and Antigravity on macOS, where its login is a Keychain item): capacity
   unknown means *continue, and hand off on the CLI's own limit warning*.
2. **Which windows count.** Every window without a model scope (`5h`, `7d`,
   the provider's windows). A model-only window (`7d-<model>`) counts only
   when `--model` names that model. So without `--model`, a Team account
   with no global weekly cap is bounded by its 5-hour window.
3. **A window whose reset has passed** counts as unused.
4. **A reserve on long windows.** Windows of 7 days or more keep
   `--reserve` percent unused (default 10): a long window's free room is
   `100 − reserve − used`. The 5-hour window keeps no reserve. A window with
   unknown usage makes the headroom unknown.
5. **Headroom** is the smallest free room over the windows that count; that
   window is the **binding** one. `--need WIN:PCT` also requires `PCT`
   percent free in the window whose id is exactly `WIN` (`5h`, `7d`,
   `7d-fable`); an account without that window does not qualify.
6. **Ranking.** Most headroom first; on a tie, the account whose long window
   resets first (room that resets soon is lost if unused); then the order of
   `providers.toml` and the profiles (`@default` first). Resets available
   never count as headroom.
7. **Leases** ([`ak lease`](#leases-ak-lease)). Every candidate shows
   `leases`, the active leases on that account. With `--owner ADDR` they also
   count — **all of them, the owner's own included** (since 0.6.1): a lead
   that leases each lane's account under its own address must not get back
   an account it already handed out. A Codex account leased to anyone, the
   owner too, is left out (`leased to … until …`; for the owner's own lease
   the reason names `--reuse`), and the rest rank by
   `headroom / (1 + active leases)`, so lanes spread over the accounts
   instead of piling on one. `--reuse @profile` (repeatable) hands the
   owner's own lease on that account on — it neither blocks nor counts —
   e.g. to relaunch a lane's successor on the account it held. Without
   `--owner` the ranking is unchanged.
8. **Drill cap.** `AGENTKIT_CAPACITY_CAP` lowers an account's headroom the
   same way it does for [`ak capacity`](#capacity-of-one-account-ak-capacity)
   (`"capped": true`); it never raises one.

| Option | |
| --- | --- |
| `--model NAME` | model-scoped weekly windows of that model also count (`fable`, `opus`, …) |
| `--need WIN:PCT` | the window `WIN` must keep `PCT`% free (1-100); repeatable |
| `--reserve PCT` | percent kept unused on windows of 7 days or more (0-50, default 10) |
| `--count N` | up to N distinct accounts, best first (1-16, default 1); a warning when fewer qualify |
| `--exclude @name` | leave an account out (repeatable), e.g. one already busy |
| `--allow-unknown` | connected accounts with no readable quota may be chosen, last |
| `--owner ADDR` | choose for this lease holder: skip Codex accounts leased to anyone, rank by headroom / (1 + active leases) |
| `--reuse @name` | with `--owner`: the owner's own lease on `@name` neither blocks nor counts (repeatable) |
| `--max-age S` | reuse a cached reading up to S seconds old (default 300; 0 = always live) |
| `--json` | one object, schema `pick-v1` ([`schema/pick-v1.json`](schema/pick-v1.json)); since 0.6.0 `owner`, and per candidate `leases` and `capped`; since 0.6.1 `reuse`, and per candidate `verdict` (`ak capacity`'s rule) |
| `--timeout SECONDS` | per request, as `ak usage` |

The text output is one line per chosen account:

```text
claude @work2  headroom 100%  binding 5h  resets in 3h 48m
```

| Exit | Meaning |
| --- | --- |
| 0 | at least one account chosen |
| 1 | no account qualifies; stderr gives the reasons and the soonest reset among the measured accounts |
| 2 | usage error |
| 3 | nothing matches the filter (no profile or login) |
| ≥ 64 | kit internal error |

### Worked examples

The example table above, plus two more Claude Team accounts, `@work2` and
`@work3` (5-hour 0%, 7-day Fable only 0%, resetting in 18h 28m and 2d 13h),
and four Codex accounts, all at 0%, whose 7-day windows reset in 6d 20h
(`@work1`), 6d 23h (`@default`, `@work2`) and 7d 0h (`@work3`). Reserve 10%.

| # | Command | Result | Why |
| --- | --- | --- | --- |
| E1 | `ak pick claude` | `@work2`, headroom 100 | default 10 (90−80), team 66 (90−24), work1 90, work2 and work3 100 (no weekly cap counts); tie → profile order |
| E2 | `ak pick claude --model fable` | `@work1` | the Fable window now counts, with its reserve: work1, work2, work3 all 90; tie → work1's Fable window resets first |
| E3 | `ak pick claude --count 3` | `@work2`, `@work3`, `@work1` | 100, 100, 90; team (66) and default (10) rank after |
| E4 | `ak pick claude --need 7d:30` | `@team` | only default and team report `7d`: default has 10 free, team 66 |
| E5 | `ak pick claude-glm` | `zai @default`, headroom 30 | 5-hour 64 free, 7-day 90−60 = 30; binding `7d` |
| E6 | `ak pick codex` | `@work1` | all four at 90 (the 7-day reserve binds); tie → earliest 7-day reset; resets never count |
| E7 | `ak pick cursor` | exit 1, `no readable quota` | connected only; with `--allow-unknown` → `@default`, headroom unknown |
| E8 | `ak pick claude @default --need 5h:95` | exit 1 | 5-hour free 90 < 95; stderr names the soonest reset |

### `pick-v1`

`ak pick --json` is a versioned, additive surface like `usage-v1`: check
`schema` before reading anything else. `chosen[]` holds the accounts picked;
`candidates[]` every evaluated row, eligible ones first, each excluded one
with its `excluded_reason`.

```json
{"schema": "pick-v1", "interface": 1, "generated_at": "2026-10-11T12:00:00Z",
 "target": "claude-glm", "model": null, "reserve_pct": 10, "need": [], "count": 1,
 "chosen": [{"cli": "zai", "profile": "@default", "kinds": ["claude-glm", "codex-glm"], "status": "ok",
   "eligible": true, "headroom_pct": 30, "binding_window": "7d",
   "resets_at": "2026-10-16T15:00:00Z", "excluded_reason": null}],
 "candidates": ["… the same object, then every other evaluated row …"],
 "soonest_reset": "2026-10-16T15:00:00Z"}
```

A candidate that is the CLI's default account (`AGENTKIT_DEFAULT_PROFILE_<CLI>`)
carries `"default": true` (since 0.5.2); the text line ends with
`(ak claude default)`.

Run it once before a batch of work, never in a loop: a call asks every
vendor whose reading is not in the [usage cache](#the-usage-cache) (younger
than `--max-age`), as `ak usage` does. Using several accounts at once:
[Orchestration](orchestration.md).

### Cross-kind priority: `--kinds` (`pick-v2`)

`ak pick --kinds claude,codex,grok [--model-for claude=sonnet] [--need
WIN:PCT] [--owner ADDR] --json` answers one question for a daemon: **which
kind and account do I launch right now?** The first kind of the list with a
qualifying account wins (a kind with no profile or login simply does not
qualify); the account inside it is chosen by the same policy as the
single-kind pick, over the same cached rows. Nothing prompts, no login is
refreshed, and the exit codes are the same (1 = nothing qualifies anywhere
in the list, and the soonest reset across every kind is named).

`--json` answers the versioned `pick-v2` envelope (check `schema` first):

```json
{"schema": "pick-v2", "interface": 1, "generated_at": "2026-11-15T12:00:00Z",
 "kinds": ["claude-glm", "claude"], "qualifies": true, "priority_index": 1, "kind": "claude",
 "cli": "claude", "profile": "@work", "model": "sonnet",
 "headroom_pct": 45, "binding_window": "5h", "resets_at": "2099-01-01T00:00:00Z",
 "reason": {"policy": "first qualifying kind in --kinds order", "priority_index": 1, "headroom_pct": 45},
 "launch": {"argv": ["ak", "claude", "@work", "--model", "sonnet"], "env_names": [], "permissions": "auto"},
 "lease": null, "soonest_reset": "2099-01-01T00:00:00Z"}
```

`launch.argv` is the **exact interactive command** to run — the caller never
learns any CLI's own flags. `--model-for KIND=NAME` rides that argv as the
head-level provider-neutral `--model` (below), so the value goes through the
CLI's `model_flag` mapping, the `models` allowlist and the leading-dash
check — a dash-leading value is refused at parse time. A `--json` call with
nothing qualifying still answers a document: `qualifies: false`, the winner
fields null, `launch.argv` null. `lease` carries the active lease on the
chosen account, if one exists. `launch.permissions` says which permission
mode the argv runs with — ak's default (`auto`) or `ask` when the pick ran
under the opt-out; under the opt-out `launch.argv` ends with `--ask` itself
(a documented head flag), so the command asks wherever it runs and the
launch forces the CLI's own ask mode (see [permissions](permissions.md)). Exit codes match pick-v1: 0 chosen, 1 nothing qualifies, 3
nothing to pick from, 2 usage. The schema lives at
`docs/schema/pick-v2.json`.

### The provider-neutral `--model`

`ak <kind> [@profile] --model NAME [--] [cli args…]` places the CLI's own
model flag (providers.toml `model_flag`, default `--model`; Codex spells it
`-m`) before your own arguments, so a caller needs no CLI-specific flag
knowledge. A CLI that declares a `models` list in providers.toml refuses a
value it does not accept; without one the value passes through and the CLI
validates it (Claude accepts its sonnet/opus/haiku aliases natively).


### Window ids across vendors (`--need`)

`--need WIN:PCT` names a window by its id, and ids are the vendor's, not a
shared vocabulary. What holds today:

| Id | Means | Claude | Codex | Z.AI | Antigravity |
| --- | --- | --- | --- | --- | --- |
| `5h` | the 5-hour window | yes | yes | yes | no (its ids name a model family and a period) |
| `7d` | the 7-day window, all models | yes | yes | no (`weekly`) | no |
| `7d-<model>` | a 7-day window of one model | per model | no | no | no |

So `--need 5h:40` means the same for Claude, Codex and Z.AI, and `--need
7d:20` for Claude and Codex only. A kind without that window is not chosen
(`no 7d window`) — a cross-kind pick that needs a weekly window should list
only kinds that have one. `ak usage --json` shows each account's ids.

### Choosing by task class: `--class`

`ak pick <kind> --class reasoning|execution` judges accounts by the model the
[model policy](models.md) names for that class (its model-only weekly windows
count). With `--kinds`, `--class C` applies to every kind and `--class-for
K=C` to one; the pick-v2 launch argv then carries `--class` (never a model you
did not ask for), and a kind the policy refuses is skipped for the next.

### The declared pool: `--only`, `AGENTKIT_POOL`

Work is often given a fixed set of accounts. `--only @a,@b` (repeatable; bare
names work too) keeps the choice inside that set, and so does the variable
`AGENTKIT_POOL=@a,@b` when no `--only` is given — `--only` wins over it. A
profile outside the pool is never chosen, however much room it has: it is
listed among the candidates as `outside the pool`, and `--allow-unknown` does
not admit it either. `--exclude` still applies inside the pool. A pool that
names no account with room is exit 1, and the message names the pool. The
same flag and variable apply to `ak run --pick` and to every lane of
`ak fanout`.

## Windows, macOS and Linux

One code path everywhere; only where a login lives differs.

| Login | Linux | macOS | Windows |
| --- | --- | --- | --- |
| Claude Code | `.credentials.json` in the config directory | a file if there is one, else the Keychain item: `Claude Code-credentials` for the default home, `Claude Code-credentials-<8 hex>` for a profile (the first 8 hex of the sha256 of its directory, the name Claude Code derives) | the file in `%USERPROFILE%\.claude` (or the profile) |
| Codex | `auth.json` in `CODEX_HOME` | `auth.json` | `auth.json` |
| Z.AI | `ZAI_CODING_API_KEY[_SUFFIX]` from the environment or the env file | same | same (the env file is read as `KEY=value` lines) |

A login kept in an OS credential store that the kit cannot read (a Codex
keyring, Windows Credential Manager) is reported
as `no_login` with that cause, never guessed. The bar is ten cells wide: block
characters with eighth-cell precision on a UTF-8 console, `#`/`-` otherwise;
any nonzero use shows at least one mark and only 100% is full; colour needs a terminal (on Windows one
that announces itself) and is never written into pipes or `--json`.

## Capacity of one account: `ak capacity`

```
ak capacity [<kind-or-cli>] [@profile] [--self] [--model NAME] [--low PCT] [--critical PCT]
            [--max-age S] [--json] [--timeout SECONDS]
```

The question an agent asks at every task boundary: *how much room does my
account have left?* `ak capacity` answers for one account with a verdict:

```text
claude @work1  ok  64% free  binding 5h  resets in 2h 10m  cached 42s ago
```

- **Headroom** is `ak pick`'s, computed by the same code (the smallest free
  share of the windows that count, 10% reserve on weekly windows), so the two
  commands never disagree. `--model` works as in `ak pick`.
- **Verdict:** `critical` when the account is rate limited or its headroom is
  at or below the critical threshold; `low` at or below the low threshold;
  `ok` above; `unknown` when no headroom can be read (Cursor, Grok,
  Antigravity on macOS, a login problem, an error). Thresholds default to 25 and 10;
  set `AGENTKIT_CAPACITY_LOW` / `AGENTKIT_CAPACITY_CRITICAL`, or pass
  `--low` / `--critical`.
- **`--self`** reads the account this process runs on: every `ak` launch
  (`ak <kind>`, `ak run`), `@default` included, sets
  `AGENTKIT_ACTIVE_ACCOUNT=<kind>/@<profile>` for the CLI it starts, so an
  agent inside it runs `ak capacity --self`. (`AGENTKIT_ACTIVE_PROFILE`,
  set for named profiles since 0.1, is still read as a fallback.)
  **Codex** runs its tool shells from an app-server daemon that keeps the
  environment of whoever started it, not of the launch. Since 0.6.1 an
  interactive `ak codex` that reuses a daemon running here passes the marker
  for the session (`-c shell_environment_policy.set.AGENTKIT_ACTIVE_ACCOUNT=…`,
  [Profiles](profiles.md#codex-and-its-app-server-daemon)); and with no
  marker at all, `--self` takes the account from a CLI home variable that
  names a profile directory inside `ak`'s own tree (`CODEX_HOME=<profiles>/codex/work1`
  is `codex @work1`, the CLI's own account: a provider-key kind on that
  profile, such as `codex-glm`, is known only from the marker). The CLI's
  default home, a folder outside the tree, or two such variables at once:
  exit 3, "unknown account" — never a guess.
- **Exit codes:** 0 for every reading — the verdict is in the output, not
  the exit code · 2 usage or an invalid threshold or cap · 3 unknown account
  or nothing matches · ≥ 64 internal.
- `--json` prints one object, schema `capacity-v1`
  ([`schema/capacity-v1.json`](schema/capacity-v1.json)): `verdict`,
  `headroom_pct`, `binding_window`, `resets_at`, `cli`, `profile`, `status`,
  `reason`, `thresholds`, `source` (`cache`/`live`), `age_s`, `capped`,
  `leases`, and a `cache_note` stating the cache rule below.

### The usage cache

`ak usage` always reads live, and each reading refreshes a small cache:
one file per account under `$XDG_STATE_HOME/agentkit/usage-cache/`
(`~/.local/state/agentkit/` by default; `AGENTKIT_STATE_DIR` moves it). The
state directory is machine-wide: an `XDG_STATE_HOME` inside a profile (what
`ak env` prints for an `xdg`-isolated kind such as OpenCode) is ignored, so
every shell and pane shares one cache and one lease store. If you set a
custom `XDG_STATE_HOME`, also export `AGENTKIT_STATE_DIR` in your shell (or
pass the value `ak env` names on stderr to the pane): a pane that only gets
`ak env`'s lines would otherwise fall back to `~/.local/state/agentkit`.
The cache holds **usage numbers only** — the windows' ids, labels, percentages
and resets, the plan name and the row status; never a token, key or path —
in `0600` files, written atomically. `ak capacity` and `ak pick` reuse a
reading younger than `--max-age` (300 s by default; `0` reads live) and write
back what they read live. Only vendor readings (`ok`, `rate_limited`) are
kept; a login problem shows again at once, and the reading stored before it
stays on disk — it is what `ak usage` shows as that row's
[last known reading](#the-last-known-reading) for up to seven days, and
nothing else reads a reading that old. **`ak usage` is the only command
that always reads live**, so checking `ak capacity --self` at every task
boundary costs at most one vendor request per account every five minutes.

### Drill cap: `AGENTKIT_CAPACITY_CAP`

`AGENTKIT_CAPACITY_CAP=@work1=8,codex@2=20` caps the reported headroom of
those accounts (`@profile` matches that profile of every CLI;
`<kind-or-cli>@profile` one account — a kind names the account its quota
lives on, so `claude-glm@work` caps the Z.AI row `zai @work`; a name that is
no kind, CLI or provider is exit 2): `min(real, cap)`, with `"capped": true`
(a cap above the real reading changes nothing). In `ak pick`, a capped
account that falls below a `--need` percent no longer qualifies. It can only make an
account look **poorer**, never richer — it exists to rehearse a handoff
(make one lane `critical` on purpose), not to stretch a limit. An account
with no readable quota stays `unknown` unless the cap is at or below the low
threshold, which reads `low`/`critical`. An invalid value is exit 2: a drill
never runs uncapped by accident.

## Leases: `ak lease`

```
ak lease <kind-or-cli> @profile --owner ADDR [--ttl DUR] [--purpose TEXT] [--json]
ak lease release <kind-or-cli> @profile --owner ADDR
ak lease ls [--json]
```

A lease says "this account is in use by ADDR until T". Leases are advisory
— they grant nothing — but `ak pick --owner` and the orchestration skill
respect them, so two leads never put two writers on one Codex `auth.json`
and lanes spread over the accounts.

- **Codex takes one lease at a time** (`lease = "exclusive"` in
  `providers.toml`: one writer per `auth.json`); a second owner gets exit 1
  naming the holder and expiry. Every other account takes many.
- **The account** is the `ak usage` row: `ak lease claude-glm @work` leases
  the Z.AI account `zai @work`. An account the kit cannot see is exit 3.
- **Owner** is an address such as a Herdr pane (`local:w1:p2`). The same
  owner leasing again **renews** (new expiry). Only the owner releases.
- **Expiry:** `--ttl` takes `N[s|m|h|d]`, 60 s to 24 h, default 4 h; expired
  leases are ignored and swept, so a lane that died frees its account.
- **Purpose** is a short note (80 characters); a word that looks like a
  credential is refused.
- **Store:** `<state>/leases/leases.json` (`0600`), changed only under a
  lock and written atomically. `ak lease ls --json` prints schema
  `leases-v1` ([`schema/leases-v1.json`](schema/leases-v1.json)).
- Exit: 0 done · 1 held by another owner, or no lease to release · 2 usage ·
  3 no such account.

## Safety, in short

The token lives in memory and in one request header. Requests go to the fixed
`https` hosts above (a loopback override exists for tests and refuses any other
host), no redirect is followed, bodies are capped at 1 MiB. See
[SECURITY](SECURITY.md#quota-queries-ak-usage). The Grok CLI offers only
per-session usage and xAI's balance needs a separate management key, so both
stay `n/d` rather than asking for a second credential.

## Not in this version

A watch mode, token totals from local transcripts, Cursor (browser cookies are
never read), Azure quota, account identity, alerts or notifications, Windows Credential Manager and the China host of
Z.AI. Adding a source: a parser in `lib/usage.py`, its table in
`providers.toml` ([kinds](kinds.md#usage-sources)), a fixture and a test.
