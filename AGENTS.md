# AGENTS.md — coding-agents-kit

Entry point for AI agents working **on** this repository.

## Purpose

Install and launch every terminal coding agent with one command surface: `ak <kind> [@profile]`. Canonical kinds (claude, codex, cursor, opencode, pi, cline, grok, antigravity, qwen) plus provider variants (glm, azure, xai, local), multiple accounts per CLI through profiles, the same session flags everywhere, headless runs (`ak run`) and a doctor. Autonomy by default (each CLI's own flag), with an opt-out that always wins: `--ask` or `AGENTKIT_PERMISSIONS=ask`. API keys never land in config files.

## Command / skill

agentkit (alias ak); skills agentkit, agentkit-setup, agentkit-orchestrate, agentkit-media

## Layout

| Path | What |
| --- | --- |
| `bin/ak`, `bin/agentkit` | one byte-identical bash launcher: sources the env file, exec's the python core |
| `lib/ak.py` + `lib/*.py` | the python3 stdlib core: `launch` (dispatcher), `kinds` (+ `tomlmini`, `writers`), `profiles`, `run`, `envcmd`, `doctor`, `usage`, `pick` (`ak pick`, the account-selection policy over the usage rows), `capacity` (`ak capacity`, one account's room and verdict, pick's arithmetic), `state` (the machine state dir: usage cache, atomic 0600 writes), `lease` (`ak lease`, advisory account leases), `setup`, `aliases`, `installer`, `update` (`ak update`, the verified vendor update: discover, install, resolve, re-pin; `docs/update.md`), `sessions` (the record every interactive launch leaves and `ak ps`, the running sessions joined to their account; `docs/ps.md`), `models` (the model policy `models.toml`: `--model` / `--class`, deny and floor, for every launch path; `docs/models.md`), `fanout` (`ak fanout`: N tasks in N git worktrees over the accounts `ak pick` chooses, one `fanout-v1` result; `docs/fanout.md`), `media` (`ak image` / `ak audio` / `ak media`: a confined run that generates, the files collected, verified and placed; `docs/media.md`), `hooks`, `omarchy` (Omarchy detection: its account dispatchers, the selected account as @default, pacman-owned CLIs; `docs/omarchy.md`), `common` |
| `lib/common.sh`, `lib/env.template` | the launcher's shell half; the env file template |
| `providers.toml` | the kinds model as data (CLIs, providers, kinds) — see `docs/kinds.md` |
| `skills/agentkit/` | the bundled skill (`ak --skill`): `SKILL.md` + `references/` (`accounts.md`, `headless.md`, `usage.md`) |
| `skills/agentkit-setup/` | the configurator skill (`ak --skill setup`): `SKILL.md` + `references/`; executable documentation, see `docs/setup.md` |
| `skills/agentkit-orchestrate/` | the orchestration skill (`ak --skill orchestrate`): several agents over several accounts; see `docs/orchestration.md` |
| `skills/agentkit-media/` | the media skill (`ak --skill media`); see `docs/media.md` |
| `install.sh`, `install.ps1`, `win/*.cmd` | installers (POSIX, Windows) and Windows shims |
| `tests/run.sh`, `tests/scopes/`, `tests/fakes/`, `tests/py/` | the suite: sandbox HOME, fake CLIs, one scope per surface |
| `docs/` | user docs, `SECURITY.md`, `TESTING_GUIDE.md`, `schema/doctor-v1.json`, `schema/usage-v1.json`, `schema/pick-v1.json`, `schema/capacity-v1.json`, `schema/leases-v1.json`, `schema/profiles-v1.json`, `schema/setup-probe-v1.json`, `schema/setup-verify-v1.json`, `schema/sessions-v1.json`, `schema/fanout-v1.json`, `schema/media-v1.json`, `schema/media-accounts-v1.json`, `schema/media-batch-v1.json`, `agents.md`, `headless.md`, `media.md`, `ps.md`, `fanout.md`, `models.md`, `accounts.md`, `orchestration.md`, `setup.md`, `usage.md` |
| `scripts/` | maintainer tooling: `check-public-hygiene.sh`, `release.sh`, `update-pins.sh` |
| `.agents/` (+ `.claude`, `.cursor` symlinks) | the agent kit for working on this repo: personas, `dwp-*` delegators, vendored skills, catalog in `.agents/docs/` |

Interface 1 (`ak doctor --json`, `ak env`, `ak run`) is consumed by other tools: a change to it is a breaking change (see `docs/doctor.md`, `docs/run.md`). `ak usage --json` (schema `usage-v1`, `docs/usage.md`), `ak pick --json` (schema `pick-v1`, `docs/usage.md#choosing-an-account`), `ak capacity --json` (schema `capacity-v1`), `ak lease ls --json` (schema `leases-v1`), `ak profiles --json` (schema `profiles-v1`, `docs/profiles.md`), `ak ps --json` (schema `sessions-v1`, `docs/ps.md`), `ak fanout run --json` (schema `fanout-v1`, `docs/fanout.md`), `ak image|audio|media --json` (schemas `media-v1`, `media-accounts-v1`, `media-batch-v1`, `docs/media.md`) and `ak setup probe|verify --json` (schemas `setup-probe-v1`, `setup-verify-v1`, `docs/setup.md`) are additive, separately versioned surfaces; `ak usage`, `ak pick` and `ak capacity` read logins and query vendors (and keep a cache of usage numbers), `ak lease` keeps a lease store, and `ak setup` guides machine changes, so their rules are in `docs/SECURITY.md`.

## Quick commands

| Scope | Command |
| --- | --- |
| Full | `bash tests/run.sh` |
| Scoped | `bash tests/run.sh <scope>` |
| Public hygiene | `bash scripts/check-public-hygiene.sh` |

The test map lives in [`docs/TESTING_GUIDE.md`](docs/TESTING_GUIDE.md).

## Rules

1. English for code, comments and docs; conventional commits.
2. Runtime code depends on bash and the python3 standard library only.
3. Never print, log or write the value of any `*_API_KEY` / `*_TOKEN` variable; refer to variables by name.
4. Never spell a fetch-piped-to-shell install line in a skill file (marketplace rule E005); autonomy flags live only in `providers.toml`, `ak` adds them unless the opt-out is set, and the opt-out always suppresses them (E006); pin every cross-repo install to a tag (W012).
5. Developing is not installing: tests run in a sandbox `HOME`; nothing is installed into the real `$HOME` while developing.
6. Pin every external tool by version (GitHub Actions by commit SHA).
7. This repository is public: no personal paths, private organisation or repository names, internal tooling names or non-public addresses, ever — `scripts/check-public-hygiene.sh` enforces it in CI. Never rewrite published history.
8. Human contributors: [CONTRIBUTING.md](CONTRIBUTING.md). `CLAUDE.md` is a symlink to this file.

## Deep Work Plans

Structured work runs through the installed `deepworkplan` skill (`.agents/skills/deepworkplan/`); plans live in the gitignored `.dwp/`; only the addon registry `.dwp/config.json` is tracked (see the skill's `spec/CONFIG.md`).

DWP standard: 8.0.0 (onboarded 2026-10-08; upgraded 2026-10-09, 2026-10-11, 2026-10-12, 2026-10-13, 2026-10-25, 2026-11-15, 2026-11-16, 2026-11-17, 2026-11-19 and 2026-12-06; skill 8.1.4, vendored 2026-12-06 from tag commit 7543afb, all 194 files verified against the release SHA256SUMS (digest 566f69c5…), no extra files, together with herdr-peers 2.2.1 (tag commit 6b9f17d, all 37 skill files verified against its SHA256SUMS, digest 9855c625…); herdr-peers moved to 2.4.2 on 2026-12-06 (tag commit 5d81761, all 37 skill files verified against its SHA256SUMS, digest 0e7962f5…) and ai-diff-reviewer to 3.4.3 (tag commit c7db647, the skill identical to the release tarball, whose SHA256SUMS digest is ef1c30d3…); upgraded again 2026-12-17: skill 8.1.7 (tag commit c4e92eb, all 194 files verified against the release SHA256SUMS, digest 9f27367e…, no extra files), herdr-peers 2.4.3 (tag commit a24e201, all 37 skill files verified against its SHA256SUMS, digest b083f0fc…) and ai-diff-reviewer 3.4.5 (tag commit 60935be, the skill identical to the release tarball, whose SHA256SUMS digest is a3b50556…); new plans use plan-contract/v8, existing plans keep their recorded generation; the addon registry records herdr-peers v2.4.3, coding-agents-kit v1.8.0 and ai-diff-reviewer v3.4.5)
