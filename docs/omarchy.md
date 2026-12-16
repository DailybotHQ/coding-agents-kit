# Omarchy

[Omarchy](https://omarchy.org) ships every coding agent as a package in its
own repository and manages subscription accounts for Claude, Codex and Grok
itself. `ak` detects Omarchy (`ID=omarchy` in `/etc/os-release`) and agrees
with that setup instead of working around it. `AGENTKIT_OMARCHY=0` turns all
of this off.

## Installing CLIs

On Omarchy the native route is Omarchy's own package — curated, installed
without a password prompt, and kept current by `omarchy update`:

```bash
omarchy install ai cli qwen      # or claude, codex, opencode, grok, cursor-agent, agy
```

`ak install` names that route for every CLI Omarchy packages
(`providers.toml`, `install.omarchy`), and `ak doctor` shows it for each
missing CLI. `ak install`'s own verified channels still work, with one
difference: Omarchy's Node is the system package, whose npm prefix is the
root-owned `/usr`, so an npm-channel install (Codex, OpenCode, Pi, Cline,
Qwen Code) is refused after the download is verified and **before** `npm install` runs, with the Omarchy
command (or, for Cline, which Omarchy does not package:
`npm config set prefix ~/.local`).

## Updating CLIs

A CLI that a pacman package owns is updated by `omarchy update`. `ak update`
skips it, naming the package: an update into `~/.local/bin` would stay
shadowed by `/usr/bin` (Omarchy puts `~/.local/bin` after the system
directories on PATH), and pacman would move it back anyway. A CLI you
installed yourself (in your home) is still `ak update`'s to move.

## Accounts

Omarchy runs `claude`, `codex` and `grok` through account dispatchers in
`~/.local/state/omarchy/agent-accounts/bin` (first on PATH), which point the
CLI's home variable at the account chosen with:

```bash
omarchy agent account list
omarchy agent account use claude work
```

`ak` follows the same choice: for `@default`, when the CLI runs through a
dispatcher and its home variable is unset, `ak` asks Omarchy's own resolver
(`omarchy-agent-account-home`) and uses that account's home — so
`ak claude`, `ak usage`, `ak capacity`, `ak doctor` and `ak ps` all describe
the account a plain `claude` would run as. The primary account keeps the
CLI's own default home, exactly as Omarchy's dispatcher does.

An explicit `CLAUDE_CONFIG_DIR` / `CODEX_HOME` / `GROK_HOME`, and every
named profile (`ak claude @work`), still win: `ak` profiles and Omarchy
accounts are two ways to keep accounts apart, and an `ak` profile is the
one to use when you want several accounts of the same CLI running side by
side, each with its own login.

## doctor

`ak doctor` adds an `## Omarchy` section (text only; `ak doctor --json`,
interface 1, is unchanged): the real CLI behind each dispatcher, the pacman
package that owns it, and the account `@default` runs as.

## Local models

LM Studio and Ollama are one `omarchy install` away on Omarchy, and the
`*-local` kinds point every agent at them — see [Local models](local-models.md).
