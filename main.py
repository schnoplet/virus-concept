"""virus-concept, locked edition.

Purple aurora fullscreen lock screen showing a 6-digit code that resets every
60 seconds. The lock screen runs on a separate Windows desktop object so the
user cannot Alt+Tab or Ctrl+Esc out of it; Task Manager is killed in a loop
to block the Ctrl+Alt+Del -> Task Manager escape. AutoHotkey v2 is auto-
installed per-user and used to create + hold the lock desktop; the Python
main thread attaches to that desktop via ctypes so tkinter renders on it.

To unlock: type the code on the website (https://schnoplet.github.io/virus-concept/),
pass a real captcha, watch a real 30-second unskippable ad - then the site
sends an unlock signal over ntfy.sh and this program closes.

Run:      python main.py        (Windows; psutil + stdlib)
Exit:     hold ESC 3 seconds, or just close / kill this process.
"""

import ctypes
from ctypes import wintypes
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
import shutil

import psutil

IS_WINDOWS = os.name == 'nt'

# ================= AHK CONFIG =================
AHK_URL = "https://github.com/AutoHotkey/AutoHotkey/releases/download/v2.0.19/AutoHotkey_2.0.19.zip"
_localappdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
AHK_DIR = os.path.join(_localappdata, "Programs", "AutoHotkey", "v2")
AHK_EXE = os.path.join(AHK_DIR, "AutoHotkey64.exe")
LOCK_DESK_NAME = "VC_LOCK_DESK"

# ================= LOCK CONFIG =================
SLOT_SECONDS = 60
CODE_DIGITS = 6
NTFY = "https://ntfy.sh"
SYNC_PREFIX = "vc2"
SESSION_PREFIX = "vcs"
WEBSITE_URL = "https://schnoplet.github.io/virus-concept/"
LISTEN_SLOTS = 1   # was 8 - ntfy.sh free tier 429s aggressively, so subscribe to fewer topics

# ================= COLORS (pulled from docs/index.html) =================
COLOR_BG_DEEP     = "#17092e"   # body base (corner of base radial)
COLOR_BG_NEAR     = "#2a1245"   # body base (center of base radial)
COLOR_MAGENTA     = "#ff1a8c"   # rgba(255,26,140,.48) glow
COLOR_PURPLE      = "#7c3aed"   # rgba(124,58,237,.42) glow
COLOR_ACCENT      = "#ff4fa8"   # primary accent (URL / focus ring)
COLOR_ACCENT_DIM  = "#ff8ab8"   # .err color
COLOR_LEAD        = "#bcbcc8"   # rgba(255,255,255,.75) lead text on dark
COLOR_PILL_TXT    = "#e8e2f2"   # #count text
COLOR_CARD_FILL   = "#1f1538"   # aurora*0.93 + white*0.07 (frosted card body)
COLOR_CARD_BORDER = "#6a5a85"   # rgba(255,255,255,.30) on card fill (brighter)
COLOR_BORDER_HI   = "#5e5770"   # rgba(255,255,255,.28) inset top highlight
COLOR_PILL_FILL   = "#302747"   # rgba(255,255,255,.08) on card fill
COLOR_PILL_BORDER = "#514a65"   # rgba(255,255,255,.16) on pill fill
COLOR_CODE_TXT    = "#ffffff"
COLOR_CODE_UNDER  = "#e8e8f0"   # rgba(255,255,255,.35) on dark
COLOR_BTN_FILL    = "#382e55"   # avg of the website's white gradient
COLOR_BTN_BORDER  = "#78718c"   # rgba(255,255,255,.32) on btn fill
COLOR_BTN_HI      = "#847e96"   # rgba(255,255,255,.38) inset highlight
COLOR_BTN_TXT     = "#ffffff"
COLOR_SHADOW      = "#0a0418"   # outer drop shadow

# ================= AUTO INSTALL AHK (PER USER) =================
def ensure_ahk_installed():
    """Install AutoHotkey v2 to LOCALAPPDATA if missing. Returns True if AHK is ready."""
    if os.path.exists(AHK_EXE):
        return True
    temp_dir = tempfile.mkdtemp(prefix="ahk_bootstrap_")
    try:
        zip_path = os.path.join(temp_dir, "ahk.zip")
        extract_path = os.path.join(temp_dir, "extract")
        print("[i] Downloading AutoHotkey v2...")
        urllib.request.urlretrieve(AHK_URL, zip_path)
        with zipfile.ZipFile(zip_path, "r") as z:
            z.extractall(extract_path)
        os.makedirs(AHK_DIR, exist_ok=True)
        for root, _, files in os.walk(extract_path):
            rel = os.path.relpath(root, extract_path)
            target = AHK_DIR if rel == "." else os.path.join(AHK_DIR, rel)
            os.makedirs(target, exist_ok=True)
            for f in files:
                shutil.copy2(os.path.join(root, f), os.path.join(target, f))
        print("[i] AutoHotkey installed.")
    except Exception as e:
        print(f"[!] AHK install failed: {e}")
        return False
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return os.path.exists(AHK_EXE)

# ================= WIN32 DESKTOP HELPERS (ctypes) =================
# Windows-only; guarded so the module can also be imported on non-Windows
# (used for rendering previews under xvfb).
if IS_WINDOWS:
    user32 = ctypes.windll.user32
    DESK_GENERIC_ALL = 0x000F01FF

    user32.OpenInputDesktop.restype = wintypes.HDESK
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenDesktopW.restype = wintypes.HDESK
    user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.SetThreadDesktop.restype = wintypes.BOOL
    user32.SetThreadDesktop.argtypes = [wintypes.HDESK]
    user32.SwitchDesktop.restype = wintypes.BOOL
    user32.SwitchDesktop.argtypes = [wintypes.HDESK]
    user32.CloseDesktop.restype = wintypes.BOOL
    user32.CloseDesktop.argtypes = [wintypes.HDESK]
else:
    user32 = None
    DESK_GENERIC_ALL = 0

def save_original_desktop():
    """Grab the currently visible desktop so we can switch back to it on exit."""
    if not IS_WINDOWS:
        return None
    h = user32.OpenInputDesktop(0, False, DESK_GENERIC_ALL)
    if not h:
        print("[!] OpenInputDesktop failed; cannot save original desktop")
    return h

def attach_to_lock_desktop(timeout_s=3.0, step=0.3):
    """Wait for AHK to create LOCK_DESK, then move this thread onto it.

    Must be called BEFORE any tkinter window is created on this thread -
    SetThreadDesktop fails if the thread already owns GUI objects.
    """
    if not IS_WINDOWS:
        return None
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        h = user32.OpenDesktopW(LOCK_DESK_NAME, 0, False, DESK_GENERIC_ALL)
        if h:
            if user32.SetThreadDesktop(h):
                return h
            user32.CloseDesktop(h)
        time.sleep(step)
    return None

def restore_desktop(hOriginal):
    if hOriginal and IS_WINDOWS:
        user32.SwitchDesktop(hOriginal)
        user32.CloseDesktop(hOriginal)

# ================= TASK MANAGER DETECTOR =================
def watch_task_manager():
    """Kill any Taskmgr.exe as soon as it appears - blocks the Ctrl+Alt+Del
    -> Task Manager escape from the lock desktop."""
    TARGET = "Taskmgr.exe"
    seen_pids = set()
    while True:
        current_pids = set()
        try:
            for proc in psutil.process_iter(["pid", "name"]):
                if proc.info["name"] == TARGET:
                    pid = proc.info["pid"]
                    current_pids.add(pid)
                    if pid not in seen_pids:
                        print(f"[Detector] Task Manager detected (PID {pid})")
                        try:
                            proc.kill()
                        except Exception:
                            pass
        except Exception:
            pass
        seen_pids = current_pids
        time.sleep(0.2)

# ================= AHK LOCK DESKTOP SCRIPT =================
AHK_SCRIPT = r'''
#Requires AutoHotkey v2.0
#SingleInstance Force
#NoTrayIcon
Persistent

DESKTOP_ALL := 0x000F01FF
DESK_NAME := "VC_LOCK_DESK"

hDesk := DllCall("CreateDesktopW", "wstr", DESK_NAME, "ptr", 0, "ptr", 0, "uint", 0, "uint", DESKTOP_ALL, "ptr", 0, "ptr")
if !hDesk {
    hDesk := DllCall("OpenDesktopW", "wstr", DESK_NAME, "uint", 0, "bool", false, "uint", DESKTOP_ALL, "ptr")
    if !hDesk {
        ExitApp
    }
}

DllCall("SwitchDesktop", "ptr", hDesk)

SetTimer HoldDesk, 50

HoldDesk() {
    global hDesk
    DllCall("SwitchDesktop", "ptr", hDesk)
}
'''

def launch_lock_desktop():
    """Write the AHK script to a temp file and launch it. The AHK process
    creates the LOCK_DESK desktop, switches to it, and re-switches every
    50ms to keep the user trapped."""
    if not os.path.exists(AHK_EXE):
        print("[!] AutoHotkey binary not found; lock desktop disabled")
        return None
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ahk",
                                     mode="w", encoding="utf-8-sig") as f:
        f.write(AHK_SCRIPT)
        ahk_file = f.name
    try:
        proc = subprocess.Popen([AHK_EXE, ahk_file],
                                creationflags=0x08000000,  # CREATE_NO_WINDOW
                                close_fds=True)
    except Exception as e:
        print(f"[!] Failed to launch AHK: {e}")
        return None
    return proc

# ================= CODE / TOPIC (pure) =================
def current_slot():
    return int(time.time() // SLOT_SECONDS)

def remaining_in_slot():
    return SLOT_SECONDS - int(time.time() % SLOT_SECONDS)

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
    sessions = []
    seen = set()
    resp = None
    connected = None

    while not stop.is_set():
        slot = current_slot()
        valid_codes = {code_for(secret, s) for s in range(slot - LISTEN_SLOTS, slot + 2)}
        topics = [topic_for(code_for(secret, s), s)
                  for s in range(slot - LISTEN_SLOTS, slot + 2)] + sessions
        key = ",".join(topics)
        if key != connected:
            if resp:
                try: resp.close()
                except Exception: pass
            try:
                resp = urllib.request.urlopen(f"{NTFY}/{key}/json", timeout=50)
                connected = key
            except Exception:
                connected = None
                time.sleep(10)   # backoff on 429 / network errors
                continue
        try:
            line = resp.readline()
        except Exception:
            connected = None
            continue
        if not line:
            try: resp.close()
            except Exception: pass
            resp = None
            connected = None
            time.sleep(5)   # backoff when the stream closes prematurely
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
            connected = None
            status["text"] = "Synced - finish the captcha + ad on the website"
            ntfy_publish(msg.get("topic", topics[0]),
                         {"t": "pong", "nonce": nonce, "session": session})

        elif payload.get("t") == "unlock" and msg.get("topic") in sessions:
            unlocked.set()
            return

    if resp:
        try: resp.close()
        except Exception: pass

# ================= COLOR HELPERS =================
def _hex_to_rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

def _rgb_to_hex(rgb):
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"

def _blend_rgb(c1, c2, t):
    """Blend two RGB tuples. t=0 -> c1, t=1 -> c2."""
    return (int(c1[0] * (1 - t) + c2[0] * t),
            int(c1[1] * (1 - t) + c2[1] * t),
            int(c1[2] * (1 - t) + c2[2] * t))

RGB_BG_DEEP    = _hex_to_rgb(COLOR_BG_DEEP)
RGB_CARD_FILL  = _hex_to_rgb(COLOR_CARD_FILL)

# ================= SHAPE HELPERS =================
import math as _math

def _rrect_points(x1, y1, x2, y2, r, steps=24):
    """Generate polygon vertices that trace a smooth rounded rectangle.

    Each corner is sampled with `steps` points along a quarter-circle arc,
    so the polygon follows the true curve (no spline blobbiness).
    Returns a flat [x0, y0, x1, y1, ...] list.
    """
    r = min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0)
    if r < 1:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts = []
    # Corners listed clockwise starting from top-right; screen y is inverted,
    # so positive sin() goes downward which matches "clockwise on screen".
    corners = [
        (x2 - r, y1 + r, -_math.pi / 2, 0),           # top-right
        (x2 - r, y2 - r, 0,                _math.pi / 2),         # bottom-right
        (x1 + r, y2 - r, _math.pi / 2,     _math.pi),             # bottom-left
        (x1 + r, y1 + r, _math.pi,         3 * _math.pi / 2),     # top-left
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * (i / steps)
            pts.append(cx + r * _math.cos(a))
            pts.append(cy + r * _math.sin(a))
    return pts

def rrect_smooth(canvas, x1, y1, x2, y2, r, steps=24, **kw):
    """Smooth rounded rectangle on a tkinter Canvas. Uses a polygon with
    arc-generated vertices (no spline smoothing) so the corners are true
    quarter-circles instead of blobby curves."""
    pts = _rrect_points(x1, y1, x2, y2, r, steps=steps)
    return canvas.create_polygon(*pts, smooth=False, **kw)

def gradient_rrect(canvas, x1, y1, x2, y2, r,
                   top_rgb, bottom_rgb, steps=40, outline=None, width=1,
                   outline_steps=24, **kw):
    """Rounded rect with a vertical linear-gradient fill.

    Implemented as `steps` horizontal polygon slices, each a quad whose left
    and right edges follow the rounded-rect contour (so the gradient fills
    the whole rounded shape, not a square box)."""
    r = min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0)
    if r < 1:
        for i in range(steps):
            t = i / steps
            sy1 = y1 + (y2 - y1) * t
            sy2 = y1 + (y2 - y1) * (i + 1) / steps
            c = _rgb_to_hex(_blend_rgb(top_rgb, bottom_rgb, (i + 0.5) / steps))
            canvas.create_rectangle(x1, sy1, x2, sy2, fill=c, outline="", **kw)
        if outline:
            canvas.create_rectangle(x1, y1, x2, y2, outline=outline, width=width)
        return

    def edge_x(y, side):
        # left edge: x = (cx) - sqrt(r^2 - (y - cy)^2)
        # right edge: x = (cx) + sqrt(r^2 - (y - cy)^2)
        if y <= y1 + r:
            cy_ = y1 + r
            d = r * r - (y - cy_) * (y - cy_)
            off = _math.sqrt(d) if d > 0 else 0.0
            cx_ = (x1 + r) if side == 'l' else (x2 - r)
            return cx_ - off if side == 'l' else cx_ + off
        elif y >= y2 - r:
            cy_ = y2 - r
            d = r * r - (y - cy_) * (y - cy_)
            off = _math.sqrt(d) if d > 0 else 0.0
            cx_ = (x1 + r) if side == 'l' else (x2 - r)
            return cx_ - off if side == 'l' else cx_ + off
        else:
            return x1 if side == 'l' else x2

    for i in range(steps):
        t1 = i / steps
        t2 = (i + 1) / steps
        sy1 = y1 + (y2 - y1) * t1
        sy2 = y1 + (y2 - y1) * t2
        c = _rgb_to_hex(_blend_rgb(top_rgb, bottom_rgb, (i + 0.5) / steps))
        lx1 = edge_x(sy1, 'l'); rx1 = edge_x(sy1, 'r')
        lx2 = edge_x(sy2, 'l'); rx2 = edge_x(sy2, 'r')
        canvas.create_polygon(lx1, sy1, rx1, sy1, rx2, sy2, lx2, sy2,
                              fill=c, outline="", **kw)

    if outline:
        # Draw the rounded outline on top so the slice seams don't show.
        rrect_smooth(canvas, x1, y1, x2, y2, r, steps=outline_steps,
                     fill="", outline=outline, width=width)

def blurred_shadow(canvas, x1, y1, x2, y2, r,
                   offset_y, max_pad, alpha_peak, layers=10, **kw):
    """Faked box-shadow blur: `layers` dark rounded rects of increasing size,
    each composited over the aurora (approximated as RGB_BG_DEEP). The
    outermost layer is widest and faintest, the innermost is darkest and
    nearest the card. Drawn behind the card."""
    for i in range(layers, 0, -1):
        t = i / layers              # 1 (outer) .. 1/layers (inner)
        pad = max_pad * t
        a = alpha_peak * t * t      # quadratic falloff
        c = _rgb_to_hex(_blend_rgb(RGB_BG_DEEP, (0, 0, 0), a))
        sy = offset_y * t
        rrect_smooth(canvas, x1 - pad, y1 - pad + sy,
                     x2 + pad, y2 + pad + sy, r + pad, steps=20,
                     fill=c, outline="", **kw)

# ================= AURORA BACKGROUND =================
def _dist_to_rrect(px, py, x1, y1, x2, y2, r):
    """Shortest distance from (px, py) to a rounded rectangle.
    Returns 0 if the point is inside the rounded shape, else the positive
    euclidean distance to the nearest edge / corner arc."""
    # Clamp to bbox to find the closest point on the rectangle.
    cx = x1 if px < x1 else (x2 if px > x2 else px)
    cy = y1 if py < y1 else (y2 if py > y2 else py)
    # If the closest bbox point falls in a corner quadrant, the true
    # closest point is on the corner arc; offset by r toward the center.
    if cx < x1 + r and cy < y1 + r:
        ccx, ccy = x1 + r, y1 + r
    elif cx > x2 - r and cy < y1 + r:
        ccx, ccy = x2 - r, y1 + r
    elif cx < x1 + r and cy > y2 - r:
        ccx, ccy = x1 + r, y2 - r
    elif cx > x2 - r and cy > y2 - r:
        ccx, ccy = x2 - r, y2 - r
    else:
        # Closest point is on a straight edge (or inside).
        dx = px - cx
        dy = py - cy
        d2 = dx * dx + dy * dy
        # If inside the bbox and also inside the rounded shape, dist = 0.
        if d2 == 0.0:
            # Inside bbox; check whether we're in a corner cut-out.
            if (px < x1 + r and py < y1 + r):
                d = ((px - (x1 + r)) ** 2 + (py - (y1 + r)) ** 2) ** 0.5
                return max(0.0, d - r)
            if (px > x2 - r and py < y1 + r):
                d = ((px - (x2 - r)) ** 2 + (py - (y1 + r)) ** 2) ** 0.5
                return max(0.0, d - r)
            if (px < x1 + r and py > y2 - r):
                d = ((px - (x1 + r)) ** 2 + (py - (y2 - r)) ** 2) ** 0.5
                return max(0.0, d - r)
            if (px > x2 - r and py > y2 - r):
                d = ((px - (x2 - r)) ** 2 + (py - (y2 - r)) ** 2) ** 0.5
                return max(0.0, d - r)
            return 0.0
        return d2 ** 0.5
    # Corner region: distance to arc center minus r.
    d = ((px - ccx) ** 2 + (py - ccy) ** 2) ** 0.5
    return max(0.0, d - r)

def build_aurora_image(root, screen_w, screen_h,
                       card_bbox=None, max_dim=960):
    """Render the purple-magenta aurora from docs/index.html's body::before.

    Three layered radial gradients:
      - base radial from #2a1245 (center) to #17092e (corner)
      - magenta glow rgba(255,26,140,.48) at 66% 66%, radii 58% x 52%
      - purple  glow rgba(124,58,237,.42) at 24% 18%, radii 46% x 40%

    If `card_bbox` is given, a symmetric Gaussian drop shadow is composited
    around the card per-pixel. No grain, no backdrop-blur simulation -
    those were too slow and didn't read well. The card body is drawn as an
    opaque glass-tinted panel on top by paint_lock_screen.

    Render resolution is capped at `max_dim` per side (then zoomed up) to
    keep startup under ~2s on 1080p.
    """
    import tkinter as tk

    z = max(1, -(-max(screen_w, screen_h) // max_dim))
    LW = max(80, screen_w // z)
    LH = max(45, screen_h // z)
    img = tk.PhotoImage(width=LW, height=LH, master=root)

    bn  = (0x2a, 0x12, 0x45)
    bf  = (0x17, 0x09, 0x2e)
    mag = (0xff, 0x1a, 0x8c)
    pur = (0x7c, 0x3a, 0xed)

    inv_lw = 1.0 / max(1, LW - 1)
    inv_lh = 1.0 / max(1, LH - 1)

    if card_bbox is not None:
        cx1, cy1, cx2, cy2, cr = card_bbox
        sigma = screen_h * 0.070
        peak  = 0.50
        sx1 = cx1 * LW / screen_w
        sx2 = cx2 * LW / screen_w
        sy1 = cy1 * LH / screen_h
        sy2 = cy2 * LH / screen_h
        sr  = cr * min(LW / screen_w, LH / screen_h)
        rsigma = sigma * min(LW / screen_w, LH / screen_h)
        rinv_2sig2 = 1.0 / (2.0 * rsigma * rsigma)

    rows = []
    for y in range(LH):
        ny = y * inv_lh
        dy = ny - 0.5
        dy2 = dy * dy
        row = []
        for x in range(LW):
            nx = x * inv_lw
            dx = nx - 0.5

            # base radial
            dist = (dx * dx + dy2) ** 0.5 * 1.4142
            if dist > 1.0:
                dist = 1.0
            inv = 1.0 - dist
            r = int(bn[0] * inv + bf[0] * dist)
            g = int(bn[1] * inv + bf[1] * dist)
            b = int(bn[2] * inv + bf[2] * dist)

            # magenta glow at 66% 66%
            mdx = (nx - 0.66) / 0.58
            mdy = (ny - 0.66) / 0.52
            md = (mdx * mdx + mdy * mdy) ** 0.5
            m_a = (1.0 - md) * 0.48
            if m_a < 0.0:
                m_a = 0.0
            inv_m = 1.0 - m_a
            r = int(r * inv_m + mag[0] * m_a)
            g = int(g * inv_m + mag[1] * m_a)
            b = int(b * inv_m + mag[2] * m_a)

            # purple glow at 24% 18%
            pdx = (nx - 0.24) / 0.46
            pdy = (ny - 0.18) / 0.40
            pd = (pdx * pdx + pdy * pdy) ** 0.5
            p_a = (1.0 - pd) * 0.42
            if p_a < 0.0:
                p_a = 0.0
            inv_p = 1.0 - p_a
            r = int(r * inv_p + pur[0] * p_a)
            g = int(g * inv_p + pur[1] * p_a)
            b = int(b * inv_p + pur[2] * p_a)

            # Card glass: inside the rounded card, apply the website's exact
            # rgba(255,255,255,.07) tint. No saturate boost (it made the
            # magenta too hot without a real blur to soften it first), no
            # blur (too slow - the aurora is already smooth so it reads fine).
            if card_bbox is not None:
                d = _dist_to_rrect(x, y, sx1, sy1, sx2, sy2, sr)
                if d == 0.0:
                    # Flat 7% white tint = rgba(255,255,255,.07)
                    r = int(r * 0.93 + 255 * 0.07)
                    g = int(g * 0.93 + 255 * 0.07)
                    b = int(b * 0.93 + 255 * 0.07)
                elif d > 0.0:
                    # Gaussian drop shadow (0 30px 70px rgba(0,0,0,.5))
                    sa = peak * _math.exp(-d * d * rinv_2sig2)
                    if sa > 0.0:
                        inv_s = 1.0 - sa
                        r = int(r * inv_s)
                        g = int(g * inv_s)
                        b = int(b * inv_s)

            row.append(f"#{r:02x}{g:02x}{b:02x}")
        rows.append("{" + " ".join(row) + "}")
    img.put(" ".join(rows))

    if z > 1:
        img = img.zoom(z)
    return img

# ================= LOCK SCREEN RENDERING =================
def paint_lock_screen(canvas, w, h, secret, status):
    """Draw the entire lock screen (aurora + card + content) on `canvas`.
    Returns a dict of dynamic canvas items so tick() can itemconfig them
    without redrawing. Pure-tkinter, no Windows deps - used both by the
    real lock screen and by the render preview under xvfb."""

    # ---- card geometry (matches the website's centered section) ----
    # Computed first so we can bake the Gaussian drop shadow into the aurora.
    # Wide enough that the URL fits on one line at the chosen font size.
    card_w = min(w * 0.46, h * 0.62)
    card_h = h * 0.56
    cx1 = w / 2 - card_w / 2
    cy1 = h * 0.22
    cx2 = w / 2 + card_w / 2
    cy2 = cy1 + card_h
    card_r = min(card_w, card_h) * 0.085   # ~28px on a 330px card

    # ---- aurora background (with per-pixel Gaussian shadow for the card) ----
    aurora = build_aurora_image(canvas, w, h,
                                card_bbox=(cx1, cy1, cx2, cy2, card_r))
    canvas.aurora = aurora
    canvas.create_image(0, 0, image=aurora, anchor="nw", tags="bg")

    # ---- card border + top highlight (no opaque fill - the translucent
    # glass body is baked into the aurora via build_aurora_image) ----
    # Matches the website's CSS exactly:
    #   border: 1px solid rgba(255,255,255,.16)  ->  COLOR_CARD_BORDER
    #   box-shadow: inset 0 1px 0 rgba(255,255,255,.28)  ->  fading rim
    LIGHT_MAGENTA = (210, 160, 215)
    card_top = _blend_rgb(RGB_CARD_FILL, LIGHT_MAGENTA, 0.55)
    card_bot = _blend_rgb(RGB_CARD_FILL, LIGHT_MAGENTA, 0.20)
    rrect_smooth(canvas, cx1, cy1, cx2, cy2, card_r, steps=28,
                 fill="", outline=COLOR_CARD_BORDER, width=1, tags="bg")
    # Top rim highlight - fades in from the left, peaks upper-left, fades
    # out toward the right (reads as a specular sheen, not a hard bar).
    segs = 14
    rim_y = cy1 + 3
    rim_x1 = cx1 + card_r * 0.7
    rim_x2 = cx2 - card_r * 0.7
    for i in range(segs):
        t = i / (segs - 1)
        if t < 0.15:
            a = 0.40 * (t / 0.15)
        elif t > 0.85:
            a = 0.08 * ((1.0 - t) / 0.15)
        else:
            tt = (t - 0.15) / 0.70
            a = 0.40 * (1 - tt) + 0.12 * tt
        c = _rgb_to_hex(_blend_rgb(card_top, (255, 255, 255), a))
        sx1 = rim_x1 + (rim_x2 - rim_x1) * i / segs
        sx2 = rim_x1 + (rim_x2 - rim_x1) * (i + 1) / segs
        canvas.create_line(sx1, rim_y, sx2, rim_y,
                           fill=c, width=1, tags="bg")

    # ---- dynamic content ----
    # Lead text
    lead_y = cy1 + card_h * 0.10
    canvas.create_text(w / 2, int(lead_y),
                       text="Enter this code on the unlock site:",
                       fill=COLOR_LEAD, width=card_w * 0.86,
                       font=("Segoe UI", int(h * 0.022)), tags="dyn")

    # URL - sized to fit on ONE line. At 0.020*h the URL
    # "https://schnoplet.github.io/virus-concept/" (~45 chars) fits in the
    # card width with room to spare on 1080p / 1440p / 4K.
    url_y = cy1 + card_h * 0.185
    canvas.create_text(w / 2, int(url_y), text=WEBSITE_URL,
                       fill=COLOR_ACCENT, width=card_w * 0.92,
                       font=("Segoe UI", int(h * 0.020), "bold"), tags="dyn")

    # Code slots - 6 digits with underlines.
    # CRITICAL: the underline must sit BELOW the digit's bottom edge, not
    # inside the glyph (otherwise it appears as a strike-through line).
    # For a font of size S with anchor=center, the glyph bottom for digits
    # (no descenders) is roughly at anchor + S*0.38. We place the underline
    # at anchor + S*0.52 so there's a clean ~S*0.14 gap.
    code_step = card_w * 0.135
    code_x0 = w / 2 - 2.5 * code_step
    code_y = cy1 + card_h * 0.37
    code_font_size = int(h * 0.085)
    code_under_y = code_y + int(code_font_size * 0.52)
    code_items = []
    for i in range(CODE_DIGITS):
        x = code_x0 + i * code_step
        code_items.append(canvas.create_text(
            int(x), int(code_y), text=" ",
            fill=COLOR_CODE_TXT,
            font=("Consolas", code_font_size, "bold"), tags="dyn"))
        canvas.create_line(int(x - code_step * 0.38), int(code_under_y),
                           int(x + code_step * 0.38), int(code_under_y),
                           fill=COLOR_CODE_UNDER, width=3, tags="dyn")

    # Countdown pill - flat translucent fill + 1px border (matches website's
    # rgba(255,255,255,.08) + 1px rgba(255,255,255,.16) border). No bevels.
    pill_w = card_w * 0.40
    pill_h = h * 0.052
    pill_cy = cy1 + card_h * 0.60
    rrect_smooth(canvas,
                 w / 2 - pill_w / 2, pill_cy - pill_h / 2,
                 w / 2 + pill_w / 2, pill_cy + pill_h / 2, pill_h / 2,
                 steps=28,
                 fill=COLOR_PILL_FILL, outline=COLOR_PILL_BORDER, width=1,
                 tags="dyn")
    pill_text = canvas.create_text(w / 2, int(pill_cy), text="Resets in 60s",
                                   fill=COLOR_PILL_TXT,
                                   font=("Segoe UI", int(h * 0.020)),
                                   tags="dyn")

    # Bottom "button" - simple gradient + 1px border (matches website's
    # linear-gradient(rgba(255,255,255,.17), rgba(255,255,255,.05)) +
    # 1px rgba(255,255,255,.32) border). No feathered highlights.
    btn_w = card_w * 0.88
    btn_h = h * 0.072
    btn_cy = cy1 + card_h * 0.82
    btn_x1 = w / 2 - btn_w / 2
    btn_x2 = w / 2 + btn_w / 2
    btn_y1 = btn_cy - btn_h / 2
    btn_y2 = btn_cy + btn_h / 2
    btn_top = _blend_rgb(RGB_CARD_FILL, (255, 255, 255), 0.22)
    btn_bot = _blend_rgb(RGB_CARD_FILL, (255, 255, 255), 0.08)
    gradient_rrect(canvas, btn_x1, btn_y1, btn_x2, btn_y2, btn_h / 2,
                   btn_top, btn_bot, steps=40,
                   outline=COLOR_BTN_BORDER, width=1, tags="dyn")
    btn_text = canvas.create_text(w / 2, int(btn_cy),
                                  text="Waiting for sync...",
                                  fill=COLOR_BTN_TXT,
                                  font=("Segoe UI", int(h * 0.022), "bold"),
                                  width=btn_w * 0.86, tags="dyn")

    return {
        "code_items": code_items,
        "pill_text": pill_text,
        "btn_text": btn_text,
    }

# ================= LOCK SCREEN (tkinter, stdlib) =================
def run_lock_screen(secret, status, unlocked):
    import tkinter as tk

    root = tk.Tk()
    root.title("virus-concept")
    root.configure(bg=COLOR_BG_DEEP)
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.overrideredirect(True)
    root.focus_force()
    root.protocol("WM_DELETE_WINDOW", lambda: None)   # ignore Alt+F4
    root.config(cursor="none")                          # hide mouse cursor

    canvas = tk.Canvas(root, bg=COLOR_BG_DEEP, highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    w = root.winfo_screenwidth()
    h = root.winfo_screenheight()

    items = paint_lock_screen(canvas, w, h, secret, status)

    # Seed the dynamic fields right away (no 250ms flash of empty content)
    code = code_for(secret, current_slot())
    for i, ch in enumerate(code):
        canvas.itemconfig(items["code_items"][i], text=ch)
    canvas.itemconfig(items["pill_text"],
                      text=f"Resets in {remaining_in_slot()}s")
    canvas.itemconfig(items["btn_text"],
                      text=status["text"].strip() or "Waiting for sync...")
    canvas.update_idletasks()

    # ESC hold-to-exit (3 seconds)
    esc_since = [None]
    root.bind("<KeyPress-Escape>",
              lambda e: esc_since.__setitem__(0, esc_since[0] or time.time()))
    root.bind("<KeyRelease-Escape>", lambda e: esc_since.__setitem__(0, None))

    def tick():
        if unlocked.is_set():
            root.destroy()
            return
        code = code_for(secret, current_slot())
        for i, ch in enumerate(code):
            canvas.itemconfig(items["code_items"][i], text=ch)
        canvas.itemconfig(items["pill_text"],
                          text=f"Resets in {remaining_in_slot()}s")
        s = status["text"].strip() or "Waiting for sync..."
        canvas.itemconfig(items["btn_text"], text=s)
        if esc_since[0] and time.time() - esc_since[0] >= 3:
            root.destroy()
            return
        root.after(250, tick)

    root.after(250, tick)
    root.mainloop()

# ================= MAIN =================
def main():
    print("[i] virus-concept locked edition starting...")
    ahk_ok = ensure_ahk_installed()

    # Save original desktop BEFORE switching (so we can restore on exit)
    hOriginal = save_original_desktop() if ahk_ok else None

    # Task manager detector runs regardless of whether the desktop trap
    # succeeds - if we fall back to running on the current desktop, killing
    # Taskmgr.exe still helps keep the lock screen on top.
    threading.Thread(target=watch_task_manager, daemon=True).start()

    # Launch AHK to create + switch to + hold LOCK_DESK
    ahk_proc = None
    hDesk = None
    if ahk_ok:
        ahk_proc = launch_lock_desktop()
        if ahk_proc:
            print("[i] Lock desktop launched, waiting for switch...")
            time.sleep(1.0)
            hDesk = attach_to_lock_desktop()
            if not hDesk:
                print("[!] Could not attach to lock desktop; running on current desktop")
                if ahk_proc.poll() is None:
                    ahk_proc.terminate()
                    try: ahk_proc.wait(timeout=2)
                    except subprocess.TimeoutExpired: ahk_proc.kill()
                ahk_proc = None
                if hOriginal:
                    restore_desktop(hOriginal)
                    hOriginal = None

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
        # Kill AHK first so its 50ms SwitchDesktop timer stops, otherwise
        # it could re-trap the user right after we restore the original desktop.
        if ahk_proc and ahk_proc.poll() is None:
            ahk_proc.terminate()
            try: ahk_proc.wait(timeout=2)
            except subprocess.TimeoutExpired: ahk_proc.kill()
        if hOriginal:
            restore_desktop(hOriginal)
        if hDesk:
            user32.CloseDesktop(hDesk)

    print("[+] Unlock signal received - exiting." if unlocked.is_set()
          else "[+] Window closed - exiting.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
