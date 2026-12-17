# -*- coding: utf-8 -*-
"""
Công cụ kiểm tra LIVE / DIE hàng loạt cho danh sách tài khoản trong registered_accounts.txt
Sử dụng Facebook Graph API Picture Redirect (không cần cookie/token).
"""
import sys
from datetime import datetime
from pathlib import Path
import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = Path(__file__).resolve().parent
ACC_FILE = PROJECT_ROOT / "registered_accounts.txt"


def check_uid_live(uid: str) -> str:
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
    except Exception as exc:
        return f"ERR({exc})"


def main():
    if not ACC_FILE.exists():
        print(f"Không tìm thấy file: {ACC_FILE}")
        return

    lines = [line.strip() for line in ACC_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        print("Danh sách tài khoản đang trống.")
        return

    print(f"=== KIỂM TRA LIVE/DIE ({len(lines)} TÀI KHOẢN) ===")
    live_count = 0
    die_count = 0
    updated_lines = []

    for idx, line in enumerate(lines, 1):
        parts = line.split("|")
        uid = parts[0].strip()
        email = parts[2].strip() if len(parts) > 2 else ""
        status = check_uid_live(uid)
        if status == "LIVE":
            live_count += 1
            icon = "🟢 LIVE"
        elif status == "DIE":
            die_count += 1
            icon = "🔴 DIE "
        else:
            icon = f"🟡 {status}"

        print(f"[{idx:02d}] {icon} | UID: {uid} | Email: {email} | Link: https://www.facebook.com/{uid}")
        is_standard_record = len(parts) >= 7 and (
            parts[5].strip().upper().startswith("OTP:")
            or parts[6].strip().upper() in ("LIVE", "DIE", "UNKNOWN")
        )
        if is_standard_record:
            while len(parts) < 10:
                parts.append("")
            parts[6] = status
            parts[8] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if status == "LIVE" and "ĐÃ KHÁNG" in parts[9].upper():
                parts[9] = "🟢 ĐÃ VỀ (LIVE)"
            elif status == "DIE" and (not parts[9] or "LIVE" in parts[9].upper()):
                parts[9] = "CHƯA KHÁNG"
            elif not parts[9]:
                parts[9] = "N/A - LIVE" if status == "LIVE" else "CHƯA KHÁNG"
        elif parts[-1] in ("LIVE", "DIE", "UNKNOWN"):
            parts[-1] = status
        else:
            parts.append(status)
        updated_lines.append("|".join(parts))

    ACC_FILE.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    print("=" * 55)
    print(f"Tổng kết: 🟢 LIVE: {live_count} | 🔴 DIE: {die_count} / Tổng: {len(lines)}")


if __name__ == "__main__":
    main()
