# Research-only proof of concept

This repository contains a research-only proof of concept demonstrating design weaknesses in Microsoft Windows UI trust and recovery behavior.

You may download, run, and inspect this project only in its original, unmodified form. Modification, derivative works, or redistribution of modified versions are prohibited.

All use is governed by the Custom Research & Demonstration License in the `LICENSE` file. Any use outside those terms is unauthorized and the sole responsibility of the user.

This project exists to raise awareness of architectural issues, not for deployment, persistence, or real-world exploitation. Do not run it on machines you do not own.

## Overview

This proof of concept highlights weaknesses in Windows UI trust and recovery design. A standard user-mode process without administrator rights, drivers, or kernel exploits can present a full-screen, system-impersonating crash state and suppress Task Manager to obstruct a conventional recovery path.

While this PoC allows recovery via sign-out or power-off, its techniques could be combined with persistence or startup execution to make recovery difficult for non-technical users.

Nothing here relies on undefined behavior or exploits, only documented APIs and expected operating-system behavior. The repository demonstrates that Windows applications can impersonate critical system-failure states, obstruct built-in recovery tools, and abuse desktop isolation.

## Files

| File | Purpose |
| --- | --- |
| `main.py` | PC side - black lock screen with glass panel, rotating code, and ntfy.sh sync (stdlib only, no dependencies) |
| `docs/index.html` | Unlock website - single file, host on GitHub Pages |
| `docs/ad.mp4` | First-party 30-second ad video - replace with an ad creative you are authorized to use |

## Run

```sh
python main.py
```

On Windows, tkinter is bundled with Python. Hold **ESC for 3 seconds**, or close/kill the process, to exit at any time.

## Website

Host `docs/` on GitHub Pages: **Settings -> Pages -> Deploy from a branch -> `main` / `/docs`**. The site will be available at `https://<user>.github.io/virus-concept/` (also set as `WEBSITE_URL` in `main.py`).

## How it works

1. `main.py` shows a six-digit code derived from the 60-second time slot and a per-run secret, then streams ntfy.sh topics derived from the code and slot.
2. The site publishes a pairing request with a random nonce. The PC answers with a random session topic, so only the PC whose code was entered is paired.
3. The site presents a self-contained, canvas-rendered distorted-text captcha. The challenge must be solved to continue, and clicking it generates a new one.
4. The 30-second ad is served from the same GitHub Pages origin. Playback time is counted rather than wall-clock time, so seeking forward does not advance completion.
5. The site publishes `{"t":"unlock"}` to the session topic, allowing the lock screen to close and the program to exit.

No data is collected.
