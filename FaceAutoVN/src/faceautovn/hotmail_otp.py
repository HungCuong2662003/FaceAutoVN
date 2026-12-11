# -*- coding: utf-8 -*-
"""
Module đọc mã OTP Facebook tự động từ tài khoản Hotmail/Outlook qua OAuth2 (Graph API & IMAP XOAUTH2).
Hỗ trợ định dạng chuẩn: email|password|refresh_token|client_id
"""

import base64
import email
from email.header import decode_header
import imaplib
import re
import time
import requests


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
