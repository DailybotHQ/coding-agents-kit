# Media from a script

Text mode prints one path per line, `--json` one object; progress goes to
stderr. The exit code is 0 only when every file asked for is in place.

```bash
ak image -o og.png --skip-existing --timeout 600 -- "A quiet harbour, flat illustration, no text"
ak image -o og.png --pick --failover 1 --json --prompt-file brief.md
ak media verify og.png
```

## The batch file

```json
{"jobs": [
  {"id": "hero", "media": "image", "prompt": "A lighthouse at dusk", "out": "art/hero.png", "aspect": "16:9"},
  {"id": "door", "media": "audio", "prompt": "One knock on wood", "out": "snd/door.mp3", "type": "sfx", "seconds": 1.5},
  {"id": "hello", "media": "audio", "say": "Hello.", "out": "snd/hello.mp3", "profile": "@work"}
]}
```

Keys: `id`, `media` (`image`, `audio`, `any`), `prompt`, `out` (a file or a
list), `ref`, `count`, `aspect`, `transparent`, `type`, `say`, `seconds`,
`voice`, `lang`, `profile`, `timeout`. Any other key is an error; creating a
voice is not possible from a batch. Paths are relative to where you run it.

```bash
ak media batch media.json --max-parallel 2 --pick --skip-existing --json
```

Jobs run one at a time unless `--max-parallel` (up to 4) says otherwise. A
failed job does not stop the others. The result is `media-batch-v1`: one
`media-v1` object per job.

## Notes

- A scheduled job runs as a user who is logged in to that Codex account.
- On Windows, call the core from a program: `py -3 <install>\lib\ak.py image …`.
- `ak media clean --older-than 7` removes finished jobs (audio originals,
  logs) from the state directory.
