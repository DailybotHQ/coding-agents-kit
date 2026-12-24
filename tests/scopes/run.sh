# shellcheck shell=bash
# `ak run`: the frozen per-CLI mapping, exit codes, the JSON envelope,
# process-tree kill on timeout and cancellation.

run_box() {
  box_new "$1"
  box_posture ask  # argv grammar; the permission checks below set their posture
  printf '{"oauthAccount":{"emailAddress":"x"}}\n' > "${BOX}/home/.claude.json"
  mkdir -p "${BOX}/home/.codex" "${BOX}/home/.grok" "${BOX}/proj"
  printf '{}\n' > "${BOX}/home/.codex/auth.json"
  printf '{}\n' > "${BOX}/home/.grok/auth.json"
  box_env_file ZAI_CODING_API_KEY=planted-zai-run AZURE_OPENAI_API_KEY=planted-azure-run AZURE_OPENAI_RESOURCE=res \
    AZURE_OPENAI_MODEL_DAILY=dep XAI_API_KEY=planted-xai-run
}

# The argv of the last record in $BOX/log, joined by |.
logged_argv() {
  awk 'BEGIN{r=""} /^---$/{last=r; r=""; next} {r=r $0 "\n"} END{printf "%s", last}' "${BOX}/log" | sed -n 's/^ARG=//p' | paste -sd '|' -
}

logged_field() {
  awk 'BEGIN{r=""} /^---$/{last=r; r=""; next} {r=r $0 "\n"} END{printf "%s", last}' "${BOX}/log" | sed -n "s/^$1=//p"
}

# run_json <VAR=value...> -- <ak run args...>: envelope in $BOX/out, status returned.
envelope_field() {
  json_get "${BOX}/out" "$1"
}

# --- ak run --pick and failover -------------------------------------------------
# Two Claude accounts (@a roomier than @b) read from the loopback usage
# endpoint; FAKE_FAIL_FOR makes one account's CLI fail while the other
# answers. An account is "spent" when a fresh reading shows a full window.

# failover_routes <5h used by @a> <5h used by @b>
failover_routes() {
  "${AK_PY}" - "${BOX}/routes.json" "$1" "$2" <<'PY'
import json, sys
path, a, b = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
def c(u):
    return {"json": {"five_hour": {"utilization": u, "resets_at": "2099-01-01T00:00:00Z"},
                     "seven_day": {"utilization": 10, "resets_at": "2099-01-05T00:00:00Z"}}}
json.dump({"/claude": {"by_bearer": {"planted-fo-a-0x1": c(a), "planted-fo-b-0x1": c(b)}}}, open(path, "w"))
PY
}

# failover_prime <a> <b> — what ak pick will believe (a fresh cache), then
# failover_routes <a> <b> sets what a fresh reading will say.
failover_prime() {
  failover_routes "$1" "$2"
  ak "${FO_URL}" -- usage claude >/dev/null
}

failover_attempts() {
  json_get "${BOX}/out" '[[a["profile"], a["exit"], a["reason"]] for a in d["attempts"]]'
}

failover_git() {
  ( cd "$1" && env -i HOME="${BOX}/home" PATH="${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=kit GIT_AUTHOR_EMAIL=kit@example.invalid \
      GIT_COMMITTER_NAME=kit GIT_COMMITTER_EMAIL=kit@example.invalid git "${@:2}" ) >/dev/null 2>&1
}

run_failover() {
  local status out repo plain name tok dir pid lease_seen tries
  box_new run-failover claude
  box_posture ask
  for name in a b; do
    tok="planted-fo-${name}-0x1"; dir="${BOX}/home/.local/share/agentkit/profiles/claude/${name}"
    mkdir -p "${dir}"
    printf '{"claudeAiOauth":{"accessToken":"%s","expiresAt":99999999999999,"scopes":["user:profile"],"subscriptionType":"max"}}' "${tok}" > "${dir}/.credentials.json"
    printf '{"oauthAccount":{"emailAddress":"x"}}\n' > "${dir}/.claude.json"
  done
  repo="${BOX}/repo"; plain="${BOX}/plain"
  mkdir -p "${repo}" "${plain}"
  failover_git "${repo}" init -q .
  echo base > "${repo}/README"
  failover_git "${repo}" add README
  failover_git "${repo}" commit -q -m base
  failover_routes 10 50
  usage_server_start "${BOX}/routes.json"
  FO_URL="AGENTKIT_USAGE_URL_ANTHROPIC_OAUTH=http://127.0.0.1:${USAGE_PORT}/claude"
  local -a base=("${FO_URL}" FAKE_MODE=headless "FAKE_LOG=${BOX}/log")

  # The choice is ak pick's own.
  failover_prime 10 50
  : > "${BOX}/log"
  ak_split "${base[@]}" FAKE_RESULT="picked" -- run claude --pick --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pick: runs on the account ak pick names" \
    "${status}:$(json_get "${BOX}/out" 'd["profile"]'):$(ak "${FO_URL}" -- pick claude | awk '{print $2}')" "0:@a:@a"
  expect_eq "run pick: one attempt, no reason, no failover" "$(failover_attempts)|$(json_get "${BOX}/out" 'd["failover"]')" '[["@a", 0, null]]|null'
  expect_eq "run pick: the envelope's own fields describe that attempt" \
    "$(json_get "${BOX}/out" '[d["kind"], d["exit"], d["result_text"], d["cli_exit"], sorted(d["attempts"][0])]')" \
    '["claude", 0, "picked", 0, ["cli_exit", "duration_s", "exit", "kind", "profile", "reason"]]'
  out="$(logged_argv)|$(logged_field CLAUDE_CONFIG_DIR)"
  : > "${BOX}/log"
  ak_split "${base[@]}" -- run claude @a --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run pick: the CLI receives exactly what a named @profile run gives it" "${out}" "$(logged_argv)|$(logged_field CLAUDE_CONFIG_DIR)"
  expect_eq "run pick: without --pick the envelope has no attempts and no failover key" \
    "$(json_get "${BOX}/out" '["attempts" in d, "failover" in d]')" '[false, false]'
  ak_split "${base[@]}" AGENTKIT_PROFILE=b -- run claude --pick --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run pick: an inherited AGENTKIT_PROFILE does not pin the account" "$(json_get "${BOX}/out" 'd["profile"]')" "@a"
  out="$(ak "${base[@]}" FAKE_RESULT="plain words" -- run claude --pick --cwd "${repo}" -- "do it")"
  expect_has "run pick: text output works too" "${out}" "plain words"

  # Trigger 2: the attempt failed and a fresh reading shows the account spent.
  failover_prime 10 50; failover_routes 100 50
  : > "${BOX}/log"
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a FAKE_RESULT="second" -- run claude --pick --failover 1 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a spent account moves the run to the next one" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["profile"], d["result_text"], d["failover"]]')" \
    '0:[["@a", 1, "account spent"], ["@b", 0, null]]:["@b", "second", null]'
  expect_eq "run failover: the opt-out reaches every attempt" "$(grep -c '^ARG=--permission-mode$' "${BOX}/log")" 2
  expect_has "run failover: it says so on stderr" "$(cat "${BOX}/err")" "claude @a: account spent; trying another account"
  expect_lacks "run failover: no login value in the envelope or on stderr" "$(cat "${BOX}/out" "${BOX}/err")" "planted-fo-"

  # Not a trigger: an ordinary failure, an ordinary timeout.
  failover_prime 10 50
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --failover 2 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a failure on an account that still has room is not retried" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" 'd["failover"]')" '1:[["@a", 1, null]]:null'
  ak_split "${base[@]}" FAKE_SLEEP=5 -- run claude --pick --failover 2 --timeout 1 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a timeout on an account that still has room is not retried" \
    "${status}:$(failover_attempts)" '4:[["@a", 4, null]]'
  failover_prime 10 50; failover_routes 100 50
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: without --failover nothing moves, even on a spent account" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" 'd["failover"]')" '1:[["@a", 1, null]]:null'

  # The workspace rule: never run on top of what a started attempt left.
  failover_prime 10 50; failover_routes 100 50
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a FAKE_WRITE=left-behind.txt -- run claude --pick --failover 1 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a changed work tree stops the run" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"]]')" '1:[["@a", 1, null]]:["cwd changed"]'
  check "run failover: ... and ak cleaned nothing" test -f "${repo}/left-behind.txt"
  rm -f "${repo}/left-behind.txt"
  failover_prime 10 50; failover_routes 100 50
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --failover 1 --cwd "${plain}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: outside git a started attempt is never retried" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"]]')" '1:[["@a", 1, null]]:["cwd changed"]'
  failover_prime 10 50; failover_routes 100 50
  echo more > "${repo}/staged.txt"; failover_git "${repo}" add staged.txt
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --failover 1 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a work tree that was already dirty and did not change is fine" \
    "${status}:$(failover_attempts)" '0:[["@a", 1, "account spent"], ["@b", 0, null]]'
  failover_git "${repo}" reset -q --hard

  # The cap, and running out of accounts.
  failover_prime 10 50; failover_routes 100 100
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/ -- run claude --pick --failover 1 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: --failover 1 is one further attempt, then it stops" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"]]')" \
    '1:[["@a", 1, "account spent"], ["@b", 1, null]]:["limit reached"]'
  failover_prime 10 50; failover_routes 100 100
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/ -- run claude --pick --failover 3 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: with attempts to spare it stops when no account is left" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"], d["profile"]]')" \
    '1:[["@a", 1, "account spent"], ["@b", 1, "account spent"]]:["no account left", "@b"]'
  ak_split "${base[@]}" -- run claude --pick --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pick: no account with room is exit 3 before any attempt, in one JSON object" \
    "${status}:$(json_get "${BOX}/out" '[d["exit"], d["attempts"], d["failover"], d["cli_exit"], "no claude account has room" in d["error"]]')" \
    '3:[3, [], "no account left", null, true]'

  # --fallback: the next kind, in order, once the first has nobody.
  failover_prime 10 50
  ak_split "${base[@]}" -- run claude-glm --pick --fallback claude --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run fallback: a kind with no account falls through to the next" \
    "${status}:$(json_get "${BOX}/out" '[d["kind"], d["profile"]]')" '0:["claude", "@a"]'
  ak_split "${base[@]}" -- run claude-glm --pick --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run fallback: without it the run does not leave its kind" "${status}:$(json_get "${BOX}/out" 'd["attempts"]')" '3:[]'

  # Trigger 1: the run never started (here: the CLI is not installed).
  mv "${BOX}/bin/claude" "${BOX}/bin/claude.away"
  ak_split "${base[@]}" -- run claude --pick --failover 1 --cwd "${plain}" --output-format json -- "do it"; status=$?
  expect_eq "run failover: a run that never started moves on, also outside git" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"]]')" \
    '3:[["@a", 3, "not ready"], ["@b", 3, null]]:["limit reached"]'
  expect_has "run failover: the final error is the CLI's own reason" "$(json_get "${BOX}/out" 'd["error"]')" "is not installed"
  mv "${BOX}/bin/claude.away" "${BOX}/bin/claude"

  # --owner: a lease for the attempt, released on every way out.
  failover_prime 10 50
  ak_split "${base[@]}" FAKE_SLEEP=3 -- run claude --pick --owner test:lead --cwd "${repo}" --output-format json -- "do it" &
  pid=$!; lease_seen=""; tries=0
  while [[ ${tries} -lt 30 && -z "${lease_seen}" ]]; do
    lease_seen="$(ak -- lease ls | grep 'test:lead' || true)"
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  wait "${pid}"
  expect_has "run owner: while the attempt runs the account is leased to the owner" "${lease_seen}" "claude @a  test:lead"
  expect_has "run owner: ... with its purpose" "${lease_seen}" "ak run"
  expect_eq "run owner: the lease is released when the run ends" "$(ak -- lease ls)" "no active lease"
  expect_eq "run owner: the attempt says which lease it held and that it was released" \
    "$(json_get "${BOX}/out" '[a["lease"] for a in d["attempts"]]')" '[{"owner": "test:lead", "released": true}]'
  ak_split "${base[@]}" -- run claude --pick --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run owner: without --owner an attempt has no lease key" "$(json_get "${BOX}/out" '["lease" in a for a in d["attempts"]]')" '[false]'
  ak_split "${base[@]}" FAKE_SLEEP=5 -- run claude --pick --owner test:lead --timeout 1 --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run owner: ... also after a timeout" "$(ak -- lease ls)" "no active lease"
  failover_prime 10 50; failover_routes 100 50
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --failover 1 --owner test:lead --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run owner: ... and after a failover, on both accounts" "$(failover_attempts)|$(ak -- lease ls)" \
    '[["@a", 1, "account spent"], ["@b", 0, null]]|no active lease'
  failover_prime 10 50
  ( cd "${repo}" && exec env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off \
      AGENTKIT_PERMISSIONS=ask "${FO_URL}" FAKE_MODE=headless FAKE_SLEEP=20 \
      bash "${ROOT}/bin/ak" run claude --pick --owner test:lead --output-format json -- "do it" >"${BOX}/out" 2>/dev/null ) &
  pid=$!; lease_seen=""; tries=0
  while [[ ${tries} -lt 50 && -z "${lease_seen}" ]]; do
    lease_seen="$(ak -- lease ls | grep 'test:lead' || true)"
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  kill -TERM "${pid}" 2>/dev/null
  wait "${pid}"; status=$?
  expect_eq "run owner: ... and when the run is cancelled (exit 5)" "${status}:$(ak -- lease ls)" "5:no active lease"

  # --exclude: an account the choice leaves out.
  failover_prime 10 50
  ak_split "${base[@]}" -- run claude --pick --exclude @a --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pick: --exclude leaves an account out of the choice" "${status}:$(json_get "${BOX}/out" 'd["profile"]')" "0:@b"
  ak_split "${base[@]}" -- run claude --pick --exclude @a --exclude @b --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pick: with every account excluded nothing starts" "${status}:$(json_get "${BOX}/out" 'd["attempts"]')" "3:[]"

  # The envelope against its schema, and the account a lane sees.
  local envschema="${ROOT}/docs/schema/run-envelope-v1.json"
  failover_prime 10 50; failover_routes 100 50
  : > "${BOX}/log"
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/a -- run claude --pick --failover 1 --owner test:lead --cwd "${repo}" --output-format json -- "do it"
  cp "${BOX}/out" "${BOX}/env-pick.json"
  expect_eq "run schema: a --pick envelope with a failover and leases matches docs/schema/run-envelope-v1.json" \
    "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${envschema}" "${BOX}/env-pick.json")" "valid"
  expect_eq "run lane: each attempt's CLI got the account marker of its own account, so ak capacity --self names it" \
    "$(grep '^AGENTKIT_ACTIVE_ACCOUNT=' "${BOX}/log" | tr '\n' ' ')" "AGENTKIT_ACTIVE_ACCOUNT=claude/@a AGENTKIT_ACTIVE_ACCOUNT=claude/@b "
  out="$(ak "${FO_URL}" AGENTKIT_ACTIVE_ACCOUNT=claude/@b -- capacity --self --json)"
  expect_has "run lane: ak capacity --self with that marker reads the account the run moved to" "${out}" '"profile": "@b"'
  ak_split "${base[@]}" -- run claude @a --cwd "${repo}" --output-format json -- "do it"
  cp "${BOX}/out" "${BOX}/env-plain.json"
  expect_eq "run schema: a plain envelope matches it too" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${envschema}" "${BOX}/env-plain.json")" "valid"
  ak_split "${base[@]}" -- run claude --pick --only @nobody --cwd "${repo}" --output-format json -- "do it"
  cp "${BOX}/out" "${BOX}/env-none.json"
  expect_eq "run schema: a run that never started matches it too" "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${envschema}" "${BOX}/env-none.json")" "valid"
  printf '{"interface":1,"kind":"claude","profile":"@a","cwd":"/x","exit":1,"duration_s":0,"result_text":"","cli_exit":1,"truncated":false,"attempts":[{"kind":"claude","profile":"@a","exit":1,"cli_exit":1,"duration_s":0,"reason":"felt tired"}],"failover":null}' > "${BOX}/env-bad.json"
  expect_has "run schema: a reason outside the closed set does not validate" \
    "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${envschema}" "${BOX}/env-bad.json")" "not in"

  # The model policy on headless runs.
  local policy="${BOX}/models.toml"
  printf '[claude]\ndefault = "sonnet"\ndeny = ["haiku"]\n[claude.classes]\nreasoning = "opus"\n' > "${policy}"
  failover_prime 10 50
  : > "${BOX}/log"
  ak_split "${base[@]}" AGENTKIT_MODELS="${policy}" -- run claude --pick --class reasoning --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run models: --class puts the class's model first in the CLI's argv" "${status}:$(logged_argv | cut -d'|' -f1-2)" "0:--model|opus"
  ak_split "${base[@]}" AGENTKIT_MODELS="${policy}" -- run claude @a --cwd "${repo}" --output-format json -- "do it"
  expect_eq "run models: with no class the policy default is passed" "$(logged_argv | cut -d'|' -f1-2)" "--model|sonnet"
  : > "${BOX}/log"
  ak_split "${base[@]}" AGENTKIT_MODELS="${policy}" -- run claude --pick --model haiku --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run models: a denied model is exit 2 before any attempt; the CLI never starts" \
    "${status}:$(json_get "${BOX}/out" '[d["exit"], "attempts" in d]'):$(grep -c '^CLI=' "${BOX}/log")" "2:[2, false]:0"
  ak_split "${base[@]}" AGENTKIT_MODELS="${policy}" -- run cline --model grok-4.6 -- "do it"; status=$?
  expect_eq "run models: headless, a model for a CLI whose model flag ak does not know is a usage error" "${status}" 2
  ak_split "${base[@]}" -- run claude @a --cwd "${repo}" --output-format json -- "do it"
  expect_lacks "run models: without a policy file no model is added" "$(logged_argv)" "--model"
  ak_split "${base[@]}" -- run claude @a --class thinking -- "do it"; status=$?
  expect_eq "run models: an unknown class is a usage error" "${status}" 2

  # The declared pool.
  failover_prime 10 50
  ak_split "${base[@]}" -- run claude --pick --only @b --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pool: --only keeps the run inside the pool (@b, not the roomier @a)" "${status}:$(json_get "${BOX}/out" 'd["profile"]')" "0:@b"
  ak_split "${base[@]}" AGENTKIT_POOL=@b -- run claude --pick --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pool: AGENTKIT_POOL does the same" "${status}:$(json_get "${BOX}/out" 'd["profile"]')" "0:@b"
  failover_prime 10 50; failover_routes 10 100
  ak_split "${base[@]}" FAKE_FAIL_FOR=/claude/b -- run claude --pick --only @b --failover 2 --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pool: failover never leaves the pool, even for a roomier account" \
    "${status}:$(failover_attempts):$(json_get "${BOX}/out" '[d["failover"]]')" '1:[["@b", 1, "account spent"]]:["no account left"]'
  ak_split "${base[@]}" -- run claude --pick --only @nobody --cwd "${repo}" --output-format json -- "do it"; status=$?
  expect_eq "run pool: an empty pool is exit 3 before any attempt" "${status}:$(json_get "${BOX}/out" 'd["attempts"]')" "3:[]"
  expect_has "run pool: ... naming the pool" "$(json_get "${BOX}/out" 'd["error"]')" "The pool is @nobody."

  # Usage errors.
  for out in "claude --only @a" "claude --pick --only @bad/name" "claude --exclude @a" "claude --pick --exclude a" "claude --pick --exclude @bad/name" "claude @a --pick" "claude --failover 1" "claude --fallback codex" "claude --owner test:lead" \
      "claude --pick --failover 4" "claude --pick --failover x" "claude --pick --fallback nope" "claude --pick --owner bad^owner"; do
    # shellcheck disable=SC2086  # the words of one command line
    ak_split "${base[@]}" -- run ${out} --cwd "${repo}" --output-format json -- "do it"; status=$?
    expect_eq "run pick: 'ak run ${out}' is a usage error" "${status}:$(json_get "${BOX}/out" 'd["exit"]')" "2:2"
  done
  usage_server_stop
}

scope_run() {
  local row k want status out pid child p
  run_box run
  p="${BOX}/proj"

  # --- the frozen mapping, text and json, per kind ------------------------------
  local -a table=(
    "claude|text|-p|do it|--permission-mode|default"
    "claude|json|-p|do it|--output-format|json|--permission-mode|default"
    "codex|text|exec|-C|@P|--sandbox|workspace-write|do it"
    "codex|json|exec|--json|-C|@P|--sandbox|workspace-write|do it"
    "cursor|text|-p|do it|--trust"
    "cursor|json|-p|do it|--output-format|json|--trust"
    "opencode|text|run|do it"
    "opencode|json|run|--format|json|do it"
    "pi|text|-p|do it"
    "pi|json|-p|do it|--mode|json"
    "cline|text|do it|-c|@P"
    "cline|json|do it|--json|-c|@P"
    "grok|text|-p|do it|--cwd|@P|--permission-mode|default"
    "grok|json|-p|do it|--output-format|json|--cwd|@P|--permission-mode|default"
    "antigravity|text|-p|do it"
    "antigravity|json|-p|do it|--output-format|json"
  )
  for row in "${table[@]}"; do
    k="${row%%|*}"; row="${row#*|}"
    local fmt="${row%%|*}"
    want="${row#*|}"
    want="${want//@P/${p}}"
    rm -f "${BOX}/log"
    ak_split FAKE_LOG="${BOX}/log" FAKE_MODE=headless -- run "${k}" --cwd "${p}" --output-format "${fmt}" -- "do it"
    status=$?
    expect_eq "ak run ${k} (${fmt}) -> ${k} ${want//|/ }" "${status}:$(logged_argv)" "0:${want}"
  done
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run cline --cwd "${p}" --timeout 30 -- "x"
  expect_eq "ak run cline --timeout passes -t" "$(logged_argv)" "x|-c|${p}|-t|30"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run codex-azure --cwd "${p}" --output-format json -- "x"
  expect_eq "provider kinds add their arguments (codex-azure)" "$(logged_argv)" "exec|-p|azure|--json|-C|${p}|--sandbox|workspace-write|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude-glm -- "x"
  expect_eq "claude-glm runs with Z.AI's base URL" "$(logged_field ANTHROPIC_BASE_URL)" "https://api.z.ai/api/anthropic"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude --cwd "${p}" -- "x"
  expect_eq "the CLI runs in --cwd" "$(logged_field CWD)" "${p}"
  rm -f "${BOX}/log"
  BOX_CWD="${BOX}/work" ak_split FAKE_LOG="${BOX}/log" -- run claude -- "x"
  expect_eq "without --cwd the CLI runs in the current directory" "$(logged_field CWD)" "${BOX}/work"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude -- fix the "quoted \"bug\""
  expect_eq "the prompt is one argument (words after -- joined)" "$(logged_argv)" '-p|fix the quoted "bug"|--permission-mode|default'
  rm -f "${BOX}/log"
  printf 'from stdin\nsecond line' > "${BOX}/prompt.txt"
  ( cd "${BOX}/work" && env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" FAKE_LOG="${BOX}/log" \
      bash "${ROOT}/bin/ak" run pi --ask -- - <"${BOX}/prompt.txt" >/dev/null 2>&1 )
  expect_eq "-- - reads the prompt from stdin" "$(logged_argv)" "-p|from stdin"

  # --- permissions in headless runs -----------------------------------------------
  rm -f "${BOX}/log"
  box_posture ""
  ak_split FAKE_LOG="${BOX}/log" -- run codex --cwd "${p}" -- "x"
  expect_eq "ak run adds the autonomy flag by default" "$(logged_argv)" "exec|-C|${p}|--dangerously-bypass-approvals-and-sandbox|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run codex --ask --cwd "${p}" -- "x"
  expect_eq "ak run --ask: no autonomy flag, the sandbox pinned (run.ask)" "$(logged_argv)" "exec|-C|${p}|--sandbox|workspace-write|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" AGENTKIT_PERMISSIONS=ask -- run codex --cwd "${p}" -- "x"
  expect_eq "ak run under AGENTKIT_PERMISSIONS=ask: no autonomy flag, the sandbox pinned" "$(logged_argv)" "exec|-C|${p}|--sandbox|workspace-write|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run codex --ask --auto --cwd "${p}" -- "x"; status=$?
  expect_eq "ak run --ask --auto is a usage error" "${status}" 2
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run codex --auto --cwd "${p}" -- "x"
  expect_eq "ak run --auto adds the flag for this run (no opt-out in effect)" "$(logged_argv)" "exec|-C|${p}|--dangerously-bypass-approvals-and-sandbox|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" AGENTKIT_PERMISSIONS=ask -- run codex --auto --cwd "${p}" -- "x"
  expect_eq "ak run --auto under AGENTKIT_PERMISSIONS=ask still asks (the opt-out wins)" "$(logged_argv)" "exec|-C|${p}|--sandbox|workspace-write|x"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude --ask -- "x"
  expect_eq "ak run claude --ask forces claude's ask mode (run.ask falls back to ask)" "$(logged_argv)" "-p|x|--permission-mode|default"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude -- "x"
  expect_eq "ak run claude by default is autonomous" "$(logged_argv)" "-p|x|--dangerously-skip-permissions"
  box_posture ask
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" AGENTKIT_PERMISSIONS=auto -- run grok --cwd "${p}" -- "x"
  expect_eq "AGENTKIT_PERMISSIONS=auto applies to ak run" "$(logged_argv)" "-p|x|--cwd|${p}|--always-approve"
  expect_eq "the run's CLI does not inherit AGENTKIT_PERMISSIONS" "$(logged_field AGENTKIT_PERMISSIONS)" ""

  # --- the JSON envelope -----------------------------------------------------------
  for k in claude codex cursor opencode pi cline grok antigravity; do
    ak_split FAKE_MODE=headless FAKE_RESULT="answer from ${k}" -- run "${k}" --cwd "${p}" --output-format json -- "q"
    status=$?
    if [[ "${status}" -eq 0 && "$(wc -l < "${BOX}/out" | tr -d ' ')" == 1 ]] \
        && [[ "$(envelope_field 'd["result_text"]')" == "answer from ${k}" ]]; then
      pass "ak run ${k} --output-format json: one object, result_text extracted"
    else
      fail "ak run ${k} json (exit ${status}): $(cat "${BOX}/out")"
    fi
  done
  ak_split FAKE_MODE=headless FAKE_RESULT="ok" FAKE_STDERR="cli-progress-line" -- run claude --cwd "${p}" --output-format json -- "q"
  expect_eq "the envelope has exactly the contract's fields" \
    "$(envelope_field 'sorted(d)')" '["cli_exit", "cwd", "duration_s", "exit", "interface", "kind", "profile", "result_text", "session_id", "tokens", "truncated"]'

  expect_eq "envelope values" "$(envelope_field '[d["interface"], d["kind"], d["profile"], d["cwd"], d["exit"], d["cli_exit"], d["truncated"]]')" \
    "[1, \"claude\", \"@default\", \"${p}\", 0, 0, false]"
  expect_eq "duration_s is a non-negative number" "$(envelope_field 'isinstance(d["duration_s"], (int, float)) and d["duration_s"] >= 0')" true
  expect_has "the CLI's own output (transcript) goes to stderr" "$(cat "${BOX}/err")" '"result":"ok"'
  expect_has "the CLI's stderr reaches stderr" "$(cat "${BOX}/err")" "cli-progress-line"

  # --- the CLI's own options, attachments, a brief in a file, another turn --------
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude --cwd "${p}" --with --effort high --max-budget-usd 3 -- "x"
  expect_eq "--with hands the CLI its own options, before the prompt" "${?}:$(logged_argv)" "0:--effort|high|--max-budget-usd|3|-p|x|--permission-mode|default"
  ak_split FAKE_LOG="${BOX}/log" -- run cline --cwd "${p}" --with --verbose -- "x"
  expect_has "--with: Cline's bare prompt stays in front of the options" "$(logged_argv)" "x|--verbose|"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- codex --headless --cwd "${p}" --with -c 'a="b c"' -- "x"
  expect_eq "ak <kind> --headless is ak run <kind>; a subcommand's options go after it" "${?}:$(logged_argv)" "0:exec|-c|a=\"b c\"|-C|${p}|--sandbox|workspace-write|x"
  for out in "--with -- x" "--with --model opus -- x" "--with --output-format json -- x" "--with --timeout 5 -- x" "--with --permission-mode bypassPermissions -- x" \
      "--with --effort high" "--resume bad/id -- x" "--resume abc --pick -- x" "--image nope.png -- x" "--prompt-file nope.md" "--prompt-file ${BOX}/prompt.txt -- x"; do
    # shellcheck disable=SC2086  # the words of one command line
    ak_split -- run claude --cwd "${p}" ${out}; status=$?
    expect_eq "ak run claude ${out//${BOX}\//}: a usage error" "${status}" 2
  done
  printf '"quoted" $(x)\nlast' > "${BOX}/work/brief.md"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run claude --cwd "${p}" --prompt-file brief.md
  expect_eq "--prompt-file reads the prompt from a file, as it is" "$(sed -n 's/^ARGC=//p' "${BOX}/log"):$(grep -cxF 'ARG="quoted" $(x)' "${BOX}/log")" "4:1"
  printf 'x' > "${BOX}/work/a.png"
  rm -f "${BOX}/log"
  ak_split FAKE_LOG="${BOX}/log" -- run codex --cwd "${p}" --image a.png -- "x"
  expect_eq "--image attaches a file by its absolute path" "$(logged_argv)" "exec|-i|${BOX}/work/a.png|-C|${p}|--sandbox|workspace-write|x"
  ak_split -- run claude --cwd "${p}" --image a.png -- "x"; status=$?
  expect_eq "--image on a CLI without attachments is a usage error" "${status}" 2
  local -a resumes=(
    "claude|--resume|s-1|-p|x|--permission-mode|default"
    "codex|exec|-C|${p}|--sandbox|workspace-write|resume|s-1|x"
    "cursor|--resume=s-1|-p|x|--trust"
    "opencode|run|--session|s-1|x"
    "antigravity|--conversation|s-1|-p|x"
    "pi|--session|s-1|-p|x"
    "grok|--resume|s-1|-p|x|--cwd|${p}|--permission-mode|default"
  )
  for row in "${resumes[@]}"; do
    rm -f "${BOX}/log"
    ak_split FAKE_LOG="${BOX}/log" -- run "${row%%|*}" --cwd "${p}" --resume s-1 -- "x"
    expect_eq "ak run ${row%%|*} --resume continues that session" "$(logged_argv)" "${row#*|}"
  done
  ak_split -- run cline --cwd "${p}" --resume s-1 -- "x"; status=$?
  expect_eq "--resume on a CLI without headless resume is a usage error" "${status}" 2
  for row in "claude|fake-session" "codex|fake-thread" "antigravity|fake-conv" "pi|fake-pi" "grok|fake-grok" "cline|null"; do
    ak_split FAKE_MODE=headless -- run "${row%%|*}" --cwd "${p}" --output-format json -- "q"
    expect_eq "${row%%|*}'s envelope carries the session to resume (${row#*|})" "$(envelope_field 'd["session_id"]')" "${row#*|}"
  done

  # --- token metering: reported values only, never imputed -----------------
  ak_split FAKE_MODE=headless FAKE_USAGE="10,5,3,2" FAKE_RESULT="ok" -- run claude --cwd "${p}" --output-format json -- "q"
  expect_eq "claude reports its usage tokens" "$(envelope_field '[d["tokens"]["input"], d["tokens"]["output"], d["tokens"]["cache_read"], d["tokens"]["cache_write"]]')" "[10, 5, 3, 2]"
  expect_eq "a total the CLI does not report stays null" "$(envelope_field 'd["tokens"]["total"]')" "null"
  ak_split FAKE_MODE=headless FAKE_RESULT="ok" -- run codex --cwd "${p}" --output-format json -- "q"
  expect_eq "codex reports its turn usage" "$(envelope_field '[d["tokens"]["input"], d["tokens"]["output"]]')" "[1, 1]"
  expect_eq "fields codex's event does not carry stay null (not zero)" "$(envelope_field '[d["tokens"]["cache_read"], d["tokens"]["total"]]')" "[null, null]"
  ak_split FAKE_MODE=headless FAKE_RESULT="ok" FAKE_CODEX_USAGE='{"input_tokens":100,"cached_input_tokens":40,"output_tokens":7}' -- run codex --cwd "${p}" --output-format json -- "q"
  expect_eq "codex reports its cached input as cache_read (input includes it, as codex reports)" \
    "$(envelope_field '[d["tokens"][k] for k in ("input", "output", "cache_read", "cache_write", "total")]')" "[100, 7, 40, null, null]"
  # A provider kind's run is the provider key's usage: its sample is filed
  # under the provider's account (the zai row of ak usage), never the CLI's.
  local samples="${BOX}/home/.local/state/agentkit/token-samples"
  rm -rf "${samples}"
  ak_split FAKE_MODE=headless FAKE_USAGE="9,1,0,0" FAKE_RESULT="ok" -- run claude-glm --cwd "${p}" --output-format json -- "q"
  expect_eq "a claude-glm run's sample is filed under zai, not claude" \
    "$(ls "${samples}" 2>/dev/null | paste -sd ' ' -)" "zai@default"
  rm -rf "${samples}"
  check "deeply nested CLI output leaves tokens null instead of crashing" "${AK_PY}" -c '
import sys; sys.path.insert(0, sys.argv[1] + "/lib"); import kinds, run
m = kinds.load()
deep = "[" * 200000
for cli in ("claude", "codex"):
    t = run._tokens_from(m.clis[cli]["run"]["tokens"], deep)
    assert all(v is None for v in t.values()), (cli, t)' "${ROOT}"
  ak_split FAKE_MODE=headless FAKE_RESULT="ok" -- run opencode --cwd "${p}" --output-format json -- "q"
  expect_eq "a CLI without a tokens table reports all-null fields" "$(envelope_field 'sorted(str(v) for v in d["tokens"].values())')" '["None", "None", "None", "None", "None"]'
  ak_split FAKE_MODE=headless FAKE_RESULT="$(printf 'x%.0s' $(seq 1 70000))" -- run claude --output-format json -- "q"
  expect_eq "a result over 64 KiB is cut and marked truncated" "$(envelope_field '[len(d["result_text"]), d["truncated"]]')" "[65536, true]"
  mkdir -p "${BOX}/home/.local/share/agentkit/profiles/claude/work"
  printf '{"oauthAccount":{}}\n' > "${BOX}/home/.local/share/agentkit/profiles/claude/work/.claude.json"
  ak_split FAKE_MODE=headless -- run claude @work --output-format json -- "q"
  expect_eq "the envelope names the profile" "$(envelope_field 'd["profile"]')" "@work"

  # --- exit codes ---------------------------------------------------------------------
  ak_split FAKE_MODE=headless FAKE_EXIT=9 -- run claude --output-format json -- "q"; status=$?
  expect_eq "exit 1 when the CLI exits non-zero (cli_exit keeps its code)" "${status}:$(envelope_field 'd["cli_exit"]')" "1:9"
  ak_split FAKE_MODE=headless FAKE_IS_ERROR=1 -- run claude --output-format json -- "q"; status=$?
  expect_eq "exit 1 when the CLI reports an error in its JSON" "${status}:$(envelope_field 'd["exit"]')" "1:1"
  ak_split FAKE_MODE=headless FAKE_IS_ERROR=1 -- run codex --output-format json -- "q"; status=$?
  expect_eq "exit 1 when codex reports turn.failed" "${status}" 1
  ak_split FAKE_MODE=headless FAKE_IS_ERROR=1 FAKE_RESULT="quota exhausted" -- run antigravity --output-format json -- "q"; status=$?
  expect_eq "exit 1 when agy reports a non-SUCCESS status, its error as result_text" \
    "${status}:$(envelope_field 'd["result_text"]')" "1:quota exhausted"
  ak_split FAKE_EXIT=4 -- run claude -- "q"; status=$?
  expect_eq "text mode: a failing CLI is exit 1" "${status}" 1
  for args in "claude" "claude -- " "claude --output-format yaml -- x" "claude --timeout soon -- x" "claude --bogus -- x" \
      "claude --cwd /nonexistent/dir -- x" "nope -- x" ""; do
    # shellcheck disable=SC2086
    ak_split -- run ${args}; status=$?
    expect_eq "usage error (exit 2): ak run ${args}" "${status}" 2
  done
  ak_split -- run claude --output-format json --bogus -- x; status=$?
  expect_eq "a usage error with --output-format json still prints one envelope" \
    "${status}:$(envelope_field '[d["exit"], d["cli_exit"], "error" in d]')" '2:[2, null, true]'
  box_new run-missing claude
  ak_split -- run codex --output-format json -- x; status=$?
  expect_eq "exit 3 when the CLI is not installed (envelope says so)" "${status}:$(envelope_field 'd["exit"]')" "3:3"
  run_box run
  rm -f "${BOX}/home/.claude.json"
  ak_split -- run claude -- x; status=$?
  expect_eq "exit 3 when the CLI is not logged in" "${status}" 3
  expect_has "the login hint names how to log in" "$(cat "${BOX}/err")" "not logged in for @default"
  ak_split -- run claude @ghost -- x; status=$?
  expect_eq "exit 3 when the profile does not exist" "${status}" 3
  ak_split AGENTKIT_ASSUME_TTY=1 -- run claude @ghost -- x; status=$?
  if [[ "${status}" -eq 3 && ! -e "${BOX}/home/.local/share/agentkit/profiles/claude/ghost" ]]; then
    pass "ak run never asks to create a profile, even at a terminal"
  else fail "ak run created or asked for a profile (exit ${status})"; fi
  box_new run-nokey
  ak_split -- run claude-glm -- x; status=$?
  expect_eq "exit 3 when the provider key is missing" "${status}" 3
  ak_split -- run cline-xai --output-format json -- x; status=$?
  expect_has "the missing-key envelope names the variable" "$(envelope_field 'd["error"]')" "XAI_API_KEY"
  run_box run

  # --- timeout and cancellation kill the whole process tree ------------------------------
  ak_split FAKE_SLEEP=30 FAKE_CHILD_PID="${BOX}/child.pid" -- run claude --timeout 1 --output-format json -- x; status=$?
  child="$(cat "${BOX}/child.pid" 2>/dev/null)"
  expect_eq "exit 4 on timeout (envelope too)" "${status}:$(envelope_field 'd["exit"]')" "4:4"
  sleep 0.3
  if [[ -n "${child}" ]] && ! kill -0 "${child}" 2>/dev/null; then pass "timeout kills the CLI's children too"; else fail "a grandchild survived the timeout (pid ${child})"; fi
  local t0 t1
  t0="$(date +%s)"
  ( cd "${BOX}/work" && exec env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" FAKE_SLEEP=30 \
      FAKE_CHILD_PID="${BOX}/child2.pid" bash "${ROOT}/bin/ak" run grok --output-format json -- x \
      </dev/null >"${BOX}/out" 2>"${BOX}/err" ) &
  pid=$!
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do [[ -s "${BOX}/child2.pid" ]] && break; sleep 0.2; done
  kill -TERM "${pid}"
  wait "${pid}"; status=$?
  t1="$(date +%s)"
  child="$(cat "${BOX}/child2.pid" 2>/dev/null)"
  expect_eq "exit 5 when ak run receives SIGTERM (envelope too)" "${status}:$(envelope_field 'd["exit"]')" "5:5"
  sleep 0.3
  if [[ -n "${child}" ]] && ! kill -0 "${child}" 2>/dev/null; then pass "cancellation kills the CLI's children too"; else fail "a grandchild survived cancellation (pid ${child})"; fi
  expect_eq "cancellation is prompt (well under the CLI's 30 s)" "$(( t1 - t0 < 10 ))" 1

  # --- no secret in what ak run prints ---------------------------------------------------
  run_box run
  ak_split FAKE_MODE=headless -- run claude-glm --output-format json -- x
  out="$(cat "${BOX}/out")"
  expect_lacks "the envelope never carries a key value" "${out}" "planted-zai-run"
  ak_split FAKE_MODE=headless -- run cline-xai --output-format json -- x
  expect_lacks "cline's auth step never reaches stdout" "$(cat "${BOX}/out")" "planted-xai-run"

  run_failover
}
