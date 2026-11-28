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

A record ends when its process does. The process id is ak's own: on POSIX ak
replaces itself with the CLI (same id, same start time), on Windows ak stays
the parent for as long as the CLI runs. A record is live only while that id
is alive *with the recorded start time*, so an id the system gave to another
process ends the record instead of reviving it. Where the start time cannot
be read the record lives on the id alone and says so (`verified` False).
"""

import os
import re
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
        doc = {"schema": RECORD_SCHEMA, "pid": pid, "proc_start": start(pid), "kind": kind.name,
               "cli": kind.cli_name, "provider": kind.provider_name or None, "profile": profiles.label(profile_name),
               "cwd": os.path.realpath(os.getcwd()), "started_at": int(now), "posture": "auto" if auto else "ask",
               "herdr_pane": pane_of(env)}
        path = os.path.join(directory(env), "%d-%d.json" % (pid, int(now * 1000)))
        state.write_json(path, doc)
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
