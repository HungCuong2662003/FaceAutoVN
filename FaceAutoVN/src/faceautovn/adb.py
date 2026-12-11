import os
import time, subprocess, shutil
from pathlib import Path
from datetime import datetime

class ADBController:
    def __init__(self, id_device=None, debug=False, proxy_idx=None):
        self.proxy_idx = proxy_idx
        self.debug = debug
        ld_dir = Path(r"D:\LDPlayer\LDPlayer9")
        bundled_dir = Path(__file__).resolve().parents[2] / "scrcpy-win64-v3.3.1"
        if ld_dir.exists() and (ld_dir / "adb.exe").exists():
            os.environ["PATH"] = str(ld_dir) + os.pathsep + os.environ.get("PATH", "")
            os.environ.setdefault("APP_START_SCRCPY", "0")
        elif bundled_dir.exists():
            os.environ["PATH"] = str(bundled_dir) + os.pathsep + os.environ.get("PATH", "")
        self.adb = shutil.which("adb") or "adb"
        if self._run_command("adb version") != 0:
            raise Exception("ADB không được cài đặt hoặc không hoạt động!")
        self.devices = self._wait_for_devices(timeout=300)
        if not self.devices:
            raise Exception("Không tìm thấy thiết bị Android nào được kết nối sau thời gian chờ!")
        id_device = id_device or os.getenv("ADB_DEVICE_ID", "").strip() or None
        if id_device:
            if id_device in self.devices:
                self.device_id = id_device
                self._print(f"Sử dụng thiết bị được chỉ định: {self.device_id}")
            else:
                raise Exception(f"Thiết bị {id_device} không được kết nối!")
        else:
            self.device_id = self._select_device()

        self._ensure_facebook_app_ready()
        self._start_scrcpy_with_uhid()

    def _wait_for_devices(self, timeout=300):
        """Tự động chờ LDPlayer hoặc Điện thoại kết nối ADB."""
        devices = self._get_connected_devices()
        if devices:
            return devices
        for p in (5555, 5557, 5559):
            try:
                subprocess.run([self.adb, "connect", f"127.0.0.1:{p}"], capture_output=True, timeout=3)
            except Exception:
                pass
        devices = self._get_connected_devices()
        if devices:
            return devices
        print("⏳ Đang chờ kết nối với LDPlayer 9 (hoặc điện thoại Android)...")
        ldconsole = Path(r"D:\LDPlayer\LDPlayer9\ldconsole.exe")
        if ldconsole.exists():
            try:
                print("🚀 Chưa thấy máy ảo bật → Đang tự động gửi lệnh mở LDPlayer...")
                subprocess.Popen([str(ldconsole), "launch", "--index", "0"])
            except Exception:
                pass
        print("👉 Nếu chưa thấy máy ảo hiện lên, bạn có thể bấm mở LDPlayer 9 ngoài màn hình. Tool sẽ tự động nhận!")
        deadline = time.time() + timeout
        while time.time() < deadline:
            devices = self._get_connected_devices()
            if not devices:
                for p in (5555, 5557, 5559):
                    try:
                        subprocess.run([self.adb, "connect", f"127.0.0.1:{p}"], capture_output=True, timeout=3)
                    except Exception:
                        pass
                devices = self._get_connected_devices()
            if devices:
                print(f"✅ Đã kết nối thành công với thiết bị: {devices[0]}")
                return devices
            time.sleep(3)
        return []

    def _randomize_device_identity(self):
        """Đổi sâu mã thiết bị (Android ID, GSF/Play Services, IMEI/IMSI/MAC LDPlayer & Proxy nếu có)."""
        import secrets, random
        new_aid = secrets.token_hex(8)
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
        brand, base_model = random.choice(brands_models)
        chosen_model = f"{base_model}-{secrets.token_hex(2).upper()}"
        print(f"🔐 [{self.device_id}] Đổi sâu thiết bị: Android_ID={new_aid} | {brand} {chosen_model}")
        self._run_adb_command(f"shell settings put secure android_id {new_aid} >nul 2>nul")
        self._run_adb_command(f"shell settings put global device_name {chosen_model} >nul 2>nul")
        self._run_adb_command(f"shell settings put secure bluetooth_name {chosen_model} >nul 2>nul")
        self._run_adb_command(f"shell settings put secure advertising_id {secrets.token_hex(4)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(6)} >nul 2>nul")

        # Đổi IMEI / IMSI / SimSerial / MAC trong cấu hình LDPlayer (áp dụng cho cả phần cứng máy ảo)
        try:
            ld_index = -1
            if self.device_id:
                if self.device_id.startswith("emulator-"):
                    port = int(self.device_id.split("-")[1])
                    ld_index = max(0, (port - 5554) // 2)
                elif ":" in self.device_id:
                    port = int(self.device_id.split(":")[1])
                    ld_index = max(0, (port - 5555) // 2)
            if ld_index >= 0:
                ldconsole = Path(r"D:\LDPlayer\LDPlayer9\ldconsole.exe")
                if ldconsole.exists():
                    subprocess.run(
                        [
                            str(ldconsole), "modify", "--index", str(ld_index),
                            "--imei", "auto", "--imsi", "auto", "--simserial", "auto",
                            "--androidid", "auto", "--mac", "auto",
                            "--manufacturer", brand, "--model", base_model,
                        ],
                        check=False,
                        timeout=10,
                    )
        except Exception as exc:
            self._print(f"Lưu ý ldconsole modify: {exc}")

        # Cập nhật trực tiếp thông số phần cứng vào bộ nhớ nhân Android OS (Build.MODEL, Build.BRAND, Build.MANUFACTURER...)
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
            self._run_adb_command(f"shell su 0 setprop {prop} {val} >nul 2>nul")

        # Tự động gắn Proxy xoay vòng đúng theo máy ảo (Proxy #1 cho Máy 0, Proxy #2 cho Máy 1)
        try:
            proxy_file = Path(__file__).resolve().parents[2] / "proxies.txt"
            if proxy_file.exists():
                entries = [
                    ln.strip() for ln in proxy_file.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")
                ]
                if entries:
                    p_idx = getattr(self, "proxy_idx", None)
                    if p_idx is None:
                        import re
                        if self.device_id:
                            m = re.search(r":(\d+)", self.device_id)
                            if m:
                                p_idx = max(0, (int(m.group(1)) - 5555) // 2)
                            else:
                                m2 = re.search(r"emulator-(\d+)", self.device_id)
                                if m2:
                                    p_idx = max(0, (int(m2.group(1)) - 5554) // 2)
                    if p_idx is None:
                        p_idx = 0
                    chosen_entry = entries[p_idx % len(entries)]
                    resolved_proxy = self._resolve_proxy_entry(chosen_entry)
                    if resolved_proxy:
                        print(f"🌐 [{self.device_id}] Đã gắn Proxy xoay mới (#{ (p_idx % len(entries)) + 1}): {resolved_proxy}")
                        try:
                            from postern_vpn import ensure_postern_installed, setup_postern_proxy
                            if ensure_postern_installed(self.adb, self.device_id):
                                setup_postern_proxy(self.device_id, resolved_proxy, self.adb)
                        except Exception as p_err:
                            self._print(f"Lưu ý khi cấu hình Postern VPN: {p_err}")
        except Exception as exc:
            self._print(f"Lưu ý khi đọc proxies.txt: {exc}")

    def _resolve_proxy_entry(self, entry: str) -> str:
        """Nhận vào IP:PORT hoặc API Key (kiot:KEY, ww:KEY, tm:KEY, shoplike:KEY) và trả về IP:PORT mới nhất."""
        import requests
        entry = entry.strip()
        # Nếu đã là dạng IP:PORT trực tiếp
        if ":" in entry and not entry.lower().startswith(("kiot:", "ww:", "tm:", "shoplike:", "http")):
            parts = entry.split(":")
            if len(parts) >= 2 and parts[1].isdigit():
                return entry

        # Nhận diện nhà cung cấp qua tiền tố hoặc hình dáng Key
        lower = entry.lower()
        provider = ""
        key = entry
        if lower.startswith("kiot:"):
            provider, key = "kiot", entry.split(":", 1)[1].strip()
        elif lower.startswith("ww:"):
            provider, key = "ww", entry.split(":", 1)[1].strip()
        elif lower.startswith("tm:"):
            provider, key = "tm", entry.split(":", 1)[1].strip()
        elif lower.startswith("shoplike:"):
            provider, key = "shoplike", entry.split(":", 1)[1].strip()
        elif entry.startswith("UK-"):
            provider = "ww"
        elif entry.startswith("K") and len(entry) >= 24:
            provider = "kiot"
        else:
            provider = "kiot"

        try:
            if provider == "kiot":
                r = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/new?key={key}", timeout=10).json()
                http_px = (r.get("data") or {}).get("http")
                if not http_px:
                    r2 = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/current?key={key}", timeout=10).json()
                    http_px = (r2.get("data") or {}).get("http")
                return http_px or ""

            if provider == "ww":
                r = requests.get(f"https://wwproxy.com/api/client/proxy/available?key={key}&provinceId=-1", timeout=10).json()
                http_px = (r.get("data") or {}).get("proxy")
                if not http_px:
                    r2 = requests.get(f"https://wwproxy.com/api/client/proxy/current?key={key}", timeout=10).json()
                    http_px = (r2.get("data") or {}).get("proxy")
                return http_px or ""

            if provider == "tm":
                r = requests.post("https://tmproxy.com/api/proxy/get-new-proxy", json={"api_key": key}, timeout=10).json()
                http_px = (r.get("data") or {}).get("https")
                if not http_px:
                    r2 = requests.post("https://tmproxy.com/api/proxy/get-current-proxy", json={"api_key": key}, timeout=10).json()
                    http_px = (r2.get("data") or {}).get("https")
                return http_px or ""

            if provider == "shoplike":
                r = requests.get(f"http://proxy.shoplike.vn/Api/getNewProxy?access_token={key}", timeout=10).json()
                http_px = (r.get("data") or {}).get("proxy")
                if not http_px:
                    r2 = requests.get(f"http://proxy.shoplike.vn/Api/getCurrentProxy?access_token={key}", timeout=10).json()
                    http_px = (r2.get("data") or {}).get("proxy")
                return http_px or ""
        except Exception as exc:
            print(f"⚠️ Lỗi gọi API Proxy ({provider}): {exc}")
        return ""

    def reset_facebook_app(self):
        """Xoá sạch sâu dữ liệu Facebook (Katana & Lite) + Google Play Services (GSF ID) + AccountManager để chống dính dấu vân tay."""
        print(f"🧹 [{self.device_id}] Đang làm sạch sâu Facebook & Google Play Services (GSF ID)...")
        self._randomize_device_identity()
        self._run_adb_command("shell am force-stop com.facebook.katana >nul 2>nul")
        self._run_adb_command("shell am force-stop com.facebook.lite >nul 2>nul")
        self._run_adb_command("shell pm clear com.facebook.katana >nul 2>nul")
        self._run_adb_command("shell pm clear com.facebook.lite >nul 2>nul")
        self._run_adb_command("shell rm -rf /sdcard/Android/data/com.facebook.* >nul 2>nul")
        self._run_adb_command("shell rm -rf /sdcard/Android/media/com.facebook.* >nul 2>nul")
        self._run_adb_command("shell rm -rf /sdcard/.facebook* >nul 2>nul")
        self._run_adb_command("shell rm -rf /data/local/tmp/* >nul 2>nul")

        # Xóa sạch Google Play Services và GSF ID để không bị liên kết danh tính cũ
        self._run_adb_command("shell pm clear com.google.android.gms >nul 2>nul")
        self._run_adb_command("shell pm clear com.google.android.gsf >nul 2>nul")
        self._run_adb_command("shell rm -f /data/system/users/0/accounts.db* >nul 2>nul")
        time.sleep(1.5)
        for perm in (
            "android.permission.READ_CONTACTS",
            "android.permission.WRITE_CONTACTS",
            "android.permission.GET_ACCOUNTS",
            "android.permission.READ_PHONE_STATE",
            "android.permission.READ_EXTERNAL_STORAGE",
            "android.permission.WRITE_EXTERNAL_STORAGE",
        ):
            self._run_adb_command(f"shell pm grant com.facebook.katana {perm} >nul 2>nul")
        print(f"🚀 [{self.device_id}] Đang mở ứng dụng Facebook...")
        self._run_adb_command("shell monkey -p com.facebook.katana -c android.intent.category.LAUNCHER 1 >nul 2>nul")
        time.sleep(4)

    def _ensure_facebook_app_ready(self):
        """Đợi Android khởi động xong, tự động cài đặt APK Facebook nếu chưa có và mở sẵn App."""
        try:
            for _ in range(30):
                booted = self._get_adb_output("getprop sys.boot_completed")
                if booted.strip() == "1":
                    break
                time.sleep(2)

            pkg_check = self._get_adb_output("pm path com.facebook.katana")
            if "package:" not in pkg_check:
                apk_file = Path(__file__).resolve().parents[2] / "apk" / "com.facebook.katana.apk"
                if apk_file.exists():
                    print("📦 Đang tự động cài đặt ứng dụng Facebook vào LDPlayer (vui lòng đợi ~15 giây)...")
                    self.install_apk(str(apk_file), override_existing=True)

            if os.getenv("APP_CLEAR_FB_ON_START", "1") == "1":
                self.reset_facebook_app()
            else:
                self._randomize_device_identity()
                print("🚀 Đang tự động mở ứng dụng Facebook trên màn hình...")
                self._run_adb_command("shell monkey -p com.facebook.katana -c android.intent.category.LAUNCHER 1 >nul 2>nul")
                time.sleep(3)
        except Exception as e:
            self._print(f"Lưu ý khi tự mở Facebook: {e}")

    def _start_scrcpy_with_uhid(self):
        """Chạy scrcpy với --keyboard=uhid và --no-video để tránh bật bàn phím ảo"""
        if os.getenv("APP_START_SCRCPY", "1") == "0":
            return
        try:
            self._print("Khởi động scrcpy với --keyboard=uhid và không hiển thị hình...")
            bundled = Path(__file__).resolve().parents[2] / "scrcpy-win64-v3.3.1" / "scrcpy.exe"
            scrcpy = shutil.which("scrcpy") or (str(bundled) if bundled.exists() else None)
            if not scrcpy:
                self._print("Khong tim thay scrcpy; tiep tuc voi ADB.")
                return
            subprocess.Popen([scrcpy, "--keyboard=uhid", "--no-video", "--no-window", "--serial", self.device_id])
            time.sleep(2)
        except Exception as e:
            self._print(f"Lỗi khi khởi chạy scrcpy: {e}")

    def _print(self, message):
        if self.debug:
            print(message)

    def _run_command(self, command):
        return os.system(command)

    def _run_adb_command(self, command):
        return os.system(f'"{self.adb}" -s {self.device_id} {command}')

    def _get_adb_output(self, command):
        try:
            res = subprocess.run([self.adb, "-s", self.device_id, "shell", command], capture_output=True, text=True, timeout=10)
            return (res.stdout or "").strip()
        except Exception:
            return ""

    def _get_connected_devices(self):
        try:
            out = subprocess.run([self.adb, "devices"], capture_output=True, text=True, timeout=5).stdout or ""
            valid = []
            for line in out.strip().splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and parts[1] == "device":
                    valid.append(parts[0])
            return valid
        except Exception:
            return []

    def _select_device(self):
        if len(self.devices) == 1:
            print(f"Sử dụng thiết bị duy nhất: {self.devices[0]}")
            return self.devices[0]
        print("Nhiều thiết bị được kết nối:")
        for i, device in enumerate(self.devices, 1):
            print(f"{i}. {device}")
        while True:
            try:
                choice = int(input("Chọn thiết bị (nhập số): "))
                if 1 <= choice <= len(self.devices):
                    selected_device = self.devices[choice - 1]
                    self._print(f"Đã chọn thiết bị: {selected_device}")
                    return selected_device
                else:
                    self._print("Lựa chọn không hợp lệ, vui lòng chọn lại!")
            except ValueError:
                self._print("Vui lòng nhập một số!")

    def install_apk(self, apk_path, override_existing=False):
        """Cài đặt file APK lên thiết bị"""
        try:
            if not os.path.exists(apk_path):
                raise Exception(f"File APK không tồn tại tại: {apk_path}")
            
            self._print(f"Đang cài đặt APK: {apk_path}")
            command = f"adb -s {self.device_id} install"
            if override_existing:
                command += " -r"
            command += f" {apk_path}"
            result = os.system(command)
            if result == 0:
                self._print(f"Đã cài đặt thành công APK: {apk_path}")
                return True
            else:
                raise Exception(f"Cài đặt thất bại (exit code: {result})")
        except Exception as e:
            self._print(f"Lỗi khi cài đặt APK: {str(e)}")
            return False

    def uninstall_app(self, package_name):
        """Gỡ cài đặt ứng dụng"""
        try:
            self._print(f"Đang gỡ cài đặt ứng dụng: {package_name}")
            result = self._run_adb_command(f"uninstall {package_name}")
            if result == 0:
                self._print(f"Đã gỡ cài đặt thành công: {package_name}")
                return True
            else:
                raise Exception(f"Gỡ cài đặt thất bại (exit code: {result})")
        except Exception as e:
            self._print(f"Lỗi khi gỡ cài đặt: {str(e)}")
            return False

    def get_device_info(self):
        try:
            info = {
                "serial": self.device_id,
                "model": self._get_adb_output("getprop ro.product.model"),
                "android_version": self._get_adb_output("getprop ro.build.version.release"),
                "resolution": self._get_adb_output("wm size").replace("Physical size: ", "") if "Physical size" in self._get_adb_output("wm size") else "Không xác định"
            }
            self._print("\nThông tin thiết bị:")
            for key, value in info.items():
                self._print(f"{key}: {value}")
            return info
        except Exception as e:
            self._print(f"Lỗi khi lấy thông tin thiết bị: {str(e)}")
            return None

    def capture_screenshot(self, save_path=None):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"screenshot.png"
        if save_path is None:
            save_path = filename
        device_path = "/sdcard/screenshot.png"
        try:
            self._print("Đang chụp màn hình...")
            self._run_adb_command(f"shell screencap {device_path}")
            time.sleep(1)
            self._print("Đang chuyển file về máy tính...")
            self._run_adb_command(f"pull {device_path} {save_path}")
            self._print("Đang dọn dẹp...")
            self._run_adb_command(f"shell rm {device_path}")
            self._print(f"Đã lưu ảnh tại: {save_path}")
            return save_path
        except Exception as e:
            self._print(f"Lỗi khi chụp màn hình: {str(e)}")
            return None

    def tap(self, x, y):
        x, y = round(x), round(y)
        self._print(f"Click vào tọa độ ({x}, {y})...")
        try:
            subprocess.run(
                [self.adb, "-s", self.device_id, "shell", "input", "tap", str(x), str(y)],
                check=False,
                timeout=15,
            )
        except Exception as e:
            self._print(f"Lỗi khi tap ({x}, {y}): {e}")

    def long_press(self, x, y, duration=1000):
        x, y, duration = round(x), round(y), int(duration)
        self._print(f"Ấn giữ tại ({x}, {y}) trong {duration}ms...")
        try:
            subprocess.run(
                [self.adb, "-s", self.device_id, "shell", "input", "swipe",
                 str(x), str(y), str(x), str(y), str(duration)],
                check=False,
                timeout=15,
            )
        except Exception as e:
            self._print(f"Lỗi khi long_press ({x}, {y}): {e}")

    def swipe(self, x1, y1, x2, y2, duration=500):
        try:
            self._print(f"Lướt từ ({x1}, {y1}) đến ({x2}, {y2}) trong {duration}ms...")
            result = self._run_adb_command(f"shell input swipe {x1} {y1} {x2} {y2} {duration}")
            if result != 0:
                self._print(f"Cảnh báo: Lệnh swipe có thể không thành công (exit code: {result})")
            else:
                self._print("Swipe thành công")
            time.sleep(0.5)
        except Exception as e:
            self._print(f"Lỗi khi lướt: {str(e)}")

    @staticmethod
    def _to_ascii(text: str) -> str:
        import unicodedata
        text = text.replace("đ", "d").replace("Đ", "D")
        return "".join(
            c for c in unicodedata.normalize("NFD", text)
            if unicodedata.category(c) != "Mn"
        )

    def input_text(self, text, delete=False, field_index=None):
        """Nhập vào ô chỉ định qua UI Automator; tự động fallback sang ADB input text nếu cần."""
        os.environ["ADBUTILS_ADB_PATH"] = self.adb
        value = str(text)
        if delete or field_index is not None or not value.isascii():
            try:
                import uiautomator2 as u2

                device = u2.connect(self.device_id)
                selector = device(className="android.widget.EditText")
                fields = [selector[i] for i in range(selector.count)]
                fields.sort(key=lambda item: (item.info["bounds"]["top"], item.info["bounds"]["left"]))

                if field_index is not None:
                    if field_index < 0 or field_index >= len(fields):
                        raise RuntimeError(f"Không tìm thấy ô nhập index={field_index} (hiện có {len(fields)} ô).")
                    field = fields[field_index]
                else:
                    focused = device(className="android.widget.EditText", focused=True)
                    if focused.count >= 1:
                        field = focused[0]
                    elif len(fields) >= 1:
                        field = fields[0]
                    else:
                        raise RuntimeError("Không tìm thấy ô EditText nào trên màn hình.")

                target_text = value if delete else (field.get_text() or "") + value
                field.set_text(target_text)
                self._print(f"Đã đặt văn bản ({len(value)} ký tự) sạch sẽ vào ô nhập.")
                return
            except Exception as exc:
                self._print(f"[input_text] Fallback sang ADB ASCII ({exc})")
                value = self._to_ascii(value)

        if delete:
            self.delete_left(40)
        self._print(f"Nhập văn bản ({len(value)} ký tự)...")
        try:
            subprocess.run(
                [self.adb, "-s", self.device_id, "shell", "input", "text", value.replace(" ", "%s")],
                check=False,
                timeout=15,
            )
        except Exception as e:
            self._print(f"Lỗi khi input_text: {e}")

    def delete_left(self, count=1):
        """Đưa con trỏ về cuối dòng rồi xóa số ký tự về phía trái."""
        try:
            self._print(f"Xóa {count} ký tự về phía trái...")
            self._run_adb_command("shell input keyevent 123")
            keys = " ".join(["67"] * max(1, int(count)))
            self._run_adb_command(f"shell input keyevent {keys}")
            self._print(f"Đã xóa {count} ký tự")
        except Exception as e:
            self._print(f"Lỗi khi xóa ký tự: {str(e)}")

    def launch_app(self, package_name=None):
        """Khởi động ứng dụng với kiểm tra lỗi"""
        try:
            if package_name:
                self._print(f"Khởi động ứng dụng: {package_name}")
                result = self._run_adb_command(f"shell monkey -p {package_name} -c android.intent.category.LAUNCHER 1")
                time.sleep(2)
                if result != 0:
                    self._print(f"Lỗi: Ứng dụng {package_name} không khởi động được (exit code: {result})")
                    return False
                # Sử dụng findstr thay cho grep trên Windows
                current_app = self._get_adb_output('dumpsys window | findstr mCurrentFocus')
                if package_name not in current_app:
                    self._print(f"Cảnh báo: Ứng dụng {package_name} có thể đã bị crash hoặc không mở đúng!")
                    return False
                self._print(f"Ứng dụng {package_name} đã khởi động thành công")
                return True
            else:
                packages = self._get_adb_output("pm list packages --user 0").splitlines()
                packages = [pkg.replace("package:", "") for pkg in packages]
                print("\nDanh sách ứng dụng đã cài đặt:")
                for i, pkg in enumerate(packages, 1):
                    print(f"{i}. {pkg}")
                while True:
                    try:
                        choice = int(input("Chọn ứng dụng để khởi động (nhập số, 0 để thoát): "))
                        if choice == 0:
                            self._print("Đã thoát khỏi chọn ứng dụng.")
                            return False
                        if 1 <= choice <= len(packages):
                            selected_package = packages[choice - 1]
                            return self.launch_app(selected_package)
                        else:
                            self._print("Lựa chọn không hợp lệ, vui lòng chọn lại!")
                    except ValueError:
                        self._print("Vui lòng nhập một số!")
        except Exception as e:
            self._print(f"Lỗi khi khởi động ứng dụng: {str(e)}")
            return False

    def restart_app(self, package_name):
        """Khởi động lại ứng dụng với kiểm tra lỗi"""
        try:
            self._print(f"Đang khởi động lại ứng dụng: {package_name}")
            self._run_adb_command(f"shell am force-stop {package_name}")
            time.sleep(1)
            result = self._run_adb_command(f"shell monkey -p {package_name} -c android.intent.category.LAUNCHER 1")
            time.sleep(2)
            if result != 0:
                self._print(f"Lỗi: Không thể khởi động lại ứng dụng {package_name} (exit code: {result})")
                return False
            # Sử dụng findstr thay cho grep trên Windows
            current_app = self._get_adb_output('dumpsys window | findstr mCurrentFocus')
            if package_name not in current_app:
                self._print(f"Cảnh báo: Ứng dụng {package_name} có thể đã bị crash sau khi khởi động lại!")
                return False
            self._print(f"Đã khởi động lại ứng dụng: {package_name}")
            return True
        except Exception as e:
            self._print(f"Lỗi khi khởi động lại ứng dụng: {str(e)}")
            return False

    def close_app(self, package_name):
        """Thoát ứng dụng"""
        try:
            self._print(f"Đang thoát ứng dụng: {package_name}")
            self._run_adb_command(f"shell am force-stop {package_name}")
            time.sleep(1)
            self._print(f"Đã thoát ứng dụng: {package_name}")
            return True
        except Exception as e:
            self._print(f"Lỗi khi thoát ứng dụng: {str(e)}")
            return False

    def press_back(self):
        try:
            self._print("Nhấn nút quay lại...")
            self._run_adb_command("shell input keyevent 4")
            time.sleep(0.5)
        except Exception as e:
            self._print(f"Lỗi khi nhấn nút quay lại: {str(e)}")

    def press_home(self):
        try:
            self._print("Nhấn nút Home...")
            self._run_adb_command("shell input keyevent 3")
            time.sleep(0.5)
        except Exception as e:
            self._print(f"Lỗi khi nhấn nút Home: {str(e)}")

    def press_recent(self):
        try:
            self._print("Nhấn nút Recent Apps...")
            self._run_adb_command("shell input keyevent 187")
            time.sleep(0.5)
        except Exception as e:
            self._print(f"Lỗi khi nhấn nút Recent Apps: {str(e)}")

    def check_and_click_error_refresh(self) -> bool:
        """Nếu Facebook hiển thị màn hình lỗi 'Trang này hiện không hiển thị', tự động bấm nút 'Làm mới'."""
        try:
            import uiautomator2 as u2
            d = u2.connect(self.device_id)
            for txt in ("Làm mới", "Thử lại", "Tải lại", "Refresh", "Retry"):
                if d(text=txt).exists:
                    print(f"🔄 [{self.device_id}] Phát hiện nút '{txt}' trên màn hình lỗi, đang bấm làm mới...")
                    d(text=txt).click()
                    time.sleep(2)
                    return True
        except Exception:
            pass
        return False

# Ví dụ sử dụng
if __name__ == "__main__":
    # try:
        adb = ADBController(None, debug=True)  # Chạy với debug để kiểm tra
        adb.get_device_info()
        adb.input_text("Hello World")
    #     # Cài đặt Facebook APK
    #     apk_path = "com.facebook.katana.apk"
    #     adb.install_apk(apk_path, override_existing=True)

    #     # Khởi động Facebook
    #     if adb.launch_app("com.facebook.katana"):
    #         time.sleep(3)
    #         adb.tap(500, 500)  # Giả lập click vào một tọa độ
    #         adb.input_text("Hello Facebook")  # Nhập mà không xóa
    #         time.sleep(2)
    #         adb.delete_left(5)  # Xóa 5 ký tự về phía trái
    #         time.sleep(1)
    #         adb.input_text("New Text", delete=True)  # Xóa toàn bộ trước khi nhập
    #         time.sleep(2)
    #     else:
    #         print("Không thể mở ứng dụng, thử khởi động lại...")
    #         adb.restart_app("com.facebook.katana")

    #     # Thoát ứng dụng
    #     adb.close_app("com.facebook.katana")
    #     time.sleep(2)

    #     # Khởi động lại ứng dụng
    #     adb.restart_app("com.facebook.katana")
    #     time.sleep(3)

    #     # Các thao tác khác
    #     adb.press_back()
    #     adb.press_home()
    #     adb.press_recent()
    # except Exception as e:
    #     print(f"Lỗi khởi tạo: {str(e)}")

