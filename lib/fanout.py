"""`ak fanout`: N tasks, N lanes, one result.

    ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF]
                  [--max-parallel N] [--failover N] [--timeout SECONDS] [--owner ADDR]
                  [--worktrees DIR] [--ask] [--trust-cwd] [--json]
    ak fanout ls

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

Standard library only. `git` is the one external tool; without it, or
outside a repository, nothing starts (exit 3).
"""

import json
import os
import re
import subprocess
import sys
import threading
import time

import common
import state
from common import AkError, EXIT_AGENT_FAILED, EXIT_INTERNAL, EXIT_NOT_READY, EXIT_OK, EXIT_USAGE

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
LEASE_WAIT = 10.0       # seconds a lane's start waits for its lease to show before the next lane starts
TASK_KEYS = ("id", "prompt", "kind")

USAGE = """usage: ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF]
                     [--max-parallel N] [--failover N] [--timeout SECONDS] [--owner ADDR]
                     [--worktrees DIR] [--ask] [--trust-cwd] [--json]
       ak fanout ls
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
  --ask             opt out of autonomy for every lane (also AGENTKIT_PERMISSIONS=ask)
  --json            exactly one JSON object, schema fanout-v1
It never merges, pushes or rebases: run your gate in each worktree, merge what passes.
Exit: 0 every lane succeeded · 1 a lane failed · 2 usage · 3 nothing could start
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
    opts = {"tasks": None, "kind": None, "fallback": [], "base": "HEAD", "max_parallel": None,
            "failover": DEFAULT_FAILOVER, "timeout": None, "owner": None, "worktrees": None, "ask": False,
            "trust_cwd": False, "json": False}
    valued = {"--tasks": "tasks", "--kind": "kind", "--fallback": "fallback", "--base": "base",
              "--max-parallel": "max_parallel", "--failover": "failover", "--timeout": "timeout",
              "--owner": "owner", "--worktrees": "worktrees"}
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
            raise AkError("task %d: a task is an object with id, prompt and an optional kind" % index, EXIT_USAGE)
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
        out.append({"id": tid, "prompt": prompt, "kind": kind})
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
        self.lanes = [{"id": t["id"], "kind": t["kind"], "prompt": t["prompt"], "branch": "ak/%s/%s" % (run_id, t["id"]),
                       "worktree": os.path.join(trees, t["id"]), "log": os.path.join(self.directory, t["id"] + ".log"),
                       "created": False, "state": "pending", "result": None} for t in tasks]
        self.lock = threading.Lock()            # the record and the lanes' states
        self.changed = threading.Condition(self.lock)
        self.starting = threading.Lock()        # one lane picks and leases at a time
        self.slots = threading.BoundedSemaphore(opts["max_parallel"] or len(tasks))
        self.status = "running"

    def save(self):
        """Write the record. Call with self.lock held (or before any lane runs)."""
        doc = {"schema": RECORD_SCHEMA, "run_id": self.run_id, "repo": self.repo, "base": self.base,
               "owner": self.owner, "created_at": int(self.created), "pid": os.getpid(), "status": self.status,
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


def run_argv(run, lane):
    """The argv of one lane: an argv list, never a shell line."""
    opts = run.opts
    argv = [sys.executable, os.path.join(common.KIT_ROOT, "lib", "ak.py"), "run", lane["kind"], "--pick",
            "--owner", run.owner, "--cwd", lane["worktree"], "--output-format", "json"]
    if opts["failover"]:
        argv += ["--failover", str(opts["failover"])]
    if opts["fallback"]:
        argv += ["--fallback", ",".join(opts["fallback"])]
    if opts["timeout"]:
        argv += ["--timeout", opts["timeout"]]
    if opts["ask"]:
        argv.append("--ask")
    if opts["trust_cwd"]:
        argv.append("--trust-cwd")
    return argv + ["--", lane["prompt"]]


def attempt(run, lane):
    """One `ak run` of the lane: its JSON envelope, or a stand-in when the
    child printed none. Lanes start one at a time, each waiting until its
    lease shows, so the next lane's pick sees it."""
    popen = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" \
        else {"start_new_session": True}
    with run.starting:
        before = _leases(run)
        fd = os.open(lane["log"], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            proc = subprocess.Popen(run_argv(run, lane), cwd=lane["worktree"], env=run.env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=fd, **popen)
        finally:
            os.close(fd)
        lane["proc"] = proc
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


def work(run, lane):
    """A lane, start to finish. An account that is busy now (an exclusive
    account another lane of this run holds) is waited for: the lane tries
    again each time another lane ends, and gives up when none is running."""
    with run.slots:
        while True:
            with run.lock:
                lane["state"] = "starting"
            doc = attempt(run, lane)
            with run.changed:
                if never_started(doc) and run.active(lane) > 0:
                    lane["state"] = "waiting"
                    run.changed.wait()
                    continue
                lane["state"] = "done"
                lane["result"] = doc
                run.save()
                run.changed.notify_all()
            return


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
    run_id = new_run_id(now)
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
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive():
            thread.join(0.2)
    lanes = [lane_result(run, lane) for lane in run.lanes]
    summary = {"ok": sum(1 for r in lanes if r["exit"] == EXIT_OK),
               "not_started": sum(1 for r, lane in zip(lanes, run.lanes) if never_started(lane["result"])),
               "failed": 0}
    summary["failed"] = len(lanes) - summary["ok"] - summary["not_started"]
    if summary["ok"] == len(lanes):
        code = EXIT_OK
    elif summary["not_started"] == len(lanes):
        code = EXIT_NOT_READY
    else:
        code = EXIT_AGENT_FAILED
    with run.lock:
        run.status = "finished"
        run.save()
    import usage
    return code, {"schema": SCHEMA, "interface": common.INTERFACE, "generated_at": usage.iso_utc(time.time()),
                  "run_id": run_id, "repo": repo, "base": base, "owner": run.owner, "exit": code, "lanes": lanes,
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
        lines.append("%s  %s  %d lane%s, %d worktree%s  %s" % (name, doc.get("status"), len(doc["lanes"]),
                                                              "" if len(doc["lanes"]) == 1 else "s", made,
                                                              "" if made == 1 else "s", doc.get("repo")))
    return "\n".join(lines) + "\n"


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
    if verb != "run":
        raise AkError("unknown ak fanout verb '%s'. See: ak fanout --help" % verb, EXIT_USAGE)
    opts = parse_run(rest)
    if opts.get("help"):
        usage.emit(stdout, USAGE)
        return EXIT_OK
    code, doc = execute(model, opts, env)
    usage.emit(stdout, json.dumps(doc, indent=2, sort_keys=True) + "\n" if opts["json"] else render(doc))
    return code
