# -*- coding: utf-8 -*-
"""
HỆ THỐNG QUẢN LÝ & KHỞI CHẠY MULTI-TAB LDPLAYER LINH HOẠT (REG FB + KHÁNG 282)
- Tự động nhận diện TẤT CẢ các tab có trên máy (Tab 0, 1, 2, 3, 4, 5...)
- Cho phép người dùng tùy chọn chạy bất kỳ tab nào (VD: 0,1 hoặc 2,3 hoặc 0,1,2,3 hoặc 'all' hoặc Enter để tự động)
- Tự động khởi động máy ảo nếu tab được chọn chưa mở
- Tự động phân phối Proxy Key từ proxies.txt tương ứng cho từng tab
- Tự động kiểm tra và bật gỡ lỗi ADB (adbDebug: 1) trên tất cả các tab
- Mở từng cửa sổ Console riêng biệt (conhost.exe) chạy song song, độc lập hoàn toàn
"""

import os
import sys
import time
import json
import socket
import subprocess
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent
ROOT_DIR = PROJECT_ROOT.parent
SRC_DIR = PROJECT_ROOT / "src" / "faceautovn"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
from ldplayer_paths import find_adb_path, find_ldplayer_dir

LD_PATH = find_ldplayer_dir()
CONFIG_DIR = LD_PATH / "vms" / "config"
ADB_BIN = str(find_adb_path(PROJECT_ROOT))
DNPLAYER_BIN = str(LD_PATH / "dnplayer.exe")
LDCONSOLE_BIN = str(LD_PATH / "ldconsole.exe")


def is_port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    """Kiểm tra cổng TCP có đang mở hay không."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def auto_fix_all_configs():
    """Đảm bảo 100% các tab LDPlayer đều bật ADB Debugging (adbDebug: 1) và có cấu hình chuẩn."""
    if not CONFIG_DIR.exists():
        return
    fixed = 0
    for cfg in CONFIG_DIR.glob("leidian*.config"):
        try:
            txt = cfg.read_text(encoding="utf-8")
            data = json.loads(txt)
            changed = False
            if data.get("basicSettings.adbDebug") != 1:
                data["basicSettings.adbDebug"] = 1
                changed = True
            if data.get("basicSettings.rootMode") is not True:
                data["basicSettings.rootMode"] = True
                changed = True
            if changed:
                cfg.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
                fixed += 1
        except Exception:
            pass
    if fixed > 0:
        print(f"🔧 Đã tự động cấu hình chuẩn và bật gỡ lỗi ADB cho {fixed} tab LDPlayer!")


def is_tab_online(idx: int, port: int) -> bool:
    """Kiểm tra máy ảo có thực sự online trong ADB không (hỗ trợ tự adb connect nếu cổng TCP đang mở)."""
    targets = {f"127.0.0.1:{port}", f"emulator-{5554 + idx * 2}"}
    try:
        r = subprocess.run([ADB_BIN, "devices"], capture_output=True, text=True, timeout=6)
        for line in (r.stdout or "").splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device" and parts[0] in targets:
                return True
        if is_port_listening(port):
            subprocess.run([ADB_BIN, "connect", f"127.0.0.1:{port}"], capture_output=True, timeout=4)
            r2 = subprocess.run([ADB_BIN, "devices"], capture_output=True, text=True, timeout=6)
            for line in (r2.stdout or "").splitlines()[1:]:
                parts = line.strip().split()
                if len(parts) >= 2 and parts[1] == "device" and parts[0] in targets:
                    return True
    except Exception:
        pass
    return False

def scan_all_ld_tabs():
    """Quét tất cả các tab LDPlayer hiện có trên máy tính từ file config và ldconsole."""
    tabs = []
    seen_indices = set()

    # Cách 1: Đọc từ thư mục vms/config/leidian*.config
    if CONFIG_DIR.exists():
        for cfg in sorted(CONFIG_DIR.glob("leidian*.config")):
            stem = cfg.stem
            if stem == "leidians":
                continue
            suffix = stem.replace("leidian", "")
            if not suffix.isdigit():
                continue
            idx = int(suffix)
            seen_indices.add(idx)
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                name = data.get("statusSettings.playerName") or f"LDPlayer-{idx}"
            except Exception:
                name = f"LDPlayer-{idx}"

            port = 5555 + idx * 2
            emu_id = f"emulator-{5554 + idx * 2}"
            loopback = f"127.0.0.1:{port}"
            is_running = is_tab_online(idx, port)

            tabs.append({
                "index": idx,
                "name": name,
                "port": port,
                "device_id": loopback,
                "emulator_id": emu_id,
                "is_running": is_running,
            })

    # Cách 2: Bổ sung từ ldconsole list2 nếu có tab mới chưa lưu config
    if Path(LDCONSOLE_BIN).exists():
        try:
            res = subprocess.run([LDCONSOLE_BIN, "list2"], capture_output=True, text=True, timeout=3)
            for line in res.stdout.splitlines():
                parts = [p.strip() for p in line.split(",") if p.strip()]
                if len(parts) >= 2 and parts[0].isdigit():
                    idx = int(parts[0])
                    if idx not in seen_indices:
                        seen_indices.add(idx)
                        name = parts[1]
                        port = 5555 + idx * 2
                        emu_id = f"emulator-{5554 + idx * 2}"
                        loopback = f"127.0.0.1:{port}"
                        is_running = is_tab_online(idx, port)
                        tabs.append({
                            "index": idx,
                            "name": name,
                            "port": port,
                            "device_id": loopback,
                            "emulator_id": emu_id,
                            "is_running": is_running,
                        })
        except Exception:
            pass

    tabs.sort(key=lambda x: x["index"])
    return tabs


def count_proxy_keys():
    """Đếm số lượng key trong proxies.txt."""
    p_file = PROJECT_ROOT / "proxies.txt"
    if not p_file.exists():
        return 0
    lines = [l.strip() for l in p_file.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return len(lines)


def launch_ld_tab(tab: dict):
    """Gửi lệnh mở máy ảo LDPlayer (dọn file lock cũ nếu có để tránh kẹt)."""
    idx = tab["index"]
    try:
        lock_file = CONFIG_DIR.parent / f"leidian{idx}" / "player_life"
        if lock_file.exists():
            lock_file.unlink(missing_ok=True)
    except Exception:
        pass

    try:
        if Path(LDCONSOLE_BIN).exists():
            subprocess.run([LDCONSOLE_BIN, "launch", "--index", str(idx)], capture_output=True, timeout=5)
    except Exception:
        pass


def wait_for_tab_ready(tab: dict, timeout_sec: int = 120) -> bool:
    """Chờ tab Android khởi động hoàn tất (sys.boot_completed == 1)."""
    port = tab["port"]
    loopback = f"127.0.0.1:{port}"
    emu_id = tab["emulator_id"]
    start_t = time.time()
    last_remind = 0

    while time.time() - start_t < timeout_sec:
        # 1. Thử kết nối ADB
        try:
            subprocess.run([ADB_BIN, "connect", loopback], capture_output=True, timeout=1.5)
        except Exception:
            pass

        # 2. Kiểm tra sys.boot_completed
        for target in [loopback, emu_id]:
            try:
                r = subprocess.run([ADB_BIN, "-s", target, "shell", "getprop", "sys.boot_completed"],
                                   capture_output=True, text=True, timeout=2)
                if r.stdout.strip() == "1":
                    tab["active_device"] = target
                    return True
            except Exception:
                pass

        now = time.time()
        if now - last_remind >= 10:
            print(f"   ⏳ Đang đợi {tab['name']} (ID: {tab['index']}) boot xong...")
            print(f"      👉 Nếu máy ảo chưa bật lên màn hình, hãy bấm 'Bắt đầu' trên LDMultiPlayer!")
            last_remind = now

        time.sleep(2)

    return False


def parse_user_selection(user_input: str, all_tabs: list) -> list:
    """
    Phân tích lựa chọn của người dùng:
    - Nhấn Enter: Ưu tiên chọn tất cả các tab đang chạy; nếu chưa có tab nào thì chọn tab 0.
    - 'all' hoặc '*': Chạy tất cả các tab.
    - '0,1' hoặc '1,2' hoặc '2 3' hoặc '0,2,3': Chạy danh sách ID tương ứng.
    - '1': Chạy duy nhất tab 1.
    """
    user_input = user_input.strip().lower()
    running_tabs = [t for t in all_tabs if t["is_running"]]

    if not user_input:
        if running_tabs:
            return running_tabs
        return [all_tabs[0]] if all_tabs else []

    if user_input in ("all", "*", "tat ca", "tatca"):
        return all_tabs

    # Tách chuỗi theo dấu phẩy hoặc khoảng trắng
    clean_str = user_input.replace(",", " ").replace(";", " ")
    parts = [p.strip() for p in clean_str.split() if p.strip().isdigit()]
    if parts:
        selected_ids = [int(p) for p in parts]
        chosen = [t for t in all_tabs if t["index"] in selected_ids]
        if chosen:
            return chosen

    # Nếu người dùng nhập tên tab
    for t in all_tabs:
        if user_input in t["name"].lower():
            return [t]

    return running_tabs if running_tabs else ([all_tabs[0]] if all_tabs else [])


def main():
    print("=" * 72)
    print(" 🚀 HỆ THỐNG QUẢN LÝ & KHỞI CHẠY TÙY CHỌN TAB LDPLAYER (AUTO FULL REG)")
    print(" 🔥 KHÔNG FIX CỨNG: BẬT BẤT KỲ TAB NÀO - TOOL ĐỀU TỰ ĐỘNG CHẠY TAB ĐÓ!")
    print("=" * 72)

    # 1. Tự động kiểm tra và bật gỡ lỗi ADB cho mọi tab
    auto_fix_all_configs()

    all_tabs = scan_all_ld_tabs()
    if not all_tabs:
        print("❌ Không tìm thấy tab LDPlayer nào trên máy tính.")
        print("👉 Vui lòng mở LDMultiPlayer và tạo ít nhất 1 tab LDPlayer trước.")
        input("\nNhấn Enter để thoát...")
        return

    num_keys = count_proxy_keys()
    print(f"🔑 Tổng số Proxy Key hiện có trong proxies.txt: {num_keys} Key")

    print("\n----------------------------------------------------------------------")
    print("📋 DANH SÁCH TẤT CẢ CÁC TAB LDPLAYER TRÊN MÁY TÍNH:")
    for t in all_tabs:
        status_icon = "🟢 Đang mở" if t["is_running"] else "⚪ Chưa mở"
        print(f"   [{t['index']}] {t['name']:<16} (ID: {t['index']:<2} | Port: {t['port']})  -  {status_icon}")
    print("----------------------------------------------------------------------")

    # 2. Xử lý tham số truyền vào từ dòng lệnh nếu có (VD: python auto_launcher.py 0,1 hoặc 2,3)
    if len(sys.argv) > 1:
        choice = " ".join(sys.argv[1:])
        print(f"👉 Tham số chọn tab nhận được: {choice}")
    else:
        print("👉 BẠN MUỐN CHẠY TAB NÀO?")
        print("   • Nhập danh sách tab (VD: '0,1' hoặc '1,2' hoặc '2,3' hoặc '0,1,2,3'...)")
        print("   • Nhập 'all' để chạy TOÀN BỘ tất cả các tab có trên máy")
        print("   • HOẶC NHẤN [ENTER] để TỰ ĐỘNG:")
        print("     (Tool sẽ tự động chạy tất cả các tab đang mở trên màn hình!)")
        try:
            choice = input("\n👉 Nhập lựa chọn của bạn: ")
        except EOFError:
            choice = ""

    selected = parse_user_selection(choice, all_tabs)
    if not selected:
        print("❌ Không có tab nào được chọn để khởi chạy.")
        return

    print("\n" + "=" * 72)
    print(f"🎯 ĐÃ CHỌN {len(selected)} TAB ĐỂ KHỞI CHẠY:")
    for order_idx, t in enumerate(selected):
        p_idx = order_idx % max(1, num_keys)
        p_label = f"Proxy Key #{p_idx + 1}"
        state_label = "Đã sẵn sàng" if t["is_running"] else "Cần khởi động"
        print(f"  👉 Tab #{order_idx + 1}: [{t['name']}] (ID: {t['index']}) ➡️ Gán {p_label} | {state_label}")
    print("=" * 72)

    # 3. Tự động bật các tab chưa chạy
    not_running = [t for t in selected if not t["is_running"]]
    if not_running:
        print(f"\n🚀 Đang gửi lệnh tự động mở {len(not_running)} tab chưa chạy:")
        for t in not_running:
            print(f"   [+] Đang mở {t['name']} (ID: {t['index']})...")
            launch_ld_tab(t)
            time.sleep(2)

    # 4. Chờ các tab sẵn sàng kết nối Android hoàn tất
    print("\n⏳ Đang kiểm tra kết nối Android cho các tab được chọn...")
    ready_tabs = []
    for t in selected:
        print(f"   🔄 Kiểm tra {t['name']} (ID: {t['index']})...")
        ok = wait_for_tab_ready(t, timeout_sec=90)
        if ok:
            dev_target = t.get("active_device") or t["device_id"]
            print(f"   ✅ {t['name']} đã sẵn sàng kết nối qua [{dev_target}]!")
            ready_tabs.append(t)
        else:
            print(f"   ⚠️ Tab {t['name']} không kịp khởi động hoặc chưa mở. Bỏ qua tab này.")

    if not ready_tabs:
        print("\n❌ Không có máy ảo nào sẵn sàng kết nối.")
        print("👉 Gợi ý: Hãy mở sẵn tab trên LDMultiPlayer rồi chạy lại tool để kết nối ngay tức thì!")
        input("\nNhấn Enter để thoát...")
        return

    # 5. Khởi động từng tab trong Console riêng biệt (conhost.exe)
    print(f"\n🚀 Đang mở {len(ready_tabs)} cửa sổ Console chạy song song độc lập...")
    script_path = str(PROJECT_ROOT / "reg_and_khang.py")

    for order_idx, t in enumerate(ready_tabs):
        dev = t.get("active_device") or t["device_id"]
        proxy_idx = order_idx % max(1, num_keys)
        title = f"FaceAutoVN - {t['name']} (ID {t['index']}) - Key {proxy_idx + 1}"
        cmd = f'title {title} & chcp 65001 >nul & cd /d "{PROJECT_ROOT}" & python -u "{script_path}" --device {dev} --proxy-idx {proxy_idx} --loops 0'

        print(f"   [+] Mở cửa sổ cho: {t['name']} (ID: {t['index']}) | Proxy Key #{proxy_idx + 1} | Cổng: {dev}")
        subprocess.Popen(
            f'start "{title}" conhost.exe cmd /k "{cmd}"',
            shell=True,
            cwd=str(PROJECT_ROOT)
        )
        time.sleep(2)

    print("\n" + "=" * 72)
    print(f"🎉 ĐÃ KHỞI CHẠY THÀNH CÔNG {len(ready_tabs)} CỬA SỔ AUTO REG FACEBOOK!")
    print("👉 Mỗi tab chạy trong một cửa sổ riêng, tự động xoay IP và kháng 282 liên tục vô hạn.")
    print("👉 Muốn dừng tab nào, bạn chỉ cần click nút [X] đóng cửa sổ của tab đó.")
    print("=" * 72)
    time.sleep(4)


if __name__ == "__main__":
    main()
