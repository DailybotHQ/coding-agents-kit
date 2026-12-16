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

  # ak ps: the real launcher over a running session, the usage cache and no vendor request.
  local schema="${ROOT}/docs/schema/sessions-v1.json" url requests status
  ak_split -- ps --json; status=$?
  expect_eq "ps cli: with nothing running it exits 0 with an empty list" "${status}:$(json_get "${BOX}/out" 'd["sessions"]')" "0:[]"
  expect_eq "ps cli: ended records were removed as it read" "$(sessions_count)" 0
  mkdir -p "${BOX}/home/.local/share/agentkit/profiles/claude/work"
  local tok="planted-ps-work-0x1"      # a visibly fake login, as in the capacity scope
  printf '{"claudeAiOauth":{"accessToken":"%s","expiresAt":99999999999999,"scopes":["user:profile"],"subscriptionType":"max"}}' "${tok}" \
    > "${BOX}/home/.local/share/agentkit/profiles/claude/work/.credentials.json"
  printf '{"/claude": {"json": {"five_hour": {"utilization": 70, "resets_at": "2099-01-01T00:00:00Z"}, "seven_day": {"utilization": 10, "resets_at": "2099-01-02T00:00:00Z"}}}}\n' > "${BOX}/routes.json"
  usage_server_start "${BOX}/routes.json"
  url="AGENTKIT_USAGE_URL_ANTHROPIC_OAUTH=http://127.0.0.1:${USAGE_PORT}/claude"
  ak "${url}" -- usage claude @work >/dev/null          # one live read fills the cache
  requests="$(wc -l < "${BOX}/server.log" | tr -d ' ')"
  ak HERDR_ENV=1 HERDR_PANE_ID=w2:p9 AGENTKIT_HERDR_RESUME=0 FAKE_SLEEP=4 -- claude @work >/dev/null &
  waiter=$!; tries=0
  while [[ ${tries} -lt 40 ]]; do
    ak_split "${url}" -- ps --json
    [[ "$(json_get "${BOX}/out" 'len(d["sessions"])' 2>/dev/null)" == "1" \
      && "$(ps -o command= -p "$(json_get "${BOX}/out" 'd["sessions"][0]["pid"]')" 2>/dev/null)" == *"${BOX}/bin/claude"* ]] && break
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  cp "${BOX}/out" "${BOX}/ps.json"
  expect_eq "ps cli: the output matches docs/schema/sessions-v1.json" \
    "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schema}" "${BOX}/ps.json")" "valid"
  expect_eq "ps cli: the running session with its account, posture and pane" \
    "$(json_get "${BOX}/ps.json" '[[s["kind"], s["profile"], s["posture"], s["herdr_pane"], s["mode"], s["pid_verified"]] for s in d["sessions"]]')" \
    '[["claude", "@work", "auto", "w2:p9", "interactive", true]]'
  expect_eq "ps cli: joined to the cached reading (30% free, ok)" \
    "$(json_get "${BOX}/ps.json" '[d["sessions"][0]["capacity"]["verdict"], d["sessions"][0]["capacity"]["headroom_pct"]]')" '["ok", 30]'
  out="$(ak "${url}" -- ps)"
  expect_has "ps cli: the table shows the same session" "${out}" "@work"
  expect_has "ps cli: ... with its dated capacity" "${out}" "ok 30% free (read "
  expect_eq "ps cli: ak ps made no request to the usage endpoint" "$(wc -l < "${BOX}/server.log" | tr -d ' ')" "${requests}"
  expect_lacks "ps cli: no login value reaches its output" "$(cat "${BOX}/ps.json")${out}" "${tok}"
  out="$(ak -- ps --nope)"; status=$?
  expect_eq "ps cli: an unknown argument exits 2" "${status}" 2
  wait "${waiter}" 2>/dev/null
  usage_server_stop
  ak_split -- ps --json
  expect_eq "ps cli: when the CLI exits the session is gone" "$(json_get "${BOX}/out" 'd["sessions"]')" "[]"
  expect_has "ps cli: ak --help lists the command" "$(ak -- --help)" "ak ps [--all] [--json]"

  # A headless ak run: listed by ak ps --all while it runs, gone when it ends; the fan-out marker never reaches the CLI.
  local runner seen_run
  printf '{"oauthAccount":{"emailAddress":"x"}}\n' > "${BOX}/home/.local/share/agentkit/profiles/claude/work/.claude.json"   # logged in, for ak run
  ( cd "${BOX}/work" && exec env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off \
      FAKE_MODE=headless FAKE_SLEEP=3 FAKE_ENV_NAMES=1 "FAKE_LOG=${BOX}/run-log" AGENTKIT_FANOUT_RUN=20260101-000000-abcd \
      bash "${ROOT}/bin/ak" run claude @work -- "hi" > "${BOX}/run-out" 2>/dev/null ) &
  runner=$!; seen_run=""; tries=0
  while [[ ${tries} -lt 40 && -z "${seen_run}" ]]; do
    ak_split -- ps --all --json
    seen_run="$(json_get "${BOX}/out" '[[s["kind"], s["profile"], s["run_id"]] for s in d["sessions"] if s["mode"] == "run"]' 2>/dev/null | grep claude || true)"
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  expect_eq "ps --all: a running ak run is listed, with the fan-out run it belongs to" "${seen_run}" '[["claude", "@work", "20260101-000000-abcd"]]'
  ak_split -- ps --json
  expect_eq "ps: ... and ak ps without --all does not list it" "$(json_get "${BOX}/out" '[s["mode"] for s in d["sessions"]]')" "[]"
  wait "${runner}"
  expect_has "ps --all: the CLI's variable names were recorded (the check below can see)" "$(cat "${BOX}/run-log")" "ENVNAME=HOME"
  expect_lacks "ps --all: the fan-out marker never reaches the CLI" "$(cat "${BOX}/run-log")" "ENVNAME=AGENTKIT_FANOUT_RUN"
  ak_split -- ps --all --json
  expect_eq "ps --all: when the run ends its record is gone" "$(json_get "${BOX}/out" 'd["sessions"]')" "[]"
  expect_eq "ps --all: no record file is left behind" "$(sessions_count)" 0
  ak FAKE_MODE=headless -- run claude @work -- "hi" >/dev/null
  expect_eq "ps --all: a finished run removed its own record (before anything prunes it)" \
    "$(find "$(sessions_dir)" -name 'run-*.json' 2>/dev/null | wc -l | tr -d ' ')" 0
}
