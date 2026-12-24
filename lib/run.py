"""`ak run` — one prompt, non-interactively, then exit (interface 1).

    ak run <kind> [@profile] [--cwd DIR] [--timeout SECONDS]
           [--output-format text|json] [--auto] [--resume ID] [--image FILE]...
           [--prompt-file FILE] [--with <the CLI's own options>] -- "<prompt>"
    ak <kind> [@profile] --headless [the same options] -- "<prompt>"
    ak run <kind> --pick [--failover N] [--fallback KIND,KIND] [--owner ADDR] ... -- "<prompt>"
           (the account is ak pick's choice; see "--pick and failover" below)

The per-CLI command line is data (providers.toml [clis.<cli>.run]):
    claude    claude -p "<prompt>" [--output-format json]
    codex     codex exec [--json] -C <cwd> "<prompt>"
    cursor    agent -p "<prompt>" [--output-format json] --trust
    opencode  opencode run [--format json] "<prompt>"
    pi        pi -p "<prompt>" [--mode json]
    cline     cline "<prompt>" [--json] -c <cwd> [-t <timeout>]
    grok      grok -p "<prompt>" [--output-format json] --cwd <cwd>
    antigravity  agy -p "<prompt>" [--output-format json]
Provider kinds add their arguments; --auto (or AGENTKIT_PERMISSIONS=auto)
adds the CLI's autonomy flag for this run only.

Exit codes: 0 the agent finished and reported success; 1 it finished and
reported failure; 2 usage; 3 CLI not installed, not logged in, key or
profile missing; 4 timeout (process tree killed); 5 cancelled (SIGTERM or
SIGINT received; process tree killed); >= 64 kit internal error.

With --output-format json, stdout is exactly one JSON object — also when
the run never started — and the CLI's own output (its transcript) goes to
stderr:
    {"interface":1,"kind","profile","cwd","exit","duration_s",
     "result_text","cli_exit","truncated"}            (+ "error" on failure
                                                        to start)
"""

import collections
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time

import common
import launch
import profiles
import state
import trust
from common import (AkError, EXIT_AGENT_FAILED, EXIT_CANCELLED, EXIT_INTERNAL, EXIT_NOT_READY, EXIT_OK,
                    EXIT_TIMEOUT, EXIT_USAGE)

RESULT_CAP = 64 * 1024          # result_text is cut at this many characters
CAPTURE_CAP = 8 * 1024 * 1024   # bytes of CLI stdout kept for extraction
KILL_GRACE = 3.0                # seconds between SIGTERM and SIGKILL

USAGE = ('usage: ak run <kind> [@profile] [--cwd DIR] [--timeout SECONDS] '
         '[--output-format text|json] [--ask | --auto] [--trust-cwd] [--model NAME | --class C] '
         '[--resume ID] [--image FILE]... [--prompt-file FILE] [--with CLI-OPTIONS...] -- "<prompt>"\n'
         '       ak run <kind> --pick [--failover N] [--fallback KIND,KIND] [--owner ADDR] [--exclude @profile]... [--only @a,@b] '
         '[the same options] -- "<prompt>"')
MAX_FAILOVER = 3


class Options(object):
    def __init__(self):
        self.kind = None
        self.profile_token = None
        self.cwd = None
        self.timeout = None
        self.fmt = "text"
        self.auto = False
        self.ask = False
        self.trust_cwd = False
        self.prompt = None
        self.pick = False       # --pick: the account is ak pick's choice, not a named profile
        self.failover = 0       # --failover N: up to N further attempts on another account
        self.fallback = []      # --fallback K,K: further kinds, in priority order
        self.owner = None       # --owner ADDR: hold a lease on the account while an attempt runs
        self.exclude = []       # --exclude @profile: an account the choice leaves out (repeatable)
        self.only = None        # --only @a,@b: the pool the choice keeps to (else AGENTKIT_POOL)
        self.model = None       # --model NAME (headless: only for a CLI with a declared model_flag)
        self.klass = None       # --class reasoning|execution: the model policy's model for it (lib/models.py)
        self.models = {}        # kind -> the model each attempt of that kind passes (None: the CLI's default)
        self.run_id = None      # the fan-out run this is a lane of (AGENTKIT_FANOUT_RUN), for ak ps --all
        self.record = None      # this process's session record, removed when the run ends
        self.resume = None      # --resume ID: continue that session of the CLI, headless
        self.images = []        # --image FILE: attached to the prompt (a CLI that declares run.image)
        self.prompt_file = None  # --prompt-file FILE: the prompt, instead of the words after --
        self.extra = []         # --with ...: the CLI's own options, passed as given
        self.sink = None        # where the CLI's stdout goes while captured (default: our stderr)
        self.private = False    # a media job: never moves on once an agent started, never marks its directory trusted
        self.cancelled = None   # a callable: was the caller told to stop before the CLI started
        self.errsink = None     # the CLI's stderr, when not ours (ak media keeps it in the job)


def parse(args, env):
    opts = Options()
    if not args or args[0].startswith("-"):
        raise AkError(USAGE, EXIT_USAGE)
    opts.kind = args[0]
    i = 1
    n = len(args)
    seen_dashdash = False
    given = []          # options that only make sense with --pick
    while i < n:
        tok = args[i]
        if tok == "--":
            seen_dashdash = True
            i += 1
            break
        if tok.startswith("@") and opts.profile_token is None and i == 1:
            opts.profile_token = tok
        elif tok == "--auto":
            opts.auto = True
        elif tok == "--ask":
            opts.ask = True
        elif tok == "--trust-cwd":
            opts.trust_cwd = True
        elif tok == "--pick":
            opts.pick = True
        elif tok == "--with":
            # Everything up to `--` belongs to the CLI: its own options, untouched.
            rest = args[i + 1:]
            if "--" not in rest or rest.index("--") == 0:
                raise AkError("--with takes the CLI's own options, then -- and the prompt, "
                              "e.g. --with --effort high -- \"<prompt>\"", EXIT_USAGE)
            opts.extra = rest[:rest.index("--")]
            i += len(opts.extra)
        elif tok in ("--cwd", "--timeout", "--output-format", "--failover", "--fallback", "--owner", "--exclude", "--only",
                     "--model", "--class", "--resume", "--image", "--prompt-file"):
            if i + 1 >= n:
                raise AkError("%s needs a value. %s" % (tok, USAGE), EXIT_USAGE)
            value = args[i + 1]
            i += 1
            if tok == "--cwd":
                opts.cwd = value
            elif tok == "--resume":
                if not SESSION_ID.match(value):
                    raise AkError("--resume takes the session_id of an earlier run, got '%s'" % value, EXIT_USAGE)
                opts.resume = value
            elif tok == "--image":
                opts.images.append(existing_file(value, "--image"))
            elif tok == "--prompt-file":
                opts.prompt_file = existing_file(value, "--prompt-file")
            elif tok == "--failover":
                if not value.isdigit() or int(value) > MAX_FAILOVER:
                    raise AkError("--failover takes a number of further attempts from 0 to %d, got '%s'"
                                  % (MAX_FAILOVER, value), EXIT_USAGE)
                opts.failover = int(value)
                given.append(tok)
            elif tok == "--fallback":
                opts.fallback = [k for k in value.split(",") if k]
                if not opts.fallback:
                    raise AkError("--fallback takes kinds separated by commas, e.g. --fallback codex,grok", EXIT_USAGE)
                given.append(tok)
            elif tok in ("--model", "--class"):
                if not value or value.startswith("-"):
                    raise AkError("%s needs a value. %s" % (tok, USAGE), EXIT_USAGE)
                if tok == "--model":
                    opts.model = value
                else:
                    import models
                    opts.klass = models.check_class(value)
            elif tok == "--only":
                import pick
                try:
                    pool = pick.parse_pool(value, "--only")
                except AkError as exc:
                    raise AkError(str(exc), EXIT_USAGE)
                opts.only = pool if opts.only is None else opts.only + [p for p in pool if p not in opts.only]
                given.append(tok)
            elif tok == "--exclude":
                if not value.startswith("@"):
                    raise AkError("--exclude takes an @profile, got '%s'" % value, EXIT_USAGE)
                try:
                    label = profiles.label(profiles.normalize(value[1:]))
                except AkError as exc:
                    raise AkError(str(exc), EXIT_USAGE)
                if label not in opts.exclude:
                    opts.exclude.append(label)
                given.append(tok)
            elif tok == "--owner":
                import lease
                try:
                    opts.owner = lease.check_owner(value)
                except AkError as exc:
                    raise AkError(str(exc), EXIT_USAGE)
                given.append(tok)
            elif tok == "--timeout":
                try:
                    opts.timeout = float(value)
                except ValueError:
                    opts.timeout = -1
                if opts.timeout < 0 or not math.isfinite(opts.timeout):
                    raise AkError("--timeout takes a number of seconds (0 = none), got '%s'" % value, EXIT_USAGE)
                if opts.timeout == 0:
                    opts.timeout = None
            else:
                if value not in ("text", "json"):
                    raise AkError("--output-format is text or json, got '%s'" % value, EXIT_USAGE)
                opts.fmt = value
        else:
            raise AkError("unknown option '%s'. %s" % (tok, USAGE), EXIT_USAGE)
        i += 1
    if opts.auto and opts.ask:
        raise AkError("--ask and --auto contradict each other; pass one", EXIT_USAGE)
    if opts.pick and opts.profile_token is not None:
        raise AkError("--pick chooses the account; pass it or %s, not both" % opts.profile_token, EXIT_USAGE)
    if given and not opts.pick:
        raise AkError("%s needs --pick (a named @profile is one account: there is nothing to move to)" % given[0],
                      EXIT_USAGE)
    if opts.pick and opts.resume:
        raise AkError("--resume continues a session of one account; name that @profile instead of --pick", EXIT_USAGE)
    prompt = read_prompt(args[i:] if seen_dashdash else None, opts.prompt_file, USAGE)
    if not prompt.strip():
        raise AkError("the prompt is empty. %s" % USAGE, EXIT_USAGE)
    if prompt.lstrip().startswith("-"):
        # Several CLIs take the prompt as a bare positional: a prompt that
        # looks like an option would be read as one (even an autonomy flag).
        raise AkError("a prompt cannot start with '-' (a CLI would read it as an option); "
                      "start it with a word", EXIT_USAGE)
    opts.prompt = prompt
    # --pick names the account itself: an inherited AGENTKIT_PROFILE does not pin it.
    if not opts.pick and opts.profile_token is None and env.get("AGENTKIT_PROFILE"):
        token = env["AGENTKIT_PROFILE"]
        opts.profile_token = token if token.startswith("@") else "@" + token
    return opts


SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def existing_file(value, flag):
    path = os.path.abspath(os.path.expanduser(value))
    if not os.path.isfile(path):
        raise AkError("%s %s is not a file" % (flag, value), EXIT_USAGE)
    return path


def read_prompt(words, prompt_file, usage):
    """The prompt: the words after `--` (None without a `--`), `-` for
    stdin, or --prompt-file. Exactly one source."""
    if prompt_file:
        if words:
            raise AkError("--prompt-file is the prompt; leave the words after -- out", EXIT_USAGE)
        try:
            with open(prompt_file, encoding="utf-8") as handle:
                return handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise AkError("--prompt-file %s cannot be read as UTF-8 text (%s)"
                          % (prompt_file, exc.__class__.__name__), EXIT_USAGE)
    if words is None:
        raise AkError("the prompt goes after --. %s" % usage, EXIT_USAGE)
    return sys.stdin.read() if words == ["-"] else " ".join(words)


# ------------------------------------------------------------ extraction

def _json_lines(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def _text_of_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    return ""


def extract(extractor, stdout):
    """(result_text, reported_error) from a CLI's JSON output; falls back to
    the raw text when the shape is not recognised."""
    events = _json_lines(stdout)
    text = None
    error = False
    if extractor == "json-result":
        try:
            whole = json.loads(stdout)
            if isinstance(whole, dict):
                events = [whole]
            elif isinstance(whole, list):
                # Qwen Code: one array of every message, the result last.
                events = [ev for ev in whole if isinstance(ev, dict)]
        except ValueError:
            pass
        for ev in events:
            if "result" in ev and isinstance(ev["result"], str):
                text = ev["result"]
                error = bool(ev.get("is_error")) or ev.get("subtype", "success") not in ("success",)
            elif isinstance(ev.get("text"), str) and isinstance(ev.get("sessionId"), str):
                text = ev["text"]           # Grok since 1.0.77: one object {text, sessionId, usage, ...}
    elif extractor == "antigravity-json":
        # agy -p --output-format json: one object {conversation_id, status,
        # response, error?}; status is SUCCESS or a failure state.
        try:
            whole = json.loads(stdout)
        except ValueError:
            whole = None
        if isinstance(whole, dict):
            if isinstance(whole.get("response"), str):
                text = whole["response"]
            elif isinstance(whole.get("error"), str):
                text = whole["error"]
            error = whole.get("status", "SUCCESS") != "SUCCESS" or bool(whole.get("error"))
    elif extractor == "codex-jsonl":
        for ev in events:
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text", "")
            if ev.get("type") in ("turn.failed", "error"):
                error = True
    elif extractor == "opencode-jsonl":
        for ev in events:
            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            if ev.get("type") == "text" and isinstance(part.get("text"), str):
                text = part["text"]
            if ev.get("type") == "error":
                error = True
    elif extractor == "pi-jsonl":
        for ev in events:
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            if msg.get("role") == "assistant":
                found = _text_of_content(msg.get("content"))
                if found:
                    text = found
                if msg.get("stopReason") == "error" or msg.get("errorMessage"):
                    error = True
    elif extractor == "cline-jsonl":
        last_say = None
        for ev in events:
            if ev.get("type") == "say" and isinstance(ev.get("text"), str):
                if ev.get("say") == "completion_result":
                    text = ev["text"]
                elif ev.get("say") == "error":
                    error = True
                last_say = ev["text"]
        if text is None:
            text = last_say
    if text is None:
        text = stdout.strip()
    return text, error


# -------------------------------------------------------------- running

def _kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.call(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.time() + KILL_GRACE
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # the group may outlive its leader
    except OSError:
        pass


def session_of(field, stdout):
    """The CLI's own session id in its JSON output (providers.toml
    `run.session`), for a later --resume; None when it reported none."""
    if not field:
        return None
    try:
        whole = json.loads(stdout)
        docs = whole if isinstance(whole, list) else [whole]
    except ValueError:
        docs = _json_lines(stdout)
    for doc in docs:
        value = doc.get(field) if isinstance(doc, dict) else None
        if isinstance(value, str) and SESSION_ID.match(value):
            return value
    return None


def _pump(stream, sink, keep):
    """Copy the CLI's stdout to `sink` (our stdout or stderr) and keep the
    tail for extraction."""
    total = 0
    for chunk in iter(lambda: stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536), b""):
        sink.write(chunk)
        sink.flush()
        if keep is not None:
            keep.append(chunk)
            total += len(chunk)
            while total > CAPTURE_CAP and len(keep) > 1:
                total -= len(keep.popleft())
                keep.overflow = True


class _Tail(collections.deque):
    overflow = False


def execute(prep, argv, opts, cwd):
    """Run argv; returns (exit_code, cli_exit, stdout_text, overflow)."""
    # JSON: the CLI's stdout is captured for extraction and copied to stderr
    # (its transcript); text: the CLI writes to our stdout directly.
    capture = opts.fmt == "json"
    keep = _Tail() if capture else None
    popen_kw = {}
    if os.name == "nt":
        popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kw["start_new_session"] = True
    sys.stdout.flush()
    sys.stderr.flush()
    argv = common.windows_argv(argv, prep.env)
    state = {"reason": None, "proc": None}

    def on_signal(signum, _frame):
        state["reason"] = "cancelled"
        if state["proc"] is not None:
            _kill_tree(state["proc"])

    # Handlers first: a SIGTERM that lands while the child is being created
    # must still cancel it, never leave it running unattended.
    old = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old[sig] = signal.signal(sig, on_signal)
        except (ValueError, OSError):
            pass
    pump = None
    try:
        if opts.cancelled and opts.cancelled():
            raise AkError("cancelled before the run started", EXIT_CANCELLED)
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=prep.env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE if capture else None, stderr=opts.errsink, **popen_kw)
        except OSError as exc:
            raise AkError("%s failed to start: %s" % (argv[0], exc.strerror), EXIT_NOT_READY)
        state["proc"] = proc
        if state["reason"] == "cancelled":
            _kill_tree(proc)
        if capture:
            pump = threading.Thread(target=_pump, args=(proc.stdout, opts.sink or sys.stderr.buffer, keep))
            pump.daemon = True
            pump.start()
        deadline = time.time() + opts.timeout if opts.timeout else None
        while True:
            try:
                proc.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if deadline is not None and time.time() >= deadline and state["reason"] is None:
                    state["reason"] = "timeout"
                    _kill_tree(proc)
        # The run is over: nothing it started may outlive it.
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
    reason = state
    if pump is not None:
        pump.join(timeout=5)
    stdout_text = b"".join(keep).decode("utf-8", "replace") if keep is not None else ""
    cli_exit = proc.returncode
    if reason["reason"] == "timeout":
        return EXIT_TIMEOUT, cli_exit, stdout_text, bool(keep is not None and keep.overflow)
    if reason["reason"] == "cancelled":
        return EXIT_CANCELLED, cli_exit, stdout_text, bool(keep is not None and keep.overflow)
    code = EXIT_OK if cli_exit == 0 else EXIT_AGENT_FAILED
    return code, cli_exit, stdout_text, bool(keep is not None and keep.overflow)


def build_argv(prep, opts, cwd):
    cli = prep.kind.cli
    run = cli["run"]
    ctx = prep.ctx
    ctx.specials.update({"prompt": opts.prompt, "cwd": cwd,
                         "seconds": ("%d" % max(1, int(opts.timeout + 0.999))) if opts.timeout else ""})
    segments = {
        "provider": ctx.expand_list(prep.kind.data.get("args", [])) + launch.context_args(prep, cwd),
        "json": list(run["json"]) if opts.fmt == "json" else [],
        "auto": launch.posture_args(cli, prep.auto, run, rest=opts.extra),
        "timeout": ctx.expand_list(run.get("timeout", [])) if opts.timeout else [],
    }
    template = run["argv"]
    if opts.resume:
        if "resume" not in run:
            raise AkError("ak run cannot resume a %s session (no run.resume in providers.toml)" % cli["name"], EXIT_USAGE)
        ctx.specials["id"] = opts.resume
        template = run["resume"]
    # The caller's own options go right after the subcommand (`exec`, `run`),
    # before everything ak adds: an option that takes several values then
    # ends at ak's next option and never swallows the prompt.
    lead = 0
    while lead < len(template) and not template[lead].startswith(("-", "{")):
        lead += 1
    images = []
    for path in opts.images:
        ctx.specials["file"] = path
        images += ctx.expand_list(run["image"])
    if template[lead] == "{prompt}":        # Cline: the prompt is a bare word up front; options go after it
        lead += 1
    return [prep.exe] + ctx.expand_list(template[:lead], segments) + images + opts.extra + ctx.expand_list(template[lead:], segments)


def check_native(cli, opts, auto):
    """Refuse, before anything starts, what this CLI cannot take or ak owns."""
    if opts.images and "image" not in cli["run"]:
        raise AkError("%s takes no image attachment headless (no run.image in providers.toml); "
                      "name the file's path in the prompt instead" % cli["name"], EXIT_USAGE)
    if opts.images and opts.resume:
        raise AkError("--image starts a new session; with --resume, name the file's path in the prompt", EXIT_USAGE)
    # A CLI without a declared model flag takes its model here: a policy that
    # restricts it has already refused the run (models.resolve).
    owned = dict((f, "--model or --class, before --with") for f in ("--model", cli["model_flag"])) if "model_flag" in cli else {}
    for flag in cli["run"]["json"][:1] + ["--output-format"]:
        owned[flag] = "--output-format, before --with"
    for flag in ("--pick", "--timeout", "--cwd", "--resume", "--image", "--prompt-file", "--ask", "--auto"):
        owned[flag] = "%s, before --with" % flag
    for flag in cli["run"].get("own", []):
        owned[flag] = "options (--resume, --cwd, --image, --timeout), before --with"
    for args in cli.get("session", {}).values():
        for flag in args if isinstance(args, list) else []:
            if flag.startswith("-"):
                owned[flag.partition("=")[0]] = "--resume, before --with"
    if opts.extra and not opts.extra[0].startswith(("-", "@")):
        raise AkError("--with takes the CLI's options; '%s' is a command or a word. Another command of the CLI: "
                      "ak profiles run %s @profile -- ..." % (opts.extra[0], cli["name"].lower().split()[0]), EXIT_USAGE)
    for tok in opts.extra:
        name = launch._normal(cli, tok).partition("=")[0]
        short = tok[:2] if len(tok) > 2 and tok[0] == "-" and tok[1] != "-" else None
        hit = name if name in owned else (short if short in owned else None)
        if hit:
            raise AkError("--with %s: use ak's own %s" % (tok, owned[hit]), EXIT_USAGE)
    launch.refuse_posture_override(cli, auto, opts.extra)


def envelope(opts, kind, profile, cwd, code, duration, result_text, cli_exit, truncated, error=None, tokens=None, session=None):
    out = {
        "interface": common.INTERFACE,
        "kind": kind,
        "profile": profile,
        "cwd": cwd,
        "exit": code,
        "duration_s": round(duration, 3),
        "result_text": result_text,
        "cli_exit": cli_exit,
        "truncated": truncated,
    }
    if tokens is not None:
        out["tokens"] = tokens
        out["session_id"] = session
    if error:
        out["error"] = error
    return out


def _walk(doc, path):
    """A dotted path's integer value in a parsed JSON document, or None —
    a missing field stays missing, and a negative or non-integer value is
    garbage, not a count: token counts are reported, never computed."""
    cur = doc
    for part in str(path).split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    if isinstance(cur, bool) or not isinstance(cur, int) or cur < 0:
        return None
    return cur


def _tokens_from(spec, stdout_text):
    """The run's token counts from the CLI's own JSON output, per the
    providers.toml `run.tokens` table: reported values only — a field the
    CLI does not report stays null, and nothing is ever imputed or summed
    by ak. Declared event semantics: for a `jsonl` table, the LAST event
    of the recorded type carries the usage ak reports (a repeated terminal
    report is a snapshot, and ak never adds snapshots together)."""
    fields = {"input": None, "output": None, "cache_read": None, "cache_write": None, "total": None}
    if not spec:
        return fields
    mode = spec.get("mode", "json")
    docs = []
    if mode == "json":
        try:
            docs = [json.loads(stdout_text)]
        except (ValueError, TypeError, RecursionError):
            return fields
    elif mode == "jsonl":
        for line in (stdout_text or "").splitlines():
            try:
                docs.append(json.loads(line))
            except (ValueError, RecursionError):
                continue
    else:
        return fields
    if mode == "json":
        doc = docs[0] if docs else None
        if isinstance(doc, list):
            # One array of messages (Qwen Code): the LAST element of the
            # recorded type carries the usage, as for jsonl.
            found = None
            for d in doc:
                if isinstance(d, dict) and d.get("type") == spec.get("event"):
                    found = d
            doc = found
    else:  # jsonl: the LAST event of the recorded type carries the reported usage
        event = spec.get("event")
        doc = None
        for d in docs:
            if isinstance(d, dict) and d.get("type") == event:
                doc = d
    if not isinstance(doc, dict):
        return fields
    for field in fields:
        path = spec.get(field)
        if path:
            fields[field] = _walk(doc, path)
    return fields


def _early_format(args):
    """The requested format, known even when parsing fails later: a caller
    that asked for JSON gets a JSON envelope for every outcome."""
    for i, tok in enumerate(args):
        if tok == "--":
            break
        if tok == "--output-format" and i + 1 < len(args) and args[i + 1] == "json":
            return "json"
    return "text"


def _attempt(model, opts, env, cwd, kind_name, profile_token, seen):
    """One run of the prompt on one account: (code, cli_exit, result_text,
    truncated, tokens). `seen["profile"]` holds the profile's label as soon
    as it is known. Raises AkError when the run never started."""
    fmt = opts.fmt
    head = launch.Head()
    head.profile_token = profile_token
    head.auto = opts.auto
    head.ask = opts.ask
    check_native(model.kind(kind_name).cli, opts, launch.resolve_auto(opts.auto, opts.ask, env))
    prep = launch.prepare(model, kind_name, head, env, purpose="run")
    profile_label = seen["profile"] = profiles.label(prep.profile)
    login = profiles.login_state(model, prep.kind.cli_name, prep.profile, prep.env) \
        if not prep.kind.key_var else True
    if login is False:
        command = prep.kind.cli.get("login", {}).get("command")
        if command and prep.profile:
            how = "ak profiles run %s %s -- %s" % (prep.kind.cli_name, profile_label, command)
        elif command:
            how = command
        else:
            how = "ak %s%s (it asks you to log in)" % (prep.kind.name, " " + profile_label if prep.profile else "")
        raise AkError("%s is not logged in for %s. Log in once with: %s"
                      % (prep.kind.cli["name"], profile_label, how), EXIT_NOT_READY)
    if not opts.private and trust.requested(opts.trust_cwd, env):
        trust.mark(prep, cwd)
    launch.finish_env(model, prep)
    argv = build_argv(prep, opts, cwd)
    chosen = opts.models.get(kind_name)
    if chosen is not None:
        # The model flag goes first, as a global option of the CLI (claude --model, codex -m);
        # models.resolve only lets a headless model through for a CLI that declares its flag.
        argv = [argv[0], prep.kind.cli["model_flag"], chosen] + argv[1:]
    if prep.kind.data.get("pre"):
        launch.run_pre(prep)
    import sessions
    path = sessions.record_run(env, prep.kind, prep.profile, prep.auto, cwd, opts.run_id, opts.owner)
    opts.record = path or opts.record
    code, cli_exit, stdout_text, overflow = execute(prep, argv, opts, cwd)
    seen["session"] = session_of(prep.kind.cli["run"].get("session"), stdout_text) if fmt == "json" else None
    result_text, reported_error = "", False
    if fmt == "json":
        result_text, reported_error = extract(prep.kind.cli["run"]["result"], stdout_text)
        if code == EXIT_OK and reported_error:
            code = EXIT_AGENT_FAILED
    truncated = overflow or len(result_text) > RESULT_CAP
    result_text = result_text[:RESULT_CAP]
    tokens = None
    if fmt == "json":
        tokens = _tokens_from(prep.kind.cli["run"].get("tokens"), stdout_text)
        if any(v is not None for v in tokens.values()):
            # Filed under the account `ak usage` shows: a provider kind's
            # run (claude-glm, codex-azure, …) is the provider key's usage,
            # not the CLI subscription's.
            state.tokens_add(env, state.account_cli(prep.kind.cli_name, prep.kind.provider_name),
                             profile_label, tokens, time.time())
    return code, cli_exit, result_text, truncated, tokens


# ------------------------------------------------- --pick and failover
# `ak run <kind> --pick` runs on the account ak pick names. With
# --failover N it moves to the next account (then the next --fallback kind)
# when an attempt hits one of two triggers, and nothing else:
#   1. it never started (exit 3: CLI missing, not logged in, key or profile
#      missing, account leased to someone else);
#   2. it ended with exit 1 or 4 and a fresh reading of that account's usage
#      shows no room left in a governing window, or the vendor rate limiting.
# The reading is the vendor's number: the agent's words are never matched.
# An attempt that started may have written files, so a further attempt runs
# only when --cwd is a git work tree whose HEAD and status are what they were
# before it. ak run never resets, stashes or cleans anything.

REASON_NOT_READY = "not ready"
REASON_SPENT = "account spent"
STOP_NONE_LEFT = "no account left"
STOP_LIMIT = "limit reached"
STOP_CWD = "cwd changed"
GIT_TIMEOUT = 30


def workspace(cwd, env):
    """(HEAD, status) of the git work tree holding `cwd`, or None when cwd
    is not inside one or there is no git. Read-only: no index refresh."""
    git = common.which("git", env)
    if not git:
        return None
    quiet = {"PATH": env.get("PATH", ""), "HOME": env.get("HOME", ""), "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"}

    def ask(*args):
        try:
            proc = subprocess.run([git, "-C", cwd] + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=quiet, timeout=GIT_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None

    if (ask("rev-parse", "--is-inside-work-tree") or b"").strip() != b"true":
        return None
    status = ask("status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None:
        return None
    return (ask("rev-parse", "-q", "--verify", "HEAD") or b"").strip(), status


def _spent(model, env, kind_name, profile):
    """True when a fresh (uncached) reading of the account shows a governing
    window with no room left, or the vendor answering 'rate limited'."""
    import pick
    import usage
    try:
        rows = usage.filter_rows(model, usage.enumerate_rows(model, env), kind_name, profile)
        row = usage.account_row(model, rows, kind_name, "capacity") if rows else None
        if row is None:
            return False
        now = time.time()
        reading = usage.fetch_cached([row], env, None, now, 0)[0]
        if reading["status"] == "rate_limited":
            return True
        if reading["status"] != "ok":
            return False
        clean = {k: v for k, v in reading.items() if not k.startswith("_")}
        room = pick.evaluate(clean, None, 0, (), now)["headroom_pct"]     # no reserve: spent means used up
        return room is not None and room <= 0
    except AkError:
        return False


def _next_account(model, env, order, excluded, owner, only=None):
    """(kind, candidate, soonest reset) of the next account to try: ak pick's
    own choice for the first kind of `order` that still has one."""
    import pick
    soonest = None
    for kind_name in order:
        args = [kind_name]
        for label in excluded[kind_name]:
            args += ["--exclude", label]
        if owner:
            args += ["--owner", owner]
        if only:
            args += ["--only", ",".join(only)]
        selected = pick.select(model, pick.parse_args(args), env, time.time())
        if selected is None:
            continue
        chosen, _candidates, reset = selected
        if chosen:
            return kind_name, chosen[0], None
        if reset and (soonest is None or reset < soonest):
            soonest = reset
    return None, None, soonest


def _hold(model, env, kind_name, profile, opts):
    """Lease the account to --owner for this attempt; the account tuple to
    release. An account someone else holds is 'not ready', like a missing login."""
    import lease
    account = lease.resolve_account(model, env, kind_name, profile)
    ttl = lease.DEFAULT_TTL if not opts.timeout else int(min(lease.MAX_TTL, max(lease.MIN_TTL, opts.timeout + 120)))
    try:
        lease.take(env, account, opts.owner, ttl, "ak run", time.time(), kind=kind_name)
    except AkError as exc:
        raise AkError(str(exc), EXIT_NOT_READY)
    return account


def resolve_models(model, opts, env, order):
    """The model each kind of the run passes, decided before any attempt:
    a policy refusal is a usage error (exit 2) before anything starts."""
    import models
    for name in order:
        opts.models[name] = models.resolve(model, name, env, opts.model, opts.klass, headless=True)


def _run_picked(model, opts, env, cwd):
    """The --pick path: returns the final attempt as a dict, with `attempts`
    and `failover`. Never raises for an attempt that failed to start."""
    import lease
    import usage
    order = []
    for name in [opts.kind] + [model.canonical(k) for k in opts.fallback]:
        if name not in model.kinds:
            raise AkError("unknown kind '%s' in --fallback. Kinds: %s" % (name, " ".join(model.kind_names())), EXIT_USAGE)
        if name not in order:
            order.append(name)
    resolve_models(model, opts, env, order)
    excluded = dict((name, list(opts.exclude)) for name in order)
    attempts, final, stopped, left = [], None, None, opts.failover
    cancelled = []
    old = {}
    for sig in (signal.SIGTERM, signal.SIGINT):     # between attempts: stop, never start another
        try:
            old[sig] = signal.signal(sig, lambda *_a: cancelled.append(1))
        except (ValueError, OSError):
            pass
    try:
        while True:
            kind_name, cand, soonest = _next_account(model, env, order, excluded, opts.owner, opts.only)
            if cand is None:
                stopped = STOP_NONE_LEFT
                if final is None:
                    hint = (" Soonest reset: %s." % usage._relative(soonest, time.time())) if soonest else ""
                    import pick
                    pool = pick.pool_of({"only": opts.only}, env)
                    if pool is not None:
                        hint += " The pool is %s." % ",".join(pool)
                    final = {"kind": opts.kind, "profile": "@default", "code": EXIT_NOT_READY, "cli_exit": None,
                             "result_text": "", "truncated": False, "tokens": None, "duration": 0.0,
                             "error": "no %s account has room.%s" % (" or ".join(order), hint)}
                break
            began = time.time()
            before = workspace(cwd, env) if left > 0 else None
            seen = {"profile": cand["profile"]}
            held = None
            released = None
            result = {"error": None}
            try:
                if opts.owner:
                    held = _hold(model, env, kind_name, cand["profile"], opts)
                if cancelled:
                    raise AkError("cancelled before the run started", EXIT_CANCELLED)
                code, cli_exit, text, truncated, tokens = _attempt(model, opts, env, cwd, kind_name, cand["profile"], seen)
                result.update(code=code, cli_exit=cli_exit, result_text=text, truncated=truncated, tokens=tokens)
            except AkError as exc:
                result.update(code=exc.code, cli_exit=None, result_text="", truncated=False, tokens=None, error=str(exc))
            finally:
                if held is not None:
                    released = lease.release(env, held, opts.owner, time.time())
            result.update(kind=kind_name, profile=seen["profile"], session=seen.get("session"), duration=time.time() - began)
            final = result
            entry = {"kind": kind_name, "profile": seen["profile"], "exit": result["code"], "cli_exit": result["cli_exit"],
                     "duration_s": round(result["duration"], 3), "reason": None}
            if opts.owner:
                # The lease this attempt held: taken before the CLI started, released when it ended.
                # null when it could not be taken (another owner holds an exclusive account).
                entry["lease"] = {"owner": opts.owner, "released": bool(released)} if held is not None else None
            attempts.append(entry)
            if cancelled or opts.failover == 0:
                break
            if result["code"] == EXIT_NOT_READY:
                reason = REASON_NOT_READY
            elif not opts.private and result["code"] in (EXIT_AGENT_FAILED, EXIT_TIMEOUT) and _spent(model, env, kind_name, cand["profile"]):
                reason = REASON_SPENT
            else:
                break                               # not a trigger: an ordinary result, good or bad
            if left <= 0:
                stopped = STOP_LIMIT
                break
            if reason != REASON_NOT_READY and (before is None or workspace(cwd, env) != before):
                stopped = STOP_CWD                  # it started and may have written: never run on top of that
                break
            entry["reason"] = reason
            excluded[kind_name].append(cand["profile"])
            left -= 1
            common.warn("%s %s: %s; trying another account" % (kind_name, seen["profile"], reason))
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
    final["attempts"] = attempts
    final["failover"] = stopped
    return final


def main(model, args, env):
    import sessions
    env = dict(env)
    run_id = env.pop(sessions.FANOUT_RUN_VAR, None)    # bookkeeping for ak ps; never reaches the CLI
    holder = {}
    try:
        return _main(model, args, env, run_id, holder)
    finally:
        if holder.get("opts") is not None:
            sessions.forget(holder["opts"].record)


def _main(model, args, env, run_id, holder):
    start = time.time()
    fmt = _early_format(args)
    opts = None
    kind_name = args[0] if args and not args[0].startswith("-") else None
    seen = {"profile": "@default"}
    cwd = None
    try:
        opts = parse(args, env)
        opts.run_id = run_id
        holder["opts"] = opts
        fmt = opts.fmt
        opts.kind = model.canonical(opts.kind)
        if opts.kind not in model.kinds:
            raise AkError("unknown kind '%s'. Kinds: %s" % (opts.kind, " ".join(model.kind_names())), EXIT_USAGE)
        cwd = os.path.abspath(opts.cwd or os.getcwd())
        if not os.path.isdir(cwd):
            raise AkError("--cwd %s is not a directory" % cwd, EXIT_USAGE)
        if opts.pick:
            final = _run_picked(model, opts, env, cwd)
            if fmt != "json":
                if final["error"]:
                    raise AkError(final["error"], final["code"])
                return final["code"]
            if final["error"]:
                common.warn(final["error"])
            doc = envelope(opts, final["kind"], final["profile"], cwd, final["code"], final["duration"],
                           final["result_text"], final["cli_exit"], final["truncated"], error=final["error"],
                           tokens=final["tokens"], session=final.get("session"))
            doc["attempts"] = final["attempts"]
            doc["failover"] = final["failover"]
            sys.stdout.write(json.dumps(doc) + "\n")
            return final["code"]
        resolve_models(model, opts, env, [opts.kind])
        code, cli_exit, result_text, truncated, tokens = _attempt(model, opts, env, cwd, opts.kind,
                                                                  opts.profile_token, seen)
        if fmt == "json":
            sys.stdout.write(json.dumps(envelope(opts, opts.kind, seen["profile"], cwd, code, time.time() - start,
                                                 result_text, cli_exit, truncated, tokens=tokens,
                                                 session=seen.get("session"))) + "\n")
        return code
    except AkError as exc:
        if fmt != "json":
            raise
        common.warn(str(exc))
        sys.stdout.write(json.dumps(envelope(opts, kind_name, seen["profile"], cwd, exc.code, time.time() - start,
                                             "", None, False, error=str(exc))) + "\n")
        return exc.code
    except Exception as exc:  # pragma: no cover - a kit bug
        if fmt != "json":
            raise
        common.warn("internal error: %s: %s" % (exc.__class__.__name__, exc))
        sys.stdout.write(json.dumps(envelope(opts, kind_name, seen["profile"], cwd, EXIT_INTERNAL,
                                             time.time() - start, "", None, False,
                                             error="internal error")) + "\n")
        return EXIT_INTERNAL
