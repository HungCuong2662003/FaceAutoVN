# Vô hiệu hóa QuickEdit mode trong Windows Console để chống dừng tiến trình khi click chuột
try:
    import ctypes
    kernel32 = ctypes.windll.kernel32
    hStdin = kernel32.GetStdHandle(-10) # STD_INPUT_HANDLE
    mode = ctypes.c_ulong()
    if kernel32.GetConsoleMode(hStdin, ctypes.byref(mode)):
        kernel32.SetConsoleMode(hStdin, (mode.value & ~0x0040) | 0x0080)
except Exception:
    pass

# -*- coding: utf-8 -*-
"""
TOOL TỰ ĐỘNG FULL LUỒNG: REG NICK FACEBOOK LITE & TỰ ĐỘNG KHÁNG 282 NGAY TẠI CHỖ
-------------------------------------------------------------------------------
Quy trình khép kín 100% tự động:
1. Xoay IP Proxy dân cư mới qua KiotProxy & Postern VPN.
2. Dọn sạch rác thiết bị (/sdcard/.facebook), đổi Android ID ngẫu nhiên.
3. Tạo hồ sơ người dùng (Họ tên, ngày sinh, mật khẩu) & lấy Email (ưu tiên Hotmail, fallback Tempmail).
4. Điền form đăng ký tự động trên Facebook Lite tốc độ cao.
5. Tự động đọc mã OTP từ Email và nhập xác nhận.
6. Ngay sau khi nhập OTP:
   - Tự động bấm Lưu thông tin ("Save login info?").
   - Nếu phát hiện Checkpoint 282 ("Confirm you're human", Captcha, Selfie):
     -> Tự động bấm Continue.
     -> Tự động crop và giải Captcha qua OMOCaptcha AI v2 trong ~1.0 giây!
     -> Tự động nạp ảnh Selfie vào thư viện, upload và bấm Submit nộp kháng lên Meta!
     -> Đợi xác nhận "you submitted an appeal".
     -> Lưu trạng thái: DIE | ĐÃ KHÁNG.
   - Nếu vào thẳng Newsfeed / Profile (Live):
     -> Lưu trạng thái: LIVE | N/A - LIVE.
7. Ghi toàn bộ thông tin tài khoản chuẩn 10 cột vào registered_accounts.txt.
8. Chuyển sang nick tiếp theo liên tục!
"""

import os
import re
import sys
import time
import json
import random
import secrets
import requests
import subprocess
from pathlib import Path
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(SRC_DIR))

# Đường dẫn ADB
LD_PATH = r"D:\LDPlayer\LDPlayer9"
ADB_BIN = os.path.join(LD_PATH, "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = str(PROJECT_ROOT / "scrcpy-win64-v3.3.1" / "adb.exe")
os.environ["ADBUTILS_ADB_PATH"] = ADB_BIN

import uiautomator2 as u2
from user_profile import prompt_profile
from hotmail_otp import HotmailOTPReader
from reg_fb_lite import safe_click, strip_accents, generate_random_password, pop_hotmail_account, fast_input_text
from batch_run_appeals import rotate_proxy_and_update_postern
from khang_282 import auto_khang_282, handle_save_login_and_popups

ACC_FILE = PROJECT_ROOT / "registered_accounts.txt"
LITE_PKG = "com.facebook.lite"


def resolve_live_device_id(device_id: str) -> str:
    """Xác định serial thực tế mà ADB đang nhận diện (ưu tiên 127.0.0.1:555x để u2 kết nối mượt nhất)."""
    try:
        out = subprocess.run([ADB_BIN, "devices"], capture_output=True, text=True, timeout=5).stdout or ""
        online_devs = []
        for line in out.strip().splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                online_devs.append(parts[0])

        alias_map = {
            "emulator-5554": "127.0.0.1:5555",
            "127.0.0.1:5555": "emulator-5554",
            "emulator-5556": "127.0.0.1:5557",
            "127.0.0.1:5557": "emulator-5556",
            "emulator-5558": "127.0.0.1:5559",
            "127.0.0.1:5559": "emulator-5558",
        }
        # Nếu đang là emulator-555x nhưng có cổng TCP tương ứng -> ƯU TIÊN DÙNG 127.0.0.1:555x
        if device_id.startswith("emulator-"):
            tcp_alt = alias_map.get(device_id)
            if tcp_alt and tcp_alt in online_devs:
                return tcp_alt

        if device_id in online_devs:
            return device_id

        alt = alias_map.get(device_id)
        if alt and alt in online_devs:
            return alt
    except Exception:
        pass
    return device_id


def ensure_device_ready(device_id: str, max_wait_sec: int = 90) -> tuple[bool, str]:
    """
    Kiểm tra và chờ máy ảo Android sẵn sàng (sys.boot_completed == 1).
    Nếu máy ảo chưa mở hoặc chưa boot xong, hiển thị thông báo hướng dẫn và đợi thay vì crash.
    """
    print(f"⏳ Đang kiểm tra kết nối máy ảo [{device_id}]...")
    if ":" in device_id:
        try:
            subprocess.run([ADB_BIN, "connect", device_id], capture_output=True, timeout=3)
        except Exception:
            pass

    start_t = time.time()
    last_remind = 0

    while time.time() - start_t < max_wait_sec:
        active_id = resolve_live_device_id(device_id)
        try:
            r = subprocess.run([ADB_BIN, "-s", active_id, "shell", "getprop", "sys.boot_completed"],
                               capture_output=True, text=True, timeout=3)
            if r.stdout.strip() == "1":
                print(f"\n✅ Máy ảo đã kết nối thành công và sẵn sàng: [{active_id}]!")
                return True, active_id
        except Exception:
            pass

        now = time.time()
        if now - last_remind >= 10:
            print(f"\n⏳ Vẫn đang chờ máy ảo [{device_id}]..."
                  f"\n👉 Đang thử kích hoạt tự động mở máy ảo nếu chưa bật...")
            last_remind = now
            try:
                import re
                m_port = re.search(r":(\d+)", device_id)
                if m_port:
                    p_idx = max(0, (int(m_port.group(1)) - 5555) // 2)
                    ldc = Path(r"D:\LDPlayer\LDPlayer9\ldconsole.exe")
                    if ldc.exists():
                        subprocess.run([str(ldc), "launch", "--index", str(p_idx)], capture_output=True, timeout=3)
            except Exception:
                pass
            if ":" in device_id:
                try:
                    subprocess.run([ADB_BIN, "connect", device_id], capture_output=True, timeout=2)
                except Exception:
                    pass

        time.sleep(2)
        print(".", end="", flush=True)

    print(f"\n❌ Hết thời gian chờ {max_wait_sec}s! Máy ảo [{device_id}] chưa được mở hoặc chưa khởi động xong.")
    print("👉 Vui lòng mở máy ảo LDPlayer trước, đợi hiện màn hình chính rồi chạy lại tool!")
    return False, device_id


def get_fb_lite_uid(device_id: str, retries: int = 4, delay: float = 0.8) -> str:
    """Trích xuất UID thực của Facebook Lite qua shared_prefs (ADB su 0)."""
    for _ in range(retries):
        try:
            cmd = [ADB_BIN, "-s", device_id, "shell", "su 0 cat /data/data/com.facebook.lite/shared_prefs/acra_criticaldata_store.xml"]
            res = subprocess.run(cmd, capture_output=True, timeout=5)
            text = res.stdout.decode("utf-8", errors="ignore")
            m = re.search(r'name="USER_ID">(\d{10,16})<', text)
            if m:
                return m.group(1)

            cmd2 = [ADB_BIN, "-s", device_id, "shell", "su 0 cat /data/data/com.facebook.lite/shared_prefs/com.facebook.lite.xml"]
            res2 = subprocess.run(cmd2, capture_output=True, timeout=5)
            text2 = res2.stdout.decode("utf-8", errors="ignore")
            m2 = re.search(r'name="current_user_id" value="(\d{10,16})"', text2)
            if m2:
                return m2.group(1)
        except Exception:
            pass
        time.sleep(delay)
    return "NO_UID"


def get_tempmail_token() -> str:
    token = os.getenv("TEMPMAIL_TOKEN", "")
    if token:
        return token
    local_p = PROJECT_ROOT / "local_settings.json"
    if local_p.exists():
        try:
            token = json.loads(local_p.read_text(encoding="utf-8")).get("TEMPMAIL_TOKEN", "")
        except Exception:
            pass
    return token


def create_tempmail_account(ho: str, name: str, domain: str = "all") -> dict | None:
    token = get_tempmail_token()
    if not token:
        return None
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    domains = ["1trick.net", "nghienplus.io.vn", "uki.io.vn", "hathitrannhien.edu.vn", "tempmail.id.vn"]
    clean_d = (domain or "all").replace("@", "").strip()
    if clean_d and clean_d != "all" and not clean_d.startswith("Ngẫu nhiên") and not clean_d.startswith("Tất cả"):
        chosen_domain = clean_d
    else:
        chosen_domain = random.choice(domains)

    name_clean = strip_accents(name).lower().replace(" ", "")
    ho_clean = strip_accents(ho).lower().replace(" ", "")
    user = f"{name_clean}{ho_clean}{random.randint(100, 99999)}"

    for attempt in range(2):
        try:
            r = requests.post("https://tempmail.id.vn/api/email/create", headers=headers, json={"user": user, "domain": chosen_domain}, timeout=12)
            res = r.json()
            if res.get("success"):
                data = res["data"]
                return {
                    "source": "tempmail",
                    "email": data["email"],
                    "id": data["id"],
                    "token": token,
                }
            # Nếu chạm giới hạn 50 email, tự động xóa 15 email cũ nhất để giải phóng slot
            if "giới hạn email" in str(res.get("message", "")).lower() and attempt == 0:
                print("♻️ Đã đạt giới hạn 50 email trên Tempmail! Tự động xóa dọn dẹp các email cũ...")
                r_list = requests.get("https://tempmail.id.vn/api/email", headers=headers, timeout=10)
                old_list = r_list.json().get("data", [])
                if old_list:
                    to_delete = [item["email"] for item in old_list[:15] if item.get("email")]
                    if to_delete:
                        requests.post("https://tempmail.id.vn/api/email/delete", headers=headers, json={"emails": to_delete}, timeout=10)
                        time.sleep(1)
        except Exception as e:
            print(f"⚠️ Lỗi tạo tempmail: {e}")
    return None


def wait_for_otp_and_uid(email_info: dict, timeout: int = 120) -> tuple[str, str]:
    source = email_info.get("source")
    email_addr = email_info.get("email")

    if source == "hotmail":
        print(f"📬 Đang đọc mã OTP từ Hotmail OAuth2 ({email_addr})...")
        mail_line = email_info.get("raw_line", "")
        parts = [p.strip() for p in mail_line.split("|")]
        refresh_token = parts[2] if len(parts) >= 3 else ""
        client_id = parts[3] if len(parts) >= 4 else "0000000040170455"
        reader = HotmailOTPReader(email_addr, refresh_token, client_id)
        otp = reader.wait_for_facebook_otp(timeout=timeout, poll_interval=3)
        uid = getattr(reader, "last_uid", "") or "NO_UID"
        return otp or "", uid

    elif source == "tempmail":
        print(f"📬 Đang đọc mã OTP từ Tempmail ({email_addr})...")
        mail_id = email_info.get("id")
        token = email_info.get("token")
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        start = time.time()
        while time.time() - start < timeout:
            try:
                r = requests.get(f"https://tempmail.id.vn/api/email/{mail_id}", headers=headers, timeout=10)
                if r.status_code == 200:
                    items = (r.json().get("data") or {}).get("items") or []
                    for item in items:
                        subj = item.get("subject") or ""
                        sender = str(item.get("sender_name") or "") + " " + str(item.get("from") or "")
                        if any(k in (sender + subj).lower() for k in ["facebook", "xác nhận", "mã", "fb-"]):
                            m = re.search(r"(?:FB-|\b)(\d{5,8})\b", subj)
                            if m:
                                otp = m.group(1)
                                uid = "NO_UID"
                                try:
                                    msg_r = requests.get(f"https://tempmail.id.vn/api/message/{item.get('id')}", headers=headers, timeout=10)
                                    if msg_r.status_code == 200:
                                        body = (msg_r.json().get("data") or {}).get("body") or ""
                                        m_uid = re.search(r"(?:id=|uid=|c=)(615\d{10,12}|1000\d{9,12})\b", body)
                                        if m_uid:
                                            uid = m_uid.group(1)
                                except Exception:
                                    pass
                                return otp, uid
            except Exception:
                pass
            time.sleep(3)
        return "", "NO_UID"

    return "", "NO_UID"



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


def run_single_reg_and_appeal(
    device_id: str = "127.0.0.1:5555",
    proxy_idx: int = None,
    pwd_mode: str = "random",
    custom_pwd: str = "MatKhau2026VN",
    mail_source: str = "auto",
    mail_domain: str = "all",
    appeal: bool = True
) -> bool:
    """
    Chạy trọn gói 1 tài khoản:
    Đăng ký Facebook Lite -> Nhận OTP -> Bấm Next -> Tự động phát hiện 282 -> Kháng giải Captcha & nộp Selfie -> Lưu kết quả!
    """
    ready, live_device = ensure_device_ready(device_id, max_wait_sec=90)
    if not ready:
        return False
    device_id = live_device

    t0 = time.time()
    print("\n" + "=" * 65)
    print(f"🔥 BẮT ĐẦU LUỒNG FULL: REG NICK FACEBOOK & TỰ ĐỘNG KHÁNG 282 [{device_id}]")
    print("=" * 65)

    # 1. Tự động xoay IP Proxy mới
    rotate_proxy_and_update_postern(device_id, proxy_idx=proxy_idx)

    # 2. Chuẩn bị hồ sơ người dùng
    ho, name, birth_date = prompt_profile()
    ho_clean = strip_accents(ho)
    name_clean = strip_accents(name)
    matkhau = custom_pwd if (pwd_mode == "custom" and custom_pwd) else generate_random_password()
    gtinh = random.choice(["Nữ", "Nam"])
    print(f"👤 Hồ sơ: {ho_clean} {name_clean} | {gtinh} | {birth_date} | Mật khẩu: {matkhau}")

    # 3. Lấy Email theo cấu hình
    email_info = None
    if mail_source == "hotmail":
        hot_line = pop_hotmail_account()
        if not hot_line:
            print("❌ Đã hết tài khoản Hotmail trong hotmail_list.txt! (Chế độ: Chỉ dùng Hotmail)")
            return False
        p = [x.strip() for x in hot_line.split("|")]
        email_info = {"source": "hotmail", "email": p[0], "raw_line": hot_line}
        print(f"📧 Sử dụng Hotmail OAuth2: {p[0]}")
    elif mail_source == "freemail":
        email_info = create_tempmail_account(ho, name, domain=mail_domain)
        if email_info:
            print(f"📧 Sử dụng Free Mail ({mail_domain}): {email_info['email']}")
        else:
            print("❌ Không tạo được Free Mail qua Tempmail API! Vui lòng kiểm tra TEMPMAIL_TOKEN.")
            return False
    else:  # "auto" (ưu tiên Hotmail, nếu hết thì sang Free Mail)
        hot_line = pop_hotmail_account()
        if hot_line:
            p = [x.strip() for x in hot_line.split("|")]
            email_info = {"source": "hotmail", "email": p[0], "raw_line": hot_line}
            print(f"📧 Sử dụng Hotmail OAuth2: {p[0]}")
        else:
            email_info = create_tempmail_account(ho, name, domain=mail_domain)
            if email_info:
                print(f"📧 Hotmail trống -> Fallback sang Free Tempmail: {email_info['email']}")
            else:
                print("❌ Không có tài khoản Hotmail và không tạo được Tempmail. Vui lòng kiểm tra hotmail_list.txt hoặc local_settings.json!")
                return False

    email_addr = email_info["email"]

    # 4. Làm sạch môi trường thiết bị sâu 7 tầng (Đổi phần cứng LDPlayer, Android ID, GSF, xóa tài khoản Google)
    randomize_full_device_identity(device_id, LITE_PKG)
    # Đảm bảo tắt hoàn toàn Facebook Katana trước khi khởi động FB Lite
    subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "force-stop", "com.facebook.katana"], capture_output=True)
    subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True)
    time.sleep(1.2)

    d = u2.connect(device_id)

    # 5. Vòng lặp đăng ký tài khoản (State-based)
    done_actions = set()
    last_click = {}
    deadline = time.time() + 180
    otp_code = None
    final_uid = "NO_UID"
    last_active_time = time.time()

    reg_success = False

    while time.time() < deadline:
        time.sleep(0.2)
        now = time.time()

        # Xử lý các popup che màn hình
        handle_save_login_and_popups(d)

        try:
            xml = d.dump_hierarchy()
        except Exception:
            continue
        xml_l = xml.lower()

        # Watchdog chống treo màn hình tải FB Lite (Chỉ kích hoạt khi kẹt màn hình splash ban đầu)
        if now - last_active_time > 15:
            cur_app = ""
            try:
                cur_app = d.app_current().get("package", "")
            except Exception:
                pass
            if cur_app and cur_app != LITE_PKG:
                print(f"👉 Ứng dụng {cur_app} đang che khuất FB Lite -> Đang đưa FB Lite trở lại...")
                d.press("home")
                time.sleep(0.3)
                subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True)
                last_active_time = now
            elif "name_typed" not in done_actions and (now - last_active_time > 35):
                print("⚠️ FB Lite bị kẹt màn hình tải ban đầu quá 35s -> Đang khởi động lại FB Lite...")
                subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "force-stop", LITE_PKG], capture_output=True)
                time.sleep(1)
                subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True)
                last_active_time = now

        if "name_typed" not in done_actions and (now - last_active_time > 55):
            print("⚠️ FB Lite không tải được sau 32s (Proxy chập chờn) -> Tự động kích hoạt lại VPN Postern...")
            try:
                d.app_start("com.tunnelworkshop.postern")
                time.sleep(0.8)
                d.click(30, 95)
                time.sleep(0.5)
                if d(text="VPN Off").exists:
                    d(text="VPN Off").click()
                    time.sleep(0.6)
                    d.click(30, 95)
                    time.sleep(0.5)
                if d(text="VPN On").exists:
                    try:
                        d(text="VPN On").click()
                    except Exception:
                        pass
                    time.sleep(1.2)
                d.press("home")
                subprocess.run([ADB_BIN, "-s", device_id, "shell", "input", "keyevent", "3"], capture_output=True)
            except Exception:
                pass
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "force-stop", LITE_PKG], capture_output=True)
            time.sleep(1)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True)
            last_active_time = now

        # Kiểm tra popup giới hạn spam Facebook ("Bạn hiện không thể sử dụng tính năng này")
        if any(k in xml_l for k in ["không thể sử dụng tính năng này", "bảo vệ cộng đồng", "giới hạn tần suất"]):
            print("⚠️ Bị Facebook giới hạn tính năng (Spam limit) trên IP này! Tiến hành xoay IP Proxy và làm sạch thiết bị...")
            if d(text="OK").exists:
                d(text="OK").click()
            elif d(text="Ok").exists:
                d(text="Ok").click()
            else:
                d.click(586, 663)
            time.sleep(1)
            rotate_proxy_and_update_postern(device_id, proxy_idx=proxy_idx)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "rm", "-rf", "/sdcard/.facebook", "/sdcard/Android/data/com.facebook.lite"], capture_output=True)
            new_aid = secrets.token_hex(8)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "settings", "put", "secure", "android_id", new_aid], capture_output=True)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "force-stop", LITE_PKG], capture_output=True)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "pm", "clear", LITE_PKG], capture_output=True)
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True)
            time.sleep(2)
            done_actions.clear()
            continue

        # Đóng popup chọn ngôn ngữ thừa nếu app đã là Tiếng Việt
        if d(textContains="Chọn ngôn ngữ").exists:
            if now - last_click.get("close_lang", 0) > 1.5:
                if not safe_click(d(description="Đóng")):
                    d.press("back")
                last_click["close_lang"] = now
            time.sleep(0.3)
            continue

        # Kiểm tra nếu bị văng ngược về màn hình đăng nhập chính
        is_main_login_screen = (d(text="Số di động hoặc email").exists or d(text="Mật khẩu").exists or d(text="Quên mật khẩu?").exists) and (d(description="Tạo tài khoản mới").exists or d(text="Tạo tài khoản mới").exists)
        if is_main_login_screen and "name_typed" in done_actions:
            last_active_time = now
            print("👉 Phát hiện bị văng về màn hình đăng nhập -> Bắt đầu lại tiến trình tạo tài khoản mới...")
            done_actions.clear()
            safe_click(d(description="Tạo tài khoản mới")) or safe_click(d(text="Tạo tài khoản mới"))
            last_click["create_acc"] = now
            time.sleep(0.5)
            continue

        # Nút Tạo tài khoản mới
        if "name_typed" not in done_actions and (d(description="Tạo tài khoản mới").exists or d(text="Tạo tài khoản mới").exists):
            last_active_time = now
            if now - last_click.get("create_acc", 0) > 1.5:
                print("👉 Bấm 'Tạo tài khoản mới'...")
                safe_click(d(description="Tạo tài khoản mới")) or safe_click(d(text="Tạo tài khoản mới"))
                last_click["create_acc"] = now
            time.sleep(0.3)
            continue

        # Nút Bắt đầu
        if (d(description="Bắt đầu").exists or d(text="Bắt đầu").exists) and not (d(description="Đăng nhập").exists or d(text="Đăng nhập").exists):
            last_active_time = now
            if now - last_click.get("start", 0) > 1.5:
                print("👉 Bấm 'Bắt đầu'...")
                safe_click(d(description="Bắt đầu")) or safe_click(d(text="Bắt đầu"))
                last_click["start"] = now
            time.sleep(0.3)
            continue

        # Nút "Không, tạo tài khoản mới"
        if d(descriptionContains="Không, tạo tài khoản mới").exists or d(textContains="Không, tạo tài khoản mới").exists:
            last_active_time = now
            if now - last_click.get("no_create_acc", 0) > 1.5:
                print("👉 Bấm 'Không, tạo tài khoản mới'...")
                safe_click(d(descriptionContains="Không, tạo tài khoản mới")) or safe_click(d(textContains="Không, tạo tài khoản mới"))
                last_click["no_create_acc"] = now
            time.sleep(0.3)
            continue

        # Màn hình Điền Họ & Tên
        if (d(textContains="Bạn tên gì").exists or d(descriptionContains="Bạn tên gì").exists or (d(textContains="Họ").exists and d(textContains="Tên").exists)):
            last_active_time = now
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
                done_actions.add("name_typed")
                last_click["name_next"] = now
            if now - last_click.get("name_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["name_next"] = now
            time.sleep(0.3)
            continue

        # Màn hình Ngày sinh
        if d(descriptionContains="Ngày sinh").exists or d(textContains="Ngày sinh").exists:
            last_active_time = now
            if "bday_done" not in done_actions:
                print("👉 Đang cuộn thay đổi Ngày, Tháng và Năm sinh (<2000)...")
                d.click(360, 458)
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
                for btn_text in ["Chọn", "Đặt", "Set", "OK"]:
                    try:
                        btn = d(text=btn_text)
                        if btn.exists:
                            safe_click(btn)
                            break
                    except Exception:
                        pass
                try:
                    btn_desc = d(description="Chọn")
                    if btn_desc.exists:
                        safe_click(btn_desc)
                except Exception:
                    pass
                time.sleep(0.25)
                done_actions.add("bday_done")
                last_click["bday_next"] = now
            if now - last_click.get("bday_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["bday_next"] = now
            time.sleep(0.3)
            continue

        # Màn hình Giới tính
        is_login = d(description="Đăng nhập").exists or d(text="Đăng nhập").exists or d(description="Tạo tài khoản mới").exists or d(text="Tạo tài khoản mới").exists
        if not is_login and (d(textContains="Giới tính").exists or d(descriptionContains="Giới tính").exists or d(text="Nữ").exists or d(text="Nam").exists):
            last_active_time = now
            if "gender_selected" not in done_actions:
                print(f"👉 Chọn giới tính: {gtinh}...")
                safe_click(d(description=gtinh)) or safe_click(d(text=gtinh)) or safe_click(d(text="Nữ"))
                done_actions.add("gender_selected")
                last_click["gender_next"] = now
                time.sleep(0.15)
            if now - last_click.get("gender_next", 0) > 1.2:
                safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                last_click["gender_next"] = now
            time.sleep(0.3)
            continue

        # Màn hình Số di động -> Chuyển sang Email
        if d(description="Đăng ký bằng email").exists or d(descriptionContains="bằng email").exists or d(textContains="bằng email").exists:
            last_active_time = now
            if now - last_click.get("switch_email", 0) > 1.2:
                print("👉 Bấm 'Đăng ký bằng email'...")
                safe_click(d(description="Đăng ký bằng email")) or safe_click(d(descriptionContains="bằng email")) or safe_click(d(textContains="bằng email"))
                last_click["switch_email"] = now
            time.sleep(0.3)
            continue

        # Màn hình Điền Email
        if not is_login and (d(textContains="Email của bạn là gì").exists or d(descriptionContains="Email của bạn là gì").exists or (d(text="Email").exists and not d(text="Mật khẩu").exists)):
            last_active_time = now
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
            time.sleep(0.3)
            continue

        # Màn hình Tạo mật khẩu
        is_pass_screen = not is_login and (
            d(textContains="Tạo mật khẩu").exists or 
            d(descriptionContains="Tạo mật khẩu").exists or 
            d(textContains="quá ngắn").exists or
            d(textContains="dễ đoán").exists
        )
        if is_pass_screen:
            last_active_time = now
            has_pass_error = d(textContains="quá ngắn").exists or d(textContains="dễ đoán").exists

            # Nếu đã từng bấm Tiếp mà Facebook báo lỗi quá ngắn hoặc dễ đoán -> Tạo pass mới siêu mạnh và điền lại (tối đa 2 lần)
            pass_retry_cnt = last_click.get("pass_retry_cnt", 0)
            if "pass_typed" in done_actions and has_pass_error and (now - last_click.get("pass_next", 0) > 1.5) and pass_retry_cnt < 2:
                print("⚠️ Facebook báo lỗi mật khẩu (quá ngắn hoặc dễ đoán)! Đang tạo lại mật khẩu mới siêu mạnh...")
                matkhau = custom_pwd if (pwd_mode == "custom" and custom_pwd) else generate_random_password(exclude_name=name_clean)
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
                print(f"👉 Điền mật khẩu ({matkhau})...")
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
                    # Click tọa độ chuẩn của nút Tiếp màu xanh và gửi ADB tap trực tiếp
                    d.click(360, 470)
                    try:
                        subprocess.run([ADB_BIN, "-s", device_id, "shell", "input tap 360 470"], capture_output=True, timeout=2)
                    except Exception:
                        pass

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
            time.sleep(0.3)
            continue

        # Màn hình Lưu thông tin / Điều khoản "Tôi đồng ý"
        if d(description="Tôi đồng ý").exists or d(text="Tôi đồng ý").exists or d(description="I agree").exists:
            last_active_time = now
            if now - last_click.get("agree", 0) > 1.5:
                print("👉 Bấm 'Tôi đồng ý' điều khoản Meta...")
                safe_click(d(description="Tôi đồng ý")) or safe_click(d(text="Tôi đồng ý")) or safe_click(d(description="I agree"))
                last_click["agree"] = now
            time.sleep(0.35)
            continue

        # 5.8 Phát hiện lỗi từ chối đăng ký từ Meta
        error_keywords = [
            "không thể tạo tài khoản", "an error occurred", "đã xảy ra lỗi khi tạo tài khoản",
            "chúng tôi không thể hoàn tất việc đăng ký", "we couldn't finish registering",
            "tài khoản của bạn đã bị vô hiệu hóa", "your account has been disabled"
        ]
        if any(k in xml_l for k in error_keywords):
            print("❌ Facebook từ chối tạo tài khoản: Phát hiện thông báo lỗi từ Meta!")
            if d(text="OK").exists:
                d(text="OK").click()
            elif d(text="Ok").exists:
                d(text="Ok").click()
            return False

        # 5.9 Phát hiện Checkpoint 282 NGAY TRONG VÒNG LẶP ĐĂNG KÝ
        norm_l = xml_l.replace("’", "'").replace("`", "'")
        is_282_early = (
            ("confirm" in norm_l and "human" in norm_l)
            or "to use your profile" in norm_l
            or "use your profile" in norm_l
            or "use your account" in norm_l
            or "takes about 30 seconds" in norm_l
            or "30 seconds" in norm_l
            or "xác nhận bạn là người thật" in norm_l
            or "enter the text from the image" in norm_l
            or "type the text" in norm_l
            or "nhập các ký tự" in norm_l
            or "upload a verification selfie" in norm_l
            or "tải lên hình ảnh" in norm_l
            or '[32,727][688,799]' in xml
            or '[32,795][688,867]' in xml
            or (d(text="Continue").exists and not d(text="Log In").exists and "pass_typed" in done_actions)
            or (d(text="Tiếp tục").exists and not d(text="Đăng nhập").exists and "thêm ảnh" not in norm_l and "pass_typed" in done_actions)
        )
        if is_282_early and ("pass_typed" in done_actions or "agree" in last_click):
            last_active_time = now
            print("🚨 PHÁT HIỆN CHECKPOINT 282 NGAY TRONG TIẾN TRÌNH ĐĂNG KÝ! Chuyển sang giải Checkpoint...")
            reg_success = True
            break

        # 5.10 Màn hình Thêm ảnh đại diện / Bỏ qua (Đã reg thành công vào thẳng trong)
        if any(k in xml_l for k in ["thêm ảnh", "add picture", "thêm ảnh đại diện", "choose a picture"]):
            last_active_time = now
            print("👉 Phát hiện màn hình thêm ảnh đại diện -> Bấm 'Bỏ qua'...")
            safe_click(d(text="Bỏ qua")) or safe_click(d(description="Bỏ qua")) or safe_click(d(text="Skip")) or safe_click(d(description="Skip"))
            time.sleep(1.0)
            reg_success = True
            break

        # 5.11 Màn hình Nhập mã xác nhận OTP (Nhận diện toàn diện cả tiếng Anh lẫn tiếng Việt)
        is_otp_screen = any(k in xml_l for k in [
            "confirmation code", "enter the confirmation code", "didn't get the code",
            "nhập mã xác nhận", "mã gồm 5 chữ số", "mã xác nhận", "chúng tôi đã gửi mã",
            "tôi không nhận được mã", "xác nhận tài khoản của bạn", "xác nhận tài khoản",
            "gửi lại mã", "gửi lại mã qua email"
        ]) or (
            d(className="android.widget.EditText").exists and any(k in xml_l for k in [
                "xác nhận", "confirmation", "5 chữ số", "5-digit", "didn't get", "không nhận được"
            ])
        )
        if is_otp_screen:
            last_active_time = now
            if not otp_code:
                otp_code, fetched_uid = wait_for_otp_and_uid(email_info, timeout=90)
                if not otp_code:
                    print("❌ Không nhận được mã OTP từ Email.")
                    return False
                print(f"🎉 Nhận được mã OTP: {otp_code}")
                if fetched_uid != "NO_UID":
                    final_uid = fetched_uid

                # Điền mã OTP
                if d(className="android.widget.EditText").exists:
                    safe_click(d(className="android.widget.EditText"))
                elif d(descriptionContains="Confirmation code").exists:
                    safe_click(d(descriptionContains="Confirmation code"))
                fast_input_text(device_id, otp_code)
                time.sleep(0.3)
                safe_click(d(description="Next")) or safe_click(d(text="Next")) or safe_click(d(description="Tiếp")) or safe_click(d(text="Tiếp"))
                time.sleep(2.0)
                reg_success = True
                break

    if not reg_success:
        print("❌ Không hoàn tất được bước đăng ký form Facebook Lite.")
        return False

    # 6. GIAI ĐOẠN SAU KHI SUBMIT OTP: TỰ ĐỘNG PHÁT HIỆN & KHÁNG 282 NGAY TẬN NƠI
    print("\n" + "-" * 60)
    print("⏳ Đang theo dõi màn hình sau đăng ký để phát hiện 282...")
    print("-" * 60)

    # Đợi 4-6s để Facebook xử lý và trích xuất UID từ shared_prefs nếu chưa có
    time.sleep(4)
    if final_uid == "NO_UID":
        final_uid = get_fb_lite_uid(device_id, retries=4, delay=0.8)
    if final_uid != "NO_UID":
        print(f"🆔 Tìm thấy UID Facebook: {final_uid} (https://www.facebook.com/{final_uid})")

    appeal_status = "N/A - LIVE"
    account_status = "LIVE"

    # Kiểm tra liên tục 45 giây xem có dính Checkpoint 282 hay không
    t_check = time.time()
    while time.time() - t_check < 45:
        # Tự động bấm Lưu thông tin đăng nhập nếu hỏi
        handle_save_login_and_popups(d)

        try:
            curr_xml = d.dump_hierarchy()
        except Exception:
            time.sleep(1)
            continue
        curr_l = curr_xml.lower()
        norm_l = curr_l.replace("’", "'").replace("`", "'")

        # Phát hiện màn hình 282 (Confirm you're human, Captcha, Selfie...)
        is_282 = (
            ("confirm" in norm_l and "human" in norm_l)
            or "to use your profile" in norm_l
            or "use your profile" in norm_l
            or "use your account" in norm_l
            or "takes about 30 seconds" in norm_l
            or "30 seconds" in norm_l
            or "xác nhận bạn là người thật" in norm_l
            or "enter the text from the image" in norm_l
            or "type the text" in norm_l
            or "nhập các ký tự" in norm_l
            or "upload a verification selfie" in norm_l
            or "tải lên hình ảnh" in norm_l
            or '[32,727][688,799]' in curr_xml
            or '[32,795][688,867]' in curr_xml
            or (d(text="Continue").exists and not d(text="Log In").exists)
            or (d(text="Tiếp tục").exists and not d(text="Đăng nhập").exists and "thêm ảnh" not in norm_l)
        )

        if is_282:
            if appeal:
                print("\n" + "=" * 60)
                print("🚨 PHÁT HIỆN CHECKPOINT 282! TỰ ĐỘNG KÍCH HOẠT OMOCAPTCHA AI & NỘP SELFIE...")
                print("=" * 60)
                appeal_res = auto_khang_282(device_id=device_id, timeout=150)
                if appeal_res is True:
                    appeal_status = "ĐÃ KHÁNG"
                    account_status = "DIE"
                    print(f"🎉 ĐÃ NỘP KHÁNG 282 THÀNH CÔNG CHO NICK: {email_addr}!")
                else:
                    appeal_status = "KHÁNG THẤT BẠI"
                    account_status = "DIE"
                    print(f"⚠️ Kháng 282 chưa hoàn tất cho nick: {email_addr}.")
            else:
                appeal_status = "CHƯA KHÁNG"
                account_status = "DIE"
                print(f"⚡ [CHẾ ĐỘ KHÔNG KHÁNG] Phát hiện Checkpoint 282 -> Lưu trạng thái 'CHƯA KHÁNG' và bỏ qua bước nộp kháng.")
            break

        # Nếu đã vào Newsfeed hoặc màn hình Thêm ảnh đại diện -> Live
        if any(k in curr_l for k in ["thêm ảnh", "bỏ qua", "chào mừng", "tin nhắn", "bảng feed", "bạn bè"]):
            print(f"🎉 TÀI KHOẢN ĐÃ VÀO THẲNG MẠNG XÃ HỘI (LIVE)! Không bị checkpoint 282.")
            appeal_status = "N/A - LIVE"
            account_status = "LIVE"
            break

        time.sleep(1.5)

    # 7. Ghi nhận tài khoản vào file registered_accounts.txt chuẩn 10 cột
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    acc_line = f"{final_uid}|{matkhau}|{email_addr}|{ho_clean} {name_clean}|{birth_date}|OTP:{otp_code}|{account_status}|{now_str}|{now_str}|{appeal_status}\n"

    with open(ACC_FILE, "a", encoding="utf-8") as f:
        f.write(acc_line)

    dur = time.time() - t0
    print("\n" + "=" * 65)
    print(f"💾 ĐÃ LƯU THÀNH CÔNG VÀO {ACC_FILE.name} (Thời gian: {dur:.1f}s)")
    print(f"👉 {acc_line.strip()}")
    print("=" * 65)
    return True


def run_full_pipeline(
    device_id: str = "127.0.0.1:5555",
    loops: int = 0,
    proxy_idx: int = None,
    pwd_mode: str = "random",
    custom_pwd: str = "MatKhau2026VN",
    mail_source: str = "auto",
    mail_domain: str = "all",
    appeal: bool = True
):
    is_infinite = (loops <= 0 or loops >= 99999)
    loop_label = "CHẠY LIÊN TỤC VÔ HẠN (Muốn dừng thì đóng cửa sổ)" if is_infinite else f"{loops} NICK"

    print("=" * 65)
    print(f"🚀 KHỞI ĐỘNG HỆ THỐNG AUTO FULL REG + KHÁNG 282")
    print(f"🎯 Chế độ: {loop_label}")
    if proxy_idx is not None:
        print(f"🔑 Proxy Key Index: #{proxy_idx + 1}")
    print(f"🔒 Mật khẩu: {'Ngẫu nhiên (chuẩn chính sách FB)' if pwd_mode == 'random' else f'Cố định [{custom_pwd}]'}")
    print(f"📬 Nguồn Mail: {mail_source.upper()} (Đuôi: {mail_domain})")
    print("=" * 65)

    ready, live_device = ensure_device_ready(device_id, max_wait_sec=90)
    if not ready:
        print(f"\n❌ Không thể kết nối với máy ảo [{device_id}]! Hãy mở LDMultiPlayer, khởi động tab rồi chạy lại.")
        return
    device_id = live_device

    idx = 0
    succ_cnt = 0
    while True:
        idx += 1
        if not is_infinite and idx > loops:
            break

        target_str = "VÔ HẠN" if is_infinite else f"{loops}"
        print(f"\n==================== VÒNG CHẠY #{idx} / {target_str} ====================")
        try:
            ok = run_single_reg_and_appeal(
                device_id=device_id,
                proxy_idx=proxy_idx,
                pwd_mode=pwd_mode,
                custom_pwd=custom_pwd,
                mail_source=mail_source,
                mail_domain=mail_domain,
                appeal=appeal
            )
            if ok:
                succ_cnt += 1
        except Exception as ex:
            print(f"\n⚠️ Lỗi kết nối máy ảo [{device_id}] trong vòng #{idx}: {ex}")
            print(f"🔄 Đang kết nối lại thiết bị và chuẩn bị cho vòng tiếp theo...")
            if ":" in device_id:
                try:
                    subprocess.run([ADB_BIN, "connect", device_id], capture_output=True, timeout=3)
                except Exception:
                    pass
            time.sleep(3)

        print(f"⏳ Hoàn tất vòng #{idx}! Nghỉ 3 giây chuyển sang nick tiếp theo...")
        time.sleep(3)

    print("\n" + "=" * 65)
    print(f"🎉 KẾT THÚC ĐỢT CHẠY! Tổng hoàn tất: {succ_cnt}/{loops} nick.")
    print("=" * 65)


if __name__ == "__main__":
    import argparse
    import base64
    parser = argparse.ArgumentParser(description="Full Pipeline: Auto Reg FB Lite & Auto Khang 282")
    parser.add_argument("device_pos", nargs="?", default=None, help="ADB Device ID (positional)")
    parser.add_argument("--device", default=None, help="ADB Device ID (--device)")
    parser.add_argument("--loops", type=int, nargs="?", const=0, default=0, help="Số lượng nick cần tạo (0 = Chạy liên tục vô hạn)")
    parser.add_argument("--appeal", dest="appeal", action="store_true", default=True, help="Bật tự động kháng 282")
    parser.add_argument("--no-appeal", dest="appeal", action="store_false", help="Tắt kháng 282, chỉ reg thuần")
    parser.add_argument("--proxy-idx", type=int, default=None, help="Thứ tự Proxy Key (0 = Key 1, 1 = Key 2)")
    parser.add_argument("--pwd-mode", default="random", choices=["random", "custom"], help="Chế độ mật khẩu: random hoặc custom")
    parser.add_argument("--custom-pwd", default="MatKhau2026VN", help="Mật khẩu cố định tùy chỉnh")
    parser.add_argument("--custom-pwd-b64", default="", help="Mật khẩu tùy chỉnh mã hóa Base64 chống lỗi shell cmd/powershell")
    parser.add_argument("--mail-source", default="auto", choices=["auto", "hotmail", "freemail"], help="Nguồn mail: auto, hotmail, freemail")
    parser.add_argument("--mail-domain", default="all", help="Đuôi domain cho Free mail (ví dụ: tempmail.id.vn)")
    args, unknown = parser.parse_known_args()

    clean_domain = args.mail_domain
    if not clean_domain or "ngẫu nhiên" in clean_domain.lower() or "tất cả" in clean_domain.lower() or "(" in clean_domain:
        clean_domain = "all"

    custom_pwd = args.custom_pwd
    if args.custom_pwd_b64:
        try:
            custom_pwd = base64.b64decode(args.custom_pwd_b64.encode("ascii")).decode("utf-8")
        except Exception as ex_b64:
            print(f"⚠️ Lỗi decode base64 password: {ex_b64}")

    target_device = args.device or args.device_pos or os.getenv("ADB_DEVICE_ID") or "127.0.0.1:5555"
    run_full_pipeline(
        device_id=target_device,
        loops=args.loops,
        proxy_idx=args.proxy_idx,
        pwd_mode=args.pwd_mode,
        custom_pwd=custom_pwd,
        mail_source=args.mail_source,
        mail_domain=clean_domain,
        appeal=args.appeal
    )
