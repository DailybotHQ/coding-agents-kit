# shellcheck shell=bash
# `ak pick --kinds` (lib/pick.py): the cross-kind priority pick for daemons
# (pick-v2) — the first kind of the list with a qualifying account wins, the
# JSON carries the exact launch argv, and nothing prompts. Runs through the
# real launcher in a sandbox home against the loopback fake usage endpoint,
# with several Claude accounts whose numbers differ (the pick.sh setup), plus
# a kind with no login (claude-glm) to exercise the fall-through.

scope_pick_kinds() {
  local doc status out schema="${ROOT}/docs/schema/pick-v2.json"
  box_new pick claude
  local t0="planted-pick-default-0x1" t1="planted-pick-work-0x1" t2="planted-pick-two-0x1" name tok dir
  for name in default work 2; do
    case "${name}" in default) tok="${t0}"; dir="${BOX}/home/.claude" ;; work) tok="${t1}"; dir="${BOX}/home/.local/share/agentkit/profiles/claude/work" ;;
      2) tok="${t2}"; dir="${BOX}/home/.local/share/agentkit/profiles/claude/2" ;; esac
    mkdir -p "${dir}"
    printf '{"claudeAiOauth":{"accessToken":"%s","expiresAt":99999999999999,"scopes":["user:profile"],"subscriptionType":"max"}}' "${tok}" > "${dir}/.credentials.json"
  done
  "${AK_PY}" - "${BOX}/routes.json" "${t0}" "${t1}" "${t2}" <<'PY'
import json, sys
path, t0, t1, t2 = sys.argv[1:]
def c(a, b):
    return {"json": {"five_hour": {"utilization": a, "resets_at": "2099-01-01T00:00:00Z"}, "seven_day": {"utilization": b, "resets_at": "2099-01-05T00:00:00Z"}}}
json.dump({"/claude": {"by_bearer": {t0: c(10, 85), t1: c(55, 20), t2: c(91, 30)}}}, open(path, "w"))
PY
  usage_server_start "${BOX}/routes.json"
  local url="AGENTKIT_USAGE_URL_ANTHROPIC_OAUTH=http://127.0.0.1:${USAGE_PORT}/claude"

  # The fall-through: claude-glm has no login in the sandbox, so the SECOND
  # kind of the list wins and priority_index says so.
  ak_split "${url}" -- pick --kinds claude-glm,claude --json; status=$?
  doc="${BOX}/kinds.json"; cp "${BOX}/out" "${doc}"
  expect_eq "pick kinds: exit 0 when a later kind qualifies" "${status}" 0
  out="$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schema}" "${doc}")"
  expect_eq "pick kinds: --json matches docs/schema/pick-v2.json" "${out}" "valid"
  expect_eq "pick kinds: the winner is the second kind of the list" "$(json_get "${doc}" '[d["kind"], d["priority_index"], d["profile"]]')" '["claude", 1, "@work"]'
  expect_eq "pick kinds: qualifies is true on a winner" "$(json_get "${doc}" 'd["qualifies"]')" 'true'
  expect_eq "pick kinds: launch argv is the exact interactive command" "$(json_get "${doc}" 'd["launch"]["argv"]')" '["ak", "claude", "@work"]'
  expect_eq "pick kinds: env_names empty on the default path" "$(json_get "${doc}" 'd["launch"]["env_names"]')" '[]'
  expect_eq "pick kinds: permissions reports ak's default (auto)" "$(json_get "${doc}" 'd["launch"]["permissions"]')" 'auto'
  expect_eq "pick kinds: model null without --model-for" "$(json_get "${doc}" 'd["model"]')" 'null'

  # A model for the winning kind rides the launch argv head-level (before
  # any --), so it goes through the CLI's model_flag mapping and checks.
  ak_split "${url}" -- pick --kinds claude-glm,claude --model-for claude=sonnet --json; status=$?
  cp "${BOX}/out" "${doc}"
  expect_eq "pick kinds: --model-for sets the model" "$(json_get "${doc}" 'd["model"]')" 'sonnet'
  expect_eq "pick kinds: the model rides the launch argv head-level" "$(json_get "${doc}" 'd["launch"]["argv"]')" '["ak", "claude", "@work", "--model", "sonnet"]'

  # The declared pool: --only, or AGENTKIT_POOL, keeps every choice inside it.
  ak_split "${url}" -- pick --kinds claude-glm,claude --only @2 --json; status=$?
  expect_eq "pick pool: --kinds with --only picks inside the pool (@2), not the roomiest (@work)" \
    "${status}:$(json_get "${BOX}/out" 'd["profile"]')" "0:@2"
  ak_split "${url}" AGENTKIT_POOL=@2,@default -- pick claude --count 3 --json; status=$?
  expect_eq "pick pool: AGENTKIT_POOL does the same for the single-kind pick" \
    "${status}:$(json_get "${BOX}/out" '[c["profile"] for c in d["chosen"]]')" '0:["@2", "@default"]'
  ak_split "${url}" AGENTKIT_POOL=@2 -- pick claude --only @work --json; status=$?
  expect_eq "pick pool: --only wins over AGENTKIT_POOL" "${status}:$(json_get "${BOX}/out" '[c["profile"] for c in d["chosen"]]')" '0:["@work"]'
  ak_split "${url}" -- pick claude --only @nobody; status=$?
  expect_eq "pick pool: a pool with no account here is exit 1" "${status}" 1
  expect_has "pick pool: ... and the message names the pool" "$(cat "${BOX}/err")" "The pool is @nobody."
  ak_split "${url}" AGENTKIT_POOL=@bad/name -- pick claude; status=$?
  expect_eq "pick pool: a bad AGENTKIT_POOL is a usage error" "${status}" 2

  # The model policy: --class rides the launch argv; a kind the policy refuses is skipped.
  printf '[claude.classes]\nreasoning = "opus"\n[claude-glm]\nfloor = "9"\ndefault = "glm-5.4"\n' > "${BOX}/models.toml"
  ak_split "${url}" AGENTKIT_MODELS="${BOX}/models.toml" -- pick --kinds claude --class reasoning --json; status=$?
  expect_eq "pick models: with --class the launch argv carries --class, not a model" \
    "${status}:$(json_get "${BOX}/out" '[d["class"], d["model"], d["launch"]["argv"]]')" '0:["reasoning", null, ["ak", "claude", "@work", "--class", "reasoning"]]'
  ak_split "${url}" AGENTKIT_MODELS="${BOX}/models.toml" ZAI_CODING_API_KEY=planted-zai-models -- pick --kinds claude-glm,claude --class execution --class-for claude=execution --json; status=$?
  expect_eq "pick models: a kind the policy refuses (below its floor) is skipped for the next" \
    "${status}:$(json_get "${BOX}/out" '[d["kind"], d["class"]]')" '0:["claude", "execution"]'
  ak_split "${url}" -- pick claude --class thinking; status=$?
  expect_eq "pick models: an unknown class is a usage error" "${status}" 2
  ak_split "${url}" -- pick claude --class-for claude=reasoning; status=$?
  expect_eq "pick models: --class-for without --kinds is a usage error" "${status}" 2
  out="$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${ROOT}/docs/schema/pick-v2.json" <(ak "${url}" AGENTKIT_MODELS="${BOX}/models.toml" -- pick --kinds claude --class reasoning --json))"
  expect_eq "pick models: the answer with a class matches pick-v2" "${out}" "valid"

  # permissions reflects the ask opt-out when the pick itself runs with it —
  # including the case-normalized form the launch itself accepts, and an
  # invalid value is a usage error, never a silently wrong mode.
  ak_split "${url}" AGENTKIT_PERMISSIONS=ask -- pick --kinds claude-glm,claude --json; status=$?
  cp "${BOX}/out" "${doc}"
  expect_eq "pick kinds: permissions ask under the opt-out" "$(json_get "${doc}" 'd["launch"]["permissions"]')" 'ask'
  # The contract delivers what it claims: the argv carries --ask itself, so
  # run where AGENTKIT_PERMISSIONS is not inherited it still asks, and the
  # launch it names forces the CLI's own ask mode.
  expect_eq "pick kinds: under the opt-out the launch argv carries --ask" "$(json_get "${doc}" 'd["launch"]["argv"]')" '["ak", "claude", "@work", "--ask"]'
  out="$(ak -- claude @work --ask)"
  expect_eq "pick kinds: that argv launches claude in its explicit ask mode" "$(argv_of "${out}")" "--permission-mode|default"
  ak_split "${url}" AGENTKIT_PERMISSIONS=" ASK " -- pick --kinds claude-glm,claude --json; status=$?
  cp "${BOX}/out" "${doc}"
  expect_eq "pick kinds: permissions normalizes like the launch (ASK -> ask)" "$(json_get "${doc}" 'd["launch"]["permissions"]')" 'ask'
  ak_split "${url}" AGENTKIT_PERMISSIONS=sideways -- pick --kinds claude-glm,claude --json; status=$?
  expect_eq "pick kinds: an invalid AGENTKIT_PERMISSIONS is a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude --model -x --json; status=$?
  expect_eq "pick kinds: a dash-leading --model is a usage error" "${status}" 2

  # Human output stays the single-kind line.
  ak_split "${url}" -- pick --kinds claude-glm,claude; status=$?
  expect_eq "pick kinds: human line, exit 0" "${status}" 0
  expect_has "pick kinds: the human line names the account" "$(cat "${BOX}/out")" "claude @work"

  # Nothing qualifies: exit 1, every kind's reason, the soonest reset, and a
  # JSON document on the no-qualifier form (like pick-v1).
  ak_split "${url}" -- pick --kinds claude-glm,claude --need 5h:95 --json; status=$?
  cp "${BOX}/out" "${doc}"
  expect_eq "pick kinds: none qualifies exits 1" "${status}" 1
  out="$("${AK_PY}" "${ROOT}/tests/py/schema_check.py" "${schema}" "${doc}")"
  expect_eq "pick kinds: the no-qualifier JSON matches pick-v2" "${out}" "valid"
  expect_eq "pick kinds: the no-qualifier form says qualifies=false" "$(json_get "${doc}" '[d["qualifies"], d["profile"], d["launch"]["argv"]]')" '[false, null, null]'
  expect_has "pick kinds: the refusal names both kinds" "$(cat "${BOX}/err")" "across claude-glm,claude"
  expect_has "pick kinds: the refusal names the soonest reset" "$(cat "${BOX}/err")" "Soonest reset"

  # No login at all across the list: exit 3, like pick-v1.
  ak_split "${url}" -- pick --kinds cursor,opencode; status=$?
  expect_eq "pick kinds: no login anywhere exits 3" "${status}" 3
  expect_has "pick kinds: the no-login message matches pick-v1" "$(cat "${BOX}/err")" "nothing to pick from"

  # Parse contract: mutually exclusive forms and bad --model-for.
  ak_split "${url}" -- pick --kinds claude,claude; status=$?
  expect_eq "pick kinds: duplicate kinds are a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude claude; status=$?
  expect_eq "pick kinds: --kinds with a positional target is a usage error" "${status}" 2
  ak_split "${url}" -- pick claude --model-for claude=sonnet; status=$?
  expect_eq "pick kinds: --model-for without --kinds is a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude --model-for codex=x; status=$?
  expect_eq "pick kinds: --model-for naming a kind outside the list is a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude --model-for claude=-p; status=$?
  expect_eq "pick kinds: a dash-leading --model-for value is a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude @work; status=$?
  expect_eq "pick kinds: a pinned profile with --kinds is a usage error" "${status}" 2
  ak_split "${url}" -- pick --kinds claude --count 2; status=$?
  expect_eq "pick kinds: --count with --kinds is a usage error" "${status}" 2

  # The fake usage server must not outlive the scope (a leaked child blocks
  # the bare `wait` in later scopes — the lease race).
  usage_server_stop
}
