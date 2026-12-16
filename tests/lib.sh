# shellcheck shell=bash
# Helpers shared by every scope in tests/scopes/. Sourced by tests/run.sh,
# which defines ROOT, TESTS, FAKES, SANDBOX, BASE_PATH and pass/fail/skip.
#
# A "box" is one isolated world for a group of checks:
#   $BOX/home   the HOME every command sees
#   $BOX/bin    the fakes visible on PATH (all seven unless removed)
#   $BOX/work   a working directory
# Commands run under `env -i`: nothing from the developer's environment
# (real keys, real CLI homes, real PATH) can reach the kit or a fake. The
# host's /etc/os-release cannot either: every box reads a missing os-release
# (no distribution integration), and the omarchy scope passes its own.

ALL_CLIS="claude codex agent opencode pi cline grok agy qwen"

# box_new <name> [cli...] — a fresh box; the named fakes (default: all).
box_new() {
  BOX="${SANDBOX}/$1"
  BOX_POSTURE=""
  shift
  rm -rf "${BOX}"
  mkdir -p "${BOX}/home" "${BOX}/bin" "${BOX}/work" "${BOX}/tmp"
  cp "${FAKES}/_fake.sh" "${BOX}/bin/"
  local c
  local -a clis=("$@")
  # shellcheck disable=SC2206  # ALL_CLIS is a fixed word list
  [[ ${#clis[@]} -gt 0 ]] || clis=(${ALL_CLIS})
  for c in "${clis[@]}"; do
    cp "${FAKES}/${c}" "${BOX}/bin/${c}"
  done
}

# BOX_POSTURE=ask|auto — a box-wide AGENTKIT_PERMISSIONS for every command
# the box runs (empty: the kit's default, autonomy). Scopes that pin exact
# argv grammar set BOX_POSTURE=ask so the autonomy flag does not enter every
# expectation; the permissions scope owns the default. A VAR=value passed to
# a helper still wins (env -i keeps the last assignment).
# box_posture ask|auto|"" — set the box-wide posture (see BOX_POSTURE above).
box_posture() {
  BOX_POSTURE="$1"
}

posture_env() {
  POSTURE=()
  if [[ -n "${BOX_POSTURE:-}" ]]; then POSTURE=("AGENTKIT_PERMISSIONS=${BOX_POSTURE}"); fi
}

# box_env_file <line...> — the box's kit env file (mode 600).
box_env_file() {
  mkdir -p "${BOX}/home/.config/agentkit"
  printf '%s\n' "$@" > "${BOX}/home/.config/agentkit/env"
  chmod 600 "${BOX}/home/.config/agentkit/env"
}

# box_run [VAR=value...] -- <command...> — runs a command inside the box
# (cwd $BOX/work unless BOX_CWD is set), stdin closed, stdout+stderr merged.
box_run() {
  local -a envs=() POSTURE=()
  posture_env
  while [[ $# -gt 0 && "$1" != "--" ]]; do envs+=("$1"); shift; done
  [[ "${1:-}" == "--" ]] && shift
  ( cd "${BOX_CWD:-${BOX}/work}" && env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" \
      TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" ${POSTURE[@]+"${POSTURE[@]}"} ${envs[@]+"${envs[@]}"} "$@" </dev/null 2>&1 )
}

# box_pipe [VAR=value...] -- <command...> — like box_run, but stdin is the
# caller's (to answer a [y/N] question through a pipe).
box_pipe() {
  local -a envs=() POSTURE=()
  posture_env
  while [[ $# -gt 0 && "$1" != "--" ]]; do envs+=("$1"); shift; done
  [[ "${1:-}" == "--" ]] && shift
  ( cd "${BOX_CWD:-${BOX}/work}" && env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" \
      TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" ${POSTURE[@]+"${POSTURE[@]}"} ${envs[@]+"${envs[@]}"} "$@" 2>&1 )
}

# ak [VAR=value...] -- <ak args...> — runs bin/ak in the box (merged output).
ak() {
  local -a envs=()
  while [[ $# -gt 0 && "$1" != "--" ]]; do envs+=("$1"); shift; done
  [[ "${1:-}" == "--" ]] && shift
  box_run ${envs[@]+"${envs[@]}"} -- bash "${ROOT}/bin/ak" "$@"
}

# ak_split [VAR=value...] -- <ak args...> — stdout to $BOX/out, stderr to
# $BOX/err; returns the exit status.
ak_split() {
  local -a envs=() POSTURE=()
  posture_env
  while [[ $# -gt 0 && "$1" != "--" ]]; do envs+=("$1"); shift; done
  [[ "${1:-}" == "--" ]] && shift
  ( cd "${BOX_CWD:-${BOX}/work}" && env -i HOME="${BOX}/home" PATH="${BOX}/bin:${BASE_PATH}" \
      TMPDIR="${BOX}/tmp" AGENTKIT_KEYCHAIN=off AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" ${POSTURE[@]+"${POSTURE[@]}"} ${envs[@]+"${envs[@]}"} bash "${ROOT}/bin/ak" "$@" \
      </dev/null >"${BOX}/out" 2>"${BOX}/err" )
}

# The ARG= lines of a fake's record, joined by "|" (exact argv, boundaries kept).
argv_of() {
  printf '%s\n' "$1" | sed -n 's/^ARG=//p' | paste -sd '|' -
}

# grammar_argv <ak output> — argv_of without the posture segment a launch
# under the opt-out carries (each CLI's explicit ask flag, providers.toml
# `ask`): for the scopes that check argv grammar under `box_posture ask`.
# The permissions scope owns the posture and asserts the full argv.
grammar_argv() {
  argv_of "$1" | sed -e 's/^--permission-mode|default$//' -e 's/^--permission-mode|default|//' \
    -e 's/|--permission-mode|default$//' -e 's/|--permission-mode|default|/|/' \
    -e 's/^--ask-for-approval|on-request|--sandbox|workspace-write$//' -e 's/^--ask-for-approval|on-request|--sandbox|workspace-write|//' \
    -e 's/|--ask-for-approval|on-request|--sandbox|workspace-write$//' -e 's/|--ask-for-approval|on-request|--sandbox|workspace-write|/|/'
}

# check <name> <command...> — pass when the command succeeds (output hidden).
check() {
  local name="$1"
  shift
  if "$@" >/dev/null 2>&1; then pass "${name}"; else fail "${name}"; fi
}

# expect_eq <name> <got> <want>
expect_eq() {
  if [[ "$2" == "$3" ]]; then pass "$1"; else fail "$1: got '$2', want '$3'"; fi
}

# expect_line <name> <text> <exact line>
expect_line() {
  if printf '%s\n' "$2" | grep -qxF -- "$3"; then pass "$1"; else fail "$1: no line '$3' in: $(printf '%s' "$2" | tr '\n' ' ' | cut -c1-400)"; fi
}

# expect_has <name> <text> <substring>
expect_has() {
  if [[ "$2" == *"$3"* ]]; then pass "$1"; else fail "$1: '$3' not in: $(printf '%s' "$2" | tr '\n' ' ' | cut -c1-400)"; fi
}

# expect_lacks <name> <text> <substring>
expect_lacks() {
  if [[ "$2" != *"$3"* ]]; then pass "$1"; else fail "$1: unexpected '$3' in output"; fi
}

# file_mode <path> — octal permission bits (BSD and GNU stat).
file_mode() {
  # GNU first: on Linux `stat -f` is filesystem status and "succeeds".
  stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1" 2>/dev/null
}

# json_get <file|-> <python expression over `d`> — prints the value.
json_get() {
  local src="$1" expr="$2" tmp=""
  if [[ "${src}" == "-" ]]; then
    tmp="$(mktemp "${SANDBOX}/json.XXXXXX")"
    cat > "${tmp}"
    src="${tmp}"
  fi
  "${AK_PY}" -c '
import json, sys
d = json.load(open(sys.argv[1]))
v = eval(sys.argv[2], {"d": d})
print(json.dumps(v) if not isinstance(v, str) else v)' "${src}" "${expr}"
  local status=$?
  [[ -n "${tmp}" ]] && rm -f "${tmp}"
  return "${status}"
}

# py_checks <tests/py/script.py> [args...] — runs a python check script
# (with the interpreter under test) and folds its `ok …` / `FAIL …` lines
# into the counters. A crash is a failure, with its last line.
py_checks() {
  local script="$1" out line status
  shift
  out="$(cd "${SANDBOX}" && env -i HOME="${HOME}" PATH="${BASE_PATH}" AGENTKIT_KEYCHAIN=off AGENTKIT_OS_RELEASE="${SANDBOX}/os-release.none" "${AK_PY}" "${ROOT}/tests/py/${script}" "$@" 2>&1)"
  status=$?
  while IFS= read -r line; do
    case "${line}" in
      "ok "*) pass "${line#ok }" ;;
      "FAIL "*) fail "${line#FAIL }" ;;
    esac
  done <<<"${out}"
  if [[ "${status}" -ne 0 ]]; then
    fail "${script} crashed (exit ${status}): $(printf '%s\n' "${out}" | tail -1)"
  fi
}

# usage_server_start <routes.json> — starts the fake endpoint; sets USAGE_PORT
# and USAGE_PID. The routes file is re-read on every request.
usage_server_start() {
  local routes="$1" portfile="${BOX}/port" errfile="${BOX}/server.err" _
  # A cold python start on a slow CI runner can take many seconds, and a
  # start can die outright: wait up to 60s per attempt, retry once if the
  # process is gone, and keep its stderr so a failure says why.
  for _ in 1 2; do
    rm -f "${portfile}"
    "${AK_PY}" "${ROOT}/tests/py/fake_usage_server.py" --routes "${routes}" --port-file "${portfile}" --log "${BOX}/server.log" \
      >/dev/null 2>"${errfile}" &
    USAGE_PID=$!
    for _ in $(seq 1 240); do
      [[ -s "${portfile}" ]] && break
      kill -0 "${USAGE_PID}" 2>/dev/null || break
      sleep 0.25
    done
    [[ -s "${portfile}" ]] && break
    kill "${USAGE_PID}" 2>/dev/null
  done
  USAGE_PORT="$(cat "${portfile}" 2>/dev/null)"
  export USAGE_PORT
  [[ -n "${USAGE_PORT}" ]] || fail "the fake usage endpoint did not start (2 attempts, 60s each): $(tail -3 "${errfile}" 2>/dev/null | tr '\n' ' ')"
}

usage_server_stop() {
  [[ -n "${USAGE_PID:-}" ]] && kill "${USAGE_PID}" 2>/dev/null
  wait "${USAGE_PID:-0}" 2>/dev/null
  USAGE_PID=""
}
