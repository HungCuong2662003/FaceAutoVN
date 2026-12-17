# -*- coding: utf-8 -*-
"""
MULTI-LDPLAYER AUTO REG FACEBOOK (TAB SELECTOR & AUTO LAUNCH)
- Hiển thị danh sách toàn bộ các tab LDPlayer trên máy.
- Cho phép chọn chạy tab nào: nhập ID (0, 1, 0,1...) hoặc 'all' hoặc nhấn Enter.
- Tự động đồng bộ toàn bộ tab về cấu hình Farm siêu nhẹ (2 CPU, 2GB RAM, 30 FPS, ASTC tắt).
- Tự động bật các tab được chọn nếu chưa mở, chờ Android khởi động sẵn sàng.
- Mở luồng reg tự động riêng cho từng tab.
"""

import os
import sys
import time
import json
import glob
import subprocess
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src" / "faceautovn"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
from ldplayer_paths import find_adb_path, find_ldplayer_dir

LD_DIR = find_ldplayer_dir()
ADB = str(find_adb_path(ROOT))
LDCONSOLE = str(LD_DIR / "ldconsole.exe")
CONFIG_DIR = LD_DIR / "vms" / "config"


def sync_all_tab_configs():
    """Đảm bảo 100% các tab (cũ, mới, clone) đều chạy cấu hình Farm chuẩn nhẹ mượt."""
    if not CONFIG_DIR.exists():
        return
    for cfg_file in CONFIG_DIR.glob("leidian*.config"):
        try:
            d = json.loads(cfg_file.read_text(encoding="utf-8"))
            changed = False
            if d.get("advancedSettings.cpuCount") != 2:
                d["advancedSettings.cpuCount"] = 2
                changed = True
            if d.get("advancedSettings.memorySize") != 2048:
                d["advancedSettings.memorySize"] = 2048
                changed = True
            if d.get("basicSettings.fps", 30) > 30 or d.get("basicSettings.fps", 0) < 15:
                d["basicSettings.fps"] = 20
                changed = True
            if d.get("basicSettings.astc") is not False:
                d["basicSettings.astc"] = False
                changed = True
            if d.get("basicSettings.rootMode") is not True:
                d["basicSettings.rootMode"] = True
                changed = True
            if d.get("basicSettings.adbDebug") != 1:
                d["basicSettings.adbDebug"] = 1
                changed = True
            if "advancedSettings.resolution" in d or cfg_file.name in ("leidian0.config", "leidian1.config"):
                res = d.get("advancedSettings.resolution", {})
                if res.get("width") != 720 or res.get("height") != 1280:
                    d["advancedSettings.resolution"] = {"width": 720, "height": 1280}
                    d["advancedSettings.resolutionDpi"] = 320
                    changed = True

            if changed:
                cfg_file.write_text(json.dumps(d, indent=4, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass


import socket

def is_port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    """Kiểm tra port TCP có đang mở hay không."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def get_ld_instances():
    """Lấy danh sách máy ảo từ ldconsole list2 và đối chiếu cổng TCP để biết chính xác tab nào đang mở."""
    instances = []
    if not Path(LDCONSOLE).exists():
        return instances
    try:
        res = subprocess.run([LDCONSOLE, "list2"], capture_output=True, text=True, timeout=5)
        for line in res.stdout.splitlines():
            parts = [p.strip() for p in line.split(",") if p.strip()]
            if len(parts) >= 2:
                idx = int(parts[0])
                name = parts[1]
                port = 5555 + idx * 2
                emulator_id = f"emulator-{5554 + idx * 2}"
                # Tab đang chạy nếu port đang Listen hoặc ldconsole báo pid/win
                top_win = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                is_running = is_port_listening(port) or (top_win > 0)
                instances.append({
                    "index": idx,
                    "name": name,
                    "is_running": is_running,
                    "port": port,
                    "emulator_id": emulator_id,
                })
    except Exception:
        pass
    return instances


def get_adb_device_states():
    """Lấy trạng thái tất cả thiết bị từ adb devices: {serial: 'device'|'offline'}."""
    states = {}
    try:
        out = subprocess.run([ADB, "devices"], capture_output=True, text=True, timeout=5).stdout or ""
        for line in out.strip().splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2:
                states[parts[0]] = parts[1]
    except Exception:
        pass
    return states


def is_boot_completed(device_id: str) -> bool:
    try:
        r = subprocess.run([ADB, "-s", device_id, "shell", "getprop", "sys.boot_completed"],
                           capture_output=True, text=True, timeout=3)
        return r.stdout.strip() == "1"
    except Exception:
        return False


def connect_tab(inst: dict):
    port = inst["port"]
    try:
        subprocess.run([ADB, "connect", f"127.0.0.1:{port}"], capture_output=True, timeout=3)
    except Exception:
        pass


def parse_user_choice(user_input: str, instances: list):
    """
    Phân tích lựa chọn của người dùng:
    - Nhập '0': Tab [0] LDPlayer
    - Nhập '1': Tab [1] LDPlayer-1
    - Nhập '0,1': Cả 2 tab [0] và [1]
    - Nhập 'all': Toàn bộ các tab
    - Nhấn Enter: Ưu tiên các tab đang chạy; nếu chưa có tab nào chạy thì chọn tab [0]
    """
    user_input = user_input.strip().lower()
    running_instances = [inst for inst in instances if inst["is_running"]]

    # 1. Nhấn Enter: Tự động
    if not user_input:
        if running_instances:
            return running_instances
        return [instances[0]] if instances else []

    # 2. Nhập 'all' hoặc 'a': Chạy tất cả
    if user_input in ("all", "a"):
        return instances

    # 3. Nhập danh sách ID: '0,1' hoặc '0 1' hoặc '0,1,2'
    if "," in user_input or " " in user_input:
        raw_ids = [s.strip() for s in user_input.replace(",", " ").split() if s.strip().isdigit()]
        selected = [inst for inst in instances if inst["index"] in [int(x) for x in raw_ids]]
        if selected:
            return selected

    # 4. Nhập 1 số đơn (VD: '0', '1', '2'...): Chọn đích danh tab đó
    if user_input.isdigit():
        val = int(user_input)
        for inst in instances:
            if inst["index"] == val:
                return [inst]

    # 5. Nếu gõ 'id 1' hoặc 'tab 1'
    clean = user_input.replace("id", "").replace("tab", "").replace("#", "").strip()
    if clean.isdigit():
        val = int(clean)
        for inst in instances:
            if inst["index"] == val:
                return [inst]

    return [instances[0]] if instances else []


def main():
    print("============================================================")
    print("   MULTI-LDPLAYER AUTO REG FACEBOOK (QUẢN LÝ TAB & FARM)   ")
    print("============================================================")

    # 1. Đồng bộ cấu hình nhẹ cho toàn bộ các tab
    print("⚙️  Đang kiểm tra & đồng bộ cấu hình siêu nhẹ (2 Core, 2GB, 30 FPS)...")
    sync_all_tab_configs()
    print("✅ Toàn bộ tab đã được đồng bộ cấu hình Farm mượt mà!")

    # 2. Quét danh sách tab hiện có
    instances = get_ld_instances()
    if not instances:
        print("❌ Không tìm thấy máy ảo LDPlayer nào. Hãy mở LDMultiPlayer tạo ít nhất 1 tab.")
        input("Nhấn Enter để thoát...")
        return

    print("\n------------------------------------------------------------")
    print("📋 DANH SÁCH MÁY ẢO LDPLAYER TRÊN MÁY TÍNH:")
    for inst in instances:
        status_str = "🟢 Đang chạy" if inst["is_running"] else "⚪ Chưa chạy"
        print(f"   [{inst['index']}] {inst['name']:<14} (ID: {inst['index']:<2})  -  {status_str}")
    print("------------------------------------------------------------")

    # 3. Cho người dùng chọn số lượng tab hoặc đích danh tab nào
    if len(sys.argv) > 1:
        choice = " ".join(sys.argv[1:])
        print(f"👉 Tham số khởi chạy nhận được: {choice}")
    else:
        print("👉 LỰA CHỌN KHỞI CHẠY:")
        print("   • Nhập ID tab cụ thể (VD: '0' để chạy LDPlayer, '1' để chạy LDPlayer-1)")
        print("   • HOẶC nhập danh sách tab (VD: '0,1' để chạy cả 2 tab)")
        print("   • HOẶC nhập 'all' để chạy toàn bộ các tab")
        print("   • HOẶC nhấn [ENTER] để tự động (chạy các tab đang mở, hoặc tab 0 nếu chưa mở)")
        try:
            choice = input("\n👉 Nhập lựa chọn của bạn: ")
        except EOFError:
            choice = ""

    selected = parse_user_choice(choice, instances)
    if not selected:
        selected = [instances[0]]

    names = [f"{inst['name']} (ID:{inst['index']})" for inst in selected]
    print(f"\n🎯 Đã chọn {len(selected)} tab để chạy: {', '.join(names)}")

    # 3.1. Chọn phiên bản Facebook để reg
    print("\n------------------------------------------------------------")
    print("📱 CHỌN CHẾ ĐỘ REG FACEBOOK:")
    print("   [1] Facebook Katana: AI YOLOv11 & Tự Động Kháng 282 (🌟 KHUYÊN DÙNG)")
    print("   [2] Facebook Katana: AI YOLOv11 (Không Kháng - Luồng Gốc)")
    print("   [3] Facebook Lite: Reg & Tự Động Kháng 282 (reg_and_khang.py)")
    print("   [4] Facebook Lite: Chỉ Reg Thông Thường (reg_fb_lite.py)")
    try:
        app_choice = input("👉 Nhập lựa chọn [1, 2, 3 hoặc 4, Enter mặc định 1]: ").strip()
    except EOFError:
        app_choice = "1"

    if app_choice in ("", "1"):
        reg_script = "src\\faceautovn\\main.py --appeal"
        app_label = "Katana (AI YOLO + Kháng 282)"
    elif app_choice == "2":
        reg_script = "src\\faceautovn\\main.py --no-appeal"
        app_label = "Katana (AI YOLO - Không Kháng)"
    elif app_choice == "3":
        reg_script = "reg_and_khang.py --appeal"
        app_label = "FB Lite (Reg & Kháng 282)"
    else:
        reg_script = "reg_fb_lite.py"
        app_label = "FB Lite (Chỉ Reg)"

    print(f"🎯 Chế độ được chọn: {app_label}")
    print("------------------------------------------------------------")

    # 4. Khởi động các tab chưa chạy (giãn cách 3s để chống nghẽn đĩa)
    to_launch = [inst for inst in selected if not inst["is_running"]]
    if to_launch:
        print(f"\n🚀 Đang tự động bật {len(to_launch)} máy ảo chưa chạy:")
        for inst in to_launch:
            print(f"   [+] Đang mở {inst['name']} (ID: {inst['index']})...")
            if Path(LDCONSOLE).exists():
                subprocess.Popen([LDCONSOLE, "launch", "--index", str(inst["index"])])
            else:
                dnplayer = LD_DIR / "dnplayer.exe"
                if dnplayer.exists():
                    subprocess.Popen([str(dnplayer), f"index={inst['index']}"])
            time.sleep(3)

    # 5. Chờ toàn bộ các tab đã chọn khởi động Android hoàn tất
    print("\n⏳ Đang đợi các máy ảo khởi động Android hoàn tất...")
    ready_devices = {}
    deadline = time.time() + 150

    # Kết nối ban đầu
    for inst in selected:
        connect_tab(inst)

    last_notify = 0
    while time.time() < deadline:
        states = get_adb_device_states()

        for inst in selected:
            if inst["index"] in ready_devices:
                continue

            em_id = inst["emulator_id"]
            loopback = f"127.0.0.1:{inst['port']}"
            candidates = [em_id, loopback]

            matched = None
            for cand in candidates:
                st = states.get(cand)
                if st == "device":
                    matched = cand
                    break

            if matched:
                if is_boot_completed(matched):
                    ready_devices[inst["index"]] = matched
                    print(f"\n   ✅ Máy ảo '{inst['name']}' đã sẵn sàng kết nối ({matched})!")
            else:
                # Nếu port chưa mở
                if not is_port_listening(inst["port"]):
                    now = time.time()
                    if now - last_notify > 15:
                        print(f"\n   💡 Máy ảo '{inst['name']}' chưa bật. Bạn có thể mở trực tiếp từ LDMultiPlayer trên Desktop!")
                        last_notify = now
                else:
                    # Nếu port đã mở mà chưa thấy trong ADB devices -> kết nối lại
                    if not any(c in states for c in candidates):
                        connect_tab(inst)

        if len(ready_devices) >= len(selected):
            break

        time.sleep(2)
        print(".", end="", flush=True)

    if not ready_devices:
        print("\n❌ Chưa có máy ảo nào khởi động xong hoàn toàn.")
        print("👉 Gợi ý: Hãy mở sẵn tab LDPlayer trên màn hình trước, rồi chạy lại tool để kết nối ngay lập tức!")
        input("Nhấn Enter để thoát...")
        return

    # 6. Mở luồng Auto Reg riêng cho từng tab đã sẵn sàng
    print(f"\n🚀 Đang mở {len(ready_devices)} luồng Auto Reg Facebook...")
    env_base = os.environ.copy()
    env_base.update({
        "PATH": str(LD_DIR) + os.pathsep + env_base.get("PATH", ""),
        "PYTHONIOENCODING": "utf-8",
        "AUTO_PROFILE": "1",
        "APP_START_SCRCPY": "0",
        "APP_DEBUG_VIS": "0",
        "DETECT_INTERVAL_MIN": "0.8",
        "UI_DELAY_TAP": "0.8",
        "AUTO_LOOP_REG": "1",
    })

    for idx, dev in ready_devices.items():
        inst_name = next((inst["name"] for inst in selected if inst["index"] == idx), dev)
        env = dict(env_base, ADB_DEVICE_ID=dev)
        print(f"   [+] Mở cửa sổ Auto Reg cho thiết bị: {inst_name} ({dev})")
        p_idx = idx % 2
        subprocess.Popen(
            ["conhost.exe", "cmd", "/k", f"title FaceAutoVN - {inst_name} ({dev}) & chcp 65001 >nul & python -u {reg_script} --device {dev} --proxy-idx {p_idx} --loops 0"],
            cwd=str(ROOT),
            env=env,
        )
        time.sleep(2)

    print(f"\n✨ Đã mở thành công {len(ready_devices)} cửa sổ Auto Reg!")
    time.sleep(3)


if __name__ == "__main__":
    main()
