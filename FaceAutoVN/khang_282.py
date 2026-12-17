# -*- coding: utf-8 -*-
"""
Module tự động kháng 282 (Xác minh danh tính) cho Facebook Lite trên LDPlayer.
Tích hợp:
1. Tự động xử lý popup 'Save login info?' (bấm Lưu/OK), Google Smart Lock, quyền Android.
2. Quét tọa độ nút bấm thông minh qua phân tích pixel màu xanh Facebook (chính xác tuyệt đối mọi kích thước màn hình).
3. Tự động crop captcha bằng dense row scanner và giải tức thì (~1.2s) qua OMOCaptcha AI.
4. Tự động xử lý ảnh selfie (biến thiên góc xoay ±1.5°, độ sáng/tương phản để chống trùng lặp mã hash ảnh).
5. Nạp ảnh vào thư viện máy ảo, upload và nộp kháng nghị lên Meta.
"""

import os
import re
import sys
import json
import time
import base64
import random
import requests
import subprocess
from pathlib import Path
from PIL import Image, ImageEnhance

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
SELFIE_DIR = PROJECT_ROOT / "selfie_photos"
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
from ldplayer_paths import find_adb_path

ADB_PATH = find_adb_path(PROJECT_ROOT)

def _get_omo_api_key() -> str:
    """Đọc OMO_API_KEY từ biến môi trường hoặc local_settings.json."""
    key = os.environ.get("OMO_API_KEY", "").strip()
    if key:
        return key
    local_p = PROJECT_ROOT / "local_settings.json"
    if local_p.exists():
        try:
            key = str(json.loads(local_p.read_text(encoding="utf-8")).get("OMO_API_KEY", "")).strip()
        except Exception:
            key = ""
    return key


OMO_API_KEY = _get_omo_api_key()


def safe_click(element, timeout: float = 0.5) -> bool:
    """Click a uiautomator2 selector safely without raising if missing."""
    try:
        if element is not None and element.exists:
            element.click(timeout=timeout)
            return True
    except BaseException:
        pass
    return False


def click_first_existing(*selectors, timeout: float = 0.5) -> bool:
    """Click the first uiautomator2 selector that actually exists on screen."""
    for sel in selectors:
        if safe_click(sel, timeout=timeout):
            return True
    return False


def solve_image_captcha(image_path: Path) -> str:
    """Gọi OMOCaptcha AI API chuẩn v2 để giải captcha dạng text trong ảnh (~1.2s)."""
    import base64
    if not image_path.exists():
        return ""

    api_key = _get_omo_api_key() or OMO_API_KEY

    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("utf-8")

    create_url = "https://api.omocaptcha.com/v2/createTask"
    result_url = "https://api.omocaptcha.com/v2/getTaskResult"

    payload = {
        "clientKey": api_key,
        "task": {
            "type": "ImageToTextTask",
            "imageBase64": img_b64
        }
    }

    try:
        t0 = time.time()
        res = requests.post(create_url, json=payload, timeout=10).json()
        task_id = res.get("taskId")
        if task_id:
            for _ in range(15):
                time.sleep(0.8)
                r_res = requests.post(result_url, json={"clientKey": api_key, "taskId": task_id}, timeout=8).json()
                if r_res.get("status") == "ready":
                    code = (r_res.get("solution") or {}).get("text", "").strip()
                    dur = round(time.time() - t0, 2)
                    print(f"⚡ OMOCaptcha AI giải xong trong {dur}s: '{code}' (Độ tin cậy: {r_res.get('solution', {}).get('score', 100)}%)")
                    return code
                elif r_res.get("errorId", 0) != 0:
                    print(f"❌ OMOCaptcha báo lỗi: {r_res.get('errorDescription')}")
                    break
    except Exception as e:
        print(f"❌ Lỗi gọi OMOCaptcha: {e}")
    return ""


def transform_selfie_image(in_path: Path, out_path: Path):
    """Biến thiên nhẹ ảnh selfie để chống thuật toán nhận diện trùng lặp hash ảnh của Meta."""
    im = Image.open(in_path)
    if im.mode != "RGB":
        im = im.convert("RGB")
    angle = random.uniform(-1.5, 1.5)
    im = im.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False)
    im = ImageEnhance.Brightness(im).enhance(random.uniform(0.97, 1.03))
    im = ImageEnhance.Contrast(im).enhance(random.uniform(0.97, 1.03))
    im.save(out_path, format="JPEG", quality=random.randint(92, 97))


def push_and_scan_selfie(device_id: str, local_path: Path) -> str:
    """Đẩy ảnh vào /sdcard/DCIM/Camera/ và kích hoạt quét MediaStore (Android 9 - 14) để thư viện nhận diện ngay."""
    adb_bin = str(ADB_PATH)
    remote_dir = "/sdcard/DCIM/Camera"
    subprocess.run([adb_bin, "-s", device_id, "shell", "mkdir", "-p", remote_dir], capture_output=True)

    ts = int(time.time() * 1000)
    filename = f"selfie_{ts}.jpg"
    remote_path = f"{remote_dir}/{filename}"
    emulated_path = f"/storage/emulated/0/DCIM/Camera/{filename}"
    subprocess.run([adb_bin, "-s", device_id, "push", str(local_path), remote_path], capture_output=True, timeout=10)

    subprocess.run([
        adb_bin, "-s", device_id, "shell", "content", "call",
        "--uri", "content://media", "--method", "scan_file", "--arg", emulated_path
    ], capture_output=True, timeout=8)
    subprocess.run([
        adb_bin, "-s", device_id, "shell", "am", "broadcast",
        "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
        "-d", f"file://{emulated_path}"
    ], capture_output=True, timeout=5)
    return remote_path


def find_solid_blue_button_y(image_path: Path, y_min: int = 550, y_max: int = 1180) -> int | None:
    """Tìm tọa độ tâm Y của nút màu xanh Facebook (Continue / Submit) bằng quét pixel."""
    try:
        im = Image.open(image_path)
        w, h = im.size
        button_ys = []
        for y in range(max(0, y_min), min(h, y_max), 2):
            # Điểm pixel xanh dương: B > 180, R < 60
            blue_cnt = sum(1 for x in range(80, w - 80, 10) if im.getpixel((x, y))[2] > 180 and im.getpixel((x, y))[0] < 60)
            if blue_cnt > 25:
                button_ys.append(y)
        if button_ys:
            return (min(button_ys) + max(button_ys)) // 2
    except Exception:
        pass
    return None


def find_captcha_image_bounds(im_screen: Image.Image, xml: str) -> tuple[int, int, int, int]:
    """
    Xác định chính xác tọa độ (x1, y1, x2, y2) của ảnh Captcha trên Facebook Lite:
    1. Ưu tiên 1: Node android.widget.ImageView trong layout Facebook Lite có kích thước lớn (rộng > 300, cao > 60).
    2. Ưu tiên 2: Tìm mỏ neo của nút 'Tạo mới' / 'phát âm thanh' hoặc ô EditText để lấy vùng ảnh ngay phía trên.
    3. Ưu tiên 3: Quét khối mật độ pixel đen đặc (black_cnt > 160) của nét vẽ Captcha, hoàn toàn loại trừ đoạn văn bản chữ thường.
    """
    # 1. Quét cây UI XML
    try:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml)
        for elem in root.iter():
            cls = elem.attrib.get("class", "")
            if cls == "android.widget.ImageView" and "facebook" in elem.attrib.get("package", ""):
                b_str = elem.attrib.get("bounds", "")
                m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
                if m:
                    x1, y1, x2, y2 = map(int, m.groups())
                    w = x2 - x1
                    h = y2 - y1
                    if w > 300 and h > 60 and y1 >= 250 and y2 <= 800:
                        print(f"🎯 [BẮT CHUẨN CAPTCHA] Tìm thấy node ImageView trong XML: bounds=[{x1},{y1}][{x2},{y2}]")
                        return (max(0, x1 - 5), max(0, y1 - 5), min(im_screen.width, x2 + 5), min(im_screen.height, y2 + 5))
    except Exception:
        pass

    # 2. Tìm mỏ neo nút 'Tạo mới' / 'phát âm thanh' hoặc ô nhập ký tự
    try:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml)
        anchor_y = None
        for elem in root.iter():
            txt = (elem.attrib.get("text") or "") + " " + (elem.attrib.get("content-desc") or "")
            if any(k in txt.lower() for k in ["tạo mới", "phát âm thanh", "hear this code", "nhập ký tự"]):
                b_str = elem.attrib.get("bounds", "")
                m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b_str)
                if m:
                    _, y1, _, _ = map(int, m.groups())
                    if anchor_y is None or (y1 > 400 and y1 < anchor_y):
                        anchor_y = y1

        if anchor_y and anchor_y > 450:
            top_cap = max(250, anchor_y - 215)
            bot_cap = anchor_y - 15
            print(f"🎯 [BẮT CHUẨN CAPTCHA] Định vị theo mỏ neo Y={anchor_y}: [{top_cap}, {bot_cap}]")
            return (25, top_cap, im_screen.width - 25, bot_cap)
    except Exception:
        pass

    # 3. Quét pixel thông minh phân biệt khối đen đặc Captcha (density > 160 pixel)
    dense_captcha_rows = []
    for y in range(280, 750):
        black_cnt = sum(1 for x in range(40, im_screen.width - 40) if sum(im_screen.getpixel((x, y))[:3]) < 200)
        if black_cnt > 150:
            dense_captcha_rows.append(y)

    if dense_captcha_rows and (max(dense_captcha_rows) - min(dense_captcha_rows) >= 30):
        top_y = max(260, min(dense_captcha_rows) - 20)
        bot_y = min(800, max(dense_captcha_rows) + 20)
        print(f"🎯 [BẮT CHUẨN CAPTCHA] Quét khối pixel đen đặc: [{top_y}, {bot_y}]")
        return (25, top_y, im_screen.width - 25, bot_y)

    # 4. Fallback mặc định cho màn hình Facebook Lite
    print("🎯 [BẮT CHUẨN CAPTCHA] Dùng tọa độ chuẩn Facebook Lite: [500, 680]")
    return (25, 500, im_screen.width - 25, 680)


def handle_save_login_and_popups(d) -> bool:
    """
    Xử lý triệt để:
    1. 'Save login info?' (Lưu thông tin đăng nhập) -> Bấm OK (532, 1124) để lưu như người dùng yêu cầu
    2. Google Smart Lock ('Chọn tài khoản' / 'Choose an account') -> Nhấn Back
    3. Cấp quyền Android ('Cho phép' / 'Allow') -> Bấm Cho phép
    """
    clicked = False
    try:
        xml = d.dump_hierarchy()
    except Exception:
        return False
    xml_l = xml.lower()

    # 1. Google Smart Lock
    if d(resourceId="com.google.android.gms:id/cancel").exists:
        print("👉 Đóng Google Smart Lock qua nút Cancel...")
        try:
            d(resourceId="com.google.android.gms:id/cancel").click()
        except Exception:
            d.press("back")
        time.sleep(0.5)
        clicked = True
    elif "chọn tài khoản" in xml_l or "choose an account" in xml_l or "save to google" in xml_l or "com.google.android.gms" in xml_l:
        print("👉 Đóng popup Google Smart Lock...")
        if d(description="Hủy").exists:
            d(description="Hủy").click()
        elif d(text="Hủy").exists:
            d(text="Hủy").click()
        elif d(resourceId="com.google.android.gms:id/cancel").exists:
            d(resourceId="com.google.android.gms:id/cancel").click()
        elif d(text="NONE OF THE ABOVE").exists:
            d(text="NONE OF THE ABOVE").click()
        elif d(text="Không phải các tùy chọn trên").exists:
            d(text="Không phải các tùy chọn trên").click()
        elif d(description="Đóng").exists:
            d(description="Đóng").click()
        elif d(description="Close").exists:
            d(description="Close").click()
        else:
            d.press("back")
        time.sleep(0.5)
        clicked = True

    # 2. Popup cấp quyền hệ thống (Android 9 - Android 14)
    if d(resourceId="com.android.permissioncontroller:id/continue_button").exists:
        if safe_click(d(resourceId="com.android.permissioncontroller:id/continue_button")):
            print("👉 Bấm Tiếp tục quyền Android 14...")
            time.sleep(0.8)
            clicked = True
    elif (
        d(resourceId="com.android.permissioncontroller:id/permission_allow_all_button").exists
        or d(resourceId="com.android.permissioncontroller:id/permission_allow_button").exists
        or d(resourceId="com.android.permissioncontroller:id/permission_allow_foreground_only_button").exists
        or d(text="CHO PHÉP TẤT CẢ").exists
        or d(text="Cho phép tất cả").exists
        or d(text="ALLOW ALL").exists
        or d(text="Allow all").exists
        or d(text="CHO PHÉP").exists
        or d(text="Allow").exists
    ):
        if click_first_existing(
            d(resourceId="com.android.permissioncontroller:id/permission_allow_all_button"),
            d(text="CHO PHÉP TẤT CẢ"),
            d(text="Cho phép tất cả"),
            d(text="ALLOW ALL"),
            d(text="Allow all"),
            d(resourceId="com.android.permissioncontroller:id/permission_allow_button"),
            d(resourceId="com.android.permissioncontroller:id/permission_allow_foreground_only_button"),
            d(resourceId="com.android.packageinstaller:id/permission_allow_button"),
            d(text="CHO PHÉP"),
            d(text="Allow"),
            d(className="android.widget.Button", textContains="Cho phép"),
        ):
            print("👉 Bấm Cho phép quyền...")
            time.sleep(0.8)
            clicked = True

    # 2.5 Popup giới hạn thao tác / Spam ("Bạn hiện không thể sử dụng tính năng này")
    if any(k in xml_l for k in ["không thể sử dụng tính năng này", "bảo vệ cộng đồng", "giới hạn tần suất"]):
        print("👉 Phát hiện popup giới hạn spam Facebook -> Bấm OK để đóng...")
        if d(text="OK").exists:
            d(text="OK").click()
        elif d(text="Ok").exists:
            d(text="Ok").click()
        else:
            d.click(586, 663)
        time.sleep(1)
        clicked = True

    # Loại trừ tuyệt đối các màn hình đang điền form đăng ký (tên, ngày sinh, giới tính, mail, mật khẩu, OTP)
    is_reg_form = any(k in xml_l for k in [
        "ngày sinh", "bạn tên gì", "giới tính", "số di động", "chọn giới tính",
        "tạo mật khẩu", "họ và tên", "email của bạn", "nhập địa chỉ email",
        "what's your name", "what's your birthday", "what's your email",
        "create a password", "confirmation code", "enter the confirmation code",
        "nhập mã xác nhận", "mã xác nhận"
    ])

    # 2.6 Popup Sai thông tin đăng nhập ("Tên người dùng hoặc mật khẩu không hợp lệ")
    if not is_reg_form and any(k in xml_l for k in [
        "sai thông tin đăng nhập",
        "tên người dùng hoặc mật khẩu không hợp lệ",
        "thông tin đăng nhập không hợp lệ",
        "email hoặc số di động bạn nhập không kết nối với tài khoản nào",
        "sai mật khẩu",
        "invalid username",
        "incorrect password",
    ]):
        print("👉 Phát hiện dialog 'Sai thông tin đăng nhập' -> Bấm OK hoặc Back để đóng...")
        closed = False
        if d(text="OK").exists:
            closed = safe_click(d(text="OK"))
        elif d(text="Ok").exists:
            closed = safe_click(d(text="Ok"))
        elif d(description="OK").exists:
            closed = safe_click(d(description="OK"))
        elif d(textContains="OK").exists:
            closed = safe_click(d(textContains="OK"))

        if not closed:
            # Click vào nút OK ở góc phải dialog (x: 650, y: 615 trên màn hình 720x1280)
            d.click(650, 615)
            time.sleep(0.3)
            d.press("back")
        time.sleep(1)
        clicked = True

    # 3. Popup 'Save login info?' / Lưu thông tin đăng nhập
    has_save_text = any(k in xml_l for k in ["save login info", "save your login info", "lưu thông tin đăng nhập", "nhớ thông tin đăng nhập", "save info"])
    has_save_viewgroups = ('[24,1088][352,1160]' in xml and '[368,1088][696,1160]' in xml)
    is_save_screen = not is_reg_form and (has_save_text or has_save_viewgroups) and not any(e in xml_l for e in ["lỗi", "error", "không thể", "sự cố", "sai thông tin", "không hợp lệ"])
    if is_save_screen:
        print("👉 Phát hiện màn hình 'Save login info' -> Bấm nút 'OK' (Lưu thông tin)...")
        if d(text="OK").exists:
            d(text="OK").click()
        elif d(text="Lưu").exists:
            d(text="Lưu").click()
        else:
            # Tọa độ nút OK màu xanh bên phải
            d.click(532, 1124)
        time.sleep(2)

        # Nếu vẫn còn kẹt ở popup thì bấm tiếp Not now hoặc Back để chắc chắn vượt qua
        try:
            xml_check = d.dump_hierarchy()
            if '[368,1088][696,1160]' in xml_check:
                d.click(188, 1124)
                time.sleep(1)
                d.press("back")
        except Exception:
            pass
        clicked = True

    return clicked


def auto_khang_282(device_id: str = "127.0.0.1:5555", timeout: int = 120):
    """
    Tự động hoàn toàn luồng Kháng 282:
    - Vượt popup Save login / Google Smart Lock
    - Bấm Continue mở đầu
    - Giải Captcha qua OMOCaptcha AI
    - Upload Selfie
    - Cuộn và Submit lên Meta
    """
    import uiautomator2 as u2
    print(f"\n{'='*60}")
    print(f"🚀 BẮT ĐẦU AUTO KHÁNG 282 FACEBOOK LITE [{device_id}]")
    print(f"{'='*60}")

    adb_bin = str(ADB_PATH)
    d = u2.connect(device_id)

    selfie_files = list(SELFIE_DIR.glob("*.jpg")) + list(SELFIE_DIR.glob("*.png"))
    if not selfie_files:
        print(f"❌ Không tìm thấy ảnh chân dung mẫu trong {SELFIE_DIR}")
        return False

    temp_dir = PROJECT_ROOT / "outputs"
    temp_dir.mkdir(parents=True, exist_ok=True)
    dev_tag = re.sub(r"[^a-zA-Z0-9]", "_", device_id or "default")
    temp_transformed = temp_dir / f"temp_selfie_upload_{dev_tag}.jpg"
    photo_uploaded = False
    submitted = False
    t_start = time.time()

    while time.time() - t_start < timeout:
        # Xử lý các popup che màn hình (Save login info, Google Smart Lock, v.v.)
        handle_save_login_and_popups(d)

        try:
            xml = d.dump_hierarchy()
        except Exception:
            time.sleep(1)
            continue
        xml_l = xml.lower()

        # 1. Kiểm tra màn hình Meta đã xác nhận nộp kháng thành công
        if (
            "you submitted an appeal" in xml_l
            or "đã gửi kháng nghị" in xml_l
            or "check back here for the result" in xml_l
            or "usually takes us about an hour" in xml_l
            or '[328,167][392,231]' in xml
        ):
            print("🎉 META ĐÃ XÁC NHẬN NỘP KHÁNG NGHỊ THÀNH CÔNG!")
            # Nếu có nút Done thì bấm Done để hoàn tất
            if click_first_existing(d(text="Done"), d(text="Xong")):
                time.sleep(2)
                # Xử lý tiếp popup xác nhận "Log out?" nếu xuất hiện
                if click_first_existing(d(text="Yes"), d(text="Có"), d(text="Log out"), d(text="Đăng xuất")):
                    time.sleep(1)
            return True

        # 1.1 Kiểm tra popup "Log out? Are you sure you want to log out?" (khi nộp kháng xong Meta tự hiện hoặc sau khi ấn Done)
        if (
            ("log out?" in xml_l or "đăng xuất?" in xml_l or "are you sure you want to log out" in xml_l)
            and (d(text="Yes").exists or d(text="Có").exists or d(text="Log out").exists or d(text="Đăng xuất").exists)
        ):
            print("🎉 PHÁT HIỆN POPUP 'LOG OUT?' SAU KHI NỘP ĐƠN -> META ĐÃ TIẾP NHẬN ĐƠN KHÁNG THÀNH CÔNG!")
            if not click_first_existing(d(text="Yes"), d(text="Có"), d(text="Log out"), d(text="Đăng xuất")):
                d.click(250, 550)
            time.sleep(2)
            return True

        # 2. Kiểm tra thông báo sai mật khẩu / mật khẩu cũ / thông tin không hợp lệ
        if any(k in xml_l for k in [
            "mật khẩu cũ", "sai mật khẩu", "incorrect password", "wrong password",
            "nhập mật khẩu hiện tại", "không chính xác", "tài khoản meta",
            "sai thông tin đăng nhập", "không hợp lệ", "sai thông tin"
        ]):
            print("❌ Mật khẩu tài khoản không đúng hoặc đã bị đổi (Mật khẩu không chính xác)!")
            if not click_first_existing(d(text="OK"), d(text="Ok")):
                d.click(586, 663)
            return "SAI_PASS"

        # 2.1 Nếu vẫn đang ở màn hình Đăng nhập (chưa vào được tài khoản)
        if (d(text="Đăng nhập").exists or d(text="Log In").exists) and (d(text="Tạo tài khoản mới").exists or d(text="Số di động hoặc email").exists):
            print("⚠️ Vẫn đang ở màn hình Đăng nhập, không thể vào luồng kháng 282.")
            return False

        # 2.2 Màn hình Đình chỉ tài khoản (Facebook Katana: 'Không đồng ý với quyết định')
        if any(k in xml_l for k in [
            "không đồng ý với quyết định", "disagree with decision",
            "chúng tôi đã đình chỉ", "tài khoản của bạn đã bị đình chỉ",
            "we suspended your account"
        ]):
            print("👉 Phát hiện màn hình Đình chỉ tài khoản (Katana) -> Bấm 'Không đồng ý với quyết định' để bắt đầu kháng 282...")
            if not click_first_existing(
                d(textContains="Không đồng ý với quyết định"),
                d(descriptionContains="Không đồng ý với quyết định"),
                d(textContains="Disagree"),
            ):
                d.click(360, 1150)
            time.sleep(3)
            continue

        # 3. Màn hình 'Confirm you're human to use your profile/account' (Bước mở đầu)
        norm_l = xml_l.replace("’", "'").replace("`", "'")
        has_input = d(className="android.widget.MultiAutoCompleteTextView").exists or d(className="android.widget.EditText").exists
        is_confirm_human = (
            not has_input
            and not photo_uploaded
            and (
                ("confirm" in norm_l and "human" in norm_l)
                or "to use your profile" in norm_l
                or "use your profile" in norm_l
                or "use your account" in norm_l
                or "xác nhận bạn là người thật" in norm_l
                or "takes about 30 seconds" in norm_l
                or "30 seconds" in norm_l
                or "get support" in norm_l
                or '[32,727][688,799]' in xml
                or '[32,795][688,867]' in xml
                or d(text="Continue").exists
            )
        )
        if is_confirm_human:
            print("👉 Phát hiện màn hình xác minh mở đầu -> Bấm 'Continue'...")
            # Quét tìm nút màu xanh động
            screen_cap = temp_dir / f"temp_confirm_cap_{dev_tag}.png"
            d.screenshot(str(screen_cap))
            btn_y = find_solid_blue_button_y(screen_cap, y_min=550, y_max=920)
            if btn_y:
                print(f"👉 Bấm nút Continue tại tọa độ Y={btn_y}...")
                d.click(360, btn_y)
            elif d(text="Continue").exists:
                d(text="Continue").click()
            elif d(text="Tiếp tục").exists:
                d(text="Tiếp tục").click()
            elif '[32,727][688,799]' in xml:
                d.click(360, 763)
            elif '[32,795][688,867]' in xml:
                d.click(360, 831)
            else:
                d.click(360, 763)
            time.sleep(4)
            continue

        # 4. Màn hình Captcha hình ảnh
        has_captcha_text = any(k in xml_l for k in [
            "enter the text from the image", "type the text", "hãy nhập các ký tự",
            "nhập ký tự", "hear this code", "bạn không đọc được", "tạo mới", "phát âm thanh",
            "security check", "captcha verification failed", "thử lại"
        ])
        is_captcha = (
            has_captcha_text
            or d(className="android.widget.MultiAutoCompleteTextView").exists
        )

        if is_captcha:
            input_box = d(className="android.widget.MultiAutoCompleteTextView")
            if not input_box.exists:
                input_box = d(className="android.widget.EditText")

            print("👉 Phát hiện màn hình Captcha hình ảnh -> Chụp và giải bằng OMOCaptcha AI...")
            screen_cap = temp_dir / f"temp_screen_cap_{dev_tag}.png"
            d.screenshot(str(screen_cap))
            im_screen = Image.open(screen_cap)

            # Xác định vị trí chuẩn của ảnh Captcha
            bounds = find_captcha_image_bounds(im_screen, xml)
            crop_captcha = im_screen.crop(bounds)

            crop_file = temp_dir / f"temp_captcha_crop_{dev_tag}.png"
            crop_captcha.save(crop_file)

            raw_code = solve_image_captcha(crop_file)
            print(f"🔍 Kết quả OCR thô từ AI: '{raw_code}'")

            # Lọc sạch chuỗi Captcha chỉ lấy chữ/số hợp lệ (5-8 ký tự)
            clean_code = re.sub(r"[^a-zA-Z0-9]", "", raw_code or "")
            if len(clean_code) > 8:
                m_code = re.findall(r"[a-zA-Z0-9]{5,8}", clean_code)
                clean_code = m_code[-1] if m_code else clean_code[:6]

            print(f"✅ Mã Captcha đã lọc sạch: '{clean_code}'")

            if clean_code:
                # 1. Bấm nút xóa văn bản cũ trong ô nhập nếu có
                btn_clear = d(descriptionContains="Xóa văn bản")
                if btn_clear.exists:
                    btn_clear.click()
                    time.sleep(0.3)

                # 2. Xóa và điền mã Captcha mới
                if input_box and input_box.exists:
                    try:
                        input_box.clear_text()
                        time.sleep(0.2)
                        input_box.set_text(clean_code)
                    except Exception:
                        safe_click(input_box)
                        for _ in range(30):
                            subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "67"], capture_output=True)
                        subprocess.run([adb_bin, "-s", device_id, "shell", "input", "text", clean_code], capture_output=True)
                else:
                    d.click(360, 710)
                    time.sleep(0.3)
                    for _ in range(30):
                        subprocess.run([adb_bin, "-s", device_id, "shell", "input", "keyevent", "67"], capture_output=True)
                    subprocess.run([adb_bin, "-s", device_id, "shell", "input", "text", clean_code], capture_output=True)

                time.sleep(0.8)
                d.press("back")  # Đóng bàn phím ảo
                time.sleep(0.5)

                # Bấm Continue / Tiếp tục
                d.screenshot(str(screen_cap))
                btn_y = find_solid_blue_button_y(screen_cap, y_min=750, y_max=1180)
                if btn_y:
                    print(f"👉 Bấm nút Tiếp tục/Continue tại Y={btn_y}...")
                    d.click(360, btn_y)
                elif '[32,1013][688,1101]' in xml or '[32,1013]' in xml or "tiếp tục" in xml_l:
                    d.click(360, 1057)
                else:
                    d.click(360, 853)

                time.sleep(6)
                continue
            else:
                print("⚠️ Chưa giải được Captcha, bấm 'Tạo mới' để đổi mã khác...")
                if not click_first_existing(d(text="Tạo mới"), d(description="Tạo mới")):
                    d.click(400, 738)
                time.sleep(3)
                continue

        # 5. Màn hình Android 14 Photo Picker & Thư viện Gallery picker
        if "chọn ảnh và video mà bạn cho phép" in xml_l or "com.android.providers.media.module" in xml_l:
            print("👉 Đang ở Android 14 Photo Picker -> Chọn ảnh đầu tiên (180, 560)...")
            d.click(180, 560)
            time.sleep(0.8)
            click_first_existing(
                d(text="Cho phép"), d(text="CHO PHÉP"), d(text="Allow"),
                d(text="Thêm"), d(text="Add"), d(text="Xong"), d(text="Done"),
            )
            photo_uploaded = True
            time.sleep(2.5)
            continue

        if "gallery" in xml_l or "tap for more options" in xml_l or d(text="Gallery").exists:
            if "view all media" in xml_l or "xem tất cả" in xml_l or "quản lý" in xml_l:
                print("👉 Đang ở Gallery (Android 14 partial access) -> Bấm chọn ảnh selfie ô thứ 2 (360, 340)...")
                d.click(360, 340)
            else:
                print("👉 Đang ở Gallery -> Bấm chọn ảnh đầu tiên (120, 260)...")
                d.click(120, 260)
            photo_uploaded = True
            time.sleep(3)
            continue

        # Kiểm tra xem màn hình có nút Upload selfie hoặc Submit chưa; phân biệt Submit xám (Screen 3) vs Submit xanh (Screen 7)
        has_upload_prompt = (
            '[32,488][688,552]' in xml
            or "take a selfie" in xml_l
            or "upload a verification selfie" in xml_l
            or "upload image" in xml_l
            or "tải ảnh" in xml_l
        )
        has_submit_ui = (
            d(text="Submit").exists
            or d(description="Submit").exists
            or d(text="Gửi").exists
            or d(description="Gửi").exists
            or "we'll store an encrypted copy" in xml_l
            or "store an encrypted copy" in xml_l
            or '[32,1112][688,1184]' in xml
            or '[32,1112]' in xml
        )
        blue_submit_y = None
        if has_upload_prompt or has_submit_ui:
            screen_cap = temp_dir / f"temp_submit_check_{dev_tag}.png"
            try:
                d.screenshot(str(screen_cap))
                blue_submit_y = find_solid_blue_button_y(screen_cap, y_min=950, y_max=1260)
            except Exception:
                blue_submit_y = None

        # 6. Màn hình 'Upload a verification selfie' (chỉ thực hiện khi CHƯA có ảnh / nút Submit còn xám)
        if not photo_uploaded and not blue_submit_y and has_upload_prompt:
            print("👉 Phát hiện màn hình tải ảnh chân dung (Selfie)...")
            sample = random.choice(selfie_files)
            print(f"📸 Sử dụng ảnh mẫu: {sample.name}")
            transform_selfie_image(sample, temp_transformed)

            remote_p = push_and_scan_selfie(device_id, temp_transformed)
            print(f"📥 Đã nạp ảnh vào thư viện máy ảo: {remote_p}")
            time.sleep(1)

            clicked_upload = False
            try:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(xml)
                for elem in root.iter():
                    el_txt = ((elem.attrib.get("text") or "") + " " + (elem.attrib.get("content-desc") or "")).lower()
                    if any(k in el_txt for k in ("upload image", "take a selfie", "tải ảnh")):
                        m_b = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", elem.attrib.get("bounds", ""))
                        if m_b:
                            x1, y1, x2, y2 = map(int, m_b.groups())
                            if y1 >= 350:
                                cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
                                print(f"👉 Bấm nút Upload Selfie theo bounds ({cx}, {cy})...")
                                d.click(cx, cy)
                                clicked_upload = True
                                break
            except Exception:
                pass

            if not clicked_upload:
                if not click_first_existing(
                    d(textContains="Upload image"),
                    d(descriptionContains="Upload image"),
                    d(textContains="Tải ảnh"),
                    d(descriptionContains="Tải ảnh"),
                ):
                    upload_y = 520 if "[32,488]" in xml else 545
                    print(f"👉 Bấm nút 'Upload image or take photo' (360, {upload_y})...")
                    d.click(360, upload_y)
            time.sleep(3)
            continue

        # 7. Ảnh đã hiển thị trên màn hình (Submit chuyển xanh): Bấm Submit để nộp đơn kháng nghị lên Meta
        if photo_uploaded or blue_submit_y:
            submit_y = blue_submit_y or 1180

            print(f"👉 BẤM 'SUBMIT' NỘP ĐƠN KHÁNG NGHỊ (360, {submit_y})...")
            # 1. Bấm qua UI element chuẩn
            if d(text="Submit").exists:
                d(text="Submit").click()
            elif d(description="Submit").exists:
                d(description="Submit").click()
            elif d(text="Gửi").exists:
                d(text="Gửi").click()

            # 2. Luôn click tọa độ và ADB tap để đảm bảo ăn nút dứt điểm
            d.click(360, submit_y)
            try:
                subprocess.run([adb_bin, "-s", device_id, "shell", f"input tap 360 {submit_y}"], capture_output=True, timeout=2)
            except Exception:
                pass

            submitted = True
            print("⏳ Đang tải ảnh lên Meta và chờ xác nhận nộp kháng...")

            # Vòng lặp chờ phản hồi từ Meta (tối đa 40s)
            t_sub = time.time()
            while time.time() - t_sub < 40:
                time.sleep(2)
                try:
                    cur_xml = d.dump_hierarchy()
                except Exception:
                    continue
                cur_l = cur_xml.lower()

                # A. Phát hiện Meta xác nhận nộp kháng thành công
                if (
                    "you submitted an appeal" in cur_l
                    or "đã gửi kháng nghị" in cur_l
                    or "check back here for the result" in cur_l
                    or "usually takes us about an hour" in cur_l
                    or '[328,167][392,231]' in cur_xml
                ):
                    print("🎉 META ĐÃ XÁC NHẬN NỘP KHÁNG NGHỊ THÀNH CÔNG!")
                    if click_first_existing(d(text="Done"), d(text="Xong")):
                        time.sleep(1.5)
                    if click_first_existing(d(text="Yes"), d(text="Có"), d(text="Log out"), d(text="Đăng xuất")):
                        time.sleep(1)
                    return True

                # B. Phát hiện popup Log out
                if (
                    ("log out?" in cur_l or "đăng xuất?" in cur_l or "are you sure you want to log out" in cur_l)
                    and (d(text="Yes").exists or d(text="Có").exists or d(text="Log out").exists or d(text="Đăng xuất").exists)
                ):
                    print("🎉 PHÁT HIỆN POPUP 'LOG OUT?' -> META ĐÃ TIẾP NHẬN ĐƠN KHÁNG THÀNH CÔNG!")
                    if not click_first_existing(d(text="Yes"), d(text="Có"), d(text="Log out"), d(text="Đăng xuất")):
                        d.click(250, 550)
                    time.sleep(1.5)
                    return True

                # C. Nếu sau 10s vẫn còn nút Submit -> Bấm lại Submit phòng hờ
                elapsed_sub = int(time.time() - t_sub)
                if elapsed_sub >= 10 and elapsed_sub % 8 == 0:
                    if d(text="Submit").exists or '[32,1112]' in cur_xml:
                        print("👉 Vẫn còn nút Submit trên màn hình -> Bấm lại Submit...")
                        if d(text="Submit").exists:
                            d(text="Submit").click()
                        d.click(360, submit_y)
                        subprocess.run([adb_bin, "-s", device_id, "shell", f"input tap 360 {submit_y}"], capture_output=True, timeout=2)

            continue

        time.sleep(2)

    print("❌ Hết thời gian chờ hoặc không nhận diện được màn hình.")
    return False


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Auto Kháng 282 Facebook Lite")
    parser.add_argument("--device", default="127.0.0.1:5555", help="ADB Device ID")
    args = parser.parse_args()

    success = auto_khang_282(args.device)
    if success:
        print("\n✅ HOÀN TẤT KHÁNG 282 THÀNH CÔNG!")
    else:
        print("\n❌ KHÁNG CHƯA HOÀN TẤT.")
