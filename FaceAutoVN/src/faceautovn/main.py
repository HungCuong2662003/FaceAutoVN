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
Automation Facebook Signup via ADB + Vision Inference
-----------------------------------------------------
Tự động đăng ký Facebook bằng:
1) ADB thao tác (tap, long-press, nhập text).
2) Mô hình nhận diện UI (inference) để tìm phần tử.
3) Đa luồng:
   - detect worker: chụp ảnh (in-memory), downscale, infer, vẽ overlay & trả kết quả.
   - show worker: hiển thị khung hình (tùy DEBUG_VIS).
   - main loop: đọc dự đoán, quyết định hành vi.

Tối ưu tốc độ:
- Chụp ảnh in-memory (adb exec-out screencap -p) — bỏ ghi/đọc file.
- Downscale ảnh trước khi infer, sau đó scale-back tọa độ về full-res.
- Giảm sleep mặc định (có thể chỉnh bằng env).
- Debounce detect nhẹ để hạn chế infer dồn dập.

Hiển thị:
- Luôn vẽ khung box (khi DEBUG=True) + vẽ dấu chấm tại vị trí tap/long-press gần đây.
- Có thể tắt cửa sổ hiển thị bằng DEBUG_VIS=0.

Thoát êm:
- Nếu không có thiết bị ADB → in thông báo tiếng Việt rồi thoát, không traceback.

Bổ sung:
- Chỉ ấn "comeback" khi nó xuất hiện MỘT MÌNH liên tiếp N vòng (mặc định 3).
- Nếu có “login_by_google” cùng “comeback” → ấn comeback ngay.
- Nếu “page_dong_y” + “comeback” → cũng đợi xác nhận N vòng mới ấn.

Tác giả: Trần Đăng Khoa (CodeWithKhoa)
"""

import os
import json
import re
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
import threading
import functools
import subprocess
import requests
import cv2
import numpy as np
from PIL import Image

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import adb  # lớp ADBController của bạn
from decision_engine import StartupPolicy
from user_profile import prompt_profile
from collections import deque

try:
    from batch_run_appeals import rotate_proxy_and_update_postern
except Exception:
    rotate_proxy_and_update_postern = None

try:
    from khang_282 import auto_khang_282
except Exception:
    auto_khang_282 = None

# Cấu hình toàn cục điều khiển từ CLI / GUI
GLOBAL_DEVICE_ID = None
GLOBAL_PROXY_IDX = None
GLOBAL_LOOPS = 0
GLOBAL_DO_APPEAL = True
GLOBAL_PWD_MODE = "random"
GLOBAL_CUSTOM_PWD = ""
GLOBAL_MAIL_SOURCE = "auto"
GLOBAL_MAIL_DOMAIN = "all" 
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
ASSETS_DIR = PROJECT_ROOT / "assets"
DEFAULT_LOCAL_MODEL = str(DATA_DIR / "best.pt")
MODEL_PATH = os.getenv("MODEL_PATH", DEFAULT_LOCAL_MODEL)
REMOTE_MODEL_ID = os.getenv("REMOTE_MODEL_ID", "trandangkhoa/22")
REMOTE_API_KEY = os.getenv("REMOTE_API_KEY", "")
SAFE_DRY_RUN = os.getenv("SAFE_DRY_RUN", "0") == "1"


class DryRunPhone:
    """Cho phep chup man hinh nhung khong gui thao tac den thiet bi."""

    def __init__(self, real_phone):
        self.real_phone = real_phone
        self.device_id = real_phone.device_id
        self.adb = real_phone.adb

    def tap(self, *args, **kwargs):
        print(f"[DRY-RUN] tap {args}")

    def long_press(self, *args, **kwargs):
        print(f"[DRY-RUN] long_press {args}")

    def input_text(self, *args, **kwargs):
        print("[DRY-RUN] input_text")

    def delete_left(self, *args, **kwargs):
        print(f"[DRY-RUN] delete_left {args}")

    def reset_facebook_app(self, *args, **kwargs):
        print("[DRY-RUN] reset_facebook_app")


class _Prediction:
    """Adapter chung để code phía dưới dùng được cả inference SDK và Ultralytics YOLO."""
    def __init__(self, class_name, confidence, x, y, width, height, class_id=0):
        self.class_name = class_name
        self.class_id = int(class_id)
        self.confidence = float(confidence)
        self.x = float(x)
        self.y = float(y)
        self.width = float(width)
        self.height = float(height)


class _InferenceResult:
    def __init__(self, predictions):
        self.predictions = predictions


class LocalYoloModel:
    """Bọc file YOLO .pt local để có API `.infer(...)[0].predictions` như inference SDK."""
    def __init__(self, model_path):
        from ultralytics import YOLO
        self.model_path = model_path
        self._model = YOLO(model_path)

    def infer(self, image):
        results = self._model.predict(image, verbose=False)
        if not results:
            return [_InferenceResult([])]

        r = results[0]
        names = getattr(r, "names", None) or getattr(self._model, "names", {}) or {}
        predictions = []
        if getattr(r, "boxes", None) is not None:
            for box in r.boxes:
                xywh = box.xywh[0].detach().cpu().numpy().tolist()
                cls_id = int(box.cls[0].detach().cpu().item())
                conf = float(box.conf[0].detach().cpu().item())
                class_name = names.get(cls_id, str(cls_id)) if isinstance(names, dict) else str(cls_id)
                predictions.append(_Prediction(class_name, conf, xywh[0], xywh[1], xywh[2], xywh[3], cls_id))
        return [_InferenceResult(predictions)]


def load_ai_model():
    """Ưu tiên đọc data/best.pt nếu có; nếu không có thì fallback về Roboflow inference SDK."""
    if MODEL_PATH and os.path.exists(MODEL_PATH):
        print(f"✅ Đang dùng model local: {MODEL_PATH}")
        return LocalYoloModel(MODEL_PATH)

    print("⚠️ Không tìm thấy best.pt local, fallback sang inference SDK remote.")
    try:
        from inference import get_model
    except ImportError as exc:
        raise RuntimeError(
            "Khong tim thay model local. Hay dat data/best.pt hoac cai them goi inference."
        ) from exc
    return get_model(model_id=REMOTE_MODEL_ID, api_key=REMOTE_API_KEY)

# ========================== DEBUG CONFIG ==========================
DEBUG       = os.getenv("APP_DEBUG", "1") == "1"        # In log & vẽ overlay
DEBUG_VIS   = os.getenv("APP_DEBUG_VIS", "0") == "1"    # Mặc định tắt cửa sổ phụ OpenCV cho nhẹ máy
DEBUG_SAVE  = os.getenv("APP_DEBUG_SAVE", "0") == "1"   # Lưu ảnh debug temp_dbg.png
DEBUG_LEVEL = int(os.getenv("APP_DEBUG_LEVEL", "1"))    # 0: rất ít, 1: cơ bản, 2: chi tiết

if "--quiet" in sys.argv:
    DEBUG = False; DEBUG_VIS = False
if "--debug2" in sys.argv:
    DEBUG = True; DEBUG_LEVEL = 2

def dbg(msg: str, level: int = 1):
    """In log nếu DEBUG bật và level <= DEBUG_LEVEL."""
    if DEBUG and level <= DEBUG_LEVEL:
        print(msg)

def timeit(level: int = 2):
    """Decorator đo thời gian chạy hàm; chỉ in khi DEBUG_LEVEL đủ lớn."""
    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, **kw):
            if not DEBUG or level > DEBUG_LEVEL:
                return fn(*a, **kw)
            t0 = time.time()
            r = fn(*a, **kw)
            dt = (time.time() - t0) * 1000.0
            print(f"[{fn.__name__}] {dt:.1f} ms")
            return r
        return wrap
    return deco

# ========================== CẤU HÌNH NGƯỜI DÙNG ==========================
import random as _random
import unicodedata as _unicodedata


def _strip_accents(text: str) -> str:
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    norm = _unicodedata.normalize("NFD", text)
    return "".join(c for c in norm if _unicodedata.category(c) != "Mn")


def generate_random_password() -> str:
    """Sinh mật khẩu ngẫu nhiên tự nhiên (chữ hoa + chữ thường + số, không trùng lặp)."""
    prefixes = [
        "HoangLinh", "MinhAnh", "BaoNgoc", "KhanhVy", "ThuyDuong",
        "PhuongThao", "ThanhTam", "QuynhNhu", "NgocHan", " Mai Phuong".strip().replace(" ", ""),
        "BichPhuong", "GiaHan", "TuyetNhi", "HongNhung", "ThaoVy",
        "MinhChau", "NgocBich", "KimNgan", "ThuTrang", "HaiYen",
    ]
    return f"{_random.choice(prefixes)}{_random.randint(10000, 99999)}"


def generate_random_email_user(ho_str: str = "", ten_str: str = "") -> str:
    """Sinh tên đầu email tự nhiên theo tên người Việt + số ngẫu nhiên (không dùng sv...)."""
    h = re.sub(r"[^a-z0-9]", "", _strip_accents(ho_str).lower())
    t = re.sub(r"[^a-z0-9]", "", _strip_accents(ten_str).lower())
    middles = [
        "thi", "ngoc", "minh", "thanh", "phuong", "thuy",
        "khanh", "bao", "quynh", "thu", "hoai", "gia", "my",
    ]
    mid = _random.choice(middles)
    if h and t:
        patterns = [
            f"{h}{mid}{t}{_random.randint(100, 9999)}",
            f"{t}{h}{mid}{_random.randint(100, 9999)}",
            f"{h}{t}{_random.randint(1995, 2005)}{_random.randint(10, 99)}",
        ]
        return _random.choice(patterns)
    fallback_names = [
        "nguyenngoclinh", "tranminhanh", "lephuongthao", "phamthuyduong",
        "hoangkhanhvy", "vubaongoc", "dangthanhtam", "buiquynhnhu",
    ]
    return f"{_random.choice(fallback_names)}{_random.randint(1000, 99999)}"


name, ho, gtinh = "", "", "Nữ"   # Họ tên được nhập hoặc tạo khi chạy app
ngay_sinh, thang_sinh, nam_sinh = "", "", ""
sdt_or_email = "email"                     # "sdt" hoặc "email"
matkhau = generate_random_password()

# Biến trạng thái toàn cục
stop_signal = False
thoat = 0
history = []
flags = False
tempEmail = None
def _tempmail_token():
    token = os.getenv("TEMPMAIL_TOKEN", "")
    local_settings = PROJECT_ROOT / "local_settings.json"
    if not token and local_settings.exists():
        token = json.loads(local_settings.read_text(encoding="utf-8")).get("TEMPMAIL_TOKEN", "")
    return token


tokenEmail = _tempmail_token()

# ========================== TỐI ƯU & THAM SỐ ==========================
# Downscale khi infer (giữ tỉ lệ, không vượt quá giới hạn)
INFER_MAX_W = int(os.getenv("INFER_MAX_W", "720"))
INFER_MAX_H = int(os.getenv("INFER_MAX_H", "1280"))

# Delay thao tác UI
UI_DELAY_TAP   = float(os.getenv("UI_DELAY_TAP", "0.25"))   # sau khi tap
UI_DELAY_LONG  = float(os.getenv("UI_DELAY_LONG", "0.25"))  # sau khi long-press
UI_DELAY_TYPE  = float(os.getenv("UI_DELAY_TYPE", "0.10"))  # sau khi input_text

# Debounce detect đầu vòng
DETECT_INTERVAL_MIN = float(os.getenv("DETECT_INTERVAL_MIN", "0.15"))  # giây

# Hiệu ứng dấu chấm tap/press
TAP_MARKER_LIFETIME = float(os.getenv("TAP_MARKER_LIFETIME", "2.0"))  # giây
TAP_MARKER_RADIUS   = int(os.getenv("TAP_MARKER_RADIUS", "12"))
PRESS_MARKER_RADIUS = int(os.getenv("PRESS_MARKER_RADIUS", "16"))

# Xác nhận comeback khi nó xuất hiện một mình nhiều vòng liên tiếp
COMEBACK_CONFIRM_ROUNDS = int(os.getenv("COMEBACK_CONFIRM_ROUNDS", "3"))

# ========================== SHARED BUFFERS, LOCKS, EVENTS ==========================
shared_frame, shared_predictions = None, {}
shared_screen_size, shared_detection_seq = (0, 0), 0
frame_lock = threading.Lock()
pred_lock  = threading.Lock()
detect_request = threading.Event()  # yêu cầu detect
detect_done    = threading.Event()  # detect xong

# Lưu các điểm tap/press gần đây để vẽ dấu chấm (x, y, type, timestamp)
# type: "tap" | "press"
tap_markers = deque(maxlen=64)
tap_lock = threading.Lock()

LAST_DETECT_TS = 0.0  # cho debounce
comeback_only_count = 0  # đếm số vòng liên tiếp chỉ có 'comeback'

def request_detect(timeout: float = 6.0) -> bool:
    """
    Yêu cầu thread detect chụp ảnh & infer, chờ detect_done hoặc timeout.
    Trả về True nếu có kết quả mới, False nếu timeout.
    """
    detect_done.clear()
    detect_request.set()
    ok = detect_done.wait(timeout=timeout)
    detect_request.clear()
    if not ok:
        dbg("⚠️ request_detect timeout — không nhận được detect_done", level=1)
    return ok

def maybe_detect():
    """Debounce detect để tránh gọi infer quá dày khi chưa có thay đổi."""
    global LAST_DETECT_TS
    now = time.time()
    if now - LAST_DETECT_TS >= DETECT_INTERVAL_MIN:
        request_detect()
        LAST_DETECT_TS = time.time()

# ========================== EMAIL XÁC THỰC (HOTMAIL OAUTH2 / TEMPMAIL) ==========================
from hotmail_otp import HotmailOTPReader


def _pop_hotmail_from_file():
    """Lấy 1 tài khoản Hotmail OAuth2 từ hotmail_list.txt (bỏ qua dòng trống hoặc comment #)."""
    mail_file = PROJECT_ROOT / "hotmail_list.txt"
    if not mail_file.exists():
        return None
    raw_lines = mail_file.read_text(encoding="utf-8").splitlines()
    valid_indices = [
        i for i, line in enumerate(raw_lines)
        if line.strip() and not line.strip().startswith("#") and "|" in line
    ]
    if not valid_indices:
        return None
    first_idx = valid_indices[0]
    chosen_line = raw_lines[first_idx].strip()
    remaining_lines = [line for i, line in enumerate(raw_lines) if i != first_idx]
    mail_file.write_text("\n".join(remaining_lines) + "\n", encoding="utf-8")
    return chosen_line


def _create_free_mailtm():
    """Tạo email tạm miễn phí tự động qua api.mail.tm (không cần cấu hình token)."""
    import random
    dom_res = requests.get("https://api.mail.tm/domains", timeout=15)
    dom_res.raise_for_status()
    domains = dom_res.json().get("hydra:member", [])
    if not domains:
        raise RuntimeError("Không lấy được domain từ api.mail.tm")
    domain = domains[0]["domain"]
    email_addr = f"fb{int(time.time())}{random.randint(100, 999)}@{domain}"
    password = f"FbPass{random.randint(10000, 99999)}!"

    acc_res = requests.post(
        "https://api.mail.tm/accounts",
        json={"address": email_addr, "password": password},
        timeout=15,
    )
    acc_res.raise_for_status()

    tok_res = requests.post(
        "https://api.mail.tm/token",
        json={"address": email_addr, "password": password},
        timeout=15,
    )
    tok_res.raise_for_status()
    token = tok_res.json()["token"]
    print(f"🧠 Đã tạo email tạm miễn phí (mail.tm): {email_addr}")
    return {"id": token, "email": email_addr, "source": "mailtm"}


def get_temp_email():
    """
    Hỗ trợ chuẩn 100% giống luồng cũ:
    1. Ưu tiên Hotmail OAuth2 (nếu có tài khoản trong hotmail_list.txt).
    2. Fallback sang Tempmail API (tempmail.id.vn) với các đuôi edu/1trick (có auto-cleanup 50 email).
    """
    if SAFE_DRY_RUN:
        dbg("[DRY-RUN] Bỏ qua tạo email thật; dùng email giả để kiểm thử luồng.", level=1)
        return {"id": "dry-run", "email": "dryrun@example.invalid", "source": "dry-run"}

    # 1. Nếu chọn nguồn hotmail hoặc auto -> Lấy Hotmail OAuth2
    if GLOBAL_MAIL_SOURCE in ("auto", "hotmail"):
        hotmail_line = _pop_hotmail_from_file()
        if hotmail_line:
            parts = hotmail_line.split("|")
            if len(parts) >= 4:
                email_addr = parts[0].strip()
                print(f"📧 Đang sử dụng Hotmail OAuth2: {email_addr}")
                return {
                    "id": hotmail_line,
                    "email": email_addr,
                    "source": "hotmail",
                }
        elif GLOBAL_MAIL_SOURCE == "hotmail":
            raise RuntimeError("Hết tài khoản Hotmail trong hotmail_list.txt!")

    # 2. Sử dụng Tempmail API (tempmail.id.vn) - Chuẩn luồng cũ
    token = _tempmail_token()
    if token:
        headers = {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + token,
        }
        domains = [
            "1trick.net",
            "hathitrannhien.edu.vn",
            "nghienplus.io.vn",
            "uki.io.vn",
            "tempmail.id.vn",
        ]
        if GLOBAL_MAIL_DOMAIN and GLOBAL_MAIL_DOMAIN != "all" and not GLOBAL_MAIL_DOMAIN.startswith("Ngẫu nhiên"):
            chosen_domain = GLOBAL_MAIL_DOMAIN.strip().replace("@", "")
        else:
            chosen_domain = _random.choice(domains)

        custom_user = generate_random_email_user(ho, name)
        json_data = {'user': custom_user, 'domain': chosen_domain}

        for attempt in range(2):
            try:
                res = requests.post('https://tempmail.id.vn/api/email/create', headers=headers, json=json_data, timeout=12)
                data = res.json()
                if data.get("success"):
                    print(f"📧 Đã tạo Tempmail ({chosen_domain}): {data['data']['email']} | Mật khẩu: {matkhau}")
                    return {"id": data["data"]["id"], "email": data["data"]["email"], "source": "tempmail"}

                # Nếu chạm giới hạn 50 email, tự động xóa 20 email cũ nhất để giải phóng slot
                msg_l = str(data.get("message", "")).lower()
                if ("giới hạn" in msg_l or "50" in msg_l) and attempt == 0:
                    print("♻️ Đã đạt giới hạn 50 email trên Tempmail! Tự động xóa dọn dẹp các email cũ...")
                    r_list = requests.get("https://tempmail.id.vn/api/email", headers=headers, timeout=10)
                    old_list = r_list.json().get("data", [])
                    if old_list:
                        to_delete = [item["email"] for item in old_list[:20] if item.get("email")]
                        if to_delete:
                            requests.post("https://tempmail.id.vn/api/email/delete", headers=headers, json={"emails": to_delete}, timeout=10)
                            time.sleep(1)
            except Exception as exc:
                print(f"⚠️ Lỗi kết nối tempmail: {exc}")

    # Fallback dự phòng nếu có sự cố
    print("⚠️ Không tạo được tempmail.id.vn, thử fallback sang mail.tm...")
    return _create_free_mailtm()


def extract_uid_from_text(text: str) -> str:
    """Trích xuất UID Facebook (615... hoặc 1000...) từ nội dung HTML của email xác nhận."""
    if not text:
        return ""
    m = re.search(r"(?:id=|uid=|c=)(615\d{10,12}|1000\d{9,12})\b", text)
    if m:
        return m.group(1)
    m2 = re.search(r"\b(615\d{11,12}|1000\d{10,12})\b", text)
    return m2.group(1) if m2 else ""


def check_uid_live(uid: str) -> str:
    """Kiểm tra trạng thái LIVE / DIE của UID Facebook qua Graph API Picture (không cần token)."""
    if not uid or not uid.isdigit():
        return "UNKNOWN"
    try:
        res = requests.get(
            f"https://graph.facebook.com/{uid}/picture?type=normal",
            allow_redirects=False,
            timeout=10,
        )
        loc = res.headers.get("Location", "")
        if "static.xx.fbcdn.net" not in loc and ("scontent" in loc or "fbcdn" in loc):
            return "LIVE"
        return "DIE"
    except Exception:
        return "UNKNOWN"


def read_email(mail_id):
    """Đọc hộp thư của 1 mail_id; trả JSON."""
    headers = {'Accept': 'application/json', 'Authorization': 'Bearer ' + (_tempmail_token() or tokenEmail)}
    res = requests.get(f"https://tempmail.id.vn/api/email/{mail_id}", headers=headers, timeout=15)
    res.raise_for_status()
    return res.json()


def read_message_detail(msg_id):
    """Đọc nội dung chi tiết (body HTML) của 1 thư trên tempmail.id.vn để lấy UID Facebook."""
    headers = {'Accept': 'application/json', 'Authorization': 'Bearer ' + (_tempmail_token() or tokenEmail)}
    res = requests.get(f"https://tempmail.id.vn/api/message/{msg_id}", headers=headers, timeout=15)
    if res.status_code == 200:
        return (res.json().get("data") or {}).get("body") or ""
    return ""


def read_email_by_id(tempEmailDict):
    """Chờ và lấy mã xác nhận Facebook (kèm UID) từ Hotmail OAuth2, mail.tm hoặc Tempmail."""
    if tempEmailDict.get("source") == "hotmail":
        parts = tempEmailDict["id"].split("|")
        email_addr, _, refresh_token, client_id = (
            parts[0].strip(),
            parts[1].strip(),
            parts[2].strip(),
            parts[3].strip(),
        )
        print(f"⏳ Đang chờ mã xác nhận Facebook gửi về Hotmail ({email_addr})...")
        reader = HotmailOTPReader(
            email_addr=email_addr,
            refresh_token=refresh_token,
            client_id=client_id,
        )
        otp = reader.wait_for_facebook_otp(timeout=300, poll_interval=5)
        if otp:
            if getattr(reader, "last_uid", ""):
                tempEmailDict["uid"] = reader.last_uid
            print(f"✅ Lấy được mã OTP từ Hotmail: {otp}")
            return otp
        raise TimeoutError(f"Không nhận được mã xác nhận Facebook trên Hotmail {email_addr} sau 5 phút.")

    if tempEmailDict.get("source") == "mailtm":
        print(f"⏳ Đang chờ mã xác nhận Facebook gửi về {tempEmailDict['email']} (mail.tm)...")
        headers = {"Authorization": f"Bearer {tempEmailDict['id']}"}
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                res = requests.get("https://api.mail.tm/messages", headers=headers, timeout=15)
                if res.status_code == 200:
                    items = res.json().get("hydra:member", [])
                    for item in items:
                        subj = item.get("subject") or ""
                        intro = item.get("intro") or ""
                        sender = (item.get("from") or {}).get("address", "")
                        if "facebook" in sender.lower() or "facebook" in subj.lower():
                            match = re.search(r"(?:FB-|\b)(\d{5,8})\b", subj + " " + intro)
                            if match:
                                otp = match.group(1)
                                print(f"✅ Lấy được mã OTP (mail.tm): {otp}")
                                return otp
            except Exception as exc:
                dbg(f"[mail.tm] Lỗi tạm thời: {exc}", level=2)
            time.sleep(5.0)
        raise TimeoutError("Không nhận được mã xác nhận Facebook trên mail.tm sau 5 phút.")

    print(f"⏳ Đang chờ email xác nhận Facebook gửi về {tempEmailDict.get('email') or tempEmailDict.get('id', '')} (tempmail.id.vn)...")
    deadline = time.monotonic() + 90
    rate_limit_wait = 10
    while time.monotonic() < deadline:
        try:
            inbox = read_email(tempEmailDict["id"])
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                retry_after = exc.response.headers.get("Retry-After", "")
                wait_seconds = int(retry_after) if retry_after.isdecimal() else rate_limit_wait
                wait_seconds = max(5, min(wait_seconds, 60))
                print(f"API giới hạn tốc độ (429); đợi {wait_seconds} giây rồi đọc lại.")
                time.sleep(wait_seconds)
                continue
            print(f"⚠️ Lỗi HTTP tạm thời khi đọc tempmail: {exc}; thử lại sau 5s...")
            time.sleep(5.0)
            continue
        except Exception as exc:
            print(f"⚠️ Lỗi kết nối tạm thời khi đọc tempmail: {exc}; thử lại sau 5s...")
            time.sleep(5.0)
            continue
        data = inbox.get("data") or {}
        items = data.get("items") or []
        for item in items:
            subj = item.get("subject") or ""
            sender = (item.get("sender_name") or "") + " " + (item.get("from") or "")
            if "facebook" in sender.casefold() or "facebook" in subj.casefold() or "mã xác nhận" in subj.casefold():
                match = re.search(r"(?:FB-|\b)(\d{4,8})\b", subj)
                if match:
                    otp = match.group(1)
                    if item.get("id") is not None:
                        try:
                            body_html = read_message_detail(item.get("id"))
                            uid = extract_uid_from_text(body_html)
                            if uid:
                                tempEmailDict["uid"] = uid
                                print(f"🆔 Tìm thấy UID Facebook trong email: {uid}")
                        except Exception as exc:
                            dbg(f"⚠️ Không lấy được UID chi tiết: {exc}", level=2)
                    print(f"✅ Lấy được mã OTP (tempmail.id.vn): {otp}")
                    return otp
        time.sleep(5.0)
    raise TimeoutError("Không nhận được mã xác nhận Facebook sau 90 giây.")

# ========================== HIỂN THỊ (DEBUG) ==========================
def get_color_by_class(class_id):
    """Sinh màu ổn định từ class_id để vẽ bounding box."""
    np.random.seed(int(class_id))
    return tuple(int(x) for x in np.random.randint(0, 255, 3))

def _draw_tap_markers(vis):
    """
    Vẽ dấu chấm tại các vị trí tap/long-press còn 'sống'.
    - tap: vòng tròn nhỏ (xanh lá)
    - press: vòng tròn lớn hơn (xanh dương)
    """
    now = time.time()
    with tap_lock:
        alive = []
        for (x, y, t, ts) in list(tap_markers):
            if now - ts <= TAP_MARKER_LIFETIME:
                alive.append((x, y, t, ts))
        tap_markers.clear()
        tap_markers.extend(alive)
        for (x, y, t, ts) in alive:
            if t == "tap":
                cv2.circle(vis, (int(x), int(y)), TAP_MARKER_RADIUS, (0, 255, 0), -1)
                cv2.circle(vis, (int(x), int(y)), TAP_MARKER_RADIUS+2, (0, 0, 0), 2)
            else:  # press
                cv2.circle(vis, (int(x), int(y)), PRESS_MARKER_RADIUS, (255, 0, 0), -1)
                cv2.circle(vis, (int(x), int(y)), PRESS_MARKER_RADIUS+3, (0, 0, 0), 3)

def show_frame_thread():
    """
    Thread hiển thị: resize frame và cv2.imshow (khi DEBUG_VIS=True).
    Nhấn 'q' để thoát.
    """
    if not DEBUG_VIS:
        return
    global shared_frame, stop_signal
    window_shown = False
    while not stop_signal:
        frame = None
        with frame_lock:
            if shared_frame is not None:
                frame = shared_frame.copy()
        if frame is not None:
            try:
                if window_shown and cv2.getWindowProperty("Tran Dang Khoa", cv2.WND_PROP_VISIBLE) < 1:
                    break
                frame_resized = cv2.resize(frame, (360, 800))
                cv2.imshow("Tran Dang Khoa", frame_resized)
                window_shown = True
            except Exception as e:
                print(f"[show] Lỗi hiển thị: {e}")
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break
        time.sleep(0.05)
    cv2.destroyAllWindows()

# ========================== DETECT WORKER (SAU KHI ADB & MODEL OK) ==========================
model = None   # gán sau khi ADB ok
phone = None   # gán sau khi ADB ok

def _adb_capture_to_np():
    """
    Chụp screenshot bằng adb exec-out (không ghi file).
    Trả về: np.ndarray BGR (OpenCV).
    """
    cmd = []
    if hasattr(phone, "adb") and hasattr(phone, "device_id") and phone.device_id:
        cmd = [phone.adb, "-s", phone.device_id, "exec-out", "screencap", "-p"]
    else:
        cmd = ["adb", "exec-out", "screencap", "-p"]
    raw = subprocess.check_output(cmd)
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Không decode được screenshot (PNG).")
    return img  # BGR

def _prepare_for_infer(bgr):
    """
    BGR gốc -> BGR scaled (giảm kích thước nếu cần), scale_x, scale_y (tương đương do giữ tỉ lệ).
    """
    h, w = bgr.shape[:2]
    sx = min(1.0, INFER_MAX_W / float(w))
    sy = min(1.0, INFER_MAX_H / float(h))
    s  = min(sx, sy)
    if s < 1.0:
        new = (int(w * s), int(h * s))
        bgr_small = cv2.resize(bgr, new, interpolation=cv2.INTER_AREA)
    else:
        bgr_small = bgr
    return bgr_small, s, s

def _scale_back_xy(x, y, inv_s):
    return float(x) * inv_s, float(y) * inv_s

def detect_and_show():
    """
    Worker detect:
    - Chờ detect_request.
    - Chụp ảnh (in-memory), downscale, infer.
    - Vẽ overlay (box, nhãn, confidence, dấu chấm tap/press) khi DEBUG=True.
    - Cập nhật shared_predictions (tọa độ full-res).
    """
    global shared_frame, shared_predictions, shared_screen_size, shared_detection_seq, stop_signal, model
    while not stop_signal:
        if not detect_request.wait(timeout=0.1):
            continue

        # Nếu model/phone chưa sẵn sàng, bỏ qua vòng
        if model is None:
            detect_done.set()
            time.sleep(0.02)
            continue

        try:
            bgr_full = _adb_capture_to_np()
        except Exception as e:
            print(f"[detect] Lỗi ảnh: {e}")
            detect_done.set()
            continue

        # Downscale cho infer
        bgr_small, s_x, s_y = _prepare_for_infer(bgr_full)
        inv_s = 1.0 / s_x  # vì s_x = s_y = s

        # PIL ảnh nhỏ
        rgb_small = cv2.cvtColor(bgr_small, cv2.COLOR_BGR2RGB)
        pil_img   = Image.fromarray(rgb_small)

        # Infer
        try:
            result = model.infer(pil_img)[0].predictions
        except Exception as e:
            print(f"[detect] Lỗi model.infer: {e}")
            result = []

        js_predictions = {}
        vis = bgr_full.copy() if DEBUG else None

        for pred in result:
            try:
                conf = float(pred.confidence)
                if conf < 0.10:
                    continue
                # toạ độ model: center (x,y) + (w,h) trên ảnh nhỏ
                cx_full, cy_full = _scale_back_xy(pred.x, pred.y, inv_s)
                w_full  = float(pred.width)  * inv_s
                h_full  = float(pred.height) * inv_s

                if conf > js_predictions.get(pred.class_name, {}).get("confidence", -1):
                    js_predictions[pred.class_name] = {
                        "confidence": conf,
                        "box": [cx_full, cy_full, w_full, h_full]
                    }

                if DEBUG:
                    x1 = int(cx_full - w_full/2); y1 = int(cy_full - h_full/2)
                    x2 = int(cx_full + w_full/2); y2 = int(cy_full + h_full/2)
                    color = get_color_by_class(pred.class_id)
                    cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)
                    cv2.putText(vis, f"{pred.class_name} ({conf*100:.1f}%)",
                                (x1, max(y1-10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
            except Exception as e:
                dbg(f"[detect] Bỏ qua 1 prediction lỗi: {e}", level=2)

        if DEBUG:
            # Vẽ dấu chấm tap/press gần đây
            _draw_tap_markers(vis)
            with frame_lock:
                shared_frame = vis
            if DEBUG_SAVE:
                try:
                    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(OUTPUT_DIR / "temp_dbg.png"), shared_frame)
                except Exception as e:
                    dbg(f"[detect] Không lưu temp_dbg.png: {e}", level=2)

        with pred_lock:
            shared_predictions = js_predictions
            shared_screen_size = (bgr_full.shape[1], bgr_full.shape[0])
            shared_detection_seq += 1

        detect_done.set()

# ========================== HÀM TÁC VỤ UI ==========================
def _mark_point(x, y, typ: str):
    """Lưu điểm để detect worker vẽ dấu chấm (tap/press)."""
    with tap_lock:
        tap_markers.append((float(x), float(y), typ, time.time()))

def tap_and_detect(boxx, boxy, delay=UI_DELAY_TAP):
    """
    Tap vào tọa độ (boxx, boxy) → lưu marker → đợi 'delay' → detect().
    """
    phone.tap(float(boxx), float(boxy))
    _mark_point(boxx, boxy, "tap")
    dbg(f"👆 Tap ({boxx:.1f}, {boxy:.1f})", level=2)
    time.sleep(delay)
    request_detect()

def long_press_and_detect(boxx, boxy, duration_ms=2000, delay=UI_DELAY_LONG):
    """
    Long press (boxx, boxy, duration_ms) → lưu marker → đợi 'delay' → detect().
    """
    phone.long_press(float(boxx), float(boxy), int(duration_ms))
    _mark_point(boxx, boxy, "press")
    dbg(f"👆 Long press ({boxx:.1f}, {boxy:.1f}) {duration_ms}ms", level=2)
    time.sleep(delay)
    request_detect()

# ========================== HANDLE ACTIONS (LOGIC ĐẦY ĐỦ) ==========================
def handle_actions():
    """
    Main loop:
    - Debounce detect đầu vòng.
    - Dựa vào shared_predictions để thao tác UI.
    - Giữ nguyên đầy đủ các nhánh logic như trước (không thiếu chức năng).
    - Thêm cơ chế xác nhận nhiều vòng cho 'comeback' khi nó xuất hiện một mình.
    """
    global stop_signal, shared_predictions, history, flags, tempEmail, thoat, comeback_only_count
    global ho, name, ngay_sinh, thang_sinh, nam_sinh, matkhau
    last_empty_notice = 0.0
    startup_policy = StartupPolicy()
    name_submission_pending_at = None
    email_submitted_at = 0.0
    password_submitted_at = 0.0
    dong_y_clicked_at = 0.0
    dong_y_click_count = 0
    last_processed_seq = -1
    dbg("📌 [handle_actions] Started", level=1)

    # Ảnh đầu tiên
    request_detect()

    while not stop_signal:
        maybe_detect()

        with pred_lock:
            js_predictions = dict(shared_predictions)
            screen_size = shared_screen_size
            detection_seq = shared_detection_seq

        if detection_seq == last_processed_seq:
            time.sleep(0.35)
            continue
        last_processed_seq = detection_seq

        startup_action = startup_policy.observe(js_predictions, screen_size, detection_seq)

        if not js_predictions:
            thoat = min(thoat + 1, 3)
            if time.monotonic() - last_empty_notice >= 8.0:
                try:
                    import uiautomator2 as u2
                    d = u2.connect(phone.device_id)
                    retry_btn = d(textContains="Thử lại")
                    if retry_btn.exists:
                        print("🔄 Phát hiện bảng thiết lập Tiếng Việt → Tự động bấm 'Thử lại'...")
                        retry_btn.click()
                        last_empty_notice = time.monotonic()
                        time.sleep(3.0)
                        request_detect()
                        continue
                except Exception:
                    pass
                print("[detect] Đang chờ màn hình đăng ký Facebook tải xong...")
                last_empty_notice = time.monotonic()
            time.sleep(1.0)
            request_detect()
            continue

        last_empty_notice = 0.0
        dbg(f"🔍 Predictions: {list(js_predictions.keys())}", level=1)

        if "button_loading" in js_predictions or js_predictions.keys() == {"page_loading"}:
            dbg("⏳ Facebook đang xử lý (loading)... đợi 1.5s", level=1)
            thoat = max(0, thoat - 1)
            time.sleep(1.5)
            request_detect()
            continue

        handled = False

        # ====== 0) MÀN HÌNH ĐĂNG NHẬP (FALLBACK BẤM 'TẠO TÀI KHOẢN MỚI' / 'CREATE NEW ACCOUNT') ======
        if not startup_action:
            if any(k in js_predictions for k in ["page_dang_nhap", "dang_dang_xuat", "button_tao_tai_khoan_moi", "facebook", "dang_xuat_1"]):
                try:
                    import uiautomator2 as u2
                    d_dev = u2.connect(phone.device_id)
                    for sel in (
                        d_dev(descriptionContains="Create new account"),
                        d_dev(textContains="Create new account"),
                        d_dev(descriptionContains="Tạo tài khoản mới"),
                        d_dev(textContains="Tạo tài khoản mới"),
                        d_dev(textContains="Tạo tài khoản"),
                        d_dev(textContains="Bắt đầu"),
                        d_dev(descriptionContains="Bắt đầu"),
                    ):
                        if sel.exists:
                            label = sel.info.get("text") or sel.info.get("contentDescription")
                            print(f"👉 [Katana Startup] Phát hiện nút '{label}' -> Bấm để bắt đầu đăng ký...")
                            sel.click()
                            time.sleep(2.5)
                            request_detect()
                            handled = True
                            thoat = 0
                            break
                    if handled:
                        continue
                except Exception:
                    pass

        # ====== 1) MÀN HÌNH BẮT ĐẦU: CHẤM ĐIỂM + XÁC NHẬN NHIỀU KHUNG ======
        if startup_action:
            startup_policy.mark_action_done(startup_action.target)
            dbg(f"🧠 {startup_action.state}: {startup_action.reason}, score={startup_action.score:.2f}", level=1)
            tap_and_detect(startup_action.x, startup_action.y)
            dbg(f"✅ Nhấn {startup_action.target}", level=1)
            handled = True
            continue

        # ====== 2) NHẬP HỌ TÊN ======
        name_screen = all(k in js_predictions for k in ["input_ten", "input_ho", "next"])
        if not name_screen:
            name_submission_pending_at = None
        if name_screen:
            if name_submission_pending_at is not None:
                elapsed_name = time.monotonic() - name_submission_pending_at
                if elapsed_name < 6.0:
                    time.sleep(0.6)
                    continue
                if elapsed_name < 12.0:
                    dbg("⏳ Màn hình họ tên chuyển chậm → nhấn lại nút Tiếp...", level=1)
                    cx, cy, *_ = js_predictions["next"]["box"]
                    tap_and_detect(cx, cy)
                    time.sleep(1.5)
                    continue
                dbg("🔄 Nhập lại họ tên do màn hình chưa chuyển...", level=1)
                name_submission_pending_at = None

            hx, hy, *_ = js_predictions["input_ho"]["box"]
            phone.tap(float(hx), float(hy)); time.sleep(0.4)
            phone.input_text(ho, True, field_index=0); time.sleep(UI_DELAY_TYPE)

            tx, ty, *_ = js_predictions["input_ten"]["box"]
            phone.tap(float(tx), float(ty)); time.sleep(0.4)
            phone.input_text(name, True, field_index=1); time.sleep(UI_DELAY_TYPE)

            time.sleep(0.4)
            cx, cy, *_ = js_predictions["next"]["box"]
            tap_and_detect(cx, cy)
            name_submission_pending_at = time.monotonic()
            dbg("✅ Nhập họ tên xong", level=1)
            handled = True
            continue

        # ====== 3) FORM HỎI 'MUỐN DÙNG TẠO TÀI KHOẢN' ======
        if all(k in js_predictions for k in ["form_muon_dung_tao_tai_khoan", "tiep_tuc_tao_tai_khoan", "dung_tao_tai_khoan", "comeback"]):
            cx, cy, *_ = js_predictions["dung_tao_tai_khoan"]["box"]
            tap_and_detect(cx, cy)
            dbg("❌ Chọn 'Đừng tạo tài khoản'", level=1)
            handled = True
            continue

        # ====== 4) NGÀY THÁNG NĂM SINH ======
        if all(k in js_predictions for k in ["ngay_thang_nam_sinh", "input_ngay_thang_nam_sinh"]):
            # nếu đã nhập đủ trước đó → next
            if all(k in history for k in ["input_ngay_sinh", "input_thang_sinh", "input_nam_sinh", "set"]):
                if "next" in js_predictions:
                    cx, cy, *_ = js_predictions["next"]["box"]
                    tap_and_detect(cx, cy)
                    dbg("✅ Đã nhập ngày-tháng-năm → Next", level=1)
                    history.clear()
                else:
                    dbg("⚠️ Không thấy nút 'next'", level=1)
                handled = True
                continue

            # nếu chưa có các input con -> mở picker
            if all(k not in js_predictions for k in ["input_ngay_sinh", "input_thang_sinh", "input_nam_sinh", "set"]):
                cx, cy, *_ = js_predictions["input_ngay_thang_nam_sinh"]["box"]
                tap_and_detect(cx, cy)
                dbg("✅ Mở input ngày-tháng-năm", level=1)
                handled = True
                continue

            # đảm bảo history là list
            if not isinstance(history, list):
                history = []

            if "input_ngay_sinh" not in history and "input_ngay_sinh" in js_predictions:
                cx, cy, *_ = js_predictions["input_ngay_sinh"]["box"]
                long_press_and_detect(cx, cy, 2000)
                phone.delete_left(2); phone.input_text(ngay_sinh); time.sleep(UI_DELAY_TYPE)
                history.append("input_ngay_sinh")
                handled = True
                continue

            if "input_thang_sinh" not in history and "input_thang_sinh" in js_predictions:
                cx, cy, *_ = js_predictions["input_thang_sinh"]["box"]
                long_press_and_detect(cx, cy, 2000)
                phone.delete_left(5); phone.input_text("thg " + thang_sinh); time.sleep(UI_DELAY_TYPE)
                history.append("input_thang_sinh")
                handled = True
                continue

            if "input_nam_sinh" not in history and "input_nam_sinh" in js_predictions:
                cx, cy, *_ = js_predictions["input_nam_sinh"]["box"]
                long_press_and_detect(cx, cy, 2000)
                phone.delete_left(4); phone.input_text(nam_sinh); time.sleep(UI_DELAY_TYPE)
                history.append("input_nam_sinh")
                handled = True
                continue

            if "set" in js_predictions and "set" not in history:
                cx, cy, *_ = js_predictions["set"]["box"]
                tap_and_detect(cx, cy)
                history.append("set")
                dbg("✅ Set ngày-tháng-năm sinh", level=1)
                handled = True
                continue

        # ====== 5) GIỚI TÍNH ======
        if all(k in js_predictions for k in ["form_gioi_tinh", "form_nu", "form_nam", "next"]):
            if gtinh == "Nam":
                cx, cy, *_ = js_predictions["form_nam"]["box"]
                tap_and_detect(cx, cy); dbg("✅ Chọn Nam", level=1)
            elif gtinh == "Nữ":
                cx, cy, *_ = js_predictions["form_nu"]["box"]
                tap_and_detect(cx, cy); dbg("✅ Chọn Nữ", level=1)
            else:
                print(f"❌ Giới tính '{gtinh}' không hợp lệ!")
                handled = True
                continue
            time.sleep(0.5)
            cx, cy, *_ = js_predictions["next"]["box"]; tap_and_detect(cx, cy)
            handled = True
            continue

        # ====== 6) CHUYỂN ĐỔI SĐT/EMAIL (PHẦN 1: SĐT + nút chuyển email) ======
        if all(k in js_predictions for k in ["input_so_di_dong", "redirect_email"]):
            if not flags:
                flags = True
                handled = True
                continue

            if sdt_or_email == "sdt":
                cx, cy, w, h = js_predictions["input_so_di_dong"]["box"]
                tap_and_detect(cx, cy); phone.input_text(sdt_or_email, True); time.sleep(UI_DELAY_TYPE)
                if "next" in js_predictions:
                    cx2, cy2, *_ = js_predictions["next"]["box"]; tap_and_detect(cx2, cy2)
                dbg("✅ Nhập số điện thoại xong", level=1)

                # Nhập mật khẩu (giả định field phía trên/dưới)
                tap_and_detect(cx, cy - h); phone.input_text(matkhau, True); time.sleep(UI_DELAY_TYPE)
                tap_and_detect(cx, cy + h)
                flags = False
            else:
                cx, cy, *_ = js_predictions["redirect_email"]["box"]; tap_and_detect(cx, cy)
                dbg("✅ Chuyển sang email", level=1)
            handled = True
            continue

        # ====== 7) CHUYỂN ĐỔI EMAIL (PHẦN 2: email + nút chuyển sđt) ======
        if all(k in js_predictions for k in ["input_email", "redirect_so_dien_thoai"]):
            if sdt_or_email == "email":
                if time.monotonic() - email_submitted_at < 6.0:
                    dbg("⏳ Đã nhập Email và bấm Tiếp, đang đợi chuyển sang màn Mật khẩu...", level=1)
                    time.sleep(1.5)
                    request_detect()
                    continue
                if not tempEmail:
                    tempEmail = get_temp_email()
                cx, cy, *_ = js_predictions["input_email"]["box"]
                phone.tap(float(cx), float(cy))
                time.sleep(0.4)
                phone.input_text(tempEmail["email"], True, field_index=0)
                time.sleep(0.5)
                if "next" in js_predictions:
                    nx, ny, *_ = js_predictions["next"]["box"]
                    tap_and_detect(nx, ny, delay=2.5)
                    email_submitted_at = time.monotonic()
                    dbg(f"✅ Nhập email ({tempEmail['email']}) xong → Next", level=1)
            else:
                cx, cy, *_ = js_predictions["redirect_so_dien_thoai"]["box"]
                tap_and_detect(cx, cy)
                dbg("✅ Chuyển sang số điện thoại", level=1)
            handled = True
            continue

        # ====== 8) TẠO MẬT KHẨU (UI RIÊNG) ======
        if ("input_mat_khau" in js_predictions) and ("next" in js_predictions):
            if time.monotonic() - password_submitted_at < 6.0:
                dbg("⏳ Đã nhập Mật khẩu và bấm Tiếp, đang đợi chuyển trang...", level=1)
                time.sleep(1.5)
                request_detect()
                continue
            dbg("🧠 Màn hình nhập mật khẩu", level=1)

            cx, cy, *_ = js_predictions["input_mat_khau"]["box"]
            phone.tap(float(cx), float(cy))
            time.sleep(0.4)

            phone.input_text(matkhau, True, field_index=0)
            time.sleep(0.5)

            # Nhấn Next
            nx, ny, *_ = js_predictions["next"]["box"]
            tap_and_detect(nx, ny, delay=2.5)
            password_submitted_at = time.monotonic()
            dbg(f"✅ Đã nhập mật khẩu ({matkhau}) & Tiếp theo", level=1)

            handled = True
            comeback_only_count = 0
            continue

        # ====== 8.5) XỬ LÝ NHANH HỘP THOẠI CHẶN: 'KHÔNG THỂ TẠO TÀI KHOẢN' ======
        try:
            import uiautomator2 as u2
            d_err = u2.connect(phone.device_id)
            if d_err(textContains="Không thể tạo tài khoản").exists or d_err(textContains="Can't create account").exists:
                print("🚫 Facebook báo 'Không thể tạo tài khoản' (IP hiện tại đang bị Facebook chặn tạm thời)!")
                for b_name in ["OK", "Đồng ý", "Đóng"]:
                    b_obj = d_err(text=b_name)
                    if b_obj.exists:
                        b_obj.click()
                        time.sleep(1.0)
                        break
                print("👉 Tự động làm sạch Facebook, đổi thông số thiết bị & gắn Proxy xoay mới...")
                tempEmail = None
                ho, name, birth_date = prompt_profile()
                ngay_sinh, thang_sinh, nam_sinh = (
                    str(birth_date.day), str(birth_date.month), str(birth_date.year)
                )
                matkhau = generate_random_password()
                history.clear()
                flags = False
                startup_policy = StartupPolicy()
                dong_y_clicked_at = 0.0
                dong_y_click_count = 0
                phone.reset_facebook_app()
                request_detect()
                continue
        except Exception:
            pass

        # ====== 9) ĐỒNG Ý ĐIỀU KHOẢN ======
        is_terms_screen = (
            "dong_y" in js_predictions or
            all(k in js_predictions for k in ["page_dong_y", "ban_da_co_tai_khoan"]) or
            ("page_dong_y" in js_predictions and "next" not in js_predictions)
        )
        if is_terms_screen:
            if time.monotonic() - dong_y_clicked_at < 10.0:
                dbg("⏳ Đã bấm Đồng ý điều khoản, đang chờ Facebook tạo tài khoản...", level=1)
                time.sleep(2.0)
                request_detect()
                continue
            if dong_y_click_count >= 3:
                print("🚫 Facebook báo 'Không thể tạo tài khoản' (IP mạng đã chạm giới hạn hoặc dính GSF ID)!")
                print("👉 Tool đang tự động xóa sạch Google Play Services (GSF ID) + đổi IMEI/Model máy ảo mới...")
                print("💡 LƯU Ý QUAN TRỌNG: Hãy ĐỔI IP MẠNG (Reset Modem Wi-Fi / Bật tắt 4G / Thêm Proxy vào proxies.txt) để tiếp tục tạo SLL!")
                tempEmail = None
                ho, name, birth_date = prompt_profile()
                ngay_sinh, thang_sinh, nam_sinh = (
                    str(birth_date.day), str(birth_date.month), str(birth_date.year)
                )
                matkhau = generate_random_password()
                history.clear()
                flags = False
                startup_policy = StartupPolicy()
                dong_y_clicked_at = 0.0
                dong_y_click_count = 0
                phone.reset_facebook_app()
                request_detect()
                continue

            clicked = False
            if "dong_y" in js_predictions:
                cx, cy, *_ = js_predictions["dong_y"]["box"]
                tap_and_detect(cx, cy)
                clicked = True
            else:
                try:
                    import uiautomator2 as u2
                    d_btn = u2.connect(phone.device_id)
                    btn = d_btn(textContains="Tôi đồng ý")
                    if not btn.exists:
                        btn = d_btn(textContains="đồng ý")
                    if not btn.exists:
                        btn = d_btn(textContains="I agree")
                    if btn.exists:
                        btn.click()
                        clicked = True
                        time.sleep(1.0)
                        request_detect()
                except Exception:
                    pass

            if clicked:
                dong_y_clicked_at = time.monotonic()
                dong_y_click_count += 1
                dbg(f"✅ Đồng ý điều khoản (lần {dong_y_click_count}, đợi Facebook xử lý...)", level=1)
                time.sleep(2.5)
                handled = True
                continue

        # ====== 10) NHẬP MÃ XÁC NHẬN ======
        if all(k in js_predictions for k in ["nhap_ma_xac_nhan", "input_ma_xac_nhan", "next"]) and not tempEmail:
            print("🔄 Phát hiện màn hình Nhập mã xác nhận cũ (chưa có phiên email) → Làm mới Facebook...")
            phone.reset_facebook_app()
            request_detect()
            continue

        if all(k in js_predictions for k in ["nhap_ma_xac_nhan", "input_ma_xac_nhan", "next"]) and tempEmail:
            dbg("🧠 Màn hình nhập mã xác nhận", level=1)
            try:
                ma_xac_nhan = read_email_by_id(tempEmail)
            except Exception as exc:
                print(f"⚠️ {exc} → Bỏ qua email này, làm mới Facebook để tạo nick mới...")
                tempEmail = None
                ho, name, birth_date = prompt_profile()
                ngay_sinh, thang_sinh, nam_sinh = (
                    str(birth_date.day), str(birth_date.month), str(birth_date.year)
                )
                matkhau = generate_random_password()
                history.clear()
                flags = False
                startup_policy = StartupPolicy()
                phone.reset_facebook_app()
                request_detect()
                continue

            cx, cy, *_ = js_predictions["input_ma_xac_nhan"]["box"]
            phone.tap(float(cx), float(cy))
            time.sleep(0.5)
            phone.input_text(ma_xac_nhan, True, field_index=0)
            time.sleep(0.8)
            nx, ny, *_ = js_predictions["next"]["box"]
            tap_and_detect(nx, ny, delay=2.5)
            dbg(f"✅ Nhập mã: {ma_xac_nhan} → Tiếp theo (đợi 15s cho Facebook kích hoạt nick hoàn tất...)", level=1)

            # LƯU NGAY LẬP TỨC VÀO registered_accounts.txt ĐỂ KHÔNG BAO GIỜ BỊ MẤT TÀI KHOẢN
            from datetime import datetime
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            uid = tempEmail.get("uid", "") or "NO_UID"
            reg_email = tempEmail.get("email", "")
            acc_file = PROJECT_ROOT / "registered_accounts.txt"
            initial_line = (
                f"{uid}|{matkhau}|{reg_email}|{ho} {name}|"
                f"{ngay_sinh}/{thang_sinh}/{nam_sinh}|OTP:{ma_xac_nhan}|DIE|{now_str}|{now_str}|CHƯA KHÁNG\n"
            )
            try:
                with open(acc_file, "a", encoding="utf-8") as f:
                    f.write(initial_line)
                print(f"💾 [LƯU NGAY] ĐÃ GHI NHẬN TÀI KHOẢN VÀO {acc_file.name}: {reg_email} | Pass: {matkhau} | OTP: {ma_xac_nhan}")
            except Exception as e_save:
                print(f"⚠️ Lỗi lưu tạm tài khoản: {e_save}")
            # Theo dõi liên tục sau khi submit OTP để phát hiện Checkpoint 282 hoặc Bảng tin (LIVE) trong 45s
            print("\n" + "-" * 60)
            print("⏳ Đang theo dõi màn hình sau đăng ký để phát hiện 282 (Katana) trong 45s...")
            print("-" * 60)

            appeal_status = "N/A - LIVE"
            account_status = "LIVE"
            is_282 = False

            import uiautomator2 as u2
            d_chk = None
            try:
                d_chk = u2.connect(phone.device_id)
            except Exception:
                pass

            t_monitor = time.time()
            while time.time() - t_monitor < 45:
                # 1. Tự động xử lý nút popup 'Lưu thông tin đăng nhập'
                if d_chk:
                    try:
                        for btn_luu in (d_chk(textContains="Lưu"), d_chk(textContains="Save")):
                            if btn_luu.exists:
                                btn_luu.click()
                                print("✅ Đã bấm Lưu thông tin đăng nhập")
                                time.sleep(2)
                                break
                    except Exception:
                        pass

                request_detect()
                with pred_lock:
                    cur_preds = dict(shared_predictions)

                # 2. Kiểm tra qua YOLO
                if "tai_khoan_bi_khoa" in cur_preds or "page_help" in cur_preds:
                    is_282 = True
                    print("🚨 [YOLO] Phát hiện tài khoản bị khóa / checkpoint 282!")
                    break

                # 3. Kiểm tra qua UI Automator XML
                if d_chk:
                    try:
                        xml_c = d_chk.dump_hierarchy().lower()
                        norm_c = xml_c.replace("’", "'").replace("`", "'")

                        if ("confirm" in norm_c and "human" in norm_c) or any(k in norm_c for k in [
                            "confirm you're human",
                            "xác nhận bạn là người thật", "30 seconds",
                            "chúng tôi đã đình chỉ", "tài khoản của bạn đã bị đình chỉ",
                            "we suspended your account",
                            "không đồng ý với quyết định", "disagree with decision",
                            "enter the text from the image", "upload a verification selfie",
                            "tải lên hình ảnh", "type the text", "security check",
                            "chúng tôi đã tạm ngừng", "bị tạm ngừng"
                        ]):
                            is_282 = True
                            print("🚨 [XML] Phát hiện màn hình Đình chỉ / Xác minh 282 trên Katana!")
                            break

                        # Nếu đã vào Bảng tin, trang cá nhân, hoặc Thêm ảnh đại diện -> Chắc chắn LIVE
                        if any(k in norm_c for k in [
                            "bảng tin", "news feed", "tìm bạn bè", "bỏ qua", "skip",
                            "thêm ảnh đại diện", "add a profile picture", "bạn đang nghĩ gì",
                            "chào mừng bạn đến với facebook"
                        ]):
                            print("🎉 Tài khoản đã vào Bảng tin / Màn hình chính thành công (LIVE)!")
                            is_282 = False
                            account_status = "LIVE"
                            appeal_status = "N/A - LIVE"
                            break
                    except Exception:
                        pass

                time.sleep(2.0)

            if is_282:
                # Kiểm tra nếu là dạng Video Selfie trên Katana
                is_video_selfie = False
                if d_chk:
                    try:
                        xml_v = d_chk.dump_hierarchy().lower()
                        if any(w in xml_v for w in ["video selfie", "quay video", "xác nhận bạn là người thật", "người thật để sử dụng"]):
                            is_video_selfie = True
                    except Exception:
                        pass

                if is_video_selfie:
                    print("📹 Phát hiện Checkpoint 282 trên Facebook Katana!")
                    print("💡 Katana yêu cầu quay video selfie (không thể nộp ảnh trực tiếp trên Katana).")
                    print("👉 Tự động lưu trạng thái 'CHƯA KHÁNG' để kháng hàng loạt siêu tốc qua Facebook Lite trên GUI!")
                    appeal_status = "CHƯA KHÁNG"
                    account_status = "DIE"
                elif GLOBAL_DO_APPEAL and auto_khang_282:
                    print("\n" + "=" * 60)
                    print(f"🚨 PHÁT HIỆN CHECKPOINT 282 (KATANA)! TỰ ĐỘNG KÍCH HOẠT OMOCAPTCHA AI & NỘP SELFIE...")
                    print("=" * 60)
                    try:
                        appeal_res = auto_khang_282(device_id=phone.device_id, timeout=150)
                        if appeal_res is True:
                            appeal_status = "ĐÃ KHÁNG"
                            account_status = "DIE"
                            print(f"🎉 ĐÃ NỘP KHÁNG 282 THÀNH CÔNG CHO NICK: {tempEmail.get('email', '')}!")
                        else:
                            appeal_status = "KHÁNG THẤT BẠI"
                            account_status = "DIE"
                            print(f"⚠️ Kháng 282 chưa hoàn tất cho nick: {tempEmail.get('email', '')}.")
                    except Exception as ex_khang:
                        appeal_status = "KHÁNG THẤT BẠI"
                        account_status = "DIE"
                        print(f"⚠️ Lỗi kháng 282: {ex_khang}")
                else:
                    appeal_status = "CHƯA KHÁNG"
                    account_status = "DIE"
                    print("⚡ [CHẾ ĐỘ KHÔNG KHÁNG] Phát hiện Checkpoint 282 -> Lưu trạng thái 'CHƯA KHÁNG' và bỏ qua bước nộp kháng.")
            else:
                print(f"🎉 TÀI KHOẢN ĐÃ VÀO THẲNG MẠNG XÃ HỘI (LIVE)! Không bị checkpoint 282.")
                appeal_status = "N/A - LIVE"
                account_status = "LIVE"

            try:
                from datetime import datetime
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                uid = tempEmail.get("uid", "") or "NO_UID"
                reg_email = tempEmail.get("email", "")
                acc_file = PROJECT_ROOT / "registered_accounts.txt"
                # Cập nhật lại trạng thái dòng tài khoản đã lưu
                if acc_file.exists():
                    all_lines = acc_file.read_text(encoding="utf-8").splitlines()
                    updated = False
                    for i in reversed(range(len(all_lines))):
                        if reg_email in all_lines[i]:
                            parts = all_lines[i].split("|")
                            if len(parts) >= 10:
                                parts[6] = account_status
                                parts[8] = now_str
                                parts[9] = appeal_status
                                all_lines[i] = "|".join(parts)
                                updated = True
                                break
                    if updated:
                        acc_file.write_text("\n".join(all_lines) + "\n", encoding="utf-8")
                        print(f"🔄 [CẬP NHẬT] Đã cập nhật trạng thái nick {reg_email} -> {appeal_status} ({account_status})")
                    else:
                        acc_line = (
                            f"{uid}|{matkhau}|{reg_email}|{ho} {name}|"
                            f"{ngay_sinh}/{thang_sinh}/{nam_sinh}|OTP:{ma_xac_nhan}|{account_status}|{now_str}|{now_str}|{appeal_status}\n"
                        )
                        with open(acc_file, "a", encoding="utf-8") as f:
                            f.write(acc_line)
            except Exception as exc:
                dbg(f"⚠️ Lỗi cập nhật tài khoản: {exc}", level=1)
            tempEmail = None

            if not hasattr(handle_actions, "completed_count"):
                handle_actions.completed_count = 0
            handle_actions.completed_count += 1

            if GLOBAL_LOOPS > 0 and handle_actions.completed_count >= GLOBAL_LOOPS:
                print(f"\n🎉 KẾT THÚC ĐỢT CHẠY! Đã hoàn tất đủ {handle_actions.completed_count}/{GLOBAL_LOOPS} nick.")
                stop_signal = True
                break

            if os.getenv("AUTO_LOOP_REG", "1") == "1":
                print(f"🔄 Hoàn tất nick #{handle_actions.completed_count}! Đang làm sạch và xoay thiết bị cho nick tiếp theo...")
                if GLOBAL_PROXY_IDX is not None and rotate_proxy_and_update_postern:
                    try:
                        print(f"🔄 Đang xoay IP Proxy mới cho thiết bị [{phone.device_id}]...")
                        rotate_proxy_and_update_postern(phone.device_id, GLOBAL_PROXY_IDX)
                    except Exception as ex_p:
                        print(f"⚠️ Lỗi xoay proxy: {ex_p}")

                ho, name, birth_date = prompt_profile()
                ngay_sinh, thang_sinh, nam_sinh = (
                    str(birth_date.day), str(birth_date.month), str(birth_date.year)
                )
                if GLOBAL_PWD_MODE == "custom" and GLOBAL_CUSTOM_PWD:
                    matkhau = GLOBAL_CUSTOM_PWD
                else:
                    matkhau = generate_random_password()
                history.clear()
                flags = False
                startup_policy = StartupPolicy()
                name_submission_pending_at = None
                email_submitted_at = 0.0
                password_submitted_at = 0.0
                dong_y_clicked_at = 0.0
                dong_y_click_count = 0
                phone.reset_facebook_app()
                request_detect()

            handled = True
            continue

        # ====== 11) LƯU THÔNG TIN ĐĂNG NHẬP ======
        if all(k in js_predictions for k in ["button_luu_thong_tin_dang_nhap", "luu_thong_tin_dang_nhap"]):
            cx, cy, *_ = js_predictions["button_luu_thong_tin_dang_nhap"]["box"]; tap_and_detect(cx, cy)
            dbg("✅ Lưu thông tin đăng nhập", level=1)
            handled = True
            continue

        # ====== 12) TÀI KHOẢN BỊ KHOÁ / TRỢ GIÚP ======
        if all(k in js_predictions for k in ["tai_khoan_bi_khoa", "help"]):
            cx, cy, *_ = js_predictions["help"]["box"]; tap_and_detect(cx, cy)
            dbg("❗ Tài khoản bị khoá → Help", level=1)
            handled = True
            continue

        # ====== 13) ĐĂNG XUẤT ======
        if all(k in js_predictions for k in ["page_dang_xuat", "dang_xuat_2"]):
            cx, cy, *_ = js_predictions["dang_xuat_2"]["box"]; tap_and_detect(cx, cy)
            dbg("✅ Trang đăng xuất", level=1)
            handled = True
            continue

        if all(k in js_predictions for k in ["dang_xuat_1", "comeback"]):
            cx, cy, *_ = js_predictions["dang_xuat_1"]["box"]; tap_and_detect(cx, cy)
            dbg("🔄 Đăng xuất bước 1", level=1)
            handled = True
            continue

        # ====== 14) COME BACK / LOGIN BY GOOGLE ======
        if all(k in js_predictions for k in ["login_by_google", "comeback"]):
            cx, cy, *_ = js_predictions["comeback"]["box"]
            tap_and_detect(cx, cy)
            dbg("🔄 Comeback (có login_by_google)", level=1)
            handled = True
            comeback_only_count = 0
            continue

        # ====== 15) FALLBACK / THOÁT AN TOÀN ======
        if not handled:
            thoat += 1

            # Tự động bấm 'Làm mới' nếu Facebook văng màn hình "Trang này hiện không hiển thị"
            if thoat in (4, 8, 14):
                if hasattr(phone, "check_and_click_error_refresh") and phone.check_and_click_error_refresh():
                    dbg("🔄 Đã bấm nút Làm mới màn hình lỗi mạng", level=1)
                    thoat = 0
                    time.sleep(2)
                    continue

            # Nếu đang ở màn hình Giới tính mà nút Tiếp bị biến thành vòng quay spinner
            if any(k in js_predictions for k in ["form_gioi_tinh", "form_nu", "form_nam"]) and thoat in (8, 16):
                dbg("🔄 Màn hình Giới tính chờ phản hồi mạng lâu → Chạm lại nút Tiếp...", level=1)
                screen_w = INFER_MAX_W if 'INFER_MAX_W' in globals() else 720
                screen_h = INFER_MAX_H if 'INFER_MAX_H' in globals() else 1280
                tap_and_detect(screen_w // 2, int(screen_h * 0.71))
                continue

            # 1) Nếu có nút 'thoat' thì ưu tiên thoát khi đã lặp vài vòng
            if "thoat" in js_predictions and thoat >= 3:
                cx, cy, *_ = js_predictions["thoat"]["box"]
                tap_and_detect(cx, cy)
                dbg("🛑 Thao tác thoát", level=1)
                handled = True
                thoat = 0
                comeback_only_count = 0
                continue

            # 2) Nếu bị đứng ở màn hình có nút 'next' quá 6 vòng (~10s), tự động bấm lại 'next'
            if "next" in js_predictions and thoat in (6, 12):
                cx, cy, *_ = js_predictions["next"]["box"]
                tap_and_detect(cx, cy)
                dbg("🔄 Tự động bấm lại nút 'Tiếp' do màn hình chờ lâu...", level=1)
                continue

            # 3) Nếu bị kẹt quá 40 vòng (~60s) không chuyển trang, tự động làm mới Facebook
            if thoat >= 40:
                print("🔄 Màn hình đứng quá 60 giây → Tự động làm mới ứng dụng Facebook...")
                tempEmail = None
                history.clear()
                flags = False
                startup_policy = StartupPolicy()
                thoat = 0
                comeback_only_count = 0
                phone.reset_facebook_app()
                request_detect()
                continue

            # 4) Nếu CHỈ có mỗi 'comeback' → cần thấy liên tiếp nhiều vòng mới ấn
            keys = list(js_predictions.keys())
            if keys == ["comeback"]:
                comeback_only_count += 1
                time.sleep(1.0)
                dbg(f"⏳ Chỉ thấy 'comeback' (count={comeback_only_count}/{COMEBACK_CONFIRM_ROUNDS})", level=1)
                if comeback_only_count >= COMEBACK_CONFIRM_ROUNDS:
                    cx, cy, *_ = js_predictions["comeback"]["box"]
                    tap_and_detect(cx, cy)
                    dbg("🔄 Comeback (đủ số lần xác nhận)", level=1)
                    handled = True
                    thoat = 0
                    comeback_only_count = 0
                    continue
            elif all(k in js_predictions for k in ["page_dong_y", "comeback"]):
                comeback_only_count += 1
                time.sleep(1.5)
                dbg(f"⏳ 'page_dong_y' + 'comeback' (count={comeback_only_count}/5)", level=1)
                if comeback_only_count >= 5:
                    cx, cy, *_ = js_predictions["comeback"]["box"]
                    tap_and_detect(cx, cy)
                    dbg("🔄 Comeback (đủ xác nhận với page_dong_y)", level=1)
                    handled = True
                    thoat = 0
                    comeback_only_count = 0
                    continue
            else:
                comeback_only_count = 0

            if thoat >= 3 and not handled:
                dbg("⏳ Đang đợi màn hình tiếp theo...", level=1)
            time.sleep(1.0)
            request_detect()
        else:
            thoat = 0
            comeback_only_count = 0

# ========================== MAIN ==========================
if __name__ == "__main__":
    import argparse
    import base64

    parser = argparse.ArgumentParser(description="Facebook Katana Auto-Reg with YOLO AI & Auto-Appeal 282")
    parser.add_argument("device_pos", nargs="?", default=None, help="ADB Device ID (positional)")
    parser.add_argument("--device", default=None, help="ADB Device ID (--device)")
    parser.add_argument("--loops", type=int, nargs="?", const=0, default=0, help="Số lượng nick cần tạo (0 = Vô hạn)")
    parser.add_argument("--proxy-idx", type=int, default=None, help="Thứ tự Proxy Key (0 = Key 1, 1 = Key 2)")
    parser.add_argument("--appeal", dest="appeal", action="store_true", default=True, help="Bật tự động kháng 282")
    parser.add_argument("--no-appeal", dest="appeal", action="store_false", help="Tắt kháng 282, chỉ reg thuần")
    parser.add_argument("--pwd-mode", default="random", choices=["random", "custom"], help="Chế độ mật khẩu")
    parser.add_argument("--custom-pwd", default="MatKhau2026VN", help="Mật khẩu cố định tùy chỉnh")
    parser.add_argument("--custom-pwd-b64", default="", help="Mật khẩu base64 chống lỗi shell")
    parser.add_argument("--mail-source", default="auto", choices=["auto", "hotmail", "freemail"], help="Nguồn mail")
    parser.add_argument("--mail-domain", default="all", help="Đuôi domain free mail")
    args, unknown = parser.parse_known_args()

    GLOBAL_DEVICE_ID = args.device or args.device_pos or os.getenv("ADB_DEVICE_ID") or "127.0.0.1:5555"
    GLOBAL_PROXY_IDX = args.proxy_idx
    GLOBAL_LOOPS = args.loops
    GLOBAL_DO_APPEAL = args.appeal
    GLOBAL_PWD_MODE = args.pwd_mode
    GLOBAL_MAIL_SOURCE = args.mail_source
    GLOBAL_MAIL_DOMAIN = args.mail_domain
    if not GLOBAL_MAIL_DOMAIN or "ngẫu nhiên" in GLOBAL_MAIL_DOMAIN.lower() or "tất cả" in GLOBAL_MAIL_DOMAIN.lower() or "(" in GLOBAL_MAIL_DOMAIN:
        GLOBAL_MAIL_DOMAIN = "all" 

    if args.custom_pwd_b64:
        try:
            GLOBAL_CUSTOM_PWD = base64.b64decode(args.custom_pwd_b64.encode("ascii")).decode("utf-8")
        except Exception:
            GLOBAL_CUSTOM_PWD = args.custom_pwd
    else:
        GLOBAL_CUSTOM_PWD = args.custom_pwd

    # Xoay Proxy cho thiết bị trước khi bắt đầu nếu có chỉ định proxy
    if GLOBAL_PROXY_IDX is not None and rotate_proxy_and_update_postern:
        try:
            print(f"🔄 [Khởi đầu] Đang kiểm tra và xoay Proxy #{GLOBAL_PROXY_IDX + 1} cho thiết bị [{GLOBAL_DEVICE_ID}]...")
            rotate_proxy_and_update_postern(GLOBAL_DEVICE_ID, GLOBAL_PROXY_IDX)
        except Exception as ex_p:
            print(f"⚠️ Lưu ý khi xoay proxy khởi đầu: {ex_p}")

    ho, name, birth_date = prompt_profile()
    ngay_sinh, thang_sinh, nam_sinh = (
        str(birth_date.day), str(birth_date.month), str(birth_date.year)
    )
    if GLOBAL_PWD_MODE == "custom" and GLOBAL_CUSTOM_PWD:
        matkhau = GLOBAL_CUSTOM_PWD
    else:
        matkhau = generate_random_password()

    loop_label = "VÔ HẠN (Đóng cửa sổ để dừng)" if (GLOBAL_LOOPS <= 0 or GLOBAL_LOOPS >= 99999) else f"{GLOBAL_LOOPS} NICK"
    appeal_label = "🛡️ BẬT (Tự động giải Captcha AI & Nộp Selfie khi dính Checkpoint)" if GLOBAL_DO_APPEAL else "⚡ TẮT (Chỉ Reg & Lưu Nick - Luồng Cũ)"
    print("=" * 65)
    print("🚀 KHỞI ĐỘNG AUTO REG FACEBOOK KATANA (AI YOLOV11)")
    print(f"📱 Thiết bị: [{GLOBAL_DEVICE_ID}]")
    print(f"🎯 Số vòng chạy: {loop_label}")
    print(f"🛡️ Chế độ Kháng 282: {appeal_label}")
    if GLOBAL_PROXY_IDX is not None:
        print(f"🔑 Proxy Key: #{GLOBAL_PROXY_IDX + 1}")
    print("=" * 65)

    # 1) INIT ADB
    try:
        real_phone = adb.ADBController(id_device=GLOBAL_DEVICE_ID, debug=True, proxy_idx=GLOBAL_PROXY_IDX)
        phone = DryRunPhone(real_phone) if SAFE_DRY_RUN else real_phone
        if SAFE_DRY_RUN:
            print("SAFE_DRY_RUN dang bat: app chi chup/detect/log, khong thao tac tren dien thoai.")
        else:
            print("Che do thao tac that dang bat: lenh tap/nhap se duoc gui den dien thoai.")
    except Exception as exc:
        print(f"Khong the khoi tao ADB: {exc}")
        print("Hay bat USB debugging, ket noi dien thoai va chay: adb devices -l")
        sys.exit(1)

    # 2) CHỈ KHI ADB OK MỚI LOAD MÔ HÌNH (GIẢM CẢNH BÁO)
    os.environ.setdefault("INFERENCE_EXECUTION_PROVIDER", "CPUExecutionProvider")
    # Tắt bớt model phụ để giảm warning
    for k in [
        "PALIGEMMA_ENABLED","FLORENCE2_ENABLED","QWEN_2_5_ENABLED","CORE_MODEL_SAM_ENABLED",
        "CORE_MODEL_SAM2_ENABLED","CORE_MODEL_CLIP_ENABLED","CORE_MODEL_GAZE_ENABLED",
        "SMOLVLM2_ENABLED","DEPTH_ESTIMATION_ENABLED","CORE_MODEL_TROCR_ENABLED",
        "CORE_MODEL_GROUNDINGDINO_ENABLED","CORE_MODEL_YOLO_WORLD_ENABLED","CORE_MODEL_PE_ENABLED"
    ]:
        os.environ.setdefault(k, "False")

    model = load_ai_model()

    # 3) WARM-UP MODEL (cache graph)
    try:
        dummy = Image.fromarray(np.zeros((320, 320, 3), dtype=np.uint8))
        _ = model.infer(dummy)
    except Exception:
        pass

    # 4) KHỞI CHẠY THREADS & MAIN LOOP
    t_threads = []
    if DEBUG_VIS:
        t_display = threading.Thread(target=show_frame_thread, daemon=True)
        t_display.start(); t_threads.append(t_display)

    t_detect  = threading.Thread(target=detect_and_show, daemon=True)
    t_detect.start(); t_threads.append(t_detect)

    try:
        handle_actions()
    finally:
        stop_signal = True
