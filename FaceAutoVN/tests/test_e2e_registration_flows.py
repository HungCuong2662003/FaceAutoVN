# -*- coding: utf-8 -*-
"""End-to-End (E2E) test suite with a simulated 720x1280 Android UI & screenshot recorder."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import batch_run_appeals
import check_live_gui
import check_live_uid
import khang_282
import reg_and_khang
import reg_fb_lite
import reg_ig_to_fb

E2E_OUTPUT_ROOT = PROJECT_ROOT / "outputs" / "e2e_test"


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for cand in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
    ):
        if os.path.exists(cand):
            try:
                return ImageFont.truetype(cand, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


FONT_TITLE = _load_font(30)
FONT_BODY = _load_font(22)
FONT_SMALL = _load_font(17)
FONT_CAPTCHA = _load_font(42)


class _SimulatedSelector:
    """Mimics uiautomator2 UiObject multi-node matching and truthiness."""

    def __init__(self, device: "SimulatedAndroidDevice", xpath: str | None = None, **filters):
        self.device = device
        self.xpath_expr = xpath
        self.filters = filters

    def _matches(self) -> list[dict]:
        nodes = self.device.current_nodes()
        if self.xpath_expr:
            m = re.search(r"contains\(@text,\s*'([^']+)'\)", self.xpath_expr)
            needle = m.group(1).lower() if m else ""
            return [n for n in nodes if needle in (n.get("text", "").lower())]

        matched = []
        for n in nodes:
            ok = True
            for k, v in self.filters.items():
                if k == "text" and n.get("text", "") != v:
                    ok = False
                elif k == "textContains" and v.lower() not in n.get("text", "").lower():
                    ok = False
                elif k == "textMatches" and not re.search(v, n.get("text", "")):
                    ok = False
                elif k == "description" and n.get("desc", "") != v:
                    ok = False
                elif k == "descriptionContains" and v.lower() not in n.get("desc", "").lower():
                    ok = False
                elif k == "className" and n.get("cls", "") != v:
                    ok = False
                elif k == "resourceId" and n.get("rid", "") != v:
                    ok = False
                if not ok:
                    break
            if ok:
                matched.append(n)
        return matched

    def __bool__(self) -> bool:
        # Authentic uiautomator2 UiObject always evaluates to True in Python bool().
        return True

    @property
    def exists(self) -> bool:
        return len(self._matches()) > 0

    @property
    def count(self) -> int:
        return len(self._matches())

    def __len__(self) -> int:
        return len(self._matches())

    def __iter__(self):
        for i in range(self.count):
            yield _IndexedNode(self, i)

    def __getitem__(self, idx: int) -> "_IndexedNode":
        return _IndexedNode(self, idx)

    @property
    def info(self) -> dict:
        m = self._matches()
        if not m:
            raise RuntimeError("UiObjectNotFoundError")
        return {"text": m[0].get("text", ""), "contentDescription": m[0].get("desc", "")}

    def click(self, timeout: float = 0.5):
        m = self._matches()
        if not m:
            raise RuntimeError(f"UiObjectNotFoundError: {self.filters or self.xpath_expr}")
        self.device.handle_node_click(m[0])

    def clear_text(self):
        m = self._matches()
        if not m:
            raise RuntimeError("UiObjectNotFoundError on clear_text")
        self.device.handle_node_text(m[0], "")

    def set_text(self, value: str):
        m = self._matches()
        if not m:
            raise RuntimeError("UiObjectNotFoundError on set_text")
        self.device.handle_node_text(m[0], value)

    def get_text(self) -> str:
        m = self._matches()
        return m[0].get("text", "") if m else ""


class _IndexedNode:
    def __init__(self, selector: _SimulatedSelector, index: int):
        self.selector = selector
        self.index = index

    def _node(self) -> dict:
        m = self.selector._matches()
        if self.index >= len(m):
            raise IndexError("Node index out of range")
        return m[self.index]

    @property
    def exists(self) -> bool:
        return self.index < self.selector.count

    @property
    def info(self) -> dict:
        n = self._node()
        return {"text": n.get("text", ""), "contentDescription": n.get("desc", "")}

    def click(self, timeout: float = 0.5):
        self.selector.device.handle_node_click(self._node())

    def clear_text(self):
        self.selector.device.handle_node_text(self._node(), "")

    def set_text(self, value: str):
        self.selector.device.handle_node_text(self._node(), value)

    def get_text(self) -> str:
        return self._node().get("text", "")


class SimulatedAndroidDevice:
    """
    Stateful simulated 720x1280 Android device driving:
    - Postern VPN configuration screens
    - Facebook Lite registration & error/stall/bounce scenarios
    - Checkpoint 282 Confirm/Captcha/Gallery/Selfie/Appeal confirmation screens
    - Instagram web signup timeout scenario (for reg_ig_to_fb bug test)
    Renders a PNG screenshot & step log at every screen transition.
    """

    def __init__(self, scenario: str, mode: str = "live", out_dir: Path | None = None):
        self.scenario = scenario
        self.mode = mode  # "live" | "appeal_282" | "splash_hang" | "spam_limit" | "meta_reject" | "otp_timeout" | "stall_name" | "ig_timeout"
        self.out_dir = out_dir or (E2E_OUTPUT_ROOT / scenario)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.out_dir / "e2e_steps.log"
        self.log_path.write_text("", encoding="utf-8")

        self.step_seq = 0
        self.current_pkg = "com.facebook.lite"
        self.state = "splash_hang" if mode == "splash_hang" else "login"
        self.postern_stage = "main"
        self.postern_vpn_on = False
        self.fb_started_in_reg = False
        self.fb_restart_count = 0
        self.postern_vpn_recoveries = 0
        self.proxy_rotations = 0
        self.android_id_resets = 0
        self.pushed_selfies: list[str] = []

        self.inputs: dict[str, str] = {}
        self.focused_key: str = ""
        self.bday_swipes = 0
        self.bday_tap_attempts = 0
        self.dp_open = False
        self.dp_day = 17
        self.dp_month = 12
        self.dp_year = 2026
        self.gender_choice = ""
        self.weak_pwd_rejected_once = False
        self.bounced_once = False
        self.spam_injected_once = False
        self.show_smartlock = mode == "live"
        self.show_lang_popup = mode == "live"
        self.show_save_login_post_otp = True

        self.rendered_screenshots: list[Path] = []
        self._record_step(f"INIT device state={self.state} mode={self.mode}")

    def _record_step(self, message: str):
        self.step_seq += 1
        ts = time.strftime("%H:%M:%S")
        safe_msg = f"[{ts}] STEP {self.step_seq:03d} | pkg={self.current_pkg} | state={self.state} | {message}"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(safe_msg + "\n")
        shot = self.out_dir / f"step_{self.step_seq:03d}_{self.state}.png"
        self._render_png(shot, subtitle=message)
        self.rendered_screenshots.append(shot)

    def _set_state(self, new_state: str, reason: str):
        if new_state != self.state:
            self.state = new_state
            self._record_step(f"TRANSITION -> {new_state} ({reason})")

    def __call__(self, **filters) -> _SimulatedSelector:
        return _SimulatedSelector(self, **filters)

    def xpath(self, expr: str) -> _SimulatedSelector:
        return _SimulatedSelector(self, xpath=expr)

    def app_current(self) -> dict:
        if self.current_pkg == "com.android.chrome":
            return {"package": self.current_pkg, "activity": "com.google.android.apps.chrome.Main"}
        return {"package": self.current_pkg, "activity": ".MainActivity"}

    def app_start(self, pkg: str):
        self.current_pkg = pkg
        if pkg == "com.tunnelworkshop.postern":
            self.postern_stage = "main"
            self.state = "postern_main"
            self._record_step("app_start(postern)")
        elif pkg == "com.facebook.lite":
            if self.mode == "splash_hang" and self.postern_vpn_recoveries == 0:
                self.state = "splash_hang"
            else:
                self.state = "login"
            self._record_step("app_start(com.facebook.lite)")

    def app_stop(self, pkg: str):
        if pkg == "com.facebook.lite":
            self.fb_restart_count += 1
            self._record_step(f"app_stop(fb_lite) count={self.fb_restart_count}")

    def app_clear(self, pkg: str):
        self.inputs.clear()
        self._record_step(f"app_clear({pkg})")

    def press(self, key: str):
        if self.state == "ig_email" and label == "Tiếp":
            self._set_state("ig_otp", "submitted IG email -> OTP")
            return
        if self.state == "ig_otp" and label == "Tiếp":
            self._set_state("ig_signup_info_stuck", "submitted IG OTP -> stuck in step 9")
            return

        if self.state == "smartlock":
            self.show_smartlock = False
            self._set_state("login", "press back on smartlock")
        elif self.state == "lang_popup":
            self.show_lang_popup = False
            self._set_state("login", "press back on lang_popup")

    def click(self, x: int, y: int):
        if self.current_pkg == "com.tunnelworkshop.postern":
            if self.state == "postern_main" and x < 100 and y < 160:
                self._set_state("postern_drawer", "open Postern drawer")
                return
            if self.state in ("postern_proxy_list", "postern_edit_done") and x < 100 and y < 160:
                self._set_state("postern_drawer", "open Postern drawer for VPN")
                return
        if self.state == "birthday" and not self.dp_open and y < 520:
            self.bday_tap_attempts += 1
            if self.mode == "datepicker_retry_and_die_watch" and self.bday_tap_attempts < 3:
                self._record_step(f"DatePicker tap #{self.bday_tap_attempts} ignored (simulating UI lag)")
                return
            self.dp_open = True
            self._record_step("open DatePicker dialog")
            return
        elif self.state == "confirm_282" and 550 <= y <= 920:
            self._set_state("captcha_282", f"clicked Continue at ({x},{y})")
        elif self.state == "captcha_282" and y >= 750:
            self._set_state("selfie_282", f"clicked Captcha Continue at ({x},{y})")
        elif self.state == "selfie_282" and 460 <= y <= 570:
            self._set_state("gallery_282", f"clicked Upload Photo at ({x},{y})")
        elif self.state == "gallery_282":
            self._set_state("selfie_preview_282", f"picked first gallery photo at ({x},{y})")
        elif self.state == "selfie_preview_282" and y >= 1050:
            self._set_state("appeal_submitted", f"clicked Submit at ({x},{y})")
        elif self.state == "logout_prompt_282":
            self._set_state("logged_out_done", f"confirmed log out at ({x},{y})")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.05):
        if self.state == "birthday":
            self.bday_swipes += 1
            dy = y2 - y1
            if abs(x1 - 192) <= 75:  # Day column [128..256]
                step = 3 if abs(dy) > 220 else 1
                if dy < 0:
                    self.dp_day = ((self.dp_day - 1 + step) % 31) + 1
                elif dy > 0:
                    self.dp_day = ((self.dp_day - 1 - step) % 31) + 1
            elif abs(x1 - 352) <= 75:  # Month column [288..416]
                self.dp_month = ((self.dp_month - 1 + (1 if dy < 0 else -1)) % 12) + 1
            elif abs(x1 - 512) <= 75:  # Year column [448..576]
                step_y = 4 if abs(dy) >= 250 else 1
                if dy > 0:
                    self.dp_year = max(1950, self.dp_year - step_y)
                elif dy < 0:
                    self.dp_year = min(2026, self.dp_year + step_y)

    def send_keys(self, txt: str):
        for n in self.current_nodes():
            if n.get("cls") == "android.widget.EditText":
                self.handle_node_text(n, txt)
                break

    def screenshot(self, path: str | Path):
        self._render_png(Path(path), subtitle="snapshot for pixel scan / crop")

    def on_adb_shell(self, cmd_args: list[str]) -> subprocess.CompletedProcess:
        joined = " ".join(cmd_args)
        if "getprop sys.boot_completed" in joined:
            return subprocess.CompletedProcess(cmd_args, 0, stdout="1\n", stderr="")
        if "pm list packages com.tunnelworkshop.postern" in joined:
            return subprocess.CompletedProcess(cmd_args, 0, stdout="package:com.tunnelworkshop.postern\n", stderr="")
        if "pm path com.facebook.lite" in joined:
            return subprocess.CompletedProcess(cmd_args, 0, stdout="package:/data/app/com.facebook.lite/base.apk\n", stderr="")
        if "am start -n com.android.chrome" in joined:
            self.current_pkg = "com.android.chrome"
            self._set_state("ig_email", "Chrome launched for IG signup")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")
        if "am start -n com.facebook.lite/.MainActivity" in joined:
            self.current_pkg = "com.facebook.lite"
            self.fb_started_in_reg = True
            if self.state == "english_otp":
                self._record_step("app_start resumed english_otp screen")
            elif self.show_smartlock:
                self._set_state("smartlock", "FB Lite cold start with Smart Lock")
            elif self.mode == "splash_hang" and self.postern_vpn_recoveries == 0:
                self.state = "splash_hang"
                self._record_step("FB Lite stuck on splash")
            else:
                self._set_state("login", "FB Lite launched")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")
        if "dumpsys input_method" in joined:
            return subprocess.CompletedProcess(cmd_args, 0, stdout="mInputShown=false\n", stderr="")
        if "input text " in joined:
            val = joined.split("input text ", 1)[1].replace("%s", " ").replace("\\", "")
            tkey = self.focused_key or ("otp" if self.state in ("otp", "english_otp") else self.state)
            if tkey:
                self.inputs[tkey] = val
                self._record_step(f"ADB input text [{tkey}] <- {val!r}")
            return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")
        if "am force-stop com.facebook.lite" in joined:
            self.fb_restart_count += 1
            return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")
        if "settings put secure android_id" in joined:
            self.android_id_resets += 1
            return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")
        if "api.ipify.org" in joined or "ipv4.webshare.io" in joined:
            return subprocess.CompletedProcess(cmd_args, 0, stdout="115.75.213.57\n", stderr="")
        if "acra_criticaldata_store.xml" in joined:
            return subprocess.CompletedProcess(
                cmd_args, 0, stdout='<map><string name="USER_ID">61588990011223</string></map>', stderr=""
            )
        if "input tap" in joined:
            m = re.search(r"input tap\s+(\d+)\s+(\d+)", joined)
            if m:
                self.click(int(m.group(1)), int(m.group(2)))
        return subprocess.CompletedProcess(cmd_args, 0, stdout="", stderr="")

    def current_nodes(self) -> list[dict]:
        s = self.state
        if s == "postern_main":
            return [
                {"text": "Postern", "cls": "android.widget.TextView", "bounds": "[120,70][400,130]"},
                {"text": "Proxy", "cls": "android.widget.TextView", "bounds": "[60,260][660,340]"},
            ]
        if s == "postern_drawer":
            vpn_btn = "VPN Off" if self.postern_vpn_on else "VPN On"
            return [
                {"text": "Postern Menu", "cls": "android.widget.TextView", "bounds": "[40,60][400,120]"},
                {"text": vpn_btn, "cls": "android.widget.TextView", "bounds": "[40,360][420,440]"},
                {"text": "Proxy", "cls": "android.widget.TextView", "bounds": "[40,240][420,320]"},
            ]
        if s == "postern_proxy_list":
            return [
                {"text": "Add Proxy", "cls": "android.widget.Button", "bounds": "[40,180][680,260]"},
                {"text": "Proxy1", "cls": "android.widget.TextView", "bounds": "[40,300][680,400]"},
            ]
        if s == "postern_edit":
            ptype = self.inputs.get("postern_type", "HTTPS/HTTP CONNECT")
            return [
                {"text": ptype, "cls": "android.widget.Spinner", "bounds": "[40,220][680,290]"},
                {"text": "SOCKS5", "cls": "android.widget.TextView", "bounds": "[40,295][680,345]"},
                {"text": "HTTPS/HTTP CONNECT", "cls": "android.widget.TextView", "bounds": "[40,350][680,400]"},
                {"text": self.inputs.get("p_name", "Proxy1"), "key": "p_name", "cls": "android.widget.EditText", "bounds": "[40,420][680,490]"},
                {"text": self.inputs.get("p_host", ""), "key": "p_host", "cls": "android.widget.EditText", "bounds": "[40,510][680,580]"},
                {"text": self.inputs.get("p_port", ""), "key": "p_port", "cls": "android.widget.EditText", "bounds": "[40,600][680,670]"},
                {"text": self.inputs.get("p_user", ""), "key": "p_user", "cls": "android.widget.EditText", "bounds": "[40,690][680,760]"},
                {"text": self.inputs.get("p_pwd", ""), "key": "p_pwd", "cls": "android.widget.EditText", "bounds": "[40,780][680,850]"},
                {"text": "Save", "cls": "android.widget.Button", "bounds": "[40,900][680,980]"},
            ]
        if s == "splash_hang":
            return [{"text": "Facebook Lite", "cls": "android.widget.TextView", "bounds": "[200,560][520,640]"}]
        if s == "smartlock":
            return [
                {"text": "Chọn tài khoản để tiếp tục sử dụng Lite", "cls": "android.widget.TextView", "bounds": "[60,400][660,500]"},
                {"text": "Hủy", "rid": "com.google.android.gms:id/cancel", "cls": "android.widget.Button", "bounds": "[480,700][640,770]"},
            ]
        if s == "lang_popup":
            return [
                {"text": "Chọn ngôn ngữ", "cls": "android.widget.TextView", "bounds": "[120,260][600,330]"},
                {"desc": "Đóng", "cls": "android.widget.ImageButton", "bounds": "[600,260][670,330]"},
            ]
        if s == "login":
            return [
                {"text": "Số di động hoặc email", "cls": "android.widget.EditText", "bounds": "[40,360][680,440]"},
                {"text": "Mật khẩu", "cls": "android.widget.EditText", "bounds": "[40,460][680,540]"},
                {"text": "Đăng nhập", "desc": "Đăng nhập", "cls": "android.widget.Button", "bounds": "[40,570][680,650]"},
                {"text": "Quên mật khẩu?", "cls": "android.widget.TextView", "bounds": "[220,680][500,730]"},
                {"text": "Tạo tài khoản mới", "desc": "Tạo tài khoản mới", "cls": "android.widget.Button", "bounds": "[40,1110][680,1190]"},
            ]
        if s == "get_started":
            return [
                {"text": "Tham gia Facebook", "cls": "android.widget.TextView", "bounds": "[60,240][660,320]"},
                {"text": "Bắt đầu", "desc": "Bắt đầu", "cls": "android.widget.Button", "bounds": "[40,520][680,600]"},
            ]
        if s == "name":
            return [
                {"text": "Bạn tên gì?", "cls": "android.widget.TextView", "bounds": "[40,180][680,250]"},
                {"text": self.inputs.get("ho", ""), "desc": "Họ", "key": "ho", "cls": "android.widget.EditText", "bounds": "[40,340][340,420]"},
                {"text": self.inputs.get("ten", ""), "desc": "Tên", "key": "ten", "cls": "android.widget.EditText", "bounds": "[360,340][680,420]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,480][680,560]"},
            ]
        if s == "birthday":
            if self.dp_open:
                return [
                    {"text": "Ngày sinh của bạn là khi nào?", "desc": "Ngày sinh", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                    {"rid": "android:id/datePicker", "cls": "android.widget.DatePicker", "bounds": "[72,469][648,893]"},
                    {
                        "cls": "android.widget.NumberPicker",
                        "bounds": "[128,501][256,861]",
                        "children": [{"rid": "android:id/numberpicker_input", "cls": "android.widget.EditText", "text": f"{self.dp_day:02d}", "bounds": "[128,633][256,729]"}],
                    },
                    {
                        "cls": "android.widget.NumberPicker",
                        "bounds": "[288,501][416,861]",
                        "children": [{"rid": "android:id/numberpicker_input", "cls": "android.widget.EditText", "text": f"thg {self.dp_month}", "bounds": "[288,633][416,729]"}],
                    },
                    {
                        "cls": "android.widget.NumberPicker",
                        "bounds": "[448,501][576,861]",
                        "children": [{"rid": "android:id/numberpicker_input", "cls": "android.widget.EditText", "text": str(self.dp_year), "bounds": "[448,633][576,729]"}],
                    },
                    {"rid": "android:id/button1", "text": "Chọn", "desc": "Chọn", "cls": "android.widget.Button", "bounds": "[360,894][648,990]"},
                ]
            return [
                {"text": "Ngày sinh của bạn là khi nào?", "desc": "Ngày sinh", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                {"text": f"{self.dp_day} tháng {self.dp_month}, {self.dp_year}", "cls": "android.widget.TextView", "bounds": "[40,420][680,490]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,1010][680,1090]"},
            ]
        if s == "gender":
            return [
                {"text": "Giới tính của bạn là gì?", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                {"text": "Nữ", "desc": "Nữ", "cls": "android.widget.RadioButton", "bounds": "[40,340][680,420]"},
                {"text": "Nam", "desc": "Nam", "cls": "android.widget.RadioButton", "bounds": "[40,440][680,520]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,600][680,680]"},
            ]
        if s == "phone_switch":
            return [
                {"text": "Số di động của bạn là gì?", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                {"text": "", "key": "phone", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Đăng ký bằng email", "desc": "Đăng ký bằng email", "cls": "android.widget.Button", "bounds": "[40,560][680,640]"},
            ]
        if s in ("email", "email_invalid"):
            nodes = [
                {"text": "Email của bạn là gì?", "desc": "Email của bạn là gì?", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                {"text": self.inputs.get("email", ""), "key": "email", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,490][680,570]"},
            ]
            if s == "email_invalid":
                nodes.append({"desc": "GIá trị nhập là Email không hợp lệ.", "cls": "android.widget.ImageView", "bounds": "[608,431][656,479]"})
                nodes.append({"text": "Hãy nhập địa chỉ email chính xác, ví dụ như ten@vidu.com", "cls": "android.view.ViewGroup", "bounds": "[32,531][688,602]"})
            return nodes
        if s in ("password", "password_weak"):
            nodes = [
                {"text": "Tạo mật khẩu", "desc": "Tạo mật khẩu", "cls": "android.widget.TextView", "bounds": "[40,180][680,260]"},
                {"text": self.inputs.get("password", ""), "key": "password", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,470][680,550]"},
            ]
            if s == "password_weak":
                nodes.append({"text": "Mật khẩu này quá dễ đoán. Vui lòng chọn mật khẩu mạnh hơn.", "cls": "android.widget.TextView", "bounds": "[40,590][680,660]"})
            return nodes
        if s == "agree":
            return [
                {"text": "Đồng ý với điều khoản và chính sách của Meta", "cls": "android.widget.TextView", "bounds": "[40,220][680,320]"},
                {"text": "Tôi đồng ý", "desc": "Tôi đồng ý", "cls": "android.widget.Button", "bounds": "[40,680][680,760]"},
            ]
        if s == "spam_limit":
            return [
                {"text": "Bạn hiện không thể sử dụng tính năng này để bảo vệ cộng đồng.", "cls": "android.widget.TextView", "bounds": "[60,460][660,590]"},
                {"text": "OK", "cls": "android.widget.Button", "bounds": "[500,620][640,690]"},
            ]
        if s == "meta_reject":
            return [
                {"text": "Không thể tạo tài khoản lúc này. Đã xảy ra lỗi khi tạo tài khoản.", "cls": "android.widget.TextView", "bounds": "[60,460][660,600]"},
                {"text": "OK", "cls": "android.widget.Button", "bounds": "[500,630][640,700]"},
            ]
        if s == "otp":
            return [
                {"text": "Nhập mã xác nhận gồm 6 chữ số từ email", "cls": "android.widget.TextView", "bounds": "[40,180][680,280]"},
                {"text": self.inputs.get("otp", ""), "key": "otp", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Tiếp", "desc": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,480][680,560]"},
            ]
        if s == "english_otp":
            return [
                {"text": "Enter the confirmation code", "cls": "android.widget.TextView", "bounds": "[40,180][680,250]"},
                {"text": "To confirm your account, enter the 5-digit code we sent to user@uki.io.vn.", "cls": "android.widget.TextView", "bounds": "[40,260][680,320]"},
                {"text": self.inputs.get("otp", "") or "Confirmation code", "desc": "Confirmation code", "key": "otp", "cls": "android.view.ViewGroup", "bounds": "[32,337][688,433]"},
                {"text": "Next", "desc": "Next", "cls": "android.view.ViewGroup", "bounds": "[32,455][688,530]"},
                {"text": "I didn't get the code", "cls": "android.view.ViewGroup", "bounds": "[32,545][688,620]"},
            ]
        if s == "save_login":
            return [
                {"text": "Lưu thông tin đăng nhập của bạn?", "cls": "android.widget.TextView", "bounds": "[60,300][660,400]"},
                {"text": "Lúc khác", "cls": "android.widget.Button", "bounds": "[24,1088][352,1160]"},
                {"text": "OK", "cls": "android.widget.Button", "bounds": "[368,1088][696,1160]"},
            ]
        if s == "newsfeed_live":
            return [
                {"text": "Bảng feed", "cls": "android.widget.TextView", "bounds": "[40,120][300,190]"},
                {"text": "Chào mừng bạn đến với Facebook!", "cls": "android.widget.TextView", "bounds": "[40,260][680,340]"},
            ]
        if s == "litho_blank_post_otp":
            return [
                {"text": "", "cls": "android.view.ViewGroup", "bounds": "[32,804][688,876]"},
            ]
        if s == "confirm_282":
            return [
                {"text": "Confirm you're human to use your account", "cls": "android.widget.TextView", "bounds": "[40,240][680,340]"},
                {"text": "It usually takes about 30 seconds.", "cls": "android.widget.TextView", "bounds": "[40,370][680,440]"},
                {"text": "Continue", "cls": "android.widget.Button", "bounds": "[32,727][688,799]"},
            ]
        if s == "captcha_282":
            return [
                {"text": "Enter the text from the image", "cls": "android.widget.TextView", "bounds": "[40,210][680,290]"},
                {"text": "", "cls": "android.widget.ImageView", "pkg": "com.facebook.lite", "bounds": "[40,490][680,660]"},
                {"text": self.inputs.get("captcha", ""), "key": "captcha", "cls": "android.widget.MultiAutoCompleteTextView", "bounds": "[40,700][680,780]"},
                {"text": "Tạo mới", "desc": "Tạo mới", "cls": "android.widget.Button", "bounds": "[40,670][220,700]"},
                {"text": "Tiếp tục", "cls": "android.widget.Button", "bounds": "[32,1013][688,1101]"},
            ]
        if s == "selfie_282":
            return [
                {"text": "Upload a verification selfie", "cls": "android.widget.TextView", "bounds": "[40,210][680,300]"},
                {"text": "Upload image or take photo", "cls": "android.widget.Button", "bounds": "[32,488][688,552]"},
            ]
        if s == "gallery_282":
            return [
                {"text": "Gallery", "cls": "android.widget.TextView", "bounds": "[40,60][320,120]"},
                {"text": "selfie_uploaded.jpg", "cls": "android.widget.ImageView", "bounds": "[40,160][240,360]"},
            ]
        if s == "selfie_preview_282":
            return [
                {"text": "We'll store an encrypted copy for verification.", "cls": "android.widget.TextView", "bounds": "[40,210][680,310]"},
                {"text": "Submit", "desc": "Submit", "cls": "android.widget.Button", "bounds": "[32,1112][688,1184]"},
            ]
        if s == "appeal_submitted":
            return [
                {"text": "You submitted an appeal", "cls": "android.widget.TextView", "bounds": "[40,280][680,360]"},
                {"text": "Check back here for the result. Usually takes us about an hour.", "cls": "android.widget.TextView", "bounds": "[40,390][680,490]"},
                {"text": "Done", "cls": "android.widget.Button", "bounds": "[32,1100][688,1176]"},
            ]
        if s == "logout_prompt_282":
            return [
                {"text": "Log out? Are you sure you want to log out?", "cls": "android.widget.TextView", "bounds": "[60,420][660,520]"},
                {"text": "Yes", "cls": "android.widget.Button", "bounds": "[160,540][340,610]"},
            ]
        if s == "ig_email":
            return [
                {"text": "Email của bạn là gì?", "cls": "android.widget.TextView", "bounds": "[40,180][680,250]"},
                {"text": self.inputs.get("ig_email", ""), "key": "ig_email", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,480][680,560]"},
            ]
        if s == "ig_otp":
            return [
                {"text": "Nhập mã xác nhận", "cls": "android.widget.TextView", "bounds": "[40,180][680,250]"},
                {"text": self.inputs.get("ig_otp", ""), "key": "ig_otp", "cls": "android.widget.EditText", "bounds": "[40,340][680,420]"},
                {"text": "Tiếp", "cls": "android.widget.Button", "bounds": "[40,480][680,560]"},
            ]
        if s == "ig_signup_info_stuck":
            return [
                {"text": "Tên người dùng gợi ý", "cls": "android.widget.TextView", "bounds": "[40,220][680,300]"},
                {"text": "", "key": "ig_dummy", "cls": "android.widget.EditText", "bounds": "[40,350][680,430]"},
            ]
        return []

    def dump_hierarchy(self) -> str:
        root = ET.Element("hierarchy", rotation="0")
        for n in self.current_nodes():
            el = ET.SubElement(
                root,
                "node",
                {
                    "text": n.get("text", ""),
                    "content-desc": n.get("desc", ""),
                    "class": n.get("cls", "android.view.View"),
                    "resource-id": n.get("rid", ""),
                    "package": n.get("pkg", self.current_pkg),
                    "bounds": n.get("bounds", "[0,0][720,1280]"),
                },
            )
            for ch in n.get("children", []):
                ET.SubElement(
                    el,
                    "node",
                    {
                        "text": ch.get("text", ""),
                        "content-desc": ch.get("desc", ""),
                        "class": ch.get("cls", "android.view.View"),
                        "resource-id": ch.get("rid", ""),
                        "package": ch.get("pkg", self.current_pkg),
                        "bounds": ch.get("bounds", "[0,0][720,1280]"),
                    },
                )
        return ET.tostring(root, encoding="unicode")

    def handle_node_text(self, node: dict, value: str):
        key = node.get("key")
        if key:
            self.inputs[key] = value
            self._record_step(f"INPUT [{key}] <- {value!r}")

    def handle_node_click(self, node: dict):
        if node.get("key"):
            self.focused_key = node["key"]
        txt = node.get("text", "")
        desc = node.get("desc", "")
        label = txt or desc or node.get("rid", "")

        if self.current_pkg == "com.tunnelworkshop.postern":
            if label == "Proxy":
                self._set_state("postern_proxy_list", "click Proxy menu")
            elif label in ("Proxy1", "Add Proxy"):
                self._set_state("postern_edit", f"open {label}")
            elif label in ("SOCKS5", "HTTPS/HTTP CONNECT"):
                self.inputs["postern_type"] = label
                self._record_step(f"Postern Spinner select {label}")
            elif label == "Save":
                self._set_state("postern_proxy_list", "saved Postern proxy config")
            elif label == "VPN Off":
                self.postern_vpn_on = False
                self._record_step("Postern toggled VPN Off")
            elif label == "VPN On":
                self.postern_vpn_on = True
                if self.mode == "splash_hang" and self.fb_started_in_reg and self.postern_vpn_recoveries == 0:
                    self.postern_vpn_recoveries += 1
                self._record_step("Postern toggled VPN On")
            return

        if self.state == "ig_email" and label == "Tiếp":
            self._set_state("ig_otp", "submitted IG email -> OTP")
            return
        if self.state == "ig_otp" and label == "Tiếp":
            self._set_state("ig_signup_info_stuck", "submitted IG OTP -> stuck in step 9")
            return

        if self.state == "smartlock":
            self.show_smartlock = False
            next_s = "lang_popup" if self.show_lang_popup else "login"
            self._set_state(next_s, f"dismiss Smart Lock via {label}")
        elif self.state == "lang_popup":
            self.show_lang_popup = False
            self._set_state("login", f"close language dialog via {label}")
        elif self.state == "login" and label == "Tạo tài khoản mới":
            self._set_state("get_started", "click Tạo tài khoản mới")
        elif self.state == "get_started" and label == "Bắt đầu":
            self._set_state("name", "click Bắt đầu")
        elif self.state == "name" and label == "Tiếp":
            if self.mode == "stall_name":
                self._record_step("STALL forced on Name screen (staying put for timeout test)")
                return
            if self.mode == "appeal_282" and not self.bounced_once:
                self.bounced_once = True
                self._set_state("login", "simulated glitch bounce back to Login screen")
                return
            self._set_state("birthday", "submit Name")
        elif self.state == "birthday" and "tháng" in label and not self.dp_open:
            self.bday_tap_attempts += 1
            if self.mode == "datepicker_retry_and_die_watch" and self.bday_tap_attempts < 3:
                self._record_step(f"DatePicker text tap #{self.bday_tap_attempts} ignored (simulating UI lag)")
                return
            self.dp_open = True
            self._record_step("open DatePicker via date text click")
        elif self.state == "birthday" and label == "Chọn":
            self.dp_open = False
            self._record_step(f"confirm DatePicker {self.dp_day:02d}/{self.dp_month:02d}/{self.dp_year} after {self.bday_swipes} swipes")
        elif self.state == "birthday" and label == "Tiếp":
            self._set_state("gender", "submit Birthday")
        elif self.state == "gender" and label in ("Nữ", "Nam"):
            self.gender_choice = label
            self._record_step(f"select gender={label}")
        elif self.state == "gender" and label == "Tiếp":
            self._set_state("phone_switch", "submit Gender")
        elif self.state == "phone_switch" and label == "Đăng ký bằng email":
            self._set_state("email", "switch to Email")
        elif self.state in ("email", "email_invalid") and label == "Tiếp":
            em_val = self.inputs.get("email", "").strip().lower()
            if self.mode == "reject_first_email" and em_val == "badfirst@hotmail.com":
                self._set_state("email_invalid", f"Meta rejected email={em_val}")
                return
            if self.mode == "spam_limit" and not self.spam_injected_once:
                self.spam_injected_once = True
                self._set_state("spam_limit", "inject Meta spam limit popup")
                return
            self._set_state("password", "submit Email")
        elif self.state == "spam_limit" and label in ("OK", "Ok"):
            self._set_state("login", "dismissed spam limit dialog")
        elif self.state in ("password", "password_weak") and label == "Tiếp":
            pwd = self.inputs.get("password", "")
            if self.mode == "appeal_282" and not self.weak_pwd_rejected_once and len(pwd) < 8:
                self.weak_pwd_rejected_once = True
                self._set_state("password_weak", f"reject weak password len={len(pwd)}")
                return
            self._set_state("agree", "submit strong password")
        elif self.state == "agree" and label == "Tôi đồng ý":
            if self.mode == "meta_reject":
                self._set_state("meta_reject", "Meta rejected account creation")
            elif self.mode in ("english_otp_bounce", "otp_stuck"):
                self._set_state("english_otp", "accepted Terms -> English Bloks OTP screen")
            else:
                self._set_state("otp", "accepted Terms -> OTP screen")
        elif self.state == "meta_reject" and label in ("OK", "Ok"):
            self._record_step("acknowledged Meta rejection dialog")
        elif self.state in ("otp", "english_otp") and label in ("Tiếp", "Next", "Tiếp tục"):
            if not self.inputs.get("otp", "").strip() or self.mode == "otp_stuck":
                self._record_step(f"clicked {label} but OTP missing or stuck mode")
                return
            if self.show_save_login_post_otp:
                self._set_state("save_login", "submitted OTP -> Save login prompt")
            else:
                if self.mode == "appeal_282":
                    next_s = "confirm_282"
                elif self.mode == "datepicker_retry_and_die_watch":
                    next_s = "litho_blank_post_otp"
                else:
                    next_s = "newsfeed_live"
                self._set_state(next_s, "submitted OTP")
        elif self.state == "save_login" and label in ("OK", "Lưu", "Lúc khác"):
            if self.mode == "appeal_282":
                next_s = "confirm_282"
            elif self.mode == "datepicker_retry_and_die_watch":
                next_s = "litho_blank_post_otp"
            else:
                next_s = "newsfeed_live"
            self._set_state(next_s, f"handled Save login via {label}")
        elif self.state == "confirm_282" and label in ("Continue", "Tiếp tục"):
            self._set_state("captcha_282", "entered Captcha 282 step")
        elif self.state == "captcha_282" and label in ("Tiếp tục", "Continue"):
            self._set_state("selfie_282", "submitted Captcha code")
        elif self.state == "appeal_submitted" and label in ("Done", "Xong"):
            self._set_state("logout_prompt_282", "clicked Done after appeal")
        elif self.state == "logout_prompt_282" and label in ("Yes", "Có", "Log out", "Đăng xuất"):
            self._set_state("logged_out_done", "appeal complete & logged out")

    def _render_png(self, path: Path, subtitle: str = ""):
        img = Image.new("RGB", (720, 1280), color=(244, 246, 249))
        draw = ImageDraw.Draw(img)

        # Status bar
        draw.rectangle([0, 0, 720, 56], fill=(15, 23, 42))
        draw.text((20, 16), f"LDPlayer Simulated | {self.current_pkg}", fill=(226, 232, 240), font=FONT_SMALL)
        draw.text((540, 16), f"STEP {self.step_seq:03d}", fill=(56, 189, 248), font=FONT_SMALL)

        # State banner
        draw.rectangle([0, 56, 720, 130], fill=(30, 41, 59))
        draw.text((24, 70), f"Screen: {self.state}", fill=(248, 250, 252), font=FONT_BODY)
        draw.text((24, 100), subtitle[:64], fill=(148, 163, 184), font=FONT_SMALL)

        # Render UI elements from current nodes
        for n in self.current_nodes():
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            cls = n.get("cls", "")
            text = n.get("text", "") or n.get("desc", "")
            is_blue_cta = (
                (self.state == "confirm_282" and text in ("Continue", "Tiếp tục"))
                or (self.state == "captcha_282" and text == "Tiếp tục")
                or (self.state == "selfie_preview_282" and text == "Submit")
                or (cls == "android.widget.Button" and text in ("Tạo tài khoản mới", "Bắt đầu", "Tiếp", "Tôi đồng ý", "OK", "Done"))
            )
            if is_blue_cta:
                draw.rounded_rectangle([x1, y1, x2, y2], radius=12, fill=(24, 119, 242))
                draw.text((x1 + 24, y1 + 20), text[:38], fill=(255, 255, 255), font=FONT_BODY)
            elif cls in ("android.widget.EditText", "android.widget.MultiAutoCompleteTextView"):
                draw.rounded_rectangle([x1, y1, x2, y2], radius=10, fill=(255, 255, 255), outline=(148, 163, 184), width=2)
                draw.text((x1 + 14, y1 + 22), text[:36], fill=(15, 23, 42), font=FONT_BODY)
            elif cls == "android.widget.ImageView" and self.state == "captcha_282":
                # Draw high-contrast captcha image matching dense black row profile
                draw.rectangle([x1, y1, x2, y2], fill=(255, 255, 255), outline=(15, 23, 42), width=3)
                for bar_y in range(y1 + 20, y2 - 20, 4):
                    draw.line([(x1 + 80, bar_y), (x2 - 80, bar_y)], fill=(20, 20, 20), width=2)
                draw.text((x1 + 180, y1 + 52), "K9X4P2", fill=(0, 0, 0), font=FONT_CAPTCHA)
            elif cls == "android.widget.Button":
                draw.rounded_rectangle([x1, y1, x2, y2], radius=10, fill=(226, 232, 240), outline=(100, 116, 139), width=2)
                draw.text((x1 + 18, y1 + 18), text[:38], fill=(15, 23, 42), font=FONT_BODY)
            else:
                draw.text((x1 + 6, y1 + 6), text[:48], fill=(15, 23, 42), font=FONT_BODY)

        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="PNG")


class EndToEndRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.outputs = self.root / "outputs"
        self.outputs.mkdir(parents=True, exist_ok=True)
        self.selfie_dir = self.root / "selfie_photos"
        self.selfie_dir.mkdir(parents=True, exist_ok=True)

        # Create synthetic neutral portrait image for offline E2E selfie transform tests
        portrait = Image.new("RGB", (400, 500), color=(210, 205, 198))
        d = ImageDraw.Draw(portrait)
        d.ellipse([120, 100, 280, 300], fill=(232, 198, 175), outline=(90, 70, 60), width=3)
        portrait.save(self.selfie_dir / "test_selfie.jpg", format="JPEG")

        self.acc_file = self.root / "registered_accounts.txt"
        self.proxies_file = self.root / "proxies.txt"
        self.proxies_file.write_text(
            "socks5://p.webshare.io:1080:mockuser-vn-auto:MOCK_PASS_1\n"
            "socks5://p.webshare.io:1080:mockuser2-vn-auto:MOCK_PASS_2\n",
            encoding="utf-8",
        )
        self.hotmail_file = self.root / "hotmail_list.txt"
        self.hotmail_file.write_text("", encoding="utf-8")
        self.settings_file = self.root / "local_settings.json"
        self.settings_file.write_text(
            json.dumps({"TEMPMAIL_TOKEN": "MOCK_TM_TOKEN", "OMO_API_KEY": "MOCK_OMO_KEY"}),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def _run_with_harness(self, sim_dev: SimulatedAndroidDevice, fn):
        real_sleep = time.sleep

        def fast_sleep(sec: float):
            if sec > 0:
                real_sleep(min(sec, 0.025))

        def fake_subproc(cmd, *args, **kwargs):
            cmd_list = [str(c) for c in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)]
            if len(cmd_list) >= 4 and cmd_list[1] == "-s" and cmd_list[3] == "shell":
                return sim_dev.on_adb_shell(cmd_list[4:])
            if len(cmd_list) >= 2 and cmd_list[1] == "devices":
                return subprocess.CompletedProcess(
                    cmd_list, 0, stdout="List of devices attached\n127.0.0.1:5555\tdevice\n127.0.0.1:5557\tdevice\n", stderr=""
                )
            return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")

        patches = [
            patch.object(reg_and_khang, "PROJECT_ROOT", self.root),
            patch.object(reg_and_khang, "ACC_FILE", self.acc_file),
            patch.object(reg_fb_lite, "PROJECT_ROOT", self.root),
            patch.object(batch_run_appeals, "PROJECT_ROOT", self.root),
            patch.object(batch_run_appeals, "ACC_FILE", self.acc_file),
            patch.object(khang_282, "PROJECT_ROOT", self.root),
            patch.object(khang_282, "SELFIE_DIR", self.selfie_dir),
            patch.object(reg_ig_to_fb, "PROJECT_ROOT", self.root),
            patch.object(reg_ig_to_fb, "ACC_FILE", self.acc_file),
            patch("reg_and_khang.prompt_profile", return_value=("Nguyễn", "Minh Anh", date(1996, 8, 15))),
            patch("reg_ig_to_fb.prompt_profile", return_value=("Nguyễn", "Minh Anh", date(1996, 8, 15))),
            patch("reg_and_khang.u2.connect", return_value=sim_dev),
            patch("batch_run_appeals.u2.connect", return_value=sim_dev),
            patch("reg_ig_to_fb.u2.connect", return_value=sim_dev),
            patch("khang_282.solve_image_captcha", return_value="K9X4P2"),
            patch("reg_and_khang.subprocess.run", side_effect=fake_subproc),
            patch("reg_fb_lite.subprocess.run", side_effect=fake_subproc),
            patch("batch_run_appeals.subprocess.run", side_effect=fake_subproc),
            patch("khang_282.subprocess.run", side_effect=fake_subproc),
            patch("reg_ig_to_fb.subprocess.run", side_effect=fake_subproc),
            patch("reg_and_khang.time.sleep", side_effect=fast_sleep),
            patch("reg_fb_lite.time.sleep", side_effect=fast_sleep),
            patch("batch_run_appeals.time.sleep", side_effect=fast_sleep),
            patch("khang_282.time.sleep", side_effect=fast_sleep),
            patch("reg_ig_to_fb.time.sleep", side_effect=fast_sleep),
        ]
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            return fn()

    def test_e2e_01_happy_path_tempmail_to_live_and_gui_sync(self):
        sim_dev = SimulatedAndroidDevice("01_happy_path_live", mode="live")

        def fake_requests_post(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if "email/create" in url:
                resp.json.return_value = {"success": True, "data": {"email": "minhanh1996@tempmail.id.vn", "id": 7001}}
            else:
                resp.json.return_value = {}
            return resp

        def fake_requests_get(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if "/api/email/7001" in url:
                resp.json.return_value = {
                    "data": {"items": [{"id": 9101, "sender_name": "Facebook", "subject": "FB-684219 là mã xác nhận của bạn"}]}
                }
            elif "/api/message/9101" in url:
                resp.json.return_value = {
                    "data": {"body": "Confirm at https://www.facebook.com/confirmemail.php?c=61588990011223"}
                }
            else:
                resp.json.return_value = {}
            return resp

        with patch("reg_and_khang.requests.post", side_effect=fake_requests_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_requests_get):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5555",
                    proxy_idx=0,
                    pwd_mode="random",
                    mail_source="freemail",
                    mail_domain="tempmail.id.vn",
                    appeal=True,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=15.0,
                    post_otp_watch_sec=4.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        lines = [l.strip() for l in self.acc_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(lines), 1)
        cols = lines[0].split("|")
        self.assertEqual(len(cols), 10)
        self.assertEqual(cols[0], "61588990011223")
        self.assertEqual(cols[2], "minhanh1996@tempmail.id.vn")
        self.assertLess(sim_dev.dp_year, 2000)
        self.assertEqual(cols[4], "1996-08-15")
        self.assertEqual(cols[5], "OTP:684219")
        self.assertEqual(cols[6], "LIVE")
        self.assertEqual(cols[9], "N/A - LIVE")

        # Verify step screenshots & log generated
        self.assertGreaterEqual(len(sim_dev.rendered_screenshots), 12)
        for shot in sim_dev.rendered_screenshots:
            self.assertTrue(shot.exists() and shot.stat().st_size > 1000)

        # Verify check_live_uid preserves 10 columns & CheckLiveMainWindow renders it cleanly
        fake_graph = MagicMock()
        fake_graph.headers = {"Location": "https://scontent.fhan.fbcdn.net/v/avatar.jpg"}
        with patch.object(check_live_uid, "ACC_FILE", self.acc_file), \
             patch("check_live_uid.requests.get", return_value=fake_graph):
            check_live_uid.main()
        updated_cols = self.acc_file.read_text(encoding="utf-8").strip().split("|")
        self.assertEqual(len(updated_cols), 10)
        self.assertEqual(updated_cols[9], "N/A - LIVE")

        app = QApplication.instance() or QApplication([])
        with patch.object(check_live_gui, "ACC_FILE", self.acc_file), \
             patch.object(check_live_gui, "PROXIES_FILE", self.proxies_file), \
             patch.object(check_live_gui, "HOTMAIL_FILE", self.hotmail_file), \
             patch.object(check_live_gui, "OUTPUT_DIR", self.outputs):
            win = check_live_gui.CheckLiveMainWindow()
            win.file_watch_timer.stop()
            self.assertEqual(len(win.all_accounts), 1)
            self.assertEqual(win.lbl_stat_live.text(), "1")
            gui_shot = sim_dev.out_dir / "gui_e2e_live_table.png"
            win.resize(1280, 760)
            win.grab().save(str(gui_shot))
            self.assertTrue(gui_shot.exists() and gui_shot.stat().st_size > 1000)
            win.close()

    def test_e2e_02_bounce_weak_pwd_hotmail_and_282_appeal(self):
        # Test dirty Excel/shop line with duplicate tab-separated email and omitted client_id
        self.hotmail_file.write_text(
            "hotuser@hotmail.com\thotuser@hotmail.com|MailPass|MOCK_REFRESH_TOK\n", encoding="utf-8"
        )
        sim_dev = SimulatedAndroidDevice("02_bounce_weakpwd_282", mode="appeal_282")

        def fake_hotmail_post(url, *args, **kwargs):
            r = MagicMock()
            r.json.return_value = {"access_token": "MOCK_ACCESS_TOKEN"}
            return r

        def fake_hotmail_get(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "value": [
                    {
                        "from": {"emailAddress": {"address": "registration@facebookmail.com"}},
                        "subject": "FB-519204 is your confirmation code",
                        "bodyPreview": "Your code is 519204",
                        "body": {"content": "https://www.facebook.com/?c=61577700011223"},
                    }
                ]
            }
            return r

        with patch("hotmail_otp.requests.post", side_effect=fake_hotmail_post), \
             patch("hotmail_otp.requests.get", side_effect=fake_hotmail_get):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5557",
                    proxy_idx=1,
                    pwd_mode="custom",
                    custom_pwd="123456",
                    mail_source="hotmail",
                    appeal=True,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=15.0,
                    otp_timeout_sec=5,
                    post_otp_watch_sec=4.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        self.assertTrue(sim_dev.bounced_once)
        self.assertTrue(sim_dev.weak_pwd_rejected_once)
        cols = self.acc_file.read_text(encoding="utf-8").strip().split("|")
        self.assertEqual(len(cols), 10)
        self.assertNotEqual(cols[1], "123456")  # Weak password regenerated (Bug 1C fix)
        self.assertEqual(cols[2], "hotuser@hotmail.com")
        self.assertEqual(cols[4], "1996-08-15")
        self.assertEqual(cols[5], "OTP:519204")
        self.assertEqual(cols[6], "DIE")
        self.assertEqual(cols[9], "ĐÃ KHÁNG")
        # Confirm hotmail stock was popped
        self.assertEqual(self.hotmail_file.read_text(encoding="utf-8").strip(), "")

    def test_e2e_03_splash_hang_triggers_35s_restart_and_55s_vpn_recovery(self):
        sim_dev = SimulatedAndroidDevice("03_splash_hang_watchdog", mode="splash_hang")

        def fake_tm_post(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"success": True, "data": {"email": "watchdog@tempmail.id.vn", "id": 7003}}
            return r

        def fake_tm_get(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "data": {"items": [{"id": 9103, "sender_name": "Facebook", "subject": "FB-334455 là mã xác nhận"}]}
            }
            return r

        with patch("reg_and_khang.requests.post", side_effect=fake_tm_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_tm_get):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5555",
                    proxy_idx=0,
                    mail_source="freemail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=10.0,
                    splash_restart_sec=0.18,
                    vpn_recover_sec=0.42,
                    otp_timeout_sec=4,
                    post_otp_watch_sec=2.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        self.assertGreaterEqual(sim_dev.fb_restart_count, 2)
        self.assertEqual(sim_dev.postern_vpn_recoveries, 1)

    def test_e2e_04_spam_limit_popup_rotates_proxy_and_recovers(self):
        sim_dev = SimulatedAndroidDevice("04_spam_limit_recovery", mode="spam_limit")
        sim_dev.show_smartlock = False
        sim_dev.show_lang_popup = False

        def fake_tm_post(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"success": True, "data": {"email": "spamok@tempmail.id.vn", "id": 7004}}
            return r

        def fake_tm_get(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "data": {"items": [{"id": 9104, "sender_name": "Facebook", "subject": "FB-998877 là mã xác nhận"}]}
            }
            return r

        with patch("reg_and_khang.requests.post", side_effect=fake_tm_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_tm_get), \
             patch("reg_and_khang.rotate_proxy_and_update_postern", side_effect=lambda *a, **k: setattr(sim_dev, "proxy_rotations", sim_dev.proxy_rotations + 1) or "14.169.24.3"):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5555",
                    proxy_idx=0,
                    mail_source="freemail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=10.0,
                    post_otp_watch_sec=2.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        self.assertTrue(sim_dev.spam_injected_once)
        self.assertEqual(sim_dev.proxy_rotations, 2)
        self.assertGreaterEqual(sim_dev.android_id_resets, 1)

    def test_e2e_05_timeouts_and_error_states(self):
        # A. VM offline boot timeout (Tab 2 = 127.0.0.1:5557)
        offline_proc = MagicMock()
        offline_proc.stdout = ""
        real_sleep = time.sleep
        with patch("reg_and_khang.subprocess.run", return_value=offline_proc), \
             patch("reg_and_khang.time.sleep", side_effect=lambda _: real_sleep(0.02)):
            res_offline = reg_and_khang.run_single_reg_and_appeal(
                device_id="127.0.0.1:5557", max_device_wait_sec=0.1
            )
        self.assertFalse(res_offline)

        # B. Missing Hotmail stock & missing Tempmail token fail fast
        res_no_hot = self._run_with_harness(
            SimulatedAndroidDevice("05b_no_hotmail", mode="live"),
            lambda: reg_and_khang.run_single_reg_and_appeal(mail_source="hotmail", max_device_wait_sec=1.0),
        )
        self.assertFalse(res_no_hot)

        self.settings_file.write_text(json.dumps({"OMO_API_KEY": "MOCK"}), encoding="utf-8")
        res_no_tm = self._run_with_harness(
            SimulatedAndroidDevice("05c_no_tempmail_token", mode="live"),
            lambda: reg_and_khang.run_single_reg_and_appeal(mail_source="freemail", max_device_wait_sec=1.0),
        )
        self.assertFalse(res_no_tm)
        self.settings_file.write_text(
            json.dumps({"TEMPMAIL_TOKEN": "MOCK_TM_TOKEN", "OMO_API_KEY": "MOCK_OMO_KEY"}), encoding="utf-8"
        )

        # C. Meta account rejection dialog
        sim_rej = SimulatedAndroidDevice("05d_meta_reject", mode="meta_reject")
        sim_rej.show_smartlock = False
        sim_rej.show_lang_popup = False
        post_ok = MagicMock()
        post_ok.status_code = 200
        post_ok.json.return_value = {"success": True, "data": {"email": "rej@tempmail.id.vn", "id": 7005}}
        with patch("reg_and_khang.requests.post", return_value=post_ok):
            res_rej = self._run_with_harness(
                sim_rej,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    mail_source="freemail", max_device_wait_sec=1.0, reg_timeout_sec=10.0
                ),
            )
        self.assertFalse(res_rej)
        self.assertEqual(sim_rej.state, "meta_reject")
        self.assertFalse(self.acc_file.exists())

        # D. OTP polling timeout
        sim_otp = SimulatedAndroidDevice("05e_otp_timeout", mode="live")
        sim_otp.show_smartlock = False
        sim_otp.show_lang_popup = False
        get_empty = MagicMock()
        get_empty.status_code = 200
        get_empty.json.return_value = {"data": {"items": []}}
        with patch("reg_and_khang.requests.post", return_value=post_ok), \
             patch("reg_and_khang.requests.get", return_value=get_empty):
            res_otp = self._run_with_harness(
                sim_otp,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    mail_source="freemail", max_device_wait_sec=1.0, reg_timeout_sec=10.0, otp_timeout_sec=0.15
                ),
            )
        self.assertFalse(res_otp)
        self.assertEqual(sim_otp.state, "otp")
        self.assertFalse(self.acc_file.exists())

        # E. Form stall hitting reg_timeout_sec deadline
        sim_stall = SimulatedAndroidDevice("05f_form_stall_timeout", mode="stall_name")
        sim_stall.show_smartlock = False
        sim_stall.show_lang_popup = False
        with patch("reg_and_khang.requests.post", return_value=post_ok):
            res_stall = self._run_with_harness(
                sim_stall,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    mail_source="freemail", max_device_wait_sec=1.0, reg_timeout_sec=0.45
                ),
            )
        self.assertFalse(res_stall)
        self.assertFalse(self.acc_file.exists())

        # Verify GUI redaction of secrets (safe_proxy_display)
        self.assertEqual(check_live_gui.safe_proxy_display("kiot:SECRET_KEY_VALUE"), "kiot:***")
        self.assertNotIn("SECRET_PWD", check_live_gui.safe_proxy_display("socks5://p.webshare.io:1080:u:SECRET_PWD"))

        # F. reg_ig_to_fb form timeout must return False and NOT write fake LIVE (INSTAGRAM)
        sim_ig = SimulatedAndroidDevice("05g_ig_form_timeout", mode="ig_timeout")
        with patch("reg_ig_to_fb.wait_for_otp_and_uid", return_value=("445566", "NO_UID")), \
             patch("reg_ig_to_fb.create_tempmail_account", return_value={"source": "tempmail", "email": "ig_t@tempmail.id.vn", "id": 1, "token": "T"}):
            res_ig = self._run_with_harness(
                sim_ig,
                lambda: reg_ig_to_fb.run_single_reg_ig_to_fb(
                    device_id="127.0.0.1:5557", proxy_idx=None, mail_source="freemail"
                ),
            )
        self.assertFalse(res_ig)
        self.assertEqual(sim_ig.state, "ig_signup_info_stuck")
        self.assertFalse(self.acc_file.exists())

    def test_e2e_06_english_bloks_otp_recovery_and_email_popup_no_false_positive(self):
        # 1. Verify 'Nhập địa chỉ email hợp lệ' during signup does NOT trigger 'Sai thông tin đăng nhập'
        fake_d = MagicMock()
        fake_d.side_effect = lambda **kw: MagicMock(exists=False)
        fake_d.dump_hierarchy.return_value = (
            "<hierarchy>"
            "<node text='Email của bạn là gì?' />"
            "<node text='Nhập địa chỉ email hợp lệ' />"
            "</hierarchy>"
        )
        self.assertFalse(khang_282.handle_save_login_and_popups(fake_d))
        fake_d.click.assert_not_called()
        fake_d.press.assert_not_called()

        # 2. Verify English Bloks OTP screen + launcher bounce while polling Tempmail recovers, types 48868, and transitions
        sim_dev = SimulatedAndroidDevice("06_english_bloks_otp_recovery", mode="english_otp_bounce")
        sim_dev.show_smartlock = False
        sim_dev.show_lang_popup = False

        def fake_tm_post(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"success": True, "data": {"email": "nhung54276@tempmail.id.vn", "id": 7006}}
            return r

        def fake_tm_get(url, *args, **kwargs):
            # Simulate FB Lite dropping behind launcher while waiting for email OTP
            sim_dev.current_pkg = "com.ldmnq.launcher3"
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "data": {"items": [{"id": 9106, "sender_name": "Facebook", "subject": "48868 is your Facebook confirmation code"}]}
            }
            return r

        with patch("reg_and_khang.requests.post", side_effect=fake_tm_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_tm_get), \
             patch("reg_fb_lite.time.sleep", side_effect=lambda _: None):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5557",
                    proxy_idx=1,
                    mail_source="freemail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=15.0,
                    otp_timeout_sec=5,
                    post_otp_watch_sec=2.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        self.assertEqual(sim_dev.inputs.get("otp"), "48868")
        self.assertEqual(sim_dev.current_pkg, "com.facebook.lite")
        self.assertTrue(self.acc_file.exists())
        cols = self.acc_file.read_text(encoding="utf-8").splitlines()[-1].split("|")
        self.assertEqual(cols[5], "OTP:48868")
        self.assertEqual(cols[6], "LIVE")

        # 3. If OTP screen never transitions away, reg must return False (NEVER save fake LIVE)
        self.acc_file.unlink()
        sim_stuck = SimulatedAndroidDevice("06b_otp_stuck", mode="otp_stuck")
        sim_stuck.show_smartlock = False
        sim_stuck.show_lang_popup = False
        with patch("reg_and_khang.requests.post", side_effect=fake_tm_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_tm_get), \
             patch("reg_fb_lite.time.sleep", side_effect=lambda _: None):
            ok_stuck = self._run_with_harness(
                sim_stuck,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5557",
                    proxy_idx=1,
                    mail_source="freemail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=15.0,
                    otp_timeout_sec=5,
                    post_otp_watch_sec=1.0,
                    post_otp_initial_delay=0.05,
                ),
            )
        self.assertFalse(ok_stuck)
        self.assertFalse(self.acc_file.exists())

    def test_e2e_07_rejected_email_retries_then_swaps_to_clean_mail(self):
        self.hotmail_file.write_text(
            "badfirst@hotmail.com|MailPass|MOCK_RT_BAD|0000000040170455\n"
            "goodsecond@hotmail.com\tgoodsecond@hotmail.com|MailPass|MOCK_RT_GOOD\n",
            encoding="utf-8",
        )
        sim_dev = SimulatedAndroidDevice("07_rejected_email_swap", mode="reject_first_email")
        sim_dev.show_smartlock = False
        sim_dev.show_lang_popup = False

        def fake_hotmail_post(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"access_token": "MOCK_GRAPH_ACCESS"}
            return r

        def fake_hotmail_get(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "value": [
                    {
                        "from": {"emailAddress": {"address": "registration@facebookmail.com"}},
                        "subject": "55112 is your Facebook confirmation code",
                        "bodyPreview": "Your code is 55112",
                        "body": {"content": "https://www.facebook.com/?c=61577700099887"},
                    }
                ]
            }
            return r

        with patch("hotmail_otp.requests.post", side_effect=fake_hotmail_post), \
             patch("hotmail_otp.requests.get", side_effect=fake_hotmail_get):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5555",
                    proxy_idx=0,
                    mail_source="hotmail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=18.0,
                    otp_timeout_sec=5,
                    post_otp_watch_sec=2.0,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        cols = self.acc_file.read_text(encoding="utf-8").splitlines()[-1].split("|")
        self.assertEqual(cols[2], "goodsecond@hotmail.com")
        self.assertEqual(cols[5], "OTP:55112")
        self.assertEqual(cols[6], "LIVE")
        self.assertEqual(self.hotmail_file.read_text(encoding="utf-8").strip(), "")

    def test_e2e_08_datepicker_open_retry_and_post_otp_non_feed_marked_die_chua_khang(self):
        sim_dev = SimulatedAndroidDevice("08_datepicker_retry_and_die_status", mode="datepicker_retry_and_die_watch")
        sim_dev.show_smartlock = False
        sim_dev.show_lang_popup = False
        sim_dev.show_save_login_post_otp = False

        def fake_tm_post(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {"success": True, "data": {"email": "bdaycheck@tempmail.id.vn", "id": 7008}}
            return r

        def fake_tm_get(url, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            r.json.return_value = {
                "data": {"items": [{"id": 9108, "sender_name": "Facebook", "subject": "FB-77889 là mã xác nhận"}]}
            }
            return r

        with patch("reg_and_khang.requests.post", side_effect=fake_tm_post), \
             patch("reg_and_khang.requests.get", side_effect=fake_tm_get), \
             patch("reg_and_khang.check_uid_live", return_value="DIE"):
            ok = self._run_with_harness(
                sim_dev,
                lambda: reg_and_khang.run_single_reg_and_appeal(
                    device_id="127.0.0.1:5555",
                    proxy_idx=0,
                    mail_source="freemail",
                    appeal=False,
                    max_device_wait_sec=2.0,
                    reg_timeout_sec=15.0,
                    otp_timeout_sec=5,
                    post_otp_watch_sec=0.3,
                    post_otp_initial_delay=0.05,
                ),
            )

        self.assertTrue(ok)
        self.assertGreaterEqual(sim_dev.bday_tap_attempts, 3)
        self.assertLess(sim_dev.dp_year, 2000)
        cols = self.acc_file.read_text(encoding="utf-8").splitlines()[-1].split("|")
        self.assertEqual(cols[4], "1996-08-15")
        self.assertNotEqual(cols[4], "2026-12-17")
        self.assertEqual(cols[6], "DIE")
        self.assertEqual(cols[9], "CHƯA KHÁNG")


if __name__ == "__main__":
    unittest.main()
