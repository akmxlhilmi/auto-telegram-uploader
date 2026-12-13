# Telegram Folder Uploader

Watches a folder and automatically uploads every new file to a Telegram channel — one at a time, in order. Built for Windows with a simple GUI and system-tray integration.

## Features

- **Auto-upload** — any file dropped into the watched folder is sent to your Telegram channel
- **Two channels** — send originals (uncompressed, images get a preview thumbnail) to one channel, and compressed photos to an optional second channel
- **Order preserved** — files upload oldest-first; a file still being copied waits until it's done
- **Resilient** — failed uploads retry up to 3 times, then skip; resume on restart without re-uploading
- **Dedup** — SHA-256 fingerprint per file means a renamed or re-copied file won't upload twice
- **Delete after upload** — optional, removes the local file once all channels confirm success
- **System tray** — close the window and uploads keep running; right-click the tray icon to show or quit
- **Progress bar** — live upload progress in the window

## Requirements

- Windows 10/11
- Python 3.8+ (with `tkinter`, bundled with the official installer)
- A Telegram account
- A Telegram channel where you are an admin with post permission

## Setup

### 1. Get your Telegram API credentials

1. Go to **https://my.telegram.org** and log in with your phone number
2. Click **API development tools**
3. Fill in any app name (e.g. `uploader`) and short name
4. You'll get an **App `api_id`** (a number) and **`api_hash`** (a 32-character hex string)
5. Keep these — you'll paste them into the app

### 2. Create a channel

In Telegram, create a channel (or use an existing one where you're an admin). You'll need at least one channel to receive uploads. Make sure it's a channel you can post messages to.

### 3. Install & run

**Option A — double-click (recommended):**

Double-click **`start.bat`**. It auto-installs dependencies on first run, then launches the GUI.

**Option B — command line:**

```bash
pip install telethon pystray pillow
pythonw gui.py
```

### 4. Configure the app

When the window opens:

| Field | What to enter |
|-------|---------------|
| **API ID** | The `api_id` number from step 1 |
| **API hash** | The `api_hash` string from step 1 |
| **Originals channel** | Click **Confirm** after entering API ID + hash — you'll log in to Telegram once, then pick your channel from a dropdown |
| **Photo channel** | *(optional)* A second channel for compressed photos; leave blank to skip |
| **Folder to watch** | Click **Browse...** and pick the folder to monitor |

Click **Confirm** (next to API ID + hash) the first time — this logs you into Telegram and loads your channels. You'll be asked for:

1. Your phone number (with country code, e.g. `+44...`)
2. The login code Telegram sends you
3. Your two-step verification password *(if you have one set)*

This happens **once**. A `session.session` file is created so future launches skip login.

### 5. Start uploading

Click **Start**. Drop files into the watched folder — they upload automatically, oldest-first, one at a time.

Close the window and the app hides to the system tray; uploads continue. Right-click the tray icon to **Show window** or **Quit**.

If all settings were already saved, the app **starts uploading automatically** on launch.

## How it works

```
Folder (watched)  ──►  uploader.py  ──►  Telegram channel (originals)
                         │                   │
                         │              (optional) second channel (photos)
                         │
                    session.session  (login saved, reused)
                    uploaded.txt     (record of what's been sent)
                    uploader.log     (runtime log)
```

- Every **5 seconds** the folder is scanned for new or changed files
- A file is only sent once its **size stops changing** (waits for copy to finish)
- Each file gets a **SHA-256 fingerprint**; fingerprints are recorded in `uploaded.txt` so restarts don't re-upload
- Images sent as **originals** get a preview thumbnail generated via Pillow
- Images can optionally also be sent as **compressed photos** to a second channel
- If **Delete after upload** is checked, the local file is deleted only after all target channels confirm success

## Configuration files

| File | Purpose | Committed? |
|------|---------|------------|
| `config.json` | Your live settings (API credentials, channels, folder) | **No** — gitignored |
| `config.example.json` | Empty template — copy to `config.json` to configure manually | Yes |
| `session.session` | Telethon login session | **No** — gitignored |
| `uploaded.txt` | Record of uploaded file fingerprints | **No** — gitignored |
| `uploader.log` | Runtime log | **No** — gitignored |

To configure without the GUI, copy `config.example.json` to `config.json` and fill in your values. You'll still need to launch the GUI once to complete the Telegram login.

## Project files

| File | Description |
|------|-------------|
| `gui.py` | Tkinter GUI + system tray (entry point) |
| `uploader.py` | Core upload engine — folder watching, hashing, Telethon client |
| `start.bat` | Windows launcher — installs deps, runs GUI |
| `test_uploader.py` | Tests |

## Security notes

- **Never commit `config.json` or `session.session`** — they contain your API credentials and login session. Both are in `.gitignore`.
- Your `api_id` and `api_hash` are tied to your Telegram account. Treat them like passwords.
- The `session.session` file grants access to your Telegram account. Do not share it.

## License

This project is provided as-is for personal use.
