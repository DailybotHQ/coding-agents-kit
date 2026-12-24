# Testing guide

One entry point: `bash tests/run.sh [scope...]`. With no scope it runs every
scope except `live`. It prints one line per check (`ok   …`, `FAIL …`,
`skip …`) and ends with `passed: N  failed: N  skipped: N`; it exits 0 only
when nothing failed.

## What the suite guarantees

- **Sandbox HOME.** The runner exports `HOME` to a fresh directory under
  `$TMPDIR` before anything runs, and every command the checks start runs
  under `env -i` with that HOME. A final `guard` check proves the real HOME
  gained no `~/.local/share/agentkit`, `~/.config/agentkit` or rc block.
- **Fakes, never real CLIs.** `tests/fakes/{claude,codex,agent,opencode,pi,cline,grok}`
  record their argv (one `ARG=` line per argument, boundaries kept), working
  directory and the isolation variables, and can emulate each CLI's headless
  JSON shape (`FAKE_MODE=headless`). Their knobs are documented at the top of
  `tests/fakes/_fake.sh`. The suite's `PATH` is the box's fakes, a link to the
  python3 under test, and `/usr/bin:/bin` — never Homebrew or `~/.local/bin`.
- **No network, no installs.** Installer checks run with fake `curl`/`npm`.
- **No secret values.** Checks plant fake key values and assert they never
  appear in kit output or files; fakes print `(set)` for secret variables
  unless a key-routing check asks for the value.

## Scope map

| Surface you touched | Scope(s) to run |
| --- | --- |
| `tests/` (runner, fakes, helpers) | `harness`, `lint` |
| `providers.toml`, `lib/kinds.py`, `lib/writers.py`, `lib/tomlmini.py` | `kinds`, `dispatch`, `permissions` |
| `bin/ak`, `bin/agentkit`, `lib/common.sh`, `lib/ak.py`, `lib/launch.py`, `lib/common.py` | `dispatch`, `permissions`, `profiles` |
| `lib/profiles.py` | `profiles` (+ `doctor`, `run`) |
| permission posture (`--ask`, `--auto`, `AGENTKIT_PERMISSIONS`, `box_posture`) | `permissions` |
| `ak fanout` (`lib/fanout.py`, `docs/schema/fanout-v1.json`) | `fanout` (the task list and its refusals before any side effect, a worktree and a branch per lane, accounts and leases through `ak run --pick`, an exclusive account one lane at a time, parallelism, the opt-out in every lane, `fanout-v1`, the run record; lane failover with a reset worktree, cancellation, `ak fanout clean`; a throwaway git repository in the sandbox; the removal guards bash free in `tests/py/fanout_checks.py`), `run` (the lane engine), `lease`, `security` |
| `ak image`, `ak audio`, `ak media` (`lib/media.py`, `[clis.<cli>.media]` in `providers.toml`, `docs/schema/media-*.json`), `skills/agentkit-media/` | `media` (parsers, download rules, redaction and grammar in `tests/py/media_checks.py`; the launcher against a codex fake that generates media, `tests/py/fake_media.py`, and a loopback file host; the skill's form and every command it teaches), `security` |
| `ak env` (`lib/envcmd.py`), `ak doctor` (`lib/doctor.py`), `docs/schema/doctor-v1.json` | `doctor` |
| `ak run` (`lib/run.py`, the envelope schema `docs/schema/run-envelope-v1.json`, also pinned by `contract`), including `--pick`, `--failover`, `--fallback` and `--owner` (the choice through `pick.select`, the two triggers, the workspace rule, the lease; two fake accounts against the loopback usage endpoint, `FAKE_FAIL_FOR` and `FAKE_WRITE` in `tests/fakes/_fake.sh`) | `run` (+ `pick`, `lease` for the shared choice and the lease store; the full suite for a change to the envelope) |
| `ak setup` (`lib/setup.py`, `docs/schema/setup-*.json`, checks in `tests/py/setup_checks.py`) | `setup` (probe, verify, docker on simulated Linux, macOS, Windows, WSL, musl and container hosts), `security` |
| `skills/agentkit-setup/` (`tests/py/skill_checks.py agentkit-setup`, `tests/py/skill_scenarios.py`) | `setup-skill` (form, marketplace rules, consent gates, and the documented flows run in sandboxes), `skill` |
| `skills/agentkit-orchestrate/` (`tests/py/skill_checks.py agentkit-orchestrate`, the scenarios in `tests/py/orchestrate_scenarios.py`) | `orchestrate-skill` (form, marketplace rules, the real `ak pick` grammar of every line, safety rules, `ak --skill orchestrate`, and the taught loop run against fake accounts), `skill` |
| the container recipes (`ak setup docker`) | `setup`; the opt-in `setup-docker-live` builds one with a real Docker (`AGENTKIT_TEST_LIVE=1`) |
| `ak usage` (`lib/usage.py`, `docs/schema/usage-v1.json`, the usage tables of `providers.toml`, checks in `tests/py/usage_checks.py`) | `usage` (pipeline, rendering, the launcher), `usage-providers` (one adapter at a time, the end-to-end layout; `tests/py/usage_provider_checks.py`), `kinds` (the tables), `security` (secrecy, read-only, loopback-only) |
| Default profile per CLI (`AGENTKIT_DEFAULT_PROFILE_<CLI>`: `lib/profiles.py`, `lib/launch.py`, the marks in `lib/usage.py` / `lib/pick.py`, the doctor's stranded-login problem; checks in `tests/py/default_profile_checks.py`) | `profiles` (precedence, `ak run` / `ak env`, the env-file key, the schemas, the `pick` fallback and the doctor on fixtures) |
| `ak pick` (`lib/pick.py`, `docs/schema/pick-v1.json`, the policy checks in `tests/py/pick_checks.py`) | `pick` (the policy on fixture rows, the grammar, `pick-v1`, and the real launcher against the fake usage endpoint), `usage` (the shared row pipeline), `security` |
| `ak capacity`, the usage cache, the drill cap (`lib/capacity.py`, `lib/state.py`, `docs/schema/capacity-v1.json`, checks in `tests/py/capacity_checks.py`) | `capacity` (verdicts, thresholds, cap, cache, `--self` from inside a real launch, the launcher against the fake usage endpoint), `pick`, `usage` |
| `ak lease`, `ak pick --owner` (`lib/lease.py`, `docs/schema/leases-v1.json`, the `lease` key in `providers.toml`) | `lease` (grammar, exclusivity, release by owner, `leases-v1`, `pick --owner` over real rows), `capacity` (the store's rules in `capacity_checks.py`), `kinds` |
| `install.sh`, `install.ps1`, `win/`, `lib/env.template`, `ak install` (`lib/installer.py`, verification checks in `tests/py/install_checks.py`) | `install` (+ `kinds` for the install data in `providers.toml`) |
| `ak run` token metering (`lib/run.py` envelope, the `run.tokens` tables in `providers.toml`, `lib/state.py` samples, `docs/run.md`) | `run` (envelope contract, per-CLI extraction, null-never-imputed, aggregation), `usage` (the `advisory` sums, coverage, the writer, the cache boundary: capacity and pick never see `advisory`) |
| `ak update` (`lib/update.py`, `docs/schema/update-v1.json`, the `install.latest` tables in `providers.toml`) | `update` (discovery, verification, shadowed installs, take-over of vendor links, the re-pin and its rollback, `update-v1`; runs through the installed copy so the write-back lands in the sandbox), `install` (the shared channels), `kinds` (the `latest` validation) |
| Omarchy (`lib/omarchy.py`; its hooks in `ak.py`, `doctor`, `installer`, `update`) | `omarchy` (a fake os-release, account dispatchers and `omarchy-agent-account-home`: `@default` as the selected account, the doctor section, `doctor --json` unchanged; `tests/py/omarchy_checks.py`: pacman-owned CLIs, the npm-prefix refusal, Qwen's JSON array, the OpenCode `npm` field) |
| Qwen Code and the local model kinds (`[clis.qwen]`, `providers.local`, the `*-local` kinds) | `local` (routing variables, placeholder key, writers, `ak run` over Qwen's array), `permissions` (autonomy and ask flags), `kinds` (the contract) |
| The model policy (`lib/models.py`, the `--model` / `--class` resolution in `lib/launch.py`, `lib/run.py`, `lib/pick.py`, `lib/fanout.py`; checks in `tests/py/models_checks.py`) | `dispatch` (the file, the order, deny and floor, CLIs without a model flag, interactive launches), `run`, `pick-kinds`, `fanout` (the other launch paths) |
| `ak alias` (`lib/aliases.py`), the rc block, the `classic` preset | `aliases` |
| `skills/agentkit/` | `skill` |
| `ak profiles hooks` (`lib/hooks.py`) | `hooks` |
| Herdr resume and `ak last` (`lib/restore.py`, `lib/last.py`, the launch hook in `lib/launch.py`, checks in `tests/py/restore_checks.py`, the fake `tests/fakes-host/herdr/herdr`) | `restore` (+ `dispatch`, `security`) |
| Session records and `ak ps` (`lib/sessions.py`, the record call in `lib/launch.py`, `docs/schema/sessions-v1.json`; checks in `tests/py/sessions_checks.py`) | `sessions` (what a record holds, one file per launch, modes, what does not record, the unchanged launch, the rule that ends a record; `ak ps`: live sessions only, pruning, one per Herdr pane, the cache-only capacity join, `sessions-v1`, no vendor request), `dispatch`, `permissions`, `profiles` (the launch path), `security` (private files, no key) |
| anything that prints, logs or writes | `security` |
| the frozen interface (grammar, env prefix, outputs) | `contract` |
| `scripts/check-public-hygiene.sh`, `.public-hygiene-allow`, any tracked file | `hygiene` (and the CI job `public hygiene`: `bash scripts/check-public-hygiene.sh`) |
| repository meta (README sections, CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, `.github/`, release workflow) | `oss` |
| a shared module or several surfaces | the full suite |

`ak usage` is tested against a loopback fake endpoint (`tests/py/fake_usage_server.py`),
never the network. Its pipeline and adapter checks are bash-free python
(`python3 tests/py/usage_checks.py`, `python3 tests/py/usage_provider_checks.py`,
`python3 tests/py/pick_checks.py`, `python3 tests/py/capacity_checks.py`),
so the Windows CI job runs them natively; the scopes fold their `ok`/`FAIL` lines in.

`live` runs a real CLI and is never part of the default run: it reports
`unavailable` unless `AGENTKIT_TEST_LIVE=1` is set, because a real CLI reads
your real login and writes sessions into your real HOME.

`harness-selftest` is internal: the `harness` scope runs it to prove the
runner reports failures correctly; never run it on its own.

## Scoped runs, consumers and fallback

Every command runs from the repository root with bash and python3 >= 3.9;
no other tool version changes flag behaviour.

- **Scoped invocation.** Name one or more scopes; there is no per-file or
  name filter, the scope *is* the unit. Examples from this repository:
  - `bash tests/run.sh oss` → ends `passed: 73  failed: 0  skipped: 0`
    (under a second).
  - `bash tests/run.sh dispatch profiles` → `passed: 226  failed: 0
    skipped: 0`.
  - `bash tests/run.sh run` → `passed: 71 …` (about 15 s; the slowest
    scope, it exercises timeouts).
  An unknown scope exits 2 with the list of valid scopes. Every run ends
  with the `guard` check, so a correct run always shows
  `ok   the real HOME gained no agentkit path or rc block`.
- **Lint.** `bash tests/run.sh lint` covers both languages. shellcheck can
  be scoped to files (`shellcheck -S warning lib/common.sh`); python
  checking is a project-wide compile of `lib/*.py`, so there is no
  scoped form for it. There is no formatter or type-checker.
- **Source-to-test mapping.** The scope map above is the rule: find the
  changed path in the left column and run its scopes.
- **Dependent consumers.** There is no affected-tests tool. `lib/common.py`,
  `lib/common.sh`, `lib/ak.py` and `bin/ak` are imported or run by every
  command, so a change there widens to the full suite. Any other
  `lib/*.py` module: `grep -n "import <module>\|from <module>" lib/*.py`
  lists its consumers; add their scopes.
- **Blind spots.** Kinds are data: a `providers.toml` change alters the
  argv of every launch even though no python changed, so it always runs
  `kinds`, `dispatch` and `permissions`. Templates in `lib/env.template`
  and the bundled skill are read at run time. The fakes in `tests/fakes/`
  emulate the vendor CLIs and can drift from the real CLIs; only the opt-in
  `live` scope sees a real CLI.
- **Escalation.** The full suite is mandatory for a change to the interface 1
  outputs (`ak doctor --json`, `ak env`, `ak run`), `docs/schema/`, the
  launcher (`bin/`, `lib/common.*`), `tests/run.sh` or `tests/lib.sh`, the
  CI workflows, and any release (`VERSION`).
- **Fallback.** When a scope cannot be derived with confidence, run
  `bash tests/run.sh`; it takes a few minutes (about four on a laptop,
  one to two in CI).

## Testing posture

- **Layers.** One layer, in `tests/scopes/<scope>.sh`. Each check drives
  the real launcher end to end inside a sandbox HOME, with fake CLIs at the
  vendor boundary. `tests/py/` holds helper checks that a scope calls. There
  is no separate unit tree, and the guide does not propose one.
- **Seams.** The tested seams are interface 1 (the JSON schema and exit
  codes), the argv each CLI receives, the environment each profile gets,
  and the files the installer and the hooks write. A change to a seam adds
  or updates a check in that seam's scope.
- **Fixtures.** Fixtures are deterministic: fakes record their input, and
  planted key values are visibly fake. Assertions name the observable
  behaviour (argv, file mode, an output line), never internal calls.

## Interpreters and tools

- `AK_TEST_PYTHON=/path/to/python3` runs the suite under another interpreter.
  The kit supports python3 >= 3.9; `lint` compiles `lib/*.py` with a 3.9 when
  one is on the machine, and CI runs the whole suite under 3.9.
- `shellcheck` is used when installed (`lint` reports `skip` otherwise); the
  release gate requires it: `shellcheck -S warning bin/* lib/*.sh install.sh tests/run.sh`.

## CI

`.github/workflows/ci.yml` runs the full suite on ubuntu and macOS, again
under python 3.9, and a Windows job that parses every PowerShell file and runs
the python core natively (`ak --version`, `ak doctor --json`). The Windows job
also runs the bash-free checks of `ak usage` (`tests/py/usage_checks.py`,
`tests/py/usage_provider_checks.py`) and a smoke of `ak.cmd usage --json`
against the loopback fake endpoint of `tests/py/fake_usage_server.py`, so
Windows evidence is native, not inferred. `ak setup` follows the same rule
(`tests/py/setup_checks.py` plus a PowerShell smoke of `ak.cmd setup probe` and
`setup verify` against a temp install), and a `docker recipe builds` job runs the
opt-in `setup-docker-live` scope: it renders the Dockerfile for the published
tag and digest, builds it and runs `ak doctor` in the image.

## Writing a check

Add it to the scope file in `tests/scopes/<scope>.sh` (a function named
`scope_<scope>`), using the helpers in `tests/lib.sh`: `box_new` for an
isolated world, `ak` / `ak_split` to run the kit inside it, and
`check` / `expect_eq` / `expect_line` / `expect_has` / `expect_lacks`.
Every launch adds the CLI's autonomy flag by default, so a scope that pins
exact argv grammar calls `box_posture ask` after `box_new` (the box then runs
every command with `AGENTKIT_PERMISSIONS=ask`); the `permissions` scope owns
the default and the opt-out.
