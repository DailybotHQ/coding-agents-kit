"""Bash-free checks for the parts of `ak fanout` (lib/fanout.py) that remove
things: the proof that a path is a worktree a run made, the reset of a
lane's worktree, and `ak fanout clean`. Real git, throwaway repositories.

    python3 tests/py/fanout_checks.py            (any OS with git; no network)

Prints one `ok <name>` / `FAIL <name>: <why>` line per check and exits 1 when
any check failed, so the `fanout` scope folds the lines in.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "lib"))

import fanout  # noqa: E402
import state  # noqa: E402
from common import AkError  # noqa: E402

FAILS = []
TMP = os.path.realpath(tempfile.mkdtemp(prefix="agentkit-fanout-"))
ENV = {"HOME": TMP, "PATH": os.environ.get("PATH", ""), "AGENTKIT_STATE_DIR": os.path.join(TMP, "state")}
GIT_ENV = dict(ENV, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="kit", GIT_AUTHOR_EMAIL="kit@example.invalid",
               GIT_COMMITTER_NAME="kit", GIT_COMMITTER_EMAIL="kit@example.invalid", LC_ALL="C")


def check(name, cond, why=""):
    if cond:
        print("ok %s" % name)
    else:
        FAILS.append(name)
        print("FAIL %s: %s" % (name, why or "condition false"))


def g(cwd, *args):
    proc = subprocess.run(["git", "-C", cwd] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=GIT_ENV)
    return proc.returncode, proc.stdout.decode().strip()


def new_repo(name):
    path = os.path.join(TMP, name)
    os.makedirs(path)
    g(path, "init", "-q", ".")
    with open(os.path.join(path, "README"), "w") as handle:
        handle.write("base\n")
    g(path, "add", "README")
    g(path, "commit", "-q", "-m", "base")
    return path, g(path, "rev-parse", "HEAD")[1]


def new_run(repo, base, run_id, ids, status="finished", trees=None):
    """A finished run on record with real worktrees, as `ak fanout run` leaves it."""
    directory = os.path.join(fanout.root(ENV), run_id)
    lanes = []
    for tid in ids:
        tree = os.path.join(trees or os.path.join(directory, "wt"), tid) if not trees else os.path.join(trees, run_id, tid)
        os.makedirs(os.path.dirname(tree), exist_ok=True)
        code, _ = g(repo, "worktree", "add", "-q", "-b", "ak/%s/%s" % (run_id, tid), tree, base)
        assert code == 0, tree
        log = os.path.join(directory, tid + ".log")
        os.makedirs(directory, exist_ok=True)
        with open(log, "w") as handle:
            handle.write("transcript\n")
        lanes.append({"id": tid, "kind": "claude", "branch": "ak/%s/%s" % (run_id, tid), "worktree": tree, "log": log,
                      "created": True, "exit": 0})
    doc = {"schema": fanout.RECORD_SCHEMA, "run_id": run_id, "repo": repo, "base": base, "owner": "fanout:" + run_id,
           "created_at": 1790000000, "pid": os.getpid(), "status": status, "lanes": lanes}
    state.write_json(os.path.join(directory, "run.json"), doc)
    return directory, doc


def branches(repo):
    return sorted(g(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/ak/")[1].split())


def rewrite(directory, change):
    path = os.path.join(directory, "run.json")
    with open(path) as handle:
        doc = json.load(handle)
    change(doc)
    state.write_json(path, doc)


def clean(run_id, discard=False):
    try:
        return fanout.clean(ENV, run_id, discard)
    except AkError as exc:
        return exc.code, [str(exc)]


REPO, BASE = new_repo("repo")
OTHER, OTHER_BASE = new_repo("other")

# ------------------------------------------------- the proof of ownership

RUN_A = "20260101-000000-aaaa"
dir_a, doc_a = new_run(REPO, BASE, RUN_A, ["one", "two"])
lane = doc_a["lanes"][0]
check("fanout own: a worktree the run made is recognised", fanout.own_worktree(ENV, REPO, RUN_A, lane) is None,
      str(fanout.own_worktree(ENV, REPO, RUN_A, lane)))
elsewhere = os.path.join(TMP, "elsewhere")
os.makedirs(elsewhere)
plain = os.path.join(TMP, RUN_A, "one")           # the right name and place, but no worktree at all
os.makedirs(plain)
foreign_dir, foreign = new_run(OTHER, OTHER_BASE, "20260101-000000-bbbb", ["one"])
for label, path in (("a directory that is not where the run puts a lane", elsewhere),
                    ("the repository itself", REPO),
                    ("a directory with the right name that git never made a worktree", plain),
                    ("another repository's worktree", foreign["lanes"][0]["worktree"]),
                    ("another lane's worktree under this lane's id", doc_a["lanes"][1]["worktree"]),
                    ("a path with .. in it", os.path.join(lane["worktree"], "..", "one")),
                    ("a relative path", os.path.relpath(lane["worktree"])),
                    ("no path at all", None)):
    answer = fanout.own_worktree(ENV, REPO, RUN_A, dict(lane, worktree=path))
    check("fanout own: %s is refused" % label, isinstance(answer, str) and answer, str(answer))
# Right place, right name, its own git top level — but git never linked it to this repository.
standalone = os.path.join(TMP, "side", RUN_A, "one")
os.makedirs(standalone)
g(standalone, "init", "-q", ".")
answer = fanout.own_worktree(ENV, REPO, RUN_A, dict(lane, worktree=standalone))
check("fanout own: a separate repository sitting at a lane-shaped path is refused (it is not a worktree of this one)",
      isinstance(answer, str) and "not a worktree of" in answer, str(answer))
nested = os.path.join(os.path.dirname(os.path.dirname(lane["worktree"])), "elsewhere", "one")
check("fanout own: only <run id>/<id> and <run id>/wt/<id> are a lane's place, not <run id>/<anything>/<id>",
      "is not where this run puts a lane" in str(fanout.own_worktree(ENV, REPO, RUN_A, dict(lane, worktree=nested))))
check("fanout own: a lane id that is not one is refused",
      isinstance(fanout.own_worktree(ENV, REPO, RUN_A, dict(lane, id="../one")), str))
check("fanout own: the same worktree under another run's id is refused",
      isinstance(fanout.own_worktree(ENV, REPO, "20260101-000000-cccc", lane), str))

# ------------------------------------------------------------------ reset


class FakeRun(object):
    env, repo, base, run_id = ENV, REPO, BASE, RUN_A


with open(os.path.join(lane["worktree"], "junk.txt"), "w") as handle:
    handle.write("left by a failed attempt\n")
answer = fanout.reset_worktree(FakeRun, lane)
check("fanout reset: a lane's worktree comes back clean, on its branch, at the base",
      answer is None and not os.path.exists(os.path.join(lane["worktree"], "junk.txt"))
      and g(lane["worktree"], "rev-parse", "--abbrev-ref", "HEAD")[1] == lane["branch"]
      and g(lane["worktree"], "rev-parse", "HEAD")[1] == BASE, str(answer))
with open(os.path.join(lane["worktree"], "work.txt"), "w") as handle:
    handle.write("committed work\n")
g(lane["worktree"], "add", "work.txt")
g(lane["worktree"], "commit", "-q", "-m", "work")
answer = fanout.reset_worktree(FakeRun, lane)
check("fanout reset: a branch that holds commits is never reset",
      isinstance(answer, str) and "commits" in answer and os.path.exists(os.path.join(lane["worktree"], "work.txt")), str(answer))
answer = fanout.reset_worktree(FakeRun, dict(lane, worktree=elsewhere))
check("fanout reset: a path that is not the run's is never removed", isinstance(answer, str) and os.path.isdir(elsewhere), str(answer))

# ------------------------------------------------- what a lane is started with


class ArgvRun(object):
    owner = "fanout:" + RUN_A
    spent = []
    opts = {"failover": 2, "fallback": ["codex"], "timeout": "90", "ask": True, "trust_cwd": False}


argv_lane = {"kind": "claude", "worktree": "/w/one", "prompt": "do it"}
argv = fanout.run_argv(ArgvRun, argv_lane)
check("fanout argv: a lane is ak run --pick in its worktree, under the run's owner, as one JSON result",
      argv[2:11] == ["run", "claude", "--pick", "--owner", ArgvRun.owner, "--cwd", "/w/one", "--output-format", "json"]
      and argv[-2:] == ["--", "do it"], str(argv))
check("fanout argv: the failover count, the fallback kinds, the timeout and the opt-out are passed on",
      argv[11:-2] == ["--failover", "2", "--fallback", "codex", "--timeout", "90", "--ask"], str(argv[11:-2]))
ArgvRun.spent = ["@a", "@work"]
argv = fanout.run_argv(ArgvRun, argv_lane, moves_left=1)
check("fanout argv: accounts found spent are left out of every later lane, and the count is what is left",
      argv[11:17] == ["--failover", "1", "--exclude", "@a", "--exclude", "@work"], str(argv[11:17]))
check("fanout argv: with no move left the lane is not given --failover at all",
      "--failover" not in fanout.run_argv(ArgvRun, argv_lane, moves_left=0))
check("fanout argv: the prompt is one argument after --, whatever it holds",
      fanout.run_argv(ArgvRun, dict(argv_lane, prompt="a; rm -rf / && $(x) `y`"))[-2:] == ["--", "a; rm -rf / && $(x) `y`"])
check("fanout argv: no autonomy flag is spelled by ak fanout",
      not any("skip-permissions" in a or "yolo" in a or "bypass" in a for a in argv))

# ------------------------------------------------------------------ clean

code, lines = clean(RUN_A)
check("fanout clean: a lane whose branch holds commits is kept and named (exit 1)",
      code == 1 and any("kept" in line and "one" in line and "holds 1 commit" in line for line in lines)
      and os.path.isdir(lane["worktree"]) and "ak/%s/one" % RUN_A in branches(REPO), "%s %s" % (code, lines))
check("fanout clean: ... while the clean lane of the same run is removed, worktree and branch",
      any(line.startswith("removed") and "two" in line for line in lines) and not os.path.exists(doc_a["lanes"][1]["worktree"])
      and "ak/%s/two" % RUN_A not in branches(REPO), "%s %s" % (lines, branches(REPO)))
check("fanout clean: ... and the record stays while a lane is kept", os.path.isfile(os.path.join(dir_a, "run.json")))
check("fanout clean: another run's worktree and branch are untouched",
      os.path.isdir(foreign["lanes"][0]["worktree"]) and branches(OTHER) == ["ak/20260101-000000-bbbb/one"], str(branches(OTHER)))
code, lines = clean(RUN_A, discard=True)
check("fanout clean: --discard removes the lane with commits, its branch and then the record",
      code == 0 and not os.path.exists(lane["worktree"]) and branches(REPO) == [] and not os.path.exists(dir_a),
      "%s %s %s" % (code, lines, branches(REPO)))
check("fanout clean: the repository itself is as it was", g(REPO, "rev-parse", "HEAD")[1] == BASE
      and g(REPO, "status", "--porcelain")[1] == "" and os.path.isfile(os.path.join(REPO, "README")))

RUN_D = "20260101-000000-dddd"
dir_d, doc_d = new_run(REPO, BASE, RUN_D, ["dirty", "tidy"])
with open(os.path.join(doc_d["lanes"][0]["worktree"], "uncommitted.txt"), "w") as handle:
    handle.write("not committed\n")
code, lines = clean(RUN_D)
check("fanout clean: a worktree with uncommitted changes is kept and named (exit 1)",
      code == 1 and any("kept" in line and "dirty" in line and "uncommitted" in line for line in lines)
      and os.path.isfile(os.path.join(doc_d["lanes"][0]["worktree"], "uncommitted.txt")), "%s %s" % (code, lines))
code, lines = clean(RUN_D, discard=True)
check("fanout clean: --discard removes it", code == 0 and not os.path.exists(dir_d) and branches(REPO) == [], "%s %s" % (code, lines))

# a tampered record never reaches outside the run
RUN_T = "20260101-000000-eeee"
dir_t, doc_t = new_run(REPO, BASE, RUN_T, ["one", "two"])
precious = os.path.join(TMP, "precious")
os.makedirs(precious)
with open(os.path.join(precious, "keep.txt"), "w") as handle:
    handle.write("not the run's\n")
for label, target in (("a directory outside the run", precious), ("the repository itself", REPO),
                      ("another run's worktree", foreign["lanes"][0]["worktree"])):
    rewrite(dir_t, lambda doc, target=target: doc["lanes"][0].update(worktree=target))
    code, lines = clean(RUN_T, discard=True)
    check("fanout clean: a record rewritten to name %s is refused for that lane, even with --discard" % label,
          code == 1 and any(line.startswith("kept") and "one" in line for line in lines) and os.path.exists(target),
          "%s %s" % (code, lines))
# The case git itself would not stop: a worktree of the SAME repository that belongs to another run.
RUN_V = "20260101-000000-1234"
dir_v, doc_v = new_run(REPO, BASE, RUN_V, ["one"])
rewrite(dir_t, lambda doc: doc["lanes"][0].update(worktree=doc_v["lanes"][0]["worktree"]))
code, lines = clean(RUN_T, discard=True)
check("fanout clean: a record rewritten to name another run's worktree in the same repository is refused, even with --discard",
      code == 1 and any(line.startswith("kept") and "is not where this run puts a lane" in line for line in lines)
      and os.path.isdir(doc_v["lanes"][0]["worktree"]) and "ak/%s/one" % RUN_V in branches(REPO), "%s %s" % (code, lines))
side = os.path.join(TMP, "side2", RUN_T, "one")
os.makedirs(side)
g(side, "init", "-q", ".")
rewrite(dir_t, lambda doc: doc["lanes"][0].update(worktree=side))
code, lines = clean(RUN_T, discard=True)
check("fanout clean: ... and so is a separate repository sitting at a lane-shaped path",
      code == 1 and any(line.startswith("kept") and "not a worktree of" in line for line in lines) and os.path.isdir(side),
      "%s %s" % (code, lines))
check("fanout clean: the other run can still be cleaned by its own id", clean(RUN_V)[0] == 0 and not os.path.exists(dir_v))
check("fanout clean: ... the directory outside the run keeps its file, the repository its commit, the other run its worktree",
      os.path.isfile(os.path.join(precious, "keep.txt")) and g(REPO, "rev-parse", "HEAD")[1] == BASE
      and os.path.isfile(os.path.join(REPO, "README")) and os.path.isdir(foreign["lanes"][0]["worktree"]))
rewrite(dir_t, lambda doc: doc["lanes"][0].update(branch="main", worktree=doc_t["lanes"][0]["worktree"]))
main_before = g(REPO, "rev-parse", "--abbrev-ref", "HEAD")[1]
code, lines = clean(RUN_T, discard=True)
check("fanout clean: the branch it deletes is derived from the run and the lane, never read from the record",
      code == 0 and g(REPO, "rev-parse", "--verify", "-q", main_before)[0] == 0 and branches(REPO) == [], "%s %s" % (code, lines))

# runs it must not touch at all
RUN_R = "20260101-000000-ffff"
dir_r, doc_r = new_run(REPO, BASE, RUN_R, ["one"], status="running")
code, lines = clean(RUN_R, discard=True)
check("fanout clean: a run that is still running is left alone, even with --discard",
      code == 1 and "still running" in lines[0] and os.path.isdir(doc_r["lanes"][0]["worktree"]), "%s %s" % (code, lines))
rewrite(dir_r, lambda doc: doc.update(pid=2 ** 22 + 12345))
check("fanout ls: a run recorded as running whose process is gone shows as interrupted",
      "%s  interrupted" % RUN_R in fanout.render_ls(ENV), fanout.render_ls(ENV))
code, lines = clean(RUN_R)
check("fanout clean: an interrupted run can be cleaned", code == 0 and not os.path.exists(dir_r), "%s %s" % (code, lines))
check("fanout clean: an unknown run is exit 3", clean("20991231-235959-0000")[0] == 3)
check("fanout clean: something that is not a run id is a usage error (exit 2)",
      clean("../../etc")[0] == 2 and clean("")[0] == 2 and clean("20260101-000000-aaaa/..")[0] == 2)
with open(os.path.join(fanout.root(ENV), "20260101-000000-bbbb", "run.json"), "w") as handle:
    handle.write("{ damaged")
check("fanout clean: a record that cannot be read removes nothing (exit 3)",
      clean("20260101-000000-bbbb", discard=True)[0] == 3 and os.path.isdir(foreign["lanes"][0]["worktree"]))

# an edited record cannot make clean remove a directory, even an empty one
RUN_E = "20260101-000000-9999"
dir_e, doc_e = new_run(REPO, BASE, RUN_E, ["one"])
bystander = os.path.join(TMP, "bystander")
os.makedirs(bystander)
rewrite(dir_e, lambda doc: doc["lanes"].append({"id": "ghost", "kind": "claude", "created": False,
                                                 "worktree": os.path.join(bystander, "ghost"), "exit": None}))
code, lines = clean(RUN_E)
check("fanout clean: an empty directory an edited record points next to is left in place",
      code == 0 and os.path.isdir(bystander) and not os.path.exists(dir_e), "%s %s" % (code, lines))

# a run never takes over the record of another one
taken = "20260101-000000-7777"
os.makedirs(os.path.join(fanout.root(ENV), taken))
ids = iter([taken, taken, "20260101-000000-8888"])
real_id = fanout.new_run_id
fanout.new_run_id = lambda now=None: next(ids)
tasks_file = os.path.join(TMP, "tasks.json")
with open(tasks_file, "w") as handle:
    json.dump({"tasks": [{"id": "one", "prompt": "x", "kind": "claude-glm"}]}, handle)
import kinds  # noqa: E402
try:
    code, doc = fanout.execute(kinds.load(), fanout.parse_run(["--tasks", tasks_file, "--failover", "0"]), dict(ENV), cwd=REPO)
finally:
    fanout.new_run_id = real_id
check("fanout: a run id already on record is never reused (the run takes the next free one)",
      doc["run_id"] == "20260101-000000-8888" and os.listdir(os.path.join(fanout.root(ENV), taken)) == [], str(doc.get("run_id")))
clean("20260101-000000-8888")

# --worktrees DIR: the lanes live outside the state directory and are still the run's
RUN_W = "20260101-000000-abab"
trees = os.path.join(TMP, "trees")
dir_w, doc_w = new_run(REPO, BASE, RUN_W, ["one"], trees=trees)
check("fanout own: a lane under --worktrees DIR/<run id>/<id> is recognised",
      fanout.own_worktree(ENV, REPO, RUN_W, doc_w["lanes"][0]) is None, str(fanout.own_worktree(ENV, REPO, RUN_W, doc_w["lanes"][0])))
code, lines = clean(RUN_W)
check("fanout clean: ... and cleaned, leaving DIR itself in place",
      code == 0 and not os.path.exists(os.path.join(trees, RUN_W)) and os.path.isdir(trees), "%s %s" % (code, lines))


# ------------------------------------------------------- --branch-prefix and clean

check("prefix: valid prefixes are accepted", all(fanout.valid_prefix(p) for p in ("dwp", "dwp/PLAN_014", "a.b/c-d_e")))
check("prefix: what git or a path would misread is refused",
      not any(fanout.valid_prefix(p) for p in ("", "/dwp", "dwp/", "dwp//x", "dwp/../x", "-x", "dwp/.x", "x.lock", "a/b.", "a b", "a~b",
                                                "a^b", "a:b", "x" * 101, None)))
check("prefix: a lane's branch is <prefix>/<id>, else ak/<run>/<id>",
      fanout.branch_name("R", "one", "dwp/P") == "dwp/P/one" and fanout.branch_name("R", "one") == "ak/R/one")


def new_prefixed_run(repo, base, run_id, ids, prefix):
    directory, doc = new_run(repo, base, run_id, [], status="finished")
    lanes = []
    for tid in ids:
        tree = os.path.join(directory, "wt", tid)
        os.makedirs(os.path.dirname(tree), exist_ok=True)
        assert g(repo, "worktree", "add", "-q", "-b", "%s/%s" % (prefix, tid), tree, base)[0] == 0
        lanes.append({"id": tid, "kind": "claude", "branch": "%s/%s" % (prefix, tid), "worktree": tree,
                      "log": os.path.join(directory, tid + ".log"), "created": True, "exit": 0})
    rewrite(directory, lambda d: d.update(lanes=lanes, branch_prefix=prefix))
    return directory, dict(doc, lanes=lanes, branch_prefix=prefix)


RUN_P = "20260101-000000-5555"
dir_p, doc_p = new_prefixed_run(REPO, BASE, RUN_P, ["one", "two"], "dwp/PLAN_X")
code, lines = clean(RUN_P)
check("prefix clean: lanes on <prefix>/<id> are cleaned, worktree and branch",
      code == 0 and g(REPO, "branch", "--list", "dwp/PLAN_X/*")[1] == "" and not os.path.exists(dir_p), "%s %s" % (code, lines))

# an edited prefix can never reach a branch the run did not make
g(REPO, "branch", "keep/one", BASE)                         # the user's own branch, fully merged
RUN_Q = "20260101-000000-6666"
dir_q, doc_q = new_prefixed_run(REPO, BASE, RUN_Q, ["one"], "dwp/PLAN_Y")
rewrite(dir_q, lambda d: d.update(branch_prefix="keep"))
code, lines = clean(RUN_Q, discard=True)
check("prefix clean: a record whose prefix was edited to name another branch keeps that lane (the worktree is not on it)",
      code == 1 and any(line.startswith("kept") and "is not on branch keep/one" in line for line in lines)
      and g(REPO, "rev-parse", "-q", "--verify", "refs/heads/keep/one")[0] == 0, "%s %s" % (code, lines))
rewrite(dir_q, lambda d: d.update(branch_prefix="dwp/PLAN_Y"))
g(REPO, "worktree", "remove", "--force", doc_q["lanes"][0]["worktree"])
rewrite(dir_q, lambda d: d.update(branch_prefix="keep"))
code, lines = clean(RUN_Q, discard=True)
check("prefix clean: with the worktree gone, a prefixed branch is never deleted (it cannot be proven the run's)",
      code == 0 and g(REPO, "rev-parse", "-q", "--verify", "refs/heads/keep/one")[0] == 0
      and any("left" in line and "cannot be proven" in line for line in lines), "%s %s" % (code, lines))
check("prefix clean: ... and the run's own branch stays too (not proven either); the user deletes it by name",
      g(REPO, "rev-parse", "-q", "--verify", "refs/heads/dwp/PLAN_Y/one")[0] == 0)
g(REPO, "branch", "-D", "dwp/PLAN_Y/one")
RUN_B = "20260101-000000-4444"
dir_b, doc_b = new_prefixed_run(REPO, BASE, RUN_B, ["one"], "dwp/PLAN_Z")
rewrite(dir_b, lambda d: d.update(branch_prefix="../../x"))
code, lines = clean(RUN_B, discard=True)
check("prefix clean: a prefix that is not one keeps the lane", code == 1 and any("not one" in line for line in lines), str(lines))
rewrite(dir_b, lambda d: d.update(branch_prefix="dwp/PLAN_Z"))
check("prefix clean: restored, it cleans", clean(RUN_B)[0] == 0)
g(REPO, "branch", "-D", "keep/one")

# per-task timeout and exclude reach the lane's argv
import kinds  # noqa: E402
tasks_file = os.path.join(TMP, "per-task.json")
with open(tasks_file, "w") as handle:
    json.dump({"tasks": [{"id": "a", "prompt": "x", "kind": "claude", "timeout": 90, "exclude": ["@work", "@1"]},
                         {"id": "b", "prompt": "y", "kind": "claude"}]}, handle)
tasks = fanout.read_tasks(tasks_file, kinds.load(), None, [])
check("per-task: timeout and exclude are read and normalised",
      tasks[0]["timeout"] == 90 and tasks[0]["exclude"] == ["@work", "@default"] and tasks[1]["timeout"] is None and tasks[1]["exclude"] == [],
      str(tasks))


class PerTaskRun(object):
    owner, spent = "fanout:x", []
    opts = {"failover": 1, "fallback": [], "timeout": "600", "ask": False, "trust_cwd": False}


argv_a = fanout.run_argv(PerTaskRun, {"kind": "claude", "worktree": "/w/a", "prompt": "x", "timeout": 90, "exclude": ["@work"]})
argv_b = fanout.run_argv(PerTaskRun, {"kind": "claude", "worktree": "/w/b", "prompt": "y", "timeout": None, "exclude": []})
check("per-task: a task's timeout wins over --timeout; its excludes are added",
      argv_a[argv_a.index("--timeout") + 1] == "90" and "@work" in argv_a and argv_b[argv_b.index("--timeout") + 1] == "600",
      "%s | %s" % (argv_a, argv_b))
for label, task in (("a timeout of 0", {"timeout": 0}), ("a timeout that is text", {"timeout": "90"}), ("a timeout of true", {"timeout": True}),
                    ("an exclude that is not a list", {"exclude": "@work"}), ("an exclude without @", {"exclude": ["work"]}),
                    ("an exclude that is not a profile name", {"exclude": ["@bad/name"]})):
    with open(tasks_file, "w") as handle:
        json.dump({"tasks": [dict({"id": "a", "prompt": "x", "kind": "claude"}, **task)]}, handle)
    try:
        fanout.read_tasks(tasks_file, kinds.load(), None, [])
        refused = False
    except AkError as exc:
        refused = exc.code == 2
    check("per-task: %s is a usage error" % label, refused)

if FAILS:
    sys.exit(1)
