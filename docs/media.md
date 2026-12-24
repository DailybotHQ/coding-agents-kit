# Images and audio: `ak image`, `ak audio`, `ak media`

```
ak image [codex] [@profile] [-o FILE|DIR/]... [--ref FILE]... [--count N] [--aspect W:H] [--transparent] [options] -- "<brief>"
ak audio [codex] [@profile] [-o FILE|DIR/]... [--type sfx|music|speech] [--say TEXT] [--seconds N] [--voice NAME] [--new-voice] [--lang CODE] [options] -- "<brief>"
ak media [codex] [@profile] [-o FILE|DIR/]... [any of the above] [options] -- "<brief>"
ak media check | batch | brief | verify | clean
```

A coding agent that can generate media does it with its own login; `ak`
makes that usable from another agent or from a script. Today that agent is
Codex.

```bash
ak image -o hero.png --aspect 16:9 -- "A lighthouse at dusk, flat illustration, no text"
ak audio @work -o ding.mp3 --type sfx --seconds 2 -- "One soft bell, close and dry"
ak media -o cover.png -o theme.mp3 -- "A cover and a 20-second theme for a podcast about the sea"
```

## Why not just `ak run codex -- "make an image"`?

You can, and for an image it often works. The wrapper adds what a script
needs and a prompt cannot give:

| | `ak run codex` | `ak image` / `ak audio` |
| --- | --- | --- |
| where the file ends up | wherever the agent says it put it | exactly at `-o`, never over a file without `--overwrite` |
| did it work? | the agent's words | the file, parsed: format, size, length, sha256 |
| audio | generated, but headless Codex has no way to save it (codex-cli 0.180.0) | downloaded from the run's own result, with the size checked |
| permissions | autonomous by default | always confined to a private folder |
| a run that dies half way | lost | what was finished is still collected |

## Which account: `ak media check`

`ak media check [--json]` lists every Codex account with `ready`,
`not_ready` or `unknown` for images and audio, the reason and the fix
([`media-accounts-v1`](schema/media-accounts-v1.json)). It reads local files
only. An account that is not ready is refused before anything is spent;
`unknown` is tried, with a warning. `--pick` chooses among the ready ones.

**Images** need a Codex account logged in with ChatGPT; the tool ships with
Codex. **Audio** also needs the Sound plugin (`audiogen`) in that account.
Every profile has its own Codex home, so it is added once per profile:

1. `ak codex @work`, then `/plugins`, and install **Sound** (audiogen);
   or, from a shell, `ak profiles run codex @work -- codex plugin add audiogen@openai-curated-remote`.
2. `ak media check @work`.

The marketplace name in the shell form was read from an installed copy; when
Codex does not know it, use `/plugins`. Copying the plugin's folder between
profiles is not enough: the account itself has to be connected. `ak` never
installs a plugin or signs in for you. Whether an account may use Sound
depends on its plan and region, which only a real request shows.

## Options

| Option | Meaning |
| --- | --- |
| `-o FILE` | the destination, once per file; the extension is the format: `png jpg webp`, `mp3 wav m4a ogg opus flac`. `-o DIR/` names the files itself; without `-o`, the current directory |
| `--count N` | N images from one brief (up to 8): `x.png` becomes `x-1.png`, `x-2.png` … |
| `--ref FILE` | a reference or the image to edit (PNG, JPEG, WebP; up to 8) |
| `--aspect W:H` or `WxH` | the proportion or size to aim for; the result says the real one |
| `--transparent` | ask for a transparent background |
| `--type` | `sfx`, `music` (instrumental) or `speech` |
| `--say TEXT` | the exact words to speak; the brief, now optional, describes the delivery |
| `--seconds N` | the length to aim for, up to 180 |
| `--voice NAME`, `--lang CODE` | a catalog or saved voice, and the language |
| `--new-voice` | allow the agent to create and save **one** voice in the account. Without it a request that would need one is `blocked` |
| `--overwrite`, `--skip-existing` | replace existing files; or keep the valid ones and make only what is missing |
| `--prompt-file FILE`, `-- -` | the brief from a file, or from stdin |
| `--timeout SECONDS` | default 900 for images, 1500 with audio; `0` = none |
| `--keep` | keep the job directory of a finished image |
| `--json` | one [`media-v1`](schema/media-v1.json) object |
| `--pick`, `--failover`, `--owner`, `--exclude`, `--only`, `--model`, `--class` | as in [`ak run`](run.md). `--failover` moves on only from an account where the run never started: once an agent has started, a generation may be spent |

`.png` and `.wav` need nothing else; every other format is converted with
`ffmpeg`, and its absence is reported before the run starts (exit 3).

With `ak media`, the names decide what is made. Without `-o` the agent reads
the brief and decides.

## The result

Text mode prints one path per line on stdout and everything else on stderr.

```json
{"schema": "media-v1", "interface": 1, "media": "image", "status": "complete", "kind": "codex", "profile": "@default",
 "exit": 0, "duration_s": 51.6, "files": [{"path": "/repo/fox.png", "mime": "image/png", "bytes": 1164724, "sha256": "3016bd63…",
 "type": "image", "format": "png", "width": 1672, "height": 941, "duration_s": null}],
 "notes": ["…"], "job_dir": null, "session_id": "…", "tokens": {"input": 84365, "output": 312, "…": null}}
```

`status` comes from the files, not from the agent: `complete`, `partial`,
`blocked` (nothing, and the agent said a tool refused or is missing),
`failed`, `exists`. Exit codes are [`ak run`'s](run.md#exit-codes); 0 means
every file asked for is in place and whole. Nothing is retried, because a
generation may already have been spent. `ak` proves a file is a complete
PNG, not that the picture is right: look at it.

`tokens` are the agent's; the generation counts against the account's own
image and sound limits, which Codex does not report here.

## Many files: `ak media batch`

```bash
ak media batch media.json --max-parallel 2 --skip-existing --json
```

```json
{"jobs": [
  {"id": "hero", "media": "image", "prompt": "A lighthouse at dusk", "out": "art/hero.png", "aspect": "16:9"},
  {"id": "hello", "media": "audio", "say": "Hello.", "out": "snd/hello.mp3", "profile": "@work"}
]}
```

Keys: `id media prompt out ref count aspect transparent type say seconds
voice lang profile timeout`; up to 32 jobs. The whole file is checked before
the first job. Jobs run one after another by default (`--max-parallel`, up
to 4), one failure does not stop the rest, and a second run with
`--skip-existing` makes only what is missing. Result:
[`media-batch-v1`](schema/media-batch-v1.json).

## Asking a Codex agent that is already open

`ak media brief image|audio|any -o /abs/file -- "<brief>"` prints the request
to send to an agent in another pane (for example with herdr-peers), and
starts nothing. The text is under 15,000 bytes. The agent answers with one
line:

```json
{"status": "complete", "files": [{"path": "/abs/file.png", "format": "png", "bytes": 1164724, "sha256": "…"}], "notes": ["…"]}
```

`status` is `complete`, `partial`, `blocked` or `failed`. It is a claim: run
`ak media verify /abs/file.png [--json]`, which exits 0 only when every file
is what its name says. The path must be one that agent may write (a sandboxed
Codex writes in its own workspace only). For sound prefer `ak audio`: an open
Codex often cannot save a clip.

## How it works

1. A private job directory is created under `~/.local/state/agentkit/media/`.
2. `ak run`'s own path starts `codex exec --json --sandbox workspace-write`
   there with the brief and fixed rules: the built-in tools only, that many
   generations, no retry, no new voice.
3. The agent can write only in the job's `work/` folder. Images are taken from
   `work/delivery/`, or from the folder
   Codex keeps for that very session. Sounds are taken from the tool result
   in the run's event stream and downloaded.
4. Each file is parsed, converted if needed, and moved into place whole.

A finished image leaves no job behind. A job with audio stays: it has the
original WAV and the `.dat` file that continues a clip. `ak media clean
[--older-than DAYS]` removes finished jobs (default: over 7 days). What is
kept and what is removed from the log is in [Security](SECURITY.md#generated-media).

Checked against codex-cli 0.180.0. Codex's event stream and its file host
are not a public contract: if a new Codex changes them, audio ends as
`failed` with the reason in `notes`.
