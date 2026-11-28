# shellcheck shell=bash
# Session records (lib/sessions.py): every interactive launch leaves one
# record of the running session — and nothing else changes about a launch.
# The record's contents and the rule that ends it are covered bash free by
# tests/py/sessions_checks.py; here the real launcher writes them.

sessions_dir() {
  printf '%s' "${BOX}/home/.local/state/agentkit/sessions"
}

sessions_count() {
  find "$(sessions_dir)" -name '*.json' 2>/dev/null | wc -l | tr -d ' '
}

# sessions_newest — the path of the record written last.
sessions_newest() {
  # shellcheck disable=SC2012  # names are <pid>-<milliseconds>.json: no odd characters
  ls -t "$(sessions_dir)"/*.json 2>/dev/null | head -1
}

scope_sessions() {
  local out plain blocked rec pid cmd
  box_new sessions claude codex agent
  box_env_file ZAI_CODING_API_KEY=fake-zai-key-sessions
  mkdir -p "${BOX}/home/.local/share/agentkit/profiles/claude/work"

  py_checks sessions_checks.py

  out="$(ak -- claude @work)"
  expect_has "sessions: the CLI still starts" "${out}" "CLI=claude"
  expect_eq "sessions: an interactive launch leaves one record" "$(sessions_count)" 1
  rec="$(sessions_newest)"
  expect_eq "sessions: with its kind, CLI, profile and posture" \
    "$(json_get "${rec}" '[d["kind"], d["cli"], d["profile"], d["posture"], d["provider"], d["herdr_pane"]]')" \
    '["claude", "claude", "@work", "auto", null, null]'
  expect_eq "sessions: and the directory it was launched in" "$(json_get "${rec}" 'd["cwd"]')" \
    "$(cd "${BOX}/work" && pwd -P)"
  expect_eq "sessions: the record is 0600 in a 0700 directory" "$(file_mode "${rec}") $(file_mode "$(sessions_dir)")" "600 700"

  ak -- claude --ask >/dev/null
  expect_eq "sessions: the opt-out is recorded as ask, the default profile as @default" \
    "$(json_get "$(sessions_newest)" '[d["profile"], d["posture"]]')" '["@default", "ask"]'
  ak AGENTKIT_PERMISSIONS=ask -- claude @work >/dev/null
  expect_eq "sessions: AGENTKIT_PERMISSIONS=ask is recorded as ask too" "$(json_get "$(sessions_newest)" 'd["posture"]')" "ask"
  ak -- claude-glm >/dev/null
  expect_eq "sessions: a provider kind names its provider" \
    "$(json_get "$(sessions_newest)" '[d["kind"], d["cli"], d["provider"]]')" '["claude-glm", "claude", "zai"]'
  expect_lacks "sessions: no key value reaches any record" "$(cat "$(sessions_dir)"/*.json)" "fake-zai-key-sessions"
  ak HERDR_ENV=1 HERDR_PANE_ID=w1:p7 AGENTKIT_HERDR_RESUME=0 -- claude @work >/dev/null
  expect_eq "sessions: inside Herdr the pane id is recorded" "$(json_get "$(sessions_newest)" 'd["herdr_pane"]')" "w1:p7"
  expect_eq "sessions: five launches, five records (one file each)" "$(sessions_count)" 5

  # What does not record.
  ak FAKE_MODE=headless -- run claude @work -- "hi" >/dev/null
  expect_eq "sessions: a headless ak run leaves no record" "$(sessions_count)" 5
  ak -- cursor -l >/dev/null
  expect_eq "sessions: a standalone subcommand (the session list) leaves no record" "$(sessions_count)" 5
  ak -- usage >/dev/null; ak -- doctor >/dev/null; ak -- last ls >/dev/null
  expect_eq "sessions: other verbs leave no record" "$(sessions_count)" 5

  # The launch itself is unchanged, with or without a writable state directory.
  plain="$(ak FAKE_ENV_NAMES=1 -- claude @work -c)"
  : > "${BOX}/not-a-directory"
  blocked="$(ak FAKE_ENV_NAMES=1 AGENTKIT_STATE_DIR="${BOX}/not-a-directory" -- claude @work -c)"
  expect_has "sessions: a state directory that cannot be written does not stop the launch" "${blocked}" "CLI=claude"
  expect_eq "sessions: ... and the argv the CLI receives is the same" "$(argv_of "${blocked}")" "$(argv_of "${plain}")"
  expect_eq "sessions: ... and so are the variables it receives (the moved state directory aside)" \
    "$(printf '%s\n' "${blocked}" | grep '^ENVNAME=' | grep -v '^ENVNAME=AGENTKIT_STATE_DIR$' | sort)" \
    "$(printf '%s\n' "${plain}" | grep '^ENVNAME=' | sort)"
  expect_eq "sessions: ... and the kit says nothing about the record it could not write" \
    "$(printf '%s\n' "${blocked}" | grep -c '^ak: ')" "$(printf '%s\n' "${plain}" | grep -c '^ak: ')"

  # The recorded process id is the CLI's own: ak became the CLI.
  ak FAKE_SLEEP=3 -- claude @work >/dev/null &
  local waiter=$! tries=0
  rec=""
  while [[ ${tries} -lt 40 ]]; do
    rec="$(sessions_newest)"
    pid="$(json_get "${rec}" 'd["pid"]' 2>/dev/null)"
    cmd="$(ps -o command= -p "${pid:-0}" 2>/dev/null)"
    [[ "${cmd}" == *"${BOX}/bin/claude"* ]] && break
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  expect_has "sessions: while the CLI runs, the recorded process id is the CLI's" "${cmd}" "${BOX}/bin/claude"
  check "sessions: ... and that record is live" "${AK_PY}" -c '
import json, sys
sys.path.insert(0, sys.argv[2])
import sessions
doc = json.load(open(sys.argv[1]))
sys.exit(0 if sessions.liveness(doc) == (True, True) else 1)' "${rec}" "${ROOT}/lib"
  wait "${waiter}" 2>/dev/null
  check "sessions: once the CLI exits, the record is ended" "${AK_PY}" -c '
import json, sys
sys.path.insert(0, sys.argv[2])
import sessions
doc = json.load(open(sys.argv[1]))
sys.exit(0 if sessions.liveness(doc)[0] is False else 1)' "${rec}" "${ROOT}/lib"
}
