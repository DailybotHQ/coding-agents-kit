# shellcheck shell=bash
# Qwen Code and the local model server kinds (providers.local: LM Studio,
# Ollama, llama.cpp, vLLM): routing variables, the placeholder key, the
# config writers, and `ak run` over Qwen's JSON array.

scope_local() {
  local out status root
  box_new local
  box_posture ask
  root="${BOX}/home"

  # --- the model is never assumed ------------------------------------------
  ak_split -- claude-local; status=$?
  expect_eq "claude-local without LOCAL_LLM_MODEL launches nothing" "$(grep -c '^CLI=' "${BOX}/out")" 0
  expect_has "the refusal names LOCAL_LLM_MODEL" "$(cat "${BOX}/err")" "LOCAL_LLM_MODEL"
  check "and exits non-zero" test "${status}" -ne 0

  box_env_file LOCAL_LLM_MODEL=qwen/qwen4-35b-a3b

  # --- Claude Code over the Anthropic-compatible endpoint ------------------
  out="$(ak -- claude-local)"
  expect_line "claude-local: LM Studio's address by default" "${out}" "ANTHROPIC_BASE_URL=http://127.0.0.1:1234"
  expect_line "claude-local: the model for every tier" "${out}" "ANTHROPIC_MODEL=qwen/qwen4-35b-a3b"
  expect_line "claude-local: opus maps to the local model" "${out}" "ANTHROPIC_DEFAULT_OPUS_MODEL=qwen/qwen4-35b-a3b"
  expect_line "claude-local runs Claude Code bare" "${out}" "CLAUDE_CODE_SIMPLE=1"
  expect_line "claude-local: a placeholder token when no key is set" "${out}" "ANTHROPIC_AUTH_TOKEN=(set)"
  expect_line "claude-local: the served context is the window" "${out}" "CLAUDE_CODE_MAX_CONTEXT_TOKENS=32768"
  expect_line "claude-local: room for a thinking model's reply by default" "${out}" "CLAUDE_CODE_MAX_OUTPUT_TOKENS=8192"
  out="$(ak LOCAL_LLM_HOST=http://127.0.0.1:11434 -- claude-local)"
  expect_line "LOCAL_LLM_HOST moves claude-local (Ollama)" "${out}" "ANTHROPIC_BASE_URL=http://127.0.0.1:11434"
  out="$(ak LOCAL_LLM_CONTEXT_WINDOW=65536 -- claude-local)"
  expect_line "LOCAL_LLM_CONTEXT_WINDOW sets the window" "${out}" "CLAUDE_CODE_MAX_CONTEXT_TOKENS=65536"

  # --- the working directory's AGENTS.md (bare mode reads no CLAUDE.md) ---
  out="$(ak -- claude-local)"
  expect_lacks "claude-local: no AGENTS.md, no context flag" "${out}" "append-system-prompt-file"
  printf '# rules\n' > "${BOX}/work/AGENTS.md"
  ln -s AGENTS.md "${BOX}/work/CLAUDE.md"
  out="$(ak -- claude-local)"
  expect_line "claude-local hands over the directory's AGENTS.md" "${out}" "ARG=--append-system-prompt-file"
  expect_line "the file is the working directory's AGENTS.md" "${out}" "ARG=${BOX}/work/AGENTS.md"
  expect_eq "only once, though CLAUDE.md links to it" "$(printf '%s\n' "${out}" | grep -c '^ARG=--append-system-prompt-file$')" 1
  out="$(ak -- claude-local -- --append-system-prompt-file other.md)"
  expect_eq "the user's own flag wins" "$(printf '%s\n' "${out}" | grep -c '^ARG=--append-system-prompt-file$')" 1
  expect_lacks "and the AGENTS.md is not added" "${out}" "ARG=${BOX}/work/AGENTS.md"
  out="$(ak -- claude-local -- --append-system-prompt-file=other.md)"
  expect_lacks "the --flag=value spelling wins too" "${out}" "ARG=${BOX}/work/AGENTS.md"
  out="$(ak AGENTKIT_CONTEXT_FILE=off -- claude-local)"
  expect_lacks "AGENTKIT_CONTEXT_FILE=off leaves it out" "${out}" "append-system-prompt-file"
  out="$(ak -- claude)"
  expect_lacks "plain claude reads its own CLAUDE.md: no flag" "${out}" "append-system-prompt-file"
  ak_split FAKE_MODE=headless -- run claude-local -- "x"; status=$?
  expect_eq "ak run claude-local exits 0 with an AGENTS.md" "${status}" 0
  rm "${BOX}/work/AGENTS.md" "${BOX}/work/CLAUDE.md"
  printf '# only claude\n' > "${BOX}/work/CLAUDE.md"
  out="$(ak -- claude-local)"
  expect_line "without AGENTS.md, CLAUDE.md" "${out}" "ARG=${BOX}/work/CLAUDE.md"
  rm "${BOX}/work/CLAUDE.md"
  head -c 30000 /dev/zero | tr '\0' 'x' > "${BOX}/work/AGENTS.md"
  ak_split -- claude-local; status=$?
  expect_lacks "an AGENTS.md too large for a local context is left out" "$(cat "${BOX}/out")" "append-system-prompt-file"
  expect_has "and ak says so" "$(cat "${BOX}/err")" "AGENTS.md is 30000 bytes"
  rm "${BOX}/work/AGENTS.md"

  # --- Qwen Code over the OpenAI-compatible endpoint -----------------------
  out="$(ak -- qwen-local)"
  expect_eq "qwen-local argv: openai auth and the model" "$(grammar_argv "${out}" | sed 's/|--approval-mode|default$//')" \
    "--auth-type|openai|-m|qwen/qwen4-35b-a3b"
  expect_line "qwen-local: the /v1 base URL" "${out}" "OPENAI_BASE_URL=http://127.0.0.1:1234/v1"
  expect_line "qwen-local: the model variable" "${out}" "OPENAI_MODEL=qwen/qwen4-35b-a3b"
  expect_line "qwen-local: a placeholder key" "${out}" "OPENAI_API_KEY=(set)"
  out="$(ak -- qwen -c)"
  expect_eq "qwen -c continues" "$(argv_of "${out}")" "--continue|--approval-mode|default"
  out="$(ak -- qwen -r s-1)"
  expect_eq "qwen -r <id> resumes" "$(argv_of "${out}")" "--resume|s-1|--approval-mode|default"
  out="$(ak -- qwen --model qwen3-coder-plus)"
  expect_eq "qwen --model uses -m" "$(argv_of "${out}")" "--approval-mode|default|-m|qwen3-coder-plus"
  mkdir -p "${root}/.local/share/agentkit/profiles/qwen/2"
  out="$(ak -- qwen @2)"
  expect_line "qwen @2 isolates with QWEN_HOME" "${out}" "QWEN_HOME=${root}/.local/share/agentkit/profiles/qwen/2"

  # --- Codex: an overlay of the kit's own, the key by name ------------------
  out="$(ak -- codex-local)"
  expect_eq "codex-local selects the overlay profile" "$(grammar_argv "${out}")" "-p|local"
  check "codex-local wrote local.config.toml" test -f "${root}/.codex/local.config.toml"
  expect_has "the overlay points at the server" "$(cat "${root}/.codex/local.config.toml")" 'base_url = "http://127.0.0.1:1234/v1"'
  expect_has "the overlay names the key variable, not a value" "$(cat "${root}/.codex/local.config.toml")" 'env_key = "LOCAL_LLM_API_KEY"'
  expect_line "codex-local: the key variable is set (Codex refuses an empty one)" "${out}" "LOCAL_LLM_API_KEY=(set)"

  # --- Pi: one provider merged, the user's own providers kept -------------
  mkdir -p "${root}/.pi/agent"
  printf '{"providers":{"lmstudio-local":{"baseUrl":"http://127.0.0.1:1234/v1","models":[{"id":"mine"}]}}}\n' \
    > "${root}/.pi/agent/models.json"
  out="$(ak LOCAL_LLM_CONTEXT_WINDOW=65536 LOCAL_LLM_MAX_TOKENS=12288 -- pi-local)"
  expect_eq "pi-local argv" "$(grammar_argv "${out}")" "--provider|local-llm|--model|qwen/qwen4-35b-a3b"
  out="$(json_get "${root}/.pi/agent/models.json" '[sorted(d["providers"]), d["providers"]["local-llm"]["models"][0]["contextWindow"], d["providers"]["local-llm"]["models"][0]["maxTokens"], d["providers"]["local-llm"]["apiKey"], d["providers"]["lmstudio-local"]["models"][0]["id"]]')"
  expect_eq "pi-local: merged beside the user's provider, sized from the variables, key by name" "${out}" \
    '[["lmstudio-local", "local-llm"], 65536, 12288, "$LOCAL_LLM_API_KEY", "mine"]'
  out="$(ak -- pi-local)"
  expect_eq "pi-local: without the variables, a 32768 window and room for a thinking model's reply" \
    "$(json_get "${root}/.pi/agent/models.json" '[d["providers"]["local-llm"]["models"][0]["contextWindow"], d["providers"]["local-llm"]["models"][0]["maxTokens"]]')" '[32768, 8192]'
  ak_split LOCAL_LLM_CONTEXT_WINDOW=lots -- pi-local; status=$?
  check "a context window that is not a number is refused" test "${status}" -ne 0

  # --- OpenCode: a custom provider needs its AI SDK package ---------------
  out="$(ak -- opencode-local)"
  expect_eq "opencode-local argv" "$(grammar_argv "${out}")" "-m|local-llm/qwen/qwen4-35b-a3b"
  out="$(json_get "${root}/.config/opencode/opencode.json" '[d["provider"]["local-llm"]["npm"], d["provider"]["local-llm"]["options"]["baseURL"], d["provider"]["local-llm"]["options"]["apiKey"]]')"
  expect_eq "opencode-local: openai-compatible package, base URL, key by name" "${out}" \
    '["@ai-sdk/openai-compatible", "http://127.0.0.1:1234/v1", "{env:LOCAL_LLM_API_KEY}"]'

  # --- a real key reaches the CLI's environment and never a file ----------
  box_env_file LOCAL_LLM_MODEL=m LOCAL_LLM_API_KEY=sec-local-91Z
  ak -- codex-local >/dev/null; ak -- pi-local >/dev/null; ak -- opencode-local >/dev/null
  if grep -rq 'sec-local-91Z' "${root}/.codex" "${root}/.pi" "${root}/.config/opencode"; then
    fail "a local key was written to a config file"
  else
    pass "the local key is in no config file"
  fi
  out="$(ak FAKE_SHOW_SECRETS=1 -- claude-local)"
  expect_line "a set LOCAL_LLM_API_KEY replaces the placeholder" "${out}" "ANTHROPIC_AUTH_TOKEN=sec-local-91Z"

  # --- kind aliases of the user's own (AGENTKIT_KIND_ALIASES) ---------------
  box_env_file LOCAL_LLM_MODEL=m "AGENTKIT_KIND_ALIASES=claude-qwen=claude-local,pi-qwen=pi-local"
  out="$(ak -- claude-qwen)"
  expect_line "ak claude-qwen is claude-local" "${out}" "ANTHROPIC_BASE_URL=http://127.0.0.1:1234"
  out="$(ak -- pi-qwen)"
  expect_eq "ak pi-qwen is pi-local" "$(grammar_argv "${out}")" "--provider|local-llm|--model|m"
  ak_split FAKE_MODE=headless -- run pi-qwen -- "x"; status=$?
  expect_eq "ak run takes an alias too" "${status}" 0
  box_env_file LOCAL_LLM_MODEL=m 'AGENTKIT_KIND_ALIASES="claude=codex x-y=pi-local"'
  ak_split -- x-y; status=$?
  check "an alias never shadows a kind" test "${status}" -ne 0
  expect_has "and the refusal says why" "$(cat "${BOX}/err")" "already a kind"
  box_env_file LOCAL_LLM_MODEL=m "AGENTKIT_KIND_ALIASES=x-y=nope"
  ak_split -- x-y; status=$?
  expect_has "an alias must name a kind" "$(cat "${BOX}/err")" "names no kind"
  ak_split -- claude; status=$?
  expect_eq "a kind's own name never reads the aliases" "${status}" 0
  ak_split FAKE_MODE=headless -- run x-y --output-format json -- "x"; status=$?
  expect_eq "a bad alias is a usage error (2), not a kit bug" "${status}" 2
  box_env_file LOCAL_LLM_MODEL=m "AGENTKIT_KIND_ALIASES=agy=claude-local"
  ak_split -- x-y; status=$?
  expect_has "an alias never takes a CLI's command (agy)" "$(cat "${BOX}/err")" "already a kind"

  # --- ak run over Qwen's JSON array --------------------------------------
  box_env_file LOCAL_LLM_MODEL=m
  ak_split FAKE_MODE=headless FAKE_RESULT="qwen says hi" \
    FAKE_QWEN_USAGE='{"input_tokens":120,"output_tokens":7,"cache_read_input_tokens":3,"total_tokens":127}' \
    -- run qwen-local --output-format json -- "say hi"; status=$?
  expect_eq "ak run qwen-local exits 0" "${status}" 0
  out="$(json_get "${BOX}/out" '[d["result_text"], d["tokens"]["input"], d["tokens"]["output"], d["tokens"]["cache_read"], d["tokens"]["total"]]')"
  expect_eq "the result and usage come from the array's result message" "${out}" '["qwen says hi", 120, 7, 3, 127]'
  ak_split FAKE_MODE=headless FAKE_IS_ERROR=1 -- run qwen --output-format json -- "x"; status=$?
  check "a Qwen result with is_error fails the run" test "${status}" -ne 0
}
