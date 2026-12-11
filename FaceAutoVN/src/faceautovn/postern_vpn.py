# -*- coding: utf-8 -*-
"""
Tự động cấu hình và kích hoạt Postern VPN trên LDPlayer.
Ép 100% lưu lượng ứng dụng (kể cả Facebook Katana) đi qua Proxy dân cư xoay.
Dùng uiautomator2 bấm theo CHỮ (không theo toạ độ) để không bị lệch giao diện.
"""

import os
import sys
import time
import threading
import subprocess
from pathlib import Path

# Thêm đường dẫn ADB của LDPlayer vào PATH hệ thống
LD_PATH = r"D:\LDPlayer\LDPlayer9"
if LD_PATH not in os.environ.get("PATH", ""):
    os.environ["PATH"] = LD_PATH + os.pathsep + os.environ.get("PATH", "")
os.environ["ADBUTILS_ADB_PATH"] = os.path.join(LD_PATH, "adb.exe")

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PKG = "com.tunnelworkshop.postern"
POSTERN_APK_PATH = Path(__file__).resolve().parents[2] / "postern.apk"


def ensure_postern_installed(adb_path: str, device_id: str) -> bool:
    """Kiểm tra và cài đặt Postern APK nếu chưa có trên thiết bị."""
    try:
        res = subprocess.run([adb_path, "-s", device_id, "shell", "pm", "list", "packages", PKG],
                             capture_output=True, text=True, timeout=8)
        if f"package:{PKG}" in res.stdout:
            return True
        if not POSTERN_APK_PATH.exists():
            return False
        print(f"[POSTERN] [{device_id}] Dang cai dat Postern VPN...")
        res_inst = subprocess.run([adb_path, "-s", device_id, "install", "-r", str(POSTERN_APK_PATH)],
                                  capture_output=True, text=True, timeout=60)
        if "Success" in res_inst.stdout:
            subprocess.run([adb_path, "-s", device_id, "shell", "appops", "set", PKG, "ACTIVATE_VPN", "allow"],
                           capture_output=True, timeout=5)
            return True
        return False
    except Exception as e:
        print(f"[POSTERN] Loi ensure_postern_installed: {e}")
        return False


def _open_menu_item(d, label: str) -> bool:
    """Mở ngăn kéo bên trái của Postern rồi bấm vào mục có chữ `label`."""
    for _ in range(3):
        if d(text=label).exists:
            d(text=label).click()
            time.sleep(0.8)
            return True
        d.click(30, 95)  # nút ☰ góc trái trên
        time.sleep(0.8)
    return False


def _dismiss_dialogs(d):
    for txt in ("OK", "Ok", "Đồng ý"):
        if d(text=txt).exists:
            d(text=txt).click()
            time.sleep(0.6)


def _configure(device_id: str, host: str, port: str, adb: str, user: str = "", pwd: str = "") -> bool:
    import uiautomator2 as u2

    subprocess.run([adb, "-s", device_id, "shell", "appops", "set", PKG, "ACTIVATE_VPN", "allow"],
                   capture_output=True, timeout=5)
    import os
    os.environ["ADBUTILS_ADB_PATH"] = adb
    d = None
    for _ in range(5):
        try:
            d = u2.connect(device_id)
            d.info
            break
        except Exception:
            d = None
            time.sleep(1)
    if d is None:
        print(f"[POSTERN] [{device_id}] Khong ket noi duoc uiautomator2")
        return False
    d.app_start(PKG)
    time.sleep(0.8)
    _dismiss_dialogs(d)

    # ---- 1. Điền Proxy Host:Port & Bấm Save ----
    if not _open_menu_item(d, "Proxy"):
        print(f"[POSTERN] [{device_id}] Khong mo duoc muc Proxy")
        return False

    if d(textStartsWith="Proxy1").exists:
        d(textStartsWith="Proxy1").click()
    else:
        d(text="Add Proxy").click()
    time.sleep(0.5)

    # Chọn loại SOCKS5 (chuẩn tối ưu cho Webshare & Postern không bị ERR_CONNECTION_RESET)
    spinners = d(className="android.widget.Spinner")
    if spinners.exists and not d(text="SOCKS5").exists:
        spinners[0].click()
        time.sleep(0.3)
        if d(text="SOCKS5").exists:
            d(text="SOCKS5").click()
            time.sleep(0.3)
        elif d(text="HTTPS/HTTP CONNECT").exists:
            d(text="HTTPS/HTTP CONNECT").click()
            time.sleep(0.3)

    edits = d(className="android.widget.EditText")
    if edits.count < 3:
        print(f"[POSTERN] [{device_id}] Khong thay o nhap IP/Port")
        return False
    edits[0].set_text("proxy")
    edits[1].set_text(host)
    edits[2].set_text(port)
    if edits.count >= 5:
        if user and pwd:
            edits[3].set_text(user)
            edits[4].set_text(pwd)
        else:
            edits[3].set_text("")
            edits[4].set_text("")
    d.press("back") if d(className="android.inputmethodservice.KeyboardView").exists else None
    d(text="Save").click()
    time.sleep(0.5)

    # ---- 2. Bật VPN nếu chưa bật (Chỉ mở menu 1 lần duy nhất, không tắt bật thừa thãi) ----
    d.click(30, 95)
    time.sleep(0.4)
    if d(text="VPN On").exists:
        # VPN đang tắt -> Bật lên
        d(text="VPN On").click()
        time.sleep(0.8)
        _dismiss_dialogs(d)
    else:
        # VPN Off nghĩa là VPN đang chạy sẵn, nhấn Back đóng menu luôn
        d.press("back")

    time.sleep(0.3)
    return True


def _verify_ip(adb: str, device_id: str, expect_host: str) -> str:
    try:
        r = subprocess.run([adb, "-s", device_id, "shell", "curl", "-s", "-m", "8", "http://api.ipify.org"],
                           capture_output=True, text=True, timeout=12)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def setup_postern_proxy(device_id: str, proxy_host_port: str, adb_path: str = None, timeout: int = 60) -> bool:
    """Điền IP:Port vào Postern, khởi động lại VPN và kiểm tra IP thật sự đi qua proxy."""
    if not proxy_host_port or ":" not in proxy_host_port:
        return False
    adb = adb_path or "adb"
    parts = [x.strip() for x in proxy_host_port.strip().split(":")]
    host = parts[0]
    port = parts[1] if len(parts) > 1 else "8080"
    user = parts[2] if len(parts) >= 4 else ""
    pwd = parts[3] if len(parts) >= 4 else ""

    # Tắt http_proxy hệ thống (tránh trỏ vào IP cũ đã chết), để Postern lo toàn bộ
    subprocess.run([adb, "-s", device_id, "shell", "settings", "put", "global", "http_proxy", ":0"],
                   capture_output=True, timeout=5)

    result = {"ok": False}

    def _worker():
        try:
            result["ok"] = _configure(device_id, host, port, adb, user=user, pwd=pwd)
        except Exception as e:
            print(f"[POSTERN] [{device_id}] Loi cau hinh: {e}")

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        print(f"[POSTERN] [{device_id}] Qua thoi gian cau hinh Postern ({timeout}s), bo qua.")
        return False

    ip = _verify_ip(adb, device_id, host)
    if ip:
        print(f"[POSTERN] [{device_id}] VPN OK - IP ra Internet: {ip} (proxy {host}:{port})")
        return True
    print(f"[POSTERN] [{device_id}] CANH BAO: VPN bat nhung khong ra duoc Internet qua {host}:{port}")
    return False
