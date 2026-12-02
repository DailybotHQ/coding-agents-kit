"""Bash-free checks for session records (lib/sessions.py): what a record
holds, where and how it is written, that a failed write never raises, and
the rule that ends a record (process id plus process start time).

    python3 tests/py/sessions_checks.py            (any OS; no bash, no network)

Prints one `ok <name>` / `FAIL <name>: <why>` line per check and exits 1 when
any check failed, so the `sessions` scope folds the lines in.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "lib"))

import kinds  # noqa: E402
import sessions  # noqa: E402

FAILS = []
PLANTED = "PLANTED-KEY-5c1e77aa01"
NOW = 1790000000.0


def check(name, cond, why=""):
    if cond:
        print("ok %s" % name)
    else:
        FAILS.append(name)
        print("FAIL %s: %s" % (name, why or "condition false"))


TMP = tempfile.mkdtemp(prefix="agentkit-sessions-")
STATE = os.path.join(TMP, "state")
MODEL = kinds.load()


def env_for(extra=None):
    env = {"HOME": TMP, "USERPROFILE": TMP, "AGENTKIT_STATE_DIR": STATE, "ZAI_CODING_API_KEY": PLANTED,
           "ANTHROPIC_API_KEY": PLANTED, "PATH": os.environ.get("PATH", "")}
    env.update(extra or {})
    return env


def files():
    base = sessions.directory(env_for())
    return sorted(os.listdir(base)) if os.path.isdir(base) else []


def doc_of(path):
    with open(path) as handle:
        return json.load(handle)


# ------------------------------------------------------------- the record

path = sessions.record(env_for(), MODEL.kind("claude"), "work", True, now=NOW)
doc = doc_of(path) if path else {}
KEYS = ["cli", "cwd", "herdr_pane", "herdr_server", "host", "kind", "mode", "pid", "posture", "proc_start", "profile",
        "provider", "schema", "started_at"]
check("sessions record: one file under the state directory's sessions/",
      path is not None and os.path.dirname(path) == os.path.join(STATE, "sessions") and len(files()) == 1, str(files()))
check("sessions record: it holds exactly the documented keys", sorted(doc) == KEYS, str(sorted(doc)))
check("sessions record: kind, CLI, profile, posture, launch time and directory",
      (doc.get("kind"), doc.get("cli"), doc.get("profile"), doc.get("posture"), doc.get("started_at"))
      == ("claude", "claude", "@work", "auto", int(NOW)) and doc.get("cwd") == os.path.realpath(os.getcwd()), str(doc))
check("sessions record: the process id is this process's, with its start time",
      doc.get("pid") == os.getpid() and doc.get("proc_start") == sessions.proc_start(os.getpid()), str(doc))
check("sessions record: a CLI's own login has no provider; outside Herdr no pane",
      doc.get("provider") is None and doc.get("herdr_pane") is None, str(doc))
if os.name == "posix":
    check("sessions record: the file is 0600 and its directory 0700",
          os.stat(path).st_mode & 0o777 == 0o600 and os.stat(os.path.dirname(path)).st_mode & 0o777 == 0o700)
check("sessions record: no temporary file is left beside it", not [n for n in os.listdir(os.path.dirname(path)) if n.startswith(".")])

glm = doc_of(sessions.record(env_for({"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p2"}), MODEL.kind("claude-glm"), None, False,
                             now=NOW + 1))
check("sessions record: a provider kind names its provider; the default profile is @default; the opt-out is ask",
      (glm["kind"], glm["cli"], glm["provider"], glm["profile"], glm["posture"])
      == ("claude-glm", "claude", "zai", "@default", "ask"), str(glm))
check("sessions record: inside Herdr the pane id is kept", glm["herdr_pane"] == "w1:p2", str(glm))
for label, extra in (("without HERDR_ENV=1", {"HERDR_PANE_ID": "w1:p2"}),
                     ("with a pane id that is not one", {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p2; rm -rf /"}),
                     ("with an over-long pane id", {"HERDR_ENV": "1", "HERDR_PANE_ID": "w" * 80})):
    got = doc_of(sessions.record(env_for(extra), MODEL.kind("codex"), "work", True, now=NOW + 2, pid=4242000 + len(label)))
    check("sessions record: %s no pane is recorded" % label, got["herdr_pane"] is None, str(got))
blob = "".join(open(os.path.join(STATE, "sessions", n)).read() for n in files())
check("sessions record: no key value reaches a record", PLANTED not in blob)
check("sessions record: every record is one this version reads back", all(doc for _p, doc in sessions.read_all(env_for())))

# concurrency: no shared file, so launches at the same moment keep every record
before = len(files())
threads = [threading.Thread(target=sessions.record, args=(env_for(), MODEL.kind("codex"), "w%d" % i, True),
                            kwargs={"now": NOW + 5, "pid": 5000000 + i}) for i in range(12)]
for t in threads:
    t.start()
for t in threads:
    t.join()
check("sessions record: twelve launches at the same moment leave twelve records", len(files()) - before == 12,
      str(len(files()) - before))

# best effort: a state directory that cannot be written never raises
blocked = os.path.join(TMP, "blocked")
with open(blocked, "w") as handle:
    handle.write("a file where the state directory should be")
try:
    result = sessions.record(env_for({"AGENTKIT_STATE_DIR": blocked}), MODEL.kind("claude"), "work", True, now=NOW)
    raised = None
except Exception as exc:  # noqa: BLE001 - the point of the check
    result, raised = "raised", exc
check("sessions record: an unwritable state directory is ignored (no record, no exception)", result is None, str(raised))


def boom(_pid):
    raise RuntimeError("no start time on this host")


try:
    result = sessions.record(env_for(), MODEL.kind("claude"), "work", True, now=NOW + 9, pid=6000001, start=boom)
except Exception as exc:  # noqa: BLE001
    result = exc
check("sessions record: a failure while reading the start time is ignored too", result is None, str(result))

# ---------------------------------------------------------------- liveness

me = doc_of(path)
check("sessions liveness: this process's own record is live and verified", sessions.liveness(me) == (True, True),
      str(sessions.liveness(me)))
check("sessions liveness: the start time of a process is stable",
      sessions.proc_start(os.getpid()) is not None and sessions.proc_start(os.getpid()) == sessions.proc_start(os.getpid()))
child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
theirs = dict(me, pid=child.pid, proc_start=sessions.proc_start(child.pid))
check("sessions liveness: a running child is live and verified", sessions.liveness(theirs) == (True, True),
      str(sessions.liveness(theirs)))
reused = dict(theirs, proc_start=(theirs["proc_start"] or "x") + "-earlier")
check("sessions liveness: a live process id with another start time is a reused id: the record is ended",
      sessions.liveness(reused)[0] is False, str(sessions.liveness(reused)))
unknown = dict(theirs, proc_start=None)
check("sessions liveness: without a recorded start time the record lives on the id alone, unverified",
      sessions.liveness(unknown) == (True, False), str(sessions.liveness(unknown)))
check("sessions liveness: ... and the same when this host cannot read one now",
      sessions.liveness(theirs, start=lambda pid: None) == (True, False))
child.stdin.close()
child.wait()
check("sessions liveness: once the process is gone the record is ended", sessions.liveness(theirs)[0] is False,
      str(sessions.liveness(theirs)))

# ------------------------------------------------------------ reading back

base = os.path.join(STATE, "sessions")
with open(os.path.join(base, "0-damaged.json"), "w") as handle:
    handle.write("{ not json")
with open(os.path.join(base, "0-foreign.json"), "w") as handle:
    json.dump({"schema": "something-else", "pid": 1}, handle)
for name, change in (("0-bad-pid", {"pid": "12"}), ("0-bad-posture", {"posture": "yolo"}), ("0-bad-profile", {"profile": "work"}),
                     ("0-bad-pane", {"herdr_pane": "w1:p2 && x"}), ("0-zero-pid", {"pid": 0}), ("0-bool-pid", {"pid": True})):
    with open(os.path.join(base, name + ".json"), "w") as handle:
        json.dump(dict(me, **change), handle)
bad = [os.path.basename(p) for p, doc in sessions.read_all(env_for()) if doc is None]
check("sessions read: damaged, foreign and malformed files are marked, never returned as records",
      bad == ["0-bad-pane.json", "0-bad-pid.json", "0-bad-posture.json", "0-bad-profile.json", "0-bool-pid.json",
              "0-damaged.json", "0-foreign.json", "0-zero-pid.json"], str(bad))
check("sessions read: a missing directory is no record, not an error",
      sessions.read_all(env_for({"AGENTKIT_STATE_DIR": os.path.join(TMP, "nowhere")})) == [])


# ------------------------------------------------------------------ ak ps
# Only live sessions, oldest first, ended records removed, one per Herdr
# pane, joined to the usage cache alone.

import io  # noqa: E402

import capacity  # noqa: E402
import common  # noqa: E402
import state  # noqa: E402
import usage  # noqa: E402
from common import AkError  # noqa: E402

PS_STATE = os.path.join(TMP, "ps-state")
PS_ENV = env_for({"AGENTKIT_STATE_DIR": PS_STATE})
PS_DIR = os.path.join(PS_STATE, "sessions")
SCHEMA_FILE = os.path.join(ROOT, "docs", "schema", "sessions-v1.json")


def sleeper():
    return subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)


def plant(name, **fields):
    doc = {"schema": sessions.RECORD_SCHEMA, "host": sessions.host(), "pid": os.getpid(), "proc_start": sessions.proc_start(os.getpid()),
           "kind": "claude", "cli": "claude", "provider": None, "profile": "@work", "cwd": os.path.join(TMP, "repo"),
           "started_at": int(NOW), "posture": "auto", "herdr_pane": None}
    doc.update(fields)
    state.write_json(os.path.join(PS_DIR, name + ".json"), doc)
    return doc


def ps(args=("--json",), env=None, now=NOW + 600):
    out, saved = io.StringIO(), sys.stderr
    sys.stderr = io.StringIO()
    try:
        try:
            code = sessions.main(MODEL, list(args), env or PS_ENV, now=now, stdout=out)
        except AkError as exc:
            code = exc.code
    finally:
        sys.stderr = saved
    return code, out.getvalue()


def schema_valid(text):
    path = os.path.join(TMP, "ps.json")
    with open(path, "w") as handle:
        handle.write(text)
    proc = subprocess.run([sys.executable, os.path.join(HERE, "schema_check.py"), SCHEMA_FILE, path],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return proc.stdout.decode().strip()


def reading(cli, profile, used5, used7, status="ok"):
    wins = [] if status != "ok" else [
        {"id": "5h", "label": "5-hour", "used_pct": used5, "resets_at": usage.iso_utc(NOW + 9000), "window_seconds": 18000},
        {"id": "7d", "label": "7-day", "used_pct": used7, "resets_at": usage.iso_utc(NOW + 400000), "window_seconds": 604800}]
    return {"cli": cli, "profile": profile, "kinds": [cli], "plan": "max", "status": status, "windows": wins,
            "source": "fake", "reason": None, "error": None}


code, out = ps()
empty = json.loads(out)
check("ps: with no session it prints an empty list and exits 0",
      code == 0 and empty["sessions"] == [] and empty["schema"] == "sessions-v1" and empty["interface"] == 1
      and empty["generated_at"] == usage.iso_utc(NOW + 600), out)
check("ps: ... and that validates against docs/schema/sessions-v1.json", schema_valid(out) == "valid", schema_valid(out))
check("ps: the table says so in words", ps(())[1] == "no running session launched through ak\n", ps(())[1])

a, b, c = sleeper(), sleeper(), sleeper()
gone = sleeper()
gone.stdin.close()
gone.wait()
plant("1-old", pid=a.pid, proc_start=sessions.proc_start(a.pid), started_at=int(NOW) - 300, kind="codex", cli="codex",
      profile="@default", posture="ask")
plant("2-mine", started_at=int(NOW) - 100, herdr_pane="w1:p1")
plant("3-glm", pid=b.pid, proc_start=sessions.proc_start(b.pid), started_at=int(NOW) - 50, kind="claude-glm",
      provider="zai", profile="@default")
plant("4-dead", pid=gone.pid, proc_start="whatever", started_at=int(NOW) - 400)
plant("5-reused", pid=c.pid, proc_start="another-process-had-this-id", started_at=int(NOW) - 500)
plant("6-pane-older", pid=c.pid, proc_start=sessions.proc_start(c.pid), started_at=int(NOW) - 200, herdr_pane="w1:p1",
      kind="codex", cli="codex")
with open(os.path.join(PS_DIR, "7-damaged.json"), "w") as handle:
    handle.write("{ nope")
state.cache_put(PS_ENV, reading("claude", "@work", 30, 20), NOW + 480)
state.cache_put(PS_ENV, reading("zai", "@default", 95, 10), NOW + 590)

calls = []
real_get, real_fetch = usage.http_get, usage.fetch_all
usage.http_get = lambda *a, **k: calls.append("http") or (200, b"{}")
usage.fetch_all = lambda *a, **k: calls.append("fetch") or []
cache_before = sorted((n, open(os.path.join(PS_STATE, "usage-cache", n)).read())
                      for n in os.listdir(os.path.join(PS_STATE, "usage-cache")))
code, out = ps()
usage.http_get, usage.fetch_all = real_get, real_fetch
doc = json.loads(out)
rows = doc["sessions"]
check("ps: only live sessions are listed, oldest first",
      code == 0 and [(r["kind"], r["profile"]) for r in rows]
      == [("codex", "@default"), ("claude", "@work"), ("claude-glm", "@default")], out)
check("ps: the output validates against docs/schema/sessions-v1.json", schema_valid(out) == "valid", schema_valid(out))
check("ps: each session carries exactly the documented keys",
      all(sorted(r) == ["capacity", "cli", "cwd", "herdr_pane", "herdr_server", "kind", "leases", "mode", "pid", "pid_verified",
                        "posture", "profile", "provider", "started_at"] for r in rows), str(rows[:1]))
check("ps: pid, mode, posture, pane, provider and the UTC launch time",
      (rows[0]["pid"], rows[0]["mode"], rows[0]["posture"], rows[0]["herdr_pane"], rows[0]["provider"], rows[0]["started_at"])
      == (a.pid, "interactive", "ask", None, None, usage.iso_utc(NOW - 300))
      and rows[1]["herdr_pane"] == "w1:p1" and rows[2]["provider"] == "zai" and all(r["pid_verified"] for r in rows), str(rows))
left = sorted(os.listdir(PS_DIR))
check("ps: the record of a process that is gone is left out and its file removed", "4-dead.json" not in left, str(left))
check("ps: a record whose process id now belongs to another process is ended and removed too",
      "5-reused.json" not in left, str(left))
check("ps: of two live sessions naming one Herdr pane only the newer is listed; the older file stays (its process lives)",
      "6-pane-older.json" in left and [r["kind"] for r in rows if r["herdr_pane"] == "w1:p1"] == ["claude"], str(left))
check("ps: a file that is not a record is skipped without an error and left alone", "7-damaged.json" in left, str(left))

cap = rows[1]["capacity"]
want = capacity.assess(reading("claude", "@work", 30, 20), {"target": "claude", "model": None}, (), 25, 10, [], NOW + 600)
check("ps capacity: the verdict, headroom and reset are ak capacity's for the cached reading",
      cap is not None and (cap["verdict"], cap["headroom_pct"], cap["resets_at"])
      == (want["verdict"], want["headroom_pct"], want["resets_at"]) and cap["verdict"] == "ok", "%s vs %s" % (cap, want))
check("ps capacity: it carries the age of that reading", cap is not None and cap["age_s"] == 120, str(cap))
glm = rows[2]["capacity"]
check("ps capacity: a provider kind is joined to the provider's reading, not the CLI's",
      glm is not None and glm["verdict"] == "critical" and glm["age_s"] == 10, str(glm))
check("ps capacity: an account with no cached reading has none", rows[0]["capacity"] is None, str(rows[0]))
check("ps capacity: no vendor request and no live read is made", calls == [], str(calls))
check("ps capacity: the usage cache is not written",
      cache_before == sorted((n, open(os.path.join(PS_STATE, "usage-cache", n)).read())
                             for n in os.listdir(os.path.join(PS_STATE, "usage-cache"))))
_c, later = ps(now=NOW + 480 + state.MAX_MAX_AGE + 1)
check("ps capacity: a reading older than a day is not used",
      [r["capacity"] for r in json.loads(later)["sessions"] if r["kind"] == "claude"] == [None], later[:300])
with open(os.path.join(PS_STATE, "usage-cache", "claude@work.json"), "w") as handle:
    json.dump({"schema": state.CACHE_SCHEMA, "cached_at": int(NOW + 480),
               "row": dict(reading("claude", "@work", 30, 20), windows=[{"id": "5h", "used_pct": "lots"}])}, handle)
code, odd = ps()
check("ps capacity: a cache file of an unexpected shape is no reading, never a crash",
      code == 0 and [r["capacity"] for r in json.loads(odd)["sessions"] if r["kind"] == "claude"] == [None], odd[:300])
state.cache_put(PS_ENV, reading("claude", "@work", 30, 20), NOW + 480)
bad_env = dict(PS_ENV, AGENTKIT_CAPACITY_LOW="not-a-number")
code, tolerant = ps(env=bad_env)
check("ps capacity: a bad threshold setting does not hide the sessions", code == 0 and len(json.loads(tolerant)["sessions"]) == 3)
check("ps: no key value reaches the output", PLANTED not in out and PLANTED not in ps(())[1])

import lease as lease_mod  # noqa: E402

lease_mod.take(PS_ENV, ("claude", "@work", False), "local:w9:p1", 3600, "handoff", NOW + 590, kind="claude")
lease_mod.take(PS_ENV, ("zai", "@default", False), "fanout:run-x", 3600, None, NOW + 590, kind="claude-glm")
lease_mod.take(PS_ENV, ("claude", "@default", False), "someone:else", 3600, "brain", NOW + 590, kind="claude")
_c, leased = ps()
by_kind = dict((r["kind"], r["leases"]) for r in json.loads(leased)["sessions"])
check("ps leases: a session lists the leases on its account, owner and purpose",
      by_kind.get("claude") == [{"owner": "local:w9:p1", "purpose": "handoff"}], str(by_kind))
check("ps leases: a provider kind's session lists the provider account's leases",
      by_kind.get("claude-glm") == [{"owner": "fanout:run-x", "purpose": None}], str(by_kind))
check("ps leases: a lease on another profile of the same CLI is not this session's",
      by_kind.get("codex") == [] and all(l["owner"] != "someone:else" for ls in by_kind.values() for l in ls), str(by_kind))
check("ps leases: the output still validates", schema_valid(leased) == "valid", schema_valid(leased))
with open(os.path.join(PS_STATE, "leases", "leases.json"), "w") as handle:
    handle.write("{ damaged")
code, broken = ps()
check("ps leases: an unreadable lease store hides the leases, never the sessions",
      code == 0 and len(json.loads(broken)["sessions"]) == 3 and all(r["leases"] == [] for r in json.loads(broken)["sessions"]),
      broken[:200])
os.remove(os.path.join(PS_STATE, "leases", "leases.json"))

unverified = json.loads(json.dumps(sessions.document(MODEL, PS_ENV, NOW + 600, start=lambda pid: None)))
check("ps: where the start time cannot be read the session is listed as unverified",
      len(unverified["sessions"]) == 3 and not any(r["pid_verified"] for r in unverified["sessions"]), str(unverified))

code, table = ps(())
lines = table.splitlines()
check("ps table: a header and one line per session",
      code == 0 and lines[0].split()[:5] == ["PID", "KIND", "PROFILE", "POSTURE", "PANE"] and len(lines) == 4, table)
check("ps table: the account, posture, pane and dated capacity of a session",
      any(str(os.getpid()) in line and "claude" in line and "@work" in line and "auto" in line and "w1:p1" in line
          and "ok" in line and "(read 2m ago)" in line for line in lines), table)
check("ps table: a session without a cached reading shows a dash, never a guess",
      any(str(a.pid) in line and " ask " in line and "  -  " in line for line in lines), table)
check("ps: an unknown argument is a usage error (exit 2)", ps(("--bogus",))[0] == common.EXIT_USAGE)
check("ps: --help prints the grammar and exits 0", ps(("--help",))[0] == 0 and "ak ps [--all] [--json]" in ps(("--help",))[1])

for proc in (a, b, c):
    proc.stdin.close()
    proc.wait()
code, out = ps()
after = json.loads(out)["sessions"]
check("ps: when the processes end, their sessions are gone and so are their files",
      [r["pid"] for r in after] == [os.getpid()] and sorted(os.listdir(PS_DIR)) == ["2-mine.json", "7-damaged.json"],
      "%s %s" % (after, sorted(os.listdir(PS_DIR))))

# another host's records (a state directory shared with a container): not ours to list, end or remove
plant("8-elsewhere-live", host="another-host", started_at=int(NOW) - 900)
plant("9-elsewhere-dead", host="another-host", pid=gone.pid, proc_start="x", started_at=int(NOW) - 900)
code, out = ps()
check("ps: a record written on another host is not listed, whatever its process id here",
      [r["pid"] for r in json.loads(out)["sessions"]] == [os.getpid()] and len(json.loads(out)["sessions"]) == 1, out[:300])
check("ps: ... and is never removed, even when that id is dead here",
      {"8-elsewhere-live.json", "9-elsewhere-dead.json"} <= set(os.listdir(PS_DIR)), str(sorted(os.listdir(PS_DIR))))
check("sessions record: the record names the host that wrote it", doc_of(path)["host"] == sessions.host() and sessions.host())

# the sweep: ended records do not pile up when nobody runs ak ps
SW_STATE = os.path.join(TMP, "sweep-state")
SW_ENV = env_for({"AGENTKIT_STATE_DIR": SW_STATE})
dead = gone.pid
for i in range(sessions.SWEEP_AT):
    sessions.record(SW_ENV, MODEL.kind("codex"), "w", True, now=NOW + i, pid=dead)
count_before = len(os.listdir(os.path.join(SW_STATE, "sessions")))
sessions.record(SW_ENV, MODEL.kind("claude"), "work", True, now=NOW + 1000)
names = os.listdir(os.path.join(SW_STATE, "sessions"))
check("sessions sweep: up to %d records nothing is removed at launch" % sessions.SWEEP_AT, count_before == sessions.SWEEP_AT,
      str(count_before))
check("sessions sweep: past that, a launch clears the records of processes that are gone and keeps the live one",
      len(names) == 1 and names[0].startswith("%d-" % os.getpid()), str(names))
for i in range(sessions.SWEEP_AT + 1):
    state.write_json(os.path.join(SW_STATE, "sessions", "%d-far.json" % i),
                     dict(doc_of(path), host="another-host", pid=dead, started_at=int(NOW) + i))
sessions.record(SW_ENV, MODEL.kind("claude"), "work", True, now=NOW + 2000)
check("sessions sweep: it never removes another host's records",
      len([n for n in os.listdir(os.path.join(SW_STATE, "sessions")) if n.endswith("-far.json")]) == sessions.SWEEP_AT + 1)


# ------------------------------------------------- thresholds, server, headless runs

TH_STATE = os.path.join(TMP, "th-state")
TH_ENV = env_for({"AGENTKIT_STATE_DIR": TH_STATE})
check("ps thresholds: the defaults are stated (25, 10)", sessions.document(MODEL, TH_ENV, NOW)["thresholds"] == {"low": 25, "critical": 10})
check("ps thresholds: AGENTKIT_CAPACITY_LOW / _CRITICAL are what is stated",
      sessions.document(MODEL, dict(TH_ENV, AGENTKIT_CAPACITY_LOW="40", AGENTKIT_CAPACITY_CRITICAL="15"), NOW)["thresholds"]
      == {"low": 40, "critical": 15})
check("ps thresholds: invalid settings are null, never a guess",
      sessions.document(MODEL, dict(TH_ENV, AGENTKIT_CAPACITY_LOW="lots"), NOW)["thresholds"] is None)

sock = os.path.join(TMP, "herdr.sock")
in_herdr = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p1", "HERDR_SOCKET_PATH": sock}
server = sessions.server_of(in_herdr)
check("ps server: inside Herdr the server id is opaque, stable, and never the socket path",
      bool(server) and server.startswith("herdr-") and server == sessions.server_of(dict(in_herdr)) and sock not in server
      and "herdr.sock" not in server, str(server))
check("ps server: another socket is another server; outside Herdr there is none",
      sessions.server_of(dict(in_herdr, HERDR_SOCKET_PATH=sock + "2")) != server and sessions.server_of({"HERDR_SOCKET_PATH": sock}) is None)
a1, a2 = sleeper(), sleeper()
plant_dir = os.path.join(TH_STATE, "sessions")
os.makedirs(plant_dir, exist_ok=True)
for name, proc, srv, at in (("1-one", a1, "herdr-aaaaaaaaaaaa", 100), ("2-two", a2, "herdr-bbbbbbbbbbbb", 200)):
    state.write_json(os.path.join(plant_dir, name + ".json"),
                     {"schema": sessions.RECORD_SCHEMA, "host": sessions.host(), "pid": proc.pid, "proc_start": sessions.proc_start(proc.pid),
                      "kind": "claude", "cli": "claude", "provider": None, "profile": "@work", "cwd": TMP, "started_at": int(NOW) - at,
                      "posture": "auto", "herdr_pane": "w1:p1", "herdr_server": srv, "mode": "interactive"})
listed = sessions.document(MODEL, TH_ENV, NOW)["sessions"]
check("ps server: the same pane id under two Herdr servers is two sessions, not one",
      sorted(r["herdr_server"] for r in listed) == ["herdr-aaaaaaaaaaaa", "herdr-bbbbbbbbbbbb"], str(listed))
blob = open(os.path.join(plant_dir, "1-one.json")).read()
rec = doc_of(sessions.record(dict(TH_ENV, **in_herdr), MODEL.kind("claude"), "work", True, now=NOW))
check("ps server: a launch records the server id, never the socket path",
      rec["herdr_server"] == server and sock not in json.dumps(rec), str(rec))

run_path = sessions.record_run(TH_ENV, MODEL.kind("codex"), "work", False, TMP, run_id="20260101-000000-abcd",
                               owner="fanout:20260101-000000-abcd", now=NOW + 5)
runs = sessions.document(MODEL, TH_ENV, NOW + 10, runs=True)["sessions"]
mine = [r for r in runs if r["mode"] == "run"]
check("ps --all: a headless run is listed with mode run, its fan-out run id and owner",
      [(r["pid"], r["kind"], r["profile"], r["posture"], r["run_id"], r["owner"]) for r in mine]
      == [(os.getpid(), "codex", "@work", "ask", "20260101-000000-abcd", "fanout:20260101-000000-abcd")], str(mine))
check("ps: without --all a headless run is not listed",
      not [r for r in sessions.document(MODEL, TH_ENV, NOW + 10)["sessions"] if r["mode"] == "run"])
check("ps --all: an interactive session carries no run_id or owner key",
      all("run_id" not in r and "owner" not in r for r in runs if r["mode"] == "interactive"))
again = sessions.record_run(TH_ENV, MODEL.kind("claude"), "b", False, TMP, now=NOW + 20)
mine = [r for r in sessions.document(MODEL, TH_ENV, NOW + 30, runs=True)["sessions"] if r["mode"] == "run"]
check("ps --all: a run that moves to another account rewrites its one record",
      again == run_path and [(r["kind"], r["profile"], r["run_id"], r["owner"]) for r in mine] == [("claude", "@b", None, None)], str(mine))
sessions.forget(run_path)
check("ps --all: forget() removes it", not os.path.exists(run_path))
bad = sessions.record_run(TH_ENV, MODEL.kind("codex"), "w", False, TMP, run_id="../../x", owner="bad owner!", now=NOW)
check("ps --all: a run id or owner of the wrong form is recorded as null", doc_of(bad)["run_id"] is None and doc_of(bad)["owner"] is None)
sessions.forget(bad)
out = json.dumps(sessions.document(MODEL, TH_ENV, NOW + 30, runs=True))
check("ps --all: the document validates against the schema", schema_valid(out) == "valid", schema_valid(out))
check("ps --all: --all parses, an unknown argument still does not",
      ps(("--all", "--json"), env=TH_ENV)[0] == 0 and ps(("--everything",), env=TH_ENV)[0] == 2)
for proc in (a1, a2):
    proc.stdin.close()
    proc.wait()

if FAILS:
    sys.exit(1)
