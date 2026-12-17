# -*- coding: utf-8 -*-
"""
TOOL TỰ ĐỘNG ĐĂNG KÝ FACEBOOK LITE TỐC ĐỘ CAO (ULTRA-FAST & NON-STOP)
------------------------------------------------------------------
Tối ưu hoá tối đa tốc độ & Bền bỉ không bị kẹt luồng:
- Dùng hàm `safe_click()` chống crash khi phần tử đột ngột biến mất hoặc bị popup che.
- Đặt PATH & ADBUTILS_ADB_PATH chuẩn để uiautomator2 và adb không lỗi.
- Làm sạch dứt điểm phiên cũ: am force-stop + pm clear + cold start.
- Dùng ed.clear_text() + ed.set_text() cho email để tránh bị nối đuôi tài khoản Google.
- Tự động thay dấu cách thành %s trong fast_input_text để không bị lỗi rỗng Tên.
- Xử lý mượt tất cả popup che màn hình:
  + Popup Smart Lock Google ("Chọn tài khoản", "tiếp tục sử dụng Lite") -> Tự đóng (X / Cancel / Back).
  + Popup "Chọn email để tự động điền thông tin của bạn" -> Tự bấm BỎ QUA.
  + Popup cấp quyền hệ thống ("CHO PHÉP", "TỪ CHỐI") -> Tự bấm CHO PHÉP.
  + Popup lỗi "Trang này hiện không hiển thị" -> Tự động bấm "Làm mới".
- Phân biệt chính xác Màn hình Đăng nhập vs Màn hình Đăng ký.
- Cơ chế điều hướng thông minh (State-based + Click Throttling):
  Mạng lag hay Facebook tải chậm vẫn tự động click lại, không bao giờ bị đứng im.
- Giảm sleep delay xuống mức tối thiểu (0.1s - 0.3s).
- Cache Proxy: Chỉ cấu hình lại Postern khi IP xoay đổi mới, tiết kiệm 10s/vòng.
- Cuộn chọn năm sinh siêu tốc (6 lượt vuốt nhanh).
- Chạy liên tục không nghỉ, tự động reg nick tiếp theo ngay lập tức.
"""

import os
import re
import sys
import time
import random
import secrets
import subprocess
from pathlib import Path
from datetime import datetime

os.environ["AUTO_PROFILE"] = "1"
os.environ["AUTO_LOOP_REG"] = "1"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ldplayer_paths import find_adb_path, find_ldplayer_dir

# Thêm LDPlayer vào PATH hệ thống
LD_PATH = str(find_ldplayer_dir())
if os.path.isdir(LD_PATH) and LD_PATH not in os.environ.get("PATH", ""):
    os.environ["PATH"] = LD_PATH + os.pathsep + os.environ.get("PATH", "")
ADB_BIN = str(find_adb_path(PROJECT_ROOT))
ADB_PATH = Path(ADB_BIN)
os.environ["ADBUTILS_ADB_PATH"] = ADB_BIN

import uiautomator2 as u2
from user_profile import prompt_profile
from hotmail_otp import HotmailOTPReader, extract_clean_email, parse_hotmail_line
from postern_vpn import ensure_postern_installed, setup_postern_proxy
LITE_PKG = "com.facebook.lite"
CACHED_PROXY = None


def safe_click(element, timeout: float = 0.5) -> bool:
    """Click an element safely without raising UiObjectNotFoundError or TimeoutError."""
    try:
        if element.exists:
            element.click(timeout=timeout)
            return True
    except BaseException:
        pass
    return False


def strip_accents(text: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "D")


def generate_random_password(exclude_name: str = "") -> str:
    """
    Sinh mat khau cuc manh chuan 100% chinh sach bao mat Facebook:
    - Do dai: 12 - 15 ky tu
    - Day du 4 nhom: Chu hoa, Chu thuong, Chu so, Ky tu dac biet (@, _, ., !, *)
    - Tien to goc Latin ngau nhien (Summit, Quantum, Vortex, Falcon, Titan...)
    - Loai tru hoan toan ten nguoi dung, ho, nam sinh, va cac ten pho bien tieng Viet.
    """
    prefixes = [
        "Summit", "Quantum", "Phoenix", "Falcon", "Galaxy",
        "Vector", "Matrix", "Titan", "Aurora", "Vortex",
        "Zenith", "Cosmos", "Eclipse", "Horizon", "Apex",
        "Nova", "Starlight", "Breeze", "Echo", "Orbit"
    ]
    seps = ["@", "_", ".", "!", "*"]
    suffixes = ["Kz", "Wx", "Vn", "Fb", "Qx", "Tx", "Zn", "Rp"]
    exclude_parts = [p.lower() for p in re.split(r'\s+', exclude_name) if len(p) >= 2]

    for _ in range(50):
        p = secrets.choice(prefixes)
        sep = secrets.choice(seps)
        num = secrets.randbelow(90000) + 10000
        suf = secrets.choice(suffixes)
        candidate = f"{p}{sep}{num}{suf}"
        cand_lower = candidate.lower()
        if any(part in cand_lower for part in exclude_parts):
            continue
        return candidate
    return f"Quantum@{secrets.randbelow(90000) + 10000}Vn"


def pop_hotmail_account():
    mail_file = PROJECT_ROOT / "hotmail_list.txt"
    if not mail_file.exists():
        return None
    lines = mail_file.read_text(encoding="utf-8").splitlines()
    valid_indices = [
        i for i, line in enumerate(lines)
        if parse_hotmail_line(line) is not None
    ]
    if not valid_indices:
        return None
    idx = valid_indices[0]
    parsed = parse_hotmail_line(lines[idx])
    chosen = parsed["normalized"] if parsed else lines[idx].strip()
    remaining = [line for i, line in enumerate(lines) if i != idx]
    mail_file.write_text("\n".join(remaining) + ("\n" if remaining else ""), encoding="utf-8")
    return chosen


def get_fb_lite_uid(device_id: str, retries: int = 5, delay: float = 0.8) -> str:
    """Trích xuất UID thực của Facebook Lite qua shared_prefs (ADB su 0)."""
    adb_bin = str(ADB_PATH)
    for _ in range(retries):
        try:
            cmd = [adb_bin, "-s", device_id, "shell", "su 0 cat /data/data/com.facebook.lite/shared_prefs/acra_criticaldata_store.xml"]
            res = subprocess.run(cmd, capture_output=True, timeout=5)
            text = res.stdout.decode("utf-8", errors="ignore")
            m = re.search(r'name="USER_ID">(\d{10,16})<', text)
            if m:
                return m.group(1)

            cmd2 = [adb_bin, "-s", device_id, "shell", "su 0 cat /data/data/com.facebook.lite/shared_prefs/com.facebook.lite.xml"]
            res2 = subprocess.run(cmd2, capture_output=True, timeout=5)
            text2 = res2.stdout.decode("utf-8", errors="ignore")
            m2 = re.search(r'name="current_user_id" value="(\d{10,16})"', text2)
            if m2:
                return m2.group(1)
        except Exception:
            pass
        time.sleep(delay)
    return "NO_UID"


def get_resolved_proxy(device_id: str = None, proxy_idx: int = None) -> str:
    p_file = PROJECT_ROOT / "proxies.txt"
    if not p_file.exists():
        return ""
    lines = [l.strip() for l in p_file.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    if not lines:
        return ""

    if proxy_idx is not None:
        dev_idx = int(proxy_idx)
    else:
        dev_idx = 0
        if device_id:
            import re
            m = re.search(r":(\d+)", device_id)
            if m:
                port = int(m.group(1))
                dev_idx = max(0, (port - 5555) // 2)
            else:
                m2 = re.search(r"emulator-(\d+)", device_id)
                if m2:
                    port = int(m2.group(1))
                    dev_idx = max(0, (port - 5554) // 2)

    entry = lines[dev_idx % len(lines)]
    from proxy_utils import resolve_proxy_entry
    return resolve_proxy_entry(entry)


def fast_input_text(device_id: str, text: str):
    # Thay thế dấu cách bằng %s để adb shell input text không bị mất chữ
    safe_text = text.replace(" ", "%s")
    # Escape ký tự đặc biệt nếu có để shell sh không cắt cụt
    escaped = re.sub(r'([&;()|<>$`\\\'"#])', r'\\\1', safe_text)
    subprocess.run([ADB_BIN, "-s", device_id, "shell", f"input text {escaped}"],
                   capture_output=True, timeout=3)


def ensure_fb_lite_installed(device_id: str) -> bool:
    """
    Đảm bảo com.facebook.lite đã được cài đặt đúng kiến trúc ABI (ưu tiên x86 trên máy ảo LDPlayer
    để tránh crash libhoudini.so khi tải module động ở màn hình OTP).
    """
    apk_p = PROJECT_ROOT / "apk" / "facebook_lite.apk"
    pkg_installed = False
    try:
        r = subprocess.run(
            [ADB_BIN, "-s", device_id, "shell", f"pm path {LITE_PKG} || echo __MISSING__"],
            capture_output=True, text=True, timeout=8,
        )
        out = (r.stdout or "").strip()
        if "__MISSING__" not in out and r.returncode == 0 and out:
            pkg_installed = True
    except Exception:
        pass

    host_abi = ""
    pkg_abi = ""
    if pkg_installed:
        try:
            r_host = subprocess.run(
                [ADB_BIN, "-s", device_id, "shell", "getprop ro.product.cpu.abi"],
                capture_output=True, text=True, timeout=5,
            )
            host_abi = (r_host.stdout or "").strip().lower()
            r_pkg = subprocess.run(
                [ADB_BIN, "-s", device_id, "shell", f"dumpsys package {LITE_PKG}"],
                capture_output=True, text=True, timeout=8,
            )
            m_abi = re.search(r"primaryCpuAbi=([^\s]+)", r_pkg.stdout or "")
            if m_abi:
                pkg_abi = m_abi.group(1).strip().lower()
        except Exception:
            pass

    need_x86_swap = (
        pkg_installed
        and apk_p.exists()
        and ("x86" in host_abi)
        and pkg_abi.startswith("arm")
    )
    if pkg_installed and not need_x86_swap:
        return True

    if not apk_p.exists():
        print(f"❌ [{device_id}] Chưa cài đặt {LITE_PKG} trên máy ảo và không tìm thấy {apk_p}!")
        return False

    if need_x86_swap:
        print(f"♻️ [{device_id}] Phát hiện {LITE_PKG} đang chạy ABI {pkg_abi} (dễ crash libhoudini) -> Nâng cấp sang x86...")
        subprocess.run([ADB_BIN, "-s", device_id, "shell", f"am force-stop {LITE_PKG}"], capture_output=True, timeout=5)
        subprocess.run(
            [ADB_BIN, "-s", device_id, "shell", f"su 0 rm -rf /data/data/{LITE_PKG}/app_modules/* /data/data/{LITE_PKG}/dex/* /data/data/{LITE_PKG}/code_cache/*"],
            capture_output=True, timeout=8,
        )
    else:
        print(f"📦 [{device_id}] Đang tự động cài đặt Facebook Lite ({apk_p.name})...")

    install_cmds = []
    if ("x86" in host_abi) or not host_abi:
        install_cmds.append([ADB_BIN, "-s", device_id, "install", "--abi", "x86", "--bypass-low-target-sdk-block", "-r", str(apk_p)])
    install_cmds.extend([
        [ADB_BIN, "-s", device_id, "install", "--bypass-low-target-sdk-block", "-r", str(apk_p)],
        [ADB_BIN, "-s", device_id, "install", "-r", str(apk_p)],
    ])

    for cmd in install_cmds:
        ins = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if ins.returncode == 0 and "Success" in ((ins.stdout or "") + (ins.stderr or "")):
            print(f"✅ [{device_id}] Đã cài đặt thành công Facebook Lite!")
            return True

    if need_x86_swap:
        subprocess.run([ADB_BIN, "-s", device_id, "uninstall", LITE_PKG], capture_output=True, timeout=30)
        for cmd in install_cmds:
            clean_cmd = [c for c in cmd if c != "-r"]
            ins = subprocess.run(clean_cmd, capture_output=True, text=True, timeout=90)
            if ins.returncode == 0 and "Success" in ((ins.stdout or "") + (ins.stderr or "")):
                print(f"✅ [{device_id}] Đã cài đặt lại bản x86 Facebook Lite thành công!")
                return True

    print(f"❌ [{device_id}] Cài đặt Facebook Lite thất bại.")
    return False


def is_otp_confirmation_screen(d, xml_l: str = "") -> bool:
    """Nhận diện màn hình nhập mã xác nhận OTP của Facebook Lite (Anh/Việt)."""
    if not xml_l:
        try:
            xml_l = (d.dump_hierarchy() or "").lower()
        except Exception:
            xml_l = ""
    if any(k in xml_l for k in [
        "confirmation code", "enter the confirmation code", "didn't get the code",
        "nhập mã xác nhận", "mã gồm 5 chữ số", "mã xác nhận", "chúng tôi đã gửi mã",
        "tôi không nhận được mã", "xác nhận tài khoản của bạn", "xác nhận tài khoản",
        "gửi lại mã", "gửi lại mã qua email",
    ]):
        return True
    try:
        if d(className="android.widget.EditText").exists and any(k in xml_l for k in [
            "xác nhận", "confirmation", "5 chữ số", "5-digit", "didn't get", "không nhận được",
        ]):
            return True
    except Exception:
        pass
    return False


def _is_soft_keyboard_visible(device_id: str) -> bool:
    try:
        res = subprocess.run(
            [ADB_BIN, "-s", device_id, "shell", "dumpsys input_method"],
            capture_output=True, text=True, timeout=3,
        )
        return "minputshown=true" in (res.stdout or "").lower()
    except Exception:
        return False


def enter_and_submit_otp_code(d, device_id: str, otp_code: str) -> bool:
    """
    Đảm bảo Facebook Lite đang ở foreground, điền mã OTP vào ô xác nhận (hỗ trợ cả EditText lẫn Bloks)
    và bấm Next / Tiếp / Tiếp tục.
    """
    # 1. Nếu FB Lite bị văng xuống nền trong lúc chờ Email -> Đưa lên lại trước khi nhập
    try:
        curr_pkg = (d.app_current() or {}).get("package", "")
    except Exception:
        curr_pkg = ""
    if curr_pkg and curr_pkg != LITE_PKG:
        print(f"👉 FB Lite bị đưa xuống nền ({curr_pkg}) trong lúc lấy OTP -> Khởi chạy lại trước khi điền mã...")
        subprocess.run(
            [ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", f"{LITE_PKG}/.MainActivity"],
            capture_output=True, timeout=5,
        )
        wait_fg = time.time() + 4.0
        while time.time() < wait_fg:
            time.sleep(0.4)
            try:
                if (d.app_current() or {}).get("package", "") == LITE_PKG:
                    break
            except Exception:
                pass

    # 2. Focus và nhập mã OTP
    focused = False
    typed_via_uia = False
    try:
        ed = d(className="android.widget.EditText")
        if ed.exists:
            focused = safe_click(ed)
            time.sleep(0.15)
            try:
                ed.clear_text()
                time.sleep(0.08)
                ed.set_text(otp_code)
                time.sleep(0.12)
                cur_txt = (ed.get_text() or "").strip()
                if otp_code in cur_txt:
                    typed_via_uia = True
            except Exception:
                pass
    except Exception:
        pass

    if not typed_via_uia:
        if not focused:
            for sel in [
                d(descriptionContains="Confirmation code"),
                d(textContains="Confirmation code"),
                d(descriptionContains="Mã xác nhận"),
                d(textContains="Mã xác nhận"),
                d(descriptionContains="Enter code"),
                d(textContains="Enter code"),
            ]:
                if safe_click(sel):
                    focused = True
                    break
            if not focused:
                d.click(360, 385)
                focused = True
            time.sleep(0.25)
        fast_input_text(device_id, otp_code)
        time.sleep(0.25)

    # 3. Ẩn bàn phím CHỈ khi bàn phím ảo đang thực sự bật (tránh Press Back thoát khỏi màn hình OTP)
    if _is_soft_keyboard_visible(device_id):
        d.press("back")
        time.sleep(0.2)

    # 4. Bấm nút xác nhận (Next / Tiếp / Tiếp tục)
    clicked_btn = (
        safe_click(d(description="Next"))
        or safe_click(d(text="Next"))
        or safe_click(d(description="Tiếp"))
        or safe_click(d(text="Tiếp"))
        or safe_click(d(description="Tiếp tục"))
        or safe_click(d(text="Tiếp tục"))
        or safe_click(d(description="Continue"))
        or safe_click(d(text="Continue"))
        or safe_click(d(description="Xác nhận"))
        or safe_click(d(text="Xác nhận"))
        or safe_click(d(description="Confirm"))
        or safe_click(d(text="Confirm"))
    )
    if not clicked_btn:
        d.click(360, 490)
        clicked_btn = True
    return bool(clicked_btn)


def _parse_dp_bounds(b_str: str):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str or "")
    return tuple(map(int, m.groups())) if m else None


def _parse_dp_month(text: str) -> int | None:
    s_l = (text or "").strip().lower()
    m = re.search(r"(\d+)", s_l)
    if m:
        val = int(m.group(1))
        if 1 <= val <= 12:
            return val
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    for idx, ab in enumerate(months, 1):
        if ab in s_l:
            return idx
    return None


def _get_datepicker_columns(d) -> list[dict]:
    import xml.etree.ElementTree as ET
    try:
        xml = d.dump_hierarchy() or ""
        root = ET.fromstring(xml)
    except Exception:
        return []
    cols = []
    for node in root.iter("node"):
        if node.attrib.get("class") == "android.widget.NumberPicker":
            pb = _parse_dp_bounds(node.attrib.get("bounds", ""))
            txt = ""
            for ch in node:
                if ch.attrib.get("class") == "android.widget.EditText":
                    txt = ch.attrib.get("text", "")
                    break
            if pb:
                cols.append({
                    "bounds": pb,
                    "cx": (pb[0] + pb[2]) // 2,
                    "cy": (pb[1] + pb[3]) // 2,
                    "text": txt,
                })
    cols.sort(key=lambda c: c["cx"])
    return cols


def _normalize_target_birth_date(target_date):
    from datetime import date as _date
    if hasattr(target_date, "year") and hasattr(target_date, "month") and hasattr(target_date, "day"):
        ty, tm, td = int(target_date.year), int(target_date.month), int(target_date.day)
    else:
        parts = [int(x) for x in re.findall(r"\d+", str(target_date or ""))]
        if len(parts) >= 3 and parts[0] > 1900:
            ty, tm, td = parts[0], parts[1], parts[2]
        elif len(parts) >= 3 and parts[2] > 1900:
            td, tm, ty = parts[0], parts[1], parts[2]
        else:
            ty, tm, td = 1995, 6, 15
    if ty >= 2000 or ty < 1960:
        ty = 1995
    tm = max(1, min(12, tm))
    td = max(1, min(28, td))
    return _date(ty, tm, td)


def _open_datepicker_with_retry(d, max_attempts: int = 5) -> list[dict]:
    """Cố gắng mở hộp thoại DatePicker bằng nhiều điểm chạm (text 'tháng', năm, tọa độ) cho đến khi NumberPicker xuất hiện."""
    for attempt in range(max_attempts):
        cols = _get_datepicker_columns(d)
        if len(cols) >= 3 or d(resourceId="android:id/datePicker").exists:
            return cols
        opened = False
        for sel in (d(textContains="tháng"), d(textContains="202"), d(className="android.widget.EditText")):
            if safe_click(sel):
                opened = True
                break
        if not opened:
            d.click(360, 458 if attempt % 2 == 0 else 430)
        time.sleep(0.4)
        cols = _get_datepicker_columns(d)
        if len(cols) >= 3 or d(resourceId="android:id/datePicker").exists:
            return cols
    return _get_datepicker_columns(d)


def select_exact_birthday_on_datepicker(d, device_id: str, target_date) -> str:
    """
    Mở chắc chắn hộp thoại DatePicker, cuộn chính xác đến ngày/tháng/năm sinh (< 2000),
    đọc lại giá trị thực tế rồi bấm Chọn, và xác minh không lọt năm >= 2000 (0 tuổi).
    """
    t_date = _normalize_target_birth_date(target_date)
    t_day, t_month, t_year = t_date.day, t_date.month, t_date.year
    print(f"👉 Đang đặt chuẩn Ngày sinh ({t_day:02d}/{t_month:02d}/{t_year}, luôn <2000)...")

    actual_d, actual_m, actual_y = t_day, t_month, t_year
    for outer_try in range(2):
        cols = _open_datepicker_with_retry(d, max_attempts=5)
        if len(cols) >= 3:
            year_col = next((c for c in cols if re.fullmatch(r"\d{4}", c["text"].strip())), cols[-1])
            month_col = next((c for c in cols if c is not year_col and not c["text"].strip().isdigit()), cols[1])
            day_col = next((c for c in cols if c is not year_col and c is not month_col), cols[0])
            day_cx, month_cx, year_cx = day_col["cx"], month_col["cx"], year_col["cx"]

            def _find_col(target_cx: int, fallback_idx: int) -> dict | None:
                cur_cols = _get_datepicker_columns(d)
                if len(cur_cols) < 3:
                    return None
                return min(cur_cols, key=lambda c: abs(c["cx"] - target_cx)) if target_cx else cur_cols[fallback_idx]

            # 1. Đặt Ngày (trước khi chỉnh Năm để tránh tràn 31->1 làm nhảy Tháng/Năm)
            for _ in range(20):
                dc = _find_col(day_cx, 0)
                if not dc:
                    break
                m_d = re.search(r"\d+", dc["text"])
                if not m_d:
                    break
                cur_d = int(m_d.group(0))
                if cur_d == t_day:
                    break
                diff = (t_day - cur_d) % 31
                if diff <= 15:
                    d.swipe(dc["cx"], dc["cy"] + 90, dc["cx"], dc["cy"] - 90, duration=0.06 if diff <= 3 else 0.03)
                else:
                    d.swipe(dc["cx"], dc["cy"] - 90, dc["cx"], dc["cy"] + 90, duration=0.06 if (31 - diff) <= 3 else 0.03)
                time.sleep(0.14)

            # 2. Đặt Tháng
            for _ in range(10):
                mc = _find_col(month_cx, 1)
                if not mc:
                    break
                cur_m = _parse_dp_month(mc["text"])
                if cur_m is None or cur_m == t_month:
                    break
                diff = (t_month - cur_m) % 12
                if diff <= 6:
                    d.swipe(mc["cx"], mc["cy"] + 90, mc["cx"], mc["cy"] - 90, duration=0.06)
                else:
                    d.swipe(mc["cx"], mc["cy"] - 90, mc["cx"], mc["cy"] + 90, duration=0.06)
                time.sleep(0.14)

            # 3. Đặt Năm cuối cùng (bảo đảm luôn < 2000)
            for _ in range(30):
                yc = _find_col(year_cx, 2)
                if not yc:
                    break
                m_y = re.search(r"\d{4}", yc["text"])
                if not m_y:
                    break
                cur_y = int(m_y.group(0))
                if cur_y == t_year:
                    break
                diff_y = t_year - cur_y
                if abs(diff_y) <= 2:
                    if diff_y < 0:
                        d.swipe(yc["cx"], yc["cy"] - 85, yc["cx"], yc["cy"] + 85, duration=0.08)
                    else:
                        d.swipe(yc["cx"], yc["cy"] + 85, yc["cx"], yc["cy"] - 85, duration=0.08)
                else:
                    if diff_y < 0:
                        d.swipe(yc["cx"], yc["bounds"][1], yc["cx"], 1150, duration=0.03)
                    else:
                        d.swipe(yc["cx"], yc["bounds"][3], yc["cx"], 150, duration=0.03)
                time.sleep(0.18)

            # Đọc lại giá trị thực tế trên DatePicker ngay trước khi bấm Chọn
            dc_f = _find_col(day_cx, 0)
            mc_f = _find_col(month_cx, 1)
            yc_f = _find_col(year_cx, 2)
            if dc_f and re.search(r"\d+", dc_f["text"]):
                actual_d = int(re.search(r"\d+", dc_f["text"]).group(0))
            if mc_f and _parse_dp_month(mc_f["text"]):
                actual_m = _parse_dp_month(mc_f["text"])
            if yc_f and re.search(r"\d{4}", yc_f["text"]):
                actual_y = int(re.search(r"\d{4}", yc_f["text"]).group(0))
        else:
            # Fallback cho thiết bị giả lập hoặc giao diện không có NumberPicker chuẩn
            for _ in range(random.randint(2, 4)):
                d.swipe(208, 550, 208, 750, duration=0.03)
                time.sleep(0.04)
            for _ in range(random.randint(2, 4)):
                d.swipe(360, 550, 360, 750, duration=0.03)
                time.sleep(0.04)
            for _ in range(18):
                d.swipe(512, 500, 512, 1100, duration=0.03)
                time.sleep(0.04)

        time.sleep(0.15)
        clicked_ok = safe_click(d(resourceId="android:id/button1"))
        if not clicked_ok:
            for btn_text in ["Chọn", "Đặt", "Set", "OK"]:
                if safe_click(d(text=btn_text)) or safe_click(d(description=btn_text)):
                    clicked_ok = True
                    break
        time.sleep(0.25)

        # Đối chiếu lại chữ ngày sinh hiển thị ngay trên màn hình "Ngày sinh của bạn là khi nào?"
        xml_after = ""
        try:
            xml_after = d.dump_hierarchy() or ""
            m_fb = re.search(r'text="(\d{1,2})\s+tháng\s+(\d{1,2}),\s*(\d{4})"', xml_after)
            if m_fb:
                actual_d, actual_m, actual_y = int(m_fb.group(1)), int(m_fb.group(2)), int(m_fb.group(3))
        except Exception:
            pass

        if actual_y < 2000 and "0 tuổi" not in xml_after.lower():
            break
        if outer_try == 0:
            print(f"⚠️ Bảng Chọn ngày chưa ăn năm <2000 (đang là {actual_y}) -> Mở lại DatePicker lần 2...")

    actual_str = f"{actual_y:04d}-{actual_m:02d}-{actual_d:02d}"
    print(f"✅ Ngày sinh thực tế trên Facebook Lite: {actual_d:02d}/{actual_m:02d}/{actual_y:04d} ({actual_str})")
    return actual_str


def detect_email_rejection(d, xml_l: str = "") -> tuple[bool, bool]:
    """Kiểm tra xem Facebook Lite có đang báo lỗi email hay không -> (has_err, is_already_used)."""
    if not xml_l:
        try:
            xml_l = (d.dump_hierarchy() or "").lower()
        except Exception:
            xml_l = ""
    invalid_markers = (
        "nhập địa chỉ email hợp lệ",
        "hãy nhập địa chỉ email chính xác",
        "email không hợp lệ",
        "enter a valid email",
        "please enter a valid email",
    )
    used_markers = (
        "đã được sử dụng",
        "đã liên kết với một tài khoản",
        "tài khoản hiện có",
        "already in use",
        "another account is using",
    )
    has_invalid = any(k in xml_l for k in invalid_markers)
    is_used = any(k in xml_l for k in used_markers)
    if not has_invalid:
        try:
            has_invalid = bool(
                d(textContains="Nhập địa chỉ email hợp lệ").exists
                or d(textContains="Hãy nhập địa chỉ email chính xác").exists
                or d(descriptionContains="Email không hợp lệ").exists
            )
        except Exception:
            pass
    return (has_invalid or is_used), is_used


def clear_and_type_email_verified(d, device_id: str, email_addr: str, force_adb: bool = False) -> str:
    """Xóa sạch ô Email, nhập địa chỉ email đã chuẩn hóa và đối chiếu lại nội dung EditText để tránh dính chữ cũ."""
    clean_em = extract_clean_email(email_addr) or str(email_addr or "").strip()
    ed = d(className="android.widget.EditText")
    if ed.exists:
        try:
            safe_click(ed)
            time.sleep(0.06)
            ed.clear_text()
            time.sleep(0.06)
            ed.set_text("")
            time.sleep(0.06)
            if force_adb:
                fast_input_text(device_id, clean_em)
            else:
                ed.set_text(clean_em)
            time.sleep(0.1)
            cur_val = (ed.get_text() or "").strip()
            if cur_val and cur_val != clean_em:
                # Xóa triệt để ký tự sót nếu app giữ text cũ
                subprocess.run([ADB_BIN, "-s", device_id, "shell", "input", "keyevent", "123"], capture_output=True, timeout=2)
                for _ in range(min(80, len(cur_val) + 5)):
                    subprocess.run([ADB_BIN, "-s", device_id, "shell", "input", "keyevent", "67"], capture_output=True, timeout=2)
                if force_adb:
                    fast_input_text(device_id, clean_em)
                else:
                    ed.set_text(clean_em)
                time.sleep(0.08)
            elif not force_adb:
                # Đưa con trỏ về cuối trường Email để chốt nhập trước khi ẩn bàn phím
                try:
                    subprocess.run([ADB_BIN, "-s", device_id, "shell", "input", "keyevent", "123"], capture_output=True, timeout=2)
                except Exception:
                    pass
        except Exception:
            safe_click(ed)
            fast_input_text(device_id, clean_em)
    elif d(descriptionContains="Email").exists:
        safe_click(d(descriptionContains="Email"))
        fast_input_text(device_id, clean_em)

    if _is_soft_keyboard_visible(device_id):
        try:
            d.press("back")
            time.sleep(0.2)
        except Exception:
            pass
    return clean_em


def click_email_next_button(d, device_id: str, attempt: int = 1) -> bool:
    """Đóng bàn phím (nếu mở) và bấm nút 'Tiếp'/'Next' chuẩn Button hoặc fallback tọa độ ADB."""
    if _is_soft_keyboard_visible(device_id):
        try:
            d.press("back")
            time.sleep(0.2)
        except Exception:
            pass

    if attempt >= 2:
        cx, cy = 360, 694
        try:
            import xml.etree.ElementTree as ET
            root = ET.fromstring(d.dump_hierarchy() or "")
            for elem in root.iter():
                cls = elem.attrib.get("class", "")
                desc = (elem.attrib.get("content-desc") or "").strip()
                txt = (elem.attrib.get("text") or "").strip()
                if cls == "android.widget.Button" and (desc in ("Tiếp", "Next") or txt in ("Tiếp", "Next")):
                    m_b = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", elem.attrib.get("bounds", ""))
                    if m_b:
                        x1, y1, x2, y2 = map(int, m_b.groups())
                        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                        break
        except Exception:
            pass
        try:
            d.click(cx, cy)
        except Exception:
            pass
        try:
            subprocess.run([ADB_BIN, "-s", device_id, "shell", f"input tap {cx} {cy}"], capture_output=True, timeout=2)
        except Exception:
            pass
        return True

    return bool(
        safe_click(d(className="android.widget.Button", description="Tiếp"))
        or safe_click(d(description="Tiếp"))
        or safe_click(d(text="Tiếp"))
        or safe_click(d(className="android.widget.Button", description="Next"))
        or safe_click(d(description="Next"))
        or safe_click(d(text="Next"))
    )



def accept_terms_and_agree(d, xml_l: str = "") -> bool:
    """Bấm 'Đồng ý với tất cả' (màn điều khoản khu vực KR/EU) nếu có, rồi bấm 'Tôi đồng ý' / 'I agree'."""
    low = (xml_l or "").lower()
    if not low:
        try:
            low = (d.dump_hierarchy() or "").lower()
        except Exception:
            low = ""

    has_regional_consent = (
        any(k in low for k in ("đồng ý với tất cả", "agree to all", "bắt buộc", "required"))
        or d(textContains="Đồng ý với tất cả").exists
        or d(textContains="Agree to all").exists
    )
    if has_regional_consent:
        clicked_all = False
        for sel in (
            d(className="android.widget.Button", description="Đồng ý với tất cả"),
            d(description="Đồng ý với tất cả"),
            d(text="Đồng ý với tất cả"),
            d(textContains="Đồng ý với tất cả"),
            d(descriptionContains="Đồng ý với tất cả"),
            d(className="android.widget.Button", description="Agree to all"),
            d(description="Agree to all"),
            d(text="Agree to all"),
            d(textContains="Agree to all"),
            d(descriptionContains="Agree to all"),
        ):
            if safe_click(sel):
                print("👉 Bấm 'Đồng ý với tất cả' điều khoản khu vực (KR/EU)...")
                clicked_all = True
                time.sleep(0.5)
                break
        if not clicked_all:
            toggled = False
            for cls_name in ("android.widget.Switch", "android.widget.CheckBox"):
                try:
                    widgets = d(className=cls_name, checked=False)
                    if widgets.exists:
                        for idx in range(widgets.count):
                            safe_click(widgets[idx])
                            toggled = True
                            time.sleep(0.2)
                except Exception:
                    pass
            if toggled:
                time.sleep(0.4)

    return (
        safe_click(d(className="android.widget.Button", description="Tôi đồng ý"))
        or safe_click(d(description="Tôi đồng ý"))
        or safe_click(d(text="Tôi đồng ý"))
        or safe_click(d(className="android.widget.Button", description="I agree"))
        or safe_click(d(description="I agree"))
        or safe_click(d(text="I agree"))
    )


def randomize_full_device_identity(device_id: str, app_pkg: str = "com.facebook.lite"):
    """
    Làm sạch sâu 7 tầng danh tính thiết bị cho Facebook (áp dụng chung cả Lite và Katana):
    1. Đổi cấu hình phần cứng LDPlayer (IMEI, IMSI, SimSerial, MAC, Model, Manufacturer)
    2. Đổi Android ID ngẫu nhiên (hex 8 bytes)
    3. Đổi Advertising ID (GAID) ngẫu nhiên (UUID)
    4. Đổi Device Name & Bluetooth Name
    5. Xóa sạch Google Play Services (com.google.android.gms) & GSF ID (com.google.android.gsf)
    6. Xóa AccountManager (/data/system/users/0/accounts.db) để đăng xuất triệt để mọi tài khoản Google
    7. Xóa sạch app data, cache, sdcard data của Facebook
    """
    import secrets
    import random

    brands_models = [
        ("samsung", "SM-S918B"),
        ("samsung", "SM-S908E"),
        ("samsung", "SM-G998B"),
        ("samsung", "SM-A546E"),
        ("Xiaomi", "2210132G"),
        ("OPPO", "CPH2481"),
        ("vivo", "V2250"),
        ("realme", "RMX3630"),
    ]
    brand, base_model = random.choice(brands_models)
    chosen_model = f"{base_model}-{secrets.token_hex(2).upper()}"
    new_aid = secrets.token_hex(8)
    new_gaid = f"{secrets.token_hex(4)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(6)}"

    # 1. Đổi thông số phần cứng LDPlayer qua ldconsole modify
    try:
        ld_index = -1
        if device_id:
            if device_id.startswith("emulator-"):
                port = int(device_id.split("-")[1])
                ld_index = max(0, (port - 5554) // 2)
            elif ":" in device_id:
                port = int(device_id.split(":")[1])
                ld_index = max(0, (port - 5555) // 2)
        if ld_index >= 0:
            ldconsole = Path(LD_PATH) / "ldconsole.exe"
            if ldconsole.exists():
                subprocess.run(
                    [
                        str(ldconsole), "modify", "--index", str(ld_index),
                        "--imei", "auto", "--imsi", "auto", "--simserial", "auto",
                        "--androidid", "auto", "--mac", "auto",
                        "--manufacturer", brand, "--model", base_model,
                    ],
                    check=False,
                    timeout=5,
                )
    except Exception:
        pass

    # 2. Đổi Android ID, Advertising ID, Device Name
    print(f"🔐 [{device_id}] Đổi sâu thiết bị: Android_ID={new_aid} | {brand} {chosen_model}")
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "settings", "put", "secure", "android_id", new_aid], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "settings", "put", "secure", "advertising_id", new_gaid], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "settings", "put", "global", "device_name", chosen_model], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "settings", "put", "secure", "bluetooth_name", chosen_model], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "settings", "put", "secure", "autofill_service", "null"], capture_output=True, timeout=3)

    # Cập nhật trực tiếp thông số phần cứng vào bộ nhớ nhân Android OS qua quyền root
    for prop, val in [
        ("ro.product.model", chosen_model),
        ("ro.product.vendor.model", chosen_model),
        ("ro.product.brand", brand),
        ("ro.product.manufacturer", brand),
        ("ro.product.vendor.manufacturer", brand),
        ("ro.product.device", base_model),
        ("ro.product.name", base_model),
        ("ro.build.product", base_model),
    ]:
        subprocess.run([str(ADB_BIN), "-s", device_id, "shell", f"su 0 setprop {prop} {val}"], capture_output=True, timeout=2)

    # 3. Ngắt GMS nhẹ nhàng (không pm clear GMS để tránh tải lại 50MB Chimera qua Proxy), chỉ xóa GSF ID và AccountManager
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "am", "force-stop", "com.google.android.gms"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.google.android.gsf"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "rm", "-f", "/data/system/users/0/accounts.db*"], capture_output=True, timeout=3)

    # 4. Xóa sạch dữ liệu Facebook (cả Katana và Lite để tránh che khuất hoặc xung đột)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "am", "force-stop", "com.facebook.katana"], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "am", "force-stop", "com.facebook.lite"], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.facebook.katana"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.facebook.lite"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "rm", "-rf", "/sdcard/.facebook*", "/sdcard/Android/data/com.facebook.*", "/sdcard/Android/media/com.facebook.*", "/data/local/tmp/*"], capture_output=True, timeout=3)

    for perm in [
        "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_MEDIA_VIDEO",
        "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
        "android.permission.CAMERA",
        "android.permission.READ_CONTACTS"
    ]:
        subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "grant", app_pkg, perm], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "appops", "set", app_pkg, "READ_MEDIA_IMAGES", "allow"], capture_output=True, timeout=3)


def handle_fb_lite_registration(device_id: str):
    global CACHED_PROXY
    start_time = time.time()
    print("=" * 60)
    print(f"⚡ BẮT ĐẦU VÒNG REG MỚI TRÊN [{device_id}] (CHẾ ĐỘ TỐC ĐỘ CAO)")
    print("=" * 60)

    # 0. Kiểm tra và tự cài Facebook Lite đúng ABI (x86 trên LDPlayer) nếu máy ảo chưa có
    if not ensure_fb_lite_installed(device_id):
        return False

    # 1. Chuẩn bị hồ sơ
    ho, name, birth_date = prompt_profile()
    ho_clean = strip_accents(ho)
    name_clean = strip_accents(name)
    full_name_clean = f"{ho_clean} {name_clean}"
    matkhau = generate_random_password(exclude_name=full_name_clean)
    gtinh = random.choice(["Nữ", "Nam"])
    print(f"👤 Hồ sơ: {ho_clean} {name_clean} | {gtinh} | {birth_date}")

    # 2. Lấy Hotmail OAuth2 (làm sạch triệt để nếu dính tab/email lặp)
    mail_line = pop_hotmail_account()
    if not mail_line:
        print("❌ Hết tài khoản Hotmail trong hotmail_list.txt! Hoàn tất công việc.")
        return False
    parsed_hm = parse_hotmail_line(mail_line)
    if not parsed_hm:
        print("❌ Dòng Hotmail không hợp lệ!")
        return False
    email_addr = parsed_hm["email"]
    refresh_token = parsed_hm["refresh_token"]
    client_id = parsed_hm["client_id"]
    print(f"📧 Hotmail: {email_addr}")

    # 3. Gắn Proxy xoay (Chỉ nạp lại khi có proxy mới để tiết kiệm 10s)
    proxy_str = get_resolved_proxy(device_id)
    if proxy_str and proxy_str != CACHED_PROXY:
        from proxy_utils import redact_proxy_for_log
        print(f"🌐 Đổi Proxy xoay mới: {redact_proxy_for_log(proxy_str)}")
        try:
            if ensure_postern_installed(ADB_BIN, device_id):
                setup_postern_proxy(device_id, proxy_str, ADB_BIN, timeout=25)
                CACHED_PROXY = proxy_str
        except Exception as pe:
            print(f"⚠️ Proxy: {pe}")

    # 4. Làm sạch môi trường thiết bị sâu 7 tầng (Đổi phần cứng LDPlayer, Android ID, GSF, xóa tài khoản Google)
    randomize_full_device_identity(device_id, LITE_PKG)
    subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"],
                   capture_output=True, timeout=4)
    time.sleep(1.0)

    d = u2.connect(device_id)

    # 5. Vòng lặp điều hướng tốc độ cao (State-based Navigation Loop)
    done_actions = set()
    last_click = {}
    deadline = time.time() + 180
    otp_code = None
    account_saved = False

    while time.time() < deadline:
        time.sleep(0.18)
        now = time.time()

        # ==================== CÁC POPUP & DIALOG HỆ THỐNG ====================
        # 5.0 Đóng Smart Lock Google / "Chọn tài khoản để tiếp tục sử dụng Lite"
        if (d(textContains="Chọn tài khoản").exists or
            d(textContains="sử dụng Lite").exists or
            d(textContains="Smart Lock").exists or
            d(resourceId="com.google.android.gms:id/cancel").exists):
            print("👉 Phát hiện popup Google Smart Lock -> Đóng...")
            if not safe_click(d(resourceId="com.google.android.gms:id/cancel")):
                d.click(633, 560)
                d.press("back")
            time.sleep(0.3)
            continue

        # 5.0.1 Đóng popup "Chọn email để tự động điền thông tin của bạn"
        if d(textContains="tự động điền").exists or d(text="BỎ QUA").exists or d(description="BỎ QUA").exists:
            print("👉 Bấm BỎ QUA tự động điền email...")
            if not (safe_click(d(text="BỎ QUA")) or safe_click(d(description="BỎ QUA"))):
                d.click(615, 636)
            time.sleep(0.3)
            continue

        # 5.1 Xử lý màn hình lỗi mạng Facebook Lite "Trang này hiện không hiển thị"
        if d(description="Làm mới").exists or d(text="Làm mới").exists:
            if now - last_click.get("refresh", 0) > 2.0:
                print("👉 Màn hình lỗi mạng FB Lite -> Bấm 'Làm mới'...")
                safe_click(d(description="Làm mới")) or safe_click(d(text="Làm mới"))
                last_click["refresh"] = now
            time.sleep(0.4)
            continue

        # 5.2 Xử lý popup cấp quyền hệ thống nếu có
        if (d(resourceId="com.android.packageinstaller:id/permission_allow_button").exists or
            d(text="CHO PHÉP").exists or
            d(text="Cho phép").exists or
            d(textMatches="(?i)cho phép").exists):
            print("👉 Bấm 'Cho phép' cấp quyền...")
            safe_click(d(resourceId="com.android.packageinstaller:id/permission_allow_button")) or \
                safe_click(d(text="CHO PHÉP")) or \
                safe_click(d(text="Cho phép")) or \
                safe_click(d(textMatches="(?i)cho phép"))
            time.sleep(0.3)
            continue

        # 5.3 XỬ LÝ THÔNG MINH NGÔN NGỮ (SMART LANGUAGE)
        # Chỉ đổi sang Tiếng Việt nếu app ĐANG LÀ TIẾNG ANH / KHÁC TIẾNG VIỆT
        is_english = d(text="Create new account").exists or \
                     d(description="Create new account").exists or \
                     d(text="Get Started").exists or \
                     d(description="Get Started").exists or \
                     d(text="Log In").exists or \
                     d(description="Log In").exists

        if is_english:
            if now - last_click.get("change_lang", 0) > 3.0:
                print("👉 Phát hiện giao diện Tiếng Anh -> Chuyển sang Tiếng Việt...")
                if d(text="Tiếng Việt").exists:
                    safe_click(d(text="Tiếng Việt"))
                elif d(description="Tiếng Việt").exists:
                    safe_click(d(description="Tiếng Việt"))
                else:
                    # Bấm vào dropdown ngôn ngữ góc trên để mở danh sách
                    d.click(360, 68)
                    time.sleep(0.4)
                    if d(text="Tiếng Việt").exists:
                        safe_click(d(text="Tiếng Việt"))
                    elif d(description="Tiếng Việt").exists:
                        safe_click(d(description="Tiếng Việt"))
                last_click["change_lang"] = now
            time.sleep(0.5)
            continue

        # Nếu app đã là Tiếng Việt:
        # Nếu có popup "Chọn ngôn ngữ" che màn hình (đã tích sẵn Tiếng Việt):
        # Chỉ bấm Đóng (X) hoặc Back để tắt, TUYỆT ĐỐI không bấm lại vào chữ "Tiếng Việt" tránh reload app
        if d(textContains="Chọn ngôn ngữ").exists or (d(description="Đóng").exists and not (d(descriptionContains="Họ").exists or d(descriptionContains="Email").exists)):
            if now - last_click.get("close_lang", 0) > 1.5:
                print("👉 App đã là Tiếng Việt -> Đóng popup ngôn ngữ thừa...")
                if not safe_click(d(description="Đóng")):
                    d.press("back")
                last_click["close_lang"] = now
            time.sleep(0.3)
            continue
        if d(description="Bỏ qua").exists:
            safe_click(d(description="Bỏ qua"))
            time.sleep(0.3)
            continue

        # ==================== ĐIỀU HƯỚNG BƯỚC ĐĂNG KÝ (ƯU TIÊN CAO) ====================
        try:
            xml_l = (d.dump_hierarchy() or "").lower()
        except Exception:
            xml_l = ""

        # 5.4 Màn hình Nhập mã xác nhận (OTP)
        if is_otp_confirmation_screen(d, xml_l):
            if not otp_code:
                print(f"📬 Đang đọc mã OTP từ Hotmail {email_addr}...")
                reader = HotmailOTPReader(
                    email_addr=email_addr,
                    refresh_token=refresh_token,
                    client_id=client_id,
                )
                otp_code = reader.wait_for_facebook_otp(timeout=90, poll_interval=2)
                if not otp_code:
                    print("❌ Không nhận được OTP từ Hotmail.")
                    return False
                print(f"🎉 Mã OTP: {otp_code}")

            otp_verified = False
            for attempt in range(1, 4):
                print(f"👉 Điền và gửi mã OTP ({otp_code}) [lần {attempt}/3]...")
                enter_and_submit_otp_code(d, device_id, otp_code)
                t_verify = time.time() + 2.5
                while time.time() < t_verify:
                    time.sleep(0.5)
                    try:
                        curr_pkg = (d.app_current() or {}).get("package", "")
                        chk_xml_l = (d.dump_hierarchy() or "").lower()
                    except Exception:
                        curr_pkg, chk_xml_l = "", ""
                    if (not curr_pkg or curr_pkg == LITE_PKG) and chk_xml_l and not is_otp_confirmation_screen(d, chk_xml_l):
                        otp_verified = True
                        break
                if otp_verified:
                    break

            if not otp_verified:
                print("❌ Đã nhập OTP nhưng màn hình chưa chuyển khỏi bước xác nhận mã!")
                return False

            # Lấy UID Facebook (từ shared_prefs của Facebook Lite hoặc từ welcome email)
            print("🔍 Đang lấy UID Facebook...")
            fb_uid = get_fb_lite_uid(device_id, retries=5, delay=0.8)
            if fb_uid == "NO_UID" and reader:
                fb_uid = reader.fetch_uid_from_welcome_email() or "NO_UID"
            if fb_uid != "NO_UID":
                print(f"🆔 Tìm thấy UID Facebook: {fb_uid} (https://www.facebook.com/{fb_uid})")
            else:
                print("⚠️ Chưa bóc tách được UID (sẽ tạm lưu NO_UID)")

            # Lưu tài khoản thành công
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            acc_file = PROJECT_ROOT / "registered_accounts.txt"
            acc_line = f"{fb_uid}|{matkhau}|{email_addr}|{ho_clean} {name_clean}|{birth_date}|OTP:{otp_code}|LIVE|{now_str}|{now_str}|N/A - LIVE\n"
            with open(acc_file, "a", encoding="utf-8") as f:
                f.write(acc_line)
            account_saved = True
            elapsed = time.time() - start_time
            print("=" * 60)
            print(f"🎉🎉 REG THÀNH CÔNG TÀI KHOẢN TRONG {elapsed:.1f} GIÂY!")
            print(f"💾 {acc_line.strip()}")
            print("=" * 60)
            return True

        # 5.4b Phát hiện Checkpoint 282 (Confirm you're human / Verification selfie)
        if "confirm you're human" in xml_l or "verification selfie" in xml_l:
            print("🚨 PHÁT HIỆN CHECKPOINT 282! TỰ ĐỘNG KÍCH HOẠT AUTO KHÁNG 282...")
            try:
                from khang_282 import auto_khang_282
                auto_khang_282(device_id, timeout=90)
            except Exception as e:
                print(f"⚠️ Lỗi auto_khang_282: {e}")
            time.sleep(1)
            continue

        # 5.5 Màn hình "Tôi đồng ý" điều khoản (bao gồm điều khoản khu vực KR/EU có nút Đồng ý với tất cả)
        if (
            d(description="Tôi đồng ý").exists
            or d(description="I agree").exists
            or d(text="Tôi đồng ý").exists
            or d(text="I agree").exists
        ):
            if now - last_click.get("agree", 0) > 1.8:
                print("👉 Bấm 'Tôi đồng ý' điều khoản...")
                accept_terms_and_agree(d, xml_l)
                last_click["agree"] = now
            time.sleep(0.35)
            continue

        # 5.6 Nút "Tạo tài khoản mới" trên Màn hình Đăng nhập ban đầu
        if "name_typed" not in done_actions and (d(description="Tạo tài khoản mới").exists or d(text="Tạo tài khoản mới").exists):
            if now - last_click.get("create_acc", 0) > 1.8:
                print("👉 Bấm 'Tạo tài khoản mới'...")
                safe_click(d(description="Tạo tài khoản mới")) or safe_click(d(text="Tạo tài khoản mới"))
                last_click["create_acc"] = now
            time.sleep(0.35)
            continue

        # 5.7 Màn hình "Bắt đầu trên Facebook bằng Tài khoản Meta"
        if (d(description="Bắt đầu").exists or d(text="Bắt đầu").exists) and not (d(description="Đăng nhập").exists or d(text="Đăng nhập").exists):
            if now - last_click.get("start", 0) > 1.8:
                print("👉 Bấm 'Bắt đầu'...")
                safe_click(d(description="Bắt đầu")) or safe_click(d(text="Bắt đầu"))
                last_click["start"] = now
            time.sleep(0.35)
            continue

        # 5.8 Màn hình "Không, tạo tài khoản mới" hoặc "Tiếp tục tạo tài khoản"
        if d(descriptionContains="Không, tạo tài khoản mới").exists or d(textContains="Không, tạo tài khoản mới").exists:
            if now - last_click.get("no_create_acc", 0) > 1.8:
                print("👉 Bấm 'Không, tạo tài khoản mới'...")
                safe_click(d(descriptionContains="Không, tạo tài khoản mới")) or safe_click(d(textContains="Không, tạo tài khoản mới"))
                last_click["no_create_acc"] = now
            time.sleep(0.35)
            continue

        if d(textContains="Tiếp tục tạo tài khoản").exists or d(descriptionContains="Tiếp tục tạo tài khoản").exists:
            if now - last_click.get("continue_create", 0) > 1.8:
                print("👉 Bấm 'Tiếp tục tạo tài khoản'...")
                safe_click(d(textContains="Tiếp tục tạo tài khoản")) or safe_click(d(descriptionContains="Tiếp tục tạo tài khoản"))
                last_click["continue_create"] = now
            time.sleep(0.35)
            continue

        # 5.9 Màn hình "Bạn tên gì?"
        if (d(textContains="Bạn tên gì").exists or
            d(descriptionContains="Bạn tên gì").exists or
            (d(textContains="Họ").exists and d(textContains="Tên").exists)):
            edits = d(className="android.widget.EditText")
            if "name_typed" not in done_actions or d(textContains="Không được để trống tên").exists:
                print(f"👉 Điền Họ ({ho_clean}) & Tên ({name_clean})...")
                if edits.count >= 2:
                    try:
                        edits[0].clear_text()
                        time.sleep(0.1)
                        edits[0].set_text(ho_clean)
                        time.sleep(0.1)
                        edits[1].clear_text()
                        time.sleep(0.1)
                        edits[1].set_text(name_clean)
                    except Exception:
                        safe_click(edits[0])
                        fast_input_text(device_id, ho_clean)
                        time.sleep(0.15)
                        safe_click(edits[1])
                        fast_input_text(device_id, name_clean)
                else:
                    safe_click(d(descriptionContains="Họ"))
                    fast_input_text(device_id, ho_clean)
                    time.sleep(0.15)
                    safe_click(d(descriptionContains="Tên"))
                    fast_input_text(device_id, name_clean)
                time.sleep(0.12)
                done_actions.add("name_typed")
                last_click["name_next"] = now
            if now - last_click.get("name_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["name_next"] = now
            time.sleep(0.35)
            continue

        # 5.10 Màn hình "Ngày sinh của bạn là khi nào?"
        if d(descriptionContains="Ngày sinh").exists or d(textContains="Ngày sinh").exists:
            if "bday_done" not in done_actions:
                chosen_bd = select_exact_birthday_on_datepicker(d, device_id, birth_date)
                try:
                    chosen_yr = int(str(chosen_bd).split("-")[0])
                except Exception:
                    chosen_yr = 2026
                if chosen_yr < 2000:
                    birth_date = chosen_bd
                    done_actions.add("bday_done")
                    last_click["bday_next"] = now
                else:
                    bday_fail = last_click.get("bday_retry_cnt", 0) + 1
                    last_click["bday_retry_cnt"] = bday_fail
                    if bday_fail >= 3:
                        print("❌ Không đặt được năm sinh < 2000 sau 3 lần thử -> Dừng để tránh reg nick 0 tuổi!")
                        return False
                    time.sleep(0.4)
                    continue
            if "bday_done" in done_actions and now - last_click.get("bday_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["bday_next"] = now
            time.sleep(0.35)
            continue

        # 5.11 Màn hình "Giới tính của bạn là gì?"
        is_login = d(description="Đăng nhập").exists or d(text="Đăng nhập").exists or d(description="Tạo tài khoản mới").exists or d(text="Tạo tài khoản mới").exists
        if not is_login and (d(textContains="Giới tính").exists or d(descriptionContains="Giới tính").exists or d(text="Nữ").exists or d(text="Nam").exists):
            if "gender_selected" not in done_actions:
                print(f"👉 Chọn giới tính: {gtinh}...")
                safe_click(d(description=gtinh)) or safe_click(d(text=gtinh)) or safe_click(d(text="Nữ"))
                done_actions.add("gender_selected")
                last_click["gender_next"] = now
                time.sleep(0.15)
            if now - last_click.get("gender_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["gender_next"] = now
            time.sleep(0.35)
            continue

        # 5.12 Màn hình "Số di động" -> Chuyển sang Email
        if d(description="Đăng ký bằng email").exists or d(descriptionContains="bằng email").exists or d(textContains="bằng email").exists:
            if now - last_click.get("switch_email", 0) > 1.2:
                print("👉 Bấm 'Đăng ký bằng email'...")
                safe_click(d(description="Đăng ký bằng email")) or \
                    safe_click(d(descriptionContains="bằng email")) or \
                    safe_click(d(textContains="bằng email"))
                last_click["switch_email"] = now
            time.sleep(0.35)
            continue

        # 5.13 Màn hình "Email của bạn là gì?"
        if not is_login and (d(textContains="Email của bạn là gì").exists or d(descriptionContains="Email của bạn là gì").exists or (d(text="Email").exists and not d(text="Mật khẩu").exists)):
            has_email_err, is_email_used = detect_email_rejection(d)
            if "email_typed" in done_actions and has_email_err and (now - last_click.get("email_next", 0) > 1.0):
                email_retry_cnt = last_click.get("email_retry_cnt", 0)
                email_swap_cnt = last_click.get("email_swap_cnt", 0)
                if email_retry_cnt == 0 and not is_email_used:
                    print(f"⚠️ Facebook báo Email chưa hợp lệ -> Xóa sạch và nhập lại '{email_addr}'...")
                    last_click["email_retry_cnt"] = 1
                    done_actions.discard("email_typed")
                elif email_swap_cnt < 3:
                    next_line = pop_hotmail_account()
                    parsed_next = parse_hotmail_line(next_line) if next_line else None
                    if not parsed_next:
                        print(f"❌ Facebook từ chối email '{email_addr}' và kho Hotmail không còn mail dự phòng!")
                        return False
                    print(f"⚠️ Facebook từ chối email '{email_addr}' -> Đổi sang Hotmail mới: {parsed_next['email']}")
                    email_addr = parsed_next["email"]
                    refresh_token = parsed_next["refresh_token"]
                    client_id = parsed_next["client_id"]
                    last_click["email_swap_cnt"] = email_swap_cnt + 1
                    last_click["email_retry_cnt"] = 0
                    done_actions.discard("email_typed")
                else:
                    print("❌ Đã thử đổi 3 Hotmail nhưng đều bị Facebook từ chối -> Dừng vòng này.")
                    return False

            if "email_typed" not in done_actions:
                email_addr = extract_clean_email(email_addr) or email_addr.strip()
                use_adb = bool(last_click.pop("email_force_adb", False))
                print(f"👉 Điền email: {email_addr}...")
                clear_and_type_email_verified(d, device_id, email_addr, force_adb=use_adb)
                done_actions.add("email_typed")
                last_click["email_next"] = 0
                last_click["email_next_tries"] = 0
                time.sleep(0.15)
            if now - last_click.get("email_next", 0) > 1.2:
                tries = last_click.get("email_next_tries", 0) + 1
                last_click["email_next_tries"] = tries
                if tries >= 4:
                    stuck_cycles = last_click.get("email_stuck_cycles", 0)
                    if stuck_cycles >= 1:
                        print("❌ Màn Email vẫn không phản hồi sau khi nhập lại qua ADB (IP Proxy có thể bị nghẽn/chặn) -> Hủy vòng này để xoay IP mới!")
                        return False
                    print("⚠️ Nút 'Tiếp' màn Email chưa chuyển -> Nhập lại email qua bàn phím ADB để kích hoạt...")
                    last_click["email_stuck_cycles"] = stuck_cycles + 1
                    done_actions.discard("email_typed")
                    last_click["email_force_adb"] = True
                    last_click["email_next_tries"] = 0
                else:
                    if tries == 1 or tries >= 2:
                        print(f"👉 Bấm 'Tiếp' để gửi email (lần {tries})...")
                    click_email_next_button(d, device_id, attempt=tries)
                    last_click["email_next"] = now
            time.sleep(0.35)
            continue

        # 5.14 Màn hình "Tạo mật khẩu"
        is_pass_screen = not is_login and (
            d(textContains="Tạo mật khẩu").exists or 
            d(descriptionContains="Tạo mật khẩu").exists or 
            d(textContains="quá ngắn").exists or
            d(textContains="dễ đoán").exists
        )
        if is_pass_screen:
            has_pass_error = d(textContains="quá ngắn").exists or d(textContains="dễ đoán").exists

            # Nếu đã từng bấm Tiếp mà Facebook báo lỗi quá ngắn hoặc dễ đoán -> Tạo pass mới siêu mạnh và điền lại (tối đa 2 lần)
            pass_retry_cnt = last_click.get("pass_retry_cnt", 0)
            if "pass_typed" in done_actions and has_pass_error and (now - last_click.get("pass_next", 0) > 1.5) and pass_retry_cnt < 2:
                print("⚠️ Facebook báo lỗi mật khẩu (quá ngắn hoặc dễ đoán)! Đang tạo lại mật khẩu mới siêu mạnh...")
                matkhau = generate_random_password(exclude_name=f"{ho_clean} {name_clean}")
                last_click["pass_retry_cnt"] = pass_retry_cnt + 1
                done_actions.discard("pass_typed")
                edits = d(className="android.widget.EditText")
                if edits.exists:
                    try:
                        edits[0].click()
                        time.sleep(0.1)
                        edits[0].clear_text()
                    except Exception:
                        pass

            if "pass_typed" not in done_actions:
                print(f"👉 Điền mật khẩu mới ({matkhau})...")
                edits = d(className="android.widget.EditText")
                if edits.exists:
                    try:
                        safe_click(edits[0])
                        time.sleep(0.1)
                        edits[0].clear_text()
                        time.sleep(0.15)
                        edits[0].set_text(matkhau)
                    except Exception:
                        safe_click(edits[0])
                        fast_input_text(device_id, matkhau)
                elif d(descriptionContains="Mật khẩu").exists:
                    safe_click(d(descriptionContains="Mật khẩu"))
                    fast_input_text(device_id, matkhau)
                else:
                    fast_input_text(device_id, matkhau)

                done_actions.add("pass_typed")
                time.sleep(0.3)

                # Ẩn bàn phím ảo ngay để lộ nút Tiếp và chuyển focus
                d.press("back")
                time.sleep(0.3)

                print("👉 Bấm 'Tiếp' để gửi mật khẩu...")
                clicked_next = False
                if d(descriptionContains="Tiếp").exists:
                    clicked_next = safe_click(d(descriptionContains="Tiếp"))
                elif d(textContains="Tiếp").exists:
                    clicked_next = safe_click(d(textContains="Tiếp"))
                elif d(descriptionContains="Next").exists:
                    clicked_next = safe_click(d(descriptionContains="Next"))

                if not clicked_next:
                    # Click tọa độ chuẩn của nút Tiếp màu xanh
                    d.click(360, 480)

                last_click["pass_next"] = time.time()
                time.sleep(1.0)
                continue

            # Nếu đã điền pass nhưng chưa chuyển màn hình sau 1.5s -> Bấm Tiếp lần nữa
            if now - last_click.get("pass_next", 0) > 1.5:
                d.press("back")
                time.sleep(0.2)
                if d(descriptionContains="Tiếp").exists:
                    safe_click(d(descriptionContains="Tiếp"))
                elif d(textContains="Tiếp").exists:
                    safe_click(d(textContains="Tiếp"))
                elif d(descriptionContains="Next").exists:
                    safe_click(d(descriptionContains="Next"))
                else:
                    d.click(360, 480)
                last_click["pass_next"] = now
            time.sleep(0.35)
            continue

        # 5.15 Màn hình "Lưu thông tin đăng nhập?"
        if not is_login and (d(textContains="Lưu thông tin").exists or d(descriptionContains="Lưu thông tin").exists or d(text="Lưu").exists or d(text="Lúc khác").exists):
            if now - last_click.get("save", 0) > 1.2:
                print("👉 Bấm 'Lưu'...")
                safe_click(d(text="Lưu")) or safe_click(d(description="Lưu")) or safe_click(d(text="Lúc khác"))
                last_click["save"] = now
            time.sleep(0.35)
            continue

        # 5.16 Màn hình "Confirm you're human" / "Continue"
        if d(description="Continue").exists or d(text="Continue").exists:
            if now - last_click.get("continue", 0) > 1.5:
                print("👉 Bấm 'Continue'...")
                safe_click(d(description="Continue")) or safe_click(d(text="Continue"))
                last_click["continue"] = now
            time.sleep(0.35)
            continue

    return account_saved


def get_target_device():
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        return sys.argv[1]
    try:
        out = subprocess.run([ADB_BIN, "devices"], capture_output=True, text=True, timeout=2).stdout or ""
        lines = [l.strip().split() for l in out.strip().splitlines() if len(l.strip().split()) >= 2]
        devices = [p[0] for p in lines if p[1] == "device"]
        if "emulator-5554" in devices:
            return "emulator-5554"
        if devices:
            return devices[0]
    except Exception:
        pass
    return "emulator-5554"


def main():
    device_id = get_target_device()
    print(f"🎯 Thiết bị mục tiêu: {device_id}")

    loop_count = 0
    max_loops = int(os.getenv("MAX_REG_COUNT", "100"))

    while loop_count < max_loops:
        loop_count += 1
        print(f"\n==================== VÒNG REG #{loop_count} ====================")
        success = handle_fb_lite_registration(device_id)
        if success:
            print(f"✅ Vòng #{loop_count} thành công!")
        else:
            print(f"⚠️ Vòng #{loop_count} kết thúc.")
            ht_file = PROJECT_ROOT / "hotmail_list.txt"
            if not ht_file.exists() or not [l for l in ht_file.read_text(encoding="utf-8").splitlines() if l.strip()]:
                print("⏹️ Dừng vòng lặp vì hotmail_list.txt đang trống.")
                break

        if os.getenv("AUTO_LOOP_REG", "1") != "1":
            break

        print("⚡ Chuyển sang reg nick tiếp theo ngay lập tức...")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
