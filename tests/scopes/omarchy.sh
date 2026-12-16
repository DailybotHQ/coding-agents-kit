# shellcheck shell=bash
# Omarchy: its account dispatchers, the selected account as @default, the
# doctor section, and the pacman / npm-prefix rules (tests/py/omarchy_checks.py).

scope_omarchy() {
  local out disp root
  py_checks omarchy_checks.py "${ROOT}"
  box_new omarchy claude codex pi qwen   # agy and the rest stay missing
  box_posture ask
  root="${BOX}/home"
  printf 'NAME="Omarchy"\nID=omarchy\nID_LIKE=arch\nBUILD_ID="4.6.1"\n' > "${BOX}/os-release"
  # Omarchy's dispatchers lead PATH and run the CLI found past them.
  disp="${BOX}/state/omarchy/agent-accounts/bin"
  mkdir -p "${disp}" "${BOX}/obin"
  for c in claude codex; do
    printf '#!/bin/sh\nexec "%s/bin/%s" "$@"\n' "${BOX}" "${c}" > "${disp}/${c}"
    chmod +x "${disp}/${c}"
  done
  # Omarchy's own resolver: the selected account's home ("" = primary).
  cat > "${BOX}/obin/omarchy-agent-account-home" <<'EOF'
#!/bin/sh
case "$1" in
  claude) printf '%s' "${FAKE_OMARCHY_CLAUDE:-}" ;;
  codex) printf '%s' "${FAKE_OMARCHY_CODEX:-}" ;;
  *) exit 1 ;;
esac
EOF
  chmod +x "${BOX}/obin/omarchy-agent-account-home"
  local -a om=(AGENTKIT_OS_RELEASE="${BOX}/os-release" PATH="${disp}:${BOX}/obin:${BOX}/bin:${BASE_PATH}")

  # --- @default is the account Omarchy selected ---------------------------
  out="$(ak "${om[@]}" FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude)"
  expect_line "@default runs as Omarchy's selected account" "${out}" "CLAUDE_CONFIG_DIR=/accounts/claude/work"
  out="$(ak "${om[@]}" FAKE_OMARCHY_CODEX=/accounts/codex/team -- codex)"
  expect_line "the same for codex (CODEX_HOME)" "${out}" "CODEX_HOME=/accounts/codex/team"
  out="$(ak "${om[@]}" -- claude)"
  expect_line "the primary account keeps the CLI's implicit home" "${out}" "CLAUDE_CONFIG_DIR="
  out="$(ak "${om[@]}" CLAUDE_CONFIG_DIR=/mine FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude)"
  expect_line "an explicit home variable wins" "${out}" "CLAUDE_CONFIG_DIR=/mine"
  mkdir -p "${root}/.local/share/agentkit/profiles/claude/2"
  out="$(ak "${om[@]}" FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude @2)"
  expect_line "a named profile wins" "${out}" "CLAUDE_CONFIG_DIR=${root}/.local/share/agentkit/profiles/claude/2"
  out="$(ak "${om[@]}" AGENTKIT_OMARCHY=0 FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude)"
  expect_line "AGENTKIT_OMARCHY=0 ignores Omarchy" "${out}" "CLAUDE_CONFIG_DIR="
  out="$(ak PATH="${disp}:${BOX}/obin:${BOX}/bin:${BASE_PATH}" FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude)"
  expect_line "another distribution never asks Omarchy" "${out}" "CLAUDE_CONFIG_DIR="
  out="$(ak "${om[@]}" PATH="${BOX}/obin:${BOX}/bin:${BASE_PATH}" FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- claude)"
  expect_line "a CLI that does not run through a dispatcher is left alone" "${out}" "CLAUDE_CONFIG_DIR="

  # --- doctor --------------------------------------------------------------
  out="$(ak "${om[@]}" FAKE_OMARCHY_CLAUDE=/accounts/claude/work -- doctor)"
  expect_has "doctor names Omarchy and its version" "${out}" "## Omarchy 4.6.1"
  expect_has "doctor shows the CLI behind the dispatcher" "${out}" "via Omarchy's account dispatcher -> ${BOX}/bin/claude"
  expect_has "doctor shows the account @default runs as" "${out}" "@default account: /accounts/claude/work"
  expect_has "doctor names the Omarchy install route for a missing CLI" "${out}" "omarchy install ai cli"
  out="$(ak -- doctor)"
  expect_lacks "no Omarchy section elsewhere" "${out}" "## Omarchy"
  ak_split "${om[@]}" -- doctor --json
  expect_eq "doctor --json (interface 1) gains no field on Omarchy" \
    "$(json_get "${BOX}/out" 'sorted(d)')" "$(ak_split -- doctor --json; json_get "${BOX}/out" 'sorted(d)')"
}
