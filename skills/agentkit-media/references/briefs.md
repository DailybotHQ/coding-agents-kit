# Writing the brief

Say what must be true of the result, in this order: subject, setting,
style, composition, what to leave out. One idea per file.

## Images

- Text in the picture: quote it exactly and keep it short; say "no text"
  when there should be none.
- `--ref FILE` (up to 8) passes images. Say what each one is for: "the first
  is the character, the second the style". For an edit, say what must stay.
- `--aspect 16:9` or a size to aim for (`1200x630`). The file may come in
  another size with that proportion; crop or resize it yourself if a page
  needs exact pixels.
- `--count N` (up to 8) makes N separate images of one brief.

## Sound effects and music

- `--type sfx`: the source, the distance, the room, the ending ("one knock
  on a wooden door, close, dry, no echo").
- `--type music`: instruments, tempo, mood, how it starts and ends. It is
  instrumental: no lyrics or singing.
- One clip is at most 180 seconds. For a longer piece, make parts and join
  them with `ffmpeg`.
- The WAV and its continuation file stay in the job directory (`job_dir`).

## Speech

- `--say "…"` holds the exact words; the brief then describes the delivery.
- English uses a catalog voice and needs nothing else. For another language
  pass `--lang` and a voice the account already saved, with `--voice NAME`.
- With no suitable voice the result is `blocked`. `--new-voice` lets the
  agent create and save **one** voice: only when the user said yes to that.
- Never ask for the voice of a real person without their consent.
- Speech comes dry. For narration over music, make two clips and mix them.
