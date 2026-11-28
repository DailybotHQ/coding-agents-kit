"""Bash-free checks for `ak usage` (lib/usage.py): the pipeline, enumeration,
deduplication, rendering, --json, filters, exit codes, secrecy and read-only
behaviour, against a loopback fake endpoint and a fake adapter.

    python3 tests/py/usage_checks.py            (any OS; no bash, no network)

Prints one `ok <name>` / `FAIL <name>: <why>` line per check and exits 1 when
any check failed, so the `usage` scope folds the lines in and the Windows CI
job can run it natively.
"""

import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.path.insert(0, HERE)

import common  # noqa: E402
import kinds  # noqa: E402
import profiles  # noqa: E402
import usage  # noqa: E402
from common import AkError  # noqa: E402
from fake_usage_server import FakeUsageServer, digest as usage_digest  # noqa: E402

FAILS = []
PLANTED_LOGIN = "PLANTED-TOKEN-7f3a9c0001"
PLANTED_PROVIDER = "PLANTED-KEY-7f3a9c0002"
NOW = 1790000000.0


def check(name, cond, why=""):
    if cond:
        print("ok %s" % name)
    else:
        FAILS.append(name)
        print("FAIL %s: %s" % (name, why or "condition false"))


# ------------------------------------------------------------ fake adapter

class FakeOAuth(usage.Adapter):
    id = "fake-oauth"

    def credential_from_file(self, doc):
        if "token" not in doc:
            return usage.Failure("no_login", "the login file has no token")
        return usage.Credential(doc["token"], doc.get("exp"), doc.get("scopes"), doc.get("plan"))

    def parse(self, doc):
        try:
            wins = [usage.window(w["id"], w["label"], w["used"], usage.parse_time(w.get("reset")), w.get("secs"))
                    for w in doc["windows"]]
        except (KeyError, TypeError):
            raise usage.ShapeError("shape")
        return doc.get("plan"), wins


class FakeKey(FakeOAuth):
    id = "fake-key"


usage.register(FakeOAuth())
usage.register(FakeKey())


def fake_model():
    """The shipped model with two fake usage sources (not validated: the fake
    adapters are not in USAGE_ADAPTERS, so they can never come from the file)."""
    data = copy.deepcopy(kinds.load().data)
    data["clis"]["claude"]["usage"] = {"adapter": "fake-oauth", "url": "https://example.invalid/claude",
                                       "headers": {"authorization": "Bearer {token}"}, "credential": "file",
                                       "files": ["home:.credentials.json"]}
    data["clis"]["codex"]["usage"] = {"adapter": "fake-oauth", "url": "https://example.invalid/codex",
                                      "headers": {"authorization": "Bearer {token}"}, "credential": "file",
                                      "files": ["home:auth.json"]}
    data["providers"]["zai"]["usage"] = {"adapter": "fake-key", "url": "https://example.invalid/zai",
                                         "headers": {"authorization": "Bearer {token}"}, "credential": "env"}
    return kinds.Model(data, "providers.toml")


# ---------------------------------------------------------------- sandbox

TMP = tempfile.mkdtemp(prefix="agentkit-usage-")
HOME = os.path.join(TMP, "home")
PROFILES = os.path.join(TMP, "profiles")
os.makedirs(HOME)
os.environ["AGENTKIT_PROFILES_DIR"] = PROFILES
os.environ["HOME"] = HOME
os.environ["USERPROFILE"] = HOME
INSTALLED = set(["claude", "codex", "cursor"])
usage._installed = lambda model, env, cli_name: cli_name in INSTALLED


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def login(path, token=PLANTED_LOGIN, **extra):
    doc = {"token": token}
    doc.update(extra)
    write(path, json.dumps(doc))


def tree_state(base):
    state = []
    for dirpath, _dirs, files in sorted(os.walk(base)):
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            with open(p, "rb") as handle:
                state.append((p, hashlib.sha256(handle.read()).hexdigest(), os.stat(p).st_mtime))
    return state


WINDOWS_OK = {"plan": "max", "windows": [
    {"id": "5h", "label": "5-hour", "used": 42, "reset": NOW + 8040, "secs": 18000},
    {"id": "7d", "label": "7-day", "used": 13.5, "reset": NOW + 90000, "secs": 604800}]}
ZAI_OK = {"plan": "lite", "windows": [{"id": "tokens", "label": "tokens", "used": 48, "reset": NOW + 4800, "secs": None}]}

server = FakeUsageServer(routes={"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK},
                                 "/zai": {"json": ZAI_OK}}).start()
MODEL = fake_model()


def env_for(extra=None):
    env = {"HOME": HOME, "USERPROFILE": HOME, "PATH": os.environ.get("PATH", ""), "AGENTKIT_KEYCHAIN": "off",
           "AGENTKIT_USAGE_URL_FAKE_OAUTH": server.base + "/claude",
           "AGENTKIT_USAGE_URL_FAKE_KEY": server.base + "/zai"}
    env.update(extra or {})
    return env


def run(args, env=None, platform=None, now=NOW, model=None):
    out = io.StringIO()
    err = io.StringIO()
    saved = sys.stderr
    sys.stderr = err
    try:
        code = usage.main(model or MODEL, args, env or env_for(), now=now, stdout=out,
                          platform=platform or usage.Platform("linux", False, "utf-8", {}))
    except AkError as exc:
        code = exc.code
        err.write(str(exc))
    finally:
        sys.stderr = saved
    return code, out.getvalue(), err.getvalue()


def rows_of(args, env=None):
    code, out, _ = run(["--json"] + args, env)
    return code, json.loads(out)["rows"] if out.strip() else []


# ------------------------------------------------------------------- core

login(os.path.join(HOME, ".claude", ".credentials.json"))
login(os.path.join(HOME, ".codex", "auth.json"), exp=NOW + 3600)
login(os.path.join(PROFILES, "claude", "work", ".credentials.json"))
login(os.path.join(PROFILES, "claude", "2", ".credentials.json"))
login(os.path.join(PROFILES, "codex", "work", "auth.json"))
os.makedirs(os.path.join(PROFILES, "cursor", "work"))
os.makedirs(os.path.join(PROFILES, "grok", "work"))
ENV = env_for({"ZAI_CODING_API_KEY": PLANTED_PROVIDER, "ZAI_CODING_API_KEY_2": PLANTED_PROVIDER + "-2"})

code, rows = rows_of([], ENV)
order = [(r["cli"], r["profile"]) for r in rows]
check("usage core: one row per credential identity in the documented order",
      order == [("claude", "@default"), ("claude", "@2"), ("claude", "@work"), ("codex", "@default"), ("codex", "@work"),
                ("cursor", "@default"), ("cursor", "@work"), ("grok", "@work"), ("zai", "@default"), ("zai", "@2")], str(order))
moved = env_for({"ZAI_CODING_API_KEY": PLANTED_PROVIDER, "CLAUDE_CONFIG_DIR": os.path.join(PROFILES, "claude", "work")})
_c, moved_rows = rows_of(["claude"], moved)
check("usage core: a home variable on a profile directory keeps @default its own row (no merged accounts)",
      [r["profile"] for r in moved_rows] == ["@default", "@2", "@work"], str([r["profile"] for r in moved_rows]))
_homes = dict((r.profile, r.ctx.root("home")) for r in usage.enumerate_rows(MODEL, moved) if r.cli == "claude")
check("usage core: ... and @default reads the CLI's own home, never the profile the variable names",
      _homes.get("@default") == os.path.join(HOME, ".claude")
      and _homes.get("@work") == os.path.join(PROFILES, "claude", "work"), str(_homes))
_custom = os.path.join(HOME, "custom-claude")
_homes = dict((r.profile, r.ctx.root("home")) for r in usage.enumerate_rows(MODEL, dict(moved, CLAUDE_CONFIG_DIR=_custom))
              if r.cli == "claude")
check("usage core: a home moved outside ak's profile tree is still @default's home",
      _homes.get("@default") == _custom, str(_homes))
zai = [r for r in rows if r["cli"] == "zai"]
check("usage core: four glm kinds of one key collapse into one row",
      len(zai) == 2 and zai[0]["kinds"] == ["claude-glm", "codex-glm", "opencode-glm", "pi-glm"], str(zai))
check("usage core: ok rows carry the provider's own windows",
      rows[0]["status"] == "ok" and [w["id"] for w in rows[0]["windows"]] == ["5h", "7d"] and rows[0]["plan"] == "max")
check("usage core: used_pct, reset and window length are normalised",
      rows[0]["windows"][0]["used_pct"] == 42 and rows[0]["windows"][0]["resets_at"] == usage.iso_utc(NOW + 8040)
      and rows[0]["windows"][0]["window_seconds"] == 18000 and rows[0]["windows"][1]["used_pct"] == 13.5)
cursor = [r for r in rows if r["cli"] == "cursor"]
check("usage core: unsupported rows say why and carry no windows",
      all(r["status"] == "unsupported" and r["reason"] and r["windows"] == [] for r in cursor))
check("usage core: exit 0 when every row is ok or unsupported", code == 0, str(code))

text = run([], ENV)[1]
check("usage core: the table names the columns and a bar with its percent",
      text.startswith("  PROFILE") and "5-hour" in text and "42%" in text and "in 2h 14m" in text, text[:300])
check("usage core: unsupported rows print n/d with the reason", "n/d" in text and "web session" in text)
check("usage core: a second run is byte-identical", run([], ENV)[1] == text)
lines = text.splitlines()
titles = [line for line in lines if line and not line.startswith(" ") and not line.startswith("n/d")]
check("usage core: one titled block per CLI or provider, the human name next to the id",
      sorted(t.split()[0] for t in titles) == ["claude", "codex", "cursor", "grok", "zai"] and "Claude Code" in titles[0], str(titles))
check("usage core: blocks with a readable quota come first (kit order), then the n/d and no-login ones",
      [t.split()[0] for t in titles] == ["claude", "codex", "zai", "cursor", "grok"], str(titles))
check("usage core: --json keeps the kit order (only the table moves blocks)",
      [r["cli"] for r in rows if r["cli"] in ("cursor", "zai")][0] == "cursor", str([r["cli"] for r in rows]))
title_of = {t.split()[0]: t for t in titles}
cursor_lines = lines[lines.index(title_of["cursor"]) + 1:lines.index(title_of["grok"]) - 1]
check("usage core: an account with no readable quota is listed under its CLI, n/d with the reason",
      len(cursor_lines) == 2 and all("n/d" in line and "web session only" in line for line in cursor_lines), str(cursor_lines))
grok_line = lines[lines.index(title_of["grok"]) + 1]
check("usage core: an account with no login says so under its CLI, with how to log in and the reason",
      grok_line.startswith("  @work") and "no login" in grok_line and "log in: ak grok @work" in grok_line
      and "per-session only" in grok_line, grok_line)
check("usage core: nothing folds into a closing n/d line any more", not any(line.startswith("n/d") for line in lines), text)
grok_row = next(r for r in rows if r["cli"] == "grok")
check("usage core: --json says the account is not connected", grok_row["status"] == "unsupported" and grok_row.get("connected") is False, str(grok_row))
check("usage core: a blank line separates the blocks and every account sits indented under its title",
      all(lines[lines.index(t) - 1] == "" for t in titles)
      and all(line.startswith("  @") for line in lines if "@" in line and not line.startswith("n/d")), text)
check("usage core: the id of the CLI is not repeated on its account rows", not any(line.startswith("claude  @") for line in lines))
fit = usage.Platform("linux", True, "utf-8", {"TERM": "xterm"}, 60)
narrow = run([], ENV, platform=fit)[1]
check("usage core: on a terminal every line fits its width (notes are shortened, never wrapped)",
      all(len(usage._visible(line)) <= 60 for line in narrow.splitlines()), narrow)
check("usage core: -v keeps every note whole, even on a narrow terminal",
      "usage is only available through the Cursor web session" in run(["-v"], ENV, platform=fit)[1])
check("usage core: -v and --verbose are the same option", run(["-v"], ENV)[1] == run(["--verbose"], ENV)[1])
check("usage core: the table's short notes never reach --json", "_short" not in run(["--json"], ENV)[1])


# --json against the schema
code, out, _ = run(["--json"], ENV)
doc_path = os.path.join(TMP, "usage.json")
write(doc_path, out)
proc = subprocess.run([sys.executable, os.path.join(HERE, "schema_check.py"),
                       os.path.join(ROOT, "docs", "schema", "usage-v1.json"), doc_path],
                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
check("usage json: output validates against docs/schema/usage-v1.json", proc.stdout.decode().strip() == "valid",
      proc.stdout.decode()[:300])
doc = json.loads(out)
check("usage json: schema usage-v1, interface 1, UTC timestamp",
      doc["schema"] == "usage-v1" and doc["interface"] == 1 and doc["generated_at"] == usage.iso_utc(NOW))
check("usage json: one JSON object and no ANSI", out.lstrip().startswith("{") and "\x1b" not in out)

# filters
_, only_claude = rows_of(["claude"], ENV)
check("usage core: a CLI filter keeps only that CLI", {r["cli"] for r in only_claude} == {"claude"})
_, only_glm = rows_of(["claude-glm"], ENV)
check("usage core: a provider kind filter selects the provider rows", {r["cli"] for r in only_glm} == {"zai"})
_, only_work = rows_of(["@work"], ENV)
check("usage core: a profile filter keeps only that profile", {r["profile"] for r in only_work} == {"@work"})
_, both = rows_of(["codex", "@work"], ENV)
check("usage core: kind and profile filters combine", [(r["cli"], r["profile"]) for r in both] == [("codex", "@work")])
check("usage core: @default and @1 name the same profile", rows_of(["claude", "@1"], ENV)[1] == rows_of(["claude", "@default"], ENV)[1])
check("usage core: an unknown kind is a usage error (exit 2)", run(["nope"], ENV)[0] == 2)
check("usage core: an unknown option is a usage error (exit 2)", run(["--bogus"], ENV)[0] == 2)
check("usage core: two profiles are a usage error", run(["@a", "@b"], ENV)[0] == 2)
check("usage core: a bad --timeout is a usage error", run(["--timeout", "0"], ENV)[0] == 2 and run(["--timeout"], ENV)[0] == 2)
check("usage core: --help exits 0 and prints the grammar", run(["--help"], ENV)[0] == 0 and "ak usage" in run(["--help"], ENV)[1])
code, out, err = run(["claude", "@nowhere"], ENV)
check("usage core: nothing to report exits 3 with a hint", code == 3 and "nothing to report" in err, "%s %s" % (code, err))

# exit codes
login(os.path.join(HOME, ".claude", ".credentials.json"), exp=NOW - 10)
before = len(server.requests)
code, rows = rows_of(["claude", "@default"], ENV)
check("usage core: an expired login is reported without any request",
      rows[0]["status"] == "expired" and len(server.requests) == before and code == 1, str(rows[0]))
login(os.path.join(HOME, ".claude", ".credentials.json"))
os.remove(os.path.join(PROFILES, "claude", "2", ".credentials.json"))
code, rows = rows_of(["claude", "@2"], ENV)
check("usage core: a profile without a login is no_login (exit 1)", rows[0]["status"] == "no_login" and code == 1)
write(os.path.join(HOME, ".codex", "auth.json"), "{ not json")
_, rows = rows_of(["codex", "@default"], ENV)
check("usage core: an unreadable login file is an error row, not a crash", rows[0]["status"] == "error")
login(os.path.join(HOME, ".codex", "auth.json"), exp=NOW + 3600)
server.set_routes({"/claude": {"json": {"unexpected": True}}, "/zai": {"json": ZAI_OK}})
_, rows = rows_of(["claude", "@default"], ENV)
check("usage core: a changed response shape is error: unexpected response shape",
      rows[0]["status"] == "error" and rows[0]["error"] == "unexpected response shape", str(rows[0]))
server.set_routes({"/claude": {"status": 500, "body": "boom"}})
_, rows = rows_of(["claude", "@default"], ENV)
check("usage core: an HTTP error is reported with its code only", rows[0]["error"] == "HTTP 500", str(rows[0]))
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})

# network rules
check("usage core: an override to a non-loopback host is refused (exit 2)",
      run(["claude", "@default"], env_for({"AGENTKIT_USAGE_URL_FAKE_OAUTH": "http://example.com/x"}))[0] == 2)
check("usage core: an override with a file scheme is refused (exit 2)",
      run(["claude", "@default"], env_for({"AGENTKIT_USAGE_URL_FAKE_OAUTH": "file:///etc/passwd"}))[0] == 2)

# rendering: colour and ASCII fallback
tty = usage.Platform("linux", True, "utf-8", {"TERM": "xterm"})
check("usage core: colour only on a terminal", "\x1b[" in run(["claude", "@default"], ENV, platform=tty)[1]
      and "\x1b[" not in run(["claude", "@default"], ENV)[1])
check("usage core: --no-color and NO_COLOR switch it off",
      "\x1b[" not in run(["--no-color", "claude", "@default"], ENV, platform=tty)[1]
      and "\x1b[" not in run(["claude", "@default"], ENV, platform=usage.Platform("linux", True, "utf-8", {"NO_COLOR": "1"}))[1])
check("usage core: colour is off for TERM=dumb",
      "\x1b[" not in run(["claude", "@default"], ENV, platform=usage.Platform("linux", True, "utf-8", {"TERM": "dumb"}))[1])
ascii_out = run(["claude", "@default"], ENV, platform=usage.Platform("windows", False, "cp1252", {}))[1]
check("usage core: a non-UTF-8 console gets an ASCII bar", "#" in ascii_out and all(ord(c) < 128 for c in ascii_out), ascii_out[:200])
check("usage core: the UTF-8 bar uses block characters", "█" in run(["claude", "@default"], ENV)[1])
win = usage.Platform("windows", True, "utf-8", {"TERM": "xterm"})
check("usage core: Windows colour needs a terminal that announces itself",
      not usage.Platform("windows", True, "utf-8", {}).supports_color() and win.supports_color())

# secrecy and read-only
everything = ""
for args in ([], ["--json"], ["claude"], ["codex", "@work"], ["nope"], ["--timeout", "1"]):
    code, out, err = run(args, ENV)
    everything += out + err
check("usage core: no token or key value reaches any output or message",
      PLANTED_LOGIN not in everything and PLANTED_PROVIDER not in everything, "a planted value leaked")
sent = [r["auth"] for r in server.requests if r["auth"]]
check("usage core: the credential reached the endpoint (as a bearer, hashed in the log)",
      hashlib.sha256(("Bearer " + PLANTED_LOGIN).encode()).hexdigest()[:12] in sent)
CACHE_DIR = os.path.join(HOME, ".local", "state", "agentkit", "usage-cache")
state = tree_state(TMP)
run([], ENV)
run(["--json"], ENV)


def _outside_cache(rows):
    return [s for s in rows if s[0] != doc_path and not s[0].startswith(CACHE_DIR + os.sep)]


check("usage core: a run changes nothing under the home or the profiles (only the kit's usage cache)",
      _outside_cache(tree_state(TMP)) == _outside_cache(state))
cached = sorted(os.listdir(CACHE_DIR)) if os.path.isdir(CACHE_DIR) else []
check("usage cache: a live ak usage refreshes the cache, one file per ok account", "claude@default.json" in cached, cached)
blob = "".join(open(os.path.join(CACHE_DIR, n)).read() for n in cached)
check("usage cache: no token or key value reaches a cache file",
      cached and PLANTED_LOGIN not in blob and PLANTED_PROVIDER not in blob and "Bearer" not in blob)
if os.name == "posix":
    check("usage cache: cache files are 0600 and the directory 0700",
          cached and all(os.stat(os.path.join(CACHE_DIR, n)).st_mode & 0o777 == 0o600 for n in cached)
          and os.stat(CACHE_DIR).st_mode & 0o777 == 0o700)


# ------------------------------------------------------------- resilience

import time  # noqa: E402


class FakeBoom(FakeOAuth):
    id = "fake-boom"

    def parse(self, doc):
        raise RuntimeError("parser bug")


class FakeScoped(FakeOAuth):
    id = "fake-scoped"
    required_scope = "user:profile"


usage.register(FakeBoom())
usage.register(FakeScoped())
leak_probe = ""


def codex_row(routes, extra_args=None, adapter=None, env_extra=None, model=None):
    server.set_routes(routes)
    return rows_of(["codex", "@default"] + (extra_args or []), env_for(env_extra))


GOOD = {"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}}
ENV_CODEX = {"AGENTKIT_USAGE_URL_FAKE_OAUTH": server.base + "/codex"}
MODES = [
    ("a 500 is HTTP 500", {"/codex": {"status": 500, "body": "boom"}}, "error", "HTTP 500"),
    ("a 429 is rate_limited", {"/codex": {"status": 429, "body": "{}"}}, "rate_limited", "rate limited"),
    ("a 401 is no_scope with guidance", {"/codex": {"status": 401, "body": "{}"}}, "no_scope", "HTTP 401"),
    ("a 403 is no_scope with guidance", {"/codex": {"status": 403, "body": "{}"}}, "no_scope", "HTTP 403"),
    ("a redirect is never followed", {"/codex": {"redirect": "/other"}, "/other": {"json": WINDOWS_OK}}, "error", "unexpected redirect"),
    ("an oversized body is refused", {"/codex": {"size": 2 * 1024 * 1024}}, "error", "response too large"),
    ("truncated JSON is an unexpected shape", {"/codex": {"body": "{\"plan\": "}}, "error", "unexpected response shape"),
    ("an empty body is an unexpected shape", {"/codex": {"body": ""}}, "error", "unexpected response shape"),
    ("a wrong shape is an unexpected shape", {"/codex": {"json": {"windows": "nope"}}}, "error", "unexpected response shape"),
    ("a missing path (404) is HTTP 404", {}, "error", "HTTP 404"),
]
for label, routes, want_status, want_text in MODES:
    server.requests[:] = []
    _, rows = codex_row(routes, env_extra=ENV_CODEX)
    row = rows[0]
    leak_probe += json.dumps(row)
    check("usage resilience: %s" % label, row["status"] == want_status and want_text in (row["error"] or ""), str(row))
check("usage resilience: a redirect target is never requested", "/other" not in [r["path"] for r in server.requests])

# slow endpoint: the per-request timeout bounds the wait
server.requests[:] = []
started = time.time()
_, rows = codex_row({"/codex": {"json": WINDOWS_OK, "delay": 3}}, ["--timeout", "1"], env_extra=ENV_CODEX)
elapsed = time.time() - started
check("usage resilience: a slow endpoint times out at --timeout", rows[0]["error"] == "timed out after 1s" and elapsed < 2.8,
      "%s %.1f" % (rows[0], elapsed))

# a parser bug costs one row, not the run
boom = copy.deepcopy(MODEL.data)
boom["clis"]["codex"]["usage"]["adapter"] = "fake-boom"
boom_model = kinds.Model(boom, "providers.toml")
server.set_routes(GOOD)
code, out, _ = run(["--json"], env_for({"AGENTKIT_USAGE_URL_FAKE_BOOM": server.base + "/codex"}), model=boom_model)
rows = json.loads(out)["rows"]
codex_default = [r for r in rows if r["cli"] == "codex" and r["profile"] == "@default"][0]
claude_default = [r for r in rows if r["cli"] == "claude" and r["profile"] == "@default"][0]
check("usage resilience: an unexpected parser exception becomes an error row", codex_default["error"] == "internal error (RuntimeError)", str(codex_default))
check("usage resilience: the other rows are unaffected", claude_default["status"] == "ok" and code == 1)

# scopes known before any request
scoped = copy.deepcopy(MODEL.data)
scoped["clis"]["codex"]["usage"]["adapter"] = "fake-scoped"
login(os.path.join(HOME, ".codex", "auth.json"), exp=NOW + 3600, scopes=["user:inference"])
server.requests[:] = []
_, out, _ = run(["--json", "codex", "@default"], env_for({"AGENTKIT_USAGE_URL_FAKE_SCOPED": server.base + "/codex"}), model=kinds.Model(scoped, "providers.toml"))
row = json.loads(out)["rows"][0]
check("usage resilience: a login lacking the needed scope is no_scope without a request",
      row["status"] == "no_scope" and "user:profile" in row["error"] and not server.requests, str(row))
login(os.path.join(HOME, ".codex", "auth.json"), exp=NOW + 3600)

# healthy rows still print when another fails
server.set_routes({"/claude": {"status": 500, "body": "x"}, "/zai": {"json": ZAI_OK}})
code2, text2, _ = run([], ENV)
check("usage resilience: the table still prints healthy rows next to failing ones",
      "tokens" in text2 and "48%" in text2 and "HTTP 500" in text2 and code2 == 1, text2[:400])
leak_probe += text2

# parallel: ten logins against a 1 s endpoint finish far sooner than ten seconds
for i in range(1, 9):
    login(os.path.join(PROFILES, "claude", "r%d" % i, ".credentials.json"))
server.set_routes({"/claude": {"json": WINDOWS_OK, "delay": 1}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})
server.requests[:] = []
started = time.time()
code, rows = rows_of(["claude"], ENV)
elapsed = time.time() - started
served = len([r for r in server.requests if r["path"] == "/claude"])
check("usage resilience: ten slow rows run in parallel", served >= 10 and elapsed < 4.5, "%d requests in %.1fs" % (served, elapsed))
check("usage resilience: results keep the documented row order", [r["profile"] for r in rows] ==
      ["@default", "@2"] + ["@r%d" % i for i in range(1, 9)] + ["@work"], str([r["profile"] for r in rows]))
server.set_routes(GOOD)
import shutil  # noqa: E402
for i in range(1, 9):
    shutil.rmtree(os.path.join(PROFILES, "claude", "r%d" % i))

# exit-code matrix
check("usage resilience: exit codes - ok 0, problem 1, usage 2, nothing 3",
      run(["cursor"], ENV)[0] == 0 and run(["claude", "@2"], ENV)[0] == 1 and run(["--bogus"], ENV)[0] == 2
      and run(["claude", "@nowhere"], ENV)[0] == 3)
check("usage resilience: no failure message carries a token", PLANTED_LOGIN not in leak_probe and PLANTED_PROVIDER not in leak_probe)


# --------------------------------------------------------------- platforms

PLATFORMS = [usage.Platform(n, False, "utf-8", {}) for n in ("linux", "macos", "windows")]
rendered = [run(["claude", "@default"], ENV, platform=p)[1] for p in PLATFORMS]
check("usage platform: the table is identical on Linux, macOS and Windows once colour is off",
      len(set(rendered)) == 1, "\n---\n".join(rendered))
check("usage platform: JSON is identical on all three",
      len({run(["--json", "claude", "@default"], ENV, platform=p)[1] for p in PLATFORMS}) == 1)
check("usage platform: colour needs a terminal everywhere, and on Windows one that announces itself",
      [usage.Platform(n, True, "utf-8", {"TERM": "xterm"}).supports_color() for n in ("linux", "macos", "windows")] == [True, True, True]
      and not usage.Platform("windows", True, "utf-8", {}).supports_color()
      and not usage.Platform("windows", False, "utf-8", {"WT_SESSION": "1"}).supports_color())
check("usage platform: a legacy console encoding gets the ASCII bar, UTF-8 the blocks",
      "#" in run(["claude", "@default"], ENV, platform=usage.Platform("windows", False, "cp1252", {}))[1]
      and "\u2588" in run(["claude", "@default"], ENV, platform=usage.Platform("windows", False, "utf-8", {}))[1])

# Windows: no HOME, only USERPROFILE; a login file with a BOM and CRLF line ends
win_env = {k: v for k, v in ENV.items() if k != "HOME"}
win_env["USERPROFILE"] = HOME
bom = "\ufeff" + json.dumps({"token": PLANTED_LOGIN}, indent=2).replace("\n", "\r\n")
with open(os.path.join(HOME, ".claude", ".credentials.json"), "wb") as handle:
    handle.write(bom.encode("utf-8"))
check("usage platform: the home comes from USERPROFILE when HOME is unset (Windows)",
      rows_of(["claude", "@default"], win_env)[1][0]["status"] == "ok")
check("usage platform: a UTF-8 BOM and CRLF in a login file are tolerated", rows_of(["claude", "@default"], win_env)[1][0]["status"] == "ok")
login(os.path.join(HOME, ".claude", ".credentials.json"))


class CP1252Out(io.StringIO):
    encoding = "cp1252"

    def write(self, text):
        text.encode("cp1252")        # what a legacy console does: raises on what it cannot show
        return io.StringIO.write(self, text)


odd = copy.deepcopy(WINDOWS_OK)
odd["plan"] = "Max \u2605 5x"
server.set_routes({"/claude": {"json": odd}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})
legacy = CP1252Out()
code = usage.main(MODEL, ["claude", "@default"], ENV, now=NOW, stdout=legacy, platform=usage.Platform("windows", False, "cp1252", {}))
check("usage platform: a character the console cannot show is replaced, never raised", code == 0 and "Max ? 5x" in legacy.getvalue(), legacy.getvalue()[:200])
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})

# no POSIX-only primitive in the shared code path (also enforced by the scope and the gate)
import re  # noqa: E402
source = open(os.path.join(ROOT, "lib", "usage.py"), encoding="utf-8").read()
banned = re.findall(r"import (?:fcntl|pwd|grp|termios|resource)\b|os\.fork|signal\.alarm|os\.getuid\b|/home/|C:\\\\", source)
check("usage platform: lib/usage.py has no POSIX-only import or hardcoded path", not banned, str(banned))


# --------------------------------------------------- review hardening checks

esc = copy.deepcopy(WINDOWS_OK)
esc["plan"] = "max\x1b]0;pwned\x07\x1b[2J" + "x" * 200
esc["windows"][0]["label"] = "5-hour\x1b[31m"
server.set_routes({"/claude": {"json": esc}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})
code, text, _ = run(["claude", "@default"], ENV)
code_j, out_j, _ = run(["--json", "claude", "@default"], ENV)
check("usage review: control characters from a response never reach the terminal (table and JSON)",
      "\x1b" not in text and "\x07" not in text and "\x1b" not in out_j and "\x07" not in out_j, repr(text[:120]))
check("usage review: a vendor-supplied plan label is capped", len(json.loads(out_j)["rows"][0]["plan"]) <= 60)
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})

big = os.path.join(HOME, ".claude", ".credentials.json")
with open(big, "wb") as handle:
    handle.write(b"{\"claudeAiOauth\": {\"accessToken\": \"" + b"a" * (2 * 1024 * 1024) + b"\"}}")
code, rows = rows_of(["claude", "@default"], ENV)
check("usage review: an oversized login file is an error row, not read whole", rows[0]["status"] == "error" and "large" in rows[0]["error"], str(rows[0]))
login(big)

saved = {k: os.environ.get(k) for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "NO_PROXY", "no_proxy")}
try:
    for k in saved:
        os.environ.pop(k, None)
    os.environ["http_proxy"] = os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"      # a dead proxy
    os.environ["https_proxy"] = os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
    code, rows = rows_of(["claude", "@default"], ENV)
    check("usage review: a loopback override ignores the proxy variables of the environment",
          rows[0]["status"] == "ok", str(rows[0]))
finally:
    for k in saved:
        os.environ.pop(k, None)
        if saved[k] is not None:
            os.environ[k] = saved[k]


# non-finite and absurd numbers from a response never become a percentage or a crash
for label, doc in (("NaN", {"plan": "x", "windows": [{"id": "5h", "label": "5-hour", "used": float("nan"), "reset": None}]}),
                   ("Infinity", {"plan": "x", "windows": [{"id": "5h", "label": "5-hour", "used": float("inf"), "reset": None}]})):
    server.set_routes({"/claude": {"json": doc}})
    row = rows_of(["claude", "@default"], ENV)[1][0]
    check("usage review: a %s utilization is an unexpected shape, not 100 %%" % label,
          row["status"] == "error" and row["error"] == "unexpected response shape", str(row))
server.set_routes({"/claude": {"json": {"plan": "x", "windows": [{"id": "5h", "label": "5-hour", "used": 5, "reset": 10 ** 30}]}}})
row = rows_of(["claude", "@default"], ENV)[1][0]
check("usage review: an out-of-range reset time becomes unknown, not an error",
      row["status"] == "ok" and row["windows"][0]["resets_at"] is None, str(row))
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})

# The bar: fixed width; any nonzero use is visible; below 100 never full.
for pct in (0, 1, 4, 14, 50, 99, 100):
    for utf8 in (True, False):
        bar = usage._bar(pct, utf8)
        mode = "utf-8" if utf8 else "ascii"
        empty = "░" if utf8 else "-"
        check("usage bar %s %d%%: ten cells wide" % (mode, pct), len(bar) == 10, repr(bar))
        check("usage bar %s %d%%: empty only at 0%%" % (mode, pct), (bar == empty * 10) == (pct == 0), repr(bar))
        check("usage bar %s %d%%: full only at 100%%" % (mode, pct), (bar == ("█" if utf8 else "#") * 10) == (pct == 100), repr(bar))
check("usage bar: 4% shows the thinnest mark", usage._bar(4, True).startswith(("▏", "▎", "▍")), repr(usage._bar(4, True)))
check("usage bar: 14% draws more than 10%", usage._bar(14, True) != usage._bar(10, True), repr(usage._bar(14, True)))
check("usage bar: 1% in ASCII is one '#'", usage._bar(1, False) == "#" + "-" * 9, repr(usage._bar(1, False)))
check("usage bar: 99% is not full in either mode", usage._bar(99, True) != "█" * 10 and usage._bar(99, False) != "#" * 10, "")

# ------------------------------------------------------ antigravity source

AGY_HOME = os.path.join(PROFILES, "antigravity", "acc1", "home", ".gemini", "antigravity-cli")
AGY_LOGIN = "PLANTED-AGY-7f3a9c0003"
AGY_RENEWAL = "PLANTED-AGY-7f3a9c0004"
write(os.path.join(AGY_HOME, "antigravity-oauth-token"),
      json.dumps({"auth_method": "consumer", "id_token": "x",
                  "token": {"access_token": AGY_LOGIN, "refresh_token": AGY_RENEWAL, "token_type": "Bearer",
                            "expiry": usage.iso_utc(NOW + 1800)}}))
os.makedirs(os.path.join(PROFILES, "antigravity", "acc2", "home", ".gemini", "antigravity-cli"))
AGY_LOAD = {"currentTier": {"id": "free-tier", "name": "Antigravity"}, "cloudaicompanionProject": "aicode-consumers",
            "paidTier": {"id": "g1-pro-tier", "name": "Google AI Pro"}}
AGY_QUOTA = {"groups": [
    {"displayName": "Gemini Models", "description": "Models within this group: Gemini Flash, Gemini Pro", "buckets": [
        {"bucketId": "gemini-weekly", "displayName": "Weekly Limit Remaining", "window": "weekly",
         "resetTime": usage.iso_utc(NOW + 90000), "remainingFraction": 0.9266615},
        {"bucketId": "gemini-5h", "displayName": "Five Hour Limit Remaining", "window": "5h",
         "resetTime": usage.iso_utc(NOW + 7200), "remainingFraction": 0.25}]},
    {"displayName": "Claude and GPT models", "buckets": [
        {"bucketId": "3p-weekly", "window": "weekly", "resetTime": usage.iso_utc(NOW + 500000), "remainingFraction": 1},
        {"bucketId": "3p-5h", "window": "5h", "resetTime": usage.iso_utc(NOW + 18000)}]}]}
AGY_ROUTES = {"/agy/v1internal:loadCodeAssist": {"json": AGY_LOAD}, "/agy/v1internal:retrieveUserQuotaSummary": {"json": AGY_QUOTA}}
ENV_AGY = env_for({"AGENTKIT_USAGE_URL_ANTIGRAVITY_QUOTA": server.base + "/agy"})
server.set_routes(AGY_ROUTES)
del server.requests[:]
code, agy_rows = rows_of(["antigravity"], ENV_AGY)
acc1 = next((r for r in agy_rows if r["profile"] == "@acc1"), None)
acc2 = next((r for r in agy_rows if r["profile"] == "@acc2"), None)
check("usage antigravity: a profile with agy's token file is an ok row; the paid tier (AI Pro) wins over the base free tier",
      acc1 is not None and acc1["status"] == "ok" and acc1["plan"] == "AI Pro" and acc1["source"] == "antigravity-quota", str(acc1))
check("usage antigravity: one window per group bucket, the 5-hour one first, named by period and family, used = 100 - remaining",
      acc1 is not None and [(w["id"], w["label"], w["used_pct"], w["window_seconds"]) for w in acc1["windows"]]
      == [("gemini-5h", "5-hour Gemini", 75, 18000), ("gemini-weekly", "7-day Gemini", 7.3, 604800),
          ("3p-5h", "5-hour Claude and GPT", 0, 18000), ("3p-weekly", "7-day Claude and GPT", 0, 604800)]
      and acc1["windows"][0]["resets_at"] == usage.iso_utc(NOW + 7200) and acc1["windows"][1]["resets_at"] == usage.iso_utc(NOW + 90000), str(acc1))
check("usage antigravity: two POSTs with the login, the tier call first, the quota call with a body",
      [(q["method"], q["path"]) for q in server.requests] == [("POST", "/agy/v1internal:loadCodeAssist"),
                                                              ("POST", "/agy/v1internal:retrieveUserQuotaSummary")]
      and all(q["auth"] == usage_digest("Bearer " + AGY_LOGIN) and q.get("body_length", 0) > 0 for q in server.requests), str(server.requests))
check("usage antigravity: a profile without the file is no_login with how to log in",
      acc2 is not None and acc2["status"] == "no_login" and code == 1, str(acc2))
text = run(["antigravity"], ENV_AGY)[1]
agy_titles = [line for line in text.splitlines() if line.startswith("antigravity")]
check("usage antigravity: the table lists both accounts under one antigravity block",
      agy_titles == ["antigravity \u00b7 Antigravity CLI"] and "@acc1" in text and "AI Pro" in text
      and "5-hour Gemini" in text and "7-day Claude and GPT" in text and "75%" in text and "@acc2" in text
      and "log in: ak antigravity @acc2" in text, text)
for label, routes, want_status, want_text in (
        ("the tier call refused (403)", {"/agy/v1internal:loadCodeAssist": {"status": 403, "json": {"error": {}}}}, "no_scope", "sign in again"),
        ("the quota call failing (500)", dict(AGY_ROUTES, **{"/agy/v1internal:retrieveUserQuotaSummary": {"status": 500, "body": "x"}}), "error", "HTTP 500"),
        ("a tier answer that is not JSON", {"/agy/v1internal:loadCodeAssist": {"body": "nope"}}, "error", "unexpected response shape"),
        ("a quota answer without groups", dict(AGY_ROUTES, **{"/agy/v1internal:retrieveUserQuotaSummary": {"json": {"x": 1}}}), "error", "unexpected response shape"),
        ("a quota answer with no group at all", dict(AGY_ROUTES, **{"/agy/v1internal:retrieveUserQuotaSummary": {"json": {"groups": []}}}), "unsupported", "no quota groups")):
    server.set_routes(routes)
    _c, mode_rows = rows_of(["antigravity", "@acc1"], ENV_AGY)
    row = mode_rows[0] if mode_rows else {}
    check("usage antigravity: %s -> %s" % (label, want_status),
          row.get("status") == want_status and want_text in (row.get("error") or row.get("reason") or ""), str(row))
server.set_routes(AGY_ROUTES)
write(os.path.join(AGY_HOME, "antigravity-oauth-token"), json.dumps({"token": {"access_token": AGY_LOGIN, "expiry": usage.iso_utc(NOW - 5)}}))
_c, expired_rows = rows_of(["antigravity", "@acc1"], ENV_AGY)
check("usage antigravity: an expired login is reported without a request", expired_rows[0]["status"] == "expired", str(expired_rows[0]))
write(os.path.join(AGY_HOME, "antigravity-oauth-token"), json.dumps({"auth_method": "consumer"}))
_c, bare_rows = rows_of(["antigravity", "@acc1"], ENV_AGY)
check("usage antigravity: a token file without an access token is no_login", bare_rows[0]["status"] == "no_login", str(bare_rows[0]))
# The Keychain item of a `shared = true` login entry serves a profile too (one slot per machine).
_ctx_profile = kinds.Context(MODEL.kind("antigravity"), env_for(), HOME, profile_dir=os.path.join(PROFILES, "antigravity", "acc2"))
check("usage antigravity: a shared Keychain entry names the same item for a profile; a plain one applies to the default home only",
      profiles.keychain_services([{"service": "gemini", "account": "antigravity", "shared": True}], _ctx_profile) == [("gemini", "antigravity")]
      and profiles.keychain_services([{"service": "gemini", "account": "antigravity"}], _ctx_profile) == []
      and profiles.keychain_services([{"service": "gemini", "account": "antigravity"}], kinds.Context(MODEL.kind("antigravity"), env_for(), HOME)) == [("gemini", "antigravity")])
# macOS: the default home's login is an opaque Keychain item — connected, quota not readable
saved_os, saved_has = usage.os_name, profiles.keychain_has
usage.os_name = lambda: "macos"
profiles.keychain_has = lambda entries, env, ctx=None: True
INSTALLED.add("antigravity")
try:
    _c, mac_rows = rows_of(["antigravity", "@default"], env_for({"AGENTKIT_USAGE_URL_ANTIGRAVITY_QUOTA": server.base + "/agy"}))
    mac = mac_rows[0] if mac_rows else {}
    _c, mac_profile_rows = rows_of(["antigravity", "@acc2"], env_for({"AGENTKIT_USAGE_URL_ANTIGRAVITY_QUOTA": server.base + "/agy"}))
    check("usage antigravity: on macOS a profile without a login file shares the machine's Keychain login (n/d, connected)",
          mac_profile_rows and mac_profile_rows[0]["status"] == "unsupported" and mac_profile_rows[0].get("connected") is True, str(mac_profile_rows))
    check("usage antigravity: on macOS a Keychain login is n/d but connected (the item is opaque)",
          mac.get("status") == "unsupported" and mac.get("connected") is True and "Keychain" in (mac.get("reason") or ""), str(mac))
    mac_text = run(["antigravity", "@default"], env_for({"AGENTKIT_USAGE_URL_ANTIGRAVITY_QUOTA": server.base + "/agy"}))[1]
    check("usage antigravity: the macOS table row says logged in, not readable", "logged in: Keychain login; not readable" in mac_text, mac_text)
    profiles.keychain_has = lambda entries, env, ctx=None: None
    _c, off_rows = rows_of(["antigravity", "@default"], env_for({"AGENTKIT_USAGE_URL_ANTIGRAVITY_QUOTA": server.base + "/agy"}))
    check("usage antigravity: when the Keychain cannot be asked the row is no_login, never a guess",
          off_rows and off_rows[0]["status"] == "no_login", str(off_rows))
finally:
    usage.os_name, profiles.keychain_has = saved_os, saved_has
    INSTALLED.discard("antigravity")
write(os.path.join(AGY_HOME, "antigravity-oauth-token"), json.dumps({"token": {"access_token": AGY_LOGIN, "expiry": usage.iso_utc(NOW + 1800)}}))
server.set_routes(dict(AGY_ROUTES, **{"/agy/v1internal:loadCodeAssist": {"json": {"currentTier": {"id": "free-tier"},
                                                                               "cloudaicompanionProject": "aicode-consumers"}}}))
_c, free_rows = rows_of(["antigravity", "@acc1"], ENV_AGY)
check("usage antigravity: without a paid tier the plan is the current tier (free)", free_rows[0]["plan"] == "free", str(free_rows[0]))
server.set_routes(AGY_ROUTES)
secrecy = run(["antigravity", "-v"], ENV_AGY)
check("usage antigravity: the planted tokens never reach the output",
      AGY_LOGIN not in secrecy[1] + secrecy[2] and AGY_RENEWAL not in secrecy[1] + secrecy[2])
shutil.rmtree(os.path.join(PROFILES, "antigravity"))
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})


# ------------------------------------------------------ last known reading
# A row that cannot be read now keeps showing what was last read (display
# only): never on an ok row, never older than seven days, never a number for
# a window that is over, and never visible to ak pick or ak capacity.

import capacity  # noqa: E402
import pick  # noqa: E402

LATER = NOW + 3 * 3600                      # the 5-hour window (reset at NOW + 8040) is over, the 7-day one is not
WORK_LOGIN = os.path.join(PROFILES, "claude", "work", ".credentials.json")
WORK_CACHE = os.path.join(CACHE_DIR, "claude@work.json")
SCHEMA_FILE = os.path.join(ROOT, "docs", "schema", "usage-v1.json")


def rows_at(args, now, env=None):
    code, out, _ = run(["--json"] + args, env or ENV, now=now)
    return code, json.loads(out)["rows"], out


def schema_valid(text):
    path = os.path.join(TMP, "last-known.json")
    write(path, text)
    proc = subprocess.run([sys.executable, os.path.join(HERE, "schema_check.py"), SCHEMA_FILE, path],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return proc.stdout.decode().strip()


server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})
login(WORK_LOGIN)
code, fresh, fresh_out = rows_at(["claude"], NOW)
check("usage last known: an ok row never carries last_known",
      [r["profile"] for r in fresh if r["status"] == "ok"] == ["@default", "@work"]
      and not any("last_known" in r for r in fresh if r["status"] == "ok"), str(fresh))
cache_before = open(WORK_CACHE).read()

login(WORK_LOGIN, exp=LATER - 10)
before = len(server.requests)
files_before = tree_state(TMP)
code, rows, out = rows_at(["claude", "@work"], LATER)
row = rows[0]
known = row.get("last_known") or {}
check("usage last known: an expired row carries its last reading, with when it was read and its age",
      known.get("read_at") == usage.iso_utc(NOW) and known.get("age_s") == 3 * 3600 and known.get("plan") == "max"
      and [w["id"] for w in known.get("windows", [])] == ["5h", "7d"], str(row))
check("usage last known: the row is still a problem row (status, empty windows, error, exit 1)",
      row["status"] == "expired" and row["windows"] == [] and row["error"] and code == 1, "%s %s" % (code, row))
wins = known.get("windows") or [{}, {}]
check("usage last known: a window whose reset time has passed is reset, with no number",
      wins[0].get("reset") is True and wins[0].get("used_pct") is None and "used" not in wins[0], str(wins[0]))
check("usage last known: a window still running keeps what was read",
      wins[1].get("reset") is False and wins[1].get("used_pct") == 13.5
      and wins[1].get("resets_at") == usage.iso_utc(NOW + 90000), str(wins[1]))
check("usage last known: producing it makes no request", len(server.requests) == before, str(len(server.requests) - before))
check("usage last known: ... and writes nothing, the usage cache included",
      [s for s in tree_state(TMP) if s[0] != os.path.join(TMP, "last-known.json")]
      == [s for s in files_before if s[0] != os.path.join(TMP, "last-known.json")])
check("usage last known: the stored reading is untouched and never holds the block",
      open(WORK_CACHE).read() == cache_before and "last_known" not in cache_before)
check("usage last known: the output validates against docs/schema/usage-v1.json", schema_valid(out) == "valid",
      schema_valid(out)[:300])
check("usage last known: no token or key value in the block", PLANTED_LOGIN not in out and PLANTED_PROVIDER not in out)

os.rename(WORK_CACHE, WORK_CACHE + ".aside")
_c, bare, _o = rows_at(["claude", "@work"], LATER)
os.rename(WORK_CACHE + ".aside", WORK_CACHE)
check("usage last known: without a stored reading the row has no such key",
      "last_known" not in bare[0] and bare[0]["status"] == "expired", str(bare[0]))
check("usage last known: the rest of the row is what it is without a stored reading",
      {k: v for k, v in row.items() if k != "last_known"} == bare[0], "%s != %s" % (row, bare[0]))

WEEK = usage.state.LAST_KNOWN_MAX_AGE
login(WORK_LOGIN, exp=NOW + 1)
_c, edge, _o = rows_at(["claude", "@work"], NOW + WEEK)
_c, past, _o = rows_at(["claude", "@work"], NOW + WEEK + 1)
check("usage last known: a reading exactly seven days old is still shown, one second older is not",
      edge[0]["status"] == "expired" and "last_known" in edge[0] and "last_known" not in past[0],
      "%s / %s" % (edge[0], past[0]))
check("usage last known: after seven days every window of it is over", all(w["reset"] for w in edge[0]["last_known"]["windows"]))

login(WORK_LOGIN, exp=LATER - 10)
text = run(["claude", "@work"], ENV, now=LATER)[1]
lines = text.splitlines()
status_line = next((line for line in lines if "@work" in line), "")
check("usage last known: the table keeps the status and its hint on the account's line",
      "expired" in status_line and "open ak claude @work once to renew" in status_line, text)
check("usage last known: ... and lists the last windows under it, dated",
      any("7-day" in line and "14%" in line and "last read 3h 0m ago" in line for line in lines), text)
check("usage last known: a window that is over prints as reset, never as a percentage",
      any("5-hour" in line and "reset since" in line and "%" not in line for line in lines), text)
check("usage last known: a problem row without a stored reading prints as before",
      "last read" not in run(["claude", "@work"], ENV, now=NOW + WEEK + 1)[1])
narrow = run(["claude", "@work"], ENV, now=LATER, platform=usage.Platform("linux", True, "utf-8", {"TERM": "xterm"}, 60))[1]
check("usage last known: the dated lines also fit a narrow terminal",
      all(len(usage._visible(line)) <= 60 for line in narrow.splitlines()), narrow)

# the other statuses that keep a last reading
login(WORK_LOGIN)
server.set_routes({"/claude": {"status": 500, "body": "boom"}})
_c, errored, _o = rows_at(["claude", "@work"], LATER)
check("usage last known: an error row carries it", errored[0]["status"] == "error" and "last_known" in errored[0], str(errored[0]))
server.set_routes({"/claude": {"status": 401, "body": "no"}})
_c, rejected, _o = rows_at(["claude", "@work"], LATER)
check("usage last known: a rejected login (no_scope) carries it",
      rejected[0]["status"] == "no_scope" and "last_known" in rejected[0], str(rejected[0]))
os.remove(WORK_LOGIN)
_c, gone, _o = rows_at(["claude", "@work"], LATER)
check("usage last known: a profile whose login is gone (no_login) carries it",
      gone[0]["status"] == "no_login" and "last_known" in gone[0], str(gone[0]))
login(WORK_LOGIN)

# nobody decides on an old reading
login(WORK_LOGIN, exp=LATER - 10)


def quiet(fn):
    out, saved = io.StringIO(), sys.stderr
    sys.stderr = io.StringIO()
    try:
        try:
            code = fn(out)
        except AkError as exc:
            code = exc.code
    finally:
        sys.stderr = saved
    return code, out.getvalue()


code, out = quiet(lambda o: pick.main(MODEL, ["claude", "@work", "--json"], dict(ENV), now=LATER, stdout=o))
picked = json.loads(out) if out.strip() else {}
check("usage last known: ak pick refuses an expired account whatever its last reading said",
      code == pick.EXIT_NONE and picked.get("chosen") == [] and "last_known" not in out, "%s %s" % (code, out[:300]))
code, out = quiet(lambda o: capacity.main(MODEL, ["claude", "@work", "--json"], dict(ENV), now=LATER, stdout=o))
cap = json.loads(out) if out.strip() else {}
check("usage last known: ak capacity reports no room from it (verdict unknown, no headroom)",
      cap.get("status") == "expired" and cap.get("verdict") == "unknown" and cap.get("headroom_pct") is None
      and "last_known" not in out, out[:300])
check("usage last known: neither wrote the block into the usage cache", "last_known" not in open(WORK_CACHE).read())

# a stored reading without windows (a 429 replaced it) is nothing to show
login(WORK_LOGIN)
server.set_routes({"/claude": {"status": 429, "body": "slow down"}})
rows_at(["claude", "@work"], LATER)
login(WORK_LOGIN, exp=LATER - 10)
_c, limited, _o = rows_at(["claude", "@work"], LATER + 60)
check("usage last known: a stored reading with no windows adds nothing", "last_known" not in limited[0], str(limited[0]))

# the stored reading is a file on disk: a damaged one is never shown and never crashes the table
login(WORK_LOGIN)
server.set_routes({"/claude": {"json": WINDOWS_OK}, "/codex": {"json": WINDOWS_OK}, "/zai": {"json": ZAI_OK}})
rows_at(["claude", "@work"], NOW)
login(WORK_LOGIN, exp=LATER - 10)
good = json.loads(open(WORK_CACHE).read())
for what, damage in (("a reset time that is not a time", {"resets_at": "soon"}),
                     ("a percentage that is not a number", {"used_pct": "many"}),
                     ("a label that is not text", {"label": 7}),
                     ("a window length that is not a whole number", {"window_seconds": "long"}),
                     ("a missing key", None)):
    bad = copy.deepcopy(good)
    if damage is None:
        del bad["row"]["windows"][0]["label"]
    else:
        bad["row"]["windows"][0].update(damage)
    write(WORK_CACHE, json.dumps(bad))
    code, damaged, out = rows_at(["claude", "@work"], LATER)
    table = run(["claude", "@work"], ENV, now=LATER)
    check("usage last known: a stored reading with %s is not shown, and nothing crashes" % what,
          code == 1 and damaged[0]["status"] == "expired" and "last_known" not in damaged[0]
          and table[0] == 1 and "last read" not in table[1] and schema_valid(out) == "valid", "%s %s" % (code, damaged))
write(WORK_CACHE, json.dumps(dict(good, row=dict(good["row"], plan=7))))
_c, odd, out = rows_at(["claude", "@work"], LATER)
check("usage last known: a stored plan that is not text is dropped, the windows are kept",
      odd[0].get("last_known", {}).get("plan", 0) is None and schema_valid(out) == "valid", str(odd[0]))

login(WORK_LOGIN)
rows_at(["claude", "@work"], NOW)

server.stop()
if FAILS:
    sys.exit(1)
