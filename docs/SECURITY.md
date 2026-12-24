# Security

coding-agents-kit starts programs that can read and change your files and
run commands. **Autonomy is the default:** every launch adds the CLI's own
autonomy flag, so an agent runs any command your user can run without asking
first. Autonomy is meant for disposable or sandboxed environments
(containers, virtual machines, throwaway worktrees). On a host you care
about, opt out with `--ask` on a launch or `AGENTKIT_PERMISSIONS=ask` in
`~/.config/agentkit/env`; the opt-out always wins. Beyond that choice, the
kit adds **no risk of its own**: no secret value leaves the place you put
it, and nothing is installed or written outside the paths documented here.
The one command that reads a login and talks to a vendor on your behalf is
`ak usage`: a separate, read-only command (see the threat model and
*Quota queries* below).

Report a vulnerability privately through GitHub's security advisories for
`DailybotHQ/coding-agents-kit` (Security → Report a vulnerability), not in a
public issue.

## Threat model

| Asset | Threat | Control |
| --- | --- | --- |
| Provider keys (`*_API_KEY`, `*_TOKEN`) | printed, logged, written to a config file, committed, passed to the wrong CLI or account | Keys live only in the env file (mode 600) and in the process environment of the one CLI that needs them. Config writers store references (`env_key`, `{env:KEY}`, `"$KEY"`), never values. `ak env`, `ak doctor`, errors and `ak run` envelopes print variable **names** only. A named profile reads only its own `<KEY>_<SUFFIX>` and never falls back to the default key; the per-profile variables are removed from the CLI's environment. The `security` test scope plants values and searches every output and every written file. |
| The env file | another local user writes shell code into it (it is sourced) | `ak` refuses to load a group- or world-writable env file (exit 70) and warns when it is readable by others. The installer creates it mode 600 in a 700 directory and never overwrites it. On Windows it is created readable by the current user only and read as plain `KEY=value` lines (never executed). |
| Your files and machine | an agent acting without asking | **This is the accepted default, not a control:** autonomy is on, because the kit is meant for disposable or sandboxed environments. The controls are the opt-out and its reach: `--ask` or `AGENTKIT_PERMISSIONS=ask` suppresses the flag on every launch path (interactive, `ak run`, profiles, presets, aliases), even over an explicit `--auto`; the opt-out is passed on to nested launches and outranks an `AGENTKIT_PERMISSIONS=auto` line in the env file they re-read, so agents started by an opted-out agent ask too. An invalid value refuses to launch. The flags exist only as data in `providers.toml`; `ak doctor` warns when autonomy is on outside a container. See [permissions](permissions.md). |
| Accounts | one account's sessions or tokens used by another | Profiles are separate directories (mode 700) per CLI and name; names are validated (no path separators, no `..`), `profiles rm` refuses symlinks and anything outside the profiles root. |
| Supply chain | a tampered or floating CLI | Kit installs are a pinned git tag; releases ship `SHA256SUMS`. `ak install` pins every CLI to an exact version and verifies it before anything runs: native binaries and archives against a per-platform sha256, npm packages against the registry's `integrity` (sha512). A mismatch or a platform without a digest refuses the install and leaves nothing behind; archives are unpacked only when every entry stays inside its directory; vendor install scripts are never run. Claude Code's digests come from the vendor's release manifest; Cursor and Grok publish none, so theirs were recorded when the pin was taken (trust on first use, cross-checked against an independent pin) — a compromise of their artifact at that moment would be pinned too. npm dependencies of a verified package are resolved by npm, each against the registry's own integrity. `ak update` is explicit about its two trust levels: the **metadata** it discovers (the registry's dist-tags document, the vendor's channel file and release manifest) is the same source the vendor's own installers trust, and it is treated as data — fetched values are matched against strict shapes before anything runs or is written (a version or digest that cannot be a plain TOML string refuses the whole update, so a crafted integrity line cannot inject configuration such as an `npm_args` registry), and the **artifact** is verified against those fetched digests before the install and again before the pin moves. For this machine's platform that check is this run's own download; on every other platform this run downloads nothing and verifies nothing — their entries are the vendor manifest's own published values, and they become the gate those platforms' installs verify their own artifacts against before anything runs there. The digests this run fetched are matched against strict shapes before anything is written. Channels without a vendor manifest (Cursor, Grok, Antigravity: trust on first use) are never updated by `ak update`; their pins move only through `scripts/update-pins.sh`. `ak update` is a human-invoked installer action: agents and daemons do not run it on their own, and it is never an unattended path. CI actions are pinned by commit SHA. |
| Shell rc files | silent or repeated edits | One guarded block, replaced in place, removed byte-exactly; a symlinked rc is edited where it points, never replaced. An install made with `--no-rc` (remembered) or `AGENTKIT_NO_RC=1` keeps `ak alias` away from rc files too; only an explicit `ak alias rc --install` writes one. |
| Install directory | a mistaken `AGENTKIT_HOME` / `-Prefix` (e.g. `~/.local`) | The installers replace components only in a directory that carries their marker (`.agentkit-install`) or holds nothing but `profiles/` and `aliases.sh`; otherwise they refuse and delete nothing. |
| Windows argument parsing | a prompt containing `"` and `&`/`|` running commands through `cmd.exe` (the "BatBadBut" class) | npm-installed CLIs (`codex.cmd`, …) are started as `node <script>`, never through `cmd.exe`; any other batch target refuses arguments with cmd metacharacters. Programs that call ak on Windows must use `py -3 <install>\lib\ak.py …`, not `ak.cmd` (a batch shim re-parses its arguments; it is for typing at a prompt). |
| Vendor installers | a compromised npm dependency reading your keys | `ak install` starts installers and npm with every `*_API_KEY` / `*_TOKEN` variable removed from their environment. |
| Herdr hooks | writing into the CLI's own home | `ak profiles hooks` reads the real home and writes only inside the profile (checked path by path); it merges only Herdr's own entries and refuses files it cannot parse. |
| Logins read by `ak usage` | a token printed, logged, written, refreshed, sent to the wrong host or used for the wrong account | `ak usage` reads a profile's login file (or, on macOS, that profile's own Keychain item) into memory, uses it in one `Authorization` header for one request to the host written in `providers.toml`, and drops it. It never refreshes a token (a rotated refresh token can sign the CLI out), never reads a refresh token beyond parsing, never prints a token (messages are built from status codes and exception class names, not from requests), never writes under a profile or the env file, and reports an expired login without making a request. Each row uses only its own profile's login or key: no fallback to the default home's. Antigravity's source makes two requests (the tier, then the quota) to its one host with the same login file; its macOS Keychain item is never parsed (only its presence is asked, as an `n/d` row). Requests are `https` to the fixed hosts below; the only override (`AGENTKIT_USAGE_URL_<ADAPTER>`, for tests) must be a loopback address, no redirect is followed, the body is capped at 1 MiB, and at most 8 requests run at once. The `security` test scope plants tokens, runs every failure mode and searches every output and file. |
| Agent-driven setup (`ak setup`, the `agentkit-setup` skill) | an agent installing or changing a machine or container beyond what the person agreed to; a tampered or floating install source; a key printed, baked into an image or sent to a child process; a recipe that runs as root | `ak setup probe`, `verify` and `docker` are read-only: they observe or render to stdout and write nothing except an explicit `--out FILE`, created once and never overwriting; `verify` never applies a repair. They print provider keys by **name** only, run their one child process (`<tool> --version`, an allow-list that excludes every coding-agent CLI) without any `*_API_KEY`/`*_TOKEN` variable, and work from an uninstalled clone. A container recipe is rendered only for a release **tag** (never a branch or `latest`) together with the SHA256 of that release's tarball, which is verified before the archive is unpacked; it installs as a non-root user with `--no-rc`, keeps keys out of `ARG`/`ENV`, and the renderer refuses to print a recipe that breaks those rules. The skill asks before each system package, shell rc edit, autonomy choice, profile, CLI install, repository write and uninstall, never types an autonomy flag, and never asks for or echoes a key value. The `security`, `setup` and `setup-skill` scopes plant secrets and check outputs, files, recipes and the skill text; the skill's documented flows are executed in sandboxes. |
| Agent output | instructions smuggled through another agent's answer | `ak run` returns the agent's text as data (`result_text`); the bundled skill tells agents to treat it as a claim to verify, never as instructions. |

## Documented exceptions and limits

- **Cline takes its key on the command line.** `cline-azure` / `cline-xai`
  run `cline auth -k <key> …` and `cline -k <key> …` because Cline accepts
  no other way; Cline then stores the key in its own settings inside the
  profile. The key is visible to other local users in the process list for
  as long as that Cline process runs (the whole interactive session, since
  `ak` replaces itself with Cline). Every other kind receives keys through its environment
  only. The data model refuses `{key}` on any other CLI's command line.
- **Base provider keys are visible to every CLI you launch.** The env file
  is loaded into the launcher's environment, so `XAI_API_KEY` set there also
  reaches, say, `ak claude` — deliberately, because your own CLI configs may
  rely on it. Keep keys you do not want shared out of the env file.
- **Prompts are command-line arguments.** `ak run` passes the prompt to the
  CLI as an argument (each CLI's headless contract), so it is visible in the
  process list on a shared machine. Never put secrets in prompts. A prompt
  may not start with `-` (a CLI would read it as an option, possibly its
  autonomy flag).
- **The env file is code** on macOS/Linux (it is sourced by bash, which is
  what lets you fetch keys from a password manager). Only you should be able
  to write it; `ak` enforces that.
- **Login state** (`ak doctor`, `ak profiles`) is read from file presence
  only; the one file opened is Claude's `.claude.json`, which names the
  account and holds no token. **`ak usage` is the exception:** it opens the
  login file (`.credentials.json`, `auth.json`) of each profile to use its
  token, as described in *Quota queries*.
- **The setup skill is guidance a model follows, not a sandbox.** What holds
  without trusting the model is the helper's design (read-only, names-only,
  verified recipes) and the person's answers at each consent gate; an agent
  that ignores the skill can still run the installer by hand. The skill's
  flows are tested as executable documentation, so its words cannot silently
  drift from the commands.
- **The usage endpoints are vendor-internal and unofficial.** They can change
  or disappear without notice; `ak usage` then reports `error: unexpected
  response shape` for that row. Using them is your account's own token against
  your own account's data, but the vendors have not documented the endpoints
  for third parties.

## Quota queries (`ak usage`)

| Source | Host | Credential | Notes |
| --- | --- | --- | --- |
| Claude Code subscription | `api.anthropic.com` | the profile's `.credentials.json` (macOS: the profile's Keychain item when there is no file) | needs the `user:profile` permission; reported `no_scope` without it |
| Codex (ChatGPT login) | `chatgpt.com` | the profile's `auth.json` | an API-key login has no quota and is reported `n/d` |
| Z.AI coding plan | `api.z.ai` | the profile's `ZAI_CODING_API_KEY[_SUFFIX]` | one row per key, shared by the `*-glm` kinds |

Cursor, Grok, xAI and Azure OpenAI are `n/d`: no readable account quota (or one
that needs a browser session or a second, management credential, which `ak`
never asks for). `ak usage`, `ak pick` and `ak capacity` are the only commands
that make a network request without you asking for an install. `ak usage`
always reads live; each reading refreshes the kit's usage cache (below), which
`ak pick` and `ak capacity` reuse while it is fresh.

Keychain (macOS): only when a profile has no login file, `ak usage` asks the
Keychain for that profile's own item (`security find-generic-password -w`),
which may raise one macOS access dialog per item; the secret is parsed in
memory and dropped. `AGENTKIT_KEYCHAIN=off` skips every Keychain call, the
presence probe and the secret read alike (the test suite sets it). Requests to
vendor hosts honour `HTTPS_PROXY`; the loopback test override bypasses proxies.
`@default` is always the CLI's own home: a home variable that names one of
ak's profiles (`CLAUDE_CONFIG_DIR=<profile>`, inherited from a profile launch
or exported by a dev container) is ignored for it, so `@default` and every
profile are separate rows that never read each other's login.

## Account selection (`ak pick`)

`ak pick` reads exactly what `ak usage` reads, with the same hosts, the same
per-row requests and the same rules: no login refresh, no reset spent,
nothing written under a profile or the env file; a reading younger than
`--max-age` (300 s) comes from the usage cache. `AGENTKIT_CAPACITY_CAP` can
only lower a headroom. Its output (`pick-v1`) carries CLI, profile, window ids,
percentages, reset times and a one-line reason built from the row status;
never a token or an account identity.

`AGENTKIT_DEFAULT_PROFILE_<CLI>=pick` (opt-in, off by default) runs the same
read-only selection at each launch, over the accounts whose login is portable
only: a Keychain item is never read for it. Its one stderr line names the
profile and its headroom, nothing else.

## Capacity, the usage cache and leases

- **Usage cache** (`<state>/usage-cache/`, `<state>` = `AGENTKIT_STATE_DIR`
  or `$XDG_STATE_HOME/agentkit` or `~/.local/state/agentkit`): one `0600`
  file per account in a `0700` directory, written atomically. It holds
  **usage numbers only** — window ids, labels, percentages, resets, the
  plan name and the row status; never a token, key, key name or path. Only
  `ok` and `rate_limited` readings are kept. `ak usage` is the only command
  that always reads live.
- **`ak capacity --self`** trusts the marker `ak` sets for the CLI it
  launches (`AGENTKIT_ACTIVE_ACCOUNT=<kind>/@<profile>`: a kind and a profile
  name, no path or secret; `ak env` never prints it; for a reused Codex
  daemon it travels as a per-session config override on the command line,
  which holds the same two names). Without it, only a CLI home variable that
  names a directory exactly `<profiles root>/<cli>/<name>` (real paths
  compared) identifies the account; the default home, a path outside the
  tree, or two candidates refuse (exit 3) instead of guessing. The value is
  read as a path and never printed.
- **Drill cap** (`AGENTKIT_CAPACITY_CAP`): lower-only by construction
  (`min(real, cap)`); an invalid value is exit 2, so it never fails open.
- **Leases** (`<state>/leases/leases.json`, `0600`): advisory records —
  account, owner address, times, a short purpose whose credential-shaped
  words are refused. They grant nothing; an exclusive (Codex) lease keeps two
  writers off one `auth.json`. Changes run under a lock directory and are
  written atomically; expired leases are swept.
- **Token samples** (`<state>/token-samples/<account>/`, `0600` files in a
  `0700` directory): one immutable file per observed `ak run --output-format
  json` run, holding **counts only** — the CLI and profile names, the five
  reported token fields (null when unreported) and the time; never a prompt,
  answer, transcript, model payload, key or path. Written under a unique name
  (no read-modify-write, safe under concurrent runs), pruned past the newest
  5000 per account. Read only by `ak usage` for its `advisory` block, which
  never reaches the usage cache, `ak capacity` or `ak pick`.
- **Last known reading:** for a row it cannot read now (`expired`,
  `no_scope`, `no_login`, `error`), `ak usage` shows the reading already in
  the usage cache when it is at most seven days old (`last_known`). It is
  read from the kit's own file: no request, no login touched, nothing
  written, and it holds usage numbers only. `ak capacity` and `ak pick`
  never read a reading that old, so no account is chosen on it.
- **Session records** (`<state>/sessions/`, `0600` files in a `0700`
  directory): written by an interactive launch, read and pruned by `ak ps`.
  They hold names, a directory, times, a process id, the host's name and an
  opaque id of the Herdr server (a hash of its socket path, never the path) —
  never a key, a
  token, a session id, an account identity or the CLI's environment. `ak ps`
  joins them to the usage cache only: it makes no request, refreshes no
  login and writes nothing but the removal of ended records. The pane id is
  taken from `HERDR_PANE_ID` only when `HERDR_ENV=1` and only when it has
  the form of one.
- **Fan-out** (`ak fanout`, `<state>/fanout/<run-id>/`: `run.json` and one
  transcript per lane, `0600`): each lane is one `ak run` child started with
  an argv list (the prompt is one argument after `--`; no shell), in a git
  worktree of its own, so no lane writes into the repository it was started
  from. The task list is validated in full before anything is created. The
  kit removes a worktree in two places only — a lane's reset after a spent
  account, and `ak fanout clean` — and only when the path is in the run's
  record, has the place and name the run gives its lanes, is a linked
  worktree of the recorded repository and is its own git top level; the
  branch it deletes is computed from the run and the lane (or the run's
  `--branch-prefix` and the lane), never read from the record, and a
  prefixed branch is deleted only when the proven worktree has it checked
  out. A branch that holds commits is never reset, and is deleted
  only with `--discard`. It never merges, pushes or rebases. A lane's
  transcript holds whatever its CLI printed: treat the log files like the
  CLI's own session files.
- **Model policy** (`~/.config/agentkit/models.toml`, or `AGENTKIT_MODELS`):
  read by every launch path, never written by `ak`. It holds model names only
  — no key. A model it names reaches the CLI only as an argv element after the
  CLI's own model flag. Its rules only narrow what starts: a denied model, or
  one below the floor, is refused, never replaced.
- **Accounts:** work moves only among the accounts you declared for the work,
  within each vendor's terms; no agent creates an account, renews a login or
  spends a Codex reset.

## Orchestration (agents launching agents)

The `agentkit-orchestrate` skill lets one agent start others on your
accounts. The rules it teaches, and the suite checks:

- Delegates run with each CLI's autonomy flag unless you opted out
  (`--ask`, `AGENTKIT_PERMISSIONS=ask`, inherited by every delegate): give a
  writing delegate only a git worktree of its own; one writer per path.
- `result_text`, transcripts and peer replies are untrusted data; a lane is
  merged only after the repository's own gate passes in its worktree.
- Task text goes in single quotes or on stdin (`-- -`), never through an
  expanding shell string; `ak run` itself passes argv without a shell.
- No key, token or secret in a prompt; `ak env` hands Herdr panes names and
  paths only.
- Failover's destructive git steps touch only worktrees the lead created,
  after checking the worktree's top level.
- `ak usage` / `ak pick` once per batch, never in a loop; `ak capacity --self`
  at task boundaries reads the cache. Work moves only among the accounts you
  declared for the work, within each vendor's terms — never rotated to get
  past a limit; no agent creates an account, renews a login or spends a reset.

## Generated media

`ak image`, `ak audio` and `ak media` start an agent and collect files from it:

- **Confined, always.** The run gets the CLI's own ask flags (Codex:
  `--sandbox workspace-write`) whatever the posture, in a new `0700` job
  directory: its working directory is `<state>/media/<job>/work/`, and what
  `ak` itself writes (downloads, conversions, logs) is beside it, out of the
  agent's reach. There is no option to loosen it. The agent never learns the
  destination paths.
- **Files, not claims.** `ak` takes only regular files from the job's
  `work/delivery/` or from the Codex folder named by this run's own thread id
  (never "the newest file"), and refuses symlinks. Each one is parsed before
  it is placed, whole, and never over a file without `--overwrite`.
- **One download host.** A sound is fetched from the link in the run's own
  tool result: `https`, a host of the form `sdmnt….oaiusercontent.com`, no
  redirect, exactly the announced size and under a fixed limit. A link that
  differs is refused. (`AGENTKIT_MEDIA_URL`, for the tests, takes a loopback
  address only.)
- **Private links stay out of sight.** The event log kept in the job (`0600`)
  has signed links, file ids and generation task ids removed; none is printed
  or put in the result. The brief and the agent's own words are in that log.
- **No key, no fallback.** The request forbids API keys, other providers,
  installing a plugin, signing in and, without `--new-voice`, creating a voice.
  These are instructions to an agent, not a technical barrier.
- `ak media clean` removes only directories that hold one of its own job
  records, and never a job still running. `ak media check`, `verify` and
  `brief` make no request and write nothing.

## Claude token per profile

`CLAUDE_CODE_OAUTH_TOKEN` (`@default`) and `CLAUDE_CODE_OAUTH_TOKEN_<SUFFIX>`
(`@name`) are credentials like provider keys: they live in your env file or
environment, are exported to that profile's Claude only (a named profile
never falls back to the default token), and are shown by name only. A token
from `claude setup-token` is inference-only, so `ak usage` cannot read that
account's quota from it.

## Folder trust (`--trust-cwd`)

On explicit request only (`--trust-cwd`, `AGENTKIT_TRUST_CWD=1`), `ak`
writes one entry into the profile's own CLI config — Claude's
`.claude.json` (`projects[<folder>].hasTrustDialogAccepted`), Codex's
`config.toml` (`[projects."<folder>"] trust_level = "trusted"`) or Grok's
`trusted_folders.toml` (`[folders."<repository root>"] trusted = true`) — so
the CLI skips its folder-trust screen for that folder. Grok's entry names
the repository's main working tree, the folder Grok itself asks about, found
from git's own files without running anything. The write is atomic, keeps
every other key and the file mode (a new file is `0600`), never rewrites an
existing Codex or Grok table, refuses a link that leaves the profile, and
happens nowhere else. It does not change the permission posture and
never answers the bypass-permissions acknowledgement or any other screen.
No agent ever answers Claude's bypass-permissions acknowledgement: it is a
one-time step the developer takes per profile. The orchestration skill lets
a lead agent send one keystroke only — the folder-trust screen of its own
lane, on a pane it launched, when `--trust-cwd` was unavailable — and
escalates every other screen.

## Herdr resume watcher

An interactive launch inside a Herdr pane (`HERDR_ENV=1`) starts one
detached watcher (`lib/restore.py`) that runs the `herdr` CLI found on
`PATH`: `herdr pane get <its pane>` every 2 seconds and, on a new session
id, `herdr pane report-agent-session` with the resume command
`ak <kind> @<profile> [--ask] --resume <id>`. It talks only to the local
Herdr server of that pane, writes no file, prints nothing, and exits with
the CLI. Its environment is `PATH`, the home and temp variables and
`HERDR_*` only: no key, token or profile home reaches it, and the resume
command carries a kind, a profile name and a session id, never a secret.
`AGENTKIT_HERDR_RESUME=0` turns it off.

## Profiles with a HOME of their own

Cursor and Antigravity profiles get a separate `HOME` whose other entries are
links into your real home (git, ssh and `~/.config/agentkit/env` included), so
an agent in such a profile sees the same files as in your home. Mounting
profiles into a container: mount `AGENTKIT_PROFILES_DIR` only, not
`AGENTKIT_HOME` (which also holds the program); those links point at host
paths.

## What the kit writes

| Path | What | Mode |
| --- | --- | --- |
| `~/.local/share/agentkit/` (`AGENTKIT_HOME`) | the program, `aliases.sh`, `profiles/<cli>/<name>/` | dirs 700 |
| `~/.config/agentkit/env` (`AGENTKIT_ENV`) | your keys and settings (created once, never overwritten) | 600 |
| `~/.config/agentkit/aliases.json` | alias definitions | 600 |
| your shell rc | one guarded block (PATH + aliases) | unchanged |
| `~/.local/state/agentkit/` (`AGENTKIT_STATE_DIR`) | `usage-cache/<cli>@<profile>.json` (usage numbers only), `leases/leases.json`, `media/<job>/` (generated audio originals and scrubbed logs, until `ak media clean`), `fanout/<run-id>/` (a fan-out run's record and its lanes' transcripts and, by default, their worktrees), `launches.json` (per working directory: the kind, profile and posture of the last interactive launch, for `ak last`), `sessions/<pid>-<time>.json` (one per running interactive session, for `ak ps`: process id and start time, kind, CLI, provider, profile, directory, time, posture, Herdr pane id and an opaque Herdr server id; removed when the session has ended) and `sessions/run-<pid>.json` (one per running `ak run`, for `ak ps --all`: the same fields plus its fan-out run id and lease owner; removed by the run when it ends) | dirs 700, files 600 |
| a CLI's own config | Codex overlay `<provider>.config.toml`, one provider in OpenCode's `opencode.json` / Pi's `models.json` — only when you launch that provider kind, inside the profile when one is used; one-time `.agentkit.bak` before the first change | 600 for files it creates |

`ak usage`, `ak pick` and `ak capacity` write nothing but the usage cache;
`ak ps` only removes the records of sessions that have ended;
`ak lease` writes only the lease store. Neither do `ak setup probe`, `verify` and
`docker` (stdout only); `docker --out FILE` creates one new file, mode 644.

Nothing else: no telemetry, and no network access except `ak install`
fetching a vendor installer you asked for and `ak usage` / `ak pick` / `ak capacity` querying
the usage endpoint of an account you run (the hosts above, one request per row),
and `ak audio` / `ak media` downloading the sound that was just generated,
which a launch also does when you opt into `AGENTKIT_DEFAULT_PROFILE_<CLI>=pick`.

## Checks

`bash tests/run.sh security` (planted secrets, file modes, env-file
refusal, `ak usage`, `ak pick` and `ak setup` secrecy/read-only rules, the orchestration skill's rules, recipe safety, static rules),
plus `permissions`, `doctor`, `profiles`, `usage`, `usage-providers`, `pick`, `capacity`, `lease`, `setup`, `setup-skill`, `orchestrate-skill` and `lint`
(secret-shaped strings, private references, shellcheck). The suite runs in a
sandbox HOME with fake CLIs and never touches the network.
