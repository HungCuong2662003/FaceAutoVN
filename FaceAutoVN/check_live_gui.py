# -*- coding: utf-8 -*-
"""
Giao diện Quản lý, Check Live & Kháng 282 Nick Facebook (PySide6)
Tính năng chính:
- Hiển thị danh sách nick từ registered_accounts.txt ra bảng có phân trang & checkbox chọn từng nick / chọn hàng loạt.
- Chọn nick linh hoạt: Chọn tất cả, Bỏ chọn, Chọn toàn bộ nick CHƯA KHÁNG, Chọn theo số lượng N nick (VD: 5, 10, 20 nick).
- Tích hợp luồng Kháng 282 tự động đa luồng / ngầm (Khang282Worker): Chạy trực tiếp trên các nick đã chọn, tự động giải Captcha bằng OMOCaptcha AI, nộp selfie, hiển thị tiến độ và cập nhật trạng thái thời gian thực.
- Đăng nhập nhanh vào LDPlayer: 1-click mở Facebook Lite, tự động điền Email/Mật khẩu và đăng nhập ngay để kiểm tra tài khoản thực tế.
- Bộ lọc đa chiều & tìm kiếm siêu tốc: Lọc theo Live/Die, Lọc theo Trạng thái Kháng 282 (CHƯA KHÁNG, ĐÃ KHÁNG, SAI PASS, THẤT BẠI, ĐÃ VỀ/LIVE), tìm kiếm UID/Email/Họ tên/Pass/Ngày reg...
- Check Live siêu tốc qua Graph API Picture (12 luồng): Tự động phát hiện nick đã kháng được Facebook mở lại (ĐÃ KHÁNG -> ĐÃ VỀ / LIVE).
- Xóa tài khoản linh hoạt: Xóa nick đã chọn, xóa nick DIE, xóa thủ công từng nick qua menu chuột phải.
- Xuất file Excel (.xlsx) theo đúng kết quả đang lọc với tùy chọn các cột cần xuất.
"""
import os
import sys
import json
import time
import secrets
import subprocess
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QPoint, QRect, QSize, QDate, QTimer
from PySide6.QtGui import QColor, QFont, QDesktopServices, QGuiApplication, QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QComboBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QFileDialog,
    QMessageBox,
    QProgressBar,
    QDialog,
    QPlainTextEdit,
    QFrame,
    QAbstractItemView,
    QListView,
    QCheckBox,
    QGridLayout,
    QMenu,
    QSpinBox,
    QInputDialog,
    QGroupBox,
    QRadioButton,
    QButtonGroup,
    QDateEdit,
    QLayout,
    QSizePolicy,
)

PROJECT_ROOT = Path(__file__).resolve().parent
ACC_FILE = PROJECT_ROOT / "registered_accounts.txt"
PROXIES_FILE = PROJECT_ROOT / "proxies.txt"
HOTMAIL_FILE = PROJECT_ROOT / "hotmail_list.txt"
OUTPUT_DIR = PROJECT_ROOT / "outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

try:
    from auto_launcher import scan_all_ld_tabs, launch_ld_tab, auto_fix_all_configs, count_proxy_keys
except Exception:
    pass


# Đường dẫn ADB & module dùng chung
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
from hotmail_otp import (
    load_hotmail_records_from_file,
    merge_hotmail_lines,
    normalize_hotmail_line,
    write_hotmail_template,
)
from ldplayer_paths import find_adb_path
from proxy_utils import mask_secret, parse_proxy_endpoint, redact_proxy_for_log


def read_proxy_lines() -> list[str]:
    if not PROXIES_FILE.exists():
        return []
    return [l.strip() for l in PROXIES_FILE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def save_proxy_lines(lines: list[str]):
    header = "# Proxy xoay - moi dong 1 key (kiot:/ww:/tm:/shoplike:) hoac IP:PORT\n"
    PROXIES_FILE.write_text(header + "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def read_hotmail_lines() -> list[str]:
    if not HOTMAIL_FILE.exists():
        return []
    res = []
    for raw in HOTMAIL_FILE.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        norm = normalize_hotmail_line(s)
        res.append(norm if norm else s)
    return res


def save_hotmail_lines(lines: list[str]):
    HOTMAIL_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def safe_proxy_display(entry: str) -> str:
    """Hiển thị proxy an toàn trên GUI/Log, ẩn mật khẩu và API key nhạy cảm."""
    s = (entry or "").strip()
    if not s:
        return ""
    low = s.lower()
    for pf in ("kiot-socks5:", "kiot:", "tm-socks5:", "tm:", "ww:", "shoplike:"):
        if low.startswith(pf):
            return f"{s.split(':', 1)[0]}:***"
    if s.startswith("UK-"):
        return "UK-***"
    return redact_proxy_for_log(s)

ADB_PATH = find_adb_path(PROJECT_ROOT)


def detect_online_ld_device(preferred: str = "127.0.0.1:5555") -> str | None:
    """Tìm thiết bị LDPlayer đang online qua ADB (hỗ trợ mọi tab 0, 1, 2...)."""
    try:
        r = subprocess.run([str(ADB_PATH), "devices"], capture_output=True, text=True, timeout=5)
        lines = (r.stdout or "").splitlines()[1:]
        online = [ln.strip().split()[0] for ln in lines if len(ln.strip().split()) >= 2 and ln.strip().split()[1] == "device"]
        if not online:
            for port in (5555, 5557):
                try:
                    subprocess.run([str(ADB_PATH), "connect", f"127.0.0.1:{port}"], capture_output=True, timeout=2)
                except Exception:
                    pass
            r2 = subprocess.run([str(ADB_PATH), "devices"], capture_output=True, text=True, timeout=5)
            lines = (r2.stdout or "").splitlines()[1:]
            online = [ln.strip().split()[0] for ln in lines if len(ln.strip().split()) >= 2 and ln.strip().split()[1] == "device"]

        if not online:
            return None
        normalized = []
        for dev in online:
            if dev.startswith("emulator-") and dev.split("-", 1)[1].isdigit():
                tcp_dev = f"127.0.0.1:{int(dev.split('-', 1)[1]) + 1}"
                if tcp_dev in online:
                    normalized.append(tcp_dev)
                    continue
            normalized.append(dev)
        if preferred in normalized:
            return preferred
        return normalized[0]
    except Exception:
        return None


def check_uid_live_api(uid: str) -> str:
    """Kiểm tra trạng thái LIVE / DIE của UID Facebook hoặc Username Instagram."""
    uid = (uid or "").strip()
    if not uid:
        return "UNKNOWN"
    if uid.isdigit():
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
    elif uid.upper().startswith("IG_"):
        ig_user = uid[3:].strip()
        try:
            res = requests.get(
                f"https://www.instagram.com/{ig_user}/",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                timeout=10,
            )
            if res.status_code == 200 and "Page Not Found" not in res.text:
                return "LIVE"
            elif res.status_code == 404:
                return "DIE"
            return "UNKNOWN"
        except Exception:
            return "UNKNOWN"
    return "UNKNOWN"


def get_account_links(acc: dict) -> tuple[str, str, str]:
    """
    Trả về (primary_link, fb_link, ig_link) cho tài khoản.
    Hỗ trợ cả Facebook, Instagram và tài khoản liên kết (FB & IG).
    """
    uid = (acc.get("uid") or "").strip()
    email = (acc.get("email") or "").strip()
    appeal_st = (acc.get("appeal_status") or "").upper()
    ig_raw = (acc.get("ig_username") or "").strip()

    fb_link = ""
    ig_link = ""

    # 1. Facebook link
    if uid.isdigit():
        fb_link = f"https://www.facebook.com/{uid}"

    # 2. Instagram username & link
    if uid.upper().startswith("IG_"):
        ig_user = uid[3:].strip()
        if ig_user:
            ig_link = f"https://www.instagram.com/{ig_user}/"
    elif ig_raw:
        ig_user = ig_raw.replace("IG_", "").strip()
        if ig_user:
            ig_link = f"https://www.instagram.com/{ig_user}/"
    elif "INSTAGRAM" in appeal_st or "IG" in appeal_st:
        if email and "@" in email:
            ig_user = email.split("@")[0].strip()
            ig_link = f"https://www.instagram.com/{ig_user}/"

    # 3. Primary link hiển thị ở bảng và xuất file
    if fb_link and ig_link:
        primary_link = f"{fb_link} | {ig_link}"
    elif fb_link:
        primary_link = fb_link
    elif ig_link:
        primary_link = ig_link
    else:
        primary_link = ""

    return primary_link, fb_link, ig_link


def get_account_type(acc: dict) -> str:
    """
    Xác định loại tài khoản: 'FB', 'IG', hoặc 'FB & IG'
    """
    _, fb_link, ig_link = get_account_links(acc)
    if fb_link and ig_link:
        return "FB & IG"
    if ig_link:
        return "IG"
    return "FB"


def parse_account_line(line: str) -> dict:
    """
    Hỗ trợ đọc linh hoạt cả định dạng mới lẫn định dạng cũ:
    UID|MatKhau|Email|HoTen|NgaySinh|OTP:xxxx|LIVE|NgayReg|LanCheckCuoi|TrangThaiKhang
    """
    parts = [p.strip() for p in line.strip().split("|")]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ig_username = ""

    if parts and "@" in parts[0]:
        email = parts[0]
        password = parts[1] if len(parts) > 1 else ""
        otp = parts[2].replace("OTP:", "") if len(parts) > 2 else ""
        fullname = parts[3] if len(parts) > 3 else ""
        dob = parts[4] if len(parts) > 4 else ""
        uid = "NO_UID"
        status = "UNKNOWN"
        reg_date = now_str
        last_check = ""
        appeal_status = "CHƯA KHÁNG"
    else:
        uid = parts[0] if len(parts) > 0 else "NO_UID"
        password = parts[1] if len(parts) > 1 else ""
        email = parts[2] if len(parts) > 2 else ""
        fullname = parts[3] if len(parts) > 3 else ""
        dob = parts[4] if len(parts) > 4 else ""
        otp = parts[5].replace("OTP:", "") if len(parts) > 5 else ""
        status = parts[6].upper() if len(parts) > 6 else "UNKNOWN"
        if status not in ("LIVE", "DIE", "UNKNOWN"):
            status = "UNKNOWN"
        reg_date = parts[7] if len(parts) > 7 and parts[7] else now_str
        last_check = parts[8] if len(parts) > 8 else ""
        appeal_status = parts[9] if len(parts) > 9 and parts[9] else ""
        if status == "DIE" and (not appeal_status or "LIVE" in appeal_status.upper()):
            appeal_status = "CHƯA KHÁNG"
        elif not appeal_status:
            appeal_status = "N/A - LIVE" if status == "LIVE" else "CHƯA KHÁNG"
        ig_username = parts[10] if len(parts) > 10 else ""
        if not ig_username and uid.upper().startswith("IG_"):
            ig_username = uid[3:]

    return {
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
        "ig_username": ig_username,
    }


def serialize_account(acc: dict) -> str:
    otp_str = f"OTP:{acc['otp']}" if acc.get("otp") else "OTP:"
    fields = [
        acc.get("uid", "NO_UID"),
        acc.get("password", ""),
        acc.get("email", ""),
        acc.get("fullname", ""),
        acc.get("dob", ""),
        otp_str,
        acc.get("status", "UNKNOWN"),
        acc.get("reg_date", ""),
        acc.get("last_check", ""),
        acc.get("appeal_status", "CHƯA KHÁNG"),
    ]
    if acc.get("ig_username") and not acc.get("uid", "").startswith("IG_"):
        fields.append(acc.get("ig_username"))
    return "|".join(fields)


# ==================== BACKGROUND WORKERS ====================
class CheckLiveWorker(QThread):
    """Luồng ngầm kiểm tra LIVE/DIE nhiều nick cùng lúc qua Graph API."""
    progress = Signal(int, int, int, str, str)  # (done_count, total, acc_index, status, check_time)
    finished_all = Signal(int, int)             # (live_count, die_count)

    def __init__(self, targets: list[tuple[int, str]], max_workers: int = 12):
        super().__init__()
        self.targets = targets  # list of (index_in_all_accounts, uid)
        self.max_workers = max_workers
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        total = len(self.targets)
        done = 0
        live_cnt = 0
        die_cnt = 0

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            future_map = {
                pool.submit(check_uid_live_api, uid): (idx, uid)
                for idx, uid in self.targets
            }
            for fut in as_completed(future_map):
                if self._stop:
                    break
                idx, _ = future_map[fut]
                try:
                    status = fut.result()
                except Exception:
                    status = "UNKNOWN"
                if status == "LIVE":
                    live_cnt += 1
                elif status == "DIE":
                    die_cnt += 1
                done += 1
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.progress.emit(done, total, idx, status, now_str)

        self.finished_all.emit(live_cnt, die_cnt)


class Khang282Worker(QThread):
    """Luồng ngầm chạy Kháng 282 tự động tuần tự cho danh sách tài khoản đã chọn."""
    progress = Signal(int, int, int, str, str)  # (done_count, total, acc_idx, result_status, msg)
    log_msg = Signal(str)
    finished_all = Signal(int, int, int)       # (success_cnt, fail_cnt, sai_pass_cnt)

    def __init__(self, target_indices: list[int], accounts: list[dict], device_id: str = "127.0.0.1:5555"):
        super().__init__()
        self.target_indices = target_indices
        self.accounts = accounts
        self.device_id = device_id
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            sys.path.insert(0, str(PROJECT_ROOT))
            from batch_run_appeals import login_and_appeal
        except Exception as e:
            self.log_msg.emit(f"❌ Không thể import module kháng: {e}")
            self.finished_all.emit(0, 0, 0)
            return

        total = len(self.target_indices)
        succ = 0
        fail = 0
        sai_pass = 0

        for i, acc_idx in enumerate(self.target_indices, start=1):
            if self._stop:
                self.log_msg.emit("⏹️ Đã dừng tiến trình kháng theo yêu cầu người dùng.")
                break

            acc = self.accounts[acc_idx]
            email = acc.get("email") or acc.get("uid", "")
            self.log_msg.emit(f"🚀 [{i}/{total}] Đang kháng nick: {email}...")
            self.progress.emit(i - 1, total, acc_idx, "ĐANG KHÁNG...", f"[{i}/{total}] Đang kháng: {email}...")

            try:
                res = login_and_appeal(acc, device_id=self.device_id)
                if res == "IP_BLOCKED":
                    self.log_msg.emit(f"🔄 Bị giới hạn IP, thử lại nick {email} sau khi đổi proxy...")
                    time.sleep(3)
                    res = login_and_appeal(acc, device_id=self.device_id)

                if res == "SUCCESS":
                    succ += 1
                    status_text = "ĐÃ KHÁNG"
                elif res == "SAI_PASS":
                    sai_pass += 1
                    status_text = "SAI PASS"
                elif res == "CHECKPOINT_2FA":
                    fail += 1
                    status_text = "DÍNH 2FA"
                else:
                    fail += 1
                    status_text = "KHÁNG THẤT BẠI"

                self.progress.emit(i, total, acc_idx, status_text, f"[{i}/{total}] Hoàn tất: {email} -> {status_text}")
            except Exception as e:
                fail += 1
                self.log_msg.emit(f"❌ Lỗi kháng {email}: {e}")
                self.progress.emit(i, total, acc_idx, "KHÁNG THẤT BẠI", f"[{i}/{total}] Lỗi: {e}")

            time.sleep(2)

        self.finished_all.emit(succ, fail, sai_pass)


class CopyableTableWidget(QTableWidget):
    """QTableWidget nâng cao hỗ trợ sao chép ô hoặc vùng chọn qua phím tắt Ctrl+C chuẩn Windows."""
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            self.copy_selection_to_clipboard()
            event.accept()
        else:
            super().keyPressEvent(event)

    def copy_selection_to_clipboard(self):
        ranges = self.selectedRanges()
        cur_item = self.currentItem()
        cur_col = self.currentColumn()

        # Nếu đang chọn 1 ô hoặc 1 dòng và con trỏ đang ở cột dữ liệu > 0 (UID, Pass, Email...)
        # Ưu tiên copy chính xác ô đang chọn thay vì copy toàn bộ dòng
        if len(ranges) == 1 and ranges[0].rowCount() == 1 and cur_item and cur_col > 0:
            txt = cur_item.text().strip()
            if txt:
                QApplication.clipboard().setText(txt)


                return

        if not ranges:
            if cur_item and cur_item.text():
                QApplication.clipboard().setText(cur_item.text().strip())
            return

        rows_data = {}
        for r in ranges:
            for row in range(r.topRow(), r.bottomRow() + 1):
                if row not in rows_data:
                    rows_data[row] = {}
                for col in range(r.leftColumn(), r.rightColumn() + 1):
                    # Bỏ qua cột checkbox (cột 0) nếu đang chọn nhiều cột dữ liệu
                    if col == 0 and r.columnCount() > 1:
                        continue
                    it = self.item(row, col)
                    rows_data[row][col] = it.text().strip() if it else ""

        lines = []
        for row in sorted(rows_data.keys()):
            cols = [rows_data[row][c] for c in sorted(rows_data[row].keys())]
            lines.append("\t".join(cols))

        txt = "\n".join(lines)
        if txt:
            QApplication.clipboard().setText(txt)



class FlowLayout(QLayout):
    """Layout dang dong tu dong xuong hang (wrap) khi chieu rong cua so thu nho, khong chan resize cua so."""
    def __init__(self, parent=None, margin=0, spacing=-1):
        super().__init__(parent)
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)
        self.itemList = []

    def __del__(self):
        item = self.takeAt(0)
        while item:
            item = self.takeAt(0)

    def addItem(self, item):
        self.itemList.append(item)

    def count(self):
        return len(self.itemList)

    def itemAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.doLayout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.doLayout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.itemList:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def doLayout(self, rect, testOnly):
        margins = self.contentsMargins()
        x = rect.x() + margins.left()
        y = rect.y() + margins.top()
        effective_right = rect.right() - margins.right()
        lineHeight = 0
        spacing = self.spacing()
        if spacing < 0:
            spacing = 8

        for item in self.itemList:
            wid = item.widget()
            if wid and not wid.isVisible():
                continue
            item_width = item.sizeHint().width()
            item_height = item.sizeHint().height()
            nextX = x + item_width + spacing
            if nextX - spacing > effective_right and lineHeight > 0:
                x = rect.x() + margins.left()
                y = y + lineHeight + spacing
                nextX = x + item_width + spacing
                lineHeight = 0

            if not testOnly:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))

            x = nextX
            lineHeight = max(lineHeight, item_height)

        return y + lineHeight - rect.y() + margins.bottom()


class ClickableLineEdit(QLineEdit):
    """QLineEdit hỗ trợ bắt sự kiện click chuột để tự động chuyển chế độ và mở khóa nhập."""
    clicked = Signal()

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)


class QuickLoginWorker(QThread):
    """Luồng ngầm đăng nhập nhanh tài khoản vào FB Lite trên LDPlayer có bảo vệ Proxy & kiểm tra mật khẩu thực tế."""
    finished = Signal(bool, str)
    password_corrected = Signal(str, str)  # uid, new_password

    def __init__(self, acc: dict, device_id: str = "127.0.0.1:5555", use_proxy: bool = True):
        super().__init__()
        self.acc = acc
        self.device_id = device_id
        self.use_proxy = use_proxy

    def run(self):
        try:
            import uiautomator2 as u2
            adb_bin = str(ADB_PATH)

            # 1. Tự động kiểm tra và kết nối Proxy vào Postern nếu bật use_proxy
            if self.use_proxy:
                try:
                    from batch_run_appeals import rotate_proxy_and_update_postern
                    rotate_proxy_and_update_postern(self.device_id)
                except Exception as ex_px:
                    print(f"⚠️ Cảnh báo xoay proxy khi đăng nhập nhanh: {ex_px}")

            # 2. Đổi Android ID ngẫu nhiên và xóa sạch cache/data FB Lite để tránh dính fingerprint/cookie cũ
            new_aid = secrets.token_hex(8)
            subprocess.run([adb_bin, "-s", self.device_id, "shell", "settings", "put", "secure", "android_id", new_aid],
                           capture_output=True, timeout=5)
            subprocess.run([adb_bin, "-s", self.device_id, "shell", "settings", "put", "secure", "autofill_service", "null"],
                           capture_output=True, timeout=5)
            subprocess.run([adb_bin, "-s", self.device_id, "shell", "am", "force-stop", "com.facebook.lite"],
                           capture_output=True, timeout=5)
            subprocess.run([adb_bin, "-s", self.device_id, "shell", "pm", "clear", "com.facebook.lite"],
                           capture_output=True, timeout=5)
            time.sleep(1)

            d = u2.connect(self.device_id)
            d.app_start("com.facebook.lite")
            time.sleep(3)

            # Tắt Smart Lock hoặc chọn ngôn ngữ nếu xuất hiện
            for _ in range(8):
                if d(resourceId="com.google.android.gms:id/cancel").exists:
                    try:
                        d(resourceId="com.google.android.gms:id/cancel").click()
                    except Exception:
                        d.press("back")
                    time.sleep(0.5)

                if d(className="android.widget.EditText").count >= 2:
                    break
                x = d.dump_hierarchy().lower()
                if "chọn tài khoản" in x or "choose an account" in x or "com.google.android.gms" in x:
                    d.press("back")
                    time.sleep(1)
                elif d(text="Chọn ngôn ngữ").exists and "english" in x and d(text="Tiếng Việt").exists:
                    d(text="Tiếng Việt").click()
                    time.sleep(1.5)
                time.sleep(1)

            email = self.acc.get("email") or self.acc.get("uid", "")
            pwd = self.acc.get("password", "")

            def type_and_submit(user_val: str, pass_val: str):
                if d(resourceId="com.google.android.gms:id/cancel").exists:
                    try:
                        d(resourceId="com.google.android.gms:id/cancel").click()
                    except Exception:
                        d.press("back")
                    time.sleep(0.5)

                # Kiểm tra nếu màn hình là single profile "Đăng nhập vào tài khoản Meta"
                x_screen = d.dump_hierarchy().lower()
                inputs = d(className="android.widget.EditText")

                if inputs.count == 1:
                    # Màn hình chỉ có 1 ô nhập: Đây là ô mật khẩu của tài khoản đang lưu
                    # Nếu tên tài khoản hiển thị không phải tài khoản cần login, bấm "Thử cách khác"
                    user_name = self.acc.get("fullname") or self.acc.get("name", "")
                    name_parts = [p.lower() for p in user_name.split() if len(p) >= 3]
                    is_same_account = any(part in x_screen for part in name_parts) if name_parts else False

                    if not is_same_account and (d(text="Thử cách khác").exists or d(textContains="cách khác").exists):
                        if d(text="Thử cách khác").exists:
                            d(text="Thử cách khác").click()
                        else:
                            d(textContains="cách khác").click()
                        time.sleep(1.0)
                        if d(textContains="Đăng nhập bằng tài khoản khác").exists:
                            d(textContains="Đăng nhập bằng tài khoản khác").click()
                            time.sleep(1.0)
                        inputs = d(className="android.widget.EditText")

                if inputs.count == 1:
                    # Điền duy nhất mật khẩu vào ô này
                    inputs[0].click()
                    time.sleep(0.2)
                    try:
                        inputs[0].clear_text()
                    except Exception:
                        pass
                    inputs[0].set_text(pass_val)
                elif inputs.count >= 2:
                    inputs[0].click()
                    time.sleep(0.2)
                    try:
                        inputs[0].clear_text()
                    except Exception:
                        pass
                    inputs[0].set_text(user_val)
                    time.sleep(0.3)
                    inputs[1].click()
                    time.sleep(0.2)
                    try:
                        inputs[1].clear_text()
                    except Exception:
                        pass
                    inputs[1].set_text(pass_val)
                else:
                    if d(text="Số di động hoặc email").exists:
                        d(text="Số di động hoặc email").click()
                    else:
                        d.click(324, 525)
                    time.sleep(0.3)
                    d.send_keys(user_val)
                    time.sleep(0.3)

                    if d(text="Mật khẩu").exists:
                        d(text="Mật khẩu").click()
                    else:
                        d.click(324, 669)
                    time.sleep(0.3)
                    d.send_keys(pass_val)

                time.sleep(0.4)
                d.press("back")  # Ẩn bàn phím ảo
                time.sleep(0.4)

                if d(text="Đăng nhập").exists:
                    d(text="Đăng nhập").click()
                elif d(text="Log In").exists:
                    d(text="Log In").click()
                else:
                    d.click(360, 780)

            # Lần 1: Thử với mật khẩu hiện tại trong dữ liệu
            type_and_submit(email, pwd)
            time.sleep(3)

            # Kiểm tra phản hồi thực tế trên màn hình
            for _ in range(6):
                x = d.dump_hierarchy().lower()

                # A. Phát hiện lỗi sai mật khẩu
                if any(k in x for k in (
                    "mật khẩu bạn đã nhập không chính xác",
                    "sai thông tin đăng nhập",
                    "tên người dùng hoặc mật khẩu không hợp lệ",
                    "thông tin đăng nhập không hợp lệ",
                    "sai mật khẩu",
                )):
                    # Kiểm tra xem mật khẩu có ký tự # hoặc $ (lỗi shell cũ làm cắt cụt)
                    if "#" in pwd or "$" in pwd:
                        prefix_pwd = pwd.split("#")[0].split("$")[0]
                        if len(prefix_pwd) >= 6:
                            # Đóng dialog báo lỗi
                            if d(text="OK").exists:
                                d(text="OK").click()
                            elif d(text="Thử lại").exists:
                                d(text="Thử lại").click()
                            else:
                                d.press("back")
                            time.sleep(1)

                            print(f"🔧 Thử cứu mật khẩu bằng tiền tố trước dấu shell: '{prefix_pwd}'...")
                            type_and_submit(email, prefix_pwd)
                            time.sleep(3)

                            x2 = d.dump_hierarchy().lower()
                            if "không chính xác" not in x2 and "sai thông tin" not in x2:
                                self.password_corrected.emit(self.acc.get("uid", ""), prefix_pwd)
                                self.finished.emit(True, f"🎉 CỨU THÀNH CÔNG! Đăng nhập được với mật khẩu chuẩn '{prefix_pwd}' (Đã tự động cập nhật vào danh sách)!")
                                return

                    self.finished.emit(False, f"Facebook báo: Sai mật khẩu hoặc thông tin đăng nhập cho tài khoản {email}!")
                    return

                # A.5 Nếu tài khoản dừng ở màn hình nhập OTP email và có sẵn mã OTP -> tự điền & gửi
                saved_otp = (self.acc.get("otp") or "").strip()
                if saved_otp:
                    try:
                        from reg_fb_lite import is_otp_confirmation_screen, enter_and_submit_otp_code
                        if is_otp_confirmation_screen(d, x):
                            print(f"📩 Tự động nhập lại mã OTP đã lưu ({saved_otp}) cho {email}...")
                            enter_and_submit_otp_code(d, self.device_id, saved_otp)
                            time.sleep(2.5)
                            continue
                    except Exception:
                        pass

                # B. Màn hình Checkpoint 282 hoặc 956
                if "vô hiệu hóa" in x or "xác nhận danh tính" in x or "tải ảnh tự chụp" in x or "phản đối quyết định" in x:
                    self.finished.emit(True, f"Đăng nhập thành công nhưng tài khoản {email} đang ở CHECKPOINT 282! Màn hình máy ảo đã sẵn sàng để thao tác.")
                    return

                # C. Phát hiện lỗi "Không thể đăng nhập" / "Đã xảy ra lỗi không mong muốn"
                if "không thể đăng nhập" in x or "lỗi không mong muốn" in x or "không tìm thấy tài khoản" in x:
                    uid = self.acc.get("uid", "")
                    if uid and uid != email and uid.isdigit():
                        print(f"🔄 Email {email} bị lỗi 'Không thể đăng nhập'. Thử đăng nhập lại bằng UID Facebook: {uid}...")
                        if d(text="OK").exists:
                            d(text="OK").click()
                            time.sleep(1)
                        type_and_submit(uid, pwd)
                        time.sleep(3)
                        continue
                    else:
                        self.finished.emit(False, f"Facebook Lite báo: Không thể đăng nhập {email} (Lỗi không mong muốn hoặc tài khoản chưa kích hoạt trên Facebook)!")
                        return

                # D. Màn hình Captcha / Xác minh người thật -> dừng lại để người dùng trực tiếp xử lý trên LDPlayer
                if "ký tự mà bạn nhìn thấy" in x or "captcha" in x or "người thật" in x or "confirm you're human" in x:
                    self.finished.emit(True, f"Tài khoản {email} yêu cầu xác minh người thật / CAPTCHA! Vui lòng thao tác trực tiếp trên màn hình LDPlayer.")
                    return

                # E. Vào được bên trong (Bảng feed, popup lưu thông tin...)
                if "lưu thông tin" in x or "bật thông báo" in x or "tìm bạn bè" in x or "bỏ qua" in x or d(description="Menu").exists or d(text="Bảng feed").exists:
                    try:
                        from khang_282 import handle_save_login_and_popups
                        handle_save_login_and_popups(d)
                    except Exception:
                        pass
                    self.finished.emit(True, f"Đã đăng nhập tài khoản {email} vào Facebook Lite thành công!")
                    return

                time.sleep(1)

            self.finished.emit(True, f"Đã gửi lệnh đăng nhập {email}. Vui lòng xem màn hình LDPlayer!")
        except Exception as e:
            self.finished.emit(False, f"Lỗi đăng nhập nhanh: {e}")


class RegAndKhangWorker(QThread):
    """Luồng ngầm chạy Full Pipeline: Reg Facebook Lite & Tự động kháng 282 liên tục."""
    progress = Signal(int, int, str)       # done, total, message
    finished_all = Signal(int)             # created_count

    def __init__(self, count: int = 5, device_id: str = "127.0.0.1:5555"):
        super().__init__()
        self.count = count
        self.device_id = device_id
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            from reg_and_khang import run_single_reg_and_appeal
        except Exception as e:
            self.progress.emit(0, self.count, f"❌ Lỗi nạp module reg: {e}")
            self.finished_all.emit(0)
            return

        succ = 0
        for i in range(1, self.count + 1):
            if self._stop:
                self.progress.emit(i, self.count, "⏹️ Đã dừng luồng Reg & Kháng theo yêu cầu.")
                break
            self.progress.emit(i - 1, self.count, f"🔥 [{i}/{self.count}] Đang tạo & xử lý nick mới...")
            ok = run_single_reg_and_appeal(self.device_id)
            if ok:
                succ += 1
            self.progress.emit(i, self.count, f"✅ [{i}/{self.count}] Hoàn tất nick!")
            time.sleep(2)

        self.finished_all.emit(succ)


# ==================== DIALOGS ====================
class ImportAccountsDialog(QDialog):
    """Hộp thoại thêm/dán nhanh danh sách nick hoặc UID."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thêm / Dán Danh Sách Nick Facebook")
        self.resize(680, 420)
        layout = QVBoxLayout(self)

        lbl = QLabel(
            "Dán danh sách nick (mỗi dòng 1 nick). Hỗ trợ các định dạng:\n"
            "• Chuẩn đầy đủ: UID|Pass|Email|Họ Tên|Ngày Sinh|OTP|LIVE|Ngày Reg\n"
            "• Ngắn gọn: UID|Pass|Email  hoặc  chỉ mỗi UID (ví dụ: 61596198953044)"
        )
        lbl.setStyleSheet("color: #cbd5e1; font-size: 13px;")
        layout.addWidget(lbl)

        self.txt_input = QPlainTextEdit()
        self.txt_input.setPlaceholderText("61596198953044|Khoatran2006|nguyencuong@hathitrannhien.edu.vn|Hồ Hương|05/08/2000...")
        self.txt_input.setStyleSheet(
            "background-color: #0f172a; color: #f8fafc; border: 1px solid #334155; "
            "border-radius: 6px; padding: 8px; font-family: Consolas, monospace; font-size: 13px;"
        )
        layout.addWidget(self.txt_input)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("Hủy")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("➕ Thêm Vào Danh Sách")
        btn_ok.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 8px 16px; border-radius: 6px;")
        btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        layout.addLayout(btn_row)

    def get_lines(self) -> list[str]:
        raw = self.txt_input.toPlainText().splitlines()
        return [line.strip() for line in raw if line.strip()]


class ExportColumnsDialog(QDialog):
    """Hộp thoại tùy chọn cột cần xuất ra Excel."""
    def __init__(self, available_columns: list[str], default_selected: list[str] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tùy Chọn Cột Xuất File Excel")
        self.resize(500, 380)
        self.setStyleSheet("""
            QDialog { background-color: #0f172a; color: #f8fafc; }
            QCheckBox { color: #f8fafc; font-size: 13px; spacing: 8px; font-weight: 500; }
            QCheckBox::indicator { width: 18px; height: 18px; border-radius: 4px; border: 1px solid #475569; background-color: #1e293b; }
            QCheckBox::indicator:checked { background-color: #2563eb; border-color: #3b82f6; }
            QPushButton { border-radius: 6px; padding: 6px 14px; font-size: 13px; font-weight: bold; }
        """)
        layout = QVBoxLayout(self)

        lbl = QLabel("Tick chọn các cột bạn muốn xuất ra file Excel (.xlsx):")
        lbl.setStyleSheet("font-size: 14px; font-weight: bold; color: #38bdf8; margin-bottom: 6px;")
        layout.addWidget(lbl)

        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setSpacing(12)

        self.checkboxes: dict[str, QCheckBox] = {}
        cols_per_row = 2
        for idx, col_name in enumerate(available_columns):
            cb = QCheckBox(col_name)
            if default_selected is None or col_name in default_selected:
                cb.setChecked(True)
            self.checkboxes[col_name] = cb
            grid.addWidget(cb, idx // cols_per_row, idx % cols_per_row)

        layout.addWidget(grid_widget)

        ctrl_row = QHBoxLayout()
        btn_sel_all = QPushButton(" Chọn Tất Cả")
        btn_sel_all.setStyleSheet("background-color: #334155; color: #e2e8f0; border: 1px solid #475569;")
        btn_sel_all.clicked.connect(self.select_all)
        btn_desel_all = QPushButton(" Bỏ Chọn Tất Cả")
        btn_desel_all.setStyleSheet("background-color: #334155; color: #e2e8f0; border: 1px solid #475569;")
        btn_desel_all.clicked.connect(self.deselect_all)
        ctrl_row.addWidget(btn_sel_all)
        ctrl_row.addWidget(btn_desel_all)
        ctrl_row.addStretch()
        layout.addLayout(ctrl_row)

        layout.addSpacing(10)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_cancel = QPushButton("Hủy")
        btn_cancel.setStyleSheet("background-color: #475569; color: white;")
        btn_cancel.clicked.connect(self.reject)
        btn_export = QPushButton("📥 Xuất File Excel Ngay")
        btn_export.setStyleSheet("background-color: #2563eb; color: white; padding: 8px 20px;")
        btn_export.clicked.connect(self.accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_export)
        layout.addLayout(btn_row)

    def select_all(self):
        for cb in self.checkboxes.values():
            cb.setChecked(True)

    def deselect_all(self):
        for cb in self.checkboxes.values():
            cb.setChecked(False)

    def get_selected_columns(self) -> list[str]:
        return [name for name, cb in self.checkboxes.items() if cb.isChecked()]


# ==================== WORKER: CHECK PROXY ====================
class ProxyCheckWorker(QThread):
    proxy_checked = Signal(int, dict)
    finished_all = Signal()

    def __init__(self, proxy_list: list[str], kiot_token: str = ""):
        super().__init__()
        self.proxy_list = proxy_list
        self.kiot_token = kiot_token.strip()
        self.kiot_keys_map = {}

    def run(self):
        # 1. Nếu có Kiot API Token, truy vấn danh sách key trên tài khoản web để lấy hạn chính xác từng giây
        if self.kiot_token:
            try:
                headers = {"Api-token": self.kiot_token}
                r = requests.get("https://api.kiotproxy.com/api/public/keys", headers=headers, timeout=6).json()
                if r.get("success"):
                    for k_item in r.get("data") or []:
                        val = (k_item.get("value") or "").strip()
                        if val:
                            self.kiot_keys_map[val] = k_item
            except Exception as ex:
                print(f"⚠️ Lỗi kết nối Kiot API Token: {mask_secret(str(ex), self.kiot_token)}")

        for idx, entry in enumerate(self.proxy_list):
            info = self.check_one_proxy(entry)
            self.proxy_checked.emit(idx, info)
        self.finished_all.emit()

    def check_one_proxy(self, entry: str) -> dict:
        info = {
            "entry": entry,
            "type": "IP:Port (Tĩnh)",
            "ip": "N/A",
            "location": "N/A",
            "key_expiration": "Vô hạn",
            "ip_expiration": "Vô hạn",
            "ttc": "Sẵn sàng",
            "status": "⚪ Chưa kiểm tra",
        }
        if not entry:
            return info

        lower = entry.lower()
        if lower.startswith(("kiot:", "kiot-socks5:")):
            use_socks5 = lower.startswith("kiot-socks5:")
            info["type"] = "KiotProxy (SOCKS5)" if use_socks5 else "KiotProxy"
            key = entry.split(":", 1)[1].strip()
            info["key"] = key

            # A. Hạn Gói Cước Key (Từ web KiotProxy nếu có Token)
            k_detail = self.kiot_keys_map.get(key)
            if k_detail:
                raw_exp = k_detail.get("expirationAt")
                try:
                    if isinstance(raw_exp, (int, float)) or (str(raw_exp).isdigit() and len(str(raw_exp)) > 10):
                        info["key_expiration"] = datetime.fromtimestamp(float(raw_exp) / 1000).strftime("%Y-%m-%d %H:%M:%S")
                    elif raw_exp:
                        info["key_expiration"] = str(raw_exp).replace("T", " ").split(".")[0]
                    else:
                        info["key_expiration"] = "Khả Dụng"
                except Exception:
                    info["key_expiration"] = str(raw_exp) or "Khả Dụng"
            else:
                info["key_expiration"] = "Khả Dụng (Web)" if not self.kiot_token else "Key không thuộc Token"

            # B. Hạn của con IP Hiện Tại (TTL 30p) & TTC
            try:
                r = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/current?key={key}", timeout=5).json()
                if r.get("success"):
                    d = r.get("data", {})
                    ip_exp = d.get("expirationAt")
                    ip_exp_str = datetime.fromtimestamp(ip_exp / 1000).strftime("%Y-%m-%d %H:%M") if ip_exp else "N/A"
                    info["ip"] = (d.get("socks5") if use_socks5 else d.get("http")) or d.get("http") or d.get("realIpAddress", "N/A")
                    info["location"] = (d.get("location") or "N/A").title()
                    info["ip_expiration"] = f"{ip_exp_str} (TTL 30p)"
                    info["ttc"] = f"{d.get('ttc', 0)}s"
                    info["status"] = "🟢 Đang hoạt động"
                else:
                    r2 = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/new?key={key}", timeout=5).json()
                    msg = r2.get("message", "")
                    if "chưa đến hạn" in msg.lower():
                        info["status"] = "🟡 Đang chờ đổi IP"
                        info["ttc"] = msg
                        info["ip_expiration"] = "Chờ đổi IP"
                    elif "không tìm thấy" in msg.lower() or "hết hạn" in msg.lower():
                        info["status"] = "🔴 Hết hạn / Sai key"
                        info["key_expiration"] = "🔴 Hết hạn"
                        info["ip_expiration"] = "N/A"
                    else:
                        info["status"] = "🟡 Sẵn sàng kích hoạt"
                        info["ip_expiration"] = "Chưa kết nối"
            except Exception as e:
                info["status"] = f"⚠️ Lỗi mạng ({mask_secret(str(e), key)})"

        elif lower.startswith(("tm:", "tm-socks5:")):
            use_socks5 = lower.startswith("tm-socks5:")
            info["type"] = "TMProxy (SOCKS5)" if use_socks5 else "TMProxy"
            key = entry.split(":", 1)[1].strip()
            info["key"] = key
            try:
                r = requests.post("https://tmproxy.com/api/proxy/get-current-proxy", json={"api_key": key}, timeout=5).json()
                if r.get("code") == 0:
                    d = r.get("data", {})
                    info["ip"] = (d.get("socks5") if use_socks5 else d.get("https")) or d.get("https", "N/A")
                    info["location"] = (d.get("location_name") or "N/A").title()
                    info["key_expiration"] = d.get("expired_at", "N/A")
                    info["ip_expiration"] = "Theo gói TM"
                    info["ttc"] = f"{d.get('next_request', 0)}s"
                    info["status"] = "🟢 Đang hoạt động"
                else:
                    info["status"] = f"🟡 {r.get('message', 'Chưa kích hoạt')}"
                    info["key_expiration"] = "N/A"
                    info["ip_expiration"] = "N/A"
            except Exception as e:
                info["status"] = f"⚠️ Lỗi: {mask_secret(str(e), key)}"

        elif lower.startswith("ww:") or entry.startswith("UK-"):
            info["type"] = "WWProxy"
            key = entry.split(":", 1)[1].strip() if lower.startswith("ww:") else entry
            info["key"] = key
            try:
                r = requests.get(f"https://wwproxy.com/api/client/proxy/current?key={key}", timeout=5).json()
                d = r.get("data") or {}
                if d.get("proxy"):
                    info["ip"] = d.get("proxy")
                    info["location"] = (d.get("provinceName") or d.get("location") or "VN").title()
                    info["key_expiration"] = d.get("expiredTime", "Khả Dụng")
                    info["ip_expiration"] = "Theo gói WW"
                    info["ttc"] = f"{d.get('nextChange', 0)}s"
                    info["status"] = "🟢 Đang hoạt động"
                else:
                    info["status"] = f"🟡 {r.get('message', 'Chưa kích hoạt')}"
            except Exception as e:
                info["status"] = f"⚠️ Lỗi: {mask_secret(str(e), key)}"

        elif lower.startswith("shoplike:"):
            info["type"] = "ShopLike"
            key = entry.split(":", 1)[1].strip()
            info["key"] = key
            try:
                r = requests.get(f"http://proxy.shoplike.vn/Api/getCurrentProxy?access_token={key}", timeout=5).json()
                d = r.get("data") or {}
                if d.get("proxy"):
                    info["ip"] = d.get("proxy")
                    info["location"] = (d.get("location") or "VN").title()
                    info["key_expiration"] = "Theo gói ShopLike"
                    info["ip_expiration"] = "Xoay"
                    info["ttc"] = f"{d.get('nextChange', 0)}s"
                    info["status"] = "🟢 Đang hoạt động"
                else:
                    info["status"] = f"🟡 {r.get('mess', r.get('message', 'Chưa kích hoạt'))}"
            except Exception as e:
                info["status"] = f"⚠️ Lỗi: {mask_secret(str(e), key)}"

        else:
            parsed_px = parse_proxy_endpoint(entry)
            if parsed_px:
                host = parsed_px["host"]
                port = int(parsed_px["port"])
                if "dataimpulse.com" in host.lower():
                    info["type"] = "DataImpulse Dân Cư (SOCKS5)" if parsed_px["scheme"] == "socks5" else "DataImpulse Dân Cư (HTTP)"
                    info["key_expiration"] = "Theo GB (Không hết hạn)"
                    info["ip_expiration"] = "Xoay Sticky mỗi nick"
                elif "webshare.io" in host.lower():
                    info["type"] = "Webshare Dân Cư (SOCKS5)" if parsed_px["scheme"] == "socks5" else "Webshare Dân Cư (HTTP)"
                    info["key_expiration"] = "Theo gói GB"
                    info["ip_expiration"] = "Xoay Sticky mỗi vòng" if "-auto" in entry.lower() else "Sticky / Xoay"
                else:
                    if parsed_px["scheme"] == "socks5":
                        info["type"] = "SOCKS5 Proxy"
                    elif parsed_px["user"]:
                        info["type"] = "HTTP Proxy (Auth)"
                    else:
                        info["type"] = "IP:Port Tĩnh"
                    info["key_expiration"] = "Vô hạn"
                    info["ip_expiration"] = "Tĩnh / Cố định"
                info["ip"] = f"{host}:{port}"
                try:
                    import socket
                    with socket.create_connection((host, port), timeout=3.5):
                        info["status"] = "🟢 Sẵn sàng"
                except Exception:
                    info["status"] = "🔴 Không kết nối"

        return info


# ==================== DIALOG: PROXY MANAGER ====================
class ProxyManagerDialog(QDialog):
    """Hộp thoại Quản lý Proxy, Thêm/Xóa & Thống kê hạn dùng KiotProxy/TMProxy."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ Quản Lý Proxy & Thống Kê Hạn Dùng")
        self.resize(1150, 620)
        self.setStyleSheet("""
            QDialog { background-color: #0f172a; color: #f8fafc; }
            QLabel { color: #e2e8f0; font-size: 13px; }
            QTableWidget { background-color: #1e293b; color: #f8fafc; gridline-color: #334155; border: 1px solid #334155; border-radius: 8px; font-size: 13px; }
            QHeaderView::section { background-color: #0f172a; color: #94a3b8; font-weight: bold; border-bottom: 2px solid #334155; padding: 7px; }
            QPushButton { border-radius: 6px; padding: 7px 14px; font-weight: bold; font-size: 13px; }
            QLineEdit, QPlainTextEdit { background-color: #1e293b; color: #f8fafc; border: 1px solid #334155; border-radius: 6px; padding: 6px; font-family: Consolas, monospace; }
        """)

        self.proxies: list[str] = []
        self.proxy_data: dict[int, dict] = {}
        self.worker: ProxyCheckWorker | None = None

        # Load Kiot Api-Token from settings
        self.settings_file = PROJECT_ROOT / "local_settings.json"
        self.app_settings = {}
        if self.settings_file.exists():
            try:
                self.app_settings = json.loads(self.settings_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        self.kiot_token = self.app_settings.get("KIOT_API_TOKEN", "")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # Header & Stats Row
        header_row = QHBoxLayout()
        title_box = QVBoxLayout()
        lbl_h1 = QLabel("⚙️ QUẢN LÝ DANH SÁCH PROXY & THỐNG KÊ HẠN DÙNG")
        lbl_h1.setStyleSheet("font-size: 16px; font-weight: bold; color: #38bdf8;")
        lbl_sub = QLabel("Phân biệt rõ: Hạn Gói Key (trên web) vs Hạn IP Hiện Tại (IP TTL 30 phút). Tự động cập nhật.")
        lbl_sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_box.addWidget(lbl_h1)
        title_box.addWidget(lbl_sub)
        header_row.addLayout(title_box, stretch=2)

        self.card_total = QLabel("0 Key")
        self.card_active = QLabel("0 Live")
        self.card_wait = QLabel("0 Chờ")
        header_row.addWidget(self._make_kpi_card("TỔNG PROXY", self.card_total, "#38bdf8"))
        header_row.addWidget(self._make_kpi_card("HOẠT ĐỘNG", self.card_active, "#10b981"))
        header_row.addWidget(self._make_kpi_card("CHỜ / KÍCH HOẠT", self.card_wait, "#f59e0b"))
        layout.addLayout(header_row)

        # Token Row (Đồng bộ ngày giờ hết hạn chuẩn 100% từ Web KiotProxy)
        token_bar = QFrame()
        token_bar.setStyleSheet("background-color: #1e293b; border: 1px solid #334155; border-radius: 6px; padding: 4px 8px;")
        tb_layout = QHBoxLayout(token_bar)
        tb_layout.setContentsMargins(6, 4, 6, 4)
        tb_layout.setSpacing(8)

        lbl_tok = QLabel("🔑 <b>Api-Token KiotProxy (Tùy chọn):</b>")
        lbl_tok.setStyleSheet("color: #38bdf8; font-size: 12px;")
        self.inp_kiot_token = QLineEdit()
        self.inp_kiot_token.setText(self.kiot_token)
        self.inp_kiot_token.setPlaceholderText("Dán Api-token (lấy tại kiotproxy.com -> mục 'Tài liệu API') để đồng bộ ngày giờ hết hạn chuẩn web...")
        self.inp_kiot_token.setStyleSheet("background-color: #0f172a; color: #f8fafc; border: 1px solid #475569; padding: 5px;")

        btn_save_tok = QPushButton("💾 Lưu Token & Check Lại")
        btn_save_tok.setStyleSheet("background-color: #2563eb; color: white; padding: 5px 12px;")
        btn_save_tok.clicked.connect(self.save_kiot_token)

        tb_layout.addWidget(lbl_tok)
        tb_layout.addWidget(self.inp_kiot_token, stretch=1)
        tb_layout.addWidget(btn_save_tok)
        layout.addWidget(token_bar)

        # Table
        self.table = QTableWidget()
        cols = ["STT", "Loại Proxy", "Proxy Key / Chuỗi Proxy", "IP Đang Dùng", "Khu Vực", "Hạn Gói Key (Web)", "Hạn IP Đang Dùng (TTL)", "Chờ Đổi IP (TTC)", "Trạng Thái"]
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)

        # Add Proxy Section
        add_box = QFrame()
        add_box.setStyleSheet("background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 8px;")
        add_layout = QVBoxLayout(add_box)
        add_layout.setContentsMargins(10, 8, 10, 8)
        add_layout.setSpacing(6)

        lbl_add_title = QLabel("<b>➕ Thêm Proxy Mới (Dán 1 hoặc nhiều dòng, mỗi dòng 1 proxy):</b>")
        lbl_add_title.setStyleSheet("color: #38bdf8;")
        add_layout.addWidget(lbl_add_title)

        self.inp_new_proxies = QPlainTextEdit()
        self.inp_new_proxies.setPlaceholderText("VD: kiot:YOUR_KIOTPROXY_KEY\nhoặc: tm:abcxyz123\nhoặc: 103.152.12.34:8080 (IP tĩnh)")
        self.inp_new_proxies.setFixedHeight(60)
        add_layout.addWidget(self.inp_new_proxies)

        btn_add_row = QHBoxLayout()
        btn_add = QPushButton("➕ Thêm Proxy Vào Danh Sách")
        btn_add.setStyleSheet("background-color: #2563eb; color: white;")
        btn_add.clicked.connect(self.add_proxies)
        btn_add_row.addWidget(btn_add)

        btn_del = QPushButton("🗑️ Xóa Proxy Đã Chọn")
        btn_del.setStyleSheet("background-color: #991b1b; color: white;")
        btn_del.clicked.connect(self.delete_selected_proxy)
        btn_add_row.addWidget(btn_del)

        btn_refresh = QPushButton("🔄 Check Hạn & Làm Mới Toàn Bộ")
        btn_refresh.setStyleSheet("background-color: #0f766e; color: white;")
        btn_refresh.clicked.connect(self.refresh_proxies)
        btn_add_row.addWidget(btn_refresh)

        btn_open_file = QPushButton("📂 Mở proxies.txt")
        btn_open_file.setStyleSheet("background-color: #334155; color: #f8fafc;")
        btn_open_file.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(PROXIES_FILE))))
        btn_add_row.addWidget(btn_open_file)

        btn_add_row.addStretch()
        btn_close = QPushButton("Đóng")
        btn_close.setStyleSheet("background-color: #475569; color: white;")
        btn_close.clicked.connect(self.accept)
        btn_add_row.addWidget(btn_close)

        add_layout.addLayout(btn_add_row)
        layout.addWidget(add_box)

        self.load_proxies()

    def _make_kpi_card(self, title: str, lbl_val: QLabel, color: str) -> QFrame:
        f = QFrame()
        f.setStyleSheet(f"background-color: #1e293b; border-left: 4px solid {color}; border-radius: 8px; padding: 4px 10px;")
        v = QVBoxLayout(f)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(1)
        t = QLabel(title)
        t.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        lbl_val.setStyleSheet(f"color: {color}; font-size: 17px; font-weight: bold;")
        v.addWidget(t)
        v.addWidget(lbl_val)
        return f

    def save_kiot_token(self):
        tok = self.inp_kiot_token.text().strip()
        self.kiot_token = tok
        if self.settings_file.exists():
            try:
                existing = json.loads(self.settings_file.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    self.app_settings = existing
            except Exception:
                pass
        self.app_settings["KIOT_API_TOKEN"] = tok
        try:
            self.settings_file.write_text(json.dumps(self.app_settings, indent=2, ensure_ascii=False), encoding="utf-8")
            QMessageBox.information(self, "Đã Lưu", "Đã lưu KiotProxy Api-Token! Đang đồng bộ lại danh sách...")
        except Exception as e:
            QMessageBox.warning(self, "Lỗi Lưu", f"Không thể lưu file settings: {e}")
        self.refresh_proxies()

    def load_proxies(self):
        self.proxies = read_proxy_lines()
        self.card_total.setText(f"{len(self.proxies)} Key")
        self.table.setRowCount(len(self.proxies))

        for idx, entry in enumerate(self.proxies):
            self.table.setItem(idx, 0, QTableWidgetItem(str(idx + 1)))
            low = entry.lower()
            if low.startswith("kiot-socks5:"):
                p_type = "KiotProxy (SOCKS5)"
            elif low.startswith("kiot:"):
                p_type = "KiotProxy"
            elif low.startswith("tm-socks5:"):
                p_type = "TMProxy (SOCKS5)"
            elif low.startswith("tm:"):
                p_type = "TMProxy"
            elif low.startswith("ww:") or entry.startswith("UK-"):
                p_type = "WWProxy"
            elif low.startswith("shoplike:"):
                p_type = "ShopLike"
            elif "dataimpulse.com" in low:
                p_type = "DataImpulse Dân Cư (SOCKS5)" if low.startswith("socks5") else "DataImpulse Dân Cư (HTTP)"
            elif "webshare.io" in low:
                p_type = "Webshare Dân Cư (SOCKS5)" if low.startswith("socks5") else "Webshare Dân Cư (HTTP)"
            elif low.startswith("socks5"):
                p_type = "SOCKS5 Proxy"
            else:
                parsed_px = parse_proxy_endpoint(entry)
                p_type = "HTTP Proxy" if (parsed_px and parsed_px["user"]) else "IP:Port"
            self.table.setItem(idx, 1, QTableWidgetItem(p_type))
            self.table.setItem(idx, 2, QTableWidgetItem(safe_proxy_display(entry)))
            self.table.setItem(idx, 3, QTableWidgetItem("Đang kiểm tra..."))
            self.table.setItem(idx, 4, QTableWidgetItem("-"))
            self.table.setItem(idx, 5, QTableWidgetItem("-"))
            self.table.setItem(idx, 6, QTableWidgetItem("-"))
            self.table.setItem(idx, 7, QTableWidgetItem("-"))
            self.table.setItem(idx, 8, QTableWidgetItem("⚪ Đang truy vấn API..."))

        self.refresh_proxies()

    def refresh_proxies(self):
        if not self.proxies:
            return
        if self.worker and self.worker.isRunning():
            return
        self.worker = ProxyCheckWorker(self.proxies, kiot_token=self.kiot_token)
        self.worker.proxy_checked.connect(self.on_proxy_checked)
        self.worker.finished_all.connect(self.on_worker_finished)
        self.worker.start()

    def on_proxy_checked(self, idx: int, data: dict):
        if idx >= self.table.rowCount():
            return
        self.proxy_data[idx] = data
        self.table.setItem(idx, 1, QTableWidgetItem(data.get("type", "Khác")))
        self.table.setItem(idx, 3, QTableWidgetItem(data.get("ip", "N/A")))
        self.table.setItem(idx, 4, QTableWidgetItem(data.get("location", "N/A")))
        self.table.setItem(idx, 5, QTableWidgetItem(data.get("key_expiration", "Khả Dụng")))
        self.table.setItem(idx, 6, QTableWidgetItem(data.get("ip_expiration", "N/A")))
        self.table.setItem(idx, 7, QTableWidgetItem(data.get("ttc", "N/A")))

        st = data.get("status", "")
        item_st = QTableWidgetItem(st)
        if "🟢" in st:
            item_st.setForeground(QColor("#10b981"))
        elif "🟡" in st:
            item_st.setForeground(QColor("#f59e0b"))
        elif "🔴" in st:
            item_st.setForeground(QColor("#ef4444"))
        self.table.setItem(idx, 8, item_st)

        # Update stats
        active = sum(1 for d in self.proxy_data.values() if "🟢" in d.get("status", ""))
        wait = sum(1 for d in self.proxy_data.values() if "🟡" in d.get("status", ""))
        self.card_active.setText(f"{active} Live")
        self.card_wait.setText(f"{wait} Chờ")

    def on_worker_finished(self):
        pass

    def add_proxies(self):
        raw = self.inp_new_proxies.toPlainText().strip()
        if not raw:
            QMessageBox.warning(self, "Chưa nhập proxy", "Vui lòng nhập ít nhất 1 dòng proxy!")
            return
        new_lines = [l.strip() for l in raw.splitlines() if l.strip() and not l.startswith("#")]
        current = read_proxy_lines()
        added = 0
        for l in new_lines:
            if l not in current:
                current.append(l)
                added += 1
        save_proxy_lines(current)
        self.inp_new_proxies.clear()
        QMessageBox.information(self, "Thêm thành công", f"Đã thêm {added} Proxy mới vào proxies.txt!")
        self.load_proxies()

    def delete_selected_proxy(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.warning(self, "Chưa chọn", "Vui lòng click chọn ít nhất 1 dòng proxy để xóa!")
            return
        indices = sorted([r.row() for r in rows], reverse=True)
        current = read_proxy_lines()
        for idx in indices:
            if 0 <= idx < len(current):
                current.pop(idx)
        save_proxy_lines(current)
        QMessageBox.information(self, "Xóa thành công", f"Đã xóa {len(indices)} proxy khỏi danh sách!")
        self.load_proxies()


# ==================== DIALOG: HOTMAIL CONFIG ====================
class HotmailConfigDialog(QDialog):
    """Hộp thoại Cấu hình kho tài khoản Hotmail OAuth2."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("📬 Cấu Hình Kho Tài Khoản Hotmail OAuth2")
        self.resize(920, 630)
        self.setStyleSheet("""
            QDialog { background-color: #0f172a; color: #f8fafc; }
            QLabel { color: #e2e8f0; font-size: 13px; }
            QPlainTextEdit { background-color: #1e293b; color: #f8fafc; border: 1px solid #334155; border-radius: 8px; padding: 10px; font-family: Consolas, monospace; font-size: 13px; }
            QPushButton { border-radius: 6px; padding: 7px 14px; font-weight: bold; font-size: 13px; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Header & Status
        top_row = QHBoxLayout()
        title_box = QVBoxLayout()
        lbl_h1 = QLabel("📬 CẤU HÌNH KHO HOTMAIL OAUTH2 (ĐỌC OTP TỰ ĐỘNG)")
        lbl_h1.setStyleSheet("font-size: 16px; font-weight: bold; color: #a855f7;")
        lbl_sub = QLabel("Hỗ trợ dán tự do từ shop hoặc tải File Mẫu Chuẩn (.xlsx / .txt) rồi Import hàng loạt, tự lọc trùng & sửa lỗi định dạng.")
        lbl_sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_box.addWidget(lbl_h1)
        title_box.addWidget(lbl_sub)
        top_row.addLayout(title_box, stretch=2)

        self.lbl_stock = QLabel("0 NICK")
        self.lbl_stock.setStyleSheet("color: #a855f7; font-size: 20px; font-weight: bold;")
        card_stock = QFrame()
        card_stock.setStyleSheet("background-color: #1e293b; border-left: 4px solid #a855f7; border-radius: 8px; padding: 6px 14px;")
        cv = QVBoxLayout(card_stock)
        cv.addWidget(QLabel("HOTMAIL KHẢ DỤNG:"))
        cv.addWidget(self.lbl_stock)
        top_row.addWidget(card_stock)
        layout.addLayout(top_row)

        # Notice fallback & fixed template bar
        notice = QFrame()
        notice.setStyleSheet("background-color: #1e1b4b; border: 1px solid #4338ca; border-radius: 8px; padding: 10px;")
        nv = QVBoxLayout(notice)
        lbl_n1 = QLabel("<b>💡 Tải Mẫu Cố Định & Import Thông Minh:</b>")
        lbl_n1.setStyleSheet("color: #a5b4fc; font-size: 13px;")
        lbl_n2 = QLabel(
            "• Nên bấm <b>📥 Tải File Mẫu Chuẩn</b> (Excel <code>.xlsx</code> hoặc <code>.txt</code>) làm khuôn cố định, điền/dán cột vào rồi bấm <b>📤 Import File Mail</b>.\n"
            "• Nếu dán file từ shop (<code>email\\temail|pass|token</code>, thiếu Client ID, dấu <code>;</code>, <code>,</code>, lệch cột), hệ thống tự chuẩn hóa về <code>email|pass|refresh_token|client_id</code>.\n"
            "• Khi kho Hotmail hết, hệ thống tự động chuyển sang <b>Tempmail API</b> để không gián đoạn luồng Reg."
        )
        lbl_n2.setStyleSheet("color: #c7d2fe; font-size: 12px; line-height: 1.4;")
        nv.addWidget(lbl_n1)
        nv.addWidget(lbl_n2)
        layout.addWidget(notice)

        # Template & File Import Action Bar
        tmpl_row = QHBoxLayout()
        btn_dl_tmpl = QPushButton("📥 Tải File Mẫu Chuẩn (.xlsx / .txt)")
        btn_dl_tmpl.setStyleSheet("background-color: #0284c7; color: white;")
        btn_dl_tmpl.clicked.connect(self.download_template_file)
        tmpl_row.addWidget(btn_dl_tmpl)

        btn_imp_file = QPushButton("📤 Import File Mail (.xlsx / .txt / .csv)")
        btn_imp_file.setStyleSheet("background-color: #059669; color: white;")
        btn_imp_file.clicked.connect(self.import_from_file)
        tmpl_row.addWidget(btn_imp_file)

        btn_preview = QPushButton("✨ Chuẩn Hóa Ô Dán")
        btn_preview.setStyleSheet("background-color: #d97706; color: white;")
        btn_preview.clicked.connect(self.preview_normalize_text)
        tmpl_row.addWidget(btn_preview)

        tmpl_row.addStretch()
        layout.addLayout(tmpl_row)

        # Input Area
        lbl_input = QLabel("<b>➕ Hoặc dán trực tiếp danh sách tài khoản Hotmail vào đây (Mỗi dòng 1 nick):</b>")
        lbl_input.setStyleSheet("color: #38bdf8;")
        layout.addWidget(lbl_input)

        self.txt_input = QPlainTextEdit()
        self.txt_input.setPlaceholderText("Định dạng chuẩn Hotmail OAuth2:\nemail|password|refresh_token|client_id\n\nVí dụ:\nmailcuaBan@hotmail.com|Matkhau123|M.C531_BAY.0.U.-C...|0000000040170455\n...")
        layout.addWidget(self.txt_input)

        # Bottom Buttons
        btn_row = QHBoxLayout()
        btn_add = QPushButton("➕ Nạp Từ Ô Dán Vào Kho")
        btn_add.setStyleSheet("background-color: #7c3aed; color: white;")
        btn_add.clicked.connect(self.add_hotmails)
        btn_row.addWidget(btn_add)

        btn_dedup = QPushButton("🧹 Lọc & Chuẩn Hóa Kho")
        btn_dedup.setStyleSheet("background-color: #334155; color: #f8fafc;")
        btn_dedup.clicked.connect(self.dedup_hotmails)
        btn_row.addWidget(btn_dedup)

        btn_open = QPushButton("📂 Mở hotmail_list.txt")
        btn_open.setStyleSheet("background-color: #1e293b; color: #f8fafc; border: 1px solid #475569;")
        btn_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(HOTMAIL_FILE))))
        btn_row.addWidget(btn_open)

        btn_row.addStretch()
        btn_close = QPushButton("Đóng")
        btn_close.setStyleSheet("background-color: #475569; color: white;")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        self.update_stock_display()

    def update_stock_display(self):
        lines = read_hotmail_lines()
        self.lbl_stock.setText(f"{len(lines)} NICK")

    def download_template_file(self):
        default_path = PROJECT_ROOT / "Mau_Import_Hotmail_Chuan.xlsx"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu File Mẫu Import Hotmail Chuẩn",
            str(default_path),
            "Excel Mẫu Chuẩn (*.xlsx);;Text Mẫu Chuẩn (*.txt)",
        )
        if not file_path:
            return
        try:
            saved_p = write_hotmail_template(Path(file_path))
            QMessageBox.information(
                self,
                "Đã tải File Mẫu Chuẩn",
                f"Đã tạo File Mẫu Chuẩn tại:\n{saved_p}\n\n"
                f"Cấu trúc 4 cột chuẩn: Email | Mật Khẩu | Refresh Token | Client ID.\n"
                f"Sau khi điền xong bạn bấm nút '📤 Import File Mail' để nạp thẳng vào kho!",
            )
        except Exception as e:
            QMessageBox.critical(self, "Lỗi tạo file mẫu", f"Không thể lưu file mẫu: {e}")

    def import_from_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn File Mail Cần Import (.xlsx / .txt / .csv)",
            str(PROJECT_ROOT),
            "File Mail (*.xlsx *.txt *.csv *.tsv);;Excel Files (*.xlsx);;Text / CSV (*.txt *.csv)",
        )
        if not file_path:
            return
        try:
            incoming, skipped_invalid = load_hotmail_records_from_file(Path(file_path))
            merged, added, dup = merge_hotmail_lines(read_hotmail_lines(), incoming)
            save_hotmail_lines(merged)
            self.update_stock_display()
            QMessageBox.information(
                self,
                "Import File Mail Hoàn Tất",
                f"✅ Đã thêm mới: {added} nick sạch chuẩn (email|pass|token|client_id)\n"
                f"♻️ Bỏ qua trùng lặp: {dup} nick\n"
                f"⚠️ Bỏ qua dòng lỗi/không hợp lệ: {skipped_invalid} dòng\n"
                f"📦 Tổng kho hiện tại: {len(merged)} nick",
            )
        except Exception as e:
            QMessageBox.critical(self, "Lỗi Import File Mail", f"Không thể đọc file mail: {e}")

    def preview_normalize_text(self):
        raw = self.txt_input.toPlainText().strip()
        if not raw:
            QMessageBox.warning(self, "Ô dán trống", "Vui lòng dán danh sách mail vào ô bên dưới trước khi chuẩn hóa!")
            return
        cleaned = []
        skipped = 0
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            norm = normalize_hotmail_line(s)
            if norm:
                cleaned.append(norm)
            else:
                skipped += 1
        self.txt_input.setPlainText("\n".join(cleaned))
        QMessageBox.information(
            self,
            "Chuẩn Hóa Xem Trước",
            f"Đã chuẩn hóa {len(cleaned)} dòng về đúng dạng email|pass|refresh_token|client_id!"
            + (f"\n(Đã loại bỏ {skipped} dòng không hợp lệ)" if skipped else ""),
        )

    def add_hotmails(self):
        raw = self.txt_input.toPlainText().strip()
        if not raw:
            QMessageBox.warning(self, "Chưa nhập nick", "Vui lòng dán ít nhất 1 dòng tài khoản Hotmail!")
            return
        lines = []
        skipped = 0
        for raw_line in raw.splitlines():
            s = raw_line.strip()
            if not s or s.startswith("#"):
                continue
            norm = normalize_hotmail_line(s)
            if norm:
                lines.append(norm)
            else:
                skipped += 1
        merged, added, dup = merge_hotmail_lines(read_hotmail_lines(), lines)
        save_hotmail_lines(merged)
        self.txt_input.clear()
        msg = f"Đã chuẩn hóa và nạp thêm {added} nick Hotmail vào kho!"
        if dup:
            msg += f"\n(Bỏ qua {dup} nick đã có sẵn)"
        if skipped:
            msg += f"\n(Đã bỏ qua {skipped} dòng không hợp lệ)"
        QMessageBox.information(self, "Nạp thành công", msg)
        self.update_stock_display()

    def dedup_hotmails(self):
        current = read_hotmail_lines()
        merged, _, _ = merge_hotmail_lines([], current)
        diff = len(current) - len(merged)
        save_hotmail_lines(merged)
        QMessageBox.information(self, "Lọc trùng hoàn tất", f"Đã chuẩn hóa và loại bỏ {diff} nick trùng lặp! Còn lại {len(merged)} nick duy nhất.")
        self.update_stock_display()


# ==================== DIALOG: MULTI-TAB REG ====================
class MultiTabRegDialog(QDialog):
    """Hộp thoại Quản lý & Khởi chạy Reg Facebook Multi-LDPlayer (Mỗi máy 1 luồng riêng)."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🚀 Khởi Chạy Reg Facebook Multi-LDPlayer (Mỗi Máy 1 Luồng)")
        self.resize(1120, 680)
        self.setStyleSheet("""
            QDialog { background-color: #0f172a; color: #f8fafc; }
            QLabel { color: #e2e8f0; font-size: 13px; }
            QTableWidget { background-color: #1e293b; color: #f8fafc; gridline-color: #334155; border: 1px solid #334155; border-radius: 8px; font-size: 13px; }
            QHeaderView::section { background-color: #0f172a; color: #94a3b8; font-weight: bold; border-bottom: 2px solid #334155; padding: 7px; }
            QSpinBox { background-color: #0f172a; color: #f8fafc; border: 1px solid #334155; border-radius: 6px; padding: 4px 8px; }
            /* CẤU HÌNH SELECT / QCOMBOBOX: NỀN TRẮNG CHỮ ĐEN */
            QComboBox {
                background-color: #ffffff;
                color: #000000;
                border: 1px solid #94a3b8;
                border-radius: 6px;
                padding: 4px 24px 4px 8px;
                font-size: 13px;
                font-weight: 500;
            }
            QComboBox:hover {
                border: 1px solid #2563eb;
                background-color: #f8fafc;
            }
            QComboBox::drop-down {
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 22px;
                border-left: 1px solid #cbd5e1;
                background-color: #f1f5f9;
                border-top-right-radius: 5px;
                border-bottom-right-radius: 5px;
            }
            QComboBox::drop-down:hover {
                background-color: #e2e8f0;
            }
            QComboBox::down-arrow {
                image: none;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-top: 5px solid #0f172a;
                width: 0px;
                height: 0px;
            }
            QComboBox QAbstractItemView {
                background-color: #ffffff;
                color: #000000;
                selection-background-color: #2563eb;
                selection-color: #ffffff;
                border: 1px solid #94a3b8;
                border-radius: 6px;
                padding: 2px;
                outline: 0px;
            }
            QComboBox QAbstractItemView::item {
                min-height: 26px;
                padding: 4px 8px;
                color: #000000;
                background-color: #ffffff;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #e2e8f0;
                color: #000000;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #2563eb;
                color: #ffffff;
            }
            QPushButton { border-radius: 6px; padding: 8px 16px; font-weight: bold; font-size: 13px; }
        """)

        self.all_tabs: list[dict] = []
        self.proxies: list[str] = []
        self.active_processes: list[subprocess.Popen] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Header Row
        header_row = QHBoxLayout()
        title_box = QVBoxLayout()
        lbl_h1 = QLabel("🚀 KHỞI CHẠY REG FACEBOOK MULTI-TAB (MỖI MÁY 1 LUỒNG)")
        lbl_h1.setStyleSheet("font-size: 16px; font-weight: bold; color: #f43f5e;")
        lbl_sub = QLabel("Tùy chọn bật bao nhiêu tab tùy ý, gán riêng từng Proxy cho từng máy và chạy song song độc lập.")
        lbl_sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_box.addWidget(lbl_h1)
        title_box.addWidget(lbl_sub)
        header_row.addLayout(title_box, stretch=2)

        # Fast shortcuts to Proxy and Hotmail dialogs
        btn_quick_proxy = QPushButton("⚙️ Cài Đặt Proxy")
        btn_quick_proxy.setStyleSheet("background-color: #0284c7; color: white;")
        btn_quick_proxy.clicked.connect(self.open_proxy_manager)
        header_row.addWidget(btn_quick_proxy)

        btn_quick_hotmail = QPushButton("📬 Cấu Hình Hotmail")
        btn_quick_hotmail.setStyleSheet("background-color: #7c3aed; color: white;")
        btn_quick_hotmail.clicked.connect(self.open_hotmail_config)
        header_row.addWidget(btn_quick_hotmail)

        btn_wipe_google = QPushButton("🧹 Reset Máy & Đổi Info Ảo")
        btn_wipe_google.setStyleSheet("background-color: #be123c; color: white;")
        btn_wipe_google.clicked.connect(self.wipe_google_accounts)
        header_row.addWidget(btn_wipe_google)
        layout.addLayout(header_row)

        # Machine Table
        self.table = QTableWidget()
        cols = ["Chọn Chạy", "ID Tab", "Tên Máy Ảo LDPlayer", "Trạng Thái Máy", "Cổng ADB", "Gán Proxy Cho Máy Này", "Trạng Thái Luồng"]
        self.table.setColumnCount(len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)

        # Selection shortcuts row
        sel_row = QHBoxLayout()
        btn_sel_all = QPushButton("☑ Chọn Tất Cả Máy")
        btn_sel_all.setStyleSheet("background-color: #334155; color: #f8fafc;")
        btn_sel_all.clicked.connect(self.select_all_tabs)
        sel_row.addWidget(btn_sel_all)

        btn_desel_all = QPushButton("☐ Bỏ Chọn Hết")
        btn_desel_all.setStyleSheet("background-color: #334155; color: #f8fafc;")
        btn_desel_all.clicked.connect(self.deselect_all_tabs)
        sel_row.addWidget(btn_desel_all)

        btn_rescan = QPushButton("🔄 Quét Lại Máy Ảo")
        btn_rescan.setStyleSheet("background-color: #0f766e; color: white;")
        btn_rescan.clicked.connect(self.reload_tabs)
        sel_row.addWidget(btn_rescan)

        sel_row.addStretch()

        # Settings: Loops count
        sel_row.addWidget(QLabel("<b>Số vòng / Nick cần tạo:</b>"))
        self.spn_loops = QSpinBox()
        self.spn_loops.setRange(0, 1000)
        self.spn_loops.setValue(0)
        self.spn_loops.setSpecialValueText("0 (Vô hạn)")
        self.spn_loops.setFixedWidth(120)
        sel_row.addWidget(self.spn_loops)

        self.chk_auto_launch = QCheckBox("Tự động mở máy ảo nếu chưa bật")
        self.chk_auto_launch.setChecked(True)
        self.chk_auto_launch.setStyleSheet("color: #38bdf8; font-weight: bold;")
        sel_row.addWidget(self.chk_auto_launch)

        layout.addLayout(sel_row)

        # Config Box: Password & Email Source
        cfg_box = QGroupBox("⚙️ CẤU HÌNH ĐĂNG KÝ (MẬT KHẨU & NGUỒN EMAIL)")
        cfg_box.setStyleSheet("""
            QGroupBox {
                border: 1px solid #334155;
                border-radius: 8px;
                margin-top: 6px;
                padding-top: 14px;
                padding-bottom: 8px;
                font-weight: bold;
                color: #38bdf8;
                font-size: 13px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 14px;
                padding: 0 6px;
            }
            QRadioButton {
                color: #f8fafc;
                font-size: 13px;
                spacing: 6px;
            }
            QLineEdit {
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 13px;
            }
        """)
        cfg_layout = QVBoxLayout(cfg_box)
        cfg_layout.setSpacing(8)

        # 0.1 Hàng chọn Bản Ứng Dụng Facebook
        app_row = QHBoxLayout()
        app_lbl = QLabel("<b>Bản Reg:</b>")
        app_lbl.setFixedWidth(80)
        self.rad_app_katana = QRadioButton("🤖 FB Katana (YOLO)")
        self.rad_app_lite = QRadioButton("⚡ FB Lite (Bản Nhẹ)")
        self.rad_app_ig = QRadioButton("🔥 IG ➔ FB Meta (Tut Bỏ Qua 282)")

        self.grp_app = QButtonGroup(self)
        self.grp_app.addButton(self.rad_app_katana)
        self.grp_app.addButton(self.rad_app_lite)
        self.grp_app.addButton(self.rad_app_ig)

        # Lưu nhớ lựa chọn trước đó của người dùng (không bị ép về Katana)
        last_app = getattr(MultiTabRegDialog, "LAST_CHOSEN_APP", "lite")
        if last_app == "ig":
            self.rad_app_ig.setChecked(True)
        elif last_app == "lite":
            self.rad_app_lite.setChecked(True)
        else:
            self.rad_app_katana.setChecked(True)

        self.rad_app_katana.toggled.connect(self.on_app_choice_changed)
        self.rad_app_lite.toggled.connect(self.on_app_choice_changed)
        self.rad_app_ig.toggled.connect(self.on_app_choice_changed)
        self.on_app_choice_changed()

        app_row.addWidget(app_lbl)
        app_row.addWidget(self.rad_app_katana)
        app_row.addWidget(self.rad_app_lite)
        app_row.addWidget(self.rad_app_ig)
        app_row.addStretch()
        cfg_layout.addLayout(app_row)

        # 0.2 Hàng chọn Chế độ Kháng 282
        appeal_row = QHBoxLayout()
        appeal_lbl = QLabel("<b>Kháng 282:</b>")
        appeal_lbl.setFixedWidth(100)
        self.rad_appeal_on = QRadioButton("🛡️ Tự Động Kháng 282 (Giải Captcha AI & Nộp Selfie khi dính Checkpoint)")
        self.rad_appeal_on.setStyleSheet("color: #10b981; font-weight: bold; font-size: 13px;")
        self.rad_appeal_off = QRadioButton("⚡ Không Kháng (Chỉ Reg & Lưu Nick - Luồng Cũ)")
        self.rad_appeal_off.setStyleSheet("color: #f59e0b; font-size: 13px;")

        self.grp_appeal = QButtonGroup(self)
        self.grp_appeal.addButton(self.rad_appeal_on)
        self.grp_appeal.addButton(self.rad_appeal_off)
        self.rad_appeal_on.setChecked(True)

        appeal_row.addWidget(appeal_lbl)
        appeal_row.addWidget(self.rad_appeal_on)
        appeal_row.addWidget(self.rad_appeal_off)
        appeal_row.addStretch()
        cfg_layout.addLayout(appeal_row)

        # 1. Row Mật khẩu
        pwd_box = QVBoxLayout()
        pwd_row = QHBoxLayout()
        pwd_lbl = QLabel("<b>Mật khẩu:</b>")
        pwd_lbl.setFixedWidth(100)
        self.rad_pwd_random = QRadioButton("🎲 Ngẫu nhiên chuẩn FB (12-14 ký tự: Hoa, Thường, Số & Ký tự đặc biệt)")
        self.btn_preview_pwd = QPushButton("👁️ Xem Mẫu")
        self.btn_preview_pwd.setStyleSheet("background-color: #334155; color: #38bdf8; padding: 3px 8px; font-size: 11px;")
        self.btn_preview_pwd.clicked.connect(self.show_sample_passwords)

        self.rad_pwd_custom = QRadioButton("🔒 Cố định tùy chỉnh:")
        self.txt_custom_pwd = ClickableLineEdit("MatKhau@2026VN#")
        self.txt_custom_pwd.setPlaceholderText("Nhập pass chung...")
        self.txt_custom_pwd.setFixedWidth(165)
        # Luôn mở khóa: Bấm chuột vào ô hoặc gõ chữ sẽ tự động chọn chế độ Cố định tùy chỉnh!
        self.txt_custom_pwd.clicked.connect(lambda: self.rad_pwd_custom.setChecked(True))
        self.txt_custom_pwd.textEdited.connect(lambda: self.rad_pwd_custom.setChecked(True))

        self.btn_fill_strong = QPushButton("⚡ Pass Gợi Ý")
        self.btn_fill_strong.setStyleSheet("background-color: #0369a1; color: white; padding: 4px 10px; font-size: 11px; font-weight: bold;")
        self.btn_fill_strong.clicked.connect(self.fill_strong_template)

        self.grp_pwd = QButtonGroup(self)
        self.grp_pwd.addButton(self.rad_pwd_random)
        self.grp_pwd.addButton(self.rad_pwd_custom)
        self.rad_pwd_random.setChecked(True)
        self.rad_pwd_custom.toggled.connect(self.on_pwd_mode_changed)

        pwd_row.addWidget(pwd_lbl)
        pwd_row.addWidget(self.rad_pwd_random)
        pwd_row.addWidget(self.btn_preview_pwd)
        pwd_row.addWidget(self.rad_pwd_custom)
        pwd_row.addWidget(self.txt_custom_pwd)
        pwd_row.addWidget(self.btn_fill_strong)
        pwd_row.addStretch()
        pwd_box.addLayout(pwd_row)

        # Real-time Password Policy Feedback Label
        self.lbl_pwd_policy = QLabel("💡 Facebook quy định: Mật khẩu tối thiểu 6 ký tự (khuyến nghị >= 12 ký tự), kết hợp chữ hoa, thường, số và ký tự đặc biệt (@, #, !, _, .), tuyệt đối không trùng tên người dùng.")
        self.lbl_pwd_policy.setStyleSheet("color: #94a3b8; font-size: 12px; margin-left: 90px;")
        self.txt_custom_pwd.textChanged.connect(self.validate_custom_password)
        pwd_box.addWidget(self.lbl_pwd_policy)

        cfg_layout.addLayout(pwd_box)

        # 2. Row Nguồn Mail & Đuôi Free Mail
        mail_row = QHBoxLayout()
        mail_lbl = QLabel("<b>Nguồn Mail:</b>")
        mail_lbl.setFixedWidth(100)
        self.rad_mail_auto = QRadioButton("📬 Ưu tiên Hotmail OAuth2 (Hết tự sang Free Mail)")
        self.rad_mail_hotmail = QRadioButton("📮 Chỉ dùng Hotmail OAuth2")
        self.rad_mail_free = QRadioButton("🌐 Chỉ dùng Free Mail (Tempmail API)")

        self.grp_mail = QButtonGroup(self)
        self.grp_mail.addButton(self.rad_mail_auto)
        self.grp_mail.addButton(self.rad_mail_hotmail)
        self.grp_mail.addButton(self.rad_mail_free)
        self.rad_mail_auto.setChecked(True)

        mail_row.addWidget(mail_lbl)
        mail_row.addWidget(self.rad_mail_auto)
        mail_row.addWidget(self.rad_mail_hotmail)
        mail_row.addWidget(self.rad_mail_free)
        mail_row.addStretch()

        mail_row.addWidget(QLabel("<b>Đuôi Mail Free:</b>"))
        self.cmb_mail_domain = QComboBox()
        self.cmb_mail_domain.setView(QListView())
        self.cmb_mail_domain.addItem("Ngẫu nhiên tất cả (@tempmail.id.vn, @nghienplus...)", "all")
        self.cmb_mail_domain.addItem("tempmail.id.vn", "tempmail.id.vn")
        self.cmb_mail_domain.addItem("nghienplus.io.vn", "nghienplus.io.vn")
        self.cmb_mail_domain.addItem("uki.io.vn", "uki.io.vn")
        self.cmb_mail_domain.addItem("hathitrannhien.edu.vn", "hathitrannhien.edu.vn")
        self.cmb_mail_domain.addItem("1trick.net", "1trick.net")
        mail_row.addWidget(self.cmb_mail_domain)

        cfg_layout.addLayout(mail_row)
        layout.addWidget(cfg_box)

        # Bottom Action Bar
        action_bar = QFrame()
        action_bar.setStyleSheet("background-color: #1e293b; border-radius: 8px; padding: 6px;")
        ab_layout = QHBoxLayout(action_bar)

        self.btn_start = QPushButton("🚀 BẮT ĐẦU CHẠY REG (MỖI MÁY 1 LUỒNG)")
        self.btn_start.setStyleSheet("background-color: #dc2626; color: white; font-size: 14px; padding: 10px 24px;")
        self.btn_start.clicked.connect(self.start_multi_reg)
        ab_layout.addWidget(self.btn_start)

        self.btn_stop = QPushButton("⏹️ DỪNG TẤT CẢ LUỒNG")
        self.btn_stop.setStyleSheet("background-color: #7f1d1d; color: #fecaca; font-size: 14px; padding: 10px 20px;")
        self.btn_stop.clicked.connect(self.stop_all_threads)
        self.btn_stop.setEnabled(False)
        ab_layout.addWidget(self.btn_stop)

        ab_layout.addStretch()
        btn_close = QPushButton("Đóng")
        btn_close.setStyleSheet("background-color: #475569; color: white; padding: 8px 18px;")
        btn_close.clicked.connect(self.accept)
        ab_layout.addWidget(btn_close)

        layout.addWidget(action_bar)

        self.reload_tabs()

    def on_app_choice_changed(self):
        if hasattr(self, "rad_app_ig") and self.rad_app_ig.isChecked():
            MultiTabRegDialog.LAST_CHOSEN_APP = "ig"
            self.rad_app_ig.setStyleSheet("color: #f43f5e; font-weight: bold; font-size: 13px;")
            self.rad_app_lite.setStyleSheet("color: #94a3b8; font-size: 13px;")
            self.rad_app_katana.setStyleSheet("color: #94a3b8; font-size: 13px;")
        elif self.rad_app_lite.isChecked():
            MultiTabRegDialog.LAST_CHOSEN_APP = "lite"
            self.rad_app_lite.setStyleSheet("color: #10b981; font-weight: bold; font-size: 13px;")
            self.rad_app_katana.setStyleSheet("color: #94a3b8; font-size: 13px;")
            if hasattr(self, "rad_app_ig"):
                self.rad_app_ig.setStyleSheet("color: #94a3b8; font-size: 13px;")
        else:
            MultiTabRegDialog.LAST_CHOSEN_APP = "katana"
            self.rad_app_katana.setStyleSheet("color: #38bdf8; font-weight: bold; font-size: 13px;")
            self.rad_app_lite.setStyleSheet("color: #94a3b8; font-size: 13px;")
            if hasattr(self, "rad_app_ig"):
                self.rad_app_ig.setStyleSheet("color: #94a3b8; font-size: 13px;")

    def on_pwd_mode_changed(self, is_custom: bool):
        if is_custom:
            self.txt_custom_pwd.setStyleSheet(
                "background-color: #1e293b; color: #ffffff; border: 2px solid #38bdf8; "
                "border-radius: 6px; padding: 4px 8px; font-weight: bold; font-size: 13px;"
            )
            self.btn_fill_strong.setStyleSheet(
                "background-color: #0284c7; color: white; padding: 4px 10px; font-size: 11px; font-weight: bold;"
            )
            self.validate_custom_password(self.txt_custom_pwd.text())
        else:
            self.txt_custom_pwd.setStyleSheet(
                "background-color: #0f172a; color: #94a3b8; border: 1px solid #475569; "
                "border-radius: 6px; padding: 4px 8px; font-size: 13px;"
            )
            self.btn_fill_strong.setStyleSheet(
                "background-color: #334155; color: #cbd5e1; padding: 4px 10px; font-size: 11px;"
            )
            self.lbl_pwd_policy.setText("🎲 Chế độ ngẫu nhiên: Tự động tạo mật khẩu 12-14 ký tự (Hoa, Thường, Số, Ký tự đặc biệt) loại trừ 100% tên/họ người dùng.")
            self.lbl_pwd_policy.setStyleSheet("color: #38bdf8; font-size: 12px; margin-left: 90px;")

    def show_sample_passwords(self):
        try:
            from reg_fb_lite import generate_random_password
            samples = [generate_random_password() for _ in range(3)]
            msg = "Các mẫu mật khẩu ngẫu nhiên đạt chuẩn 100% bảo mật Facebook:\n\n" + "\n".join(f"• {p} ({len(p)} ký tự)" for p in samples) + "\n\n(Không bao giờ trùng họ tên, không bị Facebook báo 'dễ đoán')"
            QMessageBox.information(self, "Mẫu Mật Khẩu Chuẩn FB", msg)
        except Exception as e:
            QMessageBox.information(self, "Mẫu Mật Khẩu", "Mẫu: Summit@84920Kz (13 ký tự)\nQuantum_37192Vn (14 ký tự)")

    def fill_strong_template(self):
        self.rad_pwd_custom.setChecked(True)
        try:
            from reg_fb_lite import generate_random_password
            self.txt_custom_pwd.setText(generate_random_password())
        except Exception:
            self.txt_custom_pwd.setText("Summit@2026VN#")

    def validate_custom_password(self, text: str):
        if not self.rad_pwd_custom.isChecked():
            return
        txt = text.strip()
        if not txt:
            self.lbl_pwd_policy.setText("⚠️ Chưa nhập mật khẩu cố định!")
            self.lbl_pwd_policy.setStyleSheet("color: #f59e0b; font-size: 12px; margin-left: 90px;")
            return
        has_upper = any(c.isupper() for c in txt)
        has_lower = any(c.islower() for c in txt)
        has_digit = any(c.isdigit() for c in txt)
        has_spec = any(c in "@#._!*%&-$^" for c in txt)
        length = len(txt)

        if length < 6:
            self.lbl_pwd_policy.setText(f"❌ Quá ngắn ({length} ký tự)! Facebook yêu cầu tối thiểu 6 ký tự.")
            self.lbl_pwd_policy.setStyleSheet("color: #ef4444; font-size: 12px; font-weight: bold; margin-left: 90px;")
        elif length < 10:
            self.lbl_pwd_policy.setText(f"⚠️ Độ dài {length} ký tự (Facebook khuyến nghị >= 12 ký tự để tránh checkpoint).")
            self.lbl_pwd_policy.setStyleSheet("color: #f59e0b; font-size: 12px; margin-left: 90px;")
        elif not (has_upper and has_lower and has_digit and has_spec):
            missing = []
            if not has_upper: missing.append("Hoa")
            if not has_lower: missing.append("Thường")
            if not has_digit: missing.append("Số")
            if not has_spec: missing.append("Ký tự đặc biệt")
            self.lbl_pwd_policy.setText(f"⚠️ Thiếu nhóm ký tự: {', '.join(missing)}! Cần kết hợp đủ 4 nhóm để chống 'Mật khẩu quá dễ đoán'.")
            self.lbl_pwd_policy.setStyleSheet("color: #f59e0b; font-size: 12px; margin-left: 90px;")
        else:
            self.lbl_pwd_policy.setText(f"✅ ĐẠT CHUẨN TỐI ƯU FACEBOOK: {length} ký tự, đủ chữ hoa, thường, số & ký tự đặc biệt!")
            self.lbl_pwd_policy.setStyleSheet("color: #10b981; font-size: 12px; font-weight: bold; margin-left: 90px;")

    def open_proxy_manager(self):
        dlg = ProxyManagerDialog(self)
        dlg.exec()
        self.reload_tabs()

    def open_hotmail_config(self):
        dlg = HotmailConfigDialog(self)
        dlg.exec()

    def wipe_google_accounts(self):
        ans = QMessageBox.question(
            self,
            "Xác nhận Reset & Đổi Info Máy Ảo",
            "Bạn có muốn đổi toàn bộ Android ID mới, đổi Model phần cứng (Samsung S23/S21/Xiaomi), xóa sạch cache tài khoản Google & làm sạch cả Facebook Katana và FB Lite trên các máy ảo không?",
            QMessageBox.Yes | QMessageBox.No
        )
        if ans != QMessageBox.Yes:
            return

        import secrets, random
        adb_bin = str(ADB_PATH)
        success_devs = []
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

        for t in self.all_tabs:
            dev = t["device_id"]
            try:
                brand, base_model = random.choice(brands_models)
                chosen_model = f"{base_model}-{secrets.token_hex(2).upper()}"
                new_aid = secrets.token_hex(8)
                new_gaid = f"{secrets.token_hex(4)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(6)}"

                # Đổi Android ID, GAID, Device Name
                subprocess.run([adb_bin, "-s", dev, "shell", "settings", "put", "secure", "android_id", new_aid], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "settings", "put", "secure", "advertising_id", new_gaid], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "settings", "put", "global", "device_name", chosen_model], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "settings", "put", "secure", "bluetooth_name", chosen_model], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "settings", "put", "secure", "autofill_service", "null"], capture_output=True, timeout=3)

                # Cập nhật thông số phần cứng vào bộ nhớ kernel Android qua su root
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
                    subprocess.run([adb_bin, "-s", dev, "shell", f"su 0 setprop {prop} {val}"], capture_output=True, timeout=2)

                # Dọn dẹp tài khoản Google
                subprocess.run([adb_bin, "-s", dev, "shell", "su 0 sqlite3 /data/system_de/0/accounts_de.db 'DELETE FROM accounts; DELETE FROM grants; DELETE FROM shared_accounts;'"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "su 0 sqlite3 /data/system_ce/0/accounts_ce.db 'DELETE FROM accounts; DELETE FROM authtokens; DELETE FROM extras;'"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "su 0 rm -f /data/system/sync/accounts.xml"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "am", "force-stop", "com.google.android.gms"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "pm", "clear", "com.google.android.gsf"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "am", "force-stop", "com.android.vending"], capture_output=True, timeout=5)

                # Tắt và dọn sạch cả 2 bản Facebook
                subprocess.run([adb_bin, "-s", dev, "shell", "am", "force-stop", "com.facebook.katana"], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "am", "force-stop", "com.facebook.lite"], capture_output=True, timeout=3)
                subprocess.run([adb_bin, "-s", dev, "shell", "pm", "clear", "com.facebook.katana"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "pm", "clear", "com.facebook.lite"], capture_output=True, timeout=5)
                subprocess.run([adb_bin, "-s", dev, "shell", "rm", "-rf", "/sdcard/Android/data/com.facebook.*", "/sdcard/Android/media/com.facebook.*", "/sdcard/.facebook*"], capture_output=True, timeout=3)

                success_devs.append(dev)
            except Exception as e:
                print(f"Lỗi reset {dev}: {e}")

        QMessageBox.information(
            self,
            "Đã Reset & Đổi Info Thành Công",
            f"🎉 Đã làm sạch sâu, đổi Android ID mới, gán Model mới ({chosen_model}) và xóa sạch dữ liệu Facebook trên {len(success_devs)} máy ảo ({', '.join(success_devs)})!\n\nThiết bị đã sẵn sàng cho chu kỳ reg tài khoản mới."
        )

    def reload_tabs(self):
        auto_fix_all_configs()
        self.all_tabs = scan_all_ld_tabs()
        self.proxies = read_proxy_lines()
        num_px = len(self.proxies)

        self.table.setRowCount(len(self.all_tabs))
        for row, t in enumerate(self.all_tabs):
            # Checkbox
            cb = QCheckBox()
            # Mặc định tick chọn máy đang chạy, hoặc máy 0 nếu không máy nào chạy
            cb.setChecked(t["is_running"] or (row == 0 and not any(x["is_running"] for x in self.all_tabs)))
            cb_widget = QWidget()
            cb_layout = QHBoxLayout(cb_widget)
            cb_layout.addWidget(cb)
            cb_layout.setAlignment(Qt.AlignCenter)
            cb_layout.setContentsMargins(0, 0, 0, 0)
            self.table.setCellWidget(row, 0, cb_widget)

            # ID
            self.table.setItem(row, 1, QTableWidgetItem(f"ID: {t['index']}"))

            # Name
            self.table.setItem(row, 2, QTableWidgetItem(t["name"]))

            # Status Machine
            st_text = "🟢 Đang mở" if t["is_running"] else "⚪ Chưa mở"
            st_item = QTableWidgetItem(st_text)
            st_item.setForeground(QColor("#10b981") if t["is_running"] else QColor("#94a3b8"))
            self.table.setItem(row, 3, st_item)

            # Port
            self.table.setItem(row, 4, QTableWidgetItem(t["device_id"]))

            # Proxy Combo
            cmb_proxy = QComboBox()
            cmb_proxy.setView(QListView())
            cmb_proxy.addItem("⚡ [Tự động phân phối Proxy]", -1)
            for p_idx, p_entry in enumerate(self.proxies):
                disp = safe_proxy_display(p_entry)
                short_p = disp if len(disp) <= 36 else disp[:36] + "..."
                cmb_proxy.addItem(f"🔑 Proxy #{p_idx + 1} ({short_p})", p_idx)

            # Default select Proxy #(row % num_px + 1)
            if num_px > 0:
                cmb_proxy.setCurrentIndex((row % num_px) + 1)
            else:
                cmb_proxy.setCurrentIndex(0)

            self.table.setCellWidget(row, 5, cmb_proxy)

            # Thread Status
            self.table.setItem(row, 6, QTableWidgetItem("⚪ Sẵn sàng"))

    def select_all_tabs(self):
        for row in range(self.table.rowCount()):
            w = self.table.cellWidget(row, 0)
            if w:
                cb = w.findChild(QCheckBox)
                if cb:
                    cb.setChecked(True)

    def deselect_all_tabs(self):
        for row in range(self.table.rowCount()):
            w = self.table.cellWidget(row, 0)
            if w:
                cb = w.findChild(QCheckBox)
                if cb:
                    cb.setChecked(False)

    def start_multi_reg(self):
        selected_rows = []
        for row in range(self.table.rowCount()):
            w = self.table.cellWidget(row, 0)
            if w:
                cb = w.findChild(QCheckBox)
                if cb and cb.isChecked():
                    selected_rows.append(row)

        if not selected_rows:
            QMessageBox.warning(self, "Chưa chọn máy", "Vui lòng tick chọn ít nhất 1 máy ảo để chạy!")
            return

        loops = self.spn_loops.value()
        auto_launch = self.chk_auto_launch.isChecked()
        if hasattr(self, "rad_app_ig") and self.rad_app_ig.isChecked():
            script_path = str(PROJECT_ROOT / "reg_ig_to_fb.py")
            app_tag = "IG ➔ FB (Meta Tut)"
        elif self.rad_app_katana.isChecked():
            script_path = str(PROJECT_ROOT / "src" / "faceautovn" / "main.py")
            app_tag = "Katana (AI YOLO)"
        else:
            script_path = str(PROJECT_ROOT / "reg_and_khang.py")
            app_tag = "FB Lite"

        appeal_flag = "--appeal" if self.rad_appeal_on.isChecked() else "--no-appeal"
        appeal_tag = "Kháng 282" if self.rad_appeal_on.isChecked() else "Không Kháng"
        num_px = len(self.proxies)

        started_count = 0
        for order_idx, row in enumerate(selected_rows):
            t = self.all_tabs[row]
            idx = t["index"]
            name = t["name"]
            dev = t["device_id"]

            # Launch tab if not running
            if not t["is_running"] and auto_launch:
                launch_ld_tab(t)
                time.sleep(1.5)

            # Resolve proxy index
            cmb_proxy = self.table.cellWidget(row, 5)
            if cmb_proxy:
                p_val = cmb_proxy.currentData()
                proxy_idx = (order_idx % max(1, num_px)) if (p_val is None or p_val < 0) else p_val
            else:
                proxy_idx = order_idx % max(1, num_px)

            import base64
            pwd_mode = "custom" if self.rad_pwd_custom.isChecked() else "random"
            custom_pwd = self.txt_custom_pwd.text().strip() or "MatKhau@2026VN#"
            custom_pwd_b64 = base64.b64encode(custom_pwd.encode("utf-8")).decode("ascii")
            if self.rad_mail_hotmail.isChecked():
                mail_source = "hotmail"
            elif self.rad_mail_free.isChecked():
                mail_source = "freemail"
            else:
                mail_source = "auto"
            mail_domain_data = self.cmb_mail_domain.currentData()
            if mail_domain_data:
                mail_domain = str(mail_domain_data)
            else:
                raw_d = self.cmb_mail_domain.currentText().strip()
                if not raw_d or "ngẫu nhiên" in raw_d.lower() or "tất cả" in raw_d.lower():
                    mail_domain = "all"
                else:
                    mail_domain = raw_d.split()[0].replace("@", "")

            # Đảm bảo tắt hoàn toàn bản Facebook đối nghịch trước khi mở luồng
            try:
                if self.rad_app_katana.isChecked():
                    subprocess.run([str(ADB_PATH), "-s", dev, "shell", "am", "force-stop", "com.facebook.lite"], capture_output=True, timeout=2)
                else:
                    subprocess.run([str(ADB_PATH), "-s", dev, "shell", "am", "force-stop", "com.facebook.katana"], capture_output=True, timeout=2)
            except Exception:
                pass

            title = f"FaceAutoVN - {name} (ID {idx}) - {app_tag} [{appeal_tag}] - Proxy #{proxy_idx + 1}"
            cmd = (
                f'title {title} & chcp 65001 >nul & cd /d "{PROJECT_ROOT}" & '
                f'python -u "{script_path}" --device {dev} --proxy-idx {proxy_idx} --loops {loops} '
                f'{appeal_flag} --pwd-mode {pwd_mode} --custom-pwd-b64 {custom_pwd_b64} --mail-source {mail_source} --mail-domain "{mail_domain}"'
            )

            try:
                proc = subprocess.Popen(
                    f'start "{title}" conhost.exe cmd /k "{cmd}"',
                    shell=True,
                    cwd=str(PROJECT_ROOT)
                )
                self.active_processes.append(proc)
                started_count += 1

                st_item = QTableWidgetItem(f"🟢 {app_tag} (Proxy #{proxy_idx + 1})")
                st_item.setForeground(QColor("#10b981"))
                self.table.setItem(row, 6, st_item)
            except Exception as e:
                st_item = QTableWidgetItem(f"🔴 Lỗi mở ({e})")
                st_item.setForeground(QColor("#ef4444"))
                self.table.setItem(row, 6, st_item)

        self.btn_stop.setEnabled(True)
        QMessageBox.information(
            self,
            "Đã khởi chạy Reg Multi-Tab",
            f"🎉 Đã khởi chạy thành công {started_count} luồng Auto Reg Facebook song song!\n\n"
            f"👉 Mỗi máy ảo được mở trong 1 cửa sổ Console riêng biệt (conhost.exe).\n"
            f"👉 Từng máy tự động xoay Proxy được gán, giải Captcha và kháng 282 hoàn toàn độc lập."
        )

    def stop_all_threads(self):
        try:
            subprocess.run('taskkill /F /T /FI "WINDOWTITLE eq FaceAutoVN - *"', shell=True, capture_output=True)
            subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'reg_and_khang|reg_fb_lite|reg_ig_to_fb' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
                ],
                capture_output=True, timeout=6,
            )
        except Exception:
            pass
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 6)
            if item and ("🟢" in item.text() or "Đang chạy" in item.text()):
                it = QTableWidgetItem("⏹️ Đã dừng")
                it.setForeground(QColor("#ef4444"))
                self.table.setItem(row, 6, it)
        self.btn_stop.setEnabled(False)
        QMessageBox.information(self, "Đã dừng luồng", "Đã gửi tín hiệu dừng toàn bộ các cửa sổ Reg đang chạy!")


# ==================== MAIN WINDOW ====================
class CheckLiveMainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FaceAutoVN — Quản Lý, Check Live & Kháng 282 Facebook (LDPlayer + OMOCaptcha AI)")
        self.resize(1380, 840)
        self.setMinimumSize(600, 450)

        self.all_accounts: list[dict] = []
        self.filtered_indices: list[int] = []
        self.selected_account_indices: set[int] = set()

        self.current_page: int = 1
        self.page_size: int = 25
        self._is_populating: bool = False

        self.worker: CheckLiveWorker | None = None
        self.khang_worker: Khang282Worker | None = None
        self.login_worker: QuickLoginWorker | None = None
        self.reg_worker: RegAndKhangWorker | None = None

        self._apply_dark_theme()
        self._build_ui()
        self.load_accounts_from_file()

        # Tự động reload bảng khi có nick mới được ghi vào file từ bất kỳ máy ảo nào
        self._last_file_mtime = ACC_FILE.stat().st_mtime if ACC_FILE.exists() else 0.0
        self.file_watch_timer = QTimer(self)
        self.file_watch_timer.setInterval(2500)
        self.file_watch_timer.timeout.connect(self._check_file_auto_reload)
        self.file_watch_timer.start()

    def _apply_dark_theme(self):
        self.setStyleSheet("""
            QMainWindow, QDialog {
                background-color: #0f172a;
                color: #f8fafc;
            }
            QLabel {
                color: #e2e8f0;
                font-size: 13px;
            }
            QLineEdit, QSpinBox, QDateEdit {
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 13px;
            }
            QLineEdit:focus, QSpinBox:focus, QDateEdit:focus {
                border: 1px solid #3b82f6;
            }
            /* CẤU HÌNH SELECT / QCOMBOBOX: NỀN TRẮNG CHỮ ĐEN */
            QComboBox {
                background-color: #ffffff;
                color: #000000;
                border: 1px solid #94a3b8;
                border-radius: 6px;
                padding: 5px 28px 5px 10px;
                font-size: 13px;
                font-weight: 500;
                min-height: 20px;
            }
            QComboBox:hover {
                border: 1px solid #2563eb;
                background-color: #f8fafc;
            }
            QComboBox:focus {
                border: 2px solid #2563eb;
            }
            QComboBox::drop-down {
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 24px;
                border-left: 1px solid #cbd5e1;
                background-color: #f1f5f9;
                border-top-right-radius: 5px;
                border-bottom-right-radius: 5px;
            }
            QComboBox::drop-down:hover {
                background-color: #e2e8f0;
            }
            QComboBox::down-arrow {
                image: none;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-top: 5px solid #0f172a;
                width: 0px;
                height: 0px;
            }
            QComboBox QAbstractItemView {
                background-color: #ffffff;
                color: #000000;
                selection-background-color: #2563eb;
                selection-color: #ffffff;
                border: 1px solid #94a3b8;
                border-radius: 6px;
                padding: 4px;
                outline: 0px;
            }
            QComboBox QAbstractItemView::item {
                min-height: 28px;
                padding: 5px 8px;
                color: #000000;
                background-color: #ffffff;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: #e2e8f0;
                color: #000000;
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: #2563eb;
                color: #ffffff;
            }
            QDateEdit::drop-down {
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 22px;
                border-left: 1px solid #334155;
            }
            QCalendarWidget QWidget {
                background-color: #0f172a;
                color: #f8fafc;
            }
            QCalendarWidget QAbstractItemView:enabled {
                background-color: #1e293b;
                color: #f8fafc;
                selection-background-color: #2563eb;
                selection-color: white;
            }
            QCalendarWidget QToolButton {
                background-color: #1e293b;
                color: #f8fafc;
                border-radius: 4px;
                padding: 4px;
            }
            QCalendarWidget QMenu {
                background-color: #1e293b;
                color: #f8fafc;
            }
            QPushButton {
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 7px 12px;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #334155;
            }
            QPushButton:disabled {
                color: #64748b;
                border-color: #1e293b;
            }
            QTableWidget {
                background-color: #1e293b;
                alternate-background-color: #172033;
                color: #f8fafc;
                gridline-color: #334155;
                border: 1px solid #334155;
                border-radius: 8px;
                font-size: 13px;
                selection-background-color: #2563eb;
            }
            QHeaderView::section {
                background-color: #0f172a;
                color: #94a3b8;
                font-weight: bold;
                font-size: 12px;
                padding: 8px 6px;
                border: none;
                border-bottom: 2px solid #334155;
                border-right: 1px solid #1e293b;
            }
            QProgressBar {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 6px;
                text-align: center;
                color: #f8fafc;
                font-weight: bold;
            }
            QProgressBar::chunk {
                background-color: #10b981;
                border-radius: 5px;
            }
        """)

    def _make_stat_card(self, title: str, value: str, accent_color: str) -> tuple[QFrame, QLabel]:
        frame = QFrame()
        frame.setStyleSheet(
            f"QFrame {{ background-color: #1e293b; border-left: 4px solid {accent_color}; "
            f"border-radius: 8px; padding: 6px 12px; }}"
        )
        v = QVBoxLayout(frame)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(1)
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600; border: none;")
        lbl_val = QLabel(value)
        lbl_val.setStyleSheet(f"color: {accent_color}; font-size: 19px; font-weight: bold; border: none;")
        v.addWidget(lbl_title)
        v.addWidget(lbl_val)
        return frame, lbl_val

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(14, 12, 14, 12)
        main_layout.setSpacing(10)

        # 1. Header & KPI Cards
        top_header = QHBoxLayout()
        lbl_h1 = QLabel("🛡️ FACEAUTOVN — QUẢN LÝ, CHECK LIVE & KHÁNG 282")
        lbl_h1.setStyleSheet("font-size: 16px; font-weight: bold; color: #f8fafc;")
        lbl_sub = QLabel(f"LDPlayer: 127.0.0.1:5555  |  File: {ACC_FILE.name}  |  OMOCaptcha: AI Solved")
        lbl_sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        top_header.addWidget(lbl_h1)
        top_header.addStretch()
        top_header.addWidget(lbl_sub)
        main_layout.addLayout(top_header)

        cards_frame = QFrame()
        cards_frame.setStyleSheet("QFrame { background: transparent; }")
        cards_layout = FlowLayout(cards_frame, margin=0, spacing=8)
        c_total, self.lbl_stat_total = self._make_stat_card("TỔNG NICK", "0", "#38bdf8")
        c_filter, self.lbl_stat_filter = self._make_stat_card("HIỂN THỊ", "0", "#a855f7")
        c_live, self.lbl_stat_live = self._make_stat_card("🟢 LIVE", "0", "#10b981")
        c_die, self.lbl_stat_die = self._make_stat_card("🔴 DIE", "0", "#ef4444")
        c_appealed, self.lbl_stat_appealed = self._make_stat_card("🔵 ĐÃ KHÁNG", "0", "#0ea5e9")
        c_unappealed, self.lbl_stat_unappealed = self._make_stat_card("⚪ CHƯA KHÁNG", "0", "#94a3b8")
        c_selected, self.lbl_stat_selected = self._make_stat_card("🎯 ĐÃ CHỌN", "0", "#ec4899")

        for card in (c_total, c_filter, c_live, c_die, c_appealed, c_unappealed, c_selected):
            cards_layout.addWidget(card)
        main_layout.addWidget(cards_frame)

        # 2. Search & Filter Bar (FlowLayout responsive - tự nhảy hàng khi thu nhỏ)
        filter_frame = QFrame()
        filter_frame.setStyleSheet("QFrame { background-color: #1e293b; border-radius: 8px; padding: 4px; }")
        filter_layout = FlowLayout(filter_frame, margin=4, spacing=8)

        self.inp_search = QLineEdit()
        self.inp_search.setPlaceholderText("🔍 Tìm theo UID, Email, Họ tên, Pass, OTP...")
        self.inp_search.setMinimumWidth(220)
        self.inp_search.textChanged.connect(self.on_filter_changed)

        self.cmb_live_status = QComboBox()
        self.cmb_live_status.setView(QListView())
        self.cmb_live_status.addItems([
            "Tất cả Live/Die",
            "🟢 Chỉ nick LIVE",
            "🔴 Chỉ nick DIE",
            "🟡 Chưa check (UNKNOWN)",
        ])
        self.cmb_live_status.currentIndexChanged.connect(self.on_filter_changed)

        self.cmb_appeal_status = QComboBox()
        self.cmb_appeal_status.setView(QListView())
        self.cmb_appeal_status.addItems([
            "Tất cả trạng thái Kháng",
            "⚪ CHƯA KHÁNG (Cần kháng)",
            "🔵 ĐÃ KHÁNG (Chờ duyệt)",
            "🔑 SAI MẬT KHẨU",
            "🔴 KHÁNG THẤT BẠI",
            "🟢 ĐÃ VỀ / SỐNG LẠI (LIVE)",
        ])
        self.cmb_appeal_status.currentIndexChanged.connect(self.on_filter_changed)

        # Bộ lọc theo loại tài khoản: FB, IG, Cả hai
        self.cmb_acc_type = QComboBox()
        self.cmb_acc_type.setView(QListView())
        self.cmb_acc_type.addItems([
            "Tất cả Loại TK",
            "📘 Facebook (FB)",
            "📷 Instagram (IG)",
            "🔗 Cả FB & IG",
        ])
        self.cmb_acc_type.setToolTip("Lọc danh sách theo loại tài khoản (Facebook, Instagram hoặc Cả hai)")
        self.cmb_acc_type.currentIndexChanged.connect(self.on_filter_changed)

        self.chk_date = QCheckBox("📅 Lọc ngày:")
        self.chk_date.setStyleSheet("font-weight: 600; color: #38bdf8;")
        self.chk_date.setToolTip("Tích vào để lọc danh sách tài khoản theo ngày được chọn")
        self.chk_date.toggled.connect(self.on_filter_changed)

        self.date_picker = QDateEdit()
        self.date_picker.setCalendarPopup(True)
        self.date_picker.setDisplayFormat("dd/MM/yyyy")
        self.date_picker.setDate(QDate.currentDate())
        self.date_picker.setFixedWidth(125)
        self.date_picker.setToolTip("Chọn ngày tháng cần lọc")
        self.date_picker.dateChanged.connect(self.on_date_changed)

        btn_today = QPushButton("Hôm nay")
        btn_today.setStyleSheet("padding: 5px 8px; font-size: 12px; background-color: #334155;")
        btn_today.setToolTip("Nhảy nhanh đến ngày hôm nay")
        btn_today.clicked.connect(self.set_filter_today)

        self.inp_domain = QLineEdit()
        self.inp_domain.setPlaceholderText("📧 Đuôi mail (@hotmail.com...)")
        self.inp_domain.setFixedWidth(180)
        self.inp_domain.textChanged.connect(self.on_filter_changed)

        btn_reset_filter = QPushButton("✖ Xóa lọc")
        btn_reset_filter.clicked.connect(self.reset_filters)

        filter_layout.addWidget(QLabel("Tìm kiếm:"))
        filter_layout.addWidget(self.inp_search)
        filter_layout.addWidget(QLabel("Live:"))
        filter_layout.addWidget(self.cmb_live_status)
        filter_layout.addWidget(QLabel("Kháng 282:"))
        filter_layout.addWidget(self.cmb_appeal_status)
        filter_layout.addWidget(QLabel("Loại TK:"))
        filter_layout.addWidget(self.cmb_acc_type)
        filter_layout.addWidget(self.chk_date)
        filter_layout.addWidget(self.date_picker)
        filter_layout.addWidget(btn_today)
        filter_layout.addWidget(self.inp_domain)
        filter_layout.addWidget(btn_reset_filter)
        main_layout.addWidget(filter_frame)

        # 3. Selection & Batch Appeal Toolbar (FlowLayout responsive - tự nhảy hàng khi thu nhỏ)
        sel_frame = QFrame()
        sel_frame.setStyleSheet("QFrame { background-color: #172033; border: 1px solid #334155; border-radius: 8px; padding: 4px; }")
        sel_layout = FlowLayout(sel_frame, margin=4, spacing=8)

        lbl_sel_group = QLabel("<b>📋 Chọn nick:</b>")
        lbl_sel_group.setStyleSheet("color: #38bdf8;")
        sel_layout.addWidget(lbl_sel_group)

        btn_sel_all = QPushButton("☑ Tất Cả Lọc")
        btn_sel_all.clicked.connect(self.select_all_filtered)
        sel_layout.addWidget(btn_sel_all)

        btn_desel_all = QPushButton("☐ Bỏ Chọn")
        btn_desel_all.clicked.connect(self.deselect_all)
        sel_layout.addWidget(btn_desel_all)

        self.btn_sel_unappealed = QPushButton("🎯 Chưa Kháng (0)")
        self.btn_sel_unappealed.setStyleSheet("background-color: #0f766e; color: white; font-weight: bold;")
        self.btn_sel_unappealed.setToolTip("Chỉ chọn các tài khoản mới thực sự CHƯA KHÁNG")
        self.btn_sel_unappealed.clicked.connect(self.select_unappealed_filtered)
        sel_layout.addWidget(self.btn_sel_unappealed)

        self.btn_sel_failed = QPushButton("🔄 Thất Bại (0)")
        self.btn_sel_failed.setStyleSheet("background-color: #b45309; color: white; font-weight: bold;")
        self.btn_sel_failed.setToolTip("Chọn các nick đã từng kháng bị thất bại để thử kháng lại (Bỏ qua nick sai pass)")
        self.btn_sel_failed.clicked.connect(self.select_failed_filtered)
        sel_layout.addWidget(self.btn_sel_failed)

        self.btn_sel_both = QPushButton("⚡ Chưa Kháng & Thất Bại (0)")
        self.btn_sel_both.setStyleSheet("background-color: #4338ca; color: white; font-weight: bold;")
        self.btn_sel_both.setToolTip("Chọn đồng thời cả nick Chưa Kháng và Kháng Thất Bại (TUYỆT ĐỐI LOẠI BỎ SAI PASS)")
        self.btn_sel_both.clicked.connect(self.select_unapp_and_failed_filtered)
        sel_layout.addWidget(self.btn_sel_both)

        sel_layout.addWidget(QLabel("Chọn số lượng:"))
        self.spn_select_n = QSpinBox()
        self.spn_select_n.setRange(1, 500)
        self.spn_select_n.setValue(5)
        self.spn_select_n.setFixedWidth(65)
        sel_layout.addWidget(self.spn_select_n)

        btn_sel_n = QPushButton("🔢 Chọn N Nick")
        btn_sel_n.clicked.connect(lambda: self.select_n_accounts(self.spn_select_n.value()))
        sel_layout.addWidget(btn_sel_n)

        self.lbl_selected_count = QLabel("🎯 Đã chọn: 0 nick")
        self.lbl_selected_count.setStyleSheet("color: #f43f5e; font-weight: bold; margin-left: 6px; font-size: 13px;")
        sel_layout.addWidget(self.lbl_selected_count)

        # Nút Kháng 282 các nick đã chọn
        self.btn_start_khang = QPushButton("🚀 Bắt Đầu Kháng 282 Nick Chọn")
        self.btn_start_khang.setStyleSheet(
            "background-color: #8b5cf6; color: white; border: none; padding: 7px 18px; font-weight: bold; font-size: 13px;"
        )
        self.btn_start_khang.clicked.connect(self.start_khang_selected)
        sel_layout.addWidget(self.btn_start_khang)

        self.btn_stop_khang = QPushButton("⏹️ Dừng Kháng")
        self.btn_stop_khang.setStyleSheet(
            "background-color: #dc2626; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_stop_khang.setEnabled(False)
        self.btn_stop_khang.clicked.connect(self.stop_khang)
        sel_layout.addWidget(self.btn_stop_khang)

        # Nút Đăng nhập nhanh
        self.btn_quick_login = QPushButton("⚡ Đăng Nhập Nhanh LDPlayer")
        self.btn_quick_login.setStyleSheet(
            "background-color: #d97706; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_quick_login.clicked.connect(self.quick_login_selected_row)
        sel_layout.addWidget(self.btn_quick_login)

        main_layout.addWidget(sel_frame)

        # 4. Action Buttons & Progress Bar Row (FlowLayout responsive - tự nhảy hàng khi thu nhỏ)
        action_frame = QFrame()
        action_frame.setStyleSheet("QFrame { background: transparent; }")
        action_layout = FlowLayout(action_frame, margin=0, spacing=8)

        self.btn_full_reg = QPushButton("🔥 Reg Multi-Tab (LDPlayer)")
        self.btn_full_reg.setStyleSheet(
            "background-color: #dc2626; color: white; border: none; padding: 7px 16px; font-weight: bold; font-size: 13px;"
        )
        self.btn_full_reg.clicked.connect(self.start_full_reg_dialog)

        self.btn_proxy_mgr = QPushButton("⚙️ Quản Lý Proxy")
        self.btn_proxy_mgr.setStyleSheet(
            "background-color: #0284c7; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_proxy_mgr.clicked.connect(self.open_proxy_manager_dialog)

        self.btn_hotmail_cfg = QPushButton("📬 Cấu Hình Hotmail")
        self.btn_hotmail_cfg.setStyleSheet(
            "background-color: #7c3aed; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_hotmail_cfg.clicked.connect(self.open_hotmail_config_dialog)

        self.btn_check_filtered = QPushButton("⚡ Check Live Danh Sách Lọc")
        self.btn_check_filtered.setStyleSheet(
            "background-color: #059669; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_check_filtered.clicked.connect(self.start_check_live_filtered)

        self.btn_export_excel = QPushButton("📊 Xuất Excel (.xlsx)")
        self.btn_export_excel.setStyleSheet(
            "background-color: #2563eb; color: white; border: none; padding: 7px 14px; font-weight: bold;"
        )
        self.btn_export_excel.clicked.connect(self.export_filtered_to_excel)

        btn_import = QPushButton("➕ Thêm / Dán Nick")
        btn_import.clicked.connect(self.open_import_dialog)

        btn_copy_filtered = QPushButton("📋 Copy List Đang Lọc")
        btn_copy_filtered.clicked.connect(self.copy_filtered_to_clipboard)

        btn_delete_selected = QPushButton("🗑️ Xóa Nick Đã Chọn")
        btn_delete_selected.setStyleSheet("background-color: #991b1b; color: #fecaca; border: 1px solid #b91c1c;")
        btn_delete_selected.clicked.connect(self.delete_selected_accounts)

        btn_delete_die = QPushButton("🗑️ Xóa Tất Cả DIE")
        btn_delete_die.setStyleSheet("background-color: #7f1d1d; color: #fecaca; border: 1px solid #991b1b;")
        btn_delete_die.clicked.connect(self.delete_die_accounts)

        btn_reload = QPushButton("🔄 Tải Lại File")
        btn_reload.clicked.connect(self.load_accounts_from_file)

        btn_open_selfies = QPushButton("📸 Thư Mục Ảnh Kháng")
        btn_open_selfies.setStyleSheet("background-color: #0d9488; color: white; border: none; padding: 7px 14px; font-weight: bold;")
        btn_open_selfies.setToolTip("Mở thư mục selfie_photos để thêm hoặc thay ảnh selfie dùng khi kháng 282")
        btn_open_selfies.clicked.connect(self.open_selfie_folder)

        self.lbl_status_msg = QLabel("")
        self.lbl_status_msg.setStyleSheet("color: #38bdf8; font-size: 12px; font-style: italic;")

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)

        action_layout.addWidget(self.btn_full_reg)
        action_layout.addWidget(self.btn_proxy_mgr)
        action_layout.addWidget(self.btn_hotmail_cfg)
        action_layout.addWidget(self.btn_check_filtered)
        action_layout.addWidget(self.btn_export_excel)
        action_layout.addWidget(btn_import)
        action_layout.addWidget(btn_copy_filtered)
        action_layout.addWidget(btn_delete_selected)
        action_layout.addWidget(btn_delete_die)
        action_layout.addWidget(btn_reload)
        action_layout.addWidget(btn_open_selfies)
        action_layout.addWidget(self.lbl_status_msg)
        action_layout.addWidget(self.progress_bar)
        main_layout.addWidget(action_frame)

        # 5. Table
        self.table = CopyableTableWidget()
        columns = [
            "Chọn",
            "STT",
            "UID Facebook",
            "Trạng Thái",
            "Kháng 282",
            "Email",
            "Mật Khẩu",
            "Họ & Tên",
            "Ngày Sinh",
            "Mã OTP",
            "Ngày Reg",
            "Lần Check Cuối",
            "Link Profile",
        ]
        self.table.setColumnCount(len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self.on_table_double_click)
        self.table.cellClicked.connect(self.on_table_cell_click)
        self.table.itemChanged.connect(self.on_table_item_changed)

        # Context menu (chuột phải)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.show_context_menu)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(8, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(9, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(10, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(11, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(12, QHeaderView.ResizeToContents)

        main_layout.addWidget(self.table, stretch=1)

        # 6. Pagination Bar
        page_frame = QFrame()
        page_frame.setStyleSheet("QFrame { background-color: #1e293b; border-radius: 8px; padding: 4px 10px; }")
        page_layout = QHBoxLayout(page_frame)
        page_layout.setContentsMargins(10, 4, 10, 4)

        self.lbl_page_info = QLabel("Hiển thị 0 - 0 trên tổng 0 kết quả")
        page_layout.addWidget(self.lbl_page_info)
        page_layout.addStretch()

        page_layout.addWidget(QLabel("Số dòng / trang:"))
        self.cmb_page_size = QComboBox()
        self.cmb_page_size.setView(QListView())
        self.cmb_page_size.addItems(["10", "25", "50", "100", "200", "500"])
        self.cmb_page_size.setCurrentText("25")
        self.cmb_page_size.currentTextChanged.connect(self.on_page_size_changed)
        page_layout.addWidget(self.cmb_page_size)

        self.btn_first = QPushButton("⏮ Đầu")
        self.btn_prev = QPushButton("◀ Trước")
        self.lbl_page_num = QLabel("Trang 1 / 1")
        self.lbl_page_num.setStyleSheet("font-weight: bold; color: #38bdf8; padding: 0 10px;")
        self.btn_next = QPushButton("Sau ▶")
        self.btn_last = QPushButton("Cuối ⏭")

        self.btn_first.clicked.connect(lambda: self.go_to_page(1))
        self.btn_prev.clicked.connect(lambda: self.go_to_page(self.current_page - 1))
        self.btn_next.clicked.connect(lambda: self.go_to_page(self.current_page + 1))
        self.btn_last.clicked.connect(lambda: self.go_to_page(self.total_pages()))

        for b in (self.btn_first, self.btn_prev, self.lbl_page_num, self.btn_next, self.btn_last):
            page_layout.addWidget(b)

        main_layout.addWidget(page_frame)

    # ==================== DATA & PERSISTENCE ====================
    def open_selfie_folder(self):
        selfie_dir = PROJECT_ROOT / "selfie_photos"
        selfie_dir.mkdir(parents=True, exist_ok=True)
        import os
        os.startfile(str(selfie_dir))

    def _check_file_auto_reload(self):
        # Không tự reload nếu worker đang check live hoặc đang kháng
        if self.worker is not None and self.worker.isRunning():
            return
        if self.khang_worker is not None and self.khang_worker.isRunning():
            return
        if not ACC_FILE.exists():
            return
        try:
            mtime = ACC_FILE.stat().st_mtime
            if self._last_file_mtime > 0 and mtime > self._last_file_mtime:
                print(f"🔄 Phát hiện file {ACC_FILE.name} có tài khoản mới -> Tự động nạp vào bảng...")
                self.load_accounts_from_file()
            self._last_file_mtime = mtime
        except Exception:
            pass

    def load_accounts_from_file(self):
        self.all_accounts.clear()
        self.selected_account_indices.clear()
        if ACC_FILE.exists():
            raw_lines = ACC_FILE.read_text(encoding="utf-8").splitlines()
            for line in raw_lines:
                if line.strip():
                    self.all_accounts.append(parse_account_line(line))
        self.apply_filters()
        self.update_selection_label()

    def save_accounts_to_file(self):
        lines = [serialize_account(acc) for acc in self.all_accounts]
        ACC_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    # ==================== SELECTION LOGIC ====================
    def on_table_item_changed(self, item: QTableWidgetItem):
        if self._is_populating:
            return
        if item.column() == 0:
            acc_idx = item.data(Qt.UserRole)
            if acc_idx is not None and 0 <= acc_idx < len(self.all_accounts):
                if item.checkState() == Qt.Checked:
                    self.selected_account_indices.add(acc_idx)
                else:
                    self.selected_account_indices.discard(acc_idx)
                self.update_selection_label()

    def update_selection_label(self):
        count = len(self.selected_account_indices)
        total = len(self.all_accounts)
        self.lbl_selected_count.setText(f"🎯 Đã chọn: {count} / {total} nick")
        self.lbl_stat_selected.setText(str(count))
        self.btn_start_khang.setText(f"🚀 Kháng 282 ({count} Nick Đã Chọn)")

    def select_all_filtered(self):
        for idx in self.filtered_indices:
            self.selected_account_indices.add(idx)
        self.update_selection_label()
        self.refresh_table()

    def deselect_all(self):
        self.selected_account_indices.clear()
        self.update_selection_label()
        self.refresh_table()

    def select_unappealed_filtered(self):
        """Chỉ chọn các tài khoản thực sự CHƯA KHÁNG (loại bỏ hoàn toàn ĐÃ KHÁNG, THẤT BẠI, SAI PASS và LIVE)."""
        self.selected_account_indices.clear()
        for idx in self.filtered_indices:
            acc = self.all_accounts[idx]
            ap_st = acc.get("appeal_status", "").strip().upper()
            st = acc.get("status", "UNKNOWN").upper()
            # Điều kiện nghiêm ngặt: chỉ nhận nick chưa kháng thật sự
            is_chua_khang = ("CHƯA KHÁNG" in ap_st or not ap_st) and ("ĐÃ KHÁNG" not in ap_st) and ("THẤT BẠI" not in ap_st) and ("SAI PASS" not in ap_st)
            if st != "LIVE" and is_chua_khang:
                self.selected_account_indices.add(idx)
        self.update_selection_label()
        self.refresh_table()

    def select_failed_filtered(self):
        """Chỉ chọn các tài khoản KHÁNG THẤT BẠI (để người dùng chủ động thử kháng lại nếu muốn)."""
        self.selected_account_indices.clear()
        for idx in self.filtered_indices:
            acc = self.all_accounts[idx]
            ap_st = acc.get("appeal_status", "").strip().upper()
            st = acc.get("status", "UNKNOWN").upper()
            if st != "LIVE" and "THẤT BẠI" in ap_st and "SAI PASS" not in ap_st:
                self.selected_account_indices.add(idx)
        self.update_selection_label()
        self.refresh_table()

    def select_unapp_and_failed_filtered(self):
        """Chọn đồng thời cả tài khoản CHƯA KHÁNG và KHÁNG THẤT BẠI, TUYỆT ĐỐI LOẠI BỎ SAI PASS và LIVE."""
        self.selected_account_indices.clear()
        for idx in self.filtered_indices:
            acc = self.all_accounts[idx]
            ap_st = acc.get("appeal_status", "").strip().upper()
            st = acc.get("status", "UNKNOWN").upper()
            if st == "LIVE" or "SAI PASS" in ap_st or "ĐÃ KHÁNG" in ap_st:
                continue
            if "CHƯA KHÁNG" in ap_st or not ap_st or "THẤT BẠI" in ap_st:
                self.selected_account_indices.add(idx)
        self.update_selection_label()
        self.refresh_table()

    def select_n_accounts(self, n: int):
        self.selected_account_indices.clear()
        count = 0
        # 1. Ưu tiên các nick CHƯA KHÁNG thực sự
        for idx in self.filtered_indices:
            acc = self.all_accounts[idx]
            ap_st = acc.get("appeal_status", "").strip().upper()
            st = acc.get("status", "UNKNOWN").upper()
            is_chua_khang = ("CHƯA KHÁNG" in ap_st or not ap_st) and ("ĐÃ KHÁNG" not in ap_st) and ("THẤT BẠI" not in ap_st) and ("SAI PASS" not in ap_st)
            if st != "LIVE" and is_chua_khang:
                self.selected_account_indices.add(idx)
                count += 1
                if count >= n:
                    break
        # 2. Nếu chưa đủ số lượng, lấy tiếp các nick KHÁNG THẤT BẠI (để thử lại), tuyệt đối KHÔNG lấy nick SAI PASS
        if count < n:
            for idx in self.filtered_indices:
                if idx not in self.selected_account_indices:
                    acc = self.all_accounts[idx]
                    ap_st = acc.get("appeal_status", "").strip().upper()
                    st = acc.get("status", "UNKNOWN").upper()
                    if st != "LIVE" and "THẤT BẠI" in ap_st and "SAI PASS" not in ap_st:
                        self.selected_account_indices.add(idx)
                        count += 1
                        if count >= n:
                            break
        self.update_selection_label()
        self.refresh_table()

    # ==================== FILTER & PAGINATION ====================
    def set_filter_today(self):
        self.date_picker.setDate(QDate.currentDate())
        self.chk_date.setChecked(True)
        self.on_filter_changed()

    def on_date_changed(self, qdate):
        if not self.chk_date.isChecked():
            self.chk_date.setChecked(True)
        else:
            self.on_filter_changed()

    def reset_filters(self):
        self.inp_search.clear()
        self.cmb_live_status.setCurrentIndex(0)
        self.cmb_appeal_status.setCurrentIndex(0)
        self.cmb_acc_type.setCurrentIndex(0)
        self.chk_date.setChecked(False)
        self.date_picker.setDate(QDate.currentDate())
        self.inp_domain.clear()
        self.apply_filters()

    def on_filter_changed(self):
        self.current_page = 1
        self.apply_filters()

    def on_page_size_changed(self, text: str):
        try:
            self.page_size = int(text)
        except ValueError:
            self.page_size = 25
        self.current_page = 1
        self.refresh_table()

    def total_pages(self) -> int:
        if not self.filtered_indices:
            return 1
        return max(1, (len(self.filtered_indices) + self.page_size - 1) // self.page_size)

    def go_to_page(self, page: int):
        tp = self.total_pages()
        self.current_page = max(1, min(page, tp))
        self.refresh_table()

    def apply_filters(self):
        kw = self.inp_search.text().strip().lower()
        live_idx = self.cmb_live_status.currentIndex()
        appeal_idx = self.cmb_appeal_status.currentIndex()
        dom_kw = self.inp_domain.text().strip().lower()

        self.filtered_indices.clear()
        for idx, acc in enumerate(self.all_accounts):
            st = acc.get("status", "UNKNOWN").upper()
            ap_st = acc.get("appeal_status", "CHƯA KHÁNG").upper()

            # Lọc trạng thái Live/Die
            if live_idx == 1 and st != "LIVE":
                continue
            if live_idx == 2 and st != "DIE":
                continue
            if live_idx == 3 and st not in ("UNKNOWN", ""):
                continue

            # Lọc trạng thái Kháng 282
            if appeal_idx == 1 and "CHƯA KHÁNG" not in ap_st:
                continue
            if appeal_idx == 2 and "ĐÃ KHÁNG" not in ap_st:
                continue
            if appeal_idx == 3 and "SAI PASS" not in ap_st:
                continue
            if appeal_idx == 4 and "THẤT BẠI" not in ap_st:
                continue
            if appeal_idx == 5 and ("LIVE" not in ap_st and "ĐÃ VỀ" not in ap_st and st != "LIVE"):
                continue

            # Lọc theo Loại Tài Khoản (Facebook, Instagram, Cả hai)
            acc_type_idx = self.cmb_acc_type.currentIndex()
            if acc_type_idx > 0:
                a_type = get_account_type(acc)
                if acc_type_idx == 1 and a_type not in ("FB", "FB & IG"):
                    continue
                if acc_type_idx == 2 and a_type not in ("IG", "FB & IG"):
                    continue
                if acc_type_idx == 3 and a_type != "FB & IG":
                    continue

            # Lọc ngày reg / ngày sinh bằng Date Picker
            if self.chk_date.isChecked():
                sel_date = self.date_picker.date()
                dt_iso = sel_date.toString("yyyy-MM-dd")
                dt_dmy = sel_date.toString("d/M/yyyy")
                dt_dmy_pad = sel_date.toString("dd/MM/yyyy")

                acc_reg = acc.get("reg_date", "").strip()
                acc_dob = acc.get("dob", "").strip()

                match_date = (
                    dt_iso in acc_reg or
                    dt_dmy in acc_reg or
                    dt_dmy_pad in acc_reg or
                    dt_dmy in acc_dob or
                    dt_dmy_pad in acc_dob
                )
                if not match_date:
                    continue

            # Lọc đuôi mail
            if dom_kw and dom_kw not in acc.get("email", "").lower():
                continue

            # Tìm kiếm từ khóa tổng hợp
            if kw:
                haystack = " ".join([
                    acc.get("uid", ""),
                    acc.get("email", ""),
                    acc.get("password", ""),
                    acc.get("fullname", ""),
                    acc.get("dob", ""),
                    acc.get("otp", ""),
                    acc.get("status", ""),
                    acc.get("reg_date", ""),
                    acc.get("appeal_status", ""),
                ]).lower()
                if kw not in haystack:
                    continue

            self.filtered_indices.append(idx)

        self.update_stats()
        self.refresh_table()

    def update_stats(self):
        total = len(self.all_accounts)
        filtered = len(self.filtered_indices)
        live_c = sum(1 for i in self.filtered_indices if self.all_accounts[i].get("status") == "LIVE")
        die_c = sum(1 for i in self.filtered_indices if self.all_accounts[i].get("status") == "DIE")
        appealed_c = sum(1 for i in self.filtered_indices if "ĐÃ KHÁNG" in self.all_accounts[i].get("appeal_status", "").upper() or "ĐÃ VỀ" in self.all_accounts[i].get("appeal_status", "").upper())
        unappealed_c = sum(1 for i in self.filtered_indices if "CHƯA KHÁNG" in self.all_accounts[i].get("appeal_status", "CHƯA KHÁNG").upper() and self.all_accounts[i].get("status") != "LIVE")

        self.lbl_stat_total.setText(str(total))
        self.lbl_stat_filter.setText(str(filtered))
        self.lbl_stat_live.setText(str(live_c))
        self.lbl_stat_die.setText(str(die_c))
        failed_c = sum(1 for i in self.filtered_indices if "THẤT BẠI" in self.all_accounts[i].get("appeal_status", "").upper() and "SAI PASS" not in self.all_accounts[i].get("appeal_status", "").upper() and self.all_accounts[i].get("status") != "LIVE")

        self.lbl_stat_appealed.setText(str(appealed_c))
        self.lbl_stat_unappealed.setText(str(unappealed_c))
        self.lbl_stat_selected.setText(str(len(self.selected_account_indices)))

        if hasattr(self, "btn_sel_unappealed"):
            self.btn_sel_unappealed.setText(f"🎯 Chưa Kháng ({unappealed_c})")
        if hasattr(self, "btn_sel_failed"):
            self.btn_sel_failed.setText(f"🔄 Thất Bại ({failed_c})")
        if hasattr(self, "btn_sel_both"):
            self.btn_sel_both.setText(f"⚡ Chưa Kháng & Thất Bại ({unappealed_c + failed_c})")

    def refresh_table(self):
        self._is_populating = True
        try:
            tp = self.total_pages()
            if self.current_page > tp:
                self.current_page = tp

            start_pos = (self.current_page - 1) * self.page_size
            end_pos = min(start_pos + self.page_size, len(self.filtered_indices))
            page_slice = self.filtered_indices[start_pos:end_pos]

            self.table.setRowCount(len(page_slice))
            bold_font = QFont()
            bold_font.setBold(True)

            for row_idx, acc_idx in enumerate(page_slice):
                acc = self.all_accounts[acc_idx]
                stt_num = start_pos + row_idx + 1
                uid = acc.get("uid", "NO_UID")
                status = acc.get("status", "UNKNOWN").upper()
                primary_link, fb_link, ig_link = get_account_links(acc)

                if status == "LIVE":
                    badge = "🟢 LIVE"
                    fg_color = QColor("#10b981")
                elif status == "DIE":
                    badge = "🔴 DIE"
                    fg_color = QColor("#ef4444")
                else:
                    badge = "🟡 UNKNOWN"
                    fg_color = QColor("#f59e0b")

                appeal_st = acc.get("appeal_status", "CHƯA KHÁNG").upper()
                if "ĐÃ VỀ" in appeal_st or (status == "LIVE" and "ĐÃ KHÁNG" in appeal_st):
                    appeal_badge = "🟢 ĐÃ VỀ (LIVE)"
                    appeal_color = QColor("#10b981")
                elif "ĐÃ KHÁNG" in appeal_st:
                    appeal_badge = "🔵 ĐÃ KHÁNG"
                    appeal_color = QColor("#38bdf8")
                elif "SAI PASS" in appeal_st:
                    appeal_badge = "🔑 SAI PASS"
                    appeal_color = QColor("#f59e0b")
                elif "THẤT BẠI" in appeal_st:
                    appeal_badge = "🔴 THẤT BẠI"
                    appeal_color = QColor("#ef4444")
                elif "ĐANG KHÁNG" in appeal_st:
                    appeal_badge = "⏳ ĐANG KHÁNG..."
                    appeal_color = QColor("#c084fc")
                elif status == "LIVE":
                    appeal_badge = "🟢 LIVE (N/A)"
                    appeal_color = QColor("#10b981")
                else:
                    appeal_badge = "⚪ CHƯA KHÁNG"
                    appeal_color = QColor("#94a3b8")

                # Cột 0: Checkbox
                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                chk_item.setCheckState(Qt.Checked if acc_idx in self.selected_account_indices else Qt.Unchecked)
                chk_item.setData(Qt.UserRole, acc_idx)
                chk_item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row_idx, 0, chk_item)

                # Cột 1 đến 12
                row_values = [
                    str(stt_num),
                    uid,
                    badge,
                    appeal_badge,
                    acc.get("email", ""),
                    acc.get("password", ""),
                    acc.get("fullname", ""),
                    acc.get("dob", ""),
                    acc.get("otp", ""),
                    acc.get("reg_date", ""),
                    acc.get("last_check", ""),
                    primary_link,
                ]

                for col_idx, val in enumerate(row_values, start=1):
                    item = QTableWidgetItem(val)
                    item.setData(Qt.UserRole, acc_idx)
                    if col_idx in (1, 3, 4, 8, 9, 10, 11):
                        item.setTextAlignment(Qt.AlignCenter)
                    if col_idx == 3:
                        item.setForeground(fg_color)
                        item.setFont(bold_font)
                    elif col_idx == 4:
                        item.setForeground(appeal_color)
                        item.setFont(bold_font)
                    elif col_idx == 2:
                        item.setForeground(QColor("#38bdf8"))
                        item.setFont(bold_font)
                    elif col_idx == 12:
                        item.setToolTip(primary_link)
                        if primary_link:
                            item.setForeground(QColor("#38bdf8"))
                    self.table.setItem(row_idx, col_idx, item)

            total_f = len(self.filtered_indices)
            if total_f == 0:
                self.lbl_page_info.setText("Không có tài khoản nào khớp điều kiện tìm kiếm")
            else:
                self.lbl_page_info.setText(f"Hiển thị {start_pos + 1} – {end_pos} trên tổng {total_f} tài khoản")

            self.lbl_page_num.setText(f"Trang {self.current_page} / {tp}")
            self.btn_first.setEnabled(self.current_page > 1)
            self.btn_prev.setEnabled(self.current_page > 1)
            self.btn_next.setEnabled(self.current_page < tp)
            self.btn_last.setEnabled(self.current_page < tp)
        finally:
            self._is_populating = False

    populate_table = refresh_table

    # ==================== CONTEXT MENU & SHORTCUTS ====================
    def show_context_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        item = self.table.item(row, 0)
        if not item:
            return
        acc_idx = item.data(Qt.UserRole)
        if acc_idx is None or not (0 <= acc_idx < len(self.all_accounts)):
            return
        acc = self.all_accounts[acc_idx]

        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #475569;
                border-radius: 6px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 20px 6px 12px;
                border-radius: 4px;
                font-size: 13px;
            }
            QMenu::item:selected {
                background-color: #2563eb;
                color: #ffffff;
            }
            QMenu::separator {
                height: 1px;
                background: #334155;
                margin: 4px 8px;
            }
        """)

        col = self.table.columnAt(pos.x())
        cur_cell_item = self.table.item(row, col)
        cur_cell_text = cur_cell_item.text().strip() if cur_cell_item else ""

        act_login = menu.addAction("⚡ Đăng nhập nhanh vào LDPlayer (FB Lite + Proxy)")
        act_khang = menu.addAction("🚀 Kháng 282 tài khoản này ngay")
        act_check = menu.addAction("🔍 Check Live nick này ngay")
        menu.addSeparator()

        # Tùy chọn Copy trực quan
        act_copy_cell = None
        if cur_cell_text:
            disp_txt = (cur_cell_text[:28] + "...") if len(cur_cell_text) > 30 else cur_cell_text
            act_copy_cell = menu.addAction(f"📋 Sao chép ô này: \"{disp_txt}\"")

        act_edit_pwd = menu.addAction("✏️ Sửa / Đổi Mật Khẩu nick này...")
        menu.addSeparator()
        act_copy_uid = menu.addAction("📋 Sao chép UID Facebook")
        act_copy_mail = menu.addAction("📋 Sao chép Email")
        act_copy_pwd = menu.addAction("📋 Sao chép Mật khẩu")
        act_copy_uid_pwd = menu.addAction("📋 Sao chép định dạng UID|Pass")
        act_copy_uid_pwd_mail = menu.addAction("📋 Sao chép định dạng UID|Pass|Email")
        act_copy_all = menu.addAction("📋 Sao chép toàn bộ dòng (10 trường)")
        menu.addSeparator()
        primary_link, fb_link, ig_link = get_account_links(acc)
        act_open_fb = None
        act_open_ig = None
        if fb_link:
            act_open_fb = menu.addAction("🌐 Mở trang cá nhân Facebook (Trình duyệt)")
        if ig_link:
            act_open_ig = menu.addAction("📷 Mở trang cá nhân Instagram (Trình duyệt)")
        menu.addSeparator()
        act_delete = menu.addAction("🗑️ Xóa tài khoản này khỏi danh sách")

        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        if action == act_login:
            self.quick_login_account(acc_idx)
        elif action == act_khang:
            self.start_appeal_single(acc_idx)
        elif action == act_check:
            self.check_single_account(acc_idx)
        elif action == act_edit_pwd:
            cur_pwd = acc.get("password", "")
            target_name = acc.get("email") or acc.get("uid", "")
            new_pwd, ok = QInputDialog.getText(
                self,
                "Sửa Mật Khẩu Tài Khoản",
                f"Nhập mật khẩu mới cho tài khoản:\n{target_name}",
                text=cur_pwd
            )
            if ok and new_pwd.strip():
                acc["password"] = new_pwd.strip()
                self.save_accounts_to_file()
                self.refresh_table()
                self.lbl_status_msg.setText(f"✏️ Đã đổi và lưu mật khẩu mới cho {target_name}!")
                self.lbl_status_msg.setStyleSheet("color: #10b981; font-weight: bold;")
        elif act_open_fb and action == act_open_fb:
            if fb_link:
                QDesktopServices.openUrl(QUrl(fb_link))
        elif act_open_ig and action == act_open_ig:
            if ig_link:
                QDesktopServices.openUrl(QUrl(ig_link))
        elif act_copy_cell and action == act_copy_cell:
            QApplication.clipboard().setText(cur_cell_text)
            self.lbl_status_msg.setText(f"📋 Đã sao chép: {cur_cell_text}")
        elif action == act_copy_uid:
            val = acc.get("uid", "")
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã copy UID: {val}")
        elif action == act_copy_mail:
            val = acc.get("email", "")
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã copy Email: {val}")
        elif action == act_copy_pwd:
            val = acc.get("password", "")
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã copy Mật khẩu: {val}")
        elif action == act_copy_uid_pwd:
            val = f"{acc.get('uid', '')}|{acc.get('password', '')}"
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã copy UID|Pass: {val}")
        elif action == act_copy_uid_pwd_mail:
            val = f"{acc.get('uid', '')}|{acc.get('password', '')}|{acc.get('email', '')}"
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã copy UID|Pass|Email: {val}")
        elif action == act_copy_all:
            val = serialize_account(acc)
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText("📋 Đã copy toàn bộ thông tin dòng!")
        elif action == act_delete:
            self.delete_single_account(acc_idx)

    def on_table_cell_click(self, row, col):
        if col > 0:
            item = self.table.item(row, col)
            if item and item.text().strip():
                val = item.text().strip()
                col_name = self.table.horizontalHeaderItem(col).text() if self.table.horizontalHeaderItem(col) else f"Cột {col}"
                self.lbl_status_msg.setText(f"🔍 Đã chọn [{col_name}]: {val} (Nhấn Ctrl+C để sao chép)")
                self.lbl_status_msg.setStyleSheet("color: #38bdf8; font-weight: normal;")

    def on_table_double_click(self, index):
        row = index.row()
        col = index.column()
        # Nếu double click cột Link Profile (cột 12) -> mở link tương ứng (Facebook / Instagram)
        if col == 12:
            link_item = self.table.item(row, 12)
            if link_item and link_item.text().strip():
                txt = link_item.text().strip()
                raw_urls = [u.strip() for u in txt.split("|")]
                for u in raw_urls:
                    clean_u = u.replace("FB:", "").replace("IG:", "").strip()
                    if clean_u.startswith("http"):
                        QDesktopServices.openUrl(QUrl(clean_u))
            return

        # Bất kỳ ô nào khác (UID, Pass, Email, OTP...) -> Sao chép trực tiếp vào clipboard
        item = self.table.item(row, col)
        if item and item.text().strip():
            val = item.text().strip()
            QApplication.clipboard().setText(val)
            self.lbl_status_msg.setText(f"📋 Đã sao chép: {val}")
            self.lbl_status_msg.setStyleSheet("color: #10b981; font-weight: bold;")

    # ==================== ACTIONS: CHECK LIVE ====================
    def start_check_live_filtered(self):
        if not self.filtered_indices:
            QMessageBox.information(self, "Thông báo", "Không có tài khoản nào trong danh sách lọc để kiểm tra.")
            return

        targets = [(idx, self.all_accounts[idx].get("uid", "")) for idx in self.filtered_indices]
        self.btn_check_filtered.setEnabled(False)
        self.btn_start_khang.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(targets))
        self.progress_bar.setValue(0)
        self.lbl_status_msg.setText("⏳ Đang kiểm tra LIVE/DIE đa luồng...")

        self.worker = CheckLiveWorker(targets)
        self.worker.progress.connect(self.on_check_progress)
        self.worker.finished_all.connect(self.on_check_finished)
        self.worker.start()

    def on_check_progress(self, done: int, total: int, acc_idx: int, status: str, check_time: str):
        self.progress_bar.setValue(done)
        self.lbl_status_msg.setText(f"Check Live: {done}/{total}...")
        if 0 <= acc_idx < len(self.all_accounts):
            acc = self.all_accounts[acc_idx]
            acc["status"] = status
            acc["last_check"] = check_time
            # Nếu nick từng ĐÃ KHÁNG mà giờ check ra LIVE -> Facebook đã duyệt mở nick thành công!
            if status == "LIVE":
                if "ĐÃ KHÁNG" in acc.get("appeal_status", "").upper():
                    acc["appeal_status"] = "🟢 ĐÃ VỀ (LIVE)"
                elif not acc.get("appeal_status") or acc.get("appeal_status") == "CHƯA KHÁNG":
                    acc["appeal_status"] = "N/A - LIVE"
            elif status == "DIE":
                if not acc.get("appeal_status") or "LIVE" in acc.get("appeal_status", "").upper():
                    acc["appeal_status"] = "CHƯA KHÁNG"

        if done % 5 == 0 or done == total:
            self.update_stats()
            self.refresh_table()

    def on_check_finished(self, live_cnt: int, die_cnt: int):
        self.save_accounts_to_file()
        self.apply_filters()
        self.btn_check_filtered.setEnabled(True)
        self.btn_start_khang.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status_msg.setText(f"Hoàn tất Check Live! 🟢 LIVE: {live_cnt} | 🔴 DIE: {die_cnt}")
        QMessageBox.information(
            self,
            "Hoàn tất Check Live",
            f"Đã kiểm tra xong {len(self.filtered_indices)} tài khoản!\n\n"
            f"🟢 LIVE: {live_cnt}\n"
            f"🔴 DIE: {die_cnt}\n\n"
            f"Đã tự động cập nhật vào {ACC_FILE.name}.",
        )

    def check_single_account(self, acc_idx: int):
        acc = self.all_accounts[acc_idx]
        uid = acc.get("uid", "")
        if not uid or not uid.isdigit():
            QMessageBox.warning(self, "Không thể check", "Tài khoản này chưa có UID hợp lệ để kiểm tra.")
            return

        self.lbl_status_msg.setText(f"Đang check nick {uid}...")
        status = check_uid_live_api(uid)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        acc["status"] = status
        acc["last_check"] = now_str
        if status == "LIVE" and "ĐÃ KHÁNG" in acc.get("appeal_status", "").upper():
            acc["appeal_status"] = "🟢 ĐÃ VỀ (LIVE)"
        elif status == "DIE" and (not acc.get("appeal_status") or "LIVE" in acc.get("appeal_status", "").upper()):
            acc["appeal_status"] = "CHƯA KHÁNG"
        self.save_accounts_to_file()
        self.update_stats()
        self.refresh_table()
        self.lbl_status_msg.setText(f"Nick {uid}: {status}")

    # ==================== ACTIONS: KHÁNG 282 ====================
    def start_khang_selected(self):
        targets = sorted(list(self.selected_account_indices))
        if not targets:
            ans = QMessageBox.question(
                self,
                "Chưa chọn tài khoản",
                "Bạn chưa tick chọn nick nào. Bạn có muốn tự động chọn 5 nick CHƯA KHÁNG đầu tiên để bắt đầu kháng không?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ans == QMessageBox.Yes:
                self.select_n_accounts(5)
                targets = sorted(list(self.selected_account_indices))
            if not targets:
                return

        # Kiểm tra và cảnh báo nếu có nick SAI PASS trong danh sách chọn
        sai_pass_targets = [
            idx for idx in targets 
            if "SAI PASS" in self.all_accounts[idx].get("appeal_status", "").upper()
        ]
        if sai_pass_targets:
            ans = QMessageBox.question(
                self,
                "Phát hiện nick SAI PASS",
                f"⚠️ Có {len(sai_pass_targets)} nick bị đánh dấu SAI MẬT KHẨU (SAI PASS) trong danh sách chọn.\n\n"
                f"Các nick này không thể đăng nhập vào FB Lite để thực hiện kháng 282.\n"
                f"Bạn có muốn TỰ ĐỘNG BỎ CHỌN {len(sai_pass_targets)} nick sai pass này để tiếp tục kháng các nick hợp lệ không?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ans == QMessageBox.Yes:
                for idx in sai_pass_targets:
                    self.selected_account_indices.discard(idx)
                targets = sorted(list(self.selected_account_indices))
                self.update_selection_label()
                self.refresh_table()
                if not targets:
                    QMessageBox.information(self, "Thông báo", "Không còn tài khoản hợp lệ nào để kháng.")
                    return

        # Kiểm tra kết nối LDPlayer
        try:
            active_dev = detect_online_ld_device()
            if not active_dev:
                QMessageBox.critical(
                    self,
                    "Không tìm thấy LDPlayer",
                    "Không phát hiện LDPlayer nào đang hoạt động!\n\nVui lòng khởi động LDPlayer trước khi chạy kháng 282.",
                )
                return
        except Exception as e:
            QMessageBox.critical(self, "Lỗi kiểm tra ADB", f"Không thể kiểm tra kết nối LDPlayer: {e}")
            return

        ans = QMessageBox.question(
            self,
            "Xác nhận Kháng 282",
            f"Bạn có chắc muốn bắt đầu kháng 282 tự động cho {len(targets)} tài khoản đã chọn trên LDPlayer ({active_dev})?\n\n"
            f"Hệ thống sẽ tự động đăng nhập, giải Captcha bằng OMOCaptcha AI và nộp ảnh selfie.",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        self.btn_start_khang.setEnabled(False)
        self.btn_stop_khang.setEnabled(True)
        self.btn_check_filtered.setEnabled(False)
        self.btn_quick_login.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(targets))
        self.progress_bar.setValue(0)
        self.lbl_status_msg.setText("🚀 Đang khởi động luồng kháng 282...")

        self.khang_worker = Khang282Worker(targets, self.all_accounts, device_id=active_dev)
        self.khang_worker.progress.connect(self.on_khang_progress)
        self.khang_worker.log_msg.connect(lambda msg: self.lbl_status_msg.setText(msg))
        self.khang_worker.finished_all.connect(self.on_khang_finished)
        self.khang_worker.start()

    def start_appeal_single(self, acc_idx: int):
        self.selected_account_indices.clear()
        self.selected_account_indices.add(acc_idx)
        self.update_selection_label()
        self.refresh_table()
        self.start_khang_selected()

    def stop_khang(self):
        if self.khang_worker and self.khang_worker.isRunning():
            self.khang_worker.stop()
            self.lbl_status_msg.setText("⏳ Đang chờ hoàn tất nick hiện tại để dừng an toàn...")
            self.btn_stop_khang.setEnabled(False)

    def on_khang_progress(self, done: int, total: int, acc_idx: int, status_text: str, msg: str):
        self.progress_bar.setValue(done)
        self.lbl_status_msg.setText(msg)
        if 0 <= acc_idx < len(self.all_accounts):
            self.all_accounts[acc_idx]["appeal_status"] = status_text
            if status_text in ("ĐÃ KHÁNG", "SAI PASS", "KHÁNG THẤT BẠI"):
                self.save_accounts_to_file()
        self.update_stats()
        self.refresh_table()

    def on_khang_finished(self, succ: int, fail: int, sai_pass: int):
        self.save_accounts_to_file()
        self.apply_filters()
        self.btn_start_khang.setEnabled(True)
        self.btn_stop_khang.setEnabled(False)
        self.btn_check_filtered.setEnabled(True)
        self.btn_quick_login.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.lbl_status_msg.setText(f"Đã xong kháng! Thành công: {succ} | Sai pass: {sai_pass} | Thất bại: {fail}")

        QMessageBox.information(
            self,
            "Hoàn tất Kháng 282",
            f"Quá trình kháng 282 hoàn tất!\n\n"
            f"🔵 Thành công (Đã gửi kháng): {succ}\n"
            f"🔑 Sai mật khẩu: {sai_pass}\n"
            f"🔴 Thất bại: {fail}\n\n"
            f"Dữ liệu đã được lưu tự động vào {ACC_FILE.name}.",
        )

    # ==================== ACTIONS: FULL REG & KHÁNG PIPELINE ====================
    def start_full_reg_dialog(self):
        dlg = MultiTabRegDialog(self)
        dlg.exec()
        self.load_accounts_from_file()

    def open_proxy_manager_dialog(self):
        dlg = ProxyManagerDialog(self)
        dlg.exec()

    def open_hotmail_config_dialog(self):
        dlg = HotmailConfigDialog(self)
        dlg.exec()

    def on_reg_progress(self, done: int, total: int, msg: str):
        self.progress_bar.setValue(done)
        self.lbl_status_msg.setText(msg)
        self.load_accounts_from_file()

    def on_reg_finished(self, created: int):
        self.btn_full_reg.setEnabled(True)
        self.btn_start_khang.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.load_accounts_from_file()
        self.lbl_status_msg.setText(f"✅ Hoàn tất Full Reg & Kháng! Tổng nick xử lý: {created}")
        QMessageBox.information(
            self,
            "Full Reg & Kháng Hoàn Tất",
            f"Quá trình Reg Nick & Kháng 282 tự động đã hoàn tất!\n\n"
            f"🎉 Số nick đã xử lý thành công: {created}\n\n"
            f"Danh sách tài khoản, mật khẩu, email và trạng thái kháng đã được cập nhật vào bảng và lưu vào registered_accounts.txt.",
        )

    # ==================== ACTIONS: QUICK LOGIN ====================
    def quick_login_selected_row(self):
        # Lấy nick đang chọn trong bảng hoặc nick đầu tiên trong danh sách tick chọn
        selected_rows = self.table.selectionModel().selectedRows()
        if selected_rows:
            row = selected_rows[0].row()
            item = self.table.item(row, 0)
            if item:
                acc_idx = item.data(Qt.UserRole)
                self.quick_login_account(acc_idx)
                return

        if self.selected_account_indices:
            first_idx = next(iter(self.selected_account_indices))
            self.quick_login_account(first_idx)
            return

        QMessageBox.information(self, "Thông báo", "Vui lòng bấm chọn 1 dòng trong bảng để Đăng Nhập Nhanh.")

    def quick_login_account(self, acc_idx: int):
        if not (0 <= acc_idx < len(self.all_accounts)):
            return
        acc = self.all_accounts[acc_idx]
        email = acc.get("email") or acc.get("uid", "")

        active_dev = detect_online_ld_device() or "127.0.0.1:5555"
        self.lbl_status_msg.setText(f"⚡ Đang đăng nhập nhanh {email} vào LDPlayer ({active_dev})...")
        self.btn_quick_login.setEnabled(False)

        self.login_worker = QuickLoginWorker(acc, device_id=active_dev, use_proxy=True)
        self.login_worker.finished.connect(lambda ok, msg: self.on_quick_login_finished(ok, msg, email))
        self.login_worker.password_corrected.connect(lambda uid, new_pwd: self.on_password_corrected(acc_idx, uid, new_pwd))
        self.login_worker.start()

    def on_password_corrected(self, acc_idx: int, uid: str, new_pwd: str):
        if 0 <= acc_idx < len(self.all_accounts):
            self.all_accounts[acc_idx]["password"] = new_pwd
            self.save_accounts_to_file()
            self.refresh_table()
            self.lbl_status_msg.setText(f"🔧 Đã sửa và lưu mật khẩu chuẩn cho UID {uid}!")

    def on_quick_login_finished(self, ok: bool, msg: str, email: str):
        self.btn_quick_login.setEnabled(True)
        self.lbl_status_msg.setText(msg)
        if ok:
            QMessageBox.information(
                self,
                "Đăng Nhập Nhanh Hoàn Tất",
                f"Đã đăng nhập tài khoản:\n{email}\nvào Facebook Lite trên LDPlayer thành công!\n\n"
                f"Màn hình LDPlayer hiện đã mở sẵn để bạn kiểm tra trực tiếp tình trạng tài khoản.",
            )
        else:
            QMessageBox.warning(self, "Lỗi Đăng Nhập Nhanh", msg)

    # ==================== ACTIONS: DELETE ACCOUNTS ====================
    def delete_single_account(self, acc_idx: int):
        if not (0 <= acc_idx < len(self.all_accounts)):
            return
        acc = self.all_accounts[acc_idx]
        email = acc.get("email") or acc.get("uid", "")
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa tài khoản",
            f"Bạn có chắc muốn xóa vĩnh viễn tài khoản:\n{email}\nkhỏi danh sách?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self.all_accounts.pop(acc_idx)
            self.selected_account_indices.discard(acc_idx)
            # Reindex selections
            new_sel = set()
            for s in self.selected_account_indices:
                if s > acc_idx:
                    new_sel.add(s - 1)
                elif s < acc_idx:
                    new_sel.add(s)
            self.selected_account_indices = new_sel

            self.save_accounts_to_file()
            self.apply_filters()
            self.update_selection_label()
            QMessageBox.information(self, "Đã xóa", f"Đã xóa tài khoản {email} thành công!")

    def delete_selected_accounts(self):
        if not self.selected_account_indices:
            QMessageBox.warning(self, "Chưa chọn tài khoản", "Vui lòng tick chọn ít nhất 1 tài khoản để xóa.")
            return

        cnt = len(self.selected_account_indices)
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa tài khoản",
            f"Bạn có chắc muốn xóa vĩnh viễn {cnt} tài khoản đang chọn khỏi danh sách?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            to_remove = set(self.selected_account_indices)
            self.all_accounts = [acc for i, acc in enumerate(self.all_accounts) if i not in to_remove]
            self.selected_account_indices.clear()
            self.save_accounts_to_file()
            self.apply_filters()
            self.update_selection_label()
            QMessageBox.information(self, "Đã xóa", f"Đã xóa thành công {cnt} tài khoản!")

    def delete_die_accounts(self):
        die_indices = [i for i, a in enumerate(self.all_accounts) if a.get("status") == "DIE"]
        if not die_indices:
            QMessageBox.information(self, "Thông báo", "Hiện không có tài khoản nào ở trạng thái DIE.")
            return

        die_count = len(die_indices)
        ans = QMessageBox.question(
            self,
            "Xác nhận xóa nick DIE",
            f"Bạn có chắc muốn xóa vĩnh viễn {die_count} tài khoản DIE khỏi danh sách?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            to_remove = set(die_indices)
            index_map = {}
            new_accounts = []
            for old_idx, acc in enumerate(self.all_accounts):
                if old_idx not in to_remove:
                    index_map[old_idx] = len(new_accounts)
                    new_accounts.append(acc)
            self.all_accounts = new_accounts
            self.selected_account_indices = {index_map[s] for s in self.selected_account_indices if s in index_map}
            self.save_accounts_to_file()
            self.apply_filters()
            self.update_selection_label()
            QMessageBox.information(self, "Đã xóa", f"Đã xóa {die_count} tài khoản DIE thành công!")

    # ==================== ACTIONS: IMPORT & EXPORT ====================
    def open_import_dialog(self):
        dlg = ImportAccountsDialog(self)
        if dlg.exec() == QDialog.Accepted:
            lines = dlg.get_lines()
            if not lines:
                return
            existing_uids = {a.get("uid") for a in self.all_accounts if a.get("uid") not in ("", "NO_UID")}
            added = 0
            for line in lines:
                parsed = parse_account_line(line)
                uid = parsed.get("uid")
                if uid and uid != "NO_UID" and uid in existing_uids:
                    continue
                self.all_accounts.append(parsed)
                if uid and uid != "NO_UID":
                    existing_uids.add(uid)
                added += 1
            self.save_accounts_to_file()
            self.apply_filters()
            QMessageBox.information(self, "Đã thêm", f"Đã thêm {added} tài khoản mới vào danh sách!")

    def copy_filtered_to_clipboard(self):
        if not self.filtered_indices:
            QMessageBox.warning(self, "Trống", "Không có tài khoản nào trong danh sách đang lọc.")
            return
        lines = [serialize_account(self.all_accounts[i]) for i in self.filtered_indices]
        QGuiApplication.clipboard().setText("\n".join(lines))
        QMessageBox.information(
            self,
            "Đã sao chép",
            f"Đã copy {len(lines)} tài khoản đang lọc vào Clipboard!",
        )

    def export_filtered_to_excel(self):
        if not self.filtered_indices:
            QMessageBox.warning(self, "Không có dữ liệu", "Danh sách tìm kiếm/lọc hiện đang trống, không có gì để xuất!")
            return

        available_cols = [
            "STT",
            "UID Facebook",
            "Trạng Thái",
            "Kháng 282",
            "Email",
            "Mật Khẩu",
            "Họ & Tên",
            "Ngày Sinh",
            "Mã OTP",
            "Ngày Reg",
            "Lần Check Cuối",
            "Link Facebook",
        ]

        dlg = ExportColumnsDialog(available_cols, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return

        selected_cols = dlg.get_selected_columns()
        if not selected_cols:
            QMessageBox.warning(self, "Chưa chọn cột", "Bạn chưa chọn cột nào để xuất ra Excel!")
            return

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_path = OUTPUT_DIR / f"DanhSachNickFB_{ts}.xlsx"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Lưu File Excel Danh Sách Nick Theo Bộ Lọc",
            str(default_path),
            "Excel Files (*.xlsx)",
        )
        if not file_path:
            return

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Danh Sach Nick FB"

        ws.append(selected_cols)

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        thin_border = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )

        for col_num in range(1, len(selected_cols) + 1):
            cell = ws.cell(row=1, column=col_num)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = thin_border

        live_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
        live_font = Font(color="166534", bold=True)
        die_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
        die_font = Font(color="991B1B", bold=True)
        unk_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
        unk_font = Font(color="92400E", bold=True)
        appeal_fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
        appeal_font = Font(color="0369A1", bold=True)

        for row_idx, acc_idx in enumerate(self.filtered_indices, start=2):
            acc = self.all_accounts[acc_idx]
            uid = acc.get("uid", "NO_UID")
            status = acc.get("status", "UNKNOWN").upper()
            appeal_st = acc.get("appeal_status", "CHƯA KHÁNG")
            primary_link, fb_link, ig_link = get_account_links(acc)
            acc_type = get_account_type(acc)

            col_val_map = {
                "STT": row_idx - 1,
                "UID Facebook": uid,
                "UID / ID Nick": uid,
                "Loại TK": acc_type,
                "Trạng Thái": status,
                "Kháng 282": appeal_st,
                "Email": acc.get("email", ""),
                "Mật Khẩu": acc.get("password", ""),
                "Họ & Tên": acc.get("fullname", ""),
                "Ngày Sinh": acc.get("dob", ""),
                "Mã OTP": acc.get("otp", ""),
                "Ngày Reg": acc.get("reg_date", ""),
                "Lần Check Cuối": acc.get("last_check", ""),
                "Link Facebook": fb_link or primary_link,
                "Link Profile": primary_link,
            }
            row_data = [col_val_map.get(c, "") for c in selected_cols]
            ws.append(row_data)

            for col_num, col_name in enumerate(selected_cols, start=1):
                c = ws.cell(row=row_idx, column=col_num)
                c.border = thin_border
                if col_name in ("STT", "UID Facebook", "Trạng Thái", "Kháng 282", "Ngày Sinh", "Mã OTP", "Ngày Reg", "Lần Check Cuối"):
                    c.alignment = Alignment(horizontal="center", vertical="center")

                if col_name == "Trạng Thái":
                    if status == "LIVE":
                        c.fill = live_fill
                        c.font = live_font
                    elif status == "DIE":
                        c.fill = die_fill
                        c.font = die_font
                    else:
                        c.fill = unk_fill
                        c.font = unk_font
                elif col_name == "Kháng 282":
                    ap_val = str(c.value).upper()
                    if "ĐÃ KHÁNG" in ap_val or "ĐÃ VỀ" in ap_val:
                        c.fill = appeal_fill
                        c.font = appeal_font
                    elif "THẤT BẠI" in ap_val:
                        c.fill = die_fill
                        c.font = die_font
                    elif "LIVE" in ap_val or "N/A" in ap_val:
                        c.fill = live_fill
                        c.font = live_font

        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

        wb.save(file_path)

        ans = QMessageBox.question(
            self,
            "Xuất Excel Thành Công",
            f"Đã xuất {len(self.filtered_indices)} tài khoản với {len(selected_cols)} cột đã chọn ra file:\n{file_path}\n\n"
            f"Bạn có muốn mở file Excel này ngay không?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            try:
                os.startfile(file_path)
            except Exception:
                subprocess.Popen(["explorer.exe", "/select,", str(file_path)])


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = CheckLiveMainWindow()
    win.show()
    sys.exit(app.exec())