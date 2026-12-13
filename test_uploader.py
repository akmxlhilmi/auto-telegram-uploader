import os
import tempfile
import time
from pathlib import Path

import uploader

with tempfile.TemporaryDirectory() as d:
    for name in ["b.jpg", "a.png", ".hidden", "~temp.tmp"]:
        Path(d, name).write_bytes(name.encode())
        time.sleep(0.05)
    os.mkdir(Path(d, "subfolder"))
    assert [p.name for p in uploader.pending_files(d)] == ["b.jpg", "a.png"], "order/filtering wrong"
    assert uploader.file_hash(Path(d, "b.jpg")) != uploader.file_hash(Path(d, "a.png"))

    # real photo -> small jpg thumbnail + original size; non-image -> None
    from PIL import Image
    Image.effect_noise((4000, 3000), 100).convert("RGB").save(Path(d, "big.png"))  # noisy = hard to compress
    thumb, w, h = uploader.image_thumb(Path(d, "big.png"))
    assert (w, h) == (4000, 3000) and thumb.name == "thumb.jpg"
    assert len(thumb.getvalue()) < 20_000 and max(Image.open(thumb).size) == 320
    assert uploader.image_thumb(Path(d, "b.jpg")) is None  # .jpg name but not really an image

# --- full loop with a fake Telegram: routing, no duplicates, retry, safe delete ---
import asyncio
import threading

sent, fail_photo_times, statuses = [], [0], []


class FakeClient:
    def __init__(self, *a): pass
    async def start(self, **kw): pass
    async def get_entity(self, name): return name
    async def disconnect(self): pass
    async def send_file(self, chat, path, force_document=False, **kw):
        assert kw.get("caption") == Path(path).name, kw
        if chat == "photos" and fail_photo_times[0] > 0:
            fail_photo_times[0] -= 1
            raise RuntimeError("network down")
        kw["progress_callback"](50, 100)
        sent.append((chat, Path(path).name, force_document))


def run_rounds(folder, rounds, **cfg):
    stop, n = threading.Event(), [0]
    real_sleep = asyncio.sleep

    async def fake_sleep(s):
        n[0] += 1
        if n[0] >= rounds:
            stop.set()
        await real_sleep(0)

    uploader.asyncio.sleep = fake_sleep
    try:
        asyncio.run(uploader.run({"api_id": "1", "api_hash": "x", "folder": folder,
                                  "delete_after_upload": False, "photo_channel": "", **cfg}, stop, None,
                                 lambda text, fraction=None: statuses.append((text, fraction))))
    finally:
        uploader.asyncio.sleep = real_sleep


uploader.TelegramClient = FakeClient
with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as rec:
    uploader.RECORD = Path(rec, "uploaded.txt")
    Image.new("RGB", (800, 600), "red").save(Path(d, "pic.jpg"))
    time.sleep(0.05)
    Path(d, "notes.txt").write_text("hello")

    # photo channel fails once: the original must NOT be re-sent on retry, and nothing deleted early
    fail_photo_times[0] = 1
    run_rounds(d, 2, channel="orig", photo_channel="photos", delete_after_upload=True)
    assert sent == [("orig", "pic.jpg", True)], sent
    assert Path(d, "pic.jpg").exists(), "deleted before the photo channel got it"
    run_rounds(d, 2, channel="orig", photo_channel="photos", delete_after_upload=True)
    assert sent == [("orig", "pic.jpg", True), ("photos", "pic.jpg", False), ("orig", "notes.txt", False)], sent
    assert not Path(d, "pic.jpg").exists() and not Path(d, "notes.txt").exists()
    texts = [t for t, _ in statuses]
    assert any(t.startswith("Uploading pic.jpg (photo") and t.endswith("1 more waiting") for t in texts), texts
    assert ([s for s in statuses if s[0].startswith("Uploading notes.txt")][-1][1] == 0.5), statuses
    assert any(t.startswith("Upload failed, retrying pic.jpg") for t in texts), texts
    assert texts[-2].startswith("All files uploaded (2 this session)") and texts[-1] == "Stopped.", texts[-3:]

    # same content again under a new name -> not sent again
    Image.new("RGB", (800, 600), "red").save(Path(d, "copy.jpg"))
    run_rounds(d, 2, channel="orig", photo_channel="photos")
    assert len(sent) == 3, sent

# --- channel picked from the dropdown ---
assert uploader.chat_ref("My Channel  [-1001234567890]") == -1001234567890
assert uploader.chat_ref(" @mychannel ") == "@mychannel"
assert uploader.chat_ref("https://t.me/x") == "https://t.me/x"
print("ok")
