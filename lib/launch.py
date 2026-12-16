"""`ak <kind> [@profile] [--ask | --auto] [--trust-cwd] [--model NAME | --class C] [-c | -r [id] | -l] [--] [cli args…]`.

The kit reads only the head of the arguments; everything after the first
token it does not own (or after `--`) reaches the CLI untouched:

  * `@name` is a profile only as the first argument after the kind that is
    not `--ask`/`--auto` (AGENTKIT_PROFILE is the fallback, then the CLI's
    AGENTKIT_DEFAULT_PROFILE_<CLI> for its canonical kind; a positional
    profile wins, and an explicit @default is always the CLI's own home);
  * autonomy is the default: every launch adds the CLI's own autonomy flag
    (providers.toml). `--ask` (anywhere in the head) or
    AGENTKIT_PERMISSIONS=ask opts out; `--auto` is accepted and explicit;
  * one session flag: -c/--continue, -r/--resume [id], and -l/--last where
    the CLI defines it (Codex: continue; Cursor: list) — mapped per CLI
    from providers.toml;
  * `--` stops the kit from reading anything else;
  * a CLI that records a background daemon in its home (providers.toml
    `daemon`: Codex) gets its `off` flags when the recorded daemon is not on
    this machine (a home shared with another machine) or its variable is 1,
    and its `marker` flags (the account marker, per session) when the launch
    reuses a daemon that is running here;
  * inside a Herdr pane, a watcher keeps Herdr's resume command on
    `ak <kind> @<profile> --resume <id>` (lib/restore.py), and every
    launch is recorded for `ak last` (lib/last.py).

prepare() is shared by launch, `ak run` and `ak env`: it resolves the kind,
the executable, the profile, the provider key and the environment.
"""

import json
import os
import subprocess
import sys

import common
import kinds
import last
import profiles
import restore
import sessions
import trust
import writers
from common import AkError, EXIT_NOT_READY, EXIT_USAGE

SESSION_FLAGS = {"-c": "continue", "--continue": "continue", "-r": "resume", "--resume": "resume"}
LAST_FLAGS = ("-l", "--last", "--list")


class Head(object):
    def __init__(self):
        self.profile_token = None
        self.profile_from_env = False
        self.auto = False
        self.ask = False
        self.trust_cwd = False
        self.model = None       # --model NAME, mapped per CLI at launch
        self.klass = None       # --class reasoning|execution: the model the policy names for it (lib/models.py)
        self.session = None      # continue | resume | pick | list
        self.session_id = None
        self.passthrough = False
        self.rest = []


def parse_head(cli, args, env):
    head = Head()
    session = cli.get("session", {})
    i = 0
    n = len(args)
    seen_non_auto = False
    while i < n:
        tok = args[i]
        if tok == "--":
            head.passthrough = True
            i += 1
            break
        if tok == "--trust-cwd":
            head.trust_cwd = True
            i += 1
            continue
        if tok == "--model":
            nxt = args[i + 1] if i + 1 < n else ""
            if not nxt or nxt.startswith("-"):
                raise AkError("--model needs a value, e.g. --model sonnet. See: ak --help", EXIT_USAGE)
            if head.model is not None:
                raise AkError("--model is given twice; pass it once. See: ak --help", EXIT_USAGE)
            allowed = cli.get("models")
            if allowed is not None and nxt not in allowed:
                raise AkError("--model '%s' is not one of %s" % (nxt, ",".join(allowed)), EXIT_USAGE)
            head.model = nxt
            seen_non_auto = True
            i += 2
            continue
        if tok == "--class":
            nxt = args[i + 1] if i + 1 < n else ""
            if not nxt or nxt.startswith("-"):
                raise AkError("--class needs a value: reasoning or execution. See: ak --help", EXIT_USAGE)
            if head.klass is not None:
                raise AkError("--class is given twice; pass it once. See: ak --help", EXIT_USAGE)
            import models
            head.klass = models.check_class(nxt)
            seen_non_auto = True
            i += 2
            continue
        if tok in ("--auto", "--ask"):
            if tok == "--auto":
                head.auto = True
            else:
                head.ask = True
            i += 1
            continue
        if tok.startswith("@") and not seen_non_auto and head.profile_token is None:
            head.profile_token = tok
            seen_non_auto = True
            i += 1
            continue
        if head.session is None and tok in SESSION_FLAGS:
            seen_non_auto = True
            if SESSION_FLAGS[tok] == "continue":
                head.session = "continue"
                i += 1
            else:
                nxt = args[i + 1] if i + 1 < n else ""
                if nxt and not nxt.startswith("-"):
                    head.session, head.session_id = "resume", nxt
                    i += 2
                else:
                    head.session = "pick"
                    i += 1
            continue
        if head.session is None and tok in LAST_FLAGS and session.get("last"):
            seen_non_auto = True
            head.session = session["last"]
            i += 1
            continue
        break
    head.rest = list(args[i:])
    if head.auto and head.ask:
        raise AkError("--ask and --auto contradict each other; pass one", EXIT_USAGE)
    if head.profile_token is None and env.get("AGENTKIT_PROFILE"):
        head.profile_token = env["AGENTKIT_PROFILE"]
        if not head.profile_token.startswith("@"):
            head.profile_token = "@" + head.profile_token
        head.profile_from_env = True
    return head


def profile_name(head):
    if head.profile_token is None:
        return ""
    try:
        return profiles.normalize(head.profile_token[1:])
    except AkError as exc:
        if head.profile_from_env:
            exc.args = (str(exc) + " (the name came from AGENTKIT_PROFILE)",)
        raise


def permissions_mode(env):
    """The environment's posture: AGENTKIT_PERMISSIONS, else the default auto."""
    value = (env.get("AGENTKIT_PERMISSIONS") or "auto").strip().lower()
    if value not in ("ask", "auto"):
        raise AkError("AGENTKIT_PERMISSIONS must be 'ask' or 'auto' (got '%s')" % value, EXIT_USAGE)
    return value


def resolve_auto(flag_auto, flag_ask, env):
    """True when the launch adds the CLI's autonomy flag.

    The opt-out always wins: --ask, or AGENTKIT_PERMISSIONS=ask (set by the
    user or inherited from an `ak` that asked) — even over an explicit
    --auto, so an agent cannot type its way out of the user's opt-out.
    Otherwise autonomy: --auto, AGENTKIT_PERMISSIONS=auto, or the default.
    """
    mode = permissions_mode(env)
    if flag_ask or mode == "ask":
        return False
    return True


def posture_args(cli, auto, run=None, rest=()):
    """The `{auto}` segment: the CLI's autonomy flag, or — under the opt-out —
    its explicit ask flags (providers.toml `ask`; `run.ask` for a headless run
    when the CLI's headless mode takes different ones). Ask is forced, not
    assumed: an account whose own settings default to an autonomous mode
    still starts asking. `ask_yield` drops one of ak's option/value pairs
    when the user passes that option (already checked to be no looser)."""
    if auto:
        return list(cli["auto"])
    if run is not None and "ask" in run:
        args = list(run["ask"])
    else:
        args = list(cli.get("ask", []))
    given = _user_options(cli, rest)
    for opt, spellings in cli.get("ask_yield", {}).items():
        if opt in args and given & set(spellings):
            i = args.index(opt)
            del args[i:i + 2]
    return args


def _normal(cli, tok):
    """A token as the CLI parses it: Go-style CLIs (`ask_single_dash_long`)
    read `-opt` as `--opt`."""
    if cli.get("ask_single_dash_long") and tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
        return "-" + tok
    return tok


def _user_options(cli, rest):
    """The option names a user argument list passes (`--opt`, `-o`)."""
    names = set()
    for raw in rest:
        if raw == "--":
            break
        tok = _normal(cli, raw)
        if tok.startswith("--"):
            names.add(tok.partition("=")[0])
        elif tok.startswith("-") and len(tok) > 1:
            names.add(tok[:2])
    return names


def _posture_refusal(cli, rest):
    """The first user argument that would loosen the CLI's permission mode,
    or None. Options are read the way the CLIs parse them: `--opt value`,
    `--opt=value`, `-o value`, `-ovalue`, `-o=value`, short clusters `-xyz`
    where the CLI parses them (`ask_clusters`) and Go-style `-opt`
    (`ask_single_dash_long`). Plain words (a prompt) are never matched. A
    bare `--` ends the options — unless it directly follows an option that
    may be waiting for its value, where a CLI would take it as that value."""
    conflicts = set(cli.get("ask_conflicts", []))
    values = cli.get("ask_values", {})
    config = cli.get("ask_config", {})
    config_opts = set(config.get("options", []))
    config_keys = set(config.get("keys", []))
    takes_value = set(values) | config_opts | set(cli.get("ask_value_opts", []))
    clusters = bool(cli.get("ask_clusters"))

    def config_hit(value):
        # Any segment of a dotted key: profiles.x.sandbox_mode (a profile's
        # setting), sandbox_workspace_write.network_access (inside a table).
        key = value.split("=", 1)[0].strip()
        return any(part.strip().strip('"') in config_keys for part in key.split("."))

    def judge(opt, value, shown):
        if opt in conflicts:
            return shown
        if opt in values and value is not None and value not in values[opt]:
            return shown
        if opt in config_opts and value is not None and config_hit(value):
            return shown
        return None

    i = 0
    open_option = False        # the previous token was an option that may still want a value
    while i < len(rest):
        raw = rest[i]
        tok = _normal(cli, raw)
        nxt = rest[i + 1] if i + 1 < len(rest) else None
        if raw == "--":
            if not open_option:
                return None
            open_option = False
            i += 1
            continue
        if tok.startswith("--"):
            opt, eq, val = tok.partition("=")
            value = val if eq else (nxt if opt in takes_value else None)
            hit = judge(opt, value, raw if eq or value is None else "%s %s" % (raw, value))
            if hit:
                return hit
            consumed = not eq and opt in takes_value
            open_option = not eq and not consumed
            i += 2 if consumed else 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            if tok in conflicts:          # a listed multi-letter single-dash option
                return raw
            chars = tok[1:] if clusters else tok[1]
            open_option = True
            for pos, ch in enumerate(chars):
                opt = "-" + ch
                if opt in takes_value:
                    attached = tok[2 + pos:] if clusters else tok[2:]
                    if attached.startswith("="):      # clap: -s=value is -s value
                        attached = attached[1:]
                    value = attached or nxt
                    hit = judge(opt, value, raw if attached else "%s %s" % (raw, value))
                    if hit:
                        return hit
                    if not attached:
                        i += 1
                    open_option = False
                    break
                if opt in conflicts:
                    return raw
            i += 1
            continue
        open_option = False
        i += 1
    return None


def refuse_posture_override(cli, auto, rest):
    """Under the opt-out, ak owns the CLI's permission flags: a user argument
    (after `--`, or after the first CLI argument) that would loosen the CLI's
    permission or approval mode is a usage error, so nothing typed after the
    head can undo the opt-out. Stricter values pass (providers.toml
    `ask_values`, e.g. Claude's plan mode)."""
    if auto:
        return
    hit = _posture_refusal(cli, rest)
    if hit:
        raise AkError("'%s' would change %s's permission mode, and this launch asks "
                      "(--ask or AGENTKIT_PERMISSIONS=ask): under the opt-out ak sets the "
                      "permission flags itself. See: ak --help" % (hit, cli.get("executable", "the CLI")),
                      EXIT_USAGE)


class Prepared(object):
    """Everything a launch needs: the kind, executable, env and context."""

    def __init__(self, kind, exe, env, name, directory, ctx, auto):
        self.kind = kind
        self.exe = exe
        self.env = env
        self.profile = name
        self.directory = directory
        self.ctx = ctx
        self.auto = auto


def prepare(model, kind_name, head, base_env, purpose="launch"):
    """purpose: launch (may ask to create a profile), run (never asks),
    print (`ak env`: never needs or reads the key)."""
    kind = model.kind(kind_name)
    env = dict(base_env)
    exe = common.resolve_executable(kind.cli, env)
    if purpose != "print" and not exe:
        raise AkError("%s (%s) is not installed. Install it with: ak install %s"
                      % (kind.cli["name"], kind.executable, kind.cli_name), EXIT_NOT_READY)
    name = profile_name(head)
    default_var = None
    if head.profile_token is None:
        name, default_var = profiles.resolve_default(model, kind, env)
    if not name:
        # @default is the CLI's own home: a home variable inherited from a
        # profile launch (or a dev container's default account) never makes
        # @default run as that profile.
        env = profiles.native_env(kind.cli_name, kind.cli, env)
    if default_var:
        # A default never creates a profile: it names one that must exist.
        try:
            directory = profiles.existing(kind.cli_name, name)
        except AkError as exc:
            exc.args = (str(exc) + " (the name came from %s)" % default_var,)
            raise
    elif purpose == "launch":
        directory = profiles.ensure(kind.cli_name, name, note=kind.cli.get("login", {}).get("profile_note"))
    else:
        directory = profiles.existing(kind.cli_name, name)
    profiles.apply_token(kind.cli, name, env)
    if purpose == "print":
        profiles.apply_keys(kind, name, env, require=False)
    else:
        try:
            profiles.apply_keys(kind, name, env)
            key_error = None
        except AkError as exc:
            key_error = exc
        missing = kinds.missing_requirements(kind, env)
        if missing:
            needed = ([kind.key_var + ("_" + profiles.suffix(name) if name else "")] if key_error else []) + missing
            raise AkError("%s needs %s. Add %s to %s." % (kind.name, ", ".join(needed),
                          "them" if len(needed) > 1 else "it", common.env_file()), EXIT_NOT_READY)
        if key_error:
            raise key_error
    profiles.activate(kind.cli_name, kind.cli, name, directory, env)
    # The running account, for `ak capacity --self`: kind and profile name
    # only (no path, no secret). Set on every launch, @default included, so an
    # inherited marker never names the wrong account.
    env["AGENTKIT_ACTIVE_ACCOUNT"] = "%s/%s" % (kind.name, profiles.label(name))
    auto = resolve_auto(head.auto, head.ask, env)
    ctx = kinds.Context(kind, env, (env if not name else base_env).get("HOME") or common.home(), profile_dir=directory,
                        profile_label=profiles.label(name), allow_secret=(purpose != "print"))
    # On macOS and Windows agy keeps its Google login in one OS-keyring slot per
    # machine, so a profile without its own key shares @default's account; on
    # Linux and in containers the login is a file of the profile's own HOME.
    if purpose == "launch" and kind.cli_name == "antigravity" and name and not env.get("GEMINI_API_KEY") \
            and common.os_name() in ("macos", "windows"):
        sfx = profiles.suffix(name)
        common.warn("antigravity @%s has no GEMINI_API_KEY_%s set; on this OS it uses the machine-wide Google login "
                    "(shared with @default). For a separate account, add GEMINI_API_KEY_%s to %s"
                    % (name, sfx, sfx, common.env_file()))
    return Prepared(kind, exe, env, name, directory, ctx, auto)


def finish_env(model, prep):
    """Run the writer and export the kind's env (secrets included)."""
    if prep.kind.data.get("writer"):
        try:
            writers.apply(prep.kind, prep.ctx)
        except writers.WriterError as exc:
            raise AkError(str(exc), EXIT_NOT_READY)
    provider_env, _ = kinds.provider_env(prep.kind, prep.ctx, include_secret=True)
    prep.env.update(provider_env)
    profiles.strip_profile_keys(model, prep.env)
    propagate_posture(prep.env, prep.auto)


def propagate_posture(env, auto):
    """The opt-out is inherited, autonomy is not exported: a nested `ak` (a
    sub-agent started by this agent) asks too when this launch asked, and
    otherwise falls back to the default."""
    if auto:
        env.pop("AGENTKIT_PERMISSIONS", None)
    else:
        env["AGENTKIT_PERMISSIONS"] = "ask"


def cline_latest_session(prep):
    """Newest non-subagent Cline session started in this directory."""
    try:
        out = subprocess.run(common.windows_argv([prep.exe, "history", "--json", "--limit", "200"], prep.env), env=prep.env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30).stdout
        rows = json.loads(out.decode("utf-8", "replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if isinstance(rows, dict):
        rows = next((v for v in rows.values() if isinstance(v, list)), [])
    here = os.path.realpath(os.getcwd())
    best = None
    for row in rows:
        if not isinstance(row, dict) or row.get("isSubagent") or not row.get("sessionId"):
            continue
        cwd = row.get("cwd") or row.get("workspaceRoot") or ""
        if not cwd or os.path.realpath(cwd) != here:
            continue
        stamp = row.get("updatedAt") or row.get("endedAt") or row.get("startedAt") or ""
        if best is None or stamp > best[0]:
            best = (stamp, row["sessionId"])
    return best[1] if best else None


def session_args(prep, head):
    cli = prep.kind.cli
    session = cli.get("session", {})
    mode = head.session
    if mode is None:
        return []
    label = profiles.label(prep.profile)
    if mode == "continue" and "continue" not in session:
        if session.get("continue_strategy") == "cline-history":
            sid = cline_latest_session(prep)
            if not sid:
                raise AkError("no Cline session to continue in %s for %s. List them with: ak %s %s -r"
                              % (os.getcwd(), label, prep.kind.name, label), EXIT_NOT_READY)
            mode, head.session_id = "resume", sid
    if mode == "pick" and "pick" not in session:
        shown = label if prep.profile else ""
        message = session.get("pick_error", "%s has no session picker" % prep.kind.cli_name)
        message = message.replace("{kind}", prep.kind.name).replace("{profile}", shown).replace("  ", " ")
        raise AkError(message, EXIT_USAGE)
    template = session.get(mode)
    if template is None:
        raise AkError("%s does not support %s" % (prep.kind.cli_name, mode), EXIT_USAGE)
    ctx = prep.ctx
    ctx.specials["id"] = head.session_id or ""
    return ctx.expand_list(template)


CONTEXT_OFF = ("0", "off", "no", "false")


def context_args(prep, cwd, rest=()):
    """A kind's `context_file`: the working directory's own instructions
    (AGENTS.md, else CLAUDE.md) handed to the CLI by a flag, for a CLI that
    does not read them itself (Claude Code in bare mode). Nothing when the
    directory has neither file, when the user passed the flag, when
    AGENTKIT_CONTEXT_FILE is off, or when the file is larger than
    max_bytes (a small local context would not hold it)."""
    spec = prep.kind.data.get("context_file")
    if not spec or prep.env.get("AGENTKIT_CONTEXT_FILE", "").strip().lower() in CONTEXT_OFF:
        return []
    flag = spec["flag"]
    if any(a == flag or a.startswith(flag + "=") for a in rest):
        return []
    for name in spec["names"]:
        path = os.path.join(cwd, name)
        if not os.path.isfile(path):
            continue
        size = os.path.getsize(path)
        limit = spec.get("max_bytes", 0)
        if limit and size > limit:
            sys.stderr.write("ak: %s is %d bytes, more than %d: not handed to %s "
                             "(pass %s yourself to send it anyway)\n"
                             % (name, size, limit, prep.kind.name, flag))
            return []
        return [flag, path]
    return []


def interactive_argv(prep, head):
    """The argv after the executable, in the CLI's own segment order."""
    cli = prep.kind.cli
    refuse_posture_override(cli, prep.auto, head.rest)
    sess = session_args(prep, head)
    if head.session in cli.get("session", {}).get("standalone", []):
        return sess + head.rest, True
    segments = {
        "provider": prep.ctx.expand_list(prep.kind.data.get("args", []))
        + context_args(prep, os.getcwd(), head.rest),
        "session": sess,
        "auto": posture_args(cli, prep.auto, rest=head.rest),
    }
    return prep.ctx.expand_list(cli["interactive"], segments) + head.rest, False


def run_pre(prep):
    pre = prep.kind.data.get("pre")
    if not pre:
        return
    argv = common.windows_argv([prep.exe] + prep.ctx.expand_list(pre), prep.env)
    try:
        # Its output goes to stderr: stdout belongs to the CLI (and to the
        # one JSON object of `ak run --output-format json`).
        status = subprocess.call(argv, env=prep.env, stdin=subprocess.DEVNULL, stdout=sys.stderr.fileno())
    except OSError as exc:
        raise AkError("%s %s failed to start: %s" % (prep.kind.executable, pre[0], exc.strerror), EXIT_NOT_READY)
    if status != 0:
        raise AkError("%s %s failed (exit %d)" % (prep.kind.executable, pre[0], status), EXIT_NOT_READY)


def launch(model, kind_name, args, base_env):
    kind = model.kind(kind_name)
    head = parse_head(kind.cli, args, base_env)
    prep = prepare(model, kind_name, head, base_env, purpose="launch")
    finish_env(model, prep)
    if trust.requested(head.trust_cwd, base_env):
        trust.mark(prep, os.getcwd())
        prep.env[trust.ENV] = "1"          # inherited by a nested ak, like the opt-out
    argv, standalone = interactive_argv(prep, head)
    daemon_off = [f for f in profiles.daemon_args(prep.kind.cli, prep.ctx, prep.env) if f not in head.rest]
    marker = profiles.daemon_marker(prep.kind.cli, prep.ctx, prep.env)
    if marker and marker[-1] in head.rest:
        marker = []
    if daemon_off:
        # Before the user's own arguments, like `ak codex -- --no-daemon`
        # without the `--`.
        argv = argv[:len(argv) - len(head.rest)] + daemon_off + head.rest
    if not standalone:
        # The model policy (lib/models.py): --model, else --class, else the
        # policy's default; deny and floor refuse. Without a policy file this
        # is head.model unchanged.
        import models
        head.model = models.resolve(model, kind_name, base_env, head.model, head.klass)
    if head.model is not None:
        # Provider-neutral --model: the CLI's own flag (providers.toml
        # `model_flag`, default --model) placed before the user's own
        # arguments, like the daemon flags above. `models` (providers.toml,
        # optional list) refuses a value the CLI does not accept.
        model_flag = kind.cli.get("model_flag", "--model")
        allowed = kind.cli.get("models")
        if allowed is not None and head.model not in allowed:
            raise AkError("--model '%s' is not one of %s" % (head.model, ",".join(allowed)), EXIT_USAGE)
        if model_flag in head.rest:
            raise AkError("the model is given twice; pass --model once. See: ak --help", EXIT_USAGE)
        argv = argv[:len(argv) - len(head.rest)] + [model_flag, head.model] + head.rest
    # A top-level config override: first, so it precedes any subcommand (resume).
    argv = marker + argv
    if not standalone:
        run_pre(prep)
        # `ak last` in any terminal (lib/last.py); inside a Herdr pane, keep
        # Herdr's resume command on ak (lib/restore.py).
        last.record(prep.env, prep.kind.name, prep.profile, prep.auto)
        restore.start(prep, prep.env)
        # Last, so the record carries this process's id as the CLI inherits
        # it: which sessions are running, for `ak ps` (lib/sessions.py).
        sessions.record(prep.env, prep.kind, prep.profile, prep.auto)
    return profiles.exec_command([prep.exe] + argv, prep.env)
