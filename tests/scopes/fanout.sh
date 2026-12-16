# shellcheck shell=bash
# `ak fanout` (lib/fanout.py): N tasks, each in its own git worktree on its
# own branch, on an account ak pick chooses, in parallel, one fanout-v1
# result. Runs through the real launcher in a sandbox home: two Claude
# accounts and one Codex account (exclusive) read from the loopback usage
# endpoint, the fake CLIs as the agents, a throwaway git repository.

fanout_git() {
  ( cd "$1" && env -i HOME="${BOX}/home" PATH="${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=kit GIT_AUTHOR_EMAIL=kit@example.invalid \
      GIT_COMMITTER_NAME=kit GIT_COMMITTER_EMAIL=kit@example.invalid git "${@:2}" ) 2>/dev/null
}

# fanout_routes <5h used by claude @a> <claude @b> <codex @solo>
fanout_routes() {
  "${AK_PY}" - "${BOX}/routes.json" "$1" "$2" "$3" <<'PY'
import json, sys
path, a, b, c = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
def claude(u):
    return {"json": {"five_hour": {"utilization": u, "resets_at": "2099-01-01T00:00:00Z"},
                     "seven_day": {"utilization": 10, "resets_at": "2099-01-05T00:00:00Z"}}}
routes = {"/claude": {"by_bearer": {"planted-fan-a-0x1": claude(a), "planted-fan-b-0x1": claude(b)}},
          "/codex": {"json": {"rate_limit": {"primary_window": {"used_percent": c, "reset_at": 4070908800},
                                             "secondary_window": {"used_percent": 5, "reset_at": 4071340800}}}}}
json.dump(routes, open(path, "w"))
PY
}

# fanout_tasks <file> <kind> <id...> — a task list, one task per id.
fanout_tasks() {
  "${AK_PY}" - "$@" <<'PY'
import json, sys
path, kind, ids = sys.argv[1], sys.argv[2], sys.argv[3:]
json.dump({"tasks": [{"id": i, "prompt": "do the %s task" % i, "kind": kind} for i in ids]}, open(path, "w"))
PY
}

fanout_run() {   # fanout_run [VAR=value...] -- <ak fanout run args...>: result in $BOX/out, status returned
  BOX_CWD="${FAN_REPO}" ak_split "${FAN_URLS[@]}" FAKE_MODE=headless "FAKE_LOG=${BOX}/log" "$@"
}

fanout_side_effects() {   # what a refused run must not have changed
  printf '%s|%s|%s' "$(find "${BOX}/home/.local/state/agentkit/fanout" -name run.json 2>/dev/null | wc -l | tr -d ' ')" \
    "$(fanout_git "${FAN_REPO}" worktree list | wc -l | tr -d ' ')" "$(fanout_git "${FAN_REPO}" branch --list 'ak/*' | wc -l | tr -d ' ')"
}

fanout_box() {
  local name tok dir
  box_new "$1" claude codex
  box_posture ask
  for name in a b; do
    tok="planted-fan-${name}-0x1"; dir="${BOX}/home/.local/share/agentkit/profiles/claude/${name}"
    mkdir -p "${dir}"
    printf '{"claudeAiOauth":{"accessToken":"%s","expiresAt":99999999999999,"scopes":["user:profile"],"subscriptionType":"max"}}' "${tok}" > "${dir}/.credentials.json"
    printf '{"oauthAccount":{"emailAddress":"x"}}\n' > "${dir}/.claude.json"
  done
  tok="planted-fan-codex-0x1"; dir="${BOX}/home/.local/share/agentkit/profiles/codex/solo"
  mkdir -p "${dir}"
  printf '{"OPENAI_API_KEY":null,"tokens":{"access_token":"%s"}}' "${tok}" > "${dir}/auth.json"
  FAN_REPO="${BOX}/repo"
  mkdir -p "${FAN_REPO}"
  fanout_git "${FAN_REPO}" init -q . >/dev/null
  echo base > "${FAN_REPO}/README"
  fanout_git "${FAN_REPO}" add README >/dev/null
  fanout_git "${FAN_REPO}" commit -q -m base >/dev/null
  FAN_BASE="$(fanout_git "${FAN_REPO}" rev-parse HEAD)"
  fanout_routes 10 50 20
  usage_server_start "${BOX}/routes.json"
  FAN_URLS=("AGENTKIT_USAGE_URL_ANTHROPIC_OAUTH=http://127.0.0.1:${USAGE_PORT}/claude"
            "AGENTKIT_USAGE_URL_CHATGPT_WHAM=http://127.0.0.1:${USAGE_PORT}/codex")
}

scope_fanout() {
  local status out run wt schema="${ROOT}/docs/schema/fanout-v1.json" tasks start elapsed record bad
  fanout_box fanout
  tasks="${BOX}/tasks.json"

  # --- two tasks, two lanes, one result ---------------------------------------
  fanout_tasks "${tasks}" claude auth docs
  : > "${BOX}/log"
  # FAKE_SLEEP keeps the first lane running (and its account leased) while the second one picks.
  fanout_run FAKE_SLEEP=1 FAKE_RESULT="lane done" FAKE_WRITE=made-by-the-agent.txt -- fanout run --tasks "${tasks}" --json; status=$?
  cp "${BOX}/out" "${BOX}/fan.json"
  expect_eq "fanout: every lane succeeded: exit 0" "${status}" 0
  expect_eq "fanout json: exactly one object that matches docs/schema/fanout-v1.json" \
    "$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schema}" "${BOX}/fan.json")" "valid"
  expect_eq "fanout json: one lane per task, in the order given, each on its own account" \
    "$(json_get "${BOX}/fan.json" '[[l["id"], l["kind"], l["profile"], l["exit"], l["result_text"]] for l in d["lanes"]]')" \
    '[["auth", "claude", "@a", 0, "lane done"], ["docs", "claude", "@b", 0, "lane done"]]'
  expect_eq "fanout json: the summary and the exit agree" "$(json_get "${BOX}/fan.json" '[d["summary"], d["exit"]]')" \
    '[{"failed": 0, "not_started": 0, "ok": 2}, 0]'
  run="$(json_get "${BOX}/fan.json" 'd["run_id"]')"
  expect_eq "fanout json: the base is the commit HEAD was on, the owner is fanout:<run id>" \
    "$(json_get "${BOX}/fan.json" '[d["base"], d["owner"]]')" "[\"${FAN_BASE}\", \"fanout:${run}\"]"
  expect_eq "fanout: each lane has its own branch ak/<run>/<id>, created from the base" \
    "$(fanout_git "${FAN_REPO}" for-each-ref --format='%(refname:short) %(objectname)' 'refs/heads/ak/' | tr '\n' ';')" \
    "ak/${run}/auth ${FAN_BASE};ak/${run}/docs ${FAN_BASE};"
  wt="$(json_get "${BOX}/fan.json" 'd["lanes"][0]["worktree"]')"
  expect_eq "fanout: each lane has its own worktree on that branch" \
    "$(fanout_git "${wt}" rev-parse --abbrev-ref HEAD):$(fanout_git "${FAN_REPO}" worktree list | wc -l | tr -d ' ')" "ak/${run}/auth:3"
  expect_eq "fanout: the agents ran inside their worktrees, one each" \
    "$(grep -c "^CWD=.*/${run}/wt/" "${BOX}/log"):$(grep '^CWD=' "${BOX}/log" | sort -u | wc -l | tr -d ' ')" "2:2"
  expect_eq "fanout json: what the agent left is reported, not judged (uncommitted file, no commit)" \
    "$(json_get "${BOX}/fan.json" '[[l["dirty"], l["commits_ahead"], l["head"] == d["base"]] for l in d["lanes"]]')" \
    '[[true, 0, true], [true, 0, true]]'
  check "fanout: ... and the file is in the lane's worktree, not in the repository" \
    bash -c '[[ -f "$1/made-by-the-agent.txt" && ! -e "$2/made-by-the-agent.txt" ]]' _ "${wt}" "${FAN_REPO}"
  expect_eq "fanout: it never merges or moves the repository: same branch, same commit, clean" \
    "$(fanout_git "${FAN_REPO}" rev-parse HEAD):$(fanout_git "${FAN_REPO}" status --porcelain | wc -l | tr -d ' ')" "${FAN_BASE}:0"
  expect_eq "fanout: every lease is released" "$(ak -- lease ls)" "no active lease"
  expect_eq "fanout: the lanes' ak ps records are gone once they end" \
    "$(find "${BOX}/home/.local/state/agentkit/sessions" -name 'run-*.json' 2>/dev/null | wc -l | tr -d ' ')" 0
  record="${BOX}/home/.local/state/agentkit/fanout/${run}/run.json"
  expect_eq "fanout record: 0600, finished, both lanes created with their paths" \
    "$(file_mode "${record}"):$(json_get "${record}" '[d["status"], d["repo"] == d["repo"], [[l["id"], l["created"], l["exit"]] for l in d["lanes"]]]')" \
    '600:["finished", true, [["auth", true, 0], ["docs", true, 0]]]'
  expect_eq "fanout record: the lanes' worktrees are the ones in the result" \
    "$(json_get "${record}" '[l["worktree"] for l in d["lanes"]]')" "$(json_get "${BOX}/fan.json" '[l["worktree"] for l in d["lanes"]]')"
  expect_eq "fanout: each lane's transcript is a private file" \
    "$(file_mode "$(json_get "${BOX}/fan.json" 'd["lanes"][0]["log"]')")" "600"
  expect_lacks "fanout: no login value in the result, the record or the logs" \
    "$(cat "${BOX}/fan.json" "${record}" "${BOX}/home/.local/state/agentkit/fanout/${run}/"*.log "${BOX}/err")" "planted-fan-"
  expect_has "fanout ls: the run is on record" "$(ak -- fanout ls)" "${run}  finished  2 lanes, 2 worktrees"
  expect_eq "fanout: the opt-out reaches every lane" "$(grep -c '^ARG=--permission-mode$' "${BOX}/log")" 2
  box_posture ""
  : > "${BOX}/log"
  fanout_run -- fanout run --tasks "${tasks}" --json
  expect_eq "fanout: by default every lane carries the CLI's autonomy flag (from providers.toml)" \
    "$(grep -c '^ARG=--dangerously-skip-permissions$' "${BOX}/log"):$(grep -c '^ARG=--permission-mode$' "${BOX}/log")" "2:0"
  : > "${BOX}/log"
  fanout_run -- fanout run --tasks "${tasks}" --ask --json
  expect_eq "fanout: --ask opts every lane out" \
    "$(grep -c '^ARG=--dangerously-skip-permissions$' "${BOX}/log"):$(grep -c '^ARG=--permission-mode$' "${BOX}/log")" "0:2"
  box_posture ask

  # --- text output, stdin, --base, --owner, --worktrees -------------------------
  out="$(BOX_CWD="${FAN_REPO}" ak "${FAN_URLS[@]}" FAKE_MODE=headless -- fanout run --tasks "${tasks}")"
  expect_has "fanout text: a summary line" "${out}" "2 ok, 0 failed, 0 not started"
  expect_has "fanout text: one line per lane with its account" "${out}" "exit 0  claude @a"
  echo second > "${FAN_REPO}/second.txt"; fanout_git "${FAN_REPO}" add second.txt >/dev/null; fanout_git "${FAN_REPO}" commit -q -m second >/dev/null
  BOX_CWD="${FAN_REPO}" box_pipe "${FAN_URLS[@]}" FAKE_MODE=headless -- bash "${ROOT}/bin/ak" fanout run --tasks - --base "${FAN_BASE}" \
    --owner test:lead --worktrees "${BOX}/trees" --json < "${tasks}" > "${BOX}/fan2.json" 2>/dev/null
  run="$(json_get "${BOX}/fan2.json" 'd["run_id"]')"
  expect_eq "fanout: --tasks - reads stdin, --base and --owner are honoured" \
    "$(json_get "${BOX}/fan2.json" '[d["base"], d["owner"], d["summary"]["ok"]]')" "[\"${FAN_BASE}\", \"test:lead\", 2]"
  expect_eq "fanout: --worktrees places the lanes under DIR/<run id>/<task id>" \
    "$(json_get "${BOX}/fan2.json" 'd["lanes"][1]["worktree"]')" "${BOX}/trees/${run}/docs"
  check "fanout: ... starting from the base, not from the newer HEAD" bash -c '[[ ! -e "$1/second.txt" ]]' _ "${BOX}/trees/${run}/docs"

  # --- ak ps --all sees the lanes of a run ------------------------------------------
  local lanes_seen fanpid
  fanout_tasks "${tasks}" claude seen
  ( cd "${FAN_REPO}" && exec env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off \
      AGENTKIT_PERMISSIONS=ask "${FAN_URLS[@]}" FAKE_MODE=headless FAKE_SLEEP=4 \
      bash "${ROOT}/bin/ak" fanout run --tasks "${tasks}" --json >"${BOX}/seen.json" 2>/dev/null ) &
  fanpid=$!; lanes_seen=""; tries=0
  while [[ ${tries} -lt 60 && -z "${lanes_seen}" ]]; do
    ak_split -- ps --all --json
    lanes_seen="$(json_get "${BOX}/out" '[s["run_id"] for s in d["sessions"] if s["mode"] == "run"]' 2>/dev/null | grep -v '^\[\]$' || true)"
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  wait "${fanpid}"
  expect_eq "fanout: while a lane runs, ak ps --all lists it with the run's id" "${lanes_seen}" "[\"$(json_get "${BOX}/seen.json" 'd["run_id"]')\"]"

  # --- a fan-out that fits a plan: --branch-prefix, --label, per-task limits -------------
  fanout_tasks "${tasks}" claude t-1 t-2
  fanout_run -- fanout run --tasks "${tasks}" --branch-prefix dwp/PLAN_014 --label PLAN_014 --json; status=$?
  expect_eq "fanout plan: lanes land on <prefix>/<id>; the label and prefix are echoed" \
    "${status}:$(json_get "${BOX}/out" '[d["label"], d["branch_prefix"], [l["branch"] for l in d["lanes"]]]')" \
    '0:["PLAN_014", "dwp/PLAN_014", ["dwp/PLAN_014/t-1", "dwp/PLAN_014/t-2"]]'
  expect_eq "fanout plan: the branches exist in the repository" \
    "$(fanout_git "${FAN_REPO}" branch --list 'dwp/PLAN_014/*' | wc -l | tr -d ' ')" 2
  run="$(json_get "${BOX}/out" 'd["run_id"]')"
  expect_eq "fanout plan: the record keeps the label and the prefix" \
    "$(json_get "${BOX}/home/.local/state/agentkit/fanout/${run}/run.json" '[d["label"], d["branch_prefix"]]')" '["PLAN_014", "dwp/PLAN_014"]'
  before="$(fanout_side_effects)"
  fanout_run -- fanout run --tasks "${tasks}" --branch-prefix dwp/PLAN_014 --json; status=$?
  expect_eq "fanout plan: a branch that already exists refuses the run (exit 2) before anything is created" \
    "${status}:$(fanout_side_effects)" "2:${before}"
  expect_has "fanout plan: ... naming the branch" "$(cat "${BOX}/err")" "branch dwp/PLAN_014/t-1 already exists"
  out="$(ak -- fanout clean "${run}")"; status=$?
  expect_eq "fanout plan: clean removes prefixed lanes and their branches" \
    "${status}:$(fanout_git "${FAN_REPO}" branch --list 'dwp/PLAN_014/*' | wc -l | tr -d ' ')" "0:0"
  fanout_run -- fanout run --tasks "${tasks}" --label "$(printf 'plan\tx')" --json; status=$?
  expect_eq "fanout plan: a label with a control character is a usage error" "${status}" 2
  for row in "--branch-prefix ../x" "--branch-prefix /x" ; do
    # shellcheck disable=SC2086  # the words of one command line
    fanout_run -- fanout run --tasks "${tasks}" ${row} --json; status=$?
    expect_eq "fanout plan: '${row}' is a usage error" "${status}" 2
  done
  "${AK_PY}" -c 'import json, sys; json.dump({"tasks": [{"id": "slow", "prompt": "x", "kind": "claude", "timeout": 1}]}, open(sys.argv[1], "w"))' "${tasks}"
  fanout_run FAKE_SLEEP=5 -- fanout run --tasks "${tasks}" --timeout 600 --failover 0 --json; status=$?
  expect_eq "fanout plan: a task's own timeout wins over --timeout (exit 4)" "${status}:$(json_get "${BOX}/out" 'd["lanes"][0]["exit"]')" "1:4"
  "${AK_PY}" -c 'import json, sys; json.dump({"tasks": [{"id": "picky", "prompt": "x", "kind": "claude", "exclude": ["@a"]}]}, open(sys.argv[1], "w"))' "${tasks}"
  fanout_run -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout plan: a task's own exclude keeps its lane off that account" "${status}:$(json_get "${BOX}/out" 'd["lanes"][0]["profile"]')" "0:@b"

  # --- the model policy reaches every lane ---------------------------------------------
  printf '[claude]\ndefault = "sonnet"\n[claude.classes]\nreasoning = "opus"\n' > "${BOX}/models.toml"
  "${AK_PY}" -c 'import json, sys; json.dump({"tasks": [{"id": "think", "prompt": "x", "kind": "claude", "class": "reasoning"}, {"id": "do", "prompt": "y", "kind": "claude"}]}, open(sys.argv[1], "w"))' "${tasks}"
  : > "${BOX}/log"
  fanout_run AGENTKIT_MODELS="${BOX}/models.toml" -- fanout run --tasks "${tasks}" --max-parallel 1 --json; status=$?
  expect_eq "fanout models: a task's class and the policy default reach the lanes' CLIs" \
    "${status}:$(grep -A1 '^ARG=--model$' "${BOX}/log" | grep -v -- '--model' | sed -n 's/^ARG=//p' | sort | tr '\n' ' ')" "0:opus sonnet "
  printf '[claude]\ndeny = ["*"]\ndefault = "sonnet"\n' > "${BOX}/models.toml"
  before="$(fanout_side_effects)"
  fanout_run AGENTKIT_MODELS="${BOX}/models.toml" -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout models: a lane the policy refuses stops the run (exit 2) before anything is created" \
    "${status}:$(fanout_side_effects)" "2:${before}"
  "${AK_PY}" -c 'import json, sys; json.dump({"tasks": [{"id": "a", "prompt": "x", "kind": "claude", "class": "thinking"}]}, open(sys.argv[1], "w"))' "${tasks}"
  fanout_run -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout models: an unknown class in a task is a usage error" "${status}" 2

  # --- the declared pool ---------------------------------------------------------
  fanout_tasks "${tasks}" claude one two
  fanout_run -- fanout run --tasks "${tasks}" --only @b --max-parallel 1 --json; status=$?
  expect_eq "fanout pool: --only keeps every lane inside the pool" \
    "${status}:$(json_get "${BOX}/out" '[l["profile"] for l in d["lanes"]]')" '0:["@b", "@b"]'
  fanout_run AGENTKIT_POOL=@b -- fanout run --tasks "${tasks}" --max-parallel 1 --json; status=$?
  expect_eq "fanout pool: AGENTKIT_POOL reaches every lane" \
    "${status}:$(json_get "${BOX}/out" '[l["profile"] for l in d["lanes"]]')" '0:["@b", "@b"]'
  fanout_run -- fanout run --tasks "${tasks}" --only @bad/name --json; status=$?
  expect_eq "fanout pool: a bad --only is a usage error" "${status}" 2

  # --- lanes in parallel, an exclusive account one lane at a time -----------------
  fanout_tasks "${tasks}" claude one two three
  start="$("${AK_PY}" -c 'import time; print(time.time())')"
  fanout_run FAKE_SLEEP=3 -- fanout run --tasks "${tasks}" --json; status=$?
  elapsed="$("${AK_PY}" -c 'import sys, time; print(int(time.time() - float(sys.argv[1])))' "${start}")"
  check "fanout: three 3-second lanes run in parallel (well under 9 seconds: ${elapsed}s)" test "${status}" -eq 0 -a "${elapsed}" -lt 8
  fanout_tasks "${tasks}" claude one two
  start="$("${AK_PY}" -c 'import time; print(time.time())')"
  fanout_run FAKE_SLEEP=2 -- fanout run --tasks "${tasks}" --max-parallel 1 --json
  elapsed="$("${AK_PY}" -c 'import sys, time; print(int(time.time() - float(sys.argv[1])))' "${start}")"
  check "fanout: --max-parallel 1 runs them one after the other (${elapsed}s)" test "${elapsed}" -ge 4
  fanout_tasks "${tasks}" codex left right
  start="$("${AK_PY}" -c 'import time; print(time.time())')"
  fanout_run FAKE_SLEEP=2 -- fanout run --tasks "${tasks}" --json; status=$?
  elapsed="$("${AK_PY}" -c 'import sys, time; print(int(time.time() - float(sys.argv[1])))' "${start}")"
  expect_eq "fanout: two lanes on the one Codex account both finish" \
    "${status}:$(json_get "${BOX}/out" '[[l["kind"], l["profile"], l["exit"]] for l in d["lanes"]]')" \
    '0:[["codex", "@solo", 0], ["codex", "@solo", 0]]'
  check "fanout: ... one at a time: an exclusive account never carries two lanes (${elapsed}s)" test "${elapsed}" -ge 4

  # --- failures -----------------------------------------------------------------
  fanout_tasks "${tasks}" claude good bad
  # A lane that is still running holds its account's lease, so the next lane lands on the other account.
  fanout_run FAKE_SLEEP=1 FAKE_FAIL_FOR=/claude/b -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout: a lane that failed makes the run exit 1, the other lane's result stands" \
    "${status}:$(json_get "${BOX}/out" '[[l["id"], l["profile"], l["exit"]] for l in d["lanes"]]'):$(json_get "${BOX}/out" 'd["summary"]')" \
    '1:[["good", "@a", 0], ["bad", "@b", 1]]:{"failed": 1, "not_started": 0, "ok": 1}'
  fanout_tasks "${tasks}" claude-glm x y
  fanout_run -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout: when no lane can get an account nothing starts: exit 3" \
    "${status}:$(json_get "${BOX}/out" '[d["summary"], [[l["exit"], l["profile"], l["attempts"]] for l in d["lanes"]]]')" \
    '3:[{"failed": 0, "not_started": 2, "ok": 0}, [[3, null, []], [3, null, []]]]'
  expect_has "fanout: ... and each lane says why" "$(json_get "${BOX}/out" 'd["lanes"][0]["error"]')" "no claude-glm account has room"
  fanout_run -- fanout run --tasks "${tasks}" --fallback claude --json; status=$?
  expect_eq "fanout: --fallback lets a lane use the next kind" \
    "${status}:$(json_get "${BOX}/out" '[[l["kind"], l["exit"]] for l in d["lanes"]]')" '0:[["claude", 0], ["claude", 0]]'
  mkdir -p "${BOX}/plain"
  FAN_REPO_SAVED="${FAN_REPO}"; FAN_REPO="${BOX}/plain"
  fanout_run -- fanout run --tasks "${tasks}" --json; status=$?
  FAN_REPO="${FAN_REPO_SAVED}"
  expect_eq "fanout: outside a git repository nothing starts: exit 3" "${status}" 3
  expect_has "fanout: ... with the reason" "$(cat "${BOX}/err")" "runs inside a git repository"
  check "fanout: without git nothing starts either (exit 3, no crash)" "${AK_PY}" -c '
import sys
sys.path.insert(0, sys.argv[1])
import fanout
from common import AkError
try:
    fanout.repository({"PATH": "/nonexistent", "HOME": "/nonexistent"}, ".")
except AkError as exc:
    sys.exit(0 if exc.code == 3 and "needs git" in str(exc) else 1)
sys.exit(1)' "${ROOT}/lib"

  # --- bad input is refused before anything is created --------------------------------
  local before
  before="$(fanout_side_effects)"
  bad="${BOX}/bad.json"
  local -a cases=(
    '{"tasks": []}|an empty list'
    '{"tasks": [{"id": "a", "prompt": "x", "kind": "claude"}, {"id": "a", "prompt": "y", "kind": "claude"}]}|a repeated id'
    '{"tasks": [{"id": "Bad Id", "prompt": "x", "kind": "claude"}]}|an id of the wrong form'
    '{"tasks": [{"id": "../up", "prompt": "x", "kind": "claude"}]}|an id that is a path'
    '{"tasks": [{"id": "a", "prompt": "   ", "kind": "claude"}]}|an empty prompt'
    '{"tasks": [{"id": "a", "prompt": "--dangerously-skip-permissions", "kind": "claude"}]}|a prompt that looks like an option'
    '{"tasks": [{"id": "a", "prompt": "x", "kind": "nope"}]}|an unknown kind'
    '{"tasks": [{"id": "a", "prompt": "x"}]}|a task with no kind and no --kind'
    '{"tasks": [{"id": "a", "prompt": "x", "kind": "claude", "cwd": "/"}]}|a key it does not know'
    '{"tasks": "all of them"}|a tasks value that is not a list'
    '{ not json|text that is not JSON'
  )
  local row
  for row in "${cases[@]}"; do
    printf '%s' "${row%|*}" > "${bad}"
    fanout_run -- fanout run --tasks "${bad}" --json; status=$?
    expect_eq "fanout input: ${row##*|} is a usage error" "${status}" 2
  done
  "${AK_PY}" -c 'import json, sys; json.dump({"tasks": [{"id": "t%d" % i, "prompt": "x", "kind": "claude"} for i in range(17)]}, open(sys.argv[1], "w"))' "${bad}"
  fanout_run -- fanout run --tasks "${bad}" --json; status=$?
  expect_eq "fanout input: seventeen tasks is a usage error" "${status}" 2
  fanout_tasks "${tasks}" claude ok
  for row in "--tasks ${BOX}/missing.json" "--tasks ${tasks} --base no-such-ref" "--tasks ${tasks} --base --upload-pack=x" \
      "--tasks ${tasks} --max-parallel 0" "--tasks ${tasks} --failover 9" "--tasks ${tasks} --timeout -1" \
      "--tasks ${tasks} --owner bad^owner" "--tasks ${tasks} --fallback nope" "--tasks ${tasks} --bogus" "--json"; do
    # shellcheck disable=SC2086  # the words of one command line
    fanout_run -- fanout run ${row} --json; status=$?
    expect_eq "fanout input: 'ak fanout run ${row#--tasks "${tasks}" }' is a usage error" "${status}" 2
  done
  expect_eq "fanout input: none of the refused runs left a record, a worktree or a branch" "$(fanout_side_effects)" "${before}"
  ak_split -- fanout bogus; status=$?
  expect_eq "fanout: an unknown verb is a usage error" "${status}" 2
  expect_has "fanout: --help prints the grammar" "$(ak -- fanout --help)" "ak fanout run --tasks FILE|-"
  expect_has "fanout: ak --help lists the command" "$(ak -- --help)" "ak fanout run --tasks FILE|-"

  # --- removing things: the proof of ownership, the reset, clean (real git, no launcher) ---
  py_checks fanout_checks.py

  # --- a lane survives a spent account ----------------------------------------------
  # ak pick believes the cache (@a roomy); a fresh reading then says @a is full.
  local lanefile
  fanout_tasks "${tasks}" claude solo
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null; fanout_routes 100 50 20
  fanout_run FAKE_FAIL_FOR=/claude/a FAKE_WRITE=attempt.txt FAKE_RESULT="second try" -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout failover: the lane moves to another account and succeeds" \
    "${status}:$(json_get "${BOX}/out" '[[l["profile"], l["exit"], l["result_text"]] for l in d["lanes"]]')" '0:[["@b", 0, "second try"]]'
  expect_eq "fanout failover: every attempt of the lane is in its attempts" \
    "$(json_get "${BOX}/out" '[[a["profile"], a["exit"], a["reason"]] for a in d["lanes"][0]["attempts"]]')" \
    '[["@a", 1, "account spent"], ["@b", 0, null]]'
  lanefile="$(json_get "${BOX}/out" 'd["lanes"][0]["worktree"]')/attempt.txt"
  expect_eq "fanout failover: the second attempt started from a clean worktree (one line, not two)" \
    "$(wc -l < "${lanefile}" | tr -d ' ')" 1
  expect_eq "fanout failover: no lease is left behind" "$(ak -- lease ls)" "no active lease"
  fanout_tasks "${tasks}" claude first later
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null; fanout_routes 100 50 20
  : > "${BOX}/log"
  fanout_run FAKE_FAIL_FOR=/claude/a FAKE_WRITE=attempt.txt -- fanout run --tasks "${tasks}" --max-parallel 1 --json; status=$?
  expect_eq "fanout failover: a spent account is left out for the rest of the run" \
    "${status}:$(json_get "${BOX}/out" '[[a["profile"] for a in l["attempts"]] for l in d["lanes"]]')" '0:[["@a", "@b"], ["@b"]]'
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null; fanout_routes 100 100 20
  fanout_tasks "${tasks}" claude solo
  fanout_run FAKE_FAIL_FOR=/claude/ FAKE_WRITE=attempt.txt -- fanout run --tasks "${tasks}" --json; status=$?
  expect_eq "fanout failover: one further attempt by default, then the lane has failed" \
    "${status}:$(json_get "${BOX}/out" '[[a["profile"], a["exit"], a["reason"]] for a in d["lanes"][0]["attempts"]]')" \
    '1:[["@a", 1, "account spent"], ["@b", 1, null]]'
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null; fanout_routes 100 50 20
  fanout_run FAKE_FAIL_FOR=/claude/a FAKE_WRITE=attempt.txt -- fanout run --tasks "${tasks}" --failover 0 --json; status=$?
  expect_eq "fanout failover: --failover 0 never moves a lane" \
    "${status}:$(json_get "${BOX}/out" '[[a["profile"], a["exit"], a["reason"]] for a in d["lanes"][0]["attempts"]]')" '1:[["@a", 1, null]]'
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null
  fanout_run FAKE_FAIL_FOR=/claude/a FAKE_WRITE=attempt.txt -- fanout run --tasks "${tasks}" --failover 2 --json; status=$?
  expect_eq "fanout failover: a failure on an account that still has room is not retried" \
    "${status}:$(json_get "${BOX}/out" '[[a["profile"], a["exit"], a["reason"]] for a in d["lanes"][0]["attempts"]]')" '1:[["@a", 1, null]]'
  expect_eq "fanout failover: ... and what the agent left stays in the worktree" \
    "$(wc -l < "$(json_get "${BOX}/out" 'd["lanes"][0]["worktree"]')/attempt.txt" | tr -d ' ')" 1

  # --- cancellation --------------------------------------------------------------------
  local pid seen tries
  fanout_tasks "${tasks}" claude slow slower
  fanout_routes 10 50 20; ak "${FAN_URLS[@]}" -- usage claude >/dev/null
  ( cd "${FAN_REPO}" && exec env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off \
      AGENTKIT_PERMISSIONS=ask "${FAN_URLS[@]}" FAKE_MODE=headless FAKE_SLEEP=30 "FAKE_CHILD_PID=${BOX}/grandchild.pid" \
      bash "${ROOT}/bin/ak" fanout run --tasks "${tasks}" --json >"${BOX}/cancel.json" 2>/dev/null ) &
  pid=$!; seen=0; tries=0
  while [[ ${tries} -lt 100 && "${seen}" -lt 2 ]]; do
    seen="$(ak -- lease ls | grep -c 'fanout:' || true)"
    tries=$((tries + 1))
    "${AK_PY}" -c 'import time; time.sleep(0.1)'
  done
  expect_eq "fanout cancel: both lanes were running, each with its lease" "${seen}" 2
  kill -TERM "${pid}" 2>/dev/null
  wait "${pid}"; status=$?
  expect_eq "fanout cancel: SIGTERM ends the run with exit 5, in one JSON object" \
    "${status}:$(json_get "${BOX}/cancel.json" '[d["exit"], [l["exit"] for l in d["lanes"]]]')" '5:[5, [5, 5]]'
  expect_eq "fanout cancel: every lease is released" "$(ak -- lease ls)" "no active lease"
  check "fanout cancel: the lanes' process trees are gone" bash -c '! kill -0 "$(cat "$1")" 2>/dev/null' _ "${BOX}/grandchild.pid"
  run="$(json_get "${BOX}/cancel.json" 'd["run_id"]')"
  expect_eq "fanout cancel: the record says so and still lists both worktrees" \
    "$(json_get "${BOX}/home/.local/state/agentkit/fanout/${run}/run.json" '[d["status"], [l["created"] for l in d["lanes"]]]')" \
    '["cancelled", [true, true]]'
  expect_has "fanout ls: a cancelled run is listed as cancelled" "$(ak -- fanout ls)" "${run}  cancelled  2 lanes, 2 worktrees"

  # --- ak fanout clean, through the launcher ---------------------------------------------
  out="$(BOX_CWD="${FAN_REPO}" ak -- fanout clean "${run}")"; status=$?
  expect_eq "fanout clean: a finished run with nothing in its lanes is removed (exit 0)" "${status}" 0
  expect_has "fanout clean: it says what it removed" "${out}" "removed  slow"
  expect_has "fanout clean: ... and that the run is gone" "${out}" "run ${run} removed"
  expect_eq "fanout clean: its worktrees, branches and record are gone" \
    "$(fanout_git "${FAN_REPO}" branch --list "ak/${run}/*" | wc -l | tr -d ' '):$(test -e "${BOX}/home/.local/state/agentkit/fanout/${run}" && echo there || echo gone)" "0:gone"
  fanout_tasks "${tasks}" claude keepme
  fanout_run FAKE_WRITE=work-in-progress.txt -- fanout run --tasks "${tasks}" --json
  run="$(json_get "${BOX}/out" 'd["run_id"]')"; wt="$(json_get "${BOX}/out" 'd["lanes"][0]["worktree"]')"
  out="$(ak -- fanout clean "${run}")"; status=$?
  expect_eq "fanout clean: uncommitted work in a lane is kept (exit 1)" "${status}:$(test -f "${wt}/work-in-progress.txt" && echo there)" "1:there"
  expect_has "fanout clean: ... and named, with how to remove it" "${out}" "has uncommitted changes (--discard removes it)"
  fanout_git "${wt}" add work-in-progress.txt >/dev/null; fanout_git "${wt}" commit -q -m "lane work" >/dev/null
  out="$(ak -- fanout clean "${run}")"; status=$?
  expect_eq "fanout clean: committed work in a lane is kept too (exit 1)" "${status}" 1
  expect_has "fanout clean: ... naming the branch and its commits" "${out}" "branch ak/${run}/keepme holds 1 commit not on the base"
  out="$(ak -- fanout clean "${run}" --discard)"; status=$?
  expect_eq "fanout clean: --discard removes it" "${status}:$(test -e "${wt}" || echo gone)" "0:gone"
  ak_split -- fanout clean "${run}"; status=$?
  expect_eq "fanout clean: a run that is not on record is exit 3" "${status}" 3
  ak_split -- fanout clean; status=$?
  expect_eq "fanout clean: without a run id it is a usage error" "${status}" 2
  ak_split -- fanout clean "../${run}"; status=$?
  expect_eq "fanout clean: something that is not a run id is a usage error" "${status}" 2
  expect_eq "fanout: after all of it the repository is where it was, and clean" \
    "$(fanout_git "${FAN_REPO}" status --porcelain | wc -l | tr -d ' ')" "0"
  usage_server_stop
}
