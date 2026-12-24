# shellcheck shell=bash
# ak image, ak audio, ak media: the grammar and the parsers (tests/py/media_checks.py),
# then the real launcher against a codex fake that generates media
# (tests/py/fake_media.py) and a loopback file host.

media_ak() {  # media_ak "<what the agent makes>" <ak args...>
  local makes="$1"; shift
  ak_split FAKE_MEDIA="${makes}" FAKE_MEDIA_PY="${ROOT}/tests/py/fake_media.py" FAKE_LOG="${BOX}/log" \
    AGENTKIT_MEDIA_URL="http://127.0.0.1:${MEDIA_PORT}" -- "$@"
}

scope_media() {
  local status jobs w pid out _
  py_checks media_checks.py "${ROOT}"
  py_checks skill_checks.py "${ROOT}" agentkit-media
  box_new media codex claude
  ak_split -- --skill media
  check "media-skill: ak --skill media prints SKILL.md byte for byte" cmp -s "${BOX}/out" "${ROOT}/skills/agentkit-media/SKILL.md"
  w="${BOX}/work"; jobs="${BOX}/home/.local/state/agentkit/media"
  local schemas="${ROOT}/docs/schema"
  mkdir -p "${BOX}/home/.codex/plugins/cache/m/audiogen/1/skills/generate-audio"
  printf '{"tokens":{}}' > "${BOX}/home/.codex/auth.json"
  : > "${BOX}/home/.codex/plugins/cache/m/audiogen/1/skills/generate-audio/SKILL.md"
  "${AK_PY}" "${ROOT}/tests/py/fake_media_server.py" "${BOX}/mport" "${BOX}/requests" >/dev/null 2>&1 &
  pid=$!
  for _ in $(seq 1 240); do [[ -s "${BOX}/mport" ]] && break; sleep 0.25; done
  MEDIA_PORT="$(cat "${BOX}/mport" 2>/dev/null)"
  [[ -n "${MEDIA_PORT}" ]] || fail "media: the loopback file host did not start"

  # --- images ---------------------------------------------------------------------
  media_ak "image" image -o art/fox.png --json -- "a fox"; status=$?
  expect_eq "media: ak image delivers a verified file and says what it is" \
    "${status}:$(json_get "${BOX}/out" '[d["status"], d["kind"], d["profile"], [(f["path"].split("/work/")[1], f["type"], f["format"], f["width"]) for f in d["files"]], d["job_dir"]]')" \
    '0:["complete", "codex", "@default", [["art/fox.png", "image", "png", 4]], null]'
  expect_eq "media: the result matches docs/schema/media-v1.json" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schemas}/media-v1.json" "${BOX}/out")" "valid"
  out="$(cat "${BOX}/log")"
  expect_line "media: the agent runs confined, without ak's autonomy flag, although that is the default elsewhere" "${out}" "ARG=workspace-write"
  expect_lacks "media: ... and never with the bypass flag" "${out}" "ARG=--dangerously"
  expect_has "media: its working directory is the private job" "${out}" "CWD=${jobs}/"
  media_ak "image" image -o art/fox.png -- "a fox"; status=$?
  expect_eq "media: an existing file is refused before the agent starts" "${status}:$(grep -c '^CLI=' "${BOX}/log")" "2:1"
  media_ak "image" image -o art/fox.png --skip-existing --json -- "a fox"; status=$?
  expect_eq "media: --skip-existing is done without a run" "${status}:$(json_get "${BOX}/out" 'd["status"]'):$(grep -c '^CLI=' "${BOX}/log")" "0:exists:1"
  media_ak "image image" image -o art/two.png --count 2 -- "x"; status=$?
  expect_eq "media: text mode prints one path per line" "${status}:$(cat "${BOX}/out")" "0:${w}/art/two-1.png
${w}/art/two-2.png"
  media_ak "saved" image -o art/saved.png --overwrite --json -- "x"; status=$?
  expect_eq "media: an image the agent did not copy is taken from the folder of its own thread" \
    "${status}:$(json_get "${BOX}/out" 'd["files"][0]["width"]')" "0:7"
  media_ak "image" image -o art/a.png -o art/b.png --json -- "x"; status=$?
  expect_eq "media: fewer files than asked is partial, exit 1, and the job is kept" \
    "${status}:$(json_get "${BOX}/out" '[d["status"], len(d["files"]), d["job_dir"] is not None]')" '1:["partial", 1, true]'
  for out in badimage link "blocked" ""; do
    media_ak "${out:-none}" image -o "art/no.png" --json -- "x"; status=$?
    expect_eq "media: '${out:-nothing}' delivers no file, exit 1, whatever the agent claims" \
      "${status}:$(json_get "${BOX}/out" '[d["status"], d["files"]]'):$([[ -e "${w}/art/no.png" ]] && echo there)" \
      "1:[\"$([[ "${out}" == blocked ]] && echo blocked || echo failed)\", []]:"
  done
  media_ak "image slow" image -o art/late.png --timeout 2 --json -- "x"; status=$?
  expect_eq "media: what was finished before a timeout is delivered" "${status}:$(json_get "${BOX}/out" 'd["status"]')" "0:complete"
  media_ak "image" image --ref art/fox.png -o art/ref.png -- "x"
  expect_line "media: --ref is attached to the request" "$(sed "s,=${jobs}/[^/]*/,=JOB/," "${BOX}/log")" "ARG=JOB/ref-1.png"

  # --- audio -------------------------------------------------------------------------
  media_ak "voice sound" audio -o snd/ding.wav --type sfx --json -- "a bell"; status=$?
  expect_eq "media: ak audio downloads the generated clip (not the voice sample) and keeps its originals" \
    "${status}:$(json_get "${BOX}/out" '[d["status"], d["files"][0]["duration_s"]]'):$(ls "$(json_get "${BOX}/out" 'd["job_dir"]')/originals" | tr '\n' ' ')" \
    '0:["complete", 1.0]:sound-1s-000000000002.dat sound-1s-000000000002.wav '
  expect_eq "media: an audio result matches the schema" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schemas}/media-v1.json" "${BOX}/out")" "valid"
  # What the agent can write is its work/ alone: a link it plants never becomes a file ak writes.
  echo precious > "${BOX}/victim"
  ak_split FAKE_VICTIM="${BOX}/victim" FAKE_MEDIA="attack leak sound" FAKE_MEDIA_PY="${ROOT}/tests/py/fake_media.py" FAKE_LOG="${BOX}/log" \
    AGENTKIT_MEDIA_URL="http://127.0.0.1:${MEDIA_PORT}" -- audio -o snd/safe.wav --json -- "x"; status=$?
  expect_eq "media: a link planted by the agent cannot redirect a download" "${status}:$(cat "${BOX}/victim"):$(json_get "${BOX}/out" 'd["status"]')" "0:precious:complete"
  expect_has "media: the agent's directory is work/, inside the job" "$(cat "${BOX}/log")" "/work"
  media_ak "saved nodelivery" image -o art/nodir.png --json -- "x"; status=$?
  expect_eq "media: an agent that removes delivery/ does not lose a finished image" "${status}:$(json_get "${BOX}/out" 'd["status"]')" "0:complete"
  media_ak "image" image -o art/fox.png -o art/new.png --skip-existing --json -- "x"; status=$?
  expect_eq "media: --skip-existing makes only the missing file of a set" \
    "${status}:$(json_get "${BOX}/out" '[d["status"], [f["path"].split("/")[-1] for f in d["files"]]]')" '0:["complete", ["fox.png", "new.png"]]'
  expect_has "media: ... and tells the agent which one" "$(cat "${BOX}/log")" "Make only number 2 of it"
  ak_split AGENTKIT_TRUST_CWD=1 FAKE_MEDIA=image FAKE_MEDIA_PY="${ROOT}/tests/py/fake_media.py" -- image -o art/trust.png -- "x"
  expect_lacks "media: a job never becomes a trusted project of the account" "$(cat "${BOX}/home/.codex/config.toml" 2>/dev/null)" "media/"
  media_ak "sound" audio -o snd/x.mp3 -- "x"; status=$?
  expect_eq "media: a format that needs ffmpeg is refused before anything is spent when it is missing" "${status}:$(tail -1 "${BOX}/err" | grep -c ffmpeg)" "3:1"
  # shellcheck disable=SC2016  # the stub's own variables
  printf '#!/bin/sh\nfor last; do :; done\nexec python3 -c '"'"'import sys; sys.path.insert(0, sys.argv[2]); import fake_media; open(sys.argv[1], "wb").write(fake_media.mp3())'"'"' "${last}" "%s"\n' "${ROOT}/tests/py" > "${BOX}/bin/ffmpeg"
  chmod +x "${BOX}/bin/ffmpeg"
  media_ak "image music" media -o mix/cover.png -o mix/theme.mp3 --json -- "both"; status=$?
  expect_eq "media: ak media makes an image and a converted sound in one request" \
    "${status}:$(json_get "${BOX}/out" '[f["format"] for f in d["files"]]')" '0:["png", "mp3"]'
  for out in evilhost wrongsize; do
    media_ak "${out}" audio -o snd/bad.wav --json -- "x"; status=$?
    expect_eq "media: a clip with ${out} is not delivered" "${status}:$(json_get "${BOX}/out" '[d["status"], len(d["notes"]) > 0]')" '1:["failed", true]'
  done
  if grep -rqE 'SIGNEDSECRET|audiogen_PRIVATE|oaiusercontent' "${jobs}" "${BOX}/out" "${BOX}/err"; then
    fail "media: no signed link or task id is printed or kept"
  else pass "media: no signed link or task id is printed or kept"; fi
  expect_lacks "media: the loopback host only ever saw plain paths" "$(cat "${BOX}/requests")" "sig="
  expect_eq "media: a job directory is private" "$(file_mode "${jobs}"):$(file_mode "$(find "${jobs}" -name events.jsonl | head -1)")" "700:600"

  # --- accounts ----------------------------------------------------------------------
  ak -- profiles add codex @new >/dev/null
  media_ak "image" image @new -o n.png --json -- "x"; status=$?
  expect_eq "media: an account that is not logged in is exit 3, in one JSON object" "${status}:$(json_get "${BOX}/out" '[d["exit"], "not logged in" in d["error"]]')" "3:[3, true]"
  ak -- profiles add codex @plain >/dev/null
  printf '{"tokens":{}}' > "${BOX}/home/.local/share/agentkit/profiles/codex/plain/auth.json"
  ak_split -- media check --json
  expect_eq "media: ak media check says which account can do what" \
    "$(json_get "${BOX}/out" '[(a["profile"], a["image"]["status"], a["audio"]["status"]) for a in d["accounts"]]')" \
    '[["@default", "ready", "ready"], ["@new", "not_ready", "not_ready"], ["@plain", "ready", "unknown"]]'
  expect_eq "media: ... in the shape of docs/schema/media-accounts-v1.json" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schemas}/media-accounts-v1.json" "${BOX}/out")" "valid"
  ak_split -- media check @plain
  expect_has "media: ... and how to add what is missing" "$(cat "${BOX}/out")" "audiogen"
  media_ak "image" image @plain -o p.png --json -- "x"; status=$?
  expect_eq "media: ak image @profile runs on that account" "${status}:$(json_get "${BOX}/out" 'd["profile"]')" "0:@plain"

  # --- batch, brief, verify, clean ------------------------------------------------------
  printf '{"jobs":[{"id":"one","media":"image","prompt":"a","out":"bat/1.png"},{"id":"two","prompt":"b","out":"bat/2.png"}]}' > "${w}/batch.json"
  media_ak "image" media batch batch.json --max-parallel 2 --json; status=$?
  expect_eq "media: a batch runs every job and prints one result" "${status}:$(json_get "${BOX}/out" '[d["summary"], [j["id"] for j in d["jobs"]]]')" \
    '0:[{"ok": 2, "failed": 0}, ["one", "two"]]'
  expect_eq "media: ... in the shape of docs/schema/media-batch-v1.json" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schemas}/media-batch-v1.json" "${BOX}/out")" "valid"
  rm "${w}/bat/2.png"; : > "${BOX}/log"
  media_ak "image" media batch batch.json --skip-existing --json; status=$?
  expect_eq "media: a second run with --skip-existing only makes what is missing" "${status}:$(grep -c '^CLI=' "${BOX}/log")" "0:1"
  : > "${BOX}/log"
  media_ak "image" media brief image -o peer.png -- "a fox"; status=$?
  expect_eq "media: ak media brief prints the request and starts nothing" "${status}:$(grep -c "${w}/peer.png" "${BOX}/out"):$(cat "${BOX}/log")" "0:1:"
  ak_split -- media verify art/fox.png batch.json; status=$?
  expect_eq "media: ak media verify fails on a file that is not media" "${status}:$(cut -c1-4 "${BOX}/out" | tr '\n' ' ')" "1:ok   BAD  "
  mkdir -p "${jobs}/keep-me" "${jobs}/20200101-000000-abcdef"
  ak_split -- media clean --older-than 0; status=$?
  expect_eq "media: ak media clean removes jobs only, never another directory" "${status}:$(ls "${jobs}" | tr '\n' ' ')" "0:20200101-000000-abcdef keep-me "
  kill "${pid}" 2>/dev/null; wait "${pid}" 2>/dev/null
}
