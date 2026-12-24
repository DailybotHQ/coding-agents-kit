"""Bash-free checks for the model policy (lib/models.py): the file, the
order of resolution, deny and floor, the class set, CLIs without a declared
model flag, and that no file means no change.

    python3 tests/py/models_checks.py            (any OS; no bash, no network)
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "lib"))

import kinds  # noqa: E402
import models  # noqa: E402
from common import AkError  # noqa: E402

FAILS = []
MODEL = kinds.load()
TMP = tempfile.mkdtemp(prefix="agentkit-models-")
FILE = os.path.join(TMP, "models.toml")
ENV = {"AGENTKIT_MODELS": FILE, "HOME": TMP}


def check(name, cond, why=""):
    if cond:
        print("ok %s" % name)
    else:
        FAILS.append(name)
        print("FAIL %s: %s" % (name, why or "condition false"))


def policy(text):
    with open(FILE, "w", encoding="utf-8") as handle:
        handle.write(text)


def resolve(kind, explicit=None, klass=None, headless=False, env=None):
    try:
        return models.resolve(MODEL, kind, env or ENV, explicit, klass, headless), None
    except AkError as exc:
        return None, (exc.code, str(exc))


# no file: nothing changes
if os.path.exists(FILE):
    os.remove(FILE)
check("no file: the caller's --model passes through, nothing is added",
      resolve("claude", "opus") == ("opus", None) and resolve("claude") == (None, None) and resolve("grok") == (None, None))
check("no file: a class without a policy chooses nothing", resolve("claude", klass="reasoning") == (None, None))
check("no file: the default path is next to the env file", models.path({"HOME": TMP}).endswith(os.path.join(".config", "agentkit", "models.toml"))
      or models.path({}).endswith(os.path.join("agentkit", "models.toml")))

policy('''
[claude]
default = "sonnet"
deny = ["haiku", "claude-3-*"]

[claude.classes]
reasoning = "opus"
execution = "sonnet"

[claude-glm]
default = "glm-5.4"

[claude-glm.classes]
execution = "glm-5.3-flash"

[codex]
floor = "5.1"
default = "gpt-5.2"

[cline]
floor = "4.5"
default = "grok-4.6"
''')
check("order: --class picks the class's model", resolve("claude", klass="reasoning") == ("opus", None))
check("order: an explicit --model wins over --class", resolve("claude", "sonnet", "reasoning") == ("sonnet", None))
check("order: no class and no --model is the default", resolve("claude") == ("sonnet", None))
check("tables: a kind's own table wins key by key over its CLI's",
      resolve("claude-glm") == ("glm-5.4", None) and resolve("claude-glm", klass="execution") == ("glm-5.3-flash", None)
      and resolve("claude-glm", klass="reasoning") == ("opus", None))
for label, args in (("a denied name", ("haiku",)), ("a name matching a denied pattern", ("claude-3-opus",)),
                    ("a denied name in any case", ("HAIKU",))):
    got, err = resolve("claude", *args)
    check("deny: %s is refused with exit 2, never substituted" % label, got is None and err and err[0] == 2 and "denied" in err[1], str(err))
got, err = resolve("codex", "gpt-5.0")
check("floor: a model below the floor is refused (exit 2), naming the floor", got is None and err[0] == 2 and "floor 5.1" in err[1], str(err))
check("floor: at or above it passes; versions compare by number, not text",
      resolve("codex", "gpt-5.1") == ("gpt-5.1", None) and resolve("codex", "gpt-5.10") == ("gpt-5.10", None))
got, err = resolve("codex", "o-mini")
check("floor: a name with no version under a floor is refused (it cannot be shown to meet it)", err and err[0] == 2, str(err))
check("floor: a context suffix such as [1m] does not hide the version", models.version_of("glm-5.4[1m]") == (5, 4))
got, err = resolve("cline")
check("cline: a policy model on a CLI without a declared model flag is refused, saying why",
      got is None and err[0] == 2 and "no model_flag" in err[1], str(err))
check("cline: an explicit --model typed by the caller keeps today's behaviour interactively",
      resolve("cline", "grok-4.6") == ("grok-4.6", None))
got, err = resolve("cline", "grok-4.2")
check("cline: ... but below the floor it is refused (the floor wins over everything)", err and err[0] == 2 and "floor" in err[1], str(err))
got, err = resolve("cline", "grok-4.6", headless=True)
check("cline: headless, even an explicit model is refused (ak cannot pass it)", err and err[0] == 2, str(err))

policy('[codex]\nfloor = "5.9"\ndefault = "gpt-5.10"\n')
check("floor: 5.10 is above a 5.9 floor (numbers, not text)", resolve("codex") == ("gpt-5.10", None), str(resolve("codex")))
policy('[codex]\nfloor = "5.1"\n')
got, err = resolve("codex")
check("guard: a floor with no model to pass refuses the launch (the CLI's default is invisible)",
      got is None and err[0] == 2 and "names no model" in err[1], str(err))
got, err = resolve("claude", klass="thinking")
check("classes: an unknown class is a usage error naming the known ones", err and err[0] == 2 and "reasoning, execution" in err[1], str(err))
for label, text, needle in (
        ("an unknown key", '[claude]\nmodel = "x"\n', "unknown key"),
        ("an unknown class", '[claude.classes]\nthinking = "opus"\n', "unknown class"),
        ("a floor that is not a version", '[grok]\nfloor = "high"\n', "floor"),
        ("a deny that is not a list", '[claude]\ndeny = "haiku"\n', "deny"),
        ("a model name with a space", '[claude]\ndefault = "son net"\n', "model name"),
        ("text that is not TOML", '[claude\n', "TOML")):
    policy(text)
    got, err = resolve("claude")
    check("file: %s is a usage error naming the file" % label, err and err[0] == 2 and FILE in err[1] and needle in err[1], str(err))


# ak run decides each kind's model before any attempt; a fallback kind gets its own table's model.
import run  # noqa: E402

policy('[claude.classes]\nreasoning = "opus"\n[codex.classes]\nreasoning = "gpt-5.2"\n')
opts = run.Options()
opts.klass = "reasoning"
run.resolve_models(MODEL, opts, ENV, ["claude", "codex", "claude-glm"])
check("run: each kind of a run resolves its own class model (claude-glm inherits claude's table)",
      opts.models == {"claude": "opus", "codex": "gpt-5.2", "claude-glm": "opus"}, str(opts.models))
policy('[codex]\ndeny = ["*"]\ndefault = "x"\n')
opts = run.Options()
try:
    run.resolve_models(MODEL, opts, ENV, ["claude", "codex"])
    refused = None
except AkError as exc:
    refused = exc.code
check("run: one kind of the run that the policy refuses stops the whole run before it starts (exit 2)", refused == 2, str(refused))

if FAILS:
    sys.exit(1)
