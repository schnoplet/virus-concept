"""virus-concept, minimal edition.

Black fullscreen lock screen showing a 6-digit code that resets every 60
seconds. To unlock: type that code on the website (docs/, hosted on GitHub
Pages), pass a real captcha, watch a real 30-second unskippable ad - then
the site sends an unlock signal over ntfy.sh and this program closes.

Run:      python main.py        (Windows; stdlib only, no dependencies)
Exit:     hold ESC 3 seconds, or just close / kill this process.
"""

import hashlib
import hmac
import json
import secrets
import sys
import threading
import time
import urllib.request

# ================= CONFIG =================
SLOT_SECONDS = 60                        # code resets every 60 seconds
CODE_DIGITS = 6
NTFY = "https://ntfy.sh"
SYNC_PREFIX = "vc2"                      # pairing topics:  vc2-<sha256[:20]>
SESSION_PREFIX = "vcs"                   # session topics:  vcs-<random hex>
WEBSITE_URL = "https://schnoplet.github.io/virus-concept/"
LISTEN_SLOTS = 8                         # past slots the PC keeps listening on

# ================= CODE / TOPIC (pure) =================
def current_slot():
    return int(time.time() // SLOT_SECONDS)


def remaining_in_slot():
    return SLOT_SECONDS - int(time.time()) % SLOT_SECONDS


def code_for(secret, slot):
    """6-digit code: HMAC-SHA256(secret, slot) mod 1e6."""
    digest = hmac.new(secret.encode(), str(slot).encode(), hashlib.sha256).digest()
    return str(int.from_bytes(digest[:4], "big") % 10 ** CODE_DIGITS).zfill(CODE_DIGITS)


def topic_for(code, slot):
    """ntfy topic for a code + slot. The site computes the same from the typed code."""
    raw = f"{SYNC_PREFIX}|{code}|{slot}".encode()
    return SYNC_PREFIX + "-" + hashlib.sha256(raw).hexdigest()[:20]


# ================= NTFY (stdlib) =================
def ntfy_publish(topic, payload, retries=3):
    data = json.dumps(payload).encode()
    for _ in range(retries):
        try:
            req = urllib.request.Request(f"{NTFY}/{topic}", data=data)
            with urllib.request.urlopen(req, timeout=10) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(2)
    return False


# ================= SYNC THREAD =================
def sync_loop(secret, status, unlocked, stop):
    """One ntfy stream over pairing topics (last N slots) + session topics.

    Protocol:
      web -> pc : {"t":"pair",   "code":"123456", "nonce":"..."}   on vc2-* topics
      pc  -> web: {"t":"pong",   "nonce":"...",   "session":"vcs-..."}
      web -> pc : {"t":"unlock"}                                  on vcs-* topic
    """
    sessions = []                            # session topics we handed out
    seen = set()                             # nonces already answered
    resp = None
    connected = None

    while not stop.is_set():
        slot = current_slot()
        valid_codes = {code_for(secret, s) for s in range(slot - LISTEN_SLOTS, slot + 2)}
        topics = [topic_for(code_for(secret, s), s)
                  for s in range(slot - LISTEN_SLOTS, slot + 2)] + sessions
        key = ",".join(topics)
        if key != connected:                 # reconnect only when topics change
            if resp:
                try:
                    resp.close()
                except Exception:
                    pass
            try:
                resp = urllib.request.urlopen(f"{NTFY}/{key}/json", timeout=50)
                connected = key
            except Exception:
                connected = None
                time.sleep(3)
                continue
        try:
            line = resp.readline()
        except Exception:
            connected = None
            continue
        if not line:                         # stream closed by the server
            try:
                resp.close()
            except Exception:
                pass
            resp = None
            connected = None
            time.sleep(1)
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("event") != "message":
            continue
        try:
            payload = json.loads(msg.get("message", ""))
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue

        if payload.get("t") == "pair":
            nonce = str(payload.get("nonce", ""))[:64]
            code = str(payload.get("code", ""))
            if not nonce or nonce in seen or code not in valid_codes:
                continue
            seen.add(nonce)
            if len(seen) > 64:
                seen = set(list(seen)[-32:])
            session = SESSION_PREFIX + "-" + secrets.token_hex(12)
            sessions = (sessions + [session])[-3:]
            connected = None                  # reconnect to also hear this session
            status["text"] = "Synced - finish the captcha + ad on the website"
            ntfy_publish(msg.get("topic", topics[0]),
                         {"t": "pong", "nonce": nonce, "session": session})

        elif payload.get("t") == "unlock" and msg.get("topic") in sessions:
            unlocked.set()
            return

    if resp:
        try:
            resp.close()
        except Exception:
            pass


# ================= LOCK SCREEN (tkinter, stdlib) =================
def run_lock_screen(secret, status, unlocked):
    import tkinter as tk

    root = tk.Tk()
    root.title("virus-concept")
    root.configure(bg="black")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.overrideredirect(True)
    root.focus_force()

    canvas = tk.Canvas(root, bg="black", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    esc_since = [None]
    root.bind("<KeyPress-Escape>",
              lambda e: esc_since.__setitem__(0, esc_since[0] or time.time()))
    root.bind("<KeyRelease-Escape>", lambda e: esc_since.__setitem__(0, None))
    root.protocol("WM_DELETE_WINDOW", root.destroy)

    def tick():
        if unlocked.is_set():
            root.destroy()
            return
        w = root.winfo_screenwidth()
        h = root.winfo_screenheight()
        canvas.delete("all")

        def rrect(x1, y1, x2, y2, r, **kw):
            pts = (x1 + r, y1, x2 - r, y1, x2, y1 + r, x2, y2 - r,
                   x2 - r, y2, x1 + r, y2, x1, y2 - r, x1, y1 + r)
            canvas.create_polygon(*pts, smooth=True, **kw)

        # liquid-glass panel (tk has no blur; glass reads via rim light + border)
        pw, ph = w * 0.66, h * 0.56
        px1, py1 = w / 2 - pw / 2, h * 0.22
        px2, py2 = w / 2 + pw / 2, h * 0.78
        r = min(pw, ph) * 0.10
        rrect(px1, py1, px2, py2, r, fill="#14141F", outline="#303045", width=2)
        canvas.create_line(px1 + r, py1 + 2, px2 - r, py1 + 2, fill="#5A5A78")

        def text(fy, s, size, fill, bold=False):
            canvas.create_text(w // 2, int(h * fy), text=s, fill=fill, width=pw * 0.9,
                               font=("Segoe UI", size, "bold" if bold else "normal"))

        text(0.30, "Enter this code on the unlock site:", int(h * 0.016), "#9A9AA8")
        text(0.345, WEBSITE_URL, int(h * 0.017), "#FF4FA8")

        code = code_for(secret, current_slot())
        step = w * 0.105
        x0 = w / 2 - 2.5 * step
        for i, ch in enumerate(code):
            x = x0 + i * step
            canvas.create_text(x, int(h * 0.50), text=ch, fill="white",
                               font=("Consolas", int(h * 0.062)))
            canvas.create_line(int(x - step * 0.36), int(h * 0.605),
                               int(x + step * 0.36), int(h * 0.605),
                               fill="#E8E8E8", width=3)

        # countdown capsule pill
        pw2, ph2 = w * 0.17, h * 0.052
        cy = h * 0.685
        rrect(w / 2 - pw2 / 2, cy - ph2 / 2, w / 2 + pw2 / 2, cy + ph2 / 2, ph2 / 2,
              fill="#1D1D2E", outline="#3A3A55", width=2)
        canvas.create_text(w // 2, int(cy), text=f"Resets in {remaining_in_slot()}s",
                           fill="#E8E2F2", font=("Segoe UI", int(h * 0.0145)))

        text(0.745, status["text"], int(h * 0.015), "#FF4FA8")
        text(0.955, " ", int(h * 0.012), "#5A5A5A")

        if esc_since[0] and time.time() - esc_since[0] >= 3:
            root.destroy()
            return
        root.after(250, tick)

    root.after(250, tick)
    root.mainloop()


# ================= MAIN =================
def main():
    secret = secrets.token_hex(16)
    status = {"text": " "}
    unlocked = threading.Event()
    stop = threading.Event()
    threading.Thread(target=sync_loop, args=(secret, status, unlocked, stop),
                     daemon=True).start()

    code = code_for(secret, current_slot())
    print(f"[i] Lock screen active. Unlock at: {WEBSITE_URL}")
    print(f"[i] Code: {code}  (resets every {SLOT_SECONDS}s)")

    try:
        run_lock_screen(secret, status, unlocked)
    finally:
        stop.set()
    print("[+] Unlock signal received - exiting." if unlocked.is_set()
          else "[+] Window closed - exiting.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
