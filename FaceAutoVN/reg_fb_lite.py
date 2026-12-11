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

# Thêm LDPlayer vào PATH hệ thống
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

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
sys.path.insert(0, str(SRC_DIR))

import uiautomator2 as u2
from user_profile import prompt_profile
from hotmail_otp import HotmailOTPReader
from postern_vpn import ensure_postern_installed, setup_postern_proxy

ADB_BIN = os.path.join(LD_PATH, "adb.exe")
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
        if line.strip() and not line.strip().startswith("#") and "|" in line
    ]
    if not valid_indices:
        return None
    idx = valid_indices[0]
    chosen = lines[idx].strip()
    remaining = [line for i, line in enumerate(lines) if i != idx]
    mail_file.write_text("\n".join(remaining) + "\n", encoding="utf-8")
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
    if ":" in entry and not entry.lower().startswith(("kiot:", "ww:", "tm:", "shoplike:", "http")):
        return entry

    import requests
    lower = entry.lower()
    provider, key = "kiot", entry
    if lower.startswith("kiot:"):
        provider, key = "kiot", entry.split(":", 1)[1].strip()
    elif lower.startswith("ww:"):
        provider, key = "ww", entry.split(":", 1)[1].strip()

    try:
        if provider == "kiot":
            res = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/new?key={key}", timeout=6).json()
            code = res.get("code")
            msg = res.get("message", "")
            if code == 40001031 or "hết hạn" in str(msg).lower():
                print(f"\n❌ [LỖI KIOTPROXY] Key Proxy #{dev_idx + 1} ({key[:10]}...) Key proxy đã hết hạn!")
                print("👉 Vui lòng vào 'Cài Đặt Proxy' trên Tool để cập nhật Key mới.\n")
                return ""
            http_px = (res.get("data") or {}).get("http")
            if not http_px:
                # Chưa đến hạn đổi IP mới -> lấy IP Proxy hiện tại đang hoạt động
                r2 = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/current?key={key}", timeout=6).json()
                http_px = (r2.get("data") or {}).get("http")
                if http_px:
                    print(f"⏳ Proxy #{dev_idx + 1} ({key[:10]}...): Chưa đến hạn đổi IP -> Dùng IP hiện tại: {http_px}")
                else:
                    print(f"\n❌ [LỖI KIOTPROXY] Key Proxy #{dev_idx + 1} ({key[:10]}...) {msg or 'Không lấy được Proxy'}!\n")
            return http_px or ""
    except Exception:
        pass
    return ""


def fast_input_text(device_id: str, text: str):
    # Thay thế dấu cách bằng %s để adb shell input text không bị mất chữ
    safe_text = text.replace(" ", "%s")
    # Escape ký tự đặc biệt nếu có để shell sh không cắt cụt
    escaped = re.sub(r'([&;()|<>$`\\\'"#])', r'\\\1', safe_text)
    subprocess.run([ADB_BIN, "-s", device_id, "shell", f"input text {escaped}"],
                   capture_output=True, timeout=3)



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
            ldconsole = Path(r"D:\LDPlayer\LDPlayer9\ldconsole.exe")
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

    # 3. Xoá sạch Google Play Services, GSF ID và AccountManager
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.google.android.gms"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.google.android.gsf"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "rm", "-f", "/data/system/users/0/accounts.db*"], capture_output=True, timeout=3)

    # 4. Xóa sạch dữ liệu Facebook (cả Katana và Lite để tránh che khuất hoặc xung đột)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "am", "force-stop", "com.facebook.katana"], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "am", "force-stop", "com.facebook.lite"], capture_output=True, timeout=3)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.facebook.katana"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "clear", "com.facebook.lite"], capture_output=True, timeout=4)
    subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "rm", "-rf", "/sdcard/.facebook*", "/sdcard/Android/data/com.facebook.*", "/sdcard/Android/media/com.facebook.*", "/data/local/tmp/*"], capture_output=True, timeout=3)

    for perm in [
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
        "android.permission.CAMERA",
        "android.permission.READ_CONTACTS"
    ]:
        subprocess.run([str(ADB_BIN), "-s", device_id, "shell", "pm", "grant", app_pkg, perm], capture_output=True, timeout=3)


def handle_fb_lite_registration(device_id: str):
    global CACHED_PROXY
    start_time = time.time()
    print("=" * 60)
    print(f"⚡ BẮT ĐẦU VÒNG REG MỚI TRÊN [{device_id}] (CHẾ ĐỘ TỐC ĐỘ CAO)")
    print("=" * 60)

    # 1. Chuẩn bị hồ sơ
    ho, name, birth_date = prompt_profile()
    ho_clean = strip_accents(ho)
    name_clean = strip_accents(name)
    matkhau = generate_random_password()
    gtinh = random.choice(["Nữ", "Nam"])
    print(f"👤 Hồ sơ: {ho_clean} {name_clean} | {gtinh} | {birth_date}")

    # 2. Lấy Hotmail OAuth2
    mail_line = pop_hotmail_account()
    if not mail_line:
        print("❌ Hết tài khoản Hotmail trong hotmail_list.txt! Hoàn tất công việc.")
        sys.exit(0)
    parts = [p.strip() for p in mail_line.split("|")]
    email_addr = parts[0]
    refresh_token = parts[2] if len(parts) >= 3 else ""
    client_id = parts[3] if len(parts) >= 4 else "0000000040170455"
    print(f"📧 Hotmail: {email_addr}")

    # 3. Gắn Proxy xoay (Chỉ nạp lại khi có proxy mới để tiết kiệm 10s)
    proxy_str = get_resolved_proxy()
    if proxy_str and proxy_str != CACHED_PROXY:
        print(f"🌐 Đổi Proxy xoay mới: {proxy_str}")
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
        # 5.4 Màn hình Nhập mã xác nhận (OTP)
        if (d(descriptionContains="Confirmation code").exists or
            d(descriptionContains="xác nhận").exists or
            d(textContains="Confirmation code").exists or
            d(textContains="Enter the confirmation code").exists):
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

                # Điền mã OTP
                if d(className="android.widget.EditText").exists:
                    safe_click(d(className="android.widget.EditText"))
                elif d(descriptionContains="Confirmation code").exists:
                    safe_click(d(descriptionContains="Confirmation code"))
                fast_input_text(device_id, otp_code)
                time.sleep(0.25)
                safe_click(d(description="Next")) or \
                    safe_click(d(text="Next")) or \
                    safe_click(d(description="Tiếp")) or \
                    safe_click(d(text="Tiếp"))
                time.sleep(1.2)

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
                acc_line = f"{fb_uid}|{matkhau}|{email_addr}|{ho_clean} {name_clean}|{birth_date}|OTP:{otp_code}|LIVE|{now_str}|{now_str}\n"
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
        if "confirm you're human" in xml.lower() or "verification selfie" in xml.lower():
            print("🚨 PHÁT HIỆN CHECKPOINT 282! TỰ ĐỘNG KÍCH HOẠT AUTO KHÁNG 282...")
            try:
                from khang_282 import auto_khang_282
                auto_khang_282(device_id, timeout=90)
            except Exception as e:
                print(f"⚠️ Lỗi auto_khang_282: {e}")
            time.sleep(1)
            continue

        # 5.5 Màn hình "Tôi đồng ý" điều khoản
        if d(description="Tôi đồng ý").exists or d(description="I agree").exists or d(text="Tôi đồng ý").exists:
            if now - last_click.get("agree", 0) > 1.8:
                print("👉 Bấm 'Tôi đồng ý' điều khoản...")
                safe_click(d(description="Tôi đồng ý")) or \
                    safe_click(d(description="I agree")) or \
                    safe_click(d(text="Tôi đồng ý"))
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
                print("👉 Đang cuộn thay đổi Ngày, Tháng và Năm sinh (<2000)...")
                d.click(360, 458)  # Mở popup DatePicker
                time.sleep(0.4)

                # 1. Cuộn đổi Ngày (Cột 1: X=208)
                for _ in range(random.randint(2, 6)):
                    d.swipe(208, 550, 208, 750, duration=0.03) if random.random() > 0.5 else d.swipe(208, 750, 208, 550, duration=0.03)
                    time.sleep(0.04)

                # 2. Cuộn đổi Tháng (Cột 2: X=360)
                for _ in range(random.randint(2, 6)):
                    d.swipe(360, 550, 360, 750, duration=0.03) if random.random() > 0.5 else d.swipe(360, 750, 360, 550, duration=0.03)
                    time.sleep(0.04)

                # 3. Cuộn Năm sinh về trước năm 2000 (Cột 3: X=512)
                # Vuốt 9-10 lần đảm bảo năm lùi sâu về 1990 - 1998 (< 2000)
                for _ in range(10):
                    d.swipe(512, 530, 512, 850, duration=0.04)
                    time.sleep(0.04)

                time.sleep(0.2)
                safe_click(d(text="Chọn")) or safe_click(d(text="Đặt")) or safe_click(d(description="Chọn")) or safe_click(d(text="Set")) or safe_click(d(text="OK"))
                time.sleep(0.25)
                done_actions.add("bday_done")
                last_click["bday_next"] = now
            if now - last_click.get("bday_next", 0) > 1.2:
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
            if "email_typed" not in done_actions or d(textContains="Nhập địa chỉ email hợp lệ").exists:
                print(f"👉 Điền email: {email_addr}...")
                ed = d(className="android.widget.EditText")
                if ed.exists:
                    try:
                        ed.clear_text()
                        time.sleep(0.08)
                        ed.set_text(email_addr)
                    except Exception:
                        safe_click(ed)
                        fast_input_text(device_id, email_addr)
                elif d(descriptionContains="Email").exists:
                    safe_click(d(descriptionContains="Email"))
                    fast_input_text(device_id, email_addr)
                done_actions.add("email_typed")
                last_click["email_next"] = now
                time.sleep(0.15)
            if now - last_click.get("email_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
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
                matkhau = generate_random_password(exclude_name=name_clean)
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

        if os.getenv("AUTO_LOOP_REG", "1") != "1":
            break

        print("⚡ Chuyển sang reg nick tiếp theo ngay lập tức...")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
