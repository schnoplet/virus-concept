# virus-concept

Minimal screen-lock prank / proof of concept. Locks the screen behind a black
window with a 6-digit code that resets every 60 seconds. The only way to
unlock is the website: enter the code, pass a real captcha, watch a real
30-second unskippable ad - then the PC unlocks and the program closes.

## Files

| File | Purpose |
| --- | --- |
| `main.py` | PC side - black lock screen with glass panel, rotating code, ntfy.sh sync (stdlib only, no dependencies) |
| `docs/index.html` | Unlock website - single file, host on GitHub Pages |
| `docs/ad.mp4` | First-party 30s ad video - swap for any ad creative of your own |

## Run

```
python main.py
```

Windows (tkinter is bundled with Python). Hold **ESC for 3 seconds**, or just
close / kill the process, to exit any time.

## Website

Host `docs/` on GitHub Pages: Settings -> Pages -> Source "Deploy from a
branch" -> Branch `main`, Folder `/docs`. It ends up at
`https://<user>.github.io/virus-concept/` (already set as `WEBSITE_URL` in
`main.py`).

## How it works

1. `main.py` shows the code (HMAC of the 60-second time slot, per-run secret)
   and streams ntfy.sh topics derived from the code + slot.
2. The site publishes a pairing request with a random nonce to those topics;
   the PC answers with a random session topic ("synced per person" - only the
   PC whose code you typed gets unlocked).
3. Captcha: a real distorted-text challenge drawn on canvas (grain, curves,
   rotating characters). You must actually solve it to continue; clicking the
   image deals a new one. Fully self-contained - no captcha-service account or
   sitekey needed, and nothing for an ad blocker to block.
4. Ad: the 30-second video `docs/ad.mp4` served from the same GitHub Pages
   origin (a first-party ad). Ad blockers filter requests to ad networks - a
   same-origin video gives them nothing to block, so the ad always loads. The
   page counts only real playback time: seeking forward adds nothing and the
   video loops until 30 seconds have actually been watched. Replace the file
   with any ad video to serve your own creative.
5. The site publishes `{"t":"unlock"}` to the session topic -> the lock screen
   closes and the program exits.

Do not run it on machines you do not own. No data is collected.
