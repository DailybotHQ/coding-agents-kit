"""ak / agentkit — the python core behind bin/ak.

    ak <kind> [@profile] [--ask | --auto] [--trust-cwd] [--model NAME | --class C] [-c | --continue | -r [id] | --resume [id] | -l] [--] [cli args…]
    ak run <kind> [@profile] [--cwd DIR] [--timeout SECONDS] [--output-format text|json] [--ask | --auto] [--trust-cwd] -- "<prompt>"
    ak run <kind> --pick [--failover N] [--fallback KIND,KIND] [--owner ADDR] [--exclude @profile]... [the same options] -- "<prompt>"
    ak <kind> [@profile] --headless [ak run options] -- "<prompt>"      (the same as ak run)
    ak image [@profile] [-o FILE]... [--ref FILE]... [--count N] [--aspect W:H] [--transparent] [--json] -- "<brief>"
    ak audio [@profile] [-o FILE] [--type sfx|music|speech] [--seconds N] [--voice NAME] [--json] -- "<brief>"
    ak media [@profile] -o FILE... -- "<brief>" | ak media check|batch|brief|verify|clean      (images and audio; see ak media --help)
    ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF] [--max-parallel N] [--failover N] [--json] | ak fanout ls | ak fanout clean <run-id> [--discard]
    ak env <kind> [@profile] | ak env import <file>
    ak doctor [--json]
    ak usage [<kind-or-cli>] [@profile] [-v] [--json] [--timeout SECONDS] [--no-color] (alias: ak status)
    ak pick <kind-or-cli> [@profile] [--model NAME] [--need WIN:PCT]... [--count N] [--exclude @p]... [--owner ADDR] [--json]
    ak capacity [<kind-or-cli>] [@profile] [--self] [--low PCT] [--critical PCT] [--max-age S] [--json]
    ak lease <kind-or-cli> @profile --owner ADDR [--ttl DUR] [--purpose TEXT] | ak lease release <kind> @profile --owner ADDR | ak lease ls [--json]
    ak setup probe [--json] | ak setup verify [--json] [...] | ak setup docker --ref TAG --sha256 HEX [...]
    ak profiles [ls [--json] | add <kind> @name | path <kind> @name | run <kind> @name -- <cmd…> | rm <kind> @name [--yes] | hooks <kind> @name]
    ak alias [list | add <name> <kind> [@profile] [--ask | --auto] | rm <name> | preset classic|providers [--on|--off]]
    ak install [<cli>…] [--all]
    ak update [<kind-or-cli>…] [--version VERSION] [--take-over] [--json]
    ak last [-c | -r] | ak last ls
    ak ps [--all] [--json]
    ak --skill [setup | orchestrate | media] | --version | --help
"""

import os
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ inside an install

import common  # noqa: E402
import kinds  # noqa: E402
from common import AkError  # noqa: E402

USAGE = """usage:
  ak <kind> [@profile] [--ask | --auto] [--trust-cwd] [--model NAME | --class C] [-c | --continue | -r [id] | --resume [id] | -l] [--] [cli args…]
  ak run <kind> [@profile] [--cwd DIR] [--timeout SECONDS] [--output-format text|json] [--ask | --auto] [--trust-cwd] -- "<prompt>"
  ak run <kind> --pick [--failover N] [--fallback KIND,KIND] [--owner ADDR] [--exclude @profile]... [the same options] -- "<prompt>"
  ak <kind> [@profile] --headless [ak run options] -- "<prompt>"      (the same as ak run)
  ak image [@profile] [-o FILE]... [--ref FILE]... [--count N] [--aspect W:H] [--transparent] [--json] -- "<brief>"
  ak audio [@profile] [-o FILE] [--type sfx|music|speech] [--seconds N] [--voice NAME] [--json] -- "<brief>"
  ak media [@profile] -o FILE... -- "<brief>" | ak media check|batch|brief|verify|clean      (images and audio; see ak media --help)
  ak fanout run --tasks FILE|- [--kind KIND] [--fallback KIND,KIND] [--base REF] [--max-parallel N] [--failover N] [--json] | ak fanout ls | ak fanout clean <run-id> [--discard]
  ak env <kind> [@profile] | ak env import <file>
  ak doctor [--json]
  ak usage [<kind-or-cli>] [@profile] [-v] [--json] [--timeout SECONDS] [--no-color] (alias: ak status)
  ak pick <kind-or-cli> [@profile] [--model NAME] [--need WIN:PCT]... [--count N] [--exclude @p]... [--owner ADDR] [--json]
  ak capacity [<kind-or-cli>] [@profile] [--self] [--low PCT] [--critical PCT] [--max-age S] [--json]
  ak lease <kind-or-cli> @profile --owner ADDR [--ttl DUR] [--purpose TEXT] | ak lease release <kind> @profile --owner ADDR | ak lease ls [--json]
  ak setup probe [--json] | ak setup verify [--json] [--cli LIST] [--profile CLI=@a,@b] [--keys NAMES] [--expect-posture auto|ask]
  ak profiles [ls [--json] | add <kind> @name | path <kind> @name | run <kind> @name -- <cmd…> | rm <kind> @name [--yes] | hooks <kind> @name]
  ak alias [list | add <name> <kind> [@profile] [--ask | --auto] | rm <name> | preset classic|providers [--on|--off]]
  ak install [<cli>…] [--all]
  ak update [<kind-or-cli>…] [--version VERSION] [--take-over] [--json]
  ak last [-c | -r] | ak last ls      (back to the last ak launch in this directory)
  ak ps [--all] [--json]              (the sessions ak launched that are still running, with their account's capacity)
  ak --skill [setup | orchestrate | media] | --version | --help

Kinds: {kinds}
Autonomy by default: every launch adds the CLI's own autonomy flag. Opt out
with --ask or AGENTKIT_PERMISSIONS=ask (meant for hosts; autonomy is meant for
disposable or sandboxed environments). Docs: {root}/docs/
"""


def _cli_label(kind):
    """The CLI, and its command when that is another name: `antigravity (agy)`."""
    if kind.executable == kind.cli_name:
        return kind.cli_name
    return "%s (%s)" % (kind.cli_name, kind.executable)


def list_kinds(model):
    names = model.kind_names()
    wk = max([len(n) for n in names] + [len("KIND")]) + 1
    wc = max([len(_cli_label(model.kind(n))) for n in names] + [len("CLI")]) + 1
    print("%-*s %-*s %-10s %s" % (wk, "KIND", wc, "CLI", "PROVIDER", "INSTALLED"))
    for name in names:
        kind = model.kind(name)
        exe = common.resolve_executable(kind.cli)
        print("%-*s %-*s %-10s %s" % (wk, name, wc, _cli_label(kind), kind.provider_name or "-", exe or "no"))
    print("\nRun: ak <kind> [@profile]   ·   ak --help")
    return 0


SKILLS = {"": "agentkit", "agentkit": "agentkit", "setup": "agentkit-setup", "agentkit-setup": "agentkit-setup",
          "orchestrate": "agentkit-orchestrate", "agentkit-orchestrate": "agentkit-orchestrate",
          "media": "agentkit-media", "agentkit-media": "agentkit-media"}


def print_skill(which=""):
    if which not in SKILLS:
        raise AkError("unknown skill '%s'. Skills: agentkit (default), setup, orchestrate, media" % which)
    path = os.path.join(common.KIT_ROOT, "skills", SKILLS[which], "SKILL.md")
    try:
        with open(path) as handle:
            sys.stdout.write(handle.read())
    except OSError:
        raise AkError("the bundled skill is missing (%s); reinstall the kit" % path, common.EXIT_INTERNAL)
    return 0


def main(argv):
    env = dict(os.environ)
    common.load_env_file(env)
    # The launcher's marker is bookkeeping: no child (CLI, nested ak,
    # `ak profiles run`) ever sees it, so a nested ak loads the file again.
    env.pop("AGENTKIT_ENV_LOADED", None)
    os.environ.clear()
    os.environ.update(env)
    if not argv:
        return list_kinds(kinds.load())
    first, rest = argv[0], argv[1:]
    if first in ("--version", "-V", "version"):
        print("agentkit %s (interface %d)" % (common.VERSION, common.INTERFACE))
        return 0
    if first in ("--help", "-h", "help"):
        model = kinds.load()
        sys.stdout.write(USAGE.format(kinds=" ".join(model.kind_names()), root=common.KIT_ROOT))
        return 0
    if first == "--skill":
        if len(rest) > 1:
            raise AkError("usage: ak --skill [setup | orchestrate | media]")
        return print_skill(rest[0] if rest else "")
    model = kinds.load()
    # On Omarchy, @default is the subscription account Omarchy selected
    # (what a plain `claude` / `codex` runs as), for every command alike.
    import omarchy
    if omarchy.pin_default_homes(model, env):
        os.environ.update(env)
    if first == "run":
        import run
        return run.main(model, rest, env)
    if first in ("image", "audio", "media"):
        import media
        return media.main(model, first, rest, env)
    if first == "env":
        import envcmd
        return envcmd.main(model, rest, env)
    if first == "doctor":
        import doctor
        return doctor.main(model, rest, env)
    if first in ("usage", "status"):
        import usage
        return usage.main(model, rest, env)
    if first == "pick":
        import pick
        return pick.main(model, rest, env)
    if first == "capacity":
        import capacity
        return capacity.main(model, rest, env)
    if first == "lease":
        import lease
        return lease.main(model, rest, env)
    if first == "setup":
        import setup
        return setup.main(model, rest, env)
    if first == "profiles":
        import profiles
        return profiles.main(model, rest, env)
    if first == "alias":
        import aliases
        return aliases.main(model, rest, env)
    if first == "install":
        import installer
        return installer.main(model, rest, env)
    if first == "update":
        import update
        return update.main(model, rest, env)
    if first == "ps":
        import sessions
        return sessions.main(model, rest, env)
    if first == "fanout":
        import fanout
        return fanout.main(model, rest, env)
    if first == "last":
        import last
        return last.main(model, rest, env)
    if first.startswith("-"):
        raise AkError("unknown option '%s'. See: ak --help" % first)
    first = model.canonical(first)          # `ak agy` is `ak antigravity`
    # `ak codex @work --headless …` is `ak run codex @work …`: only in the first
    # place after the kind (and its @profile), so no CLI argument is ever taken.
    at = 1 if rest and rest[0].startswith("@") else 0
    if first in model.kinds and rest[at:at + 1] == ["--headless"]:
        import run
        return run.main(model, [first] + rest[:at] + rest[at + 1:], env)
    if first not in model.kinds:
        raise AkError("unknown kind '%s'. Kinds: %s" % (first, " ".join(model.kind_names())))
    import launch
    return launch.launch(model, first, rest, env)


def entry():
    try:
        code = main(sys.argv[1:])
    except AkError as exc:
        common.warn(str(exc))
        code = exc.code
    except kinds.KindsError as exc:
        common.warn(str(exc))
        code = common.EXIT_USAGE if "unknown" in str(exc) else common.EXIT_INTERNAL
    except KeyboardInterrupt:
        code = 130
    except Exception as exc:  # pragma: no cover - a bug in the kit
        if os.environ.get("AGENTKIT_DEBUG") == "1":
            raise
        common.warn("internal error: %s: %s (rerun with AGENTKIT_DEBUG=1 for a traceback)"
                    % (exc.__class__.__name__, exc))
        code = common.EXIT_INTERNAL
    sys.stdout.flush()
    sys.exit(code)


if __name__ == "__main__":
    entry()
