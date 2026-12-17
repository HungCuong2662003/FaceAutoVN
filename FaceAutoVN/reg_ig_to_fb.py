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
TOOL TỰ ĐỘNG FULL LUỒNG: TUT REG NICK INSTAGRAM ➔ TẠO HỒ SƠ FACEBOOK QUA META ACCOUNTS CENTER
-----------------------------------------------------------------------------------------------
Quy trình:
1. Xoay IP Proxy dân cư mới qua KiotProxy & Postern VPN.
2. Dọn sạch rác thiết bị, đổi Android ID ngẫu nhiên, đổi thông số phần cứng (IMEI, Model, MAC).
3. Đổi sạch dữ liệu Chrome, nạp cờ bỏ qua First Run Experience (--no-first-run --disable-fre).
4. Tạo hồ sơ người dùng (Họ tên, ngày sinh, mật khẩu) & lấy Email (Hotmail OAuth2 / Tempmail).
5. Mở Chrome vào https://www.instagram.com/accounts/emailsignup/
6. Điền Email đăng ký Instagram, đọc mã OTP từ Email và xác nhận.
7. Hoàn tất thông tin cá nhân: Họ tên, Mật khẩu, Ngày sinh, Tên người dùng.
8. Truy cập Trung tâm tài khoản Meta (https://accountscenter.instagram.com/)
9. Bấm "Tạo hồ sơ Facebook mới" liên kết với Instagram -> Hệ thống Meta tự sinh Facebook Profile sạch 100% không dính 282!
10. Lưu thông tin tài khoản Facebook (UID, Pass, Email, Name, Birthday, OTP) vào registered_accounts.txt.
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
from ldplayer_paths import find_adb_path, find_ldplayer_dir

LD_PATH = str(find_ldplayer_dir())
ADB_BIN = str(find_adb_path(PROJECT_ROOT))
os.environ["ADBUTILS_ADB_PATH"] = ADB_BIN

import uiautomator2 as u2
from PIL import Image
from user_profile import prompt_profile
from hotmail_otp import HotmailOTPReader
from reg_fb_lite import safe_click, strip_accents, generate_random_password, pop_hotmail_account, fast_input_text
from batch_run_appeals import rotate_proxy_and_update_postern
from reg_and_khang import resolve_live_device_id, ensure_device_ready, randomize_full_device_identity, wait_for_otp_and_uid, create_tempmail_account
from khang_282 import solve_image_captcha

ACC_FILE = PROJECT_ROOT / "registered_accounts.txt"
CHROME_PKG = "com.android.chrome"


def setup_chrome_clean_environment(device_id: str):
    """
    Chuẩn bị môi trường sạch cho Chrome:
    - Xóa sạch dữ liệu Chrome cũ
    - Thiết lập file chrome-command-line để tắt First Run Experience và các thông báo phiền toái
    """
    try:
        # Tắt và xóa data Chrome
        subprocess.run([ADB_BIN, "-s", device_id, "shell", "am", "force-stop", CHROME_PKG], capture_output=True, timeout=3)
        subprocess.run([ADB_BIN, "-s", device_id, "shell", "pm", "clear", CHROME_PKG], capture_output=True, timeout=5)

        # Cấp toàn bộ quyền cần thiết
        for perm in [
            "android.permission.INTERNET",
            "android.permission.ACCESS_NETWORK_STATE",
            "android.permission.READ_EXTERNAL_STORAGE",
            "android.permission.WRITE_EXTERNAL_STORAGE",
        ]:
            subprocess.run([ADB_BIN, "-s", device_id, "shell", "pm", "grant", CHROME_PKG, perm], capture_output=True, timeout=2)

        # Cấu hình file lệnh Chrome bỏ qua màn hình chào mừng (FRE)
        cmd_file_content = "chrome --disable-fre --no-first-run --no-default-browser-check --disable-popup-blocking"
        subprocess.run(
            [ADB_BIN, "-s", device_id, "shell", f"echo '{cmd_file_content}' > /data/local/tmp/chrome-command-line; chmod 755 /data/local/tmp/chrome-command-line"],
            capture_output=True,
            timeout=3
        )
    except Exception as e:
        print(f"⚠️ [Chrome Clean] Cảnh báo cấu hình Chrome: {e}")


def launch_chrome_url(device_id: str, d, url: str, wait_sec: int = 5):
    """Mở Chrome trực tiếp vào URL chỉ định và vượt qua dứt điểm màn hình First Run (FRE) nếu xuất hiện."""
    print(f"🌐 [{device_id}] Đang mở Chrome tới: {url}...")
    subprocess.run([
        ADB_BIN, "-s", device_id, "shell",
        "am", "start", "-n", "com.android.chrome/com.google.android.apps.chrome.Main", "-d", f"'{url}'"
    ], capture_output=True, timeout=5)

    # Chờ và vượt qua First Run Experience (Chào mừng bạn đến với Chrome)
    fre_cleared = False
    for step in range(15):
        time.sleep(1)
        cur = {}
        try:
            cur = d.app_current()
        except Exception:
            pass

        is_fre = (
            cur.get("activity") == "org.chromium.chrome.browser.firstrun.FirstRunActivity"
            or d(resourceId="com.android.chrome:id/signin_fre_dismiss_button").exists
            or d(text="Chào mừng bạn đến với Chrome").exists
            or d(text="Sử dụng mà không cần tài khoản").exists
        )

        if is_fre:
            print(f"👉 [{device_id}] Phát hiện màn hình chào mừng Chrome -> Bấm 'Sử dụng mà không cần tài khoản'...")
            btn_dismiss = d(resourceId="com.android.chrome:id/signin_fre_dismiss_button")
            if btn_dismiss.exists:
                btn_dismiss.click()
            elif d(text="Sử dụng mà không cần tài khoản").exists:
                d(text="Sử dụng mà không cần tài khoản").click()
            else:
                d.click(360, 1060)  # Tọa độ nút 'Sử dụng mà không cần tài khoản'
            time.sleep(2)
            fre_cleared = True
            continue

        # Vượt qua các popup kế tiếp nếu có: "Bật đồng bộ hóa?", "Không, cảm ơn", "Để sau"
        dismissed_sub = False
        for txt in ["Không, cảm ơn", "Chấp nhận & tiếp tục", "No thanks", "Use without an account", "Để sau"]:
            if d(text=txt).exists:
                print(f"👉 [{device_id}] Bấm bỏ qua thông báo Chrome: '{txt}'...")
                d(text=txt).click()
                time.sleep(1.5)
                dismissed_sub = True
                break
        if dismissed_sub:
            continue

        # Nếu đã ở Chrome Main và có thanh URL hoặc webview thì hoàn tất
        if cur.get("activity") == "com.google.android.apps.chrome.Main" or d(resourceId="com.android.chrome:id/url_bar").exists:
            break

    time.sleep(wait_sec)


def find_blue_button_center(screenshot_path: str) -> tuple[int, int] | None:
    """Quét ảnh chụp màn hình để tìm tọa độ trung tâm của nút bấm màu xanh dương chuẩn Meta/Instagram."""
    try:
        im = Image.open(screenshot_path)
        w, h = im.size
        blue_pixels = []
        for y in range(int(h * 0.4), int(h * 0.85), 3):
            for x in range(int(w * 0.15), int(w * 0.85), 10):
                c = im.getpixel((x, y))
                # Màu xanh Meta / Instagram: blue > 200, red < 50
                if c[2] > 195 and c[0] < 60:
                    blue_pixels.append((x, y))
        if blue_pixels:
            min_x = min(p[0] for p in blue_pixels)
            max_x = max(p[0] for p in blue_pixels)
            min_y = min(p[1] for p in blue_pixels)
            max_y = max(p[1] for p in blue_pixels)
            return ((min_x + max_x) // 2, (min_y + max_y) // 2)
    except Exception:
        pass
    return None


def run_single_reg_ig_to_fb(
    device_id: str,
    proxy_idx: int | None = None,
    pwd_mode: str = "random",
    custom_pwd: str = "MatKhau2026VN",
    mail_source: str = "auto",
    mail_domain: str = "all",
    appeal: bool = True
) -> bool:
    """
    Thực hiện 1 chu kỳ đăng ký tài khoản Instagram và tạo hồ sơ Facebook qua Meta Accounts Center.
    """
    print("\n" + "=" * 65)
    print(f"🚀 BẮT ĐẦU LUỒNG: TUT REG INSTAGRAM ➔ TẠO HỒ SƠ FACEBOOK (META) [{device_id}]")
    print("=" * 65)

    start_reg_time = time.time()
    device_id = resolve_live_device_id(device_id)

    # 1. Xoay IP Proxy dân cư
    try:
        current_ip = rotate_proxy_and_update_postern(device_id, proxy_idx=proxy_idx)
    except Exception as e:
        print(f"⚠️ [{device_id}] Lỗi xoay proxy: {e}")
        current_ip = "UNKNOWN_IP"

    # 2. Đổi sâu toàn bộ thông số phần cứng & làm sạch thiết bị
    randomize_full_device_identity(device_id, app_pkg="com.android.chrome")

    # 3. Chuẩn bị Chrome hoàn toàn sạch
    setup_chrome_clean_environment(device_id)

    # 4. Sinh thông tin cá nhân & lấy Email
    ho, name, raw_birth = prompt_profile()
    ho_clean = strip_accents(ho)
    name_clean = strip_accents(name)
    ho_ten = f"{ho_clean} {name_clean}"
    if hasattr(raw_birth, "strftime"):
        birth_date = raw_birth.strftime("%Y-%m-%d")
        birth_year = str(raw_birth.year)
        birth_month = f"{raw_birth.month:02d}"
        birth_day = f"{raw_birth.day:02d}"
    else:
        birth_date = str(raw_birth)
        birth_parts = birth_date.split("-")
        birth_year = birth_parts[0] if len(birth_parts) > 0 else "1995"
        birth_month = birth_parts[1] if len(birth_parts) > 1 else "04"
        birth_day = birth_parts[2] if len(birth_parts) > 2 else "12"

    if pwd_mode == "custom" and custom_pwd:
        matkhau = custom_pwd
    else:
        matkhau = generate_random_password(exclude_name=ho_ten)

    # Lấy Email: Ưu tiên Hotmail nếu chọn auto/hotmail
    from hotmail_otp import extract_clean_email, parse_hotmail_line
    email_info = {}
    if mail_source == "hotmail":
        hot_line = pop_hotmail_account()
        if not hot_line:
            print(f"❌ [{device_id}] File hotmail_list.txt đã hết tài khoản!")
            return False
        parsed_hm = parse_hotmail_line(hot_line)
        if not parsed_hm:
            print(f"❌ [{device_id}] Dòng Hotmail không hợp lệ!")
            return False
        email_info = {
            "source": "hotmail",
            "email": parsed_hm["email"],
            "raw_line": parsed_hm["normalized"],
            "refresh_token": parsed_hm["refresh_token"],
            "client_id": parsed_hm["client_id"],
        }
    elif mail_source == "freemail":
        email_info = create_tempmail_account(ho_clean, name_clean, domain=mail_domain)
        if not email_info:
            print(f"❌ [{device_id}] Không tạo được Tempmail API!")
            return False
    else: # auto
        hot_line = pop_hotmail_account()
        if hot_line:
            parsed_hm = parse_hotmail_line(hot_line)
            if parsed_hm:
                email_info = {
                    "source": "hotmail",
                    "email": parsed_hm["email"],
                    "raw_line": parsed_hm["normalized"],
                    "refresh_token": parsed_hm["refresh_token"],
                    "client_id": parsed_hm["client_id"],
                }
        if not email_info:
            email_info = create_tempmail_account(ho_clean, name_clean, domain=mail_domain)
            if not email_info:
                print(f"❌ [{device_id}] Không có Hotmail và không tạo được Tempmail!")
                return False

    if not email_info or not email_info.get("email"):
        print(f"❌ [{device_id}] Không thể khởi tạo email đăng ký!")
        return False

    email_addr = extract_clean_email(email_info.get("email")) or str(email_info.get("email")).strip()
    print(f"📋 Hồ sơ tạo tài khoản:")
    print(f"   👤 Họ & Tên: {ho_ten}")
    print(f"   🎂 Ngày sinh: {birth_date}")
    print(f"   📧 Email ({email_info.get('source')}): {email_addr}")
    print(f"   🔑 Mật khẩu: {matkhau}")

    # Kết nối UIAutomator2
    try:
        d = u2.connect(device_id)
    except Exception as e:
        print(f"❌ [{device_id}] Không thể kết nối uiautomator2: {e}")
        return False

    # 5. Mở trang đăng ký Instagram trên Chrome Mobile
    ig_signup_url = "https://www.instagram.com/accounts/emailsignup/"
    launch_chrome_url(device_id, d, ig_signup_url, wait_sec=6)

    # Chụp ảnh kiểm tra màn hình hiện tại
    outputs_dir = PROJECT_ROOT / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    temp_screen = outputs_dir / f"ig_screen_{device_id.replace(':', '_')}.png"
    d.screenshot(str(temp_screen))

    # 6. Bấm nút 'Đăng ký bằng email'
    print(f"🔎 [{device_id}] Đang phát hiện giao diện đăng ký Instagram...")
    switched_to_email = False
    for attempt in range(12):
        if d(text="Đăng ký bằng email").exists:
            print(f"👉 [{device_id}] Bấm nút 'Đăng ký bằng email' theo text...")
            d(text="Đăng ký bằng email").click()
            switched_to_email = True
            time.sleep(2)
            break
        btn = d(className="android.widget.Button", text="Đăng ký bằng email")
        if btn.exists:
            btn.click()
            switched_to_email = True
            time.sleep(2)
            break
        if d(text="Email của bạn là gì?").exists or d(textContains="Email").exists:
            switched_to_email = True
            break
        # Nếu đang ở trang nhập số di động mặc định của Instagram, bấm nút chuyển sang email (ở dưới)
        if d(textContains="Số di động").exists or d(textContains="số di động").exists:
            print(f"👉 [{device_id}] Đang ở trang số di động -> Bấm chuyển sang 'Đăng ký bằng email'...")
            d.click(360, 895)
            time.sleep(2)
            continue
        time.sleep(1.5)

    # Xác thực đã vào được form nhập Email thực sự chưa (tránh click mù / log ảo)
    has_email_form = False
    for _ in range(8):
        if d(className="android.widget.EditText").count > 0 or d(textContains="Email").exists or d(textContains="email").exists:
            has_email_form = True
            break
        time.sleep(1)

    if not has_email_form:
        print(f"❌ [{device_id}] Trang Instagram chưa tải xong hoặc bị chặn mạng! Hủy chu kỳ reg này để thử lại.")
        return False

    # 7. Nhập Email vào form
    print(f"✍️ [{device_id}] Đang nhập Email: {email_addr}...")
    edits = d(className="android.widget.EditText")
    if edits.count > 0:
        edits[0].set_text(email_addr)
    else:
        d.click(360, 430)
        d.send_keys(email_addr)
    time.sleep(1)

    # Bấm nút xanh "Tiếp"
    print(f"👉 [{device_id}] Bấm nút 'Tiếp' để gửi mã OTP...")
    btn = d(className="android.widget.Button", text="Tiếp")
    if btn.exists:
        btn.click()
    elif d(text="Tiếp").exists:
        d(text="Tiếp").click()
    else:
        d.click(360, 783)
    time.sleep(4)

    # Kiểm tra xem có bị lỗi chặn ngay khi bấm gửi không
    for err_txt in ["Không thể đăng ký", "Đã xảy ra lỗi", "Thử lại sau", "Hãy thử lại"]:
        if d(textContains=err_txt).exists:
            print(f"⚠️ [{device_id}] Instagram phản hồi lỗi: '{err_txt}'! Dừng chu kỳ này.")
            return False

    # 8. Đọc mã OTP từ Email và nhập xác nhận
    print(f"⏳ [{device_id}] Đang chờ mã OTP xác nhận từ Instagram gửi về {email_addr}...")
    otp_code, _ = wait_for_otp_and_uid(email_info, timeout=45)
    if not otp_code:
        # Nếu chưa nhận được OTP sau 45s, tự động bấm 'Tôi không nhận được mã' -> 'Gửi lại mã xác nhận'
        if d(text="Tôi không nhận được mã").exists:
            print(f"👉 [{device_id}] Chưa nhận được OTP sau 45s -> Bấm 'Gửi lại mã xác nhận'...")
            d(text="Tôi không nhận được mã").click()
            time.sleep(1.5)
            if d(text="Gửi lại mã xác nhận").exists:
                d(text="Gửi lại mã xác nhận").click()
            else:
                d.click(360, 627)
            time.sleep(3)
            otp_code, _ = wait_for_otp_and_uid(email_info, timeout=60)

    if not otp_code:
        print(f"❌ [{device_id}] Hết thời gian chờ OTP từ Email! Hủy chu kỳ reg này.")
        return False

    print(f"🎉 [{device_id}] Đã nhận mã OTP Instagram: [{otp_code}]! Đang nhập xác thực...")
    edits = d(className="android.widget.EditText")
    if edits.count > 0:
        edits[0].set_text(otp_code)
    else:
        d.click(360, 460)
        d.send_keys(otp_code)
    time.sleep(1)

    btn = d(className="android.widget.Button", text="Tiếp")
    if btn.exists:
        btn.click()
    else:
        d.click(360, 560)
    time.sleep(4)

    # 9. Điền thông tin cá nhân: Mật khẩu -> Ngày sinh -> Họ tên -> Username -> Đồng ý điều khoản
    print(f"✍️ [{device_id}] Đang hoàn tất các bước thông tin tài khoản trên Instagram...")
    ig_reg_done = False
    for step_try in range(25):
        # A. Màn hình "Tạo mật khẩu"
        if d(text="Tạo mật khẩu").exists or d(text="Mật khẩu").exists:
            print(f"👉 [{device_id}] Nhập mật khẩu: {matkhau}...")
            edits = d(className="android.widget.EditText")
            if edits.count > 0:
                edits[0].set_text(matkhau)
            time.sleep(1)
            btn = d(className="android.widget.Button", text="Tiếp")
            if btn.exists:
                btn.click()
            else:
                d.click(360, 536)
            time.sleep(3.5)
            continue

        # B. Màn hình "Ngày sinh của bạn là khi nào?"
        if d(text="Ngày sinh của bạn là khi nào?").exists or d(className="android.widget.Spinner").exists:
            print(f"👉 [{device_id}] Thiết lập ngày sinh: {birth_date}...")
            spinner = d(className="android.widget.Spinner")
            if spinner.exists:
                spinner.click()
            else:
                d.click(360, 680)
            time.sleep(1.5)

            # Bấm vào năm ở tiêu đề datepicker dialog
            current_year_txt = str(datetime.now().year)
            if d(text=current_year_txt).exists:
                d(text=current_year_txt).click()
                time.sleep(1)
                # Vuốt cuộn để chọn năm sinh cũ hơn
                for _ in range(5):
                    d.swipe(360, 400, 360, 900, 0.05)
                    time.sleep(0.2)
                # Tìm chọn năm < 2005
                for node in d(className="android.widget.TextView"):
                    t = node.info.get("text")
                    if t and t.isdigit() and int(t) < 2005:
                        node.click()
                        time.sleep(0.5)
                        break

            btn_set = d(text="ĐẶT")
            if btn_set.exists:
                btn_set.click()
            elif d(text="SET").exists:
                d(text="SET").click()
            elif d(text="OK").exists:
                d(text="OK").click()
            time.sleep(1.5)

            btn = d(className="android.widget.Button", text="Tiếp")
            if btn.exists:
                btn.click()
            else:
                d.click(360, 638)
            time.sleep(3.5)
            continue

        # C. Màn hình "Bạn tên gì?" ("Tên đầy đủ")
        if d(text="Bạn tên gì?").exists or d(text="Tên đầy đủ").exists:
            print(f"👉 [{device_id}] Nhập Họ và Tên: {ho_ten}...")
            edits = d(className="android.widget.EditText")
            if edits.count > 0:
                edits[0].set_text(ho_ten)
            time.sleep(1)
            btn = d(className="android.widget.Button", text="Tiếp")
            if btn.exists:
                btn.click()
            else:
                d.click(360, 503)
            time.sleep(3.5)
            continue

        # D. Màn hình "Tạo tên người dùng"
        if d(text="Tạo tên người dùng").exists:
            print(f"👉 [{device_id}] Xác nhận tên người dùng đã gợi ý...")
            btn = d(className="android.widget.Button", text="Tiếp")
            if btn.exists:
                btn.click()
            else:
                d.click(360, 580)
            time.sleep(4)
            continue

        # E. Màn hình "Tôi đồng ý" điều khoản Meta
        if d(text="Tôi đồng ý").exists or (d(text="Tiếp tục").exists and d(textContains="Điều khoản").exists):
            print(f"👉 [{device_id}] Bấm chấp thuận điều khoản Meta...")
            if d(text="Tôi đồng ý").exists:
                d(text="Tôi đồng ý").click()
            else:
                d(text="Tiếp tục").click()
            time.sleep(6)
            continue

        # F. Màn hình "Xác nhận bạn là người thật" (Captcha)
        if d(text="Xác nhận bạn là người thật").exists or d(text="Tiếp tục").exists:
            if d(text="Tiếp tục").exists:
                print(f"👉 [{device_id}] Bấm 'Tiếp tục' xác nhận người thật...")
                d(text="Tiếp tục").click()
                time.sleep(4)

        if d(text="Nhập mã từ hình ảnh").exists or d(text="Bạn không đọc được văn bản này?").exists:
            print(f"⚡ [{device_id}] Phát hiện Captcha hình ảnh Instagram -> Chụp và giải qua OMOCaptcha AI...")
            d.screenshot(str(temp_screen))
            try:
                img = Image.open(str(temp_screen))
                # Tọa độ ảnh Captcha chuẩn trên Instagram mobile: X: 40-680, Y: 480-680
                cropped = img.crop((40, 480, 680, 680))
                crop_path = outputs_dir / f"captcha_{device_id.replace(':', '_')}.png"
                cropped.save(str(crop_path))
                captcha_code = solve_image_captcha(crop_path)
                if captcha_code:
                    print(f"⚡ [{device_id}] OMOCaptcha giải thành công: [{captcha_code}] -> Nhập vào form...")
                    d.click(360, 860)
                    time.sleep(0.5)
                    subprocess.run([ADB_BIN, "-s", device_id, "shell", "input", "text", captcha_code], capture_output=True, timeout=3)
                    time.sleep(1)
                    btn = d(className="android.widget.Button", text="Tiếp")
                    if btn.exists:
                        btn.click()
                    else:
                        d.click(360, 1180)
                    time.sleep(5)
            except Exception as ce:
                print(f"⚠️ [{device_id}] Lỗi giải Captcha: {ce}")
            continue

        # G. Kiểm tra nếu hỏi số điện thoại
        if d(text="Nhập số di động của bạn").exists:
            print(f"⚠️ [{device_id}] Instagram yêu cầu nhập Số Điện Thoại để xác minh (Proxy/IP này cần 4G sạch hơn).")
            return False

        # H. Màn hình thêm ảnh đại diện / Bỏ qua
        if d(text="Thêm ảnh đại diện").exists or d(text="Bỏ qua").exists:
            print(f"👉 [{device_id}] Bấm 'Bỏ qua'...")
            safe_click(d(text="Bỏ qua")) or safe_click(d(description="Bỏ qua")) or safe_click(d(text="Skip"))
            time.sleep(3)
            ig_reg_done = True
            break

        # I. Đã vào trang chủ Instagram
        if d(text="Tìm kiếm").exists or d(text="Trang chủ").exists or d(description="Trang chủ").exists or d(text="Instagram").exists:
            print(f"✅ [{device_id}] Đăng ký tài khoản Instagram thành công!")
            ig_reg_done = True
            break

        time.sleep(2)

    if not ig_reg_done:
        print(f"❌ [{device_id}] Không hoàn tất được các bước tạo tài khoản Instagram (timeout)!")
        return False

    # Lưu ngay nick Instagram vừa tạo thành công để không bao giờ bị mất nick
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ig_uid = f"IG_{email_addr.split('@')[0]}"
    acc_line_ig = f"{ig_uid}|{matkhau}|{email_addr}|{ho_clean} {name_clean}|{birth_date}|OTP:{otp_code}|LIVE|{now_str}|{now_str}|LIVE (INSTAGRAM)\n"
    try:
        with open(ACC_FILE, "a", encoding="utf-8") as f:
            f.write(acc_line_ig)
        print(f"💾 [{device_id}] ĐÃ LƯU TÀI KHOẢN INSTAGRAM LIVE: {email_addr} | Pass: {matkhau} -> {ACC_FILE}")
    except Exception as e:
        print(f"⚠️ [{device_id}] Lỗi lưu nick Instagram: {e}")

    # 10. Truy cập Trung tâm tài khoản Meta để tạo hồ sơ Facebook
    print(f"\n🔗 [{device_id}] Đang mở Trung tâm tài khoản Meta (Accounts Center) để tạo Profile Facebook...")
    ac_url = "https://accountscenter.instagram.com/profiles/"
    launch_chrome_url(device_id, d, ac_url, wait_sec=5)

    # 10.1. Nếu đang ở Trang chủ của Accounts Center, bấm vào dòng 'trang cá nhân'
    print(f"👉 [{device_id}] Điều hướng vào danh sách Trang cá nhân...")
    for _ in range(8):
        if d(textContains="trang cá nhân").exists or d(textContains="Trang cá nhân").exists:
            print(f"👉 [{device_id}] Bấm vào mục 'Trang cá nhân' trên màn hình Accounts Center...")
            target = d(textContains="trang cá nhân")
            if not target.exists:
                target = d(textContains="Trang cá nhân")
            target.click()
            time.sleep(3)
            break
        elif d(text="Trang chủ").exists:
            print(f"👉 [{device_id}] Bấm vào thẻ tài khoản đầu tiên (Y ≈ 450)...")
            d.click(360, 450)
            time.sleep(3)
            break
        time.sleep(1)

    # 10.2. Bấm "Thêm tài khoản" hoặc "Tạo hồ sơ Facebook"
    print(f"👉 [{device_id}] Tìm mục 'Thêm tài khoản' / 'Tạo hồ sơ Facebook'...")
    fb_profile_created = False
    for step_try in range(10):
        d.screenshot(str(temp_screen))
        action_found = False
        for txt in [
            "Thêm tài khoản", "Tạo trang cá nhân", "Tạo hồ sơ", "Thêm trang cá nhân",
            "Tạo hồ sơ mới", "Thêm hồ sơ", "Tạo trang cá nhân Facebook",
            "Facebook", "Tiếp tục", "Có, hoàn tất thêm", "Hoàn tất"
        ]:
            if d(text=txt).exists or d(textContains=txt).exists:
                el = d(text=txt) if d(text=txt).exists else d(textContains=txt)
                print(f"👉 [{device_id}] Bấm: '{txt}' trong Trung tâm tài khoản Meta...")
                el.click()
                time.sleep(3)
                action_found = True
                fb_profile_created = True
                break

        if not action_found:
            btn_pos = find_blue_button_center(str(temp_screen))
            if btn_pos:
                d.click(btn_pos[0], btn_pos[1])
                time.sleep(2.5)

        time.sleep(1.5)

    # 11. Bóc tách UID Facebook tạo thành công
    print(f"🔍 [{device_id}] Đang bóc tách UID Facebook mới sinh...")
    final_uid = "NO_UID"
    if email_info.get("source") == "hotmail":
        try:
            reader = HotmailOTPReader(email_addr, email_info.get("refresh_token", ""), email_info.get("client_id", "0000000040170455"))
            fb_uid = reader.fetch_uid_from_welcome_email()
            if fb_uid:
                final_uid = fb_uid
        except Exception:
            pass

    if final_uid == "NO_UID":
        print(f"ℹ️ [{device_id}] Chưa bóc tách được UID Facebook riêng. Tài khoản Instagram đã được lưu an toàn!")
        return True

    # 12. Ghi nhận tài khoản vào registered_accounts.txt
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    account_status = "LIVE"
    appeal_status = "LIVE (IG-SYNC)"
    ig_user = email_addr.split('@')[0]
    acc_line = f"{final_uid}|{matkhau}|{email_addr}|{ho_clean} {name_clean}|{birth_date}|OTP:{otp_code}|{account_status}|{now_str}|{now_str}|{appeal_status}|IG_{ig_user}\n"

    try:
        with open(ACC_FILE, "a", encoding="utf-8") as f:
            f.write(acc_line)
    except Exception as e:
        print(f"⚠️ [{device_id}] Lỗi ghi file registered_accounts.txt: {e}")

    duration = time.time() - start_reg_time
    print("\n" + "=" * 65)
    print(f"🎉 REG THÀNH CÔNG NICK FACEBOOK QUA INSTAGRAM (TUT META SIÊU SẠCH)!")
    print(f"⏱️ Thời gian thực hiện: {duration:.1f}s")
    print(f"🆔 UID Facebook: {final_uid}")
    print(f"🔑 Mật khẩu: {matkhau}")
    print(f"📧 Email: {email_addr}")
    print(f"👤 Họ tên: {ho_ten} | Ngày sinh: {birth_date}")
    print(f"🟢 Trạng thái: {account_status} ({appeal_status}) - 100% Không bị Checkpoint 282!")
    print(f"💾 Đã lưu vào {ACC_FILE}")
    print("=" * 65 + "\n")

    return True


def run_full_pipeline(
    device_id: str,
    loops: int = 0,
    proxy_idx: int | None = None,
    pwd_mode: str = "random",
    custom_pwd: str = "MatKhau2026VN",
    mail_source: str = "auto",
    mail_domain: str = "all",
    appeal: bool = True
):
    """Vòng lặp chạy liên tục theo số lượng nick yêu cầu hoặc vô hạn."""
    is_infinite = (loops == 0)
    print("=" * 65)
    print("🔥 KHỞI ĐỘNG HỆ THỐNG: REG QUA INSTAGRAM ➔ TẠO HỒ SƠ FACEBOOK (META)")
    print(f"⚙️ Chế độ: {'CHẠY LIÊN TỤC VÔ HẠN (Muốn dừng thì đóng cửa sổ)' if is_infinite else f'Tạo {loops} nick'}")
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
            ok = run_single_reg_ig_to_fb(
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
            print(f"\n⚠️ Lỗi luồng Instagram-Meta trên máy ảo [{device_id}] trong vòng #{idx}: {ex}")
            print(f"🔄 Đang dọn dẹp và chuẩn bị cho vòng tiếp theo...")
            time.sleep(3)

        print(f"⏳ Hoàn tất vòng #{idx}! Nghỉ 3 giây chuyển sang nick tiếp theo...")
        time.sleep(3)

    print("\n" + "=" * 65)
    print(f"🎉 KẾT THÚC ĐỢT CHẠY! Tổng hoàn tất: {succ_cnt}/{loops} nick.")
    print("=" * 65)


if __name__ == "__main__":
    import argparse
    import base64
    parser = argparse.ArgumentParser(description="Full Pipeline: Auto Reg Instagram -> Sync Facebook via Meta Accounts Center")
    parser.add_argument("device_pos", nargs="?", default=None, help="ADB Device ID (positional)")
    parser.add_argument("--device", default=None, help="ADB Device ID (--device)")
    parser.add_argument("--loops", type=int, nargs="?", const=0, default=0, help="Số lượng nick cần tạo (0 = Chạy liên tục vô hạn)")
    parser.add_argument("--appeal", dest="appeal", action="store_true", default=True, help="Bật cờ kháng")
    parser.add_argument("--no-appeal", dest="appeal", action="store_false", help="Tắt cờ kháng")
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
