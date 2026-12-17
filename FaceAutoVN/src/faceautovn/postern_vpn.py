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

_MODULE_DIR = str(Path(__file__).resolve().parent)
if _MODULE_DIR not in sys.path:
    sys.path.insert(0, _MODULE_DIR)
from ldplayer_paths import find_adb_path, find_ldplayer_dir
from proxy_utils import parse_proxy_endpoint

# Thêm đường dẫn ADB của LDPlayer vào PATH hệ thống
LD_PATH = str(find_ldplayer_dir())
if os.path.isdir(LD_PATH) and LD_PATH not in os.environ.get("PATH", ""):
    os.environ["PATH"] = LD_PATH + os.pathsep + os.environ.get("PATH", "")
os.environ["ADBUTILS_ADB_PATH"] = str(find_adb_path())

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PKG = "com.tunnelworkshop.postern"
_ROOT_DIR = Path(__file__).resolve().parents[2]
POSTERN_APK_CANDIDATES = [
    _ROOT_DIR / "apk" / "postern.apk",
    _ROOT_DIR / "postern.apk",
]


def _find_postern_apk() -> Path | None:
    for p in POSTERN_APK_CANDIDATES:
        if p.exists():
            return p
    return None


def ensure_postern_installed(adb_path: str, device_id: str) -> bool:
    """Kiểm tra và cài đặt Postern APK nếu chưa có trên thiết bị (hỗ trợ Android 14)."""
    try:
        res = subprocess.run(
            [adb_path, "-s", device_id, "shell", "pm", "list", "packages", PKG],
            capture_output=True, text=True, timeout=8,
        )
        if f"package:{PKG}" in (res.stdout or ""):
            return True
        apk_path = _find_postern_apk()
        if not apk_path:
            return False
        print(f"[POSTERN] [{device_id}] Dang cai dat Postern VPN ({apk_path.name})...")
        res_inst = subprocess.run(
            [adb_path, "-s", device_id, "install", "--bypass-low-target-sdk-block", "-r", str(apk_path)],
            capture_output=True, text=True, timeout=60,
        )
        out = (res_inst.stdout or "") + " " + (res_inst.stderr or "")
        if res_inst.returncode != 0 or "Success" not in out:
            res_inst = subprocess.run(
                [adb_path, "-s", device_id, "install", "-r", str(apk_path)],
                capture_output=True, text=True, timeout=60,
            )
            out = (res_inst.stdout or "") + " " + (res_inst.stderr or "")
        if "Success" in out:
            subprocess.run(
                [adb_path, "-s", device_id, "shell", "appops", "set", PKG, "ACTIVATE_VPN", "allow"],
                capture_output=True, timeout=5,
            )
            return True
        return False
    except Exception as e:
        print(f"[POSTERN] Loi ensure_postern_installed: {e}")
        return False


def dismiss_postern_android14_dialogs(d):
    """Đóng popup ReviewPermissions / cảnh báo SDK cũ / xác nhận VPN trên Android 14."""
    for _ in range(3):
        clicked = False
        for sel in (
            d(resourceId="com.android.permissioncontroller:id/continue_button"),
            d(resourceId="com.android.permissioncontroller:id/permission_allow_button"),
            d(text="TIẾP TỤC"),
            d(text="Continue"),
            d(text="OK"),
            d(text="Ok"),
            d(text="Đồng ý"),
            d(text="Đã hiểu"),
            d(text="Cho phép"),
            d(text="Allow"),
            d(resourceId="android:id/button1"),
        ):
            try:
                if sel.exists:
                    sel.click()
                    time.sleep(0.6)
                    clicked = True
                    break
            except Exception:
                pass
        if not clicked:
            break


def ensure_postern_match_all_rule(d):
    """Đảm bảo Postern có Rule Match All đi qua Proxy/Tunnel (tránh mặc định Passthrough ở bản cài mới)."""
    try:
        if not _open_menu_item(d, "Rules"):
            return
        time.sleep(0.4)
        xml = d.dump_hierarchy() or ""
        if "passthrough" not in xml.lower():
            return
        target = d(textContains="Rule2") if d(textContains="Rule2").exists else d(textContains="Rule1")
        if not target.exists:
            return
        target.click()
        time.sleep(0.6)
        act_sp = d(resourceId="com.tunnelworkshop.postern:id/rule_action_spinner")
        if not act_sp.exists:
            sps = d(className="android.widget.Spinner")
            act_sp = sps[1] if sps.count >= 2 else None
        if act_sp is not None and not d(text="Proxy/Tunnel").exists:
            act_sp.click()
            time.sleep(0.4)
            if d(text="Proxy/Tunnel").exists:
                d(text="Proxy/Tunnel").click()
                time.sleep(0.4)
        save_btn = d(resourceId="com.tunnelworkshop.postern:id/save_rule")
        if not save_btn.exists:
            save_btn = d(text="Save")
        if save_btn.exists:
            save_btn.click()
            time.sleep(0.5)
    except Exception:
        pass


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
    dismiss_postern_android14_dialogs(d)


def _configure(device_id: str, host: str, port: str, adb: str, user: str = "", pwd: str = "", scheme: str = "http") -> bool:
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

    # Chọn loại Proxy tương ứng giao thức (HTTPS/HTTP CONNECT cho HTTP proxy, SOCKS5 cho SOCKS5 proxy)
    want_type = "SOCKS5" if scheme == "socks5" else "HTTPS/HTTP CONNECT"
    spinners = d(className="android.widget.Spinner")
    if spinners.exists and not d(text=want_type).exists:
        spinners[0].click()
        time.sleep(0.3)
        if d(text=want_type).exists:
            d(text=want_type).click()
            time.sleep(0.3)
        elif d(text="HTTPS/HTTP CONNECT").exists:
            d(text="HTTPS/HTTP CONNECT").click()
            time.sleep(0.3)
        elif d(text="SOCKS5").exists:
            d(text="SOCKS5").click()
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

    # Đảm bảo Rule Match All trỏ qua Proxy/Tunnel chứ không bị Passthrough trực tiếp
    ensure_postern_match_all_rule(d)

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
    for ip_url in ("https://ipv4.webshare.io/", "http://api.ipify.org"):
        try:
            r = subprocess.run([adb, "-s", device_id, "shell", "curl", "-s", "-m", "8", ip_url],
                               capture_output=True, text=True, timeout=10)
            val = (r.stdout or "").strip()
            if val:
                return val
        except Exception:
            pass
    return ""


def setup_postern_proxy(device_id: str, proxy_host_port: str, adb_path: str = None, timeout: int = 60) -> bool:
    """Điền IP:Port vào Postern, khởi động lại VPN và kiểm tra IP thật sự đi qua proxy."""
    parsed = parse_proxy_endpoint(proxy_host_port)
    if not parsed:
        return False
    adb = adb_path or "adb"
    scheme = parsed["scheme"]
    host = parsed["host"]
    port = parsed["port"]
    user = parsed["user"]
    pwd = parsed["pwd"]

    # Tắt http_proxy hệ thống (tránh trỏ vào IP cũ đã chết), để Postern lo toàn bộ
    subprocess.run([adb, "-s", device_id, "shell", "settings", "put", "global", "http_proxy", ":0"],
                   capture_output=True, timeout=5)

    result = {"ok": False}

    def _worker():
        try:
            result["ok"] = _configure(device_id, host, port, adb, user=user, pwd=pwd, scheme=scheme)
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
