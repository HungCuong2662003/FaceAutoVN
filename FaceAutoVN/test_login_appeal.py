# -*- coding: utf-8 -*-
import sys
import time
import subprocess
from pathlib import Path
import uiautomator2 as u2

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
from ldplayer_paths import find_adb_path

ADB_PATH = find_adb_path(PROJECT_ROOT)

def login_account(email: str, password: str, device_id: str = "127.0.0.1:5555"):
    print(f"\n🔐 Đăng nhập tài khoản: {email}")
    d = u2.connect(device_id)
    
    # Dọn dẹp data và khởi động lại FB Lite
    d.app_clear("com.facebook.lite")
    time.sleep(1)
    d.app_start("com.facebook.lite")
    time.sleep(3)
    
    # Kiểm tra màn hình chọn ngôn ngữ (nếu có)
    xml = d.dump_hierarchy().lower()
    if "tiếng việt" in xml or "english" in xml:
        print("🌐 Chọn English...")
        # Thường English ở hàng 2: click 360, 680
        if d(text="English").exists:
            d(text="English").click()
        else:
            d.click(360, 680)
        time.sleep(2)
        xml = d.dump_hierarchy().lower()

    # Nhập email và password
    inputs = d(className="android.widget.EditText")
    if inputs.count >= 2:
        print("✍️ Điền Email và Password...")
        inputs[0].set_text(email)
        time.sleep(0.5)
        inputs[1].set_text(password)
        time.sleep(0.5)
        
        # Bấm Log In
        if d(text="Log In").exists:
            d(text="Log In").click()
        elif d(text="Đăng nhập").exists:
            d(text="Đăng nhập").click()
        else:
            d.click(360, 540)
    else:
        print("⚠️ Không tìm thấy ô nhập form, thử click toạ độ...")
        d.click(360, 385)
        time.sleep(0.3)
        subprocess.run([str(ADB_PATH), "-s", device_id, "shell", "input", "text", email])
        d.click(360, 455)
        time.sleep(0.3)
        subprocess.run([str(ADB_PATH), "-s", device_id, "shell", "input", "text", password])
        d.click(360, 540)

    print("⏳ Đợi phản hồi đăng nhập...")
    time.sleep(5)
    
    # Xử lý Save login info nếu có
    for _ in range(5):
        xml2 = d.dump_hierarchy().lower()
        if "save your login info" in xml2 or "save login info" in xml2 or "lưu thông tin" in xml2:
            print("👉 Bấm OK lưu thông tin (532, 1124)...")
            d.click(532, 1124)
            time.sleep(3)
            break
        elif "not now" in xml2 or "lúc khác" in xml2:
            print("👉 Bấm Not now (188, 1124)...")
            d.click(188, 1124)
            time.sleep(3)
            break
        time.sleep(1)

if __name__ == "__main__":
    login_account("lubinskywrona3297@hotmail.com", "MatKhau@2026VN#")
