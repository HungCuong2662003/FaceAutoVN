# -*- coding: utf-8 -*-
"""Automated mock-data and PySide6 GUI functional tests for FaceAutoVN."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import check_live_gui
import khang_282
import reg_fb_lite
import test_model_gui
from decision_engine import StartupPolicy
from hotmail_otp import (
    HotmailOTPReader,
    extract_clean_email,
    load_hotmail_records_from_file,
    merge_hotmail_lines,
    normalize_hotmail_line,
    parse_hotmail_line,
    write_hotmail_template,
)
from proxy_utils import format_proxy_endpoint, mask_secret, parse_proxy_endpoint, redact_proxy_for_log, resolve_proxy_entry


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class ProxyUtilsTests(unittest.TestCase):
    def test_parse_http_and_socks5_endpoints(self):
        self.assertEqual(
            parse_proxy_endpoint("103.1.2.3:8080"),
            {"scheme": "http", "host": "103.1.2.3", "port": "8080", "user": "", "pwd": ""},
        )
        self.assertEqual(
            parse_proxy_endpoint("103.1.2.3:8080:user1:pass1"),
            {"scheme": "http", "host": "103.1.2.3", "port": "8080", "user": "user1", "pwd": "pass1"},
        )
        self.assertEqual(
            parse_proxy_endpoint("http://user2:pass2@10.0.0.1:3128"),
            {"scheme": "http", "host": "10.0.0.1", "port": "3128", "user": "user2", "pwd": "pass2"},
        )
        socks = parse_proxy_endpoint("socks5://user3:pass3@45.6.7.8:1080")
        self.assertEqual(
            socks,
            {"scheme": "socks5", "host": "45.6.7.8", "port": "1080", "user": "user3", "pwd": "pass3"},
        )
        self.assertEqual(format_proxy_endpoint(socks), "socks5://45.6.7.8:1080:user3:pass3")
        self.assertEqual(
            parse_proxy_endpoint("socks5:45.6.7.8:1080:u:p"),
            {"scheme": "socks5", "host": "45.6.7.8", "port": "1080", "user": "u", "pwd": "p"},
        )
        self.assertIsNone(parse_proxy_endpoint("kiot:SECRET_KEY_123"))
        self.assertIsNone(parse_proxy_endpoint("tm-socks5:SECRET_TM"))
        self.assertIsNone(parse_proxy_endpoint("ww:UK-123"))

    def test_resolve_rotating_providers_and_secret_masking(self):
        mock_kiot = MagicMock()
        mock_kiot.json.return_value = {"code": 0, "data": {"http": "1.2.3.4:1111", "socks5": "1.2.3.4:2222"}}
        with patch("proxy_utils.requests.get", return_value=mock_kiot):
            self.assertEqual(resolve_proxy_entry("kiot:MY_SECRET_KEY"), "1.2.3.4:1111")
            self.assertEqual(resolve_proxy_entry("kiot-socks5:MY_SECRET_KEY"), "socks5://1.2.3.4:2222")

        mock_tm = MagicMock()
        mock_tm.json.return_value = {"code": 0, "data": {"https": "5.6.7.8:3333", "socks5": "5.6.7.8:4444"}}
        with patch("proxy_utils.requests.post", return_value=mock_tm):
            self.assertEqual(resolve_proxy_entry("tm:TM_KEY"), "5.6.7.8:3333")
            self.assertEqual(resolve_proxy_entry("tm-socks5:TM_KEY"), "socks5://5.6.7.8:4444")

        mock_ww = MagicMock()
        mock_ww.json.return_value = {"data": {"proxy": "9.9.9.9:5555"}}
        with patch("proxy_utils.requests.get", return_value=mock_ww):
            self.assertEqual(resolve_proxy_entry("ww:UK-TEST"), "9.9.9.9:5555")

        mock_sl = MagicMock()
        mock_sl.json.return_value = {"data": {"proxy": "7.7.7.7:6666"}}
        with patch("proxy_utils.requests.get", return_value=mock_sl):
            self.assertEqual(resolve_proxy_entry("shoplike:SL_KEY"), "7.7.7.7:6666")

        self.assertEqual(mask_secret("error for key=ABC123", "ABC123"), "error for key=***")

    def test_sticky_auto_session_rotation(self):
        ep1 = resolve_proxy_entry("socks5://p.webshare.io:1080:user-vn-auto:pass")
        ep2 = resolve_proxy_entry("socks5://p.webshare.io:1080:user-vn-auto:pass")
        p1 = parse_proxy_endpoint(ep1)
        p2 = parse_proxy_endpoint(ep2)
        self.assertIsNotNone(p1)
        self.assertIsNotNone(p2)
        self.assertRegex(p1["user"], r"^user-vn-\d{5}$")
        self.assertRegex(p2["user"], r"^user-vn-\d{5}$")
        self.assertNotEqual(p1["user"], p2["user"])

        redacted = redact_proxy_for_log("socks5://p.webshare.io:1080:myuser-vn-12345:SUPER_SECRET_PWD")
        self.assertNotIn("SUPER_SECRET_PWD", redacted)
        self.assertIn("p.webshare.io:1080", redacted)

        di1 = resolve_proxy_entry("socks5://testlogin__cr.jp,sg,kr;sessid.auto:testpass@gw.dataimpulse.com:824")
        di2 = resolve_proxy_entry("socks5://testlogin__cr.jp,sg,kr;sessid.auto:testpass@gw.dataimpulse.com:824")
        dp1 = parse_proxy_endpoint(di1)
        dp2 = parse_proxy_endpoint(di2)
        self.assertIsNotNone(dp1)
        self.assertIsNotNone(dp2)
        self.assertEqual(dp1["scheme"], "socks5")
        self.assertEqual(dp1["port"], "824")
        self.assertRegex(dp1["user"], r"^testlogin__cr\.jp,sg,kr;sessid\.fvn[0-9a-f]{8}$")
        self.assertRegex(dp2["user"], r"^testlogin__cr\.jp,sg,kr;sessid\.fvn[0-9a-f]{8}$")
        self.assertNotEqual(dp1["user"], dp2["user"])

        di_http = resolve_proxy_entry("http://testlogin:testpass@gw.dataimpulse.com:823")
        dp_http = parse_proxy_endpoint(di_http)
        self.assertIsNotNone(dp_http)
        self.assertEqual(dp_http["scheme"], "http")
        self.assertEqual(dp_http["port"], "823")
        self.assertRegex(dp_http["user"], r"^testlogin__sessid\.fvn[0-9a-f]{8}$")

        di_redacted = redact_proxy_for_log(di1)
        self.assertNotIn("testpass", di_redacted)
        self.assertIn("gw.dataimpulse.com:824", di_redacted)


class RuntimeBugRegressionTests(unittest.TestCase):
    def test_khang282_click_first_existing_and_popups_no_nameerror(self):
        class _FakeSel:
            def __init__(self, exists_val, name):
                self.exists = exists_val
                self.name = name
                self.clicked = False

            def __bool__(self):
                # Emulate uiautomator2 UiObject truthiness being True even when exists is False
                return True

            def click(self, timeout=0.5):
                self.clicked = True

        s1 = _FakeSel(False, "first")
        s2 = _FakeSel(True, "second")
        self.assertTrue(khang_282.click_first_existing(s1, s2))
        self.assertFalse(s1.clicked)
        self.assertTrue(s2.clicked)

        fake_d = MagicMock()
        fake_d.dump_hierarchy.return_value = "<hierarchy><node text='Sai thông tin đăng nhập' /></hierarchy>"
        fake_d.side_effect = lambda **kw: _FakeSel(kw.get("text") == "Ok", str(kw))
        self.assertTrue(khang_282.handle_save_login_and_popups(fake_d))

    def test_reg_fb_lite_uid_and_per_device_proxy_resolution(self):
        mock_proc = MagicMock()
        mock_proc.stdout = b'<map><string name="USER_ID">61599887766554</string></map>'
        with patch("reg_fb_lite.subprocess.run", return_value=mock_proc):
            uid = reg_fb_lite.get_fb_lite_uid("127.0.0.1:5555", retries=1, delay=0)
        self.assertEqual(uid, "61599887766554")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proxies.txt").write_text("10.0.0.1:8080\n10.0.0.2:8080\n", encoding="utf-8")
            with patch.object(reg_fb_lite, "PROJECT_ROOT", root):
                self.assertEqual(reg_fb_lite.get_resolved_proxy("127.0.0.1:5555"), "10.0.0.1:8080")
                self.assertEqual(reg_fb_lite.get_resolved_proxy("127.0.0.1:5557"), "10.0.0.2:8080")

    def test_detect_online_ld_device_tab1_and_alias(self):
        fake_proc = MagicMock()
        fake_proc.stdout = "List of devices attached\nemulator-5556\tdevice\n127.0.0.1:5557\tdevice\n"
        with patch("check_live_gui.subprocess.run", return_value=fake_proc):
            self.assertEqual(check_live_gui.detect_online_ld_device(), "127.0.0.1:5557")


class AccountParsingAndEngineTests(unittest.TestCase):
    def test_parse_and_serialize_all_formats(self):
        # Legacy email-first 5-field format (must not raise UnboundLocalError on ig_username)
        parsed_short = check_live_gui.parse_account_line("test@tempmail.id.vn|Pass@123|OTP:12345|Nguyen Van A|01/01/1998")
        self.assertEqual(parsed_short["email"], "test@tempmail.id.vn")
        self.assertEqual(parsed_short["otp"], "12345")
        self.assertEqual(parsed_short["ig_username"], "")

        # Standard 10-field FB format + optional IG username
        line_fb_ig = "61500000000001|Pass@123|a@hotmail.com|Tran B|02/03/1995|OTP:654321|LIVE|2026-12-17 08:00:00|2026-12-17 08:05:00|N/A - LIVE|ig_tranb"
        parsed_full = check_live_gui.parse_account_line(line_fb_ig)
        self.assertEqual(parsed_full["uid"], "61500000000001")
        self.assertEqual(parsed_full["status"], "LIVE")
        self.assertEqual(check_live_gui.get_account_type(parsed_full), "FB & IG")
        self.assertIn("ig_tranb", check_live_gui.serialize_account(parsed_full))

        parsed_die_na = check_live_gui.parse_account_line(
            "61500000000009|Pass@1|e@h.com|Name|1995-01-01|OTP:12345|DIE|2026-12-17 08:00:00||N/A - LIVE"
        )
        self.assertEqual(parsed_die_na["status"], "DIE")
        self.assertEqual(parsed_die_na["appeal_status"], "CHƯA KHÁNG")

    def test_hotmail_otp_extract_and_startup_policy(self):
        self.assertEqual(HotmailOTPReader._extract_fb_otp("FB-847291 is your confirmation code"), "847291")
        self.assertEqual(HotmailOTPReader._extract_fb_otp("66981 là mã xác nhận của bạn"), "66981")

        # Duplicate tab-separated email + missing client_id must normalize cleanly
        raw_tab = "DerentisCorina380@hotmail.com\tDerentisCorina380@hotmail.com|pass123|M.C521_BL2.0.MockTok"
        p_tab = parse_hotmail_line(raw_tab)
        self.assertEqual(p_tab["email"], "DerentisCorina380@hotmail.com")
        self.assertEqual(p_tab["password"], "pass123")
        self.assertEqual(p_tab["refresh_token"], "M.C521_BL2.0.MockTok")
        self.assertEqual(p_tab["client_id"], "0000000040170455")
        self.assertEqual(
            p_tab["normalized"],
            "DerentisCorina380@hotmail.com|pass123|M.C521_BL2.0.MockTok|0000000040170455",
        )

        # Space-separated duplicate + UUID client_id + trailing tab/spaces on email
        raw_sp = "user1@hotmail.com   user1@hotmail.com|pwd!|M.C_tok|9e5f94bc-e8a4-4e73-b8be-63364c29d753"
        self.assertEqual(
            normalize_hotmail_line(raw_sp),
            "user1@hotmail.com|pwd!|M.C_tok|9e5f94bc-e8a4-4e73-b8be-63364c29d753",
        )
        self.assertEqual(extract_clean_email("test@hotmail.com \t "), "test@hotmail.com")

        # Template generation (.xlsx and .txt) & dirty Excel/CSV multi-format import
        import openpyxl

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            xlsx_p = write_hotmail_template(td_p / "Mau_Chuan.xlsx")
            txt_p = write_hotmail_template(td_p / "Mau_Chuan.txt")
            self.assertTrue(xlsx_p.exists() and txt_p.exists())

            # Append messy real shop rows into the Excel template while keeping demo row
            wb = openpyxl.load_workbook(str(xlsx_p))
            ws = wb.active
            ws.append(["shop1@hotmail.com\tshop1@hotmail.com", "pw1", "M.C531_LONG_TOKEN_" + ("A" * 35), "0000000040170455"])
            ws.append(["shop2@hotmail.com", "pw2", "9e5f94bc-e8a4-4e73-b8be-63364c29d753", "M.C531_REORDERED_" + ("B" * 35)])
            ws.append(["bad_row_no_at", "pw", "tok"])
            wb.save(str(xlsx_p))
            wb.close()

            loaded, skipped = load_hotmail_records_from_file(xlsx_p)
            self.assertEqual(skipped, 1)
            self.assertEqual(len(loaded), 2)
            self.assertTrue(loaded[0].startswith("shop1@hotmail.com|pw1|M.C531_LONG_TOKEN_"))
            self.assertTrue(loaded[1].startswith("shop2@hotmail.com|pw2|M.C531_REORDERED_"))
            self.assertTrue(loaded[1].endswith("|9e5f94bc-e8a4-4e73-b8be-63364c29d753"))

            # CSV import + dedup merge
            csv_p = td_p / "shop_dump.csv"
            csv_p.write_text(
                "email;password;refresh_token\n"
                "shop1@hotmail.com;pw1;M.C531_LONG_TOKEN_" + ("A" * 35) + "\n"
                "shop3@outlook.com;pw3;M.C531_TOK3_" + ("C" * 38) + "\n",
                encoding="utf-8",
            )
            csv_loaded, csv_skipped = load_hotmail_records_from_file(csv_p)
            self.assertEqual(csv_skipped, 0)
            merged, added, dup = merge_hotmail_lines(loaded, csv_loaded)
            self.assertEqual(added, 1)
            self.assertEqual(dup, 1)
            self.assertEqual(len(merged), 3)

        policy = StartupPolicy(min_button_confidence=0.20, required_frames=2)
        preds = {
            "button_tao_tai_khoan_moi": {"confidence": 0.90, "box": (360, 1000, 500, 80)},
            "page_dang_nhap": {"confidence": 0.85, "box": (360, 600, 700, 1000)},
        }
        self.assertIsNone(policy.observe(preds, (720, 1280), sequence=1))
        decision = policy.observe(preds, (720, 1280), sequence=2)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.target, "button_tao_tai_khoan_moi")


class MockGuiFunctionalTests(unittest.TestCase):
    def setUp(self):
        self.app = _get_qapp()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.acc_file = self.tmp / "registered_accounts.txt"
        self.proxies_file = self.tmp / "proxies.txt"
        self.hotmail_file = self.tmp / "hotmail_list.txt"
        self.output_dir = self.tmp / "outputs"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.settings_file = self.tmp / "local_settings.json"
        self.settings_file.write_text(
            json.dumps({"OMO_API_KEY": "MOCK_OMO", "TEMPMAIL_TOKEN": "MOCK_TM"}),
            encoding="utf-8",
        )

        mock_accounts = [
            "61500000000001|Pass@111|u1@tempmail.id.vn|Nguyễn An|01/01/1995|OTP:11111|LIVE|2026-12-17 08:00:00||N/A - LIVE",
            "61500000000002|Pass@222|u2@hotmail.com|Trần Bình|02/02/1996|OTP:22222|DIE|2026-12-17 08:10:00||CHƯA KHÁNG",
            "61500000000003|Pass@333|u3@tempmail.id.vn|Lê Chi|03/03/1997|OTP:33333|DIE|2026-12-17 08:20:00||KHÁNG THẤT BẠI",
            "61500000000004|Pass@444|u4@hotmail.com|Phạm Dũng|04/04/1998|OTP:44444|UNKNOWN|2026-12-17 08:30:00||SAI PASS",
            "61500000000005|Pass@555|u5@tempmail.id.vn|Hoàng Em|05/05/1999|OTP:55555|UNKNOWN|2026-12-17 08:40:00||CHƯA KHÁNG",
            "IG_mockuser6|Pass@666|u6@tempmail.id.vn|Đặng Giang|06/06/1994|OTP:66666|UNKNOWN|2026-12-17 08:50:00||CHƯA KHÁNG",
        ]
        self.acc_file.write_text("\n".join(mock_accounts) + "\n", encoding="utf-8")
        self.proxies_file.write_text("kiot:MOCK_KIOT_KEY\n103.1.2.3:8080\nsocks5://10.0.0.2:1080:u:p\n", encoding="utf-8")
        self.hotmail_file.write_text("a@hotmail.com|p1|rt1|cid1\na@hotmail.com|p1|rt1|cid1\nb@hotmail.com|p2|rt2|cid2\n", encoding="utf-8")

        self.patchers = [
            patch.object(check_live_gui, "ACC_FILE", self.acc_file),
            patch.object(check_live_gui, "PROXIES_FILE", self.proxies_file),
            patch.object(check_live_gui, "HOTMAIL_FILE", self.hotmail_file),
            patch.object(check_live_gui, "OUTPUT_DIR", self.output_dir),
            patch.object(QMessageBox, "information", return_value=QMessageBox.Ok),
            patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.tmpdir.cleanup()

    def test_main_window_buttons_filters_selection_delete_and_export(self):
        win = check_live_gui.CheckLiveMainWindow()
        win.file_watch_timer.stop()
        self.assertEqual(len(win.all_accounts), 6)
        self.assertEqual(win.lbl_stat_total.text(), "6")
        self.assertEqual(win.lbl_stat_live.text(), "1")
        self.assertEqual(win.lbl_stat_die.text(), "2")

        # Selection shortcuts
        win.select_all_filtered()
        self.assertEqual(len(win.selected_account_indices), 6)
        win.deselect_all()
        self.assertEqual(len(win.selected_account_indices), 0)

        QTest.mouseClick(win.btn_sel_unappealed, Qt.LeftButton)
        self.assertEqual(win.selected_account_indices, {1, 4, 5})
        QTest.mouseClick(win.btn_sel_failed, Qt.LeftButton)
        self.assertEqual(win.selected_account_indices, {2})
        QTest.mouseClick(win.btn_sel_both, Qt.LeftButton)
        self.assertEqual(win.selected_account_indices, {1, 2, 4, 5})
        win.select_n_accounts(2)
        self.assertEqual(len(win.selected_account_indices), 2)

        # Filters & search
        win.inp_search.setText("IG_mockuser6")
        self.assertEqual(len(win.filtered_indices), 1)
        win.reset_filters()
        self.assertEqual(len(win.filtered_indices), 6)

        win.cmb_live_status.setCurrentIndex(2)  # DIE
        self.assertEqual(len(win.filtered_indices), 2)
        win.cmb_acc_type.setCurrentIndex(2)  # IG
        self.assertEqual(len(win.filtered_indices), 0)
        win.reset_filters()

        # Pagination
        win.cmb_page_size.setCurrentText("10")
        self.assertEqual(win.total_pages(), 1)
        win.go_to_page(1)

        # Check Live mock worker flow (transitions index 1 ĐÃ KHÁNG -> 🟢 ĐÃ VỀ (LIVE) and DIE -> CHƯA KHÁNG)
        win.all_accounts[1]["appeal_status"] = "ĐÃ KHÁNG"
        win.on_check_progress(1, 1, 1, "LIVE", "2026-12-17 10:55:00")
        self.assertEqual(win.all_accounts[1]["appeal_status"], "🟢 ĐÃ VỀ (LIVE)")

        win.on_check_progress(1, 1, 0, "DIE", "2026-12-17 14:15:00")
        self.assertEqual(win.all_accounts[0]["appeal_status"], "CHƯA KHÁNG")
        win.refresh_table()
        self.assertEqual(win.table.item(0, 4).text(), "⚪ CHƯA KHÁNG")
        win.on_check_progress(1, 1, 0, "LIVE", "2026-12-17 14:15:01")

        # Copy filtered to clipboard & ImportAccountsDialog mock
        win.copy_filtered_to_clipboard()
        self.assertIn("61500000000001", QApplication.clipboard().text())

        with patch.object(check_live_gui.ImportAccountsDialog, "exec", return_value=QDialog.Accepted), \
             patch.object(check_live_gui.ImportAccountsDialog, "get_lines", return_value=["61500000000099|Pass@999|u99@tempmail.id.vn|Mock New|01/01/1995|OTP:99999|LIVE|2026-12-17 09:00:00||N/A - LIVE"]):
            win.open_import_dialog()
        self.assertEqual(len(win.all_accounts), 7)

        # Delete DIE accounts (now only index 2 is DIE) while index 4 (Hoàng Em) is selected -> remaps to index 3!
        win.selected_account_indices = {4}
        win.delete_die_accounts()
        self.assertEqual(len(win.all_accounts), 6)
        self.assertEqual(win.selected_account_indices, {3})
        self.assertEqual(win.all_accounts[3]["email"], "u5@tempmail.id.vn")

        # Delete selected accounts button
        win.selected_account_indices = {5}
        win.delete_selected_accounts()
        self.assertEqual(len(win.all_accounts), 5)

        # Verify populate_table alias works cleanly (Bug 4c fix)
        win.populate_table()

        # Export Excel using mocked QFileDialog + ExportColumnsDialog and verify openpyxl read-back
        xlsx_path = self.output_dir / "mock_export.xlsx"
        with patch.object(check_live_gui.QFileDialog, "getSaveFileName", return_value=(str(xlsx_path), "")), \
             patch.object(check_live_gui.ExportColumnsDialog, "exec", return_value=QDialog.Accepted):
            win.export_filtered_to_excel()
        self.assertTrue(xlsx_path.exists())
        self.assertGreater(xlsx_path.stat().st_size, 0)
        import openpyxl
        wb = openpyxl.load_workbook(xlsx_path)
        self.assertEqual(wb.active.max_row, 6)  # 1 header + 5 accounts
        wb.close()
        win.close()

    def test_dialogs_and_model_tester_gui(self):
        # 1. ProxyManagerDialog: preserve existing local_settings keys when saving KIOT_API_TOKEN
        with patch.object(check_live_gui.ProxyManagerDialog, "refresh_proxies"):
            dlg_px = check_live_gui.ProxyManagerDialog()
            dlg_px.settings_file = self.settings_file
            dlg_px.inp_kiot_token.setText("MOCK_KIOT_TOK")
            dlg_px.save_kiot_token()
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["OMO_API_KEY"], "MOCK_OMO")
            self.assertEqual(saved["TEMPMAIL_TOKEN"], "MOCK_TM")
            self.assertEqual(saved["KIOT_API_TOKEN"], "MOCK_KIOT_TOK")

            dlg_px.inp_new_proxies.setPlainText("ww:UK-MOCK\nshoplike:SL-MOCK")
            dlg_px.add_proxies()
            self.assertEqual(len(check_live_gui.read_proxy_lines()), 5)
            dlg_px.close()

        # 2. HotmailConfigDialog: add and dedup
        dlg_hm = check_live_gui.HotmailConfigDialog()
        self.assertEqual(dlg_hm.lbl_stock.text(), "3 NICK")
        dlg_hm.dedup_hotmails()
        self.assertEqual(dlg_hm.lbl_stock.text(), "2 NICK")
        dlg_hm.close()

        # 3. MultiTabRegDialog: tab scan, password validation, stop status update
        mock_tabs = [
            {"index": 0, "name": "LDPlayer", "port": 5555, "device_id": "127.0.0.1:5555", "emulator_id": "emulator-5554", "is_running": False}
        ]
        with patch.object(check_live_gui, "auto_fix_all_configs", create=True), \
             patch.object(check_live_gui, "scan_all_ld_tabs", return_value=mock_tabs, create=True):
            dlg_reg = check_live_gui.MultiTabRegDialog()
            self.assertEqual(dlg_reg.table.rowCount(), 1)
            dlg_reg.fill_strong_template()
            self.assertTrue(dlg_reg.rad_pwd_custom.isChecked())
            self.assertIn("ĐẠT CHUẨN", dlg_reg.lbl_pwd_policy.text())
            dlg_reg.table.item(0, 6).setText("🟢 FB Lite (Proxy #1)")
            with patch("check_live_gui.subprocess.run"):
                dlg_reg.stop_all_threads()
            self.assertEqual(dlg_reg.table.item(0, 6).text(), "⏹️ Đã dừng")
            dlg_reg.close()

        # 4. FaceAutoVNModelTester GUI instantiation + reset button
        tester = test_model_gui.FaceAutoVNModelTester()
        QTest.mouseClick(tester.reset_btn, Qt.LeftButton)
        self.assertIn("best.pt", tester.model_edit.text())
        tester.close()


if __name__ == "__main__":
    unittest.main()
