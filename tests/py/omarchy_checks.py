"""Omarchy rules that need a system the sandbox cannot build: a CLI owned by
a pacman package under /usr, and a root-owned npm prefix. Each patches the
kit's own seams (realpath, which, probes) and never runs pacman or npm."""

import io
import os
import stat
import sys
import tempfile
from contextlib import redirect_stdout

ROOT = sys.argv[1]
sys.path.insert(0, os.path.join(ROOT, "lib"))

import common  # noqa: E402
import installer  # noqa: E402
import kinds  # noqa: E402
import omarchy  # noqa: E402
import run  # noqa: E402
import update  # noqa: E402
import writers  # noqa: E402


def ok(name):
    print("ok " + name)


def bad(name, why=""):
    print("FAIL %s%s" % (name, (": " + why) if why else ""))


def check(name, cond, why=""):
    if cond:
        ok(name)
    else:
        bad(name, why)


SCRATCH = tempfile.mkdtemp(prefix="omarchy-checks-")
release = os.path.join(SCRATCH, "os-release")
with open(release, "w") as h:
    h.write('NAME="Omarchy"\nID=omarchy\nID_LIKE=arch\nBUILD_ID="4.6.1"\n')
OM = {"AGENTKIT_OS_RELEASE": release, "PATH": "/usr/bin"}

# --- detection -------------------------------------------------------------
check("Omarchy is detected from os-release", omarchy.detected(OM))
check("its version is the BUILD_ID", omarchy.version(OM) == "4.6.1", omarchy.version(OM))
check("AGENTKIT_OMARCHY=0 turns detection off", not omarchy.detected(dict(OM, AGENTKIT_OMARCHY="0")))
check("a missing os-release is not Omarchy", not omarchy.detected({"AGENTKIT_OS_RELEASE": SCRATCH + "/none"}))
check("a dispatcher path is recognised",
      omarchy.is_dispatcher(SCRATCH + "/.local/state/omarchy/agent-accounts/bin/claude")
      and not omarchy.is_dispatcher("/usr/bin/claude"))

# --- a pacman-owned CLI ------------------------------------------------------
saved = (omarchy.os.path.realpath, common.which, common._probe, common.os_name)
probes = []
try:
    common.os_name = lambda: "linux"
    common.which = lambda name, env=None: "/usr/bin/pacman" if name == "pacman" else None

    def fake_probe(argv, timeout=5):
        probes.append(argv)
        return "claude-code\n"

    common._probe = fake_probe
    omarchy.os.path.realpath = lambda p: "/usr/bin/claude"
    got = omarchy.system_package("/usr/bin/claude", OM)
    check("a copy under /usr is the pacman package that owns it", got == ("pacman", "claude-code"), str(got))
    check("pacman is asked with -Qqo", probes and probes[-1][:2] == ["/usr/bin/pacman", "-Qqo"], str(probes))
    omarchy.os.path.realpath = lambda p: "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"
    common._probe = lambda argv, timeout=5: ""
    check("a /usr copy no package owns (root npm -g) is the user's",
          omarchy.system_package("/usr/bin/claude", OM) == (None, None))
    common.which = lambda name, env=None: None
    check("without pacman, a /usr copy is the user's", omarchy.system_package("/usr/bin/claude", OM) == (None, None))
    omarchy.os.path.realpath = lambda p: "/usr/local/bin/claude"
    check("/usr/local is the user's, never a package", omarchy.system_package("/usr/local/bin/claude", OM) == (None, None))
    omarchy.os.path.realpath = lambda p: SCRATCH + "/.local/bin/claude"
    check("a home install is the user's", omarchy.system_package(SCRATCH + "/.local/bin/claude", OM) == (None, None))
finally:
    omarchy.os.path.realpath, common.which, common._probe, common.os_name = saved

# `ak update` on a package-owned CLI: skipped before any vendor discovery.
model = kinds.load()
saved = (common.resolve_executable, omarchy.system_package, update.discover)
try:
    common.resolve_executable = lambda cli, env=None: "/usr/bin/claude"
    omarchy.system_package = lambda exe, env: ("pacman", "claude-code")

    def no_discover(*a, **k):
        raise AssertionError("discovery ran")

    update.discover = no_discover
    res = update.update_one(model, "claude", {"version": None, "take_over": False}, OM)
    check("ak update skips a pacman-owned CLI", res["status"] == "skipped", str(res))
    check("and names the package and `omarchy update`",
          "claude-code" in res["note"] and "omarchy update" in res["note"], res["note"])
    check("and moves no pin", res["pin_written"] is False)
finally:
    common.resolve_executable, omarchy.system_package, update.discover = saved

# --- a root-owned npm prefix: refused before the download --------------------
prefix = os.path.join(SCRATCH, "usr")
os.makedirs(os.path.join(prefix, "bin"))
os.makedirs(os.path.join(prefix, "lib", "node_modules"))
for d in (os.path.join(prefix, "bin"), os.path.join(prefix, "lib", "node_modules"), prefix):
    os.chmod(d, stat.S_IRUSR | stat.S_IXUSR)
saved = (installer.npm_prefix_bin, common.which, installer._download, installer._verify, installer.subprocess.call)
installs = []
try:
    installer.npm_prefix_bin = lambda env: os.path.join(prefix, "bin")
    common.which = lambda name, env=None: "/usr/bin/npm" if name == "npm" else None
    installer._download = lambda url, dest, env: True
    installer._verify = lambda *a, **k: True
    installer.subprocess.call = lambda argv, **k: installs.append(argv) or 0
    if os.access(os.path.join(prefix, "lib", "node_modules"), os.W_OK):
        ok("npm prefix refusal (skipped: running as a user that can write a read-only directory)")
    else:
        check("a prefix the user cannot write is a problem", installer.npm_prefix_problem(OM) is not None)
        buf = io.StringIO()
        with redirect_stdout(buf):
            done = installer._install_npm("qwen", model.clis["qwen"]["install"], SCRATCH, OM, False, model.clis["qwen"])
        check("the npm install is refused", done is False)
        check("before npm install runs", installs == [], str(installs))
        check("on Omarchy the refusal names `omarchy install ai cli qwen`",
              "omarchy install ai cli qwen" in buf.getvalue(), buf.getvalue())
        buf = io.StringIO()
        with redirect_stdout(buf):
            installer._install_npm("cline", model.clis["cline"]["install"], SCRATCH,
                                   {"AGENTKIT_OS_RELEASE": SCRATCH + "/none"}, False, model.clis["cline"])
        check("elsewhere it names a user prefix", "npm config set prefix" in buf.getvalue(), buf.getvalue())
finally:
    installer.npm_prefix_bin, common.which, installer._download, installer._verify, installer.subprocess.call = saved
    for d in (prefix, os.path.join(prefix, "bin"), os.path.join(prefix, "lib", "node_modules")):
        os.chmod(d, stat.S_IRWXU)

# --- install routes are data -------------------------------------------------
check("every CLI Omarchy packages names its installer agent",
      {c: model.clis[c]["install"].get("omarchy") for c in model.clis if model.clis[c]["install"].get("omarchy")} ==
      {"claude": "claude", "codex": "codex", "cursor": "cursor-agent", "opencode": "opencode", "grok": "grok",
       "antigravity": "agy", "qwen": "qwen"})

# --- Qwen's JSON array (ak run) ------------------------------------------------
arr = ('[{"type":"system","subtype":"init"},{"type":"assistant","message":{"content":[]}},'
       '{"type":"result","subtype":"success","is_error":false,"result":"done",'
       '"usage":{"input_tokens":10,"output_tokens":2,"cache_read_input_tokens":4,"total_tokens":12}}]')
check("json-result reads the result out of an array", run.extract("json-result", arr) == ("done", False))
toks = run._tokens_from(model.clis["qwen"]["run"]["tokens"], arr)
check("tokens come from the array's last result message",
      toks == {"input": 10, "output": 2, "cache_read": 4, "cache_write": None, "total": 12}, str(toks))
check("a single object still reads as before (Claude)",
      run.extract("json-result", '{"type":"result","subtype":"success","result":"x"}') == ("x", False))
check("an array without a result falls back to the raw text",
      run.extract("json-result", "[]")[0] == "[]")

# --- writers -------------------------------------------------------------------
path = os.path.join(SCRATCH, "opencode.json")
writers.write_opencode(path, "local-llm", "LOCAL_LLM_API_KEY", "http://h/v1", ["m"], npm="@ai-sdk/openai-compatible")
import json  # noqa: E402
data = json.load(open(path))
check("the OpenCode writer records a custom provider's package",
      data["provider"]["local-llm"]["npm"] == "@ai-sdk/openai-compatible")
writers.write_opencode(path, "zai", "K", "http://z", ["m"])
check("and adds none to a provider that does not name one", "npm" not in json.load(open(path))["provider"]["zai"])
