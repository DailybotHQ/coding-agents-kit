"""The kinds model: providers.toml loaded, validated and resolved.

Everything `ak` knows about a CLI, a provider or a kind comes from
providers.toml through this module; nothing here names a specific CLI
except the two isolation strategies and the extractors, which the data
selects by name.

Secret discipline: the only secret this module ever handles is a
provider key, reached through the template {key}. It is resolved only when
the caller asks for the launch environment (`allow_secret=True`), never
for anything that is printed (`ak env`, doctor, errors, `show`).
"""

import os
import re
import sys

import common

try:  # python >= 3.11
    import tomllib as _toml
except ImportError:  # pragma: no cover - exercised on 3.9/3.10
    import tomlmini as _toml

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROVIDERS_FILE = os.path.join(KIT_ROOT, "providers.toml")
SCHEMA = 1

MEDIA_COLLECTORS = {"image": ("codex-images",), "audio": ("codex-sound",)}    # lib/media.py
SEGMENTS = ("provider", "session", "auto", "json", "timeout")
ISOLATIONS = ("env", "cursor-home", "xdg", "home")
WRITER_TYPES = ("codex", "opencode", "pi", "antigravity")
RESULT_EXTRACTORS = ("json-result", "codex-jsonl", "opencode-jsonl", "pi-jsonl", "cline-jsonl", "antigravity-json")
INSTALL_CHANNELS = ("binary", "tarball", "npm")
PLATFORMS = ("linux-x64", "linux-arm64", "macos-x64", "macos-arm64", "windows-x64", "windows-arm64")
SESSION_KEYS = ("continue", "resume", "pick", "list", "last", "standalone",
                "pick_error", "continue_strategy")
CONTINUE_STRATEGIES = ("cline-history",)
# `ak usage` sources: the parser ids lib/usage.py implements. A usage table
# may only name one of these; adding an adapter means a parser, a fixture and
# a test (docs/kinds.md, "Usage sources").
USAGE_ADAPTERS = ("anthropic-oauth", "chatgpt-wham", "zai-quota", "antigravity-quota")
USAGE_KEYS = ("adapter", "url", "headers", "credential", "files", "keychain", "keychain_profile", "keychain_opaque",
              "timeout_s", "note", "unsupported", "short")
USAGE_SHORT_MAX = 32  # the table's few-word note; the full reason stays in --json and -v
USAGE_CREDENTIALS = ("file", "env", "keychain", "cli")
LEASES = ("shared", "exclusive")   # ak lease: how many holders an account takes


class KindsError(Exception):
    """A problem a user can fix (unknown kind, missing variable, bad data).
    The message never carries a secret value."""


class SecretReference(KindsError):
    """A template needed {key} where secrets are not allowed."""


# ------------------------------------------------------------ templates

def _split_template(text, start):
    """Parse one {…} at text[start] == '{'. Returns (name, default|None, end)."""
    i = start + 1
    n = len(text)
    name_start = i
    while i < n and text[i] not in "}:":
        if text[i] == "{":
            raise KindsError("bad template %r: '{' inside a name" % text)
        i += 1
    if i >= n:
        raise KindsError("bad template %r: unclosed '{'" % text)
    name = text[name_start:i]
    if not name:
        raise KindsError("bad template %r: empty name" % text)
    if text[i] == "}":
        return name, None, i + 1
    if not text.startswith(":-", i):
        raise KindsError("bad template %r: expected ':-' after %r" % (text, name))
    i += 2
    depth = 1
    default_start = i
    while i < n:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return name, text[default_start:i], i + 1
        i += 1
    raise KindsError("bad template %r: unclosed default" % text)


def template_names(text):
    """Every name a template may read (defaults included)."""
    names = []
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            return names
        name, default, end = _split_template(text, j)
        names.append(name)
        if default is not None:
            names.extend(template_names(default))
        i = end


def references_secret(value):
    """True when a template (or a list of them) can read {key}."""
    if isinstance(value, list):
        return any(references_secret(v) for v in value)
    return isinstance(value, str) and "key" in template_names(value)


def expand(text, lookup):
    """Expand {name} / {name:-default}; lookup(name) -> str or None."""
    out = []
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        name, default, end = _split_template(text, j)
        value = lookup(name)
        if (value is None or value == "") and default is not None:
            value = expand(default, lookup)
        out.append(value or "")
        i = end
    result = "".join(out)
    return result


def expand_home(path, home):
    if path == "~":
        return home
    if path.startswith("~/"):
        return os.path.join(home, path[2:])
    return path


# ---------------------------------------------------------------- model

def load(path=None):
    path = path or PROVIDERS_FILE
    try:
        with open(path, "rb") as handle:
            data = _toml.load(handle)
    except OSError as exc:
        raise KindsError("cannot read %s: %s" % (path, exc.strerror))
    except ValueError as exc:  # tomllib.TOMLDecodeError and TOMLError
        raise KindsError("%s is not valid TOML: %s" % (path, exc))
    model = Model(data, path)
    model.validate()
    return model


class Model(object):
    def __init__(self, data, path):
        self.data = data
        self.path = path
        self.clis = data.get("clis", {})
        self.providers = data.get("providers", {})
        self.kinds = data.get("kinds", {})

    # -- validation: every rule a data entry must follow ------------------
    def validate(self):
        problems = []

        def bad(msg):
            problems.append(msg)

        if self.data.get("schema") != SCHEMA:
            bad("schema must be %d" % SCHEMA)
        for cname, cli in sorted(self.clis.items()):
            where = "clis.%s" % cname
            for field in ("name", "executable", "isolation", "auto", "interactive", "roots"):
                if field not in cli:
                    bad("%s: missing %s" % (where, field))
            if cli.get("isolation") not in ISOLATIONS:
                bad("%s: isolation must be one of %s" % (where, ", ".join(ISOLATIONS)))
            trust = cli.get("trust")
            if trust is not None and (not isinstance(trust, dict) or trust.get("format") not in ("claude-json", "codex-toml", "grok-toml")
                                      or ":" not in str(trust.get("file", ""))):
                bad("%s.trust: needs file = '<root>:<path>' and format claude-json, codex-toml or grok-toml" % where)
            token = cli.get("profile_token_var")
            if token is not None and (not isinstance(token, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", token)):
                bad("%s: profile_token_var must be an UPPER_CASE variable name" % where)
            if cli.get("isolation") == "env" and not cli.get("home_env"):
                bad("%s: isolation 'env' needs home_env" % where)
            home_dir = cli.get("home_dir")
            if cli.get("isolation") == "home" and (not isinstance(home_dir, str) or not home_dir.startswith(".")
                                                   or "/" in home_dir or "\\" in home_dir or home_dir in (".", "..")):
                bad("%s: isolation 'home' needs home_dir, one dot-directory of HOME (e.g. .gemini)" % where)
            roots = cli.get("roots", {})
            if "home" not in roots:
                bad("%s.roots: missing home" % where)
            for rname, root in roots.items():
                if not isinstance(root, dict) or "default" not in root or "profile" not in root:
                    bad("%s.roots.%s: needs default and profile" % (where, rname))
            for seg in cli.get("interactive", []):
                if seg.startswith("{") and seg.strip("{}") not in ("provider", "session", "auto"):
                    bad("%s.interactive: unknown segment %s" % (where, seg))
            session = cli.get("session", {})
            for key in session:
                if key not in SESSION_KEYS:
                    bad("%s.session: unknown key %s" % (where, key))
            if "continue" not in session and session.get("continue_strategy") not in CONTINUE_STRATEGIES:
                bad("%s.session: needs continue or a known continue_strategy" % where)
            if session.get("last") not in (None, "continue", "list"):
                bad("%s.session.last must be continue or list" % where)
            if session.get("last") == "list" and "list" not in session:
                bad("%s.session: last = list needs list" % where)
            run = cli.get("run", {})
            for field in ("argv", "json", "result"):
                if field not in run:
                    bad("%s.run: missing %s" % (where, field))
            if run.get("result") not in RESULT_EXTRACTORS:
                bad("%s.run.result must be one of %s" % (where, ", ".join(RESULT_EXTRACTORS)))
            if "{prompt}" not in run.get("argv", []):
                bad("%s.run.argv: needs {prompt}" % where)
            if "resume" in run and not (isinstance(run["resume"], list) and "{prompt}" in run["resume"]
                                        and any("{id}" in str(a) for a in run["resume"])):
                bad("%s.run.resume: a list with {id} and {prompt}" % where)
            if "image" in run and not (isinstance(run["image"], list) and "{file}" in run["image"]):
                bad("%s.run.image: a list with {file}" % where)
            if "session" in run and not (isinstance(run["session"], str) and run["session"]):
                bad("%s.run.session: the JSON field that names the session" % where)
            for problem in media_problems(cli.get("media", {}), roots):
                bad("%s.media%s" % (where, problem))
            for field, value in (("ask", cli.get("ask", [])), ("ask_conflicts", cli.get("ask_conflicts", [])),
                                 ("run.ask", run.get("ask", [])), ("ask_value_opts", cli.get("ask_value_opts", [])),
                                 ("run.own", run.get("own", []))):
                if not isinstance(value, list) or not all(isinstance(v, str) and v and "{" not in v for v in value):
                    bad("%s.%s: must be a list of literal arguments" % (where, field))
            ask_values = cli.get("ask_values", {})
            if not isinstance(ask_values, dict) or not all(
                    isinstance(k, str) and k.startswith("-") and isinstance(v, list) and all(isinstance(x, str) for x in v)
                    for k, v in ask_values.items()):
                bad("%s.ask_values: must map an option to the list of values allowed under the opt-out" % where)
            ask_config = cli.get("ask_config", {})
            if not isinstance(ask_config, dict) or set(ask_config) - {"options", "keys"} or not all(
                    isinstance(ask_config.get(f, []), list) for f in ("options", "keys")):
                bad("%s.ask_config: needs options and keys lists" % where)
            for flag in ("ask_clusters", "ask_single_dash_long"):
                if not isinstance(cli.get(flag, False), bool):
                    bad("%s.%s must be true or false" % (where, flag))
            ask_yield = cli.get("ask_yield", {})
            if not isinstance(ask_yield, dict) or not all(
                    k in cli.get("ask", []) and isinstance(v, list) and all(isinstance(x, str) for x in v)
                    for k, v in ask_yield.items()):
                bad("%s.ask_yield: must map an option of ask to the user spellings that replace it" % where)
            if cli.get("ask") and cli.get("session", {}).get("standalone"):
                # A standalone session mode returns before {auto}: it would
                # silently skip the ask flag.
                bad("%s: a CLI with an ask flag cannot have standalone session modes" % where)
            if references_secret(cli.get("auto", [])) or references_secret(run.get("argv", [])):
                bad("%s: {key} is only allowed in a kind's env, args or pre" % where)
            install = cli.get("install", {})
            if install.get("channel") not in INSTALL_CHANNELS:
                bad("%s.install.channel must be one of %s" % (where, ", ".join(INSTALL_CHANNELS)))
            for problem in install_problems(install):
                bad("%s.install: %s" % (where, problem))
            keychain = cli.get("login", {}).get("keychain", [])
            if not isinstance(keychain, list) or not all(isinstance(e, dict) and isinstance(e.get("service"), str)
                                                         and e["service"] and set(e) <= {"service", "account", "profile", "shared"}
                                                         and e.get("profile", True) is True and e.get("shared", True) is True
                                                         and not (e.get("profile") and e.get("shared"))
                                                         for e in keychain):
                bad("%s.login.keychain: a list of { service, account?, profile? | shared? } tables" % where)
            for ref in (cli.get("login", {}).get("files", []) + cli.get("login", {}).get("token_files", [])
                        + cli.get("hooks", {}).get("files", [])):
                if ref.split(":", 1)[0] not in roots:
                    bad("%s: %s names an unknown root" % (where, ref))
            if cli.get("lease", "shared") not in LEASES:
                bad("%s.lease: one of %s" % (where, ", ".join(LEASES)))
            daemon = cli.get("daemon")
            if daemon is not None:
                if not {"record", "executable", "off", "env"} <= set(daemon) <= {"record", "executable", "off", "env", "marker"} \
                        or not all(isinstance(daemon[f], str) and daemon[f] for f in ("record", "executable", "env")) \
                        or not isinstance(daemon["off"], list) or not daemon["off"] \
                        or not isinstance(daemon.get("marker", []), list) \
                        or not all(isinstance(a, str) and a for a in daemon.get("marker", [])) \
                        or ("marker" in daemon and not any("{account}" in a for a in daemon["marker"])):
                    bad("%s.daemon: a table of record, executable, off (a list), env and an optional marker "
                        "(a list naming {account})" % where)
                else:
                    for ref in (daemon["record"], daemon["executable"]):
                        if ref.split(":", 1)[0] not in roots:
                            bad("%s.daemon: %s names an unknown root" % (where, ref))
            if "usage" in cli:
                for problem in usage_problems(cli["usage"], roots=roots):
                    bad("%s.usage: %s" % (where, problem))
        for pname, prov in sorted(self.providers.items()):
            where = "providers.%s" % pname
            if not prov.get("key", "").isupper():
                bad("%s: key must be an upper-case variable name" % where)
            for var in prov.get("vars", {}).values():
                if references_secret(var):
                    bad("%s.vars: {key} is not allowed in a variable" % where)
            if "usage" in prov:
                for problem in usage_problems(prov["usage"], provider=True):
                    bad("%s.usage: %s" % (where, problem))
        for kname, kind in sorted(self.kinds.items()):
            where = "kinds.%s" % kname
            cli = self.clis.get(kind.get("cli"))
            if cli is None:
                bad("%s: unknown cli %r" % (where, kind.get("cli")))
                continue
            if kind.get("provider") and kind["provider"] not in self.providers:
                bad("%s: unknown provider %r" % (where, kind["provider"]))
            if not kname.startswith(kind["cli"]):
                bad("%s: a kind is named <cli> or <cli>-<provider>" % where)
            uses_key = references_secret(list(kind.get("env", {}).values())) \
                or references_secret(kind.get("args", [])) or references_secret(kind.get("pre", []))
            if uses_key and not kind.get("provider"):
                bad("%s: {key} needs a provider" % where)
            if (references_secret(kind.get("args", [])) or references_secret(kind.get("pre", []))) \
                    and not cli.get("secret_argv"):
                bad("%s: a key on the command line is only allowed for a CLI marked secret_argv" % where)
            context = kind.get("context_file")
            if context is not None:
                names = context.get("names") if isinstance(context, dict) else None
                if (not isinstance(context, dict) or set(context) - {"flag", "names", "max_bytes"}
                        or not isinstance(context.get("flag"), str) or not context["flag"].startswith("-")
                        or "{" in context["flag"]
                        or not isinstance(names, list) or not names
                        or not all(isinstance(n, str) and n and "/" not in n and "\\" not in n and n not in (".", "..")
                                   for n in names)
                        or isinstance(context.get("max_bytes", 1), bool)
                        or not isinstance(context.get("max_bytes", 1), int) or context.get("max_bytes", 1) < 1):
                    bad("%s.context_file: { flag = \"--option\", names = [\"FILE\", …], max_bytes? }" % where)
            writer = kind.get("writer")
            if writer is not None:
                if writer.get("type") not in WRITER_TYPES:
                    bad("%s.writer.type must be one of %s" % (where, ", ".join(WRITER_TYPES)))
                if not kind.get("provider"):
                    bad("%s.writer needs a provider" % where)
                for value in writer.values():
                    if references_secret(value if isinstance(value, (list, str)) else ""):
                        bad("%s.writer: a writer never receives {key}" % where)
        if problems:
            raise KindsError("%s: %s" % (self.path, "; ".join(problems)))

    # -- lookups ----------------------------------------------------------
    def kind_names(self):
        return sorted(self.kinds)

    def cli_names(self):
        return sorted(self.clis)

    def canonical(self, name):
        """A CLI's command names its canonical kind: `agy` is `antigravity`,
        `agent` and `cursor-agent` are `cursor` (the executable and the
        names its install links). Any other name is returned unchanged."""
        if name in self.kinds or name in self.clis:
            return name
        target = self.user_aliases().get(name)
        if target:
            return target
        for cli_name, cli in sorted(self.clis.items()):
            commands = [cli.get("executable")] + list(cli.get("install", {}).get("links", {}))
            if name in commands and cli_name in self.kinds:
                return cli_name
        return name

    def user_aliases(self, env=None):
        """Kind names of the user's own (AGENTKIT_KIND_ALIASES in the env
        file: `claude-qwen=claude-local pi-qwen=pi-local`, separated by
        spaces or commas). An alias never shadows a kind, a CLI or a CLI's
        command (`agy`, `agent`), and must name a kind; anything else is
        refused with the reason, as a usage error."""
        raw = (env if env is not None else os.environ).get("AGENTKIT_KIND_ALIASES") or ""
        commands = set()
        for cli in self.clis.values():
            commands.add(cli.get("executable"))
            commands.update(cli.get("install", {}).get("links", {}))
        aliases = {}
        for item in raw.replace(",", " ").split():
            alias, sep, target = item.partition("=")
            if not sep or not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", alias):
                raise common.AkError("AGENTKIT_KIND_ALIASES: '%s' is not <alias>=<kind>" % item)
            if alias in self.kinds or alias in self.clis or alias in commands:
                raise common.AkError("AGENTKIT_KIND_ALIASES: '%s' is already a kind" % alias)
            if target not in self.kinds:
                raise common.AkError("AGENTKIT_KIND_ALIASES: '%s' names no kind ('%s')" % (alias, target))
            aliases[alias] = target
        return aliases

    def kind(self, name):
        name = self.canonical(name)
        if name not in self.kinds:
            raise KindsError("unknown kind '%s'. Kinds: %s" % (name, " ".join(self.kind_names())))
        return Kind(self, name)

    def cli_usage(self, cli_name):
        """The `[clis.<cli>.usage]` table, or None when the CLI has none."""
        return self.clis.get(cli_name, {}).get("usage")

    def provider_usage(self, provider_name):
        """The `[providers.<id>.usage]` table, or None."""
        return self.providers.get(provider_name, {}).get("usage")

    def cli_of(self, name):
        """The CLI family for a kind or CLI name (claude-glm -> claude)."""
        name = self.canonical(name)
        if name in self.clis:
            return name
        if name in self.kinds:
            return self.kinds[name]["cli"]
        raise KindsError("unknown CLI or kind '%s'. CLIs: %s" % (name, " ".join(self.cli_names())))


class Kind(object):
    def __init__(self, model, name):
        self.model = model
        self.name = name
        self.data = model.kinds[name]
        self.cli_name = self.data["cli"]
        self.cli = model.clis[self.cli_name]
        self.provider_name = self.data.get("provider")
        self.provider = model.providers.get(self.provider_name) if self.provider_name else None

    @property
    def executable(self):
        return self.cli["executable"]

    @property
    def key_var(self):
        return self.provider["key"] if self.provider else None

    @property
    def key_optional(self):
        return bool(self.data.get("key_optional"))

    def static(self):
        """Everything about the kind that is safe to print (no env values)."""
        return {
            "kind": self.name,
            "cli": self.cli_name,
            "executable": self.executable,
            "herdr_kind": self.cli.get("herdr_kind"),
            "provider": self.provider_name,
            "key": self.key_var,
            "key_optional": self.key_optional,
            "auto": list(self.cli["auto"]),
            "ask": list(self.cli.get("ask", [])),
            "isolation": self.cli["isolation"],
            "home_env": self.cli.get("home_env"),
        }


# -------------------------------------------------------------- resolve

class Context(object):
    """Variable lookup for one launch: env (upper case), provider and kind
    variables, roots, and the per-call specials (id, prompt, …)."""

    def __init__(self, kind, env, home, profile_dir=None, profile_label="@default",
                 specials=None, allow_secret=False):
        if profile_dir is None:
            # @default reads the CLI's own home, never a profile that a home
            # variable inherited from a profile launch points at.
            import profiles
            native = profiles.native_env(kind.cli_name, kind.cli, env)
            if native.get("HOME") != env.get("HOME"):
                home = native["HOME"]
            env = native
        self.kind = kind
        self.env = env
        self.home = home
        self.profile_dir = profile_dir
        self.profile_label = profile_label
        self.specials = dict(specials or {})
        self.allow_secret = allow_secret
        self._vars = {}
        self._resolving = set()

    def root(self, name):
        roots = self.kind.cli["roots"]
        if name not in roots:
            raise KindsError("%s has no root %r" % (self.kind.cli_name, name))
        entry = roots[name]
        text = entry["profile"] if self.profile_dir else entry["default"]
        return os.path.normpath(expand_home(self.expand(text), self.home))

    def ref_path(self, ref):
        """'root:relative/path' -> absolute path."""
        root, _, rel = ref.partition(":")
        return os.path.join(self.root(root), rel)

    def lookup(self, name):
        if name == "key":
            if not self.allow_secret:
                raise SecretReference("this value needs the provider key, which is never printed")
            var = self.kind.key_var
            return self.env.get(var, "") if var else ""
        if name.isupper() or name[0].isupper():
            return self.env.get(name)
        if name == "dir":
            return self.profile_dir or ""
        if name == "kind":
            return self.kind.name
        if name == "profile":
            return self.profile_label
        if name.startswith("root."):
            return self.root(name[5:])
        if name in self.specials:
            return self.specials[name]
        if name in self._vars:
            return self._vars[name]
        source = None
        if name == "models" and self.kind.data.get("writer", {}).get("type") == "pi":
            return self._pi_models()
        if self.kind.provider and name in self.kind.provider.get("vars", {}):
            source = self.kind.provider["vars"][name]
        if source is None:
            raise KindsError("kinds.%s: template variable {%s} is not defined" % (self.kind.name, name))
        if name in self._resolving:
            raise KindsError("kinds.%s: variable {%s} refers to itself" % (self.kind.name, name))
        self._resolving.add(name)
        try:
            value = self.expand(source)
        finally:
            self._resolving.discard(name)
        self._vars[name] = value
        return value

    def _pi_models(self):
        writer = self.kind.data["writer"]
        seen = []
        for spec in writer.get("models", []):
            mid = self.expand(spec).partition(":")[0]
            ref = "%s/%s" % (writer["provider_id"], mid)
            if mid and ref not in seen:
                seen.append(ref)
        return ",".join(seen)

    def expand(self, text):
        return expand(text, self.lookup)

    def expand_list(self, items, segments=None):
        """Expand an argv template; whole-element {segment} -> list."""
        out = []
        for item in items:
            if item.startswith("{") and item.endswith("}") and item[1:-1] in SEGMENTS:
                out.extend((segments or {}).get(item[1:-1], []))
            else:
                out.append(self.expand(item))
        return out


def missing_requirements(kind, env):
    """Variables a provider requires that are not set, as display names."""
    missing = []
    if not kind.provider:
        return missing
    for req in kind.provider.get("require", []):
        options = req.split("|")
        if not any(env.get(opt) for opt in options):
            missing.append(" or ".join(options))
    return missing


def provider_env(kind, ctx, include_secret):
    """The kind's env entries, expanded. Entries that read {key} are
    included only when include_secret; empty values are dropped. Returns
    (env dict, names of skipped secret entries)."""
    env = {}
    skipped = []
    for name, template in sorted(kind.data.get("env", {}).items()):
        if references_secret(template) and not include_secret:
            skipped.append(name)
            continue
        value = ctx.expand(template)
        if value:
            env[name] = value
    return env, skipped


def main(argv):
    """Debug and test entry: list | show <kind> | check [file]."""
    import json
    cmd = argv[0] if argv else "list"
    try:
        if cmd == "check":
            load(argv[1] if len(argv) > 1 else None)
            print("ok")
            return 0
        model = load()
        if cmd == "list":
            print("\n".join(model.kind_names()))
            return 0
        if cmd == "show" and len(argv) == 2:
            print(json.dumps(model.kind(argv[1]).static(), indent=2, sort_keys=True))
            return 0
    except KindsError as exc:
        sys.stderr.write("kinds: %s\n" % exc)
        return 1
    sys.stderr.write("usage: kinds.py list | show <kind> | check [file]\n")
    return 2


def media_problems(media, roots):
    """What is wrong with a CLI's `media` tables: what it can generate, the
    code that collects it, and the files that show an account has the tool."""
    if not isinstance(media, dict) or set(media) - set(MEDIA_COLLECTORS):
        return [": only %s tables" % " and ".join(sorted(MEDIA_COLLECTORS))]
    problems = []
    for name, spec in sorted(media.items()):
        if not isinstance(spec, dict) or set(spec) - {"collector", "needs", "fix", "args"}:
            problems.append(".%s: collector, needs, fix and args only" % name)
            continue
        if spec.get("collector") not in MEDIA_COLLECTORS[name]:
            problems.append(".%s.collector must be one of %s" % (name, ", ".join(MEDIA_COLLECTORS[name])))
        needs = spec.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(r, str) and r.split(":", 1)[0] in roots and ":" in r
                                                  and ".." not in r for r in needs):
            problems.append(".%s.needs: a list of <root>:<path pattern>" % name)
        if not isinstance(spec.get("fix", ""), str):
            problems.append(".%s.fix: one line" % name)
        args = spec.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) and a and "{" not in a for a in args):
            problems.append(".%s.args: a list of literal arguments" % name)
    return problems


def usage_problems(table, roots=None, provider=False):
    """Every rule a `usage` table must follow (closed key set, https only,
    {token} only inside header values). Returns a list of messages."""
    problems = []
    if not isinstance(table, dict):
        return ["must be a table"]
    for key in table:
        if key not in USAGE_KEYS:
            problems.append("unknown key %s" % key)
    if "unsupported" in table:
        reason = table["unsupported"]
        if not isinstance(reason, str) or not reason.strip() or "\n" in reason:
            problems.append("unsupported needs a non-empty one-line reason")
        short = table.get("short")
        if short is not None and (not isinstance(short, str) or not short.strip() or "\n" in short
                                  or len(short) > USAGE_SHORT_MAX):
            problems.append("short needs a one-line note of at most %d characters" % USAGE_SHORT_MAX)
        others = [k for k in table if k not in ("unsupported", "note", "short")]
        if others:
            problems.append("unsupported excludes %s" % ", ".join(sorted(others)))
        return problems
    if table.get("adapter") not in USAGE_ADAPTERS:
        problems.append("adapter must be one of %s" % ", ".join(USAGE_ADAPTERS))
    url = table.get("url")
    if not isinstance(url, str) or not url.startswith("https://") or any(c in url for c in " {}\t\n"):
        problems.append("url must be a plain https:// URL")
    credential = table.get("credential")
    if credential not in USAGE_CREDENTIALS:
        problems.append("credential must be one of %s" % ", ".join(USAGE_CREDENTIALS))
    if provider and credential not in (None, "env") and credential in USAGE_CREDENTIALS:
        problems.append("a provider usage table reads its key from the environment (credential = \"env\")")
    headers = table.get("headers")
    if not isinstance(headers, dict) or not headers:
        problems.append("headers must be a non-empty table")
    else:
        carries_token = False
        for name, value in headers.items():
            if not isinstance(name, str) or not name or not all(c.isalnum() or c == "-" for c in name):
                problems.append("header name %r is not a plain token" % name)
            if not isinstance(value, str):
                problems.append("header %s must be a string" % name)
                continue
            try:
                names = template_names(value)
            except KindsError as exc:
                problems.append("header %s: %s" % (name, exc))
                continue
            if any(n != "token" for n in names):
                problems.append("header %s: only {token} may be used" % name)
            carries_token = carries_token or "token" in names
        if not carries_token:
            problems.append("a header must carry {token}")
    files = table.get("files")
    if credential == "file":
        if provider:
            problems.append("a provider usage table has no files")
        elif not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            problems.append("credential = \"file\" needs files")
        else:
            for ref in files:
                if ":" not in ref or ref.split(":", 1)[0] not in (roots or {}):
                    problems.append("files entry %s names an unknown root" % ref)
    elif files is not None:
        problems.append("files only goes with credential = \"file\"")
    keychain = table.get("keychain")
    if keychain is not None and (not isinstance(keychain, str) or not keychain.strip()):
        problems.append("keychain must be a non-empty service name")
    if "keychain_profile" in table and (table["keychain_profile"] is not True or keychain is None):
        problems.append("keychain_profile is true or absent, and needs keychain")
    if "short" in table:
        problems.append("short only goes with unsupported")
    timeout = table.get("timeout_s")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 60):
        problems.append("timeout_s must be an integer 1-60")
    return problems


def _is_hex64(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def install_problems(install):
    """What is wrong with one [clis.<cli>.install] table (empty when valid):
    an exact version, https URLs and, per channel, a digest for every
    platform it names — or an explicit `unverified` reason."""
    out = []
    channel = install.get("channel")
    unverified = install.get("unverified")
    if "unpinned" in install:
        out.append("`unpinned` is retired: pin a version and its digests, or state `unverified = \"<reason>\"`")
    if not install.get("version"):
        out.append("pin an exact version")
    if channel in ("binary", "tarball"):
        url = str(install.get("url", ""))
        if not url.startswith("https://") or "{platform}" not in url:
            out.append("url must be https and contain {platform}")
        plats = install.get("platforms", {})
        if not isinstance(plats, dict) or not plats:
            out.append("platforms must map at least one platform to its URL token")
            plats = {}
        for plat in plats:
            if plat not in PLATFORMS:
                out.append("unknown platform '%s' (one of %s)" % (plat, ", ".join(PLATFORMS)))
        sums = install.get("sha256", {})
        if not isinstance(sums, dict):
            out.append("sha256 must map platforms to digests")
            sums = {}
        if set(sums) - set(plats):
            out.append("sha256 names platforms that platforms does not")
        missing = [p for p in plats if not _is_hex64(sums.get(p))]
        if missing and not unverified:
            out.append("no 64-hex sha256 for %s (pin it, or state unverified)" % ", ".join(sorted(missing)))
        if channel == "tarball":
            if not str(install.get("into", "")).startswith("~/"):
                out.append("tarball needs `into` under ~/")
            links = install.get("links")
            if not links or not isinstance(links, dict):
                out.append("tarball needs `links` (name -> path inside `into`)")
            else:
                for name, rel in links.items():
                    if "/" in name or rel.startswith("/") or ".." in rel.split("/"):
                        out.append("links must be plain names to paths inside `into` (%s)" % name)
    elif channel == "npm":
        if not install.get("package"):
            out.append("npm needs package")
        integrity = str(install.get("integrity", ""))
        if not integrity.startswith("sha512-") and not unverified:
            out.append("npm needs integrity = \"sha512-…\" (the registry's dist.integrity), or state unverified")
    latest = install.get("latest")
    if latest is not None:
        if not isinstance(latest, dict) or latest.get("kind") not in ("npm", "manifest"):
            out.append("latest.kind must be npm or manifest")
        elif latest["kind"] == "manifest":
            for key in ("channel", "manifest"):
                url = str(latest.get(key, ""))
                if not url.startswith("https://"):
                    out.append("latest.%s must be an https URL" % key)
            if "{version}" not in str(latest.get("manifest", "")):
                out.append("latest.manifest must contain {version}")
    return out

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
