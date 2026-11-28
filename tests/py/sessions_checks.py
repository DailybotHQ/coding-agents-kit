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
KEYS = ["cli", "cwd", "herdr_pane", "kind", "pid", "posture", "proc_start", "profile", "provider", "schema", "started_at"]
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

if FAILS:
    sys.exit(1)
