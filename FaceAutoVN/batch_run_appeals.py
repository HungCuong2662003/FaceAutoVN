# -*- coding: utf-8 -*-
"""
Script chạy tự động kháng 282 hàng loạt cho các tài khoản Facebook Lite trên LDPlayer.
- Tự động xoay IP Proxy dân cư trước mỗi nick qua KiotProxy & Postern VPN.
- Tự động xử lý popup 'Save login info?' (bấm Lưu/OK) và Google Smart Lock.
- Sử dụng OMOCaptcha AI để giải captcha tức thì (~1.2s).
- Tự động nộp selfie và theo dõi trạng thái Meta.
"""

import os
import sys
import time
import secrets
import subprocess
from pathlib import Path
import requests
import uiautomator2 as u2

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
ACC_FILE = PROJECT_ROOT / "registered_accounts.txt"
ADB_PATH = Path(r"D:\LDPlayer\LDPlayer9\adb.exe")
os.environ["ADBUTILS_ADB_PATH"] = str(ADB_PATH)
if not ADB_PATH.exists():
    ADB_PATH = PROJECT_ROOT / "scrcpy-win64-v3.3.1" / "adb.exe"

sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src" / "faceautovn"))
from reg_fb_lite import get_resolved_proxy
from khang_282 import auto_khang_282, handle_save_login_and_popups


def rotate_proxy_and_update_postern(device_id: str = "127.0.0.1:5555", proxy_idx: int = None) -> str:
    """
    Tự động xoay IP Proxy mới từ KiotProxy và nạp vào Postern VPN trên LDPlayer.
    Không bao giờ treo luồng: dùng Thread watchdog, ADB keyevent thay vì u2.press,
    và tự động tắt Postern VPN nếu Proxy bị lỗi/hết hạn để giữ kết nối Internet.
    """
    import threading
    adb_bin = str(ADB_PATH)
    os.environ["ADBUTILS_ADB_PATH"] = adb_bin

    # Ưu tiên tuyệt đối định dạng TCP 127.0.0.1:555x
    alias_to_tcp = {
        "emulator-5554": "127.0.0.1:5555",
        "emulator-5556": "127.0.0.1:5557",
        "emulator-5558": "127.0.0.1:5559",
    }
    if device_id in alias_to_tcp:
        device_id = alias_to_tcp[device_id]

    try:
        out = subprocess.run([adb_bin, "devices"], capture_output=True, text=True, timeout=3).stdout or ""
        online = [l.split()[0] for l in out.strip().splitlines()[1:] if len(l.split()) >= 2 and l.split()[1] == "device"]
        if ":" in device_id and device_id not in online:
            subprocess.run([adb_bin, "connect", device_id], capture_output=True, timeout=3)
            time.sleep(0.5)
    except Exception:
        pass

    print(f"🔄 Kiểm tra và tiến hành xoay IP Proxy cho thiết bị [{device_id}]...")

    px = get_resolved_proxy(device_id, proxy_idx=proxy_idx)
    if not px or ":" not in px:
        print(f"⚠️ [{device_id}] Không lấy được Proxy mới (Key có thể đã hết hạn hoặc chưa cấu hình).")
        print("👉 Đang tạm tắt Postern VPN để đảm bảo máy ảo có kết nối Internet trực tiếp...")
        subprocess.run([adb_bin, "-s", device_id, "shell", "am", "force-stop", "com.tunnelworkshop.postern"], capture_output=True, timeout=2)
        subprocess.run([adb_bin, "-s", device_id, "shell", "settings", "put", "global", "http_proxy", ":0"], capture_output=True, timeout=2)
        return ""

    px_parts = [x.strip() for x in px.strip().split(":")]
    host = px_parts[0]
    port = px_parts[1] if len(px_parts) > 1 else "8080"
    user = px_parts[2] if len(px_parts) >= 4 else ""
    pwd = px_parts[3] if len(px_parts) >= 4 else ""
    print(f"👉 Proxy mới nhận được: {host}:{port}" + (f" (Auth: {user})" if user else ""))

    def _do_config_postern():
        for attempt in range(1, 3):
            try:
                d = u2.connect(device_id)
                d.app_stop("com.tunnelworkshop.postern")
                time.sleep(0.4)
                d.app_start("com.tunnelworkshop.postern")
                time.sleep(1.2)

                # 1. Điều hướng vào màn hình danh sách Proxy
                is_proxy_list = d(text="Add Proxy").exists or d.xpath("//*[contains(@text, 'Add Proxy')]").exists
                if not is_proxy_list:
                    if d(text="Proxy").exists:
                        d(text="Proxy").click()
                    else:
                        d.click(30, 95)
                        time.sleep(0.5)
                        if d(text="Proxy").exists:
                            d(text="Proxy").click()
                    time.sleep(0.8)

                # 2. Bấm vào cấu hình Proxy1 hoặc Add Proxy
                if d.xpath("//*[contains(@text, 'Proxy1')]").exists:
                    d.xpath("//*[contains(@text, 'Proxy1')]").click()
                elif d.xpath("//*[contains(@text, 'HTTPS')]").exists:
                    d.xpath("//*[contains(@text, 'HTTPS')]").click()
                elif d.xpath("//*[contains(@text, 'Add Proxy')]").exists:
                    d.xpath("//*[contains(@text, 'Add Proxy')]").click()
                else:
                    d.click(200, 200)
                time.sleep(0.8)

                # 3. Điền Host và Port
                edits = d(className="android.widget.EditText")
                if edits.count >= 3:
                    if edits[0].get_text() == "":
                        edits[0].set_text("Proxy1")
                        time.sleep(0.1)
                    edits[1].click()
                    time.sleep(0.1)
                    edits[1].clear_text()
                    time.sleep(0.1)
                    edits[1].set_text(host)
                    time.sleep(0.1)

                    edits[2].click()
                    time.sleep(0.1)
                    edits[2].clear_text()
                    time.sleep(0.1)
                    edits[2].set_text(str(port))
                    time.sleep(0.1)

                    if edits.count >= 5:
                        if user and pwd:
                            edits[3].click()
                            time.sleep(0.1)
                            edits[3].clear_text()
                            time.sleep(0.1)
                            edits[3].set_text(user)
                            time.sleep(0.1)

                            edits[4].click()
                            time.sleep(0.1)
                            edits[4].clear_text()
                            time.sleep(0.1)
                            edits[4].set_text(pwd)
                            time.sleep(0.1)
                        else:
                            edits[3].clear_text()
                            edits[4].clear_text()

                    # Ẩn bàn phím qua adb keyevent
                    subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "111"], capture_output=True, timeout=1)
                    time.sleep(0.3)

                    btn_save = d(text="Save") or d.xpath("//*[contains(@text, 'Save')]")
                    if btn_save.exists:
                        btn_save.click()
                    time.sleep(1.0)
                    print(f"✅ Đã nạp thành công Proxy mới vào Postern: {host}:{port}")

                # 4. Khởi động lại VPN để chắc chắn ăn IP mới
                d.click(30, 95)
                time.sleep(0.5)
                if d(text="VPN Off").exists:
                    d(text="VPN Off").click()
                    time.sleep(0.8)
                    d.click(30, 95)
                    time.sleep(0.5)

                if d(text="VPN On").exists:
                    subprocess.run([adb_bin, "-s", device_id, "shell", "input", "tap", "240", "857"], capture_output=True, timeout=2)
                    time.sleep(1.2)
                    print("✅ Đã kích hoạt VPN On!")
                else:
                    subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "4"], capture_output=True, timeout=1)

                # Ẩn Postern về Home
                subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "3"], capture_output=True, timeout=2)
                return True
            except Exception as ex:
                if attempt == 1:
                    time.sleep(1.5)
                    continue
                print(f"⚠️ Lưu ý cấu hình Postern: {ex}")
                subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "3"], capture_output=True, timeout=2)
                return False
        return False

    # Chạy cấu hình Postern trong Thread với timeout 20s tuyệt đối chống treo
    cfg_thread = threading.Thread(target=_do_config_postern, daemon=True)
    cfg_thread.start()
    cfg_thread.join(timeout=20)
    if cfg_thread.is_alive():
        print(f"⚠️ [{device_id}] Cấu hình Postern vượt quá 20s -> Tự động bỏ qua để luồng tiếp tục chạy.")
        subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "3"], capture_output=True, timeout=2)

    # Kiểm tra IP thực tế qua curl/wget (timeout 6s)
    try:
        cmd = [adb_bin, "-s", device_id, "shell", "curl", "-s", "-m", "5", "http://api.ipify.org"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=7)
        curr_ip = (r.stdout or "").strip()
        if curr_ip:
            print(f"🌐 [IP XOAY THÀNH CÔNG] LDPlayer [{device_id}] đang hoạt động với IP: {curr_ip}")
            return curr_ip
    except Exception:
        pass

    return px

def login_and_appeal(acc: dict, device_id: str = "127.0.0.1:5555") -> str:
    email = acc.get("email", "")
    password = acc.get("password", "")
    fullname = acc.get("fullname", "")

    print(f"\n{'='*60}")
    print(f"🚀 BẮT ĐẦU XỬ LÝ KHÁNG NICK: {email} | {fullname}")
    print(f"{'='*60}")

    adb_bin = str(ADB_PATH)

    # 1. Tự động xoay IP Proxy trước mỗi nick
    rotate_proxy_and_update_postern(device_id)

    # 2. Random Android ID để chống liên kết thiết bị và cấp quyền cần thiết
    try:
        new_aid = secrets.token_hex(8)
        subprocess.run([adb_bin, "-s", device_id, "shell", "settings", "put", "secure", "android_id", new_aid],
                       capture_output=True, timeout=5)
        subprocess.run([adb_bin, "-s", device_id, "shell", "settings", "delete", "secure", "autofill_service"],
                       capture_output=True, timeout=5)
        for perm in ["android.permission.READ_EXTERNAL_STORAGE", "android.permission.WRITE_EXTERNAL_STORAGE", "android.permission.CAMERA"]:
            subprocess.run([adb_bin, "-s", device_id, "shell", "pm", "grant", "com.facebook.lite", perm],
                           capture_output=True, timeout=5)
    except Exception:
        pass

    d = u2.connect(device_id)

    # 3. Xóa data và khởi động lại FB Lite
    print("🧹 Dọn dẹp dữ liệu Facebook Lite...")
    d.app_clear("com.facebook.lite")
    time.sleep(1)
    d.app_start("com.facebook.lite")
    time.sleep(3)

    # 4. Đợi màn hình đăng nhập sẵn sàng và dẹp popups
    print("⏳ Chờ màn hình đăng nhập sẵn sàng...")
    for _ in range(12):
        handle_save_login_and_popups(d)
        if d(description="Hủy").exists:
            d(description="Hủy").click()
            time.sleep(0.4)
        elif d(text="Hủy").exists:
            d(text="Hủy").click()
            time.sleep(0.4)
        elif d(resourceId="com.google.android.gms:id/cancel").exists:
            d(resourceId="com.google.android.gms:id/cancel").click()
            time.sleep(0.4)
        elif d(textContains="Chọn tài khoản").exists or d(textContains="sử dụng Lite").exists or d(textContains="Mật khẩu đã lưu").exists:
            d.press("back")
            time.sleep(0.6)

        if d(className="android.widget.EditText").count >= 2 or (d(text="Đăng nhập").exists and d(text="Tạo tài khoản mới").exists):
            break
        elif d(text="Chọn ngôn ngữ").exists and d(text="Tiếng Việt").exists:
            print("🌐 Chọn Tiếng Việt...")
            d(text="Tiếng Việt").click()
            time.sleep(1.5)
        time.sleep(0.8)
    else:
        print("⚠️ FB Lite chưa vào được màn hình đăng nhập (có thể kẹt splash dots) -> Khởi động lại FB Lite...")
        try:
            subprocess.run([adb_bin, "-s", device_id, "shell", "am", "force-stop", "com.facebook.lite"], capture_output=True, timeout=3)
            time.sleep(1)
            subprocess.run([adb_bin, "-s", device_id, "shell", "am", "start", "-n", "com.facebook.lite/.MainActivity"], capture_output=True, timeout=3)
            time.sleep(2)
        except Exception:
            pass

    # 5. Nhập Email & Mật khẩu
    handle_save_login_and_popups(d)
    if d(className="android.widget.EditText").count < 2 and (d(description="Hủy").exists or d(textContains="Chọn tài khoản").exists):
        d.press("back")
        time.sleep(0.5)

    inputs = d(className="android.widget.EditText")
    print(f"✍️ Điền Email: {email}...")
    if inputs.count >= 2:
        inputs[0].click()
        time.sleep(0.2)
        try:
            inputs[0].clear_text()
        except Exception:
            pass
        inputs[0].set_text(email)
        time.sleep(0.3)

        inputs[1].click()
        time.sleep(0.2)
        try:
            inputs[1].clear_text()
        except Exception:
            pass
        inputs[1].set_text(password)
        time.sleep(0.3)
    else:
        if d(text="Số di động hoặc email").exists:
            d(text="Số di động hoặc email").click()
        else:
            d.click(324, 525)
        time.sleep(0.3)
        d.send_keys(email)
        time.sleep(0.3)
        if d(text="Mật khẩu").exists:
            d(text="Mật khẩu").click()
        else:
            d.click(324, 669)
        time.sleep(0.3)
        d.send_keys(password)
        time.sleep(0.3)

    time.sleep(0.5)
    # Đóng bàn phím ảo trước khi bấm nút
    d.press("back")
    time.sleep(0.5)

    print("👉 Bấm Đăng nhập...")
    if d(text="Đăng nhập").exists:
        d(text="Đăng nhập").click()
    elif d(text="Log In").exists:
        d(text="Log In").click()
    else:
        d.click(360, 780)

    print("⏳ Đợi phản hồi từ Facebook...")
    # 6. Kiểm tra các màn hình phản hồi (Save login info, Sai pass, Action Block, 282)
    for _ in range(12):
        # Tự động bấm Lưu/OK nếu hỏi Save login info
        handle_save_login_and_popups(d)

        xml2 = d.dump_hierarchy().lower()
        if any(k in xml2 for k in ["không thể sử dụng tính năng này", "bảo vệ cộng đồng", "giới hạn tần suất"]):
            print("⚠️ Bị Facebook giới hạn tần suất đăng nhập (Action Block trên IP). Tiến hành đổi Proxy...")
            btn_ok = d(text="OK")
            if btn_ok.exists:
                btn_ok.click()
            else:
                d.click(586, 663)
            time.sleep(1)
            rotate_proxy_and_update_postern(device_id)
            return "IP_BLOCKED"

        # Kiểm tra lỗi sai mật khẩu hoặc thông tin đăng nhập không hợp lệ
        is_wrong_pwd = any(k in xml2 for k in [
            "mật khẩu bạn đã nhập không chính xác",
            "sai thông tin đăng nhập",
            "không chính xác",
            "không hợp lệ",
            "sai mật khẩu",
            "incorrect password",
            "wrong password",
            "nhập mật khẩu hiện tại",
            "tài khoản meta"
        ])
        if is_wrong_pwd:
            # Nếu mật khẩu có chứa ký tự shell # hoặc $, thử giải cứu bằng tiền tố trước dấu
            if "#" in password or "$" in password:
                prefix_pwd = password.split("#")[0].split("$")[0]
                if len(prefix_pwd) >= 6:
                    print(f"🔧 Thử cứu mật khẩu bằng tiền tố trước dấu shell: '{prefix_pwd}'...")
                    if d(text="OK").exists:
                        d(text="OK").click()
                    elif d(text="Thử lại").exists:
                        d(text="Thử lại").click()
                    else:
                        d.press("back")
                    time.sleep(1)

                    inputs = d(className="android.widget.EditText")
                    if inputs.count >= 2:
                        inputs[1].click()
                        time.sleep(0.2)
                        inputs[1].clear_text()
                        time.sleep(0.1)
                        inputs[1].set_text(prefix_pwd)
                    else:
                        d.click(324, 669)
                        d.send_keys(prefix_pwd)
                    time.sleep(0.3)
                    d.press("back")
                    time.sleep(0.3)
                    if d(text="Đăng nhập").exists:
                        d(text="Đăng nhập").click()
                    else:
                        d.click(360, 780)
                    time.sleep(3)

                    xml_retry = d.dump_hierarchy().lower()
                    if not any(k in xml_retry for k in ["không chính xác", "sai thông tin", "không hợp lệ"]):
                        print(f"🎉 Cứu mật khẩu thành công! Mật khẩu chuẩn là '{prefix_pwd}'")
                        acc["password"] = prefix_pwd
                        xml2 = xml_retry
                    else:
                        print("❌ Mật khẩu tài khoản không đúng (Mật khẩu không chính xác)!")
                        return "SAI_PASS"
                else:
                    print("❌ Mật khẩu tài khoản không đúng (Mật khẩu không chính xác)!")
                    return "SAI_PASS"
            else:
                print("❌ Mật khẩu tài khoản không đúng (Mật khẩu không chính xác)!")
                return "SAI_PASS"

        if "you submitted an appeal" in xml2 or "đã gửi kháng nghị" in xml2:
            print("🎉 Tài khoản này đã nộp kháng nghị trước đó thành công!")
            return "SUCCESS"

        # Kiểm tra Checkpoint 2FA (Phê duyệt đăng nhập trên thiết bị khác)
        if any(k in xml2 for k in [
            "kiểm tra thông báo trên thiết bị khác", "phê duyệt lượt đăng nhập",
            "phê duyệt bằng thiết bị khác", "yêu cầu mã", "two-factor",
            "phê duyệt để tiếp tục", "chúng tôi đã gửi thông báo đến"
        ]):
            print("⚠️ Tài khoản yêu cầu phê duyệt bảo mật 2FA (Checkpoint 2FA)!")
            return "CHECKPOINT_2FA"

        if any(k in xml2 for k in ["confirm you're human", "enter the text", "upload a verification selfie", "người thật", "tải lên hình ảnh", "hãy nhập các ký tự", "nhập ký tự", "takes about 30 seconds"]):
            print("👉 Đã vào luồng xác minh 282!")
            break
        time.sleep(1)

    # 6.5 Guard: Nếu vẫn đang ở màn hình Đăng nhập (chưa vào được tài khoản hoặc sai thông tin)
    is_still_login_screen = (d(text="Đăng nhập").exists or d(text="Log In").exists) and (
        d(text="Tạo tài khoản mới").exists or d(text="Số di động hoặc email").exists
    )
    if is_still_login_screen:
        print("⚠️ Vẫn đang ở màn hình Đăng nhập, kiểm tra thông báo lỗi...")
        xml_err = d.dump_hierarchy().lower()
        if any(k in xml_err for k in ["sai thông tin", "không hợp lệ", "không chính xác", "sai mật khẩu"]):
            btn_ok = d(text="OK") or d(text="Ok")
            if btn_ok.exists:
                btn_ok.click()
            return "SAI_PASS"
        return "FAIL"

    # 7. Gọi module auto_khang_282 tự động giải Captcha bằng OMOCaptcha AI và Upload Selfie
    res = auto_khang_282(device_id=device_id, timeout=120)
    if res == "SAI_PASS":
        return "SAI_PASS"
    return "SUCCESS" if res is True else "FAIL"


def run_batch_appeals(device_id: str = "127.0.0.1:5555", limit: int = 0):
    if not ACC_FILE.exists():
        print(f"❌ Không tìm thấy file {ACC_FILE}")
        return

    lines = ACC_FILE.read_text(encoding="utf-8").splitlines()
    accounts = []
    for line in lines:
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        uid = parts[0] if len(parts) > 0 else "NO_UID"
        password = parts[1] if len(parts) > 1 else ""
        email = parts[2] if len(parts) > 2 else ""
        fullname = parts[3] if len(parts) > 3 else ""
        dob = parts[4] if len(parts) > 4 else ""
        otp = parts[5].replace("OTP:", "") if len(parts) > 5 else ""
        status = parts[6].upper() if len(parts) > 6 else "UNKNOWN"
        reg_date = parts[7] if len(parts) > 7 else ""
        last_check = parts[8] if len(parts) > 8 else ""
        appeal_status = parts[9] if len(parts) > 9 and parts[9] else ""
        if not appeal_status:
            appeal_status = "N/A - LIVE" if status == "LIVE" else "CHƯA KHÁNG"

        accounts.append({
            "uid": uid,
            "password": password,
            "email": email,
            "fullname": fullname,
            "dob": dob,
            "otp": otp,
            "status": status,
            "reg_date": reg_date,
            "last_check": last_check,
            "appeal_status": appeal_status,
        })

    # Lọc danh sách nick cần kháng (Ưu tiên Hotmail chưa kháng)
    need_appeal = [
        acc for acc in accounts
        if "CHƯA KHÁNG" in acc.get("appeal_status", "").upper() and "@hotmail.com" in acc.get("email", "").lower()
    ]
    if not need_appeal:
        need_appeal = [acc for acc in accounts if "CHƯA KHÁNG" in acc.get("appeal_status", "").upper()]

    if limit > 0:
        need_appeal = need_appeal[:limit]

    print(f"\n📋 Tổng số tài khoản: {len(accounts)}")
    print(f"🎯 Số tài khoản cần chạy Kháng 282: {len(need_appeal)}")

    if not need_appeal:
        print("🎉 Toàn bộ tài khoản đã được kháng hoặc đang LIVE!")
        return

    success_cnt = 0
    fail_cnt = 0

    for idx, acc in enumerate(need_appeal, start=1):
        print(f"\n▶️ [{idx}/{len(need_appeal)}] Bắt đầu xử lý: {acc['email']}")
        res = login_and_appeal(acc, device_id=device_id)

        # Nếu bị giới hạn IP, đổi IP và thử lại 1 lần
        if res == "IP_BLOCKED":
            print(f"🔄 Đổi IP và thử lại nick {acc['email']}...")
            time.sleep(3)
            res = login_and_appeal(acc, device_id=device_id)

        # Cập nhật kết quả
        target_email = acc["email"]
        for a in accounts:
            if a["email"] == target_email:
                if res == "SUCCESS":
                    a["appeal_status"] = "ĐÃ KHÁNG"
                    success_cnt += 1
                elif res == "SAI_PASS":
                    a["appeal_status"] = "SAI PASS"
                    fail_cnt += 1
                else:
                    a["appeal_status"] = "KHÁNG THẤT BẠI"
                    fail_cnt += 1
                break

        # Lưu ngay vào file
        new_lines = []
        for a in accounts:
            otp_str = f"OTP:{a['otp']}" if a.get("otp") else "OTP:"
            new_lines.append("|".join([
                a.get("uid", "NO_UID"),
                a.get("password", ""),
                a.get("email", ""),
                a.get("fullname", ""),
                a.get("dob", ""),
                otp_str,
                a.get("status", "UNKNOWN"),
                a.get("reg_date", ""),
                a.get("last_check", ""),
                a.get("appeal_status", "CHƯA KHÁNG"),
            ]))
        ACC_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        print(f"💾 Đã lưu kết quả tài khoản {target_email} vào {ACC_FILE.name}")
        time.sleep(3)

    print(f"\n{'='*60}")
    print(f"🎉 HOÀN TẤT ĐỢT KHÁNG! Thành công: {success_cnt} | Thất bại: {fail_cnt}")
    print(f"{'='*60}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Auto Batch Kháng 282")
    parser.add_argument("--device", default="127.0.0.1:5555", help="ADB Device ID")
    parser.add_argument("--limit", type=int, default=0, help="Số lượng nick cần chạy (0 = tất cả)")
    args = parser.parse_args()

    run_batch_appeals(args.device, limit=args.limit)
