"""Session records: which agent sessions `ak` launched are still running.

Every interactive `ak <kind> [@profile]` leaves one small record just before
it becomes the CLI: the process id and that process's start time, the kind,
CLI, provider and profile, the working directory, the launch time, the
posture and, inside Herdr, the pane id. A reader can then join a running
agent to its account.

One file per session in the kit's state directory (`sessions/`, 0600 files
in a 0700 directory, written atomically, lib/state.py): there is no shared
file and no read-modify-write, so launches at the same moment cannot lose
each other's records. A record never holds a key, a token, a session id, an
account identity or anything the CLI wrote.

Recording is best effort: whatever goes wrong, the launch goes on unchanged.

A record belongs to the host that wrote it (`host`): a process id says
nothing on another machine or in another container, so a reader lists,
ends and removes only the records of its own host.

A record ends when its process does. The process id is ak's own: on POSIX ak
replaces itself with the CLI (same id, same start time), on Windows ak stays
the parent for as long as the CLI runs. A record is live only while that id
is alive *with the recorded start time*, so an id the system gave to another
process ends the record instead of reviving it. Where the start time cannot
be read the record lives on the id alone and says so (`verified` False).
"""

import os
import re
import socket
import subprocess
import time

import profiles
import state

RECORD_SCHEMA = "session-record-v1"
DIRECTORY = "sessions"
PANE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,63}$")
POSTURES = ("ask", "auto")
PS_TIMEOUT = 2.0


def directory(env):
    return os.path.join(state.root(env), DIRECTORY)


def host():
    """This machine's name, as far as process ids are concerned: a process
    id means something only on the host (or in the container) that gave it.
    A state directory shared between a host and its containers holds records
    of both, and each side must judge only its own."""
    try:
        return socket.gethostname()[:255] or "unknown"
    except OSError:
        return "unknown"


# ----------------------------------------------------- process start time

def _start_linux(pid):
    try:
        with open("/proc/%d/stat" % pid) as handle:
            text = handle.read()
    except OSError:
        return None
    # The command name (field 2) is in parentheses and may hold anything;
    # the fields after its closing parenthesis start at field 3.
    fields = text[text.rfind(")") + 1:].split()
    return "ticks:%s" % fields[19] if len(fields) > 19 and fields[19].isdigit() else None


def _start_windows(pid):
    try:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            return "filetime:%d" % ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    except Exception:       # no ctypes, no such API: the record lives on the id alone
        return None


def _start_ps(pid):
    exe = "/bin/ps" if os.path.exists("/bin/ps") else "ps"
    try:
        proc = subprocess.run([exe, "-o", "lstart=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=PS_TIMEOUT,
                              env={"PATH": "/bin:/usr/bin", "LC_ALL": "C", "TZ": "UTC"})
    except (OSError, subprocess.SubprocessError):
        return None
    text = " ".join(proc.stdout.decode("ascii", "replace").split())
    return "lstart:%s" % text if proc.returncode == 0 and text else None


def proc_start(pid):
    """An opaque token for when process `pid` started, or None when this host
    cannot say. Equal tokens mean the same process; it is never parsed."""
    if os.name == "nt":
        return _start_windows(pid)
    if os.path.isdir("/proc/%d" % os.getpid()):
        return _start_linux(pid)
    return _start_ps(pid)


# ------------------------------------------------------------------ write

def pane_of(env):
    """The Herdr pane this launch runs in, or None."""
    pane = env.get("HERDR_PANE_ID") or ""
    return pane if env.get("HERDR_ENV") == "1" and PANE.match(pane) else None


def record(env, kind, profile_name, auto, now=None, pid=None, start=proc_start):
    """Leave this launch's record. Returns its path, or None when it could
    not be written. Never raises: a launch does not depend on it."""
    try:
        pid = os.getpid() if pid is None else pid
        now = time.time() if now is None else now
        doc = {"schema": RECORD_SCHEMA, "host": host(), "pid": pid, "proc_start": start(pid), "kind": kind.name,
               "cli": kind.cli_name, "provider": kind.provider_name or None, "profile": profiles.label(profile_name),
               "cwd": os.path.realpath(os.getcwd()), "started_at": int(now), "posture": "auto" if auto else "ask",
               "herdr_pane": pane_of(env)}
        path = os.path.join(directory(env), "%d-%d.json" % (pid, int(now * 1000)))
        state.write_json(path, doc)
        sweep(env)
        return path
    except Exception:       # best effort by contract: nothing here may stop or change a launch
        return None


# ------------------------------------------------------------------- read

def _text(value, limit=4096):
    return isinstance(value, str) and 0 < len(value) <= limit


def valid(doc):
    """True when `doc` is a session record this version wrote."""
    if not isinstance(doc, dict) or doc.get("schema") != RECORD_SCHEMA:
        return False
    for key in ("pid", "started_at"):
        if not isinstance(doc.get(key), int) or isinstance(doc.get(key), bool) or doc[key] < 0:
            return False
    if doc["pid"] == 0 or not all(_text(doc.get(key), 128) for key in ("kind", "cli", "profile")):
        return False
    if not _text(doc.get("host"), 255):
        return False
    if not doc["profile"].startswith("@") or not _text(doc.get("cwd")) or doc.get("posture") not in POSTURES:
        return False
    if doc.get("proc_start") is not None and not _text(doc["proc_start"], 128):
        return False
    if doc.get("provider") is not None and not _text(doc["provider"], 128):
        return False
    return doc.get("herdr_pane") is None or (isinstance(doc["herdr_pane"], str) and bool(PANE.match(doc["herdr_pane"])))


def read_all(env):
    """[(path, record-or-None)] for every record file, in name order. None
    marks a file that is not a record (damaged, foreign, half-written)."""
    base = directory(env)
    try:
        names = sorted(n for n in os.listdir(base) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        return []
    out = []
    for name in names:
        path = os.path.join(base, name)
        doc = state.read_json(path)
        out.append((path, doc if valid(doc) else None))
    return out


def _alive(pid):
    import restore
    return restore.alive(pid)


def liveness(doc, alive=_alive, start=proc_start):
    """(live, verified) for a record. `verified` is True when the process's
    start time was compared with the recorded one."""
    if not alive(doc["pid"]):
        return False, False
    if doc.get("proc_start") is None:
        return True, False
    current = start(doc["pid"])
    if current is None:
        return True, False
    return current == doc["proc_start"], True


# ------------------------------------------------------------------ sweep

SWEEP_AT = 64       # records on disk before a launch clears the ended ones


def sweep(env, alive=_alive):
    """Remove the records of processes that are gone, when many have piled
    up (nobody ran `ak ps`). Liveness by id only: cheap, and it never
    removes a record that could still be live. Best effort."""
    try:
        entries = read_all(env)
        if len(entries) <= SWEEP_AT:
            return 0
        removed, here = 0, host()
        for path, doc in entries:
            if doc is not None and doc["host"] == here and not alive(doc["pid"]):
                removed += _remove(path)
        return removed
    except Exception:       # best effort, like the record itself
        return 0


def _remove(path):
    try:
        os.unlink(path)
        return 1
    except OSError:
        return 0


# ------------------------------------------------------------------ ak ps

SCHEMA = "sessions-v1"
CAPACITY_MAX_AGE = state.MAX_MAX_AGE     # the oldest cached reading any command accepts (one day)

USAGE = """usage: ak ps [--json]
The agent sessions ak launched that are still running, oldest first: kind,
profile, posture (ask or auto), the Herdr pane and the account's capacity.
Read-only: capacity comes from the kit's usage cache alone (its age is
shown), no vendor is queried and no login is touched. A session started
without ak has no row; headless `ak run` processes are not listed.
  --json   exactly one JSON object, schema sessions-v1
Exit: 0 (also with no session) · 2 usage
"""


def live_sessions(env, alive=_alive, start=proc_start):
    """[(record, verified)] of the sessions still running, oldest first; the
    files of ended records are removed. Of several live records naming one
    Herdr pane only the newest is kept (the others stay on disk: their
    processes are alive)."""
    kept = []
    here = host()
    for path, doc in read_all(env):
        if doc is None:             # not a record: left alone, never an error
            continue
        if doc["host"] != here:     # another host's or container's process ids: not ours to judge or remove
            continue
        live, verified = liveness(doc, alive, start)
        if not live:
            _remove(path)
            continue
        kept.append((doc, verified))
    newest = {}
    for doc, _v in kept:
        pane = doc["herdr_pane"]
        if pane is not None and (pane not in newest or _order(doc) > _order(newest[pane])):
            newest[pane] = doc
    kept = [(doc, v) for doc, v in kept if doc["herdr_pane"] is None or newest[doc["herdr_pane"]] is doc]
    return sorted(kept, key=lambda item: _order(item[0]))


def _order(doc):
    return (doc["started_at"], doc["pid"])


def capacity_of(model, env, doc, now):
    """The account's capacity from the usage cache alone: {verdict,
    headroom_pct, resets_at, age_s}, or None when no reading is cached. The
    verdict rule is ak capacity's; nothing is fetched."""
    import capacity
    import pick
    row, age = state.cache_get(env, state.account_cli(doc["cli"], doc["provider"]), doc["profile"], now, CAPACITY_MAX_AGE)
    if row is None:
        return None
    try:
        low, critical = pick.thresholds(env)
        caps = pick.parse_caps(env, model)
    except Exception:       # a bad threshold or cap setting is ak capacity's to report, not a reason to hide sessions
        low, critical, caps = pick.DEFAULT_LOW, pick.DEFAULT_CRITICAL, ()
    try:
        read = capacity.assess(row, {"target": doc["kind"], "model": None}, caps, low, critical, [], now)
    except Exception:       # a cache file of an unexpected shape: no reading, never a crash
        return None
    return {"verdict": read["verdict"], "headroom_pct": read["headroom_pct"], "resets_at": read["resets_at"], "age_s": age}


def leases_of(doc, records):
    """The active leases on a session's account: [{owner, purpose}]."""
    account = state.account_cli(doc["cli"], doc["provider"])
    return [{"owner": r["owner"], "purpose": r.get("purpose")} for r in records
            if r["cli"] == account and r["profile"] == doc["profile"]]


def document(model, env, now, alive=_alive, start=proc_start):
    import common
    import lease
    import usage
    try:
        records = lease.active(env, now)
    except Exception:       # an unreadable lease store hides the leases, never the sessions
        records = []
    rows = []
    for doc, verified in live_sessions(env, alive, start):
        rows.append({"pid": doc["pid"], "pid_verified": verified, "mode": "interactive", "kind": doc["kind"],
                     "cli": doc["cli"], "provider": doc["provider"], "profile": doc["profile"], "cwd": doc["cwd"],
                     "started_at": usage.iso_utc(doc["started_at"]), "posture": doc["posture"],
                     "herdr_pane": doc["herdr_pane"], "capacity": capacity_of(model, env, doc, now),
                     "leases": leases_of(doc, records)})
    return {"schema": SCHEMA, "interface": common.INTERFACE, "generated_at": usage.iso_utc(now), "sessions": rows}


def _span(seconds):
    seconds = max(int(seconds), 0)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    if days:
        return "%dd %dh" % (days, hours)
    if hours:
        return "%dh %dm" % (hours, rem // 60)
    return "%dm" % (rem // 60)


def render_table(doc, now, home=None):
    import usage
    if not doc["sessions"]:
        return "no running session launched through ak\n"
    lines = [("PID", "KIND", "PROFILE", "POSTURE", "PANE", "CAPACITY", "UP", "DIRECTORY")]
    for row in doc["sessions"]:
        cap = row["capacity"]
        if cap is None:
            room = "-"
        else:
            free = "" if cap["headroom_pct"] is None else " %d%% free" % round(cap["headroom_pct"])
            room = "%s%s (read %s ago)" % (cap["verdict"], free, _span(cap["age_s"]))
        cwd = row["cwd"]
        if home and (cwd == home or cwd.startswith(home.rstrip(os.sep) + os.sep)):
            cwd = "~" + cwd[len(home.rstrip(os.sep)):]
        lines.append((str(row["pid"]) + ("" if row["pid_verified"] else "?"), row["kind"], row["profile"], row["posture"],
                      row["herdr_pane"] or "-", room, _span(now - usage.epoch_of(row["started_at"])), cwd))
    widths = [max(len(line[i]) for line in lines) for i in range(len(lines[0]) - 1)]
    out = ["  ".join([cell.ljust(width) for cell, width in zip(line, widths)] + [line[-1]]).rstrip() for line in lines]
    return "\n".join(out) + "\n"


def main(model, args, env, now=None, stdout=None):
    import json
    import sys
    import usage
    from common import AkError, EXIT_USAGE
    stdout = stdout or sys.stdout
    as_json = False
    for arg in args:
        if arg in ("-h", "--help"):
            usage.emit(stdout, USAGE)
            return 0
        if arg == "--json":
            as_json = True
        else:
            raise AkError("unknown argument '%s'. %s" % (arg, USAGE.splitlines()[0]), EXIT_USAGE)
    now = time.time() if now is None else now
    doc = document(model, env, now)
    if as_json:
        usage.emit(stdout, json.dumps(doc, indent=2, sort_keys=True) + "\n")
    else:
        usage.emit(stdout, render_table(doc, now, env.get("HOME") or env.get("USERPROFILE")))
    return 0
