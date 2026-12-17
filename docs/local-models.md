# Local models

`ak` can point Claude Code, Codex, OpenCode, Pi and Qwen Code at a model
served on your own machine (or your LAN), through the `local` provider:

| Kind | CLI | Protocol the server must speak |
|---|---|---|
| `claude-local` | Claude Code | Anthropic Messages (`/v1/messages`) |
| `codex-local` | Codex | OpenAI Responses (`/v1/responses`) |
| `opencode-local` | OpenCode | OpenAI Chat Completions (`/v1/chat/completions`) |
| `pi-local` | Pi | OpenAI Chat Completions |
| `qwen-local` | Qwen Code | OpenAI Chat Completions |

LM Studio serves all three protocols; recent Ollama releases serve all
three as well; llama.cpp's `llama-server` and vLLM serve Chat Completions
(and, depending on version, the others). A kind whose protocol the server
lacks fails at its first request, with the server's own error.

## Setup

Name the model in `~/.config/agentkit/env` — the id the server lists, never
the GGUF file name:

```bash
curl -fsS http://127.0.0.1:1234/v1/models | jq -r '.data[].id'
```

```bash
LOCAL_LLM_MODEL=qwen/qwen4-35b-a3b
```

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_LLM_MODEL` | — (**required**) | the model id the server lists |
| `LOCAL_LLM_HOST` | `http://127.0.0.1:1234` (LM Studio) | the server; Ollama is `http://127.0.0.1:11434` |
| `LOCAL_LLM_BASE_URL` | `<host>/v1` | the OpenAI-compatible base, when it is not `<host>/v1` |
| `LOCAL_LLM_ANTHROPIC_BASE_URL` | `<host>` | the Anthropic-compatible base (Claude Code appends `/v1/messages`) |
| `LOCAL_LLM_CONTEXT_WINDOW` | `32768` | the context the server loaded: Pi's window and Claude Code's (`CLAUDE_CODE_MAX_CONTEXT_TOKENS`), so both compact inside it |
| `LOCAL_LLM_MAX_TOKENS` | `8192` | the output limit Pi and Claude Code request; a thinking model spends part of it on reasoning, so a lower value cuts replies short ("response was truncated") |
| `LOCAL_LLM_API_KEY` | (a placeholder) | only when the server checks a key |
| `LOCAL_LLM_API_TIMEOUT_MS` | `3000000` | Claude Code's request timeout (local generation is slow) |

Set `LOCAL_LLM_CONTEXT_WINDOW` to the context length the server actually
loaded (`lms ps --json` for LM Studio): a larger value makes the agent send
prompts the server truncates or refuses. The reply's room comes out of the
same window, so a larger `LOCAL_LLM_MAX_TOKENS` leaves less for the prompt
and the agent compacts sooner: raise the window with it when the server can
load more.

Like every provider variable, each follows the profile suffix rule: a
profile `@ollama` reads `LOCAL_LLM_HOST_OLLAMA` and `LOCAL_LLM_MODEL_OLLAMA`,
so one machine can keep an LM Studio route and an Ollama route side by side:

```bash
LOCAL_LLM_MODEL=qwen/qwen4-35b-a3b
LOCAL_LLM_HOST_OLLAMA=http://127.0.0.1:11434
LOCAL_LLM_MODEL_OLLAMA=qwen3-coder:30b
```

```bash
ak profiles add pi @ollama
ak pi-local            # LM Studio
ak pi-local @ollama    # Ollama
```

## What each kind writes

Nothing secret lands in a file; a key, when set, is named by variable:

- `codex-local` writes the overlay `local.config.toml` in the Codex home (the
  kit's own file) and runs `codex -p local`.
- `pi-local` merges one provider, `local-llm`, into Pi's `models.json`; your
  own providers in that file are kept (a one-time `models.json.agentkit.bak`
  is written first).
- `opencode-local` merges one provider, `local-llm` (package
  `@ai-sdk/openai-compatible`), into `opencode.json`.
- `claude-local` and `qwen-local` are environment only. `claude-local` runs
  Claude Code bare (`CLAUDE_CODE_SIMPLE=1`): a minimal system prompt and the
  Bash, Read and Edit tools, without your MCP servers, plugins or skills.
  A full setup sends tens of thousands of tokens per request, more than a
  local context holds.
- Bare mode finds no CLAUDE.md on its own, so `claude-local` hands Claude
  Code the working directory's `AGENTS.md` (else `CLAUDE.md`, read once
  when one links to the other) with `--append-system-prompt-file`. It stays
  the same text through the session, so the server reuses it from its
  prompt cache after the first request. A file over 24 KiB (about 6,000
  tokens) is left out with a warning; pass the flag yourself to send it
  anyway, or another file. `AGENTKIT_CONTEXT_FILE=off` leaves it out.

## Your own kind names

Kind names are `<cli>-<provider>`. To call them after the model instead,
name aliases in `~/.config/agentkit/env`; every command (`ak <kind>`,
`ak run`, `ak env`, …) accepts them:

```bash
AGENTKIT_KIND_ALIASES="claude-qwen=claude-local codex-qwen=codex-local pi-qwen=pi-local opencode-qwen=opencode-local qwen-qwen=qwen-local"
```

An alias never shadows a kind, a CLI or a CLI's command (`agy`), and must
name a kind: anything else is refused with the reason, as a usage error.

## Shell shortcuts

For shorter commands still, add shell shortcuts:

```bash
ak alias add claudeq claude-local
ak alias add piq pi-local
ak alias add qwenq qwen-local
```

## Expectations

A local model is as good as the model and the hardware serving it. The
agents' system prompts are large (Claude Code's alone is many thousands of
tokens), so prompt processing speed and the loaded context length matter
more than for chat: measure your setup with a real task before relying on
it. `ak` routes the CLI; it does not make a small model behave like a
frontier one.

## Tuning a small GPU

What helped on a 4 GB card serving a mixture-of-experts model through
LM Studio (its bundled llama.cpp), measured with a real agent task:

- **All layers on the GPU, the experts on the CPU** (GPU offload at the
  maximum, "Number of layers for which to force MoE weights onto CPU" at
  all of them): the attention runs on the GPU, the large expert weights
  stay in RAM.
- **Keep the vision projector off the GPU.** A multimodal model loads its
  projector (the `mmproj-*.gguf` beside it) onto the GPU by default; for
  coding it is unused weight. In LM Studio, add `--no-mmproj-offload` under
  *llama.cpp Arguments Override* (developer mode).
- **A quantized KV cache** (`q8_0` for K and V) halves the cache.
- **A larger physical batch** (`ubatch`) speeds prompt processing, which
  dominates an agent's turns, at the cost of a compute buffer: raise it
  while VRAM headroom remains.
- **Leave headroom.** The desktop draws with the same GPU: a model that
  fills it leaves no room for new windows (menus fail to open). Keep a few
  hundred MiB free, and check with `nvidia-smi` after loading.

Not every option helps: measure each one alone, and keep only what a
repeated run shows to be faster at the same correctness.
