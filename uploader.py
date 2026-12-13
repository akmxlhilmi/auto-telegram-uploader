"""Watch a folder and upload each new file, one at a time, to a Telegram channel.
Started from gui.py (double-click start.bat)."""
import asyncio
import hashlib
import io
import logging
import re
import time
from pathlib import Path

from telethon import TelegramClient
from telethon.tl.types import DocumentAttributeImageSize

CHECK_EVERY_SECONDS = 5
HERE = Path(__file__).resolve().parent
RECORD = HERE / "uploaded.txt"  # one line per uploaded file: fingerprint, name, time
MAX_TRIES = 3

logging.basicConfig(filename=HERE / "uploader.log", level=logging.INFO, encoding="utf-8",
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("uploader")
logging.getLogger("telethon").setLevel(logging.WARNING)  # keep only Telethon's warnings (flood waits, reconnects)


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def image_thumb(path):
    """For images: (small .jpg thumbnail, width, height) so Telegram previews the original file. Else None."""
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            width, height = im.size
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((320, 320))
            for quality in (80, 60, 40, 20):  # Telegram ignores thumbnails much over 20 kB
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality)
                if buf.tell() < 20_000:
                    break
        buf.seek(0)
        buf.name = "thumb.jpg"  # Telethon only sends the thumbnail if it looks like a .jpg
        return buf, width, height
    except Exception:
        return None  # not an image Pillow can read (e.g. video, zip, HEIC): send as before


def load_done():
    if not RECORD.exists():
        return set()
    return {line.split("\t")[0] for line in RECORD.read_text(encoding="utf-8").splitlines() if line}


def added_time(st):
    # Windows: creation time = when the file landed in the folder (copies keep their old modified time)
    return getattr(st, "st_birthtime", st.st_ctime)


def pending_files(folder):
    """Files in the folder, oldest-added first. Skips hidden/temp files (., ~)."""
    files = [p for p in Path(folder).iterdir() if p.is_file() and not p.name.startswith((".", "~"))]
    return sorted(files, key=lambda p: added_time(p.stat()))


async def send(client, chat, path, original, progress=None):
    """original=True: uncompressed file (images get a preview thumbnail). False: normal compressed photo.
    progress(sent_bytes, total_bytes) is called while uploading."""
    img = image_thumb(path) if original else None
    if img:
        thumb, width, height = img
        await client.send_file(chat, path, caption=path.name, force_document=True, thumb=thumb,
                               attributes=[DocumentAttributeImageSize(width, height)],
                               progress_callback=progress)
    else:
        await client.send_file(chat, path, caption=path.name, progress_callback=progress)


def size_text(n):
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"


def chat_ref(text):
    """'My Channel  [-100123]' (picked from the list) -> -100123; '@name' or a link stays as typed."""
    m = re.search(r"\[([^\]]+)\]\s*$", text)
    text = (m.group(1) if m else text).strip()
    return int(text) if text.lstrip("-").isdigit() else text


async def login(client, ask):
    await client.start(phone=lambda: ask("Your phone number (with country code, e.g. +44...):"),
                       code_callback=lambda: ask("Login code Telegram just sent you:"),
                       password=lambda: ask("Your Telegram two-step verification password:"))


async def list_channels(api_id, api_hash, ask):
    """Log in (once) and return 'Name  [id]' for every channel you can post in."""
    client = TelegramClient(str(HERE / "session"), api_id, api_hash)
    await login(client, ask)
    try:
        found = []
        async for d in client.iter_dialogs():
            e = d.entity
            if d.is_channel and getattr(e, "broadcast", False) and (
                    e.creator or (e.admin_rights and e.admin_rights.post_messages)):
                found.append(f"{d.name}  [{d.id}]")
        return found
    finally:
        await client.disconnect()


async def run(cfg, stop, ask, status=lambda text, fraction=None: None):
    """cfg: dict from the GUI. stop: threading.Event. ask(prompt) -> str, used for the one-time login.
    status(text, fraction) reports what is happening now; fraction 0..1 while a file uploads."""

    folder = Path(cfg["folder"])
    if not folder.is_dir():
        log.error("Folder not found: %s", folder)
        return

    done = load_done()
    hashes = {}     # (path, size, mtime) -> fingerprint, so we don't re-read big files every loop
    last_size = {}  # a file is only sent once its size stopped changing (finished copying)
    fails = {}
    is_image = {}   # fingerprint -> bool, so we don't re-open every image each round

    def waiting_after(files, i):
        """How many later files still need uploading (approximate: unknown files count as waiting)."""
        n = 0
        for q in files[i + 1:]:
            try:
                st = q.stat()
            except OSError:
                continue
            n += hashes.get((q, st.st_size, st.st_mtime_ns)) not in done
        return n

    status("Connecting to Telegram...")
    client = TelegramClient(str(HERE / "session"), int(cfg["api_id"]), cfg["api_hash"])
    await login(client, ask)
    uploaded = 0
    try:
        channel = await client.get_entity(chat_ref(cfg["channel"]))
        photo_channel = cfg.get("photo_channel") and await client.get_entity(chat_ref(cfg["photo_channel"]))
        log.info("Started. Watching %s -> originals: %s%s", folder, cfg["channel"],
                 f", photos: {cfg['photo_channel']}" if photo_channel else "")
        while not stop.is_set():
            blocked = False
            files = pending_files(folder)
            for i, p in enumerate(files):
                if stop.is_set():
                    break
                try:
                    st = p.stat()
                    if p not in last_size:
                        log.info("New file found: %s (%s)", p.name, size_text(st.st_size))
                    if last_size.get(p) != st.st_size:
                        last_size[p] = st.st_size
                        blocked = True  # new or still copying: wait a round; later files wait too, to keep order
                    if blocked:
                        continue  # still note every file's size this round, so a batch isn't slowed down
                    key = (p, st.st_size, st.st_mtime_ns)
                    h = hashes.get(key) or file_hash(p)
                    hashes[key] = h
                except OSError:
                    continue  # file vanished or is locked; look again next round
                if photo_channel and h not in is_image:
                    is_image[h] = image_thumb(p) is not None
                # each channel is recorded separately, so a failure in one never re-sends to the other
                jobs = [(h, channel, True)]
                if photo_channel and is_image[h]:
                    jobs.append((h + ":photo", photo_channel, False))
                all_keys = [j[0] for j in jobs]
                jobs = [j for j in jobs if j[0] not in done and fails.get(j[0], 0) < MAX_TRIES]
                if not jobs:
                    continue
                failed = False
                for job, chat, original in jobs:
                    kind = "original" if original else "photo"
                    left = waiting_after(files, i)
                    label = f"Uploading {p.name} ({kind}, {size_text(st.st_size)})" + (
                        f" - {left} more waiting" if left else "")
                    log.info(label)
                    status(label, 0.0)
                    try:
                        await send(client, chat, p, original,
                                   lambda sent, total: status(label, sent / total if total else 1.0))
                    except Exception as e:
                        fails[job] = fails.get(job, 0) + 1
                        log.error("FAILED %s (%s, try %d/%d): %s", p.name, kind, fails[job], MAX_TRIES, e)
                        if fails[job] >= MAX_TRIES:
                            log.error("SKIPPING %s (%s) after %d failed tries (restart to retry)",
                                      p.name, kind, MAX_TRIES)
                        failed = True
                        break
                    done.add(job)
                    with open(RECORD, "a", encoding="utf-8") as f:
                        f.write(f"{job}\t{p.name}\t{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                    uploaded += 1
                    log.info("Uploaded %s (%s)", p.name, kind)
                if failed:
                    status(f"Upload failed, retrying {p.name} in {CHECK_EVERY_SECONDS} s (see log)")
                    break  # retry next round, before any later file
                if cfg["delete_after_upload"] and all(k in done for k in all_keys):  # never delete half-sent files
                    try:
                        p.unlink()
                        log.info("Deleted %s", p.name)
                    except OSError as e:
                        log.error("Uploaded but could not delete %s: %s", p.name, e)
            else:  # finished the round without a failure
                if blocked:
                    status("New files found, waiting for them to finish copying...")
                elif not stop.is_set():
                    status(f"All files uploaded ({uploaded} this session). Watching folder for new files...")
            await asyncio.sleep(CHECK_EVERY_SECONDS)
    finally:
        await client.disconnect()
        log.info("Stopped.")
        status("Stopped.")
