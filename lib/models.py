"""The model policy: which model every launch gets, by task class.

One file, `~/.config/agentkit/models.toml` (`AGENTKIT_MODELS` moves it), one
table per kind or per CLI:

    [claude]
    default = "sonnet"
    deny = ["haiku"]

    [claude.classes]
    reasoning = "opus"
    execution = "sonnet"

    [grok]
    floor = "4.5"

A kind's own table (`[claude-glm]`) wins, key by key, over its CLI's table
(`[claude]`). The model of a launch is decided in this order:

1. `deny` and `floor` are checked against whatever model is chosen, and they
   refuse: a forbidden model is a usage error (exit 2), never swapped for
   another one;
2. an explicit `--model NAME`;
3. `--class C`: the class's model;
4. `default`;
5. nothing: the CLI's own default — unless the table has a `deny` list or a
   `floor`, because then the kit cannot vouch for a default it cannot see,
   so the launch is refused until the table names a model.

A model the policy chose (not one the caller typed) can only be passed to a
CLI whose `model_flag` providers.toml declares; for any other CLI the launch
is refused and says why, rather than starting the CLI's own default.

Without the file nothing changes anywhere. Reading it never touches a key:
the file holds model names only.
"""

import fnmatch
import os
import re

import common
import tomlmini
from common import AkError, EXIT_USAGE

VAR = "AGENTKIT_MODELS"
CLASSES = ("reasoning", "execution")      # a closed set; a new class is a new interface minor
KEYS = ("default", "classes", "deny", "floor")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}$")
FLOOR = re.compile(r"^[0-9]+(\.[0-9]+)*$")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*")


def path(env):
    return env.get(VAR) or os.path.join(os.path.dirname(common.env_file()), "models.toml")


def _fail(where, why):
    raise AkError("%s: %s" % (where, why), EXIT_USAGE)


def load(env):
    """{table name: table} from the policy file; {} when there is none. A
    file that is not a valid policy is a usage error that names it."""
    source = path(env)
    try:
        with open(source, encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        _fail(source, "cannot be read (%s)" % (exc.strerror or exc.__class__.__name__))
    try:
        doc = tomlmini.loads(text)
    except Exception as exc:  # tomlmini raises its own error types
        _fail(source, "is not valid TOML (%s)" % exc)
    for table, rules in doc.items():
        _check(source, table, rules)
    return doc


def _model_name(source, where, value):
    if not isinstance(value, str) or not NAME.match(value):
        _fail(source, "%s must be a model name, got %r" % (where, value))
    return value


def _check(source, table, rules):
    where = "[%s]" % table
    if not isinstance(rules, dict):
        _fail(source, "%s must be a table" % where)
    for key in rules:
        if key not in KEYS:
            _fail(source, "%s has an unknown key '%s' (known: %s)" % (where, key, ", ".join(KEYS)))
    if "default" in rules:
        _model_name(source, where + " default", rules["default"])
    classes = rules.get("classes", {})
    if not isinstance(classes, dict):
        _fail(source, "%s classes must be a table" % where)
    for name, model in classes.items():
        if name not in CLASSES:
            _fail(source, "%s classes: unknown class '%s' (known: %s)" % (where, name, ", ".join(CLASSES)))
        _model_name(source, "%s classes.%s" % (where, name), model)
    deny = rules.get("deny", [])
    if not isinstance(deny, list) or not all(isinstance(p, str) and p.strip() for p in deny):
        _fail(source, "%s deny must be a list of model names or patterns" % where)
    if "floor" in rules and not (isinstance(rules["floor"], str) and FLOOR.match(rules["floor"])):
        _fail(source, "%s floor must be a version such as \"4.5\", got %r" % (where, rules["floor"]))


def rules_for(doc, kind):
    """The rules that apply to a kind: its CLI's table, overridden key by key
    by the kind's own table."""
    rules = dict(doc.get(kind.cli_name, {}))
    if kind.name != kind.cli_name:
        own = doc.get(kind.name, {})
        classes = dict(rules.get("classes", {}))
        classes.update(own.get("classes", {}))
        rules.update(own)
        if classes:
            rules["classes"] = classes
    return rules


def version_of(model):
    """(4, 5) for grok-4.5 or glm-5.4[1m]; None when the name holds no version."""
    found = VERSION.search(re.sub(r"\[[^\]]*\]", "", model))
    return tuple(int(p) for p in found.group(0).split(".")) if found else None


def _below(version, floor):
    width = max(len(version), len(floor))
    return version + (0,) * (width - len(version)) < floor + (0,) * (width - len(floor))


def check_class(klass):
    if klass is not None and klass not in CLASSES:
        raise AkError("--class takes one of %s, got '%s'" % (", ".join(CLASSES), klass), EXIT_USAGE)
    return klass


def resolve(model, kind_name, env, explicit=None, klass=None, headless=False):
    """The model to pass for this launch, or None to leave the CLI's own
    default. Raises AkError(2) when the policy refuses it."""
    check_class(klass)
    kind = model.kind(model.canonical(kind_name))
    doc = load(env)
    rules = rules_for(doc, kind)
    chosen, source = explicit, "--model"
    if chosen is None and klass is not None:
        chosen, source = rules.get("classes", {}).get(klass), "class %s" % klass
    if chosen is None:
        chosen, source = rules.get("default"), "default"
    guarded = bool(rules.get("deny")) or "floor" in rules
    where = "%s (%s)" % (kind.name, path(env))
    if chosen is None:
        if guarded:
            raise AkError("the model policy for %s has a deny list or a floor but names no model to pass; "
                          "set default (or a model for each class)" % where, EXIT_USAGE)
        return None
    for pattern in rules.get("deny", []):
        if fnmatch.fnmatchcase(chosen.lower(), pattern.lower()):
            raise AkError("model '%s' (%s) is denied by the model policy for %s" % (chosen, source, where), EXIT_USAGE)
    if "floor" in rules:
        floor = tuple(int(p) for p in rules["floor"].split("."))
        version = version_of(chosen)
        if version is None or _below(version, floor):
            raise AkError("model '%s' (%s) is below the floor %s of the model policy for %s"
                          % (chosen, source, rules["floor"], where), EXIT_USAGE)
    declared = "model_flag" in kind.cli
    if not declared and (headless or explicit is None):
        raise AkError("ak does not know how %s takes a model (no model_flag in providers.toml), so it cannot "
                      "apply the model policy for %s; remove that table or set the model in %s itself"
                      % (kind.cli.get("name", kind.cli_name), where, kind.cli_name), EXIT_USAGE)
    return chosen
