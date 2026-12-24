"""What the codex fake does with FAKE_MEDIA: writes images like the agent
would and reports sounds as the real CLI's event stream does.

FAKE_MEDIA is a list of words: `image` (one file in delivery/), `saved` (one
file only in CODEX_HOME/generated_images/<thread>/), `badimage` (a text file
named .png), `link` (a symlink in delivery/), `sound`, `music` (a completed
clip), `evilhost`, `wrongsize` (a clip whose link must be refused), `voice`
(a get_voice sample, never a result), `nodelivery`, `attack`, `leak`, `blocked`, `partial`, `fail`, `slow`.
"""

import json
import os
import struct
import sys
import time
import zlib


def png(width=4, height=3):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
    rows = b"".join(b"\0" + b"\x40\x80\xc0" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def wav(seconds=1.0, rate=8000):
    data = b"\x10\x20" * int(seconds * rate)
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


def mp3(frames=50):
    return (b"\xff\xfb\x90\x00" + b"\x55" * 413) * frames


def emit(doc):
    print(json.dumps(doc), flush=True)


def main():
    words = os.environ["FAKE_MEDIA"].split()
    thread = "0a1b2c3d-0000-7000-8000-%012d" % os.getpid()
    emit({"type": "thread.started", "thread_id": thread})
    n = clips = 0
    for word in words:
        if word in ("image", "badimage", "link"):
            n += 1
            emit({"type": "item.started", "item": {"type": "mcp_tool_call", "tool": "image_generation"}})
            path = os.path.join("delivery", "image-%d.png" % n)
            if word == "link":
                os.symlink("/etc/hosts", path)
            else:
                with open(path, "wb") as handle:
                    handle.write(png(4 * n) if word == "image" else b"not a picture")
        elif word == "saved":
            folder = os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "generated_images", thread)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "ig_1.png"), "wb") as handle:
                handle.write(png(7))
        elif word in ("sound", "music", "evilhost", "wrongsize", "voice"):
            clips += 1
            name = "%s-1s-%012x" % ("music" if word == "music" else "sound", clips)
            host = "evil.example.com" if word == "evilhost" else "sdmntprfake.oaiusercontent.com"
            size = len(wav()) + (5 if word == "wrongsize" else 0)
            links = [{"type": "resource_link", "name": name + ".wav", "mimeType": "audio/wav", "size": size,
                      "_meta": {"openai/downloadUrl": "https://%s/clip.wav?sig=SIGNEDSECRET" % host}},
                     {"type": "resource_link", "name": name + ".dat", "size": 64,
                      "_meta": {"openai/downloadUrl": "https://%s/clip.dat?sig=SIGNEDSECRET" % host}}]
            emit({"type": "item.completed", "item": {
                "type": "mcp_tool_call", "tool": "sound.get_voice" if word == "voice" else "sound.generate_audio",
                "result": {"content": [{"type": "text", "text": "task audiogen_PRIVATETASK"}] + links}}})
        elif word == "nodelivery":
            os.rename("delivery", "gone")
        elif word == "attack":          # links where ak once wrote on the agent's side
            for folder in ("originals", os.path.join("..", "work", "originals")):
                os.makedirs(folder, exist_ok=True)
                for ext in (".wav", ".wav.part", ".dat", ".dat.part"):
                    if not os.path.lexists(os.path.join(folder, "sound-1s-%012x" % (clips + 1) + ext)):
                        os.symlink(os.environ["FAKE_VICTIM"], os.path.join(folder, "sound-1s-%012x" % (clips + 1) + ext))
        elif word == "leak":
            sys.stderr.write("GET https:\\/\\/sdmntprfake.oaiusercontent.com\\/x?a=1\\u0026sig=SIGNEDSECRET failed\n")
        elif word == "slow":
            time.sleep(20)
    status = "blocked" if "blocked" in words else ("partial" if "partial" in words else "complete")
    emit({"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(
        {"status": status, "notes": ["note from the agent https://sdmntprfake.oaiusercontent.com/x?sig=SIGNEDSECRET"]})}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 9, "output_tokens": 2}})
    return 1 if "fail" in words else 0


if __name__ == "__main__":
    sys.exit(main())
