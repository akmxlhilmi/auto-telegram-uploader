"""Simple window for the Telegram folder uploader. Settings are saved to config.json."""
import asyncio
import json
import logging
import queue
import re
import socket
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, scrolledtext, ttk

import pystray
from PIL import Image, ImageDraw

import uploader

CONFIG = uploader.HERE / "config.json"
DEFAULTS = {"api_id": "", "api_hash": "", "channel": "", "photo_channel": "", "folder": "",
            "delete_after_upload": False}

# only one copy may run: two would watch the same folder and upload files twice
_single_instance = socket.socket()
try:
    _single_instance.bind(("127.0.0.1", 47613))
except OSError:
    tk.Tk().withdraw()
    messagebox.showinfo("Telegram Folder Uploader",
                        "The uploader is already running.\nLook for the blue arrow icon in the system tray.")
    sys.exit()

root = tk.Tk()
root.title("Telegram Folder Uploader")
cfg = {**DEFAULTS, **(json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {})}
vars_ = {k: tk.StringVar(value=cfg[k]) for k in ("api_id", "api_hash", "channel", "photo_channel", "folder")}
delete_var = tk.BooleanVar(value=cfg["delete_after_upload"])
stop = threading.Event()

# --- settings form ---
form = tk.Frame(root, padx=10, pady=10)
form.pack(fill="x")
rows = [("API ID", "api_id", ""), ("API hash", "api_hash", "*"),
        ("Originals channel (link or @name)", "channel", ""),
        ("Photo channel (optional)", "photo_channel", ""), ("Folder to watch", "folder", "")]
widgets = {}
for i, (label, key, show) in enumerate(rows):
    tk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=2)
    if key in ("channel", "photo_channel"):  # dropdown filled by Confirm; typing still works
        widgets[key] = ttk.Combobox(form, textvariable=vars_[key], width=48)
    else:
        widgets[key] = tk.Entry(form, textvariable=vars_[key], show=show, width=50)
    widgets[key].grid(row=i, column=1, sticky="we", pady=2)
confirm_btn = tk.Button(form, text="Confirm", command=lambda: confirm_clicked())
confirm_btn.grid(row=0, column=2, rowspan=2, padx=5, sticky="ns", pady=2)  # sits beside API ID + hash
tk.Button(form, text="Browse...", command=lambda: vars_["folder"].set(
    filedialog.askdirectory() or vars_["folder"].get())).grid(row=4, column=2, padx=5)
tk.Checkbutton(form, text="Delete local file after successful upload",
               variable=delete_var).grid(row=5, column=1, sticky="w")
form.columnconfigure(1, weight=1)

buttons = tk.Frame(root)
buttons.pack()
start_btn = tk.Button(buttons, text="Start", width=12)
stop_btn = tk.Button(buttons, text="Stop", width=12, state="disabled")
hide_btn = tk.Button(buttons, text="Hide to tray", width=12, command=lambda: hide_window())
start_btn.pack(side="left", padx=5)
stop_btn.pack(side="left", padx=5)
hide_btn.pack(side="left", padx=5)

status_var = tk.StringVar(value="Not running.")
tk.Label(root, textvariable=status_var, anchor="w", font=("Segoe UI", 10, "bold")).pack(fill="x", padx=10, pady=(10, 0))
progress_bar = ttk.Progressbar(root, maximum=1.0)
progress_bar.pack(fill="x", padx=10, pady=(4, 0))
latest_status = ["Not running.", None]  # written by the upload thread, shown by poll_log()


def status(text, fraction=None):
    latest_status[:] = [text, fraction]


log_box = scrolledtext.ScrolledText(root, height=15, state="disabled")
log_box.pack(fill="both", expand=True, padx=10, pady=10)

# --- show uploader's log lines in the window ---
log_q = queue.Queue()


class QueueHandler(logging.Handler):
    def emit(self, record):
        log_q.put(self.format(record))


handler = QueueHandler()
handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
uploader.log.addHandler(handler)
logging.getLogger("telethon").addHandler(handler)  # its warnings, e.g. "sleeping for 30s" when Telegram slows us down


def poll_log():
    text, fraction = latest_status
    pct = f"  {fraction:.0%}" if fraction is not None else ""
    if status_var.get() != text + pct:
        status_var.set(text + pct)
        progress_bar["value"] = fraction or 0
        tray.title = (text + pct)[:120]  # tray tooltip shows the same status (Windows limit ~128 chars)
    while not log_q.empty():
        log_box.configure(state="normal")
        log_box.insert("end", log_q.get() + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")
    root.after(300, poll_log)


def ask(prompt):
    """Called from the upload thread; shows the question in the window's thread and waits."""
    answer, done = [], threading.Event()
    root.after(0, lambda: (answer.append(simpledialog.askstring("Telegram login", prompt, parent=root)),
                           done.set()))
    done.wait()
    return answer[0] or ""


def set_running(running):
    start_btn.configure(state="disabled" if running else "normal")
    confirm_btn.configure(state="disabled" if running else "normal")
    stop_btn.configure(state="normal" if running else "disabled")


def save_settings():
    settings = {k: v.get().strip() for k, v in vars_.items()}
    settings["delete_after_upload"] = delete_var.get()
    CONFIG.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    return settings


def load_channels(api_id, api_hash):
    """Log in with these API details (proves they work) and fill the channel dropdowns."""
    log = uploader.log
    channels = asyncio.run(uploader.list_channels(api_id, api_hash, ask))

    def fill():
        widgets["channel"]["values"] = channels
        widgets["photo_channel"]["values"] = [""] + channels
        if len(channels) == 1 and not vars_["channel"].get():
            vars_["channel"].set(channels[0])
        save_settings()
    root.after(0, fill)
    if channels:
        log.info("Done! Found %d channel(s) you can post in. Pick them from the channel dropdowns, "
                 "choose a folder, then press Start.", len(channels))
    else:
        log.error("Logged in, but you are not an admin who can post in any channel. Create one in Telegram first.")


def confirm_worker(api_id, api_hash):
    try:
        uploader.log.info("Checking API ID %s with Telegram (it may ask for your phone number and a code)...", api_id)
        load_channels(int(api_id), api_hash)
        uploader.log.info("API ID and hash confirmed and saved.")
    except Exception as e:
        uploader.log.error("API ID/hash not confirmed: %s", e)
    finally:
        root.after(0, set_running, False)


def confirm_clicked():
    api_id, api_hash = vars_["api_id"].get().strip(), vars_["api_hash"].get().strip().lower()
    vars_["api_id"].set(api_id)
    vars_["api_hash"].set(api_hash)
    if not api_id.isdigit():
        uploader.log.error("The API ID should be only numbers, like 2468013.")
        return
    if not re.fullmatch(r"[0-9a-f]{32}", api_hash):
        uploader.log.error("The API hash should be exactly 32 letters/numbers (0-9, a-f). You typed %d characters.",
                           len(api_hash))
        return
    save_settings()
    run_in_background(confirm_worker, api_id, api_hash)


def run_in_background(fn, *args):
    set_running(True)
    stop_btn.configure(state="disabled")
    threading.Thread(target=fn, args=args, daemon=True).start()


def worker(settings):
    try:
        asyncio.run(uploader.run(settings, stop, ask, status))
    except Exception as e:
        uploader.log.exception("Error: %s", e)
        status(f"Stopped because of an error: {e}")
    root.after(0, set_running, False)


def settings_complete():
    s = {k: v.get().strip() for k, v in vars_.items()}
    return all(s[k] for k in ("api_id", "api_hash", "channel", "folder")) and s["api_id"].isdigit()


def start():
    if not settings_complete():
        uploader.log.error("Fill in all fields first (API ID must be a number).")
        return
    settings = save_settings()
    stop.clear()
    set_running(True)
    threading.Thread(target=worker, args=(settings,), daemon=True).start()


def stop_clicked():
    stop.set()
    stop_btn.configure(state="disabled")
    uploader.log.info("Stopping after the current upload finishes...")


# --- system tray: closing the window hides it to the tray; uploads keep running ---
def tray_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(42, 171, 238))
    d.polygon([(32, 14), (50, 34), (38, 34), (38, 50), (26, 50), (26, 34), (14, 34)], fill="white")  # up arrow
    return img


def show_window():
    root.after(0, lambda: (root.deiconify(), root.lift(), root.focus_force()))


def quit_app():
    stop.set()
    tray.stop()
    root.after(0, root.destroy)


def hide_window():
    root.withdraw()
    uploader.log.info("Hidden to the system tray. Right-click the tray icon to show or quit.")


tray = pystray.Icon("tg_uploader", tray_image(), "Telegram Folder Uploader", menu=pystray.Menu(
    pystray.MenuItem("Show window", lambda: show_window(), default=True),  # default = double-click
    pystray.MenuItem("Quit", lambda: quit_app())))
tray.run_detached()

root.protocol("WM_DELETE_WINDOW", hide_window)
start_btn.configure(command=start)
stop_btn.configure(command=stop_clicked)
if settings_complete():  # already set up: start uploading as soon as the app opens
    uploader.log.info("Settings found, starting automatically...")
    root.after(500, start)
else:
    uploader.log.info("Welcome! Enter your API ID and hash (from https://my.telegram.org), press Confirm, "
                     "pick your channels and folder, then press Start.")
poll_log()
root.mainloop()
