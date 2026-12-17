# -*- coding: utf-8 -*-
"""
Module đọc mã OTP Facebook tự động từ tài khoản Hotmail/Outlook qua OAuth2 (Graph API & IMAP XOAUTH2).
Hỗ trợ định dạng chuẩn: email|password|refresh_token|client_id
"""

import base64
import email
from email.header import decode_header
import imaplib
from pathlib import Path
import re
import time
import requests


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_HEX16_RE = re.compile(r"^[0-9a-fA-F]{16}$")


def extract_clean_email(text: str) -> str:
    """Trích xuất địa chỉ email sạch đầu tiên, loại bỏ hoàn toàn dấu tab/khoảng trắng thừa."""
    if not text:
        return ""
    m = _EMAIL_RE.search(str(text).strip())
    return m.group(0).strip() if m else ""


def _is_placeholder_email(email_addr: str) -> bool:
    low = (email_addr or "").strip().lower()
    return (
        not low
        or low.endswith(".invalid")
        or low.startswith("mau_demo_")
        or low in ("cuongfb2001@hotmail.com", "ten@vidu.com")
    )


def _split_hotmail_raw_tokens(s: str) -> list[str]:
    """Tách linh hoạt các kiểu định dạng shop: |, Tab, ;, , hoặc : (nếu chỉ dùng dấu hai chấm)."""
    if any(sep in s for sep in ("|", "\t", ";", ",")):
        return [p.strip() for p in re.split(r"[\t|;,]+", s) if p.strip()]
    if "://" not in s and s.count(":") >= 2 and "@" in s.split(":", 1)[0]:
        return [p.strip() for p in s.split(":") if p.strip()]
    return [s]


def parse_hotmail_line(raw_line: str, default_client_id: str = "0000000040170455") -> dict | None:
    """
    Chuẩn hóa một dòng Hotmail từ nhiều định dạng nhập khác nhau:
    - email|password|refresh_token|client_id
    - email\\temail|password|refresh_token|client_id (copy từ Excel/shop bị trùng cột mail + Tab)
    - email;password;refresh_token / CSV / email:password:refresh_token / Excel sai thứ tự cột Token & Client ID
    """
    s = (raw_line or "").strip()
    if not s or s.startswith("#"):
        return None

    parts = _split_hotmail_raw_tokens(s)
    if not parts:
        return None

    # Nếu cột đầu bị dính nhiều cột phân cách bởi khoảng trắng (vd: "1 a@hotmail.com" hoặc "a@hotmail.com  a@hotmail.com")
    if " " in parts[0]:
        head_tokens = [t.strip() for t in parts[0].split() if t.strip()]
        if len(head_tokens) >= 2 and (_EMAIL_RE.search(head_tokens[0]) or _EMAIL_RE.search(head_tokens[1])):
            parts = head_tokens + parts[1:]

    # Bỏ STT ở đầu nếu có (vd: "1|email@hotmail.com|...")
    if len(parts) >= 2 and parts[0].isdigit() and _EMAIL_RE.search(parts[1]):
        parts = parts[1:]

    email_addr = extract_clean_email(parts[0])
    if not email_addr:
        for idx, tok in enumerate(parts):
            found = extract_clean_email(tok)
            if found:
                email_addr = found
                parts = [tok] + parts[idx + 1 :]
                break
    if not email_addr or _is_placeholder_email(email_addr):
        return None

    # Loại bỏ các cột email bị lặp ngay phía sau cột email đầu tiên
    while len(parts) >= 2:
        dup_email = extract_clean_email(parts[1])
        if dup_email and dup_email.lower() == email_addr.lower() and parts[1].strip().lower() == email_addr.lower():
            parts.pop(1)
        else:
            break

    rem = [p.strip() for p in parts[1:] if p.strip()]
    password = ""
    refresh_token = ""
    client_id = ""

    # Nhận diện thông minh nếu file Excel bị đảo cột refresh_token / client_id / password
    token_idx = next(
        (i for i, tok in enumerate(rem) if tok.startswith(("M.", "0.A", "Ew")) or len(tok) >= 45),
        None,
    )
    if token_idx is not None:
        refresh_token = rem[token_idx]
        leftovers = []
        for i, tok in enumerate(rem):
            if i == token_idx:
                continue
            if not client_id and (_UUID_RE.match(tok) or _HEX16_RE.match(tok)):
                client_id = tok
            else:
                leftovers.append(tok)
        if leftovers:
            password = leftovers[0]
        if not client_id and len(leftovers) >= 2:
            client_id = leftovers[1]
        if not client_id:
            client_id = default_client_id
    else:
        password = rem[0] if len(rem) >= 1 else ""
        refresh_token = rem[1] if len(rem) >= 2 else ""
        client_id = rem[2] if len(rem) >= 3 and rem[2] else default_client_id

    normalized = f"{email_addr}|{password}|{refresh_token}|{client_id}"
    return {
        "email": email_addr,
        "password": password,
        "refresh_token": refresh_token,
        "client_id": client_id,
        "normalized": normalized,
    }


def normalize_hotmail_line(raw_line: str, default_client_id: str = "0000000040170455") -> str:
    """Chuẩn hóa một dòng Hotmail về dạng chuẩn email|password|refresh_token|client_id."""
    parsed = parse_hotmail_line(raw_line, default_client_id=default_client_id)
    return parsed["normalized"] if parsed else ""


def sanitize_hotmail_file(file_path: Path) -> tuple[int, int]:
    """Chuẩn hóa và khử trùng email trong hotmail_list.txt ngay tại chỗ -> (số dòng hợp lệ, số dòng đã sửa)."""
    p = Path(file_path)
    if not p.exists():
        return 0, 0
    raw_lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    clean_lines: list[str] = []
    seen: set[str] = set()
    modified = 0
    for raw in raw_lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        norm = normalize_hotmail_line(s)
        if not norm:
            modified += 1
            continue
        em_key = norm.split("|", 1)[0].lower()
        if norm != s:
            modified += 1
        if em_key in seen:
            modified += 1
            continue
        seen.add(em_key)
        clean_lines.append(norm)
    p.write_text("\n".join(clean_lines) + ("\n" if clean_lines else ""), encoding="utf-8")
    return len(clean_lines), modified


def write_hotmail_template(dest_path: Path) -> Path:
    """Tạo file mẫu chuẩn cố định (.xlsx hoặc .txt) để người dùng điền/copy từ shop rồi Import lại."""
    p = Path(dest_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix.lower() == ".xlsx":
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Mau_Import_Hotmail"

        headers = [
            "Email Hotmail/Outlook",
            "Mật Khẩu Mail",
            "Refresh Token (OAuth2)",
            "Client ID (Tùy chọn)",
        ]
        ws.append(headers)
        ws.append([
            "mau_demo_xoa_dong_nay@example.invalid",
            "MatKhauMail123",
            "M.C531_BAY.0.U.-TokenMauOAuth2ThayTheBangTokenThat...",
            "0000000040170455",
        ])

        header_fill = PatternFill(start_color="4C1D95", end_color="4C1D95", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        demo_font = Font(color="64748B", italic=True, size=10)
        thin_border = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )
        for col_idx in range(1, 5):
            c_hdr = ws.cell(row=1, column=col_idx)
            c_hdr.fill = header_fill
            c_hdr.font = header_font
            c_hdr.alignment = Alignment(horizontal="center", vertical="center")
            c_hdr.border = thin_border

            c_demo = ws.cell(row=2, column=col_idx)
            c_demo.font = demo_font
            c_demo.border = thin_border

        ws.freeze_panes = "A2"
        for col_letter, width in [("A", 36), ("B", 20), ("C", 54), ("D", 38)]:
            ws.column_dimensions[col_letter].width = width
        try:
            wb.save(str(p))
        finally:
            wb.close()
    else:
        txt_content = (
            "# FILE MAU IMPORT HOTMAIL OAUTH2 CHUAN - FACEAUTOVN\n"
            "# Dinh dang chuan: email|password|refresh_token|client_id\n"
            "# Luu y: Co the bo trong client_id (tool tu dien 0000000040170455), hoac dan file tu shop dinh dang ; , Tab deu duoc.\n"
            "# Xoa hoac giu dong vi du @example.invalid ben duoi (tool tu dong bo qua khi Import):\n"
            "mau_demo_xoa_dong_nay@example.invalid|MatKhauMail123|M.C531_BAY.0.U.-TokenMau...|0000000040170455\n"
        )
        p.write_text(txt_content, encoding="utf-8")
    return p


def _read_text_with_fallback(file_path: Path) -> str:
    raw_bytes = Path(file_path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "utf-16", "cp1258", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="ignore")


def load_hotmail_records_from_file(file_path: Path) -> tuple[list[str], int]:
    """Đọc & chuẩn hóa danh sách Hotmail từ file .xlsx / .txt / .csv / .tsv -> (normalized_lines, skipped_invalid)."""
    p = Path(file_path)
    if not p.exists():
        return [], 0

    raw_rows: list[str] = []
    if p.suffix.lower() == ".xlsx":
        import openpyxl

        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                    if cells:
                        raw_rows.append("|".join(cells))
        finally:
            wb.close()
    else:
        raw_rows = [ln.strip() for ln in _read_text_with_fallback(p).splitlines() if ln.strip()]

    results: list[str] = []
    seen: set[str] = set()
    skipped_invalid = 0
    for idx, raw in enumerate(raw_rows):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        # Bỏ qua dòng tiêu đề Excel/CSV hoặc dòng demo của template không phải dữ liệu thật
        if ".invalid" in low or "mau_demo_" in low:
            continue
        if idx == 0 and "@" not in s and any(h in low for h in ("email", "hotmail", "password", "refresh_token", "client_id", "tài khoản")):
            continue
        if "@" not in s and any(h in low for h in ("email hotmail", "mật khẩu mail", "refresh token")):
            continue

        norm = normalize_hotmail_line(s)
        if not norm:
            skipped_invalid += 1
            continue
        em_key = norm.split("|", 1)[0].lower()
        if em_key in seen:
            continue
        seen.add(em_key)
        results.append(norm)
    return results, skipped_invalid


def merge_hotmail_lines(existing_lines: list[str], incoming_lines: list[str]) -> tuple[list[str], int, int]:
    """Gộp danh sách mới vào kho hiện tại (chuẩn hóa & khử trùng theo email) -> (merged, added_new, skipped_dup)."""
    merged: list[str] = []
    seen: set[str] = set()
    for raw in existing_lines:
        norm = normalize_hotmail_line(raw) or raw.strip()
        if not norm:
            continue
        em_key = norm.split("|", 1)[0].strip().lower()
        if em_key not in seen:
            seen.add(em_key)
            merged.append(norm)

    added = 0
    dup = 0
    for raw in incoming_lines:
        norm = normalize_hotmail_line(raw)
        if not norm:
            continue
        em_key = norm.split("|", 1)[0].strip().lower()
        if em_key in seen:
            dup += 1
            continue
        seen.add(em_key)
        merged.append(norm)
        added += 1
    return merged, added, dup


class HotmailOTPReader:
    def __init__(self, email_addr: str, refresh_token: str, client_id: str):
        self.email_addr = email_addr.strip()
        self.refresh_token = refresh_token.strip()
        self.client_id = client_id.strip()
        self.token_url = "https://login.microsoftonline.com/common/oauth2/v2.0/token"

    def get_access_token(self) -> str:
        """Đổi refresh_token lấy access_token mới từ Microsoft."""
        payload = {
            "client_id": self.client_id,
            "refresh_token": self.refresh_token,
            "grant_type": "refresh_token",
        }
        resp = requests.post(self.token_url, data=payload, timeout=15)
        data = resp.json()
        if "access_token" not in data:
            raise RuntimeError(
                f"Lỗi lấy access_token cho {self.email_addr}: {data.get('error_description', data)}"
            )
        return data["access_token"]

    @staticmethod
    def _decode_str(header_val: str) -> str:
        if not header_val:
            return ""
        decoded_parts = decode_header(header_val)
        result = []
        for content, enc in decoded_parts:
            if isinstance(content, bytes):
                result.append(content.decode(enc or "utf-8", errors="ignore"))
            else:
                result.append(str(content))
        return "".join(result)

    @staticmethod
    def _extract_fb_otp(text: str) -> str | None:
        """Bóc tách mã OTP Facebook (5 đến 8 chữ số)."""
        if not text:
            return None
        match = re.search(r"(?:FB-|\b)(\d{5,8})\b", text)
        return match.group(1) if match else None

    def fetch_otp_via_graph(self, access_token: str) -> str | None:
        """Thử đọc OTP qua Microsoft Graph API (quét cả Inbox và Junk Email)."""
        headers = {"Authorization": f"Bearer {access_token}"}
        urls = [
            "https://graph.microsoft.com/v1.0/me/messages?$top=10&$select=subject,from,bodyPreview,body",
            "https://graph.microsoft.com/v1.0/me/mailFolders/junkemail/messages?$top=10&$select=subject,from,bodyPreview,body",
        ]
        for url in urls:
            try:
                resp = requests.get(url, headers=headers, timeout=12)
                if resp.status_code != 200:
                    continue
                items = resp.json().get("value", [])
                for item in items:
                    sender = (
                        item.get("from", {})
                        .get("emailAddress", {})
                        .get("address", "")
                        .lower()
                    )
                    subject = item.get("subject", "") or ""
                    preview = item.get("bodyPreview", "") or ""
                    body_content = (item.get("body") or {}).get("content", "") or ""
                    full_text = subject + " " + preview + " " + body_content
                    if (
                        "facebook" in sender
                        or "facebook" in subject.lower()
                        or "instagram" in sender
                        or "instagram" in subject.lower()
                    ):
                        # Tìm UID
                        m = re.search(r"(?:id=|uid=|c=)(615\d{10,12}|1000\d{9,12})\b", full_text)
                        if not m:
                            m = re.search(r"\b(615\d{11,12}|1000\d{10,12})\b", full_text)
                        if m:
                            self.last_uid = m.group(1)

                        otp = self._extract_fb_otp(subject) or self._extract_fb_otp(preview) or self._extract_fb_otp(body_content)
                        if otp:
                            return otp
            except Exception:
                pass
        return None

    def fetch_otp_via_imap(self, access_token: str) -> str | None:
        """Đọc OTP qua IMAP XOAUTH2 (Quét cả INBOX và Junk)."""
        auth_str = f"user={self.email_addr}\x01auth=Bearer {access_token}\x01\x01"
        mail = imaplib.IMAP4_SSL("outlook.office365.com", 993)
        try:
            mail.authenticate("XOAUTH2", lambda _: auth_str.encode("utf-8"))

            for folder in ["INBOX", "Junk"]:
                status, _ = mail.select(folder, readonly=True)
                if status != "OK":
                    continue

                status, messages = mail.search(None, "ALL")
                if status != "OK" or not messages[0]:
                    continue

                mail_ids = messages[0].split()
                for m_id in reversed(mail_ids[-5:]):
                    _, msg_data = mail.fetch(m_id, "(RFC822)")
                    for part in msg_data:
                        if isinstance(part, tuple):
                            msg = email.message_from_bytes(part[1])
                            sender = self._decode_str(msg.get("From", "")).lower()
                            subject = self._decode_str(msg.get("Subject", ""))

                            if (
                    "facebook" in sender
                    or "facebook" in subject.lower()
                    or "instagram" in sender
                    or "instagram" in subject.lower()
                ):
                                otp = self._extract_fb_otp(subject)
                                if otp:
                                    return otp

                                body = ""
                                if msg.is_multipart():
                                    for sub in msg.walk():
                                        if sub.get_content_type() in ["text/plain", "text/html"]:
                                            payload = sub.get_payload(decode=True)
                                            if payload:
                                                body += payload.decode("utf-8", errors="ignore")
                                else:
                                    payload = msg.get_payload(decode=True)
                                    if payload:
                                        body = payload.decode("utf-8", errors="ignore")

                                otp = self._extract_fb_otp(body)
                                if otp:
                                    return otp
            return None
        finally:
            try:
                mail.logout()
            except Exception:
                pass

    def wait_for_facebook_otp(self, timeout: int = 180, poll_interval: int = 5) -> str | None:
        """Chờ và lấy mã OTP Facebook trong khoảng thời gian timeout."""
        access_token = self.get_access_token()
        start_time = time.time()

        while time.time() - start_time < timeout:
            # 1. Thử đọc nhanh qua Graph API
            otp = self.fetch_otp_via_graph(access_token)
            if otp:
                return otp

            # 2. Đọc qua IMAP XOAUTH2 (INBOX + Junk) nếu Graph chưa có
            try:
                otp = self.fetch_otp_via_imap(access_token)
                if otp:
                    return otp
            except Exception:
                pass

            time.sleep(poll_interval)

        return None

    def fetch_uid_from_welcome_email(self, access_token: str | None = None) -> str | None:
        """Trích xuất UID Facebook từ thư chào mừng/xác nhận gửi về Hotmail."""
        try:
            if not access_token:
                access_token = self.get_access_token()
            headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
            res = requests.get("https://graph.microsoft.com/v1.0/me/messages?$top=10", headers=headers, timeout=12)
            if res.status_code == 200:
                for msg in res.json().get("value", []):
                    body = (msg.get("body") or {}).get("content", "")
                    prev = msg.get("bodyPreview", "")
                    sub = msg.get("subject", "")
                    full = sub + " " + prev + " " + body
                    m = re.search(r"[?&]u=(615\d{10,12}|1000\d{9,12})", body)
                    if not m:
                        m = re.search(r"\b(615\d{10,12}|1000\d{9,12})\b", full)
                    if m:
                        return m.group(1)
        except Exception:
            pass
        return None
