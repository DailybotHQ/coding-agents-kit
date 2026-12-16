"""Omarchy integration: agree with the machine's own agent setup.

Omarchy (an Arch-based Linux distribution) ships every coding agent as a
pacman package kept current by `omarchy update`, and runs Claude, Codex and
Grok through account dispatchers (~/.local/state/omarchy/agent-accounts/bin,
first on PATH) that point the CLI's home variable at the subscription
account chosen with `omarchy agent account use`. Without this module:

  * @default would probe ~/.claude while the launched CLI runs as Omarchy's
    selected account (doctor, usage, capacity and ps describe the wrong one);
  * `ak update` would write a release into ~/.local/bin that pacman's
    /usr/bin copy shadows, and `ak install`'s npm channel would fail on the
    root-owned system prefix (/usr) — where `omarchy install ai cli <name>`
    is the native route.

Everything here is read-only and cheap: no Python starts in a dispatcher, the
account is read through Omarchy's own `omarchy-agent-account-home` (the
command its dispatchers run), and the pacman query runs only for a CLI
copy under /usr (`install`, `update`, and `doctor`'s per-CLI report). AGENTKIT_OMARCHY=0 turns it all off.
AGENTKIT_OS_RELEASE names another os-release file (tests).
"""

import os

import common

DISPATCH_MARK = os.sep + os.path.join("omarchy", "agent-accounts", "bin") + os.sep
ACCOUNT_CLIS = ("claude", "codex", "grok")
ACCOUNT_HOME_CMD = "omarchy-agent-account-home"


def os_release(env):
    """The os-release fields as a dict (empty when unreadable)."""
    path = env.get("AGENTKIT_OS_RELEASE") or "/etc/os-release"
    fields = {}
    try:
        with open(path) as handle:
            for line in handle:
                name, sep, value = line.strip().partition("=")
                if sep and name:
                    fields[name] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return fields


def detected(env):
    """True on Omarchy, unless AGENTKIT_OMARCHY=0."""
    if (env.get("AGENTKIT_OMARCHY") or "").strip() == "0":
        return False
    return os_release(env).get("ID") == "omarchy"


def version(env):
    fields = os_release(env)
    return fields.get("BUILD_ID") or fields.get("VERSION_ID") or ""


def is_dispatcher(path):
    """True for an Omarchy account dispatcher (a shim, not the CLI)."""
    return bool(path) and DISPATCH_MARK in path


def real_executable(name, env):
    """The CLI a dispatcher runs: the first `name` on PATH past the
    dispatchers, or None."""
    for directory in (env.get("PATH") or "").split(os.pathsep):
        if not directory or is_dispatcher(directory.rstrip(os.sep) + os.sep):
            continue
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def system_package(exe, env):
    """The distribution package that owns `exe` (past a dispatcher), as
    (manager, package); (None, None) for a user-managed copy. Only a copy
    under /usr (not /usr/local) that pacman names an owner for is a system
    package: a root `npm i -g` under /usr/lib/node_modules is the user's."""
    if not exe or common.os_name() != "linux":
        return None, None
    if is_dispatcher(exe):
        exe = real_executable(os.path.basename(exe), env)
        if not exe:
            return None, None
    real = os.path.realpath(exe)
    if not real.startswith("/usr/") or real.startswith("/usr/local/"):
        return None, None
    pacman = common.which("pacman", env)
    if pacman:
        out = common._probe([pacman, "-Qqo", real], timeout=10).strip()
        if out and "\n" not in out and " " not in out:
            return "pacman", out
    return None, None


def update_hint(env):
    """How the system keeps a package-managed CLI current."""
    return "omarchy update" if detected(env) else "your distribution's package manager"


def install_hint(cli):
    """`omarchy install ai cli <name>` for a CLI Omarchy packages, else None."""
    name = cli.get("install", {}).get("omarchy")
    return "omarchy install ai cli %s" % name if name else None


def account_home(cli_name, env):
    """The home Omarchy's selected account runs in: a path, "" for the
    primary account (the CLI's own default home), None when Omarchy does
    not manage this CLI's accounts here."""
    if cli_name not in ACCOUNT_CLIS:
        return None
    cmd = common.which(ACCOUNT_HOME_CMD, env)
    if not cmd:
        return None
    status, out, _ = common.probe_status([cmd, cli_name], timeout=5, env=env)
    if status != 0:
        return None
    lines = out.strip().splitlines()
    return lines[0].strip() if lines else ""


def pin_default_homes(model, env):
    """Point @default at Omarchy's selected account, exactly as its
    dispatcher would: only for a CLI that runs through a dispatcher, only
    when the home variable is unset, and only for a non-primary account
    (the primary keeps the CLI's implicit default, which Claude needs for
    ~/.claude.json). Changes `env` in place; returns {cli: home} set."""
    pinned = {}
    if not detected(env):
        return pinned
    for cli_name in ACCOUNT_CLIS:
        cli = model.clis.get(cli_name)
        if not cli or cli.get("isolation") != "env":
            continue
        var = cli.get("home_env")
        if not var or env.get(var):
            continue
        exe = common.which(cli["executable"], env)
        if not is_dispatcher(exe or ""):
            continue
        home = account_home(cli_name, env)
        if home:
            env[var] = home
            pinned[cli_name] = home
    return pinned
