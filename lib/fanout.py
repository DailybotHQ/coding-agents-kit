"""`ak fanout`: N tasks, N lanes, one result.

    ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF]
                  [--max-parallel N] [--failover N] [--timeout SECONDS] [--owner ADDR]
                  [--worktrees DIR] [--ask] [--trust-cwd] [--json]
    ak fanout ls
    ak fanout clean <run-id> [--discard]

`run` takes a list of tasks, gives each one its own git worktree on its own
new branch, runs them in parallel — each lane is one `ak run <kind> --pick`
child process, so the account of a lane is ak pick's choice and its lease is
ak run's — and prints one result (`--json`: schema fanout-v1).

What it never does: merge, push, rebase, or delete a branch that holds
commits. A lane's result is the agent's claim; running the repository's
gate in each worktree and merging what passes is the caller's.

The run record (`<state>/fanout/<run-id>/run.json`, 0600) lists the
repository, the base commit and each lane's worktree and branch. It is the
only proof that a path was created by a run.

A lane survives a spent account: when its attempt stops on `ak run`'s
workspace rule (the account ran dry after the agent had written files), the
lane's own worktree is removed and created again from the base and the task
runs once more on another account. That removal, and `ak fanout clean`, are
the only places the kit removes a worktree, and both act only on a path that
is in the run's record, has the place and name this run gives its lanes, is a
linked worktree of the recorded repository, and is its own git top level.
A branch that holds commits is never reset, and never deleted without --discard.

Standard library only. `git` is the one external tool; without it, or
outside a repository, nothing starts (exit 3).
"""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

import common
import profiles
import state
from common import (AkError, EXIT_AGENT_FAILED, EXIT_CANCELLED, EXIT_INTERNAL, EXIT_NOT_READY, EXIT_OK,
                    EXIT_USAGE)

SCHEMA = "fanout-v1"
RECORD_SCHEMA = "fanout-run-v1"
DIRECTORY = "fanout"
TASK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
RUN_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{4}$")
MAX_TASKS = 16
MAX_TASKS_BYTES = 1 << 20
MAX_FAILOVER = 3
DEFAULT_FAILOVER = 1
GIT_TIMEOUT = 120
# git's own switch for removing a worktree that holds uncommitted files, in
# its short form: the long one is spelled like a vendor CLI's autonomy flag,
# and no such word may appear in the kit's code (tests/scopes/permissions.sh).
GIT_DISCARD = "-f"
LEASE_WAIT = 10.0       # seconds a lane's start waits for its lease to show before the next lane starts
TASK_KEYS = ("id", "prompt", "kind", "timeout", "exclude", "class")
PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
LABEL_MAX = 80
MAX_TASK_TIMEOUT = 86400


def valid_prefix(text):
    """A branch prefix git accepts as leading ref components: letters,
    digits, '.', '_', '-', separated by '/'; no '..', no '.lock' component."""
    return (isinstance(text, str) and 0 < len(text) <= 100 and bool(PREFIX.match(text)) and ".." not in text
            and not any(part.endswith(".lock") or part.endswith(".") for part in text.split("/")))


def branch_name(run_id, tid, prefix=None):
    """The branch of a lane: <prefix>/<id>, or ak/<run-id>/<id> by default."""
    return "%s/%s" % (prefix, tid) if prefix else "ak/%s/%s" % (run_id, tid)

USAGE = """usage: ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF]
                     [--max-parallel N] [--failover N] [--timeout SECONDS] [--owner ADDR]
                     [--worktrees DIR] [--only @a,@b] [--branch-prefix P] [--label TEXT]
                     [--ask] [--trust-cwd] [--json]
       ak fanout ls
       ak fanout clean <run-id> [--discard]
Runs each task of a list in its own git worktree, on its own new branch, on
an account ak pick chooses, in parallel; prints one result per lane.
  --tasks FILE|-    {"tasks": [{"id": "auth", "prompt": "...", "kind": "codex"}]}: 1 to 16
                    tasks, ids of lowercase letters, digits and '-', kind optional per task
  --kind KIND       the kind of every task that names none
  --fallback K,K    further kinds a lane may fall back to, in priority order
  --base REF        the commit every lane starts from (default HEAD)
  --max-parallel N  lanes running at once (default: all of them)
  --failover N      further attempts a lane may make on another account, 0-3 (default 1)
  --timeout S       per attempt, in seconds
  --owner ADDR      the lease owner of every lane (default fanout:<run-id>)
  --worktrees DIR   where the lanes' worktrees go (default: the kit's state directory)
  --only @a,@b      lanes use only these profiles (default: AGENTKIT_POOL when set)
  --branch-prefix P lanes on P/<id> instead of ak/<run-id>/<id> (refused if one exists)
  --label TEXT      a label echoed in the result and the record (e.g. the plan's id)
  --class C         every lane's model is the model policy's model for C (reasoning, execution)
A task may also carry "timeout" (seconds), "exclude" (["@profile", ...]) and "class".
  --ask             opt out of autonomy for every lane (also AGENTKIT_PERMISSIONS=ask)
  --json            exactly one JSON object, schema fanout-v1
It never merges, pushes or rebases: run your gate in each worktree, merge what passes.
Exit: 0 every lane succeeded · 1 a lane failed · 2 usage · 3 nothing could start · 5 cancelled
clean removes a finished run's worktrees, branches and record. It refuses a
worktree with uncommitted changes and a branch with commits that are not on
the base unless --discard, and names each one it kept.
Exit: 0 everything removed · 1 something was kept · 2 usage · 3 no such run
"""


def root(env):
    return os.path.join(state.root(env), DIRECTORY)


# -------------------------------------------------------------------- git

def _git_env(env):
    return {"PATH": env.get("PATH", ""), "HOME": env.get("HOME", ""), "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}


def git(env, cwd, *args):
    """(exit status, stdout text) of one git command run in `cwd`; (None,
    "") when git is missing or does not answer."""
    exe = common.which("git", env)
    if not exe:
        return None, ""
    try:
        proc = subprocess.run([exe, "-C", cwd] + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=_git_env(env), timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return proc.returncode, proc.stdout.decode("utf-8", "replace").strip()


def repository(env, cwd):
    """The top level of the git work tree holding `cwd`."""
    if not common.which("git", env):
        raise AkError("ak fanout needs git, and there is none on PATH", EXIT_NOT_READY)
    code, top = git(env, cwd, "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        raise AkError("ak fanout runs inside a git repository; %s is not in one" % cwd, EXIT_NOT_READY)
    return os.path.realpath(top)


def facts(env, worktree, base):
    """(head, commits ahead of base, dirty) of a lane's worktree; Nones when
    it cannot be read."""
    code, head = git(env, worktree, "rev-parse", "-q", "--verify", "HEAD")
    if code != 0:
        return None, None, None
    code, count = git(env, worktree, "rev-list", "--count", "%s..HEAD" % base)
    ahead = int(count) if code == 0 and count.isdigit() else None
    code, status = git(env, worktree, "status", "--porcelain=v1", "--untracked-files=all")
    return head, ahead, (bool(status) if code == 0 else None)


# ------------------------------------------------------------------ input

def parse_run(args):
    opts = {"tasks": None, "kind": None, "fallback": [], "base": "HEAD", "max_parallel": None, "branch_prefix": None,
            "label": None, "klass": None,
            "failover": DEFAULT_FAILOVER, "timeout": None, "owner": None, "worktrees": None, "ask": False, "only": None,
            "trust_cwd": False, "json": False}
    valued = {"--tasks": "tasks", "--kind": "kind", "--fallback": "fallback", "--base": "base",
              "--max-parallel": "max_parallel", "--failover": "failover", "--timeout": "timeout",
              "--owner": "owner", "--worktrees": "worktrees", "--only": "only", "--branch-prefix": "branch_prefix",
              "--label": "label", "--class": "klass"}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-h", "--help"):
            opts["help"] = True
        elif arg == "--json":
            opts["json"] = True
        elif arg == "--ask":
            opts["ask"] = True
        elif arg == "--trust-cwd":
            opts["trust_cwd"] = True
        elif arg in valued:
            i += 1
            if i >= len(args):
                raise AkError("%s needs a value. See: ak fanout --help" % arg, EXIT_USAGE)
            opts[valued[arg]] = _value(arg, args[i])
        else:
            raise AkError("unknown argument '%s'. See: ak fanout --help" % arg, EXIT_USAGE)
        i += 1
    if not opts.get("help") and opts["tasks"] is None:
        raise AkError("ak fanout run needs --tasks FILE (or - for stdin). See: ak fanout --help", EXIT_USAGE)
    return opts


def _value(flag, text):
    if flag == "--fallback":
        kinds = [k for k in text.split(",") if k]
        if not kinds:
            raise AkError("--fallback takes kinds separated by commas, e.g. --fallback codex,grok", EXIT_USAGE)
        return kinds
    if flag == "--max-parallel":
        if not text.isdigit() or not 1 <= int(text) <= MAX_TASKS:
            raise AkError("--max-parallel takes a number from 1 to %d, got '%s'" % (MAX_TASKS, text), EXIT_USAGE)
        return int(text)
    if flag == "--failover":
        if not text.isdigit() or int(text) > MAX_FAILOVER:
            raise AkError("--failover takes a number of further attempts from 0 to %d, got '%s'" % (MAX_FAILOVER, text),
                          EXIT_USAGE)
        return int(text)
    if flag == "--timeout":
        try:
            seconds = float(text)
        except ValueError:
            seconds = -1
        if not 0 < seconds < float("inf"):
            raise AkError("--timeout takes a number of seconds above 0, got '%s'" % text, EXIT_USAGE)
        return text
    if flag == "--owner":
        import lease
        try:
            return lease.check_owner(text)
        except AkError as exc:
            raise AkError(str(exc), EXIT_USAGE)
    if flag == "--class":
        import models
        return models.check_class(text)
    if flag == "--branch-prefix":
        prefix = text.rstrip("/")
        if not valid_prefix(prefix):
            raise AkError("--branch-prefix takes ref components such as dwp/PLAN_014 (letters, digits, '.', '_', '-', "
                          "separated by '/'), got '%s'" % text, EXIT_USAGE)
        return prefix
    if flag == "--label":
        if not text or len(text) > LABEL_MAX or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise AkError("--label takes 1-%d printable characters" % LABEL_MAX, EXIT_USAGE)
        return text
    if flag == "--only":
        import pick
        try:
            return pick.parse_pool(text, "--only")
        except AkError as exc:
            raise AkError(str(exc), EXIT_USAGE)
    if flag == "--base" and (not text or text.startswith("-")):
        raise AkError("--base takes a commit, branch or tag, got '%s'" % text, EXIT_USAGE)
    return text


def read_tasks(source, model, default_kind, fallback, stdin=None):
    """The validated task list: [{"id", "prompt", "kind"}]. Everything wrong
    with the input is a usage error raised here, before any side effect."""
    try:
        if source == "-":
            text = (stdin or sys.stdin).read(MAX_TASKS_BYTES + 1)
        else:
            with open(source, encoding="utf-8") as handle:
                text = handle.read(MAX_TASKS_BYTES + 1)
    except (OSError, UnicodeDecodeError) as exc:
        raise AkError("--tasks %s cannot be read: %s" % (source, getattr(exc, "strerror", None) or "not UTF-8 text"),
                      EXIT_USAGE)
    if len(text) > MAX_TASKS_BYTES:
        raise AkError("--tasks is larger than 1 MiB", EXIT_USAGE)
    try:
        doc = json.loads(text)
    except ValueError:
        raise AkError("--tasks is not JSON; it takes {\"tasks\": [{\"id\": ..., \"prompt\": ...}]}", EXIT_USAGE)
    tasks = doc.get("tasks") if isinstance(doc, dict) else None
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_TASKS:
        raise AkError("--tasks needs a \"tasks\" list of 1 to %d tasks" % MAX_TASKS, EXIT_USAGE)
    for name in fallback:
        if model.canonical(name) not in model.kinds:
            raise AkError("unknown kind '%s' in --fallback. Kinds: %s" % (name, " ".join(model.kind_names())), EXIT_USAGE)
    out, seen = [], set()
    for index, task in enumerate(tasks, 1):
        if not isinstance(task, dict) or set(task) - set(TASK_KEYS):
            raise AkError("task %d: a task is an object with id, prompt and optional kind, timeout and exclude" % index,
                          EXIT_USAGE)
        tid, prompt, kind = task.get("id"), task.get("prompt"), task.get("kind", default_kind)
        if not isinstance(tid, str) or not TASK_ID.match(tid):
            raise AkError("task %d: the id is 1-32 lowercase letters, digits and '-', starting with a letter or digit"
                          % index, EXIT_USAGE)
        if tid in seen:
            raise AkError("task %d: the id '%s' is used twice" % (index, tid), EXIT_USAGE)
        seen.add(tid)
        if not isinstance(prompt, str) or not prompt.strip():
            raise AkError("task '%s': the prompt is empty" % tid, EXIT_USAGE)
        if prompt.lstrip().startswith("-"):
            raise AkError("task '%s': a prompt cannot start with '-' (a CLI would read it as an option)" % tid, EXIT_USAGE)
        if not isinstance(kind, str) or not kind:
            raise AkError("task '%s' names no kind; give it one or pass --kind" % tid, EXIT_USAGE)
        kind = model.canonical(kind)
        if kind not in model.kinds:
            raise AkError("task '%s': unknown kind '%s'. Kinds: %s" % (tid, kind, " ".join(model.kind_names())), EXIT_USAGE)
        timeout = task.get("timeout")
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                    or not 0 < timeout <= MAX_TASK_TIMEOUT):
            raise AkError("task '%s': timeout is a number of seconds above 0 and at most %d" % (tid, MAX_TASK_TIMEOUT),
                          EXIT_USAGE)
        exclude = task.get("exclude", [])
        if not isinstance(exclude, list) or not all(isinstance(e, str) and e.startswith("@") for e in exclude):
            raise AkError("task '%s': exclude is a list of @profiles" % tid, EXIT_USAGE)
        labels = []
        for name in exclude:
            try:
                label = profiles.label(profiles.normalize(name[1:]))
            except AkError as exc:
                raise AkError("task '%s': %s" % (tid, exc), EXIT_USAGE)
            if label not in labels:
                labels.append(label)
        klass = task.get("class")
        if klass is not None:
            import models
            try:
                models.check_class(klass)
            except AkError as exc:
                raise AkError("task '%s': %s" % (tid, exc), EXIT_USAGE)
        out.append({"id": tid, "prompt": prompt, "kind": kind, "timeout": timeout, "exclude": labels, "class": klass})
    return out


# ------------------------------------------------------------------ a run

def new_run_id(now=None):
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() if now is None else now)) + "-" + os.urandom(2).hex()


class Run(object):
    """One fan-out: its record on disk and what its lanes share."""

    def __init__(self, env, run_id, repo, base, owner, opts, tasks):
        self.env, self.run_id, self.repo, self.base, self.owner, self.opts = env, run_id, repo, base, owner, opts
        self.directory = os.path.join(root(env), run_id)
        trees = os.path.join(os.path.abspath(opts["worktrees"]), run_id) if opts["worktrees"] \
            else os.path.join(self.directory, "wt")
        self.lanes = [{"id": t["id"], "kind": t["kind"], "prompt": t["prompt"],
                       "branch": branch_name(run_id, t["id"], opts.get("branch_prefix")),
                       "timeout": t.get("timeout"), "exclude": list(t.get("exclude") or []), "class": t.get("class"),
                       "worktree": os.path.join(trees, t["id"]), "log": os.path.join(self.directory, t["id"] + ".log"),
                       "created": False, "state": "pending", "result": None} for t in tasks]
        self.lock = threading.Lock()            # the record and the lanes' states
        self.changed = threading.Condition(self.lock)
        self.starting = threading.Lock()        # one lane picks and leases at a time
        self.slots = threading.BoundedSemaphore(opts["max_parallel"] or len(tasks))
        self.status = "running"
        self.cancelled = False                  # set by SIGTERM / SIGINT: no attempt starts after it
        self.spent = []                         # profiles found spent: left out for the rest of the run

    def save(self):
        """Write the record. Call with self.lock held (or before any lane runs)."""
        doc = {"schema": RECORD_SCHEMA, "run_id": self.run_id, "repo": self.repo, "base": self.base,
               "owner": self.owner, "created_at": int(self.created), "pid": os.getpid(), "status": self.status,
               "branch_prefix": self.opts.get("branch_prefix"), "label": self.opts.get("label"),
               "lanes": [{"id": lane["id"], "kind": lane["kind"], "branch": lane["branch"], "worktree": lane["worktree"],
                          "log": lane["log"], "created": lane["created"],
                          "exit": lane["result"]["exit"] if lane["result"] else None} for lane in self.lanes]}
        state.write_json(os.path.join(self.directory, "run.json"), doc)

    def active(self, but):
        """How many other lanes are starting or running an attempt right now."""
        return sum(1 for lane in self.lanes if lane is not but and lane["state"] in ("starting", "running"))


def create_worktree(run, lane):
    """The lane's worktree and branch, from the base commit. The path is in
    the record before it exists and marked created only once git made it."""
    state.ensure_dir(os.path.dirname(lane["worktree"]))
    code, _out = git(run.env, run.repo, "worktree", "add", "-q", "-b", lane["branch"], lane["worktree"], run.base)
    if code != 0:
        return "git could not create the worktree %s (branch %s)" % (lane["worktree"], lane["branch"])
    lane["created"] = True
    return None


def _leases(run):
    import lease
    return sum(1 for rec in lease.active(run.env, time.time()) if rec["owner"] == run.owner)


def run_argv(run, lane, moves_left=None):
    """The argv of one lane: an argv list, never a shell line."""
    opts = run.opts
    argv = [sys.executable, os.path.join(common.KIT_ROOT, "lib", "ak.py"), "run", lane["kind"], "--pick",
            "--owner", run.owner, "--cwd", lane["worktree"], "--output-format", "json"]
    moves_left = opts["failover"] if moves_left is None else moves_left
    if moves_left:
        argv += ["--failover", str(moves_left)]
    for label in list(run.spent):
        argv += ["--exclude", label]
    if opts.get("only"):
        argv += ["--only", ",".join(opts["only"])]
    if opts["fallback"]:
        argv += ["--fallback", ",".join(opts["fallback"])]
    timeout = lane.get("timeout")
    if timeout is not None:
        argv += ["--timeout", ("%g" % timeout)]
    elif opts["timeout"]:
        argv += ["--timeout", opts["timeout"]]
    klass = lane.get("class") or opts.get("klass")
    if klass:
        argv += ["--class", klass]
    for label in lane.get("exclude") or []:
        if label not in run.spent:
            argv += ["--exclude", label]
    if opts["ask"]:
        argv.append("--ask")
    if opts["trust_cwd"]:
        argv.append("--trust-cwd")
    return argv + ["--", lane["prompt"]]


def cancelled_result(lane):
    return {"kind": lane["kind"], "profile": None, "exit": EXIT_CANCELLED, "duration_s": 0.0, "result_text": "",
            "truncated": False, "attempts": [], "error": "cancelled before the lane started"}


def attempt(run, lane, moves_left=None):
    """One `ak run` of the lane: its JSON envelope, or a stand-in when the
    child printed none. Lanes start one at a time, each waiting until its
    lease shows, so the next lane's pick sees it."""
    popen = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" \
        else {"start_new_session": True}
    with run.starting:
        if run.cancelled:
            return cancelled_result(lane)
        before = _leases(run)
        fd = os.open(lane["log"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            lane_env = dict(run.env, AGENTKIT_FANOUT_RUN=run.run_id)     # names the run in ak ps --all; ak run drops it
            proc = subprocess.Popen(run_argv(run, lane, moves_left), cwd=lane["worktree"], env=lane_env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=fd, **popen)
        finally:
            os.close(fd)
        lane["proc"] = proc
        if run.cancelled:           # the signal landed while the child was being created
            stop(proc)
        with run.lock:
            lane["state"] = "running"
        deadline = time.time() + LEASE_WAIT
        while proc.poll() is None and time.time() < deadline and _leases(run) <= before:
            time.sleep(0.05)
    out = proc.communicate()[0]
    lane["proc"] = None
    try:
        doc = json.loads(out.decode("utf-8", "replace"))
        if not isinstance(doc, dict) or not isinstance(doc.get("exit"), int) or isinstance(doc.get("exit"), bool):
            raise ValueError("not an envelope")
    except ValueError:
        code = proc.returncode if proc.returncode and proc.returncode > 0 else EXIT_INTERNAL
        doc = {"kind": lane["kind"], "profile": None, "exit": code, "duration_s": 0.0, "result_text": "",
               "truncated": False, "attempts": [], "error": "ak run printed no result (see the lane's log)"}
    return doc


def never_started(doc):
    """True when no attempt of this envelope started a CLI: no account had
    room, or every account it tried was not ready."""
    return doc["exit"] == EXIT_NOT_READY and all(a.get("cli_exit") is None for a in doc.get("attempts") or [])


def stop(proc):
    """Ask a lane's `ak run` to stop: it kills its CLI's process tree,
    releases its lease and answers with exit 5."""
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.kill(proc.pid, signal.SIGTERM)
    except OSError:
        pass


STOP_CWD = "cwd changed"        # ak run's word for: it started, wrote, and the account ran dry
REASON_SPENT = "account spent"


def moves_used(attempts):
    """How many times a lane has already moved to another account."""
    return sum(1 for a in attempts if a.get("reason"))


def work(run, lane):
    """A lane, start to finish; a failure of the kit itself is that lane's
    result (exit 70), never a run that hangs or reports nothing."""
    try:
        _work(run, lane)
    except Exception as exc:        # pragma: no cover - a kit bug
        with run.changed:
            lane["state"] = "done"
            lane["result"] = {"kind": lane["kind"], "profile": None, "exit": EXIT_INTERNAL, "duration_s": 0.0,
                              "result_text": "", "truncated": False, "attempts": [],
                              "error": "internal error in ak fanout: %s" % exc.__class__.__name__}
            run.changed.notify_all()


def _work(run, lane):
    """The lane's loop.

    An account that is busy now (an exclusive account another lane of this
    run holds) is waited for: the lane tries again each time another lane
    ends, and gives up when none is running.

    A spent account is survived: `ak run` moves on by itself while the
    worktree is untouched; when the agent had already written, the lane's
    own worktree is reset to the base and the task runs again, within the
    same --failover count."""
    history = []                # every attempt of the lane, over all its runs
    with run.slots:
        while True:
            with run.lock:
                lane["state"] = "starting"
            left = max(run.opts["failover"] - moves_used(history), 0)
            doc = attempt(run, lane, left)
            for entry in doc.get("attempts") or []:
                if entry.get("reason") == REASON_SPENT and entry.get("profile") not in run.spent:
                    run.spent.append(entry["profile"])
            mine = list(doc.get("attempts") or [])
            if doc.get("failover") == STOP_CWD and mine and not run.cancelled:
                # The last attempt ran dry after writing. Within the count, start over from the base.
                if mine[-1].get("profile") not in run.spent:
                    run.spent.append(mine[-1]["profile"])
                if left - moves_used(mine) > 0 and reset_worktree(run, lane) is None:
                    mine[-1] = dict(mine[-1], reason=REASON_SPENT)
                    history += mine
                    continue
            history += mine
            doc["attempts"] = history
            with run.changed:
                if never_started(doc) and run.active(lane) > 0 and not run.cancelled:
                    lane["state"] = "waiting"
                    run.changed.wait(0.5)       # woken when a lane ends; the timeout sees a cancellation
                    history = [a for a in history if a.get("cli_exit") is not None]
                    continue
                lane["state"] = "done"
                lane["result"] = doc
                run.save()
                run.changed.notify_all()
            return


# ---------------------------------------------------- removing a worktree
# The only two callers are a lane's reset (above) and `ak fanout clean`.

def own_worktree(env, repo, run_id, lane):
    """None when lane["worktree"] is provably a worktree this run made, else
    why not. Four things must hold: the path has the place and name this run
    gives its lanes (…/<run-id>/[wt/]<lane id>), it is a linked worktree of
    the recorded repository, it is its own git top level, and it is not the
    repository itself."""
    path, tid = lane.get("worktree"), lane.get("id")
    if not isinstance(path, str) or not isinstance(tid, str) or not TASK_ID.match(tid) or not os.path.isabs(path):
        return "the record does not name a lane's worktree"
    parts = os.path.normpath(path).split(os.sep)
    placed = parts[-2:-1] == [run_id] or parts[-3:-1] == [run_id, "wt"]
    if parts[-1] != tid or not placed or os.path.normpath(path) != path:
        return "%s is not where this run puts a lane" % path
    real = os.path.realpath(path)
    if real == os.path.realpath(repo):
        return "%s is the repository itself" % path
    code, listing = git(env, repo, "worktree", "list", "--porcelain")
    if code != 0:
        return "git could not list the repository's worktrees"
    linked = [os.path.realpath(line[len("worktree "):]) for line in listing.splitlines() if line.startswith("worktree ")][1:]
    if real not in linked:
        return "%s is not a worktree of %s" % (path, repo)
    code, top = git(env, path, "rev-parse", "--show-toplevel")
    if code != 0 or os.path.realpath(top) != real:
        return "%s is not its own git top level" % path
    return None


def commits_ahead(env, repo, base, branch):
    code, count = git(env, repo, "rev-list", "--count", "%s..refs/heads/%s" % (base, branch))
    return int(count) if code == 0 and count.isdigit() else None


def reset_worktree(run, lane):
    """Bring a lane's worktree back to the base for another attempt: remove
    it (the failed attempt's uncommitted files go with it) and add it again
    on the same branch. Refused — the lane then keeps what it has — when the
    path is not provably this run's, or the branch holds commits."""
    problem = own_worktree(run.env, run.repo, run.run_id, lane)
    if problem:
        return problem
    if commits_ahead(run.env, run.repo, run.base, lane["branch"]) != 0:
        return "the lane's branch holds commits"
    code, _out = git(run.env, run.repo, "worktree", "remove", GIT_DISCARD, lane["worktree"])
    if code != 0:
        return "git could not remove the worktree"
    code, _out = git(run.env, run.repo, "worktree", "add", "-q", lane["worktree"], lane["branch"])
    return None if code == 0 else "git could not create the worktree again"


def lane_result(run, lane):
    doc = lane["result"]
    head, ahead, dirty = facts(run.env, lane["worktree"], run.base) if lane["created"] else (None, None, None)
    out = {"id": lane["id"], "kind": doc.get("kind") or lane["kind"], "profile": doc.get("profile") if doc.get("attempts") else None,
           "worktree": lane["worktree"] if lane["created"] else None, "branch": lane["branch"] if lane["created"] else None,
           "exit": doc["exit"], "duration_s": doc.get("duration_s", 0.0), "result_text": doc.get("result_text", ""),
           "truncated": bool(doc.get("truncated")), "tokens": doc.get("tokens"), "attempts": doc.get("attempts") or [],
           "head": head, "commits_ahead": ahead, "dirty": dirty, "log": lane["log"]}
    if doc.get("error"):
        out["error"] = doc["error"]
    return out


def execute(model, opts, env, cwd=None, now=None, stdin=None):
    """Run the fan-out; returns (exit code, the fanout-v1 document)."""
    tasks = read_tasks(opts["tasks"], model, opts["kind"], opts["fallback"], stdin)
    cwd = cwd or os.getcwd()
    repo = repository(env, cwd)
    code, base = git(env, repo, "rev-parse", "-q", "--verify", "%s^{commit}" % opts["base"])
    if code != 0 or not base:
        raise AkError("--base %s is not a commit in this repository" % opts["base"], EXIT_USAGE)
    import models
    for task in tasks:
        # Before anything is created: a lane the model policy would refuse is refused here.
        for kind in [task["kind"]] + [model.canonical(k) for k in opts["fallback"]]:
            models.resolve(model, kind, env, None, task.get("class") or opts.get("klass"), headless=True)
    if opts.get("branch_prefix"):
        # Before anything is created: a lane never takes over a branch that already exists.
        taken = [t["id"] for t in tasks
                 if git(env, repo, "rev-parse", "-q", "--verify", "refs/heads/" + branch_name("", t["id"], opts["branch_prefix"]))[0] == 0]
        if taken:
            raise AkError("branch %s already exists; pick another --branch-prefix"
                          % branch_name("", taken[0], opts["branch_prefix"]), EXIT_USAGE)
    run_id = new_run_id(now)
    for _ in range(8):                          # an id already on record is another run's: never share its record
        if not os.path.lexists(os.path.join(root(env), run_id)):
            break
        run_id = new_run_id(now)
    else:
        raise AkError("could not name a new fan-out run; try again", EXIT_INTERNAL)
    run = Run(env, run_id, repo, base, opts["owner"] or "fanout:%s" % run_id, opts, tasks)
    run.created = time.time() if now is None else now
    run.save()
    threads = []
    for lane in run.lanes:
        problem = create_worktree(run, lane)
        run.save()
        if problem:
            lane["state"] = "done"
            lane["result"] = {"kind": lane["kind"], "profile": None, "exit": EXIT_NOT_READY, "attempts": [], "error": problem}
            continue
        thread = threading.Thread(target=work, args=(run, lane))
        thread.daemon = True
        threads.append(thread)
    def on_signal(_signum, _frame):
        # No lock here: the main thread may hold it. Lanes that are waiting
        # or not started yet see the flag; running ones are told to stop.
        run.cancelled = True
        for lane in run.lanes:
            proc = lane.get("proc")
            if proc is not None:
                stop(proc)

    old = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old[sig] = signal.signal(sig, on_signal)
        except (ValueError, OSError):
            pass
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.2)
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
    lanes = [lane_result(run, lane) for lane in run.lanes]
    summary = {"ok": sum(1 for r in lanes if r["exit"] == EXIT_OK),
               "not_started": sum(1 for r, lane in zip(lanes, run.lanes) if never_started(lane["result"])),
               "failed": 0}
    summary["failed"] = len(lanes) - summary["ok"] - summary["not_started"]
    if run.cancelled:
        code = EXIT_CANCELLED
    elif summary["ok"] == len(lanes):
        code = EXIT_OK
    elif summary["not_started"] == len(lanes):
        code = EXIT_NOT_READY
    else:
        code = EXIT_AGENT_FAILED
    with run.lock:
        run.status = "cancelled" if run.cancelled else "finished"
        run.save()
    import usage
    return code, {"schema": SCHEMA, "interface": common.INTERFACE, "generated_at": usage.iso_utc(time.time()),
                  "run_id": run_id, "repo": repo, "base": base, "owner": run.owner, "exit": code, "lanes": lanes,
                  "label": opts.get("label"), "branch_prefix": opts.get("branch_prefix"),
                  "summary": summary}


def render(doc):
    lines = ["run %s  base %s  %d ok, %d failed, %d not started" % (
        doc["run_id"], doc["base"][:12], doc["summary"]["ok"], doc["summary"]["failed"], doc["summary"]["not_started"])]
    for lane in doc["lanes"]:
        who = "%s %s" % (lane["kind"], lane["profile"]) if lane["profile"] else lane["kind"]
        work_done = "-" if lane["commits_ahead"] is None else "+%d commit%s%s" % (
            lane["commits_ahead"], "" if lane["commits_ahead"] == 1 else "s", ", uncommitted changes" if lane["dirty"] else "")
        lines.append("  %-16s exit %d  %s  %s  %s" % (lane["id"], lane["exit"], who, work_done, lane["worktree"] or lane.get("error", "")))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------- ls

def records(env):
    """Every run on record, oldest first: [(run id, record or None)]."""
    base = root(env)
    try:
        names = sorted(n for n in os.listdir(base) if RUN_ID.match(n))
    except OSError:
        return []
    out = []
    for name in names:
        doc = state.read_json(os.path.join(base, name, "run.json"))
        ok = isinstance(doc, dict) and doc.get("schema") == RECORD_SCHEMA and doc.get("run_id") == name \
            and isinstance(doc.get("lanes"), list)
        out.append((name, doc if ok else None))
    return out


def run_status(doc):
    """running, finished, cancelled — or interrupted, when the record says
    running and the process that wrote it is gone."""
    status = doc.get("status")
    if status != "running":
        return status if status in ("finished", "cancelled") else "unknown"
    import restore
    pid = doc.get("pid")
    return "running" if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and restore.alive(pid) else "interrupted"


def render_ls(env):
    rows = records(env)
    if not rows:
        return "no fan-out run on record\n"
    lines = []
    for name, doc in rows:
        if doc is None:
            lines.append("%s  unreadable record" % name)
            continue
        made = sum(1 for lane in doc["lanes"] if isinstance(lane, dict) and lane.get("created"))
        lines.append("%s  %s  %d lane%s, %d worktree%s  %s" % (name, run_status(doc), len(doc["lanes"]),
                                                              "" if len(doc["lanes"]) == 1 else "s", made,
                                                              "" if made == 1 else "s", doc.get("repo")))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ clean

EXIT_KEPT = 1
EXIT_NO_RUN = 3


def clean(env, run_id, discard=False):
    """Remove a run's worktrees, branches and record. Returns (exit code,
    lines). A worktree is removed only when own_worktree() proves it this
    run's; a dirty one, and a branch with commits that are not on the base,
    are kept unless `discard`. Nothing outside the record is touched."""
    if not RUN_ID.match(run_id or ""):
        raise AkError("'%s' is not a run id; ak fanout ls lists them" % run_id, EXIT_USAGE)
    directory = os.path.join(root(env), run_id)
    doc = dict(records(env)).get(run_id)
    if doc is None:
        raise AkError("no fan-out run %s on record (or its record cannot be read). See: ak fanout ls" % run_id, EXIT_NO_RUN)
    if run_status(doc) == "running":
        return EXIT_KEPT, ["run %s is still running; nothing removed" % run_id]
    repo, base = doc.get("repo"), doc.get("base")
    if not isinstance(repo, str) or not isinstance(base, str) or not re.match(r"^[0-9a-f]{40,64}$", base):
        raise AkError("the record of run %s names no repository or base commit; nothing removed" % run_id, EXIT_NO_RUN)
    lines, kept = [], 0
    for lane in doc["lanes"]:
        if not isinstance(lane, dict) or not isinstance(lane.get("id"), str) or not TASK_ID.match(lane["id"]):
            lines.append("kept     an entry of the record that is not a lane")
            kept += 1
            continue
        tid = lane["id"]
        prefix = doc.get("branch_prefix")
        if prefix is not None and not valid_prefix(prefix):
            lines.append("kept     %-16s the record names a branch prefix that is not one" % tid)
            kept += 1
            continue
        # Derived from the run id and the lane id, never read from the record. With a prefix the name is
        # no longer the run's own, so it is deleted only once its worktree proves it (below).
        branch = branch_name(run_id, tid, prefix)
        proven = prefix is None
        present = lane.get("created") and os.path.lexists(str(lane.get("worktree")))
        if present:
            problem = own_worktree(env, repo, run_id, lane)
            if problem:
                lines.append("kept     %-16s %s" % (tid, problem))
                kept += 1
                continue
            code, head = git(env, lane["worktree"], "symbolic-ref", "-q", "HEAD")
            if prefix is not None and (code != 0 or head != "refs/heads/" + branch):
                lines.append("kept     %-16s %s is not on branch %s" % (tid, lane["worktree"], branch))
                kept += 1
                continue
            proven = True
            code, status = git(env, lane["worktree"], "status", "--porcelain=v1", "--untracked-files=all")
            if code != 0 or (status and not discard):
                lines.append("kept     %-16s %s has uncommitted changes (--discard removes it)" % (tid, lane["worktree"]))
                kept += 1
                continue
        ahead = commits_ahead(env, repo, base, branch)
        if ahead and not discard:
            lines.append("kept     %-16s branch %s holds %d commit%s not on the base (--discard deletes it)"
                         % (tid, branch, ahead, "" if ahead == 1 else "s"))
            kept += 1
            continue
        if present:
            code, _out = git(env, repo, "worktree", "remove", GIT_DISCARD, lane["worktree"])
            if code != 0:
                lines.append("kept     %-16s git could not remove %s" % (tid, lane["worktree"]))
                kept += 1
                continue
        git(env, repo, "worktree", "prune")
        if ahead is not None and proven:                # the branch exists, and is this run's
            git(env, repo, "branch", "-D", branch)
        _unlink(os.path.join(directory, tid + ".log"))
        if ahead is not None and not proven:
            lines.append("removed  %-16s (branch %s left: its worktree is gone, so it cannot be proven this run's)"
                         % (tid, branch))
        else:
            lines.append("removed  %-16s %s" % (tid, branch))
    if kept:
        return EXIT_KEPT, lines + ["run %s: %d lane%s kept; its record stays" % (run_id, kept, "" if kept == 1 else "s")]
    # Every lane is gone: the record goes too. Known names only, never a tree.
    for lane in doc["lanes"]:
        parent = os.path.dirname(str(lane.get("worktree")))
        if os.path.basename(parent) == run_id and parent != directory:
            _rmdir(parent)                              # --worktrees DIR/<run-id>, when it is empty; nothing else
    _unlink(os.path.join(directory, "run.json"))
    _rmdir(os.path.join(directory, "wt"))
    _rmdir(directory)
    return EXIT_OK, lines + ["run %s removed" % run_id]


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _rmdir(path):
    try:
        os.rmdir(path)          # only when empty
    except OSError:
        pass


# ------------------------------------------------------------------- main

def main(model, args, env, stdout=None):
    import usage
    stdout = stdout or sys.stdout
    if not args or args[0] in ("-h", "--help"):
        usage.emit(stdout, USAGE)
        return EXIT_OK if args else EXIT_USAGE
    verb, rest = args[0], args[1:]
    if verb == "ls":
        if rest:
            raise AkError("ak fanout ls takes no argument. See: ak fanout --help", EXIT_USAGE)
        usage.emit(stdout, render_ls(env))
        return EXIT_OK
    if verb == "clean":
        discard = "--discard" in rest
        ids = [a for a in rest if a != "--discard"]
        if len(ids) != 1 or ids[0].startswith("-"):
            raise AkError("ak fanout clean takes one run id (and --discard). See: ak fanout --help", EXIT_USAGE)
        code, lines = clean(env, ids[0], discard)
        usage.emit(stdout, "\n".join(lines) + "\n")
        return code
    if verb != "run":
        raise AkError("unknown ak fanout verb '%s'. See: ak fanout --help" % verb, EXIT_USAGE)
    opts = parse_run(rest)
    if opts.get("help"):
        usage.emit(stdout, USAGE)
        return EXIT_OK
    code, doc = execute(model, opts, env)
    usage.emit(stdout, json.dumps(doc, indent=2, sort_keys=True) + "\n" if opts["json"] else render(doc))
    return code
