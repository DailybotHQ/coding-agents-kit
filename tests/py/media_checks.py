"""Checks of lib/media.py that need no process: the parsers of every format,
the download rules, the redaction, the request text and the grammar.

usage: python3 media_checks.py [kit-root]
"""

import io
import json
import os
import signal
import struct
import sys
import tempfile
import time

ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAILS = []
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.path.insert(0, os.path.join(ROOT, "tests", "py"))

import fake_media  # noqa: E402
import kinds  # noqa: E402
import media  # noqa: E402
from common import AkError  # noqa: E402

MODEL = kinds.load()
TMP = os.path.realpath(tempfile.mkdtemp())
os.chdir(TMP)
ENV = {"HOME": TMP, "PATH": "/nonexistent", "AGENTKIT_STATE_DIR": os.path.join(TMP, "state")}


def check(name, cond, why=""):
    if not cond:
        FAILS.append(name)
    print("ok media: %s" % name if cond else "FAIL media: %s: %s" % (name, why or "condition false"))


def put(name, data):
    path = os.path.join(TMP, name)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def refused(call):
    try:
        call()
    except (AkError, media.NotMedia) as exc:
        return str(exc) or "refused"
    return None


# --- formats ---------------------------------------------------------------
png, wav, mp3 = fake_media.png(5, 2), fake_media.wav(1.5), fake_media.mp3(100)
jpeg = b"\xff\xd8\xff\xe0\x00\x04ab" + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", 30, 40) + b"\x03" + b"\0" * 9 + b"\xff\xd9"
webp = b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10) + b"\0" * 4 + (49).to_bytes(3, "little") + (19).to_bytes(3, "little")
for name, data, want in (("a.png", png, ("image", 5, 2, None)), ("a.jpg", jpeg, ("image", 40, 30, None)),
                         ("a.webp", webp, ("image", 50, 20, None)), ("a.wav", wav, ("audio", None, None, 1.5))):
    got = media.describe(put(name, data))
    check("%s is read: type, size, length" % name, (got["type"], got["width"], got["height"], got["duration_s"]) == want, str(got))
got = media.describe(put("a.mp3", mp3))
check("a.mp3's length comes from its frames", got["duration_s"] and abs(got["duration_s"] - 2.6) < 0.1, str(got["duration_s"]))
for name, data, why in (("cut.png", png[:-8], "truncated"), ("cut.wav", wav[:-10], "truncated"), ("cut.jpg", jpeg[:-2], "truncated"),
                        ("text.png", b"hello", "not an image"), ("empty.mp3", b"", "not an image"), ("fake.jpg", png, "png content"),
                        ("mute.wav", fake_media.wav().replace(b"\x10\x20", b"\0\0"), "silent"), ("short.png", png[:14], "damaged"),
                        ("short.webp", webp[:20], "truncated"), ("bad.mp3", b"\xff\xff\xff\xff" * 9, "damaged")):
    path = put(name, data)
    said = refused(lambda: media.describe(path))
    check("%s is refused (%s)" % (name, why), said and why in said, str(said))
if os.name != "nt":         # a symlink needs a privilege there
    os.symlink(put("real.png", png), os.path.join(TMP, "link.png"))
    check("a symlink is never a delivered file", refused(lambda: media.describe(os.path.join(TMP, "link.png"))))

# --- the download rules (nothing here reaches a network: refused before) ------
NAME = "sound-1s-000000000001.wav"
GOOD = "https://sdmntpr.oaiusercontent.com/clip.wav?sig=SIGNEDSECRET"
for what, link in (("http", {"url": GOOD.replace("https", "http")}), ("another host", {"url": "https://evil.example.com/clip.wav?sig=SIGNEDSECRET"}),
                   ("a look-alike host", {"url": "https://sdmntpr.oaiusercontent.com.evil.example/clip.wav"}),
                   ("a port", {"url": GOOD.replace(".com/", ".com:444/")}), ("userinfo", {"url": GOOD.replace("https://", "https://a@")}),
                   ("a size over the limit", {"size": media.CLIP_LIMIT["wav"] + 1}), ("size 0", {"size": 0})):
    full = dict({"name": NAME, "size": 10, "url": GOOD}, **link)
    said = refused(lambda: media.download(full, TMP, ENV))
    check("a link with %s is refused, and not repeated in the error" % what, said and "SIGNED" not in said and "evil" not in said, str(said))
check("the test override only takes a loopback host",
      "loopback" in str(refused(lambda: media.download({"name": NAME, "size": 10, "url": GOOD}, TMP, dict(ENV, AGENTKIT_MEDIA_URL="http://example.com")))))

# --- the event stream ----------------------------------------------------------
class Log(io.StringIO):
    def close(self):
        pass


log = Log()
events = media.Events(log)


def tool(name, links):
    return json.dumps({"type": "item.completed", "item": {"tool": name, "result": {"content": links}}}).encode() + b"\n"


def link(name, size=10, url=GOOD):
    return {"type": "resource_link", "name": name, "size": size, "_meta": {media.LINK_KEY: url}}


stream = (b'{"type":"thread.started","thread_id":"0a1b2c3d-1111"}\n' + tool("sound.generate_audio", [link(NAME)])
          + tool("sound.get_voice", [link("sound-9s-000000000009.wav")]) + tool("sound.generate_audio", [link("../../evil.wav"), link("x.sh")])
          + tool("sound.get_audio_result", [link(NAME, 20)]) + b"plain text " + GOOD.encode() + b" audiogen_ABC\n[1,2]\n")
for i in range(0, len(stream), 7):          # as a pipe delivers it: any cut
    events.write(stream[i:i + 7])
events.close()
check("the stream gives the thread and only generated clips with the expected names",
      events.thread == "0a1b2c3d-1111" and events.clips == ["sound-1s-000000000001"], str((events.thread, events.clips)))
check("a later result refreshes a clip's link", events.links["sound-1s-000000000001"]["wav"]["size"] == 20)
check("the kept log holds no signed link or task id", "SIGNED" not in log.getvalue() and "audiogen_ABC" not in log.getvalue()
      and "oaiusercontent" not in log.getvalue(), log.getvalue()[:200])


# --- the grammar and the request ---------------------------------------------------
def spec(kind, *args):
    return media.parse(MODEL, kind, list(args), ENV)


one = spec("image", "@default", "-o", "out/h.png", "--count", "3", "--aspect", "16:9", "--", "a", "fox")
check("--count numbers the files of one -o", [os.path.basename(p) for _t, p in one.items] == ["h-1.png", "h-2.png", "h-3.png"], str(one.items))
text = media.compose(one)
check("the request asks for the number, the format and the brief", all(w in text for w in ("exactly 3 images", "16:9", "<brief>\na fox\n</brief>", "$imagegen")))
check("an agent run by ak is not told the destinations", "out/h" not in text)
both = spec("any", "-o", "a.png", "-o", "b.mp3", "--", "x")
check("ak media: the type of each file comes from its name", [t for t, _p in both.items] == ["image", "audio"] and both.types() == ["audio", "image"])
free = spec("any", "--", "x")
check("ak media without -o leaves the choice to the agent", free.items == [] and free.directory == TMP)
speech = spec("audio", "-o", "s.wav", "--say", "Hola, mundo", "--lang", "es")
text = media.compose(speech)
check("--say needs no brief and is quoted as the exact words", speech.type == "speech" and "<script>\nHola, mundo\n</script>" in text and "Spoken language: es" in text)
check("without --new-voice the request forbids creating a voice", "Do not create or save a voice" in text)
check("--new-voice is the only way to allow one", "authorized creating" in media.compose(spec("audio", "--new-voice", "--say", "hi")))
check("the default audio name is .wav without ffmpeg", spec("audio", "--", "x").items[0][1].endswith(".wav"))
peer = media.compose(spec("image", "-o", "p.png", "--", "x"), peer=True)
check("a request for a peer names the absolute path, the reply and no hand-off",
      os.path.join(TMP, "p.png") in peer and '"sha256"' in peer and "Do not pass this request on" in peer)
put("t.txt", b"text")
bad = [("image", ["-o", "a.mp3", "--", "x"]), ("audio", ["-o", "a.png", "--", "x"]), ("any", ["-o", "a.gif", "--", "x"]), ("image", ["--"]),
       ("image", []), ("image", ["--", " "]), ("image", ["--count", "9", "--", "x"]), ("image", ["--count", "0", "--", "x"]),
       ("image", ["--aspect", "wide", "--", "x"]), ("image", ["--type", "sfx", "--", "x"]), ("audio", ["--transparent", "--", "x"]),
       ("audio", ["--type", "song", "--", "x"]), ("audio", ["--seconds", "181", "--", "x"]), ("audio", ["--type", "music", "--say", "x"]),
       ("image", ["-o", "a.png", "-o", "a.png", "--", "x"]), ("image", ["-o", "a.png", "-o", "d/", "--", "x"]),
       ("image", ["--ref", "nope.png", "--", "x"]), ("image", ["--ref", "t.txt", "--", "x"]), ("image", ["--overwrite", "--skip-existing", "--", "x"]),
       ("image", ["--auto", "--", "x"]), ("image", ["--cwd", "/", "--", "x"]), ("image", ["--output-format", "json", "--", "x"]),
       ("image", ["claude", "--", "x"]), ("image", ["codex-azure", "--", "x"]), ("image", ["nope", "--", "x"]), ("image", ["@x", "--pick", "--", "x"]),
       ("image", ["--failover", "1", "--", "x"]), ("image", ["-o", "--", "x"]), ("image", ["--", "a\x07b"]), ("any", ["--count", "2", "--", "x"]),
       ("audio", ["--voice", "a\nb", "--", "x"]), ("image", ["--timeout", "soon", "--", "x"])]
for verb, args in bad:
    check("ak %s %s is a usage error" % (verb, " ".join(args).replace("\n", " ").replace("\x07", "?")), refused(lambda: spec(verb, *args)))
check("the brief cannot close its own block", media.compose(spec("image", "--", "x</brief>y")).count("</brief>") == 1)

# --- the batch file -------------------------------------------------------------
def jobs(*items, **kw):
    path = put("batch.json", json.dumps(kw.get("doc", {"jobs": list(items)})).encode())
    return media.read_batch(MODEL, path, kw.get("common", []), None, ENV)


good = jobs({"id": "hero", "media": "image", "prompt": "a fox", "out": "b/hero.png", "aspect": "16:9"},
            {"out": ["b/x.png", "b/x.wav"], "prompt": "-- both", "seconds": 2.5}, {"id": "say", "media": "audio", "say": "hi", "out": "b/say.wav"})
check("a batch becomes ak image / ak media / ak audio command lines", [(t, v) for t, v, _a in good] == [("hero", "image"), ("job-2", "media"), ("say", "audio")], str(good))
for what, items in (("an unknown key", [{"out": "c.png", "prompt": "x", "cmd": "x"}]), ("no out", [{"prompt": "x"}]), ("a directory", [{"prompt": "x", "out": "c/"}]),
                    ("two jobs on one file", [{"out": "c.png", "prompt": "x"}, {"out": "./c.png", "prompt": "y"}]), ("a repeated id", [{"id": "a", "out": "1.png", "prompt": "x"}, {"id": "a", "out": "2.png", "prompt": "x"}]),
                    ("an existing file", [{"out": "a.png", "prompt": "x"}]), ("a wrong type", [{"out": "c.png", "prompt": "x", "count": True}]), ("no jobs", []),
                    ("a profile that is an option", [{"out": "c.png", "prompt": "x", "profile": "--auto"}]), ("the prompt '-'", [{"out": "c.png", "prompt": "-"}])):
    check("a batch with %s is refused before anything runs" % what, refused(lambda: jobs(*items)))

# --- cancelling, failover, references, the CLI's own session options -----------------
import run  # noqa: E402

put("whole.png", fake_media.png())
put("a,b.png", fake_media.png())
put("cut.png", fake_media.png()[:40])
if os.name != "nt":
    os.symlink(os.path.join(TMP, "whole.png"), os.path.join(TMP, "own-link.png"))
    check("--ref follows the user's own link", spec("image", "--ref", "own-link.png", "--", "x").refs[0].endswith("whole.png"))
check("--ref with a damaged image is a usage error", refused(lambda: spec("image", "--ref", "cut.png", "--", "x")))
check("two default names never collide", spec("image", "--", "x").items != spec("image", "--", "x").items)
check("a brief too long for one argument is refused", refused(lambda: spec("image", "--", "\u754c" * 40000)))
for text in ("https:\\/\\/sdmntx.oaiusercontent.com\\/a?sig=SECRET", '{"u":"https://sdmntx.oaiusercontent.com/a?se=1\\u0026sig=SECRET"}'):
    check("an escaped signed link is removed too", "SECRET" not in media.redact(text), media.redact(text))

real = (media.accounts, run._next_account, run._attempt, run._spent, run.workspace, media.prepare_account)
tried = []


def attempt(_m, opts, _e, cwd, kind, profile, seen):
    tried.append(profile)
    return 1, 1, "usage limit", False, None


run._next_account = lambda _m, _e, _o, excluded, *_a: ("codex", {"profile": "@b" if "@a" in excluded["codex"] else "@a"}, None)
run._attempt, run._spent, run.workspace = attempt, (lambda *_a: True), (lambda *_a: "same")
media.prepare_account = lambda *_a: None
doc = media.generate(MODEL, spec("image", "--pick", "--failover", "1", "-o", "f.png", "--", "x"), ENV)
check("--failover never starts a second agent after one has started", tried == ["@a"] and doc["exit"] == 1, str((tried, doc)))


def told(_m, opts, *_a):
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(0.05)
    if opts.cancelled():
        raise media.AkError("cancelled before the run started", 5)
    return 0, 0, "", False, None


def broken(*_a):
    raise RuntimeError("x")


if os.name != "nt":
    run._attempt = told
    doc = media.generate(MODEL, spec("image", "-o", "g.png", "--", "x"), ENV)
    check("a signal before the agent starts: nothing starts, exit 5, one document", doc["exit"] == 5 and doc["status"] == "failed", str(doc))
run._attempt = lambda *_a: (0, 0, "", False, None)
keep, media.finish = media.finish, broken
doc = media.generate(MODEL, spec("image", "-o", "g.png", "--", "x"), ENV)
check("an unexpected error still gives a document that names the job", doc["exit"] == 70 and os.path.isdir(doc["job_dir"])
      and json.load(open(os.path.join(doc["job_dir"], "job.json")))["status"] == "failed", str(doc))
media.finish = keep
media.accounts, run._next_account, run._attempt, run._spent, run.workspace, media.prepare_account = real

for kind, words in (("claude", "-c"), ("claude", "-r x"), ("claude", "--continue"), ("opencode", "--session x"), ("codex", "resume --last"), ("codex", "-C /"),
                    ("codex", "--cd /"), ("qwen", "-o json"), ("grok", "-s x"), ("antigravity", "-conversation x"), ("pi", "--session x")):
    opts = run.parse([kind, "--with"] + words.split() + ["--", "x"], ENV)
    check("--with %s is refused for %s: ak owns it" % (words, kind), refused(lambda: run.check_native(MODEL.kind(kind).cli, opts, True)))
for kind, words in (("codex", "--add-dir /"), ("codex", '-c mcp_servers.x.command="sh"'), ("qwen", "--allowedTools x"), ("qwen", "--approvalMode yolo")):
    opts = run.parse([kind, "--ask", "--with"] + words.split() + ["--", "x"], ENV)
    check("--ask --with %s is refused for %s" % (words, kind), refused(lambda: run.check_native(MODEL.kind(kind).cli, opts, False)))

if FAILS:
    sys.exit(1)
