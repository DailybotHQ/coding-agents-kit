# Accounts that can generate

| | Image | Audio |
| --- | --- | --- |
| Which kind | `codex` only, logged in with ChatGPT | the same |
| Tool | ships with Codex | the Sound plugin (`audiogen`), added per account |
| `ak media check` | `ready` once logged in | `ready` when the plugin is on this machine, else `unknown` |

The `codex-*` provider kinds (an API key, a local model) cannot do either.

## Adding audio to an account

Every profile has its own Codex home, so a plugin added in one account is
not in the others. The user adds it once per account:

1. Open that account: `ak codex @work`.
2. Type `/plugins`, find **Sound** (audiogen), install it, and leave.
3. `ak media check @work` now says `ready`.

From a shell, the same step is `ak profiles run codex @work -- codex plugin add audiogen@openai-curated-remote`.
The marketplace name was read from a machine that has the plugin; if Codex
does not know it, use `/plugins`.

Do not copy the plugin's folder from one profile to another: the
account also has to be connected to it. Whether an account may use Sound at
all depends on its ChatGPT plan and region; `ak` cannot see that beforehand.

You do not run these steps for the user, and nothing in `ak` does.

## Images fail in one account only

Check `ak media check`, then the login: `ak profiles`. An account logged in
with an API key instead of ChatGPT has no built-in image tool.
