"""virus-concept, locked edition (pywebview + real CSS glass).

No ntfy.sh. No network connection. The unlock flow is purely time-based:

  1. PC shows a 6-digit display code (HMAC-SHA256 of (SECRET, "display|slot"))
     that changes every 60 seconds.
  2. User enters that code on the website (schnoplet.github.io/virus-concept).
  3. Website independently computes the same code from the current time +
     SECRET and verifies it.  -> captcha -> 30s unskippable ad.
  4. After the ad, website shows the UNLOCK code (HMAC of "unlock|slot").
  5. User types the unlock code into the PC's input field.
  6. PC verifies it matches and unlocks.

The lock screen is a pywebview window loading pc_lock.html, which uses the
exact same CSS as the website (real backdrop-filter blur, real glass, real
fonts). AutoHotkey v2 is auto-installed to create a separate Windows desktop
so the user can't Alt+Tab out; Task Manager is killed in a loop.

Run:      pip install pywebview psutil
          python main.py
Exit:     enter the correct unlock code, or hold ESC 3 seconds.
"""

import hashlib
import hmac
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
import shutil

import psutil

# ================= CONFIG =================
SLOT_SECONDS = 60
# Shared secret - MUST match index.html on the website. Both sides use this
# to independently compute the display code and unlock code from the time.
SECRET = "virus-concept-v2-shared-key-7f3a9b2e"
WEBSITE_URL = "https://schnoplet.github.io/virus-concept/"

# ================= CODE GENERATION (shared with website) =================
def code_for(slot, purpose):
    """6-digit code: HMAC-SHA256(SECRET, purpose|slot) first 4 bytes mod 1e6."""
    msg = f"{purpose}|{slot}".encode()
    digest = hmac.new(SECRET.encode(), msg, hashlib.sha256).digest()
    return str(int.from_bytes(digest[:4], "big") % 10**6).zfill(6)

def current_slot():
    return int(time.time() // SLOT_SECONDS)

def remaining_in_slot():
    return SLOT_SECONDS - int(time.time() % SLOT_SECONDS)

# ================= AHK AUTO-INSTALL + DESKTOP TRAP =================
AHK_URL = "https://github.com/AutoHotkey/AutoHotkey/releases/download/v2.0.19/AutoHotkey_2.0.19.zip"
_localappdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
AHK_DIR = os.path.join(_localappdata, "Programs", "AutoHotkey", "v2")
AHK_EXE = os.path.join(AHK_DIR, "AutoHotkey64.exe")
LOCK_DESK_NAME = "VC_LOCK_DESK"
IS_WINDOWS = os.name == "nt"

def ensure_ahk_installed():
    if os.path.exists(AHK_EXE):
        return True
    temp_dir = tempfile.mkdtemp(prefix="ahk_bootstrap_")
    try:
        zip_path = os.path.join(temp_dir, "ahk.zip")
        print("[i] Downloading AutoHotkey v2...")
        urllib.request.urlretrieve(AHK_URL, zip_path)
        with zipfile.ZipFile(zip_path, "r") as z:
            z.extractall(os.path.join(temp_dir, "extract"))
        os.makedirs(AHK_DIR, exist_ok=True)
        for root, _, files in os.walk(os.path.join(temp_dir, "extract")):
            rel = os.path.relpath(root, os.path.join(temp_dir, "extract"))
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
    if !hDesk { ExitApp }
}
DllCall("SwitchDesktop", "ptr", hDesk)
SetTimer HoldDesk, 50
HoldDesk() {
    global hDesk
    DllCall("SwitchDesktop", "ptr", hDesk)
}
'''

def launch_lock_desktop():
    if not IS_WINDOWS or not os.path.exists(AHK_EXE):
        return None
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ahk",
                                     mode="w", encoding="utf-8-sig") as f:
        f.write(AHK_SCRIPT)
        ahk_file = f.name
    try:
        return subprocess.Popen([AHK_EXE, ahk_file],
                                creationflags=0x08000000, close_fds=True)
    except Exception as e:
        print(f"[!] Failed to launch AHK: {e}")
        return None

# ================= WIN32 DESKTOP ATTACH =================
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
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

def save_original_desktop():
    h = user32.OpenInputDesktop(0, False, DESK_GENERIC_ALL)
    if not h:
        print("[!] OpenInputDesktop failed")
    return h

def attach_to_lock_desktop(timeout_s=3.0, step=0.3):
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
    TARGET = "Taskmgr.exe"
    seen_pids = set()
    while True:
        current = set()
        try:
            for proc in psutil.process_iter(["pid", "name"]):
                if proc.info["name"] == TARGET:
                    pid = proc.info["pid"]
                    current.add(pid)
                    if pid not in seen_pids:
                        print(f"[Detector] Task Manager detected (PID {pid})")
                        try:
                            proc.kill()
                        except Exception:
                            pass
        except Exception:
            pass
        seen_pids = current
        time.sleep(0.2)

# ================= PYWEBVIEW API =================
class LockScreenApi:
    """JS-callable API exposed via pywebview's js_api."""

    def __init__(self):
        self.window = None  # set after window creation

    def get_state(self):
        """Called by JS every second. Returns current display code + countdown."""
        slot = current_slot()
        return {
            "code": code_for(slot, "display"),
            "remaining": remaining_in_slot(),
        }

    def verify_unlock(self, entered_code):
        """Called by JS when user enters a 6-digit unlock code.
        Returns True if it matches the current or previous slot's unlock code."""
        code = str(entered_code).strip().replace(" ", "").zfill(6)
        if len(code) != 6 or not code.isdigit():
            return False
        slot = current_slot()
        for s in (slot, slot - 1):
            if code == code_for(s, "unlock"):
                return True
        return False

    def unlock(self):
        """Called by JS when the unlock code is correct (or ESC held 3s)."""
        if self.window:
            self.window.destroy()
        return True

# ================= MAIN =================
def main():
    print("[i] virus-concept locked edition (pywebview) starting...")
    ahk_ok = ensure_ahk_installed()

    hOriginal = save_original_desktop() if ahk_ok else None
    threading.Thread(target=watch_task_manager, daemon=True).start()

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
                ahk_proc = None
                if hOriginal:
                    restore_desktop(hOriginal)
                    hOriginal = None

    # Print the code for console visibility
    code = code_for(current_slot(), "display")
    print(f"[i] Lock screen active. Unlock at: {WEBSITE_URL}")
    print(f"[i] Display code: {code}  (resets every {SLOT_SECONDS}s)")
    print(f"[i] After completing the captcha + ad on the website,")
    print(f"    it will show you an unlock code to type back here.")

    try:
        import webview
    except ImportError:
        print("[!] pywebview not installed. Run: pip install pywebview")
        print("[!] Falling back - no lock screen will be shown.")
        input("[i] Press Enter to exit...")
        return 1

    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pc_lock.html")
    if not os.path.exists(html_path):
        print(f"[!] {html_path} not found")
        return 1

    api = LockScreenApi()
    window = webview.create_window(
        "virus-concept",
        html_path,
        js_api=api,
        fullscreen=True,
        frameless=True,
        on_top=True,
        easy_drag=False,
    )
    api.window = window

    try:
        webview.start()  # blocks until window closes
    finally:
        if ahk_proc and ahk_proc.poll() is None:
            ahk_proc.terminate()
            try:
                ahk_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                ahk_proc.kill()
        if hOriginal:
            restore_desktop(hOriginal)
        if hDesk:
            user32.CloseDesktop(hDesk)

    print("[+] Lock screen closed.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
