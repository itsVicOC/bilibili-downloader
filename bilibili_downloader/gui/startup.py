"""Windows startup card and first-paint transition."""
import os
import sys
from pathlib import Path

_initial_geometry = {}
_event = None
_process = None

def _data_dir() -> str:
    override = os.environ.get("BILIFLOW_DATA_DIR")
    if override:
        return os.path.expanduser(override)
    if sys.platform == "win32":
        root = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(root, "BiliFlow")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "BiliFlow")
    root = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(root, "biliflow")

def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        user = ctypes.WinDLL("user32", use_last_error=True)
        if hasattr(user, "SetProcessDpiAwarenessContext"):
            setter = user.SetProcessDpiAwarenessContext
            setter.argtypes = [ctypes.c_void_p]
            setter.restype = ctypes.c_int
            if setter(ctypes.c_void_p(-4)):
                return
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            shcore.SetProcessDpiAwareness.restype = ctypes.c_int
            shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Native helper planning and launch

def _splash_plan() -> dict:
    import ctypes
    from ctypes import wintypes

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    user = ctypes.WinDLL("user32", use_last_error=True)
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(RECT), ctypes.c_ssize_t
    )
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    user.GetMonitorInfoW.restype = wintypes.BOOL
    user.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, MONITORENUMPROC, ctypes.c_ssize_t]
    user.EnumDisplayMonitors.restype = wintypes.BOOL

    data_dir = _data_dir()
    screen_name = ""
    try:
        state_path = os.path.join(data_dir, "ui-state.json")
        if os.path.isfile(state_path) and os.path.getsize(state_path) <= 65536:
            import json

            with open(state_path, "r", encoding="utf8") as stream:
                value = json.load(stream)
                if isinstance(value, dict):
                    _initial_geometry.update(value)
            if isinstance(value.get("screen"), str):
                screen_name = value["screen"]
    except Exception:
        screen_name = ""

    monitors = []

    def collect(hmonitor, _hdc, _rect, _lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            monitors.append((hmonitor, info.rcWork, bool(info.dwFlags & 1), info.szDevice))
        return 1

    callback = MONITORENUMPROC(collect)
    try:
        user.EnumDisplayMonitors(None, None, callback, 0)
    except Exception:
        pass
    if not monitors:
        return {"error": "no_monitor"}
    target = next((item for item in monitors if item[2]), monitors[0])
    if screen_name:
        for item in monitors:
            if item[3].lower() == screen_name.lower():
                target = item
                break
    hmonitor, work, _primary, _device = target

    dpi = 96
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.GetDpiForMonitor.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
        shcore.GetDpiForMonitor.restype = ctypes.c_long
        dx = wintypes.UINT()
        dy = wintypes.UINT()
        if shcore.GetDpiForMonitor(hmonitor, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value:
            dpi = int(dx.value)
    except Exception:
        dpi = 96
    scale = max(1.0, min(4.0, dpi / 96.0))
    width = int(round(360 * scale))
    height = int(round(276 * scale))
    x = work.left + max(0, (work.right - work.left - width) // 2)
    y = work.top + max(0, (work.bottom - work.top - height) // 2)

    mode = "system"
    theme_id = "star_trail"
    try:
        config_path = os.path.join(data_dir, "config.json")
        if os.path.isfile(config_path) and os.path.getsize(config_path) <= 2 * 1024 * 1024:
            import json

            with open(config_path, "r", encoding="utf8") as stream:
                raw = json.load(stream)
            appearance = raw.get("appearance") if isinstance(raw, dict) else None
            if isinstance(appearance, dict):
                if appearance.get("mode") in ("light", "dark", "system"):
                    mode = appearance["mode"]
                if appearance.get("theme") in ("star_trail", "bilibili_blue"):
                    theme_id = appearance["theme"]
    except Exception:
        pass
    system_dark = False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        system_dark = value == 0
    except Exception:
        system_dark = False
    is_dark = mode == "dark" or (mode == "system" and system_dark)
    theme_index = (2 if theme_id == "bilibili_blue" else 0) + (0 if is_dark else 1)
    return {
        "width": width,
        "height": height,
        "x": int(x),
        "y": int(y),
        "scale": scale,
        "theme": theme_index,
        "screen": screen_name,
    }



def start():
    global _event, _process
    if sys.platform != "win32" or os.getenv("BILIFLOW_UPDATE_TRANSACTION") or os.getenv("BILIFLOW_UPDATE_FAILURE"):
        return
    import ctypes
    import subprocess
    import uuid

    root = Path(__file__).resolve().parents[2]
    helper = root / "BiliFlowSplash.exe" if getattr(sys, "frozen", False) else root / "build/splash/BiliFlowSplash.exe"
    if not helper.is_file():
        return
    try:
        _enable_dpi_awareness()
        plan = _splash_plan()
        if "error" in plan:
            return
        name = "BiliFlow-" + uuid.uuid4().hex
        create = ctypes.WinDLL("kernel32").CreateEventW
        create.restype = ctypes.c_void_p
        _event = create(None, True, False, name)
        if not _event:
            _event = None
            return
        args = [str(helper), "--event", name, "--parent", str(os.getpid()),
                "--assets", str(Path(__file__).parent / "assets/xiaoliu_idle.png")]
        for key in ("width", "height", "scale", "theme", "x", "y"):
            args.extend(["--" + key, str(plan[key])])
        _process = subprocess.Popen(args)
    except (OSError, ValueError, subprocess.SubprocessError):
        close()


def close():
    global _event
    if _event is not None:
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        try:
            kernel.SetEvent(ctypes.c_void_p(_event))
        finally:
            kernel.CloseHandle(ctypes.c_void_p(_event))
            _event = None


def show(window):
    from PySide6.QtCore import QEvent, QObject, QPropertyAnimation, QTimer
    from PySide6.QtWidgets import QApplication


    class Reveal(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Paint:
                window.removeEventFilter(self)
                QTimer.singleShot(0, self, self.begin)
            return False

        def begin(self):
            if self.started:
                return
            self.started = True
            if window._initial_frame is not None:
                window._initial_frame.release()
            close()
            if not window.isVisible() or not self.animate:
                window.setWindowOpacity(1)
                return
            self.fade = QPropertyAnimation(window, b"windowOpacity", self)
            self.fade.setDuration(125)
            self.fade.setEndValue(1.0)
            self.fade.start()

    window._api_client.prepare_http()
    reveal = Reveal(window)
    window._startup_reveal = reveal
    reveal.started = False
    reveal.animate = _process is not None and _process.poll() is None and _system_animations_enabled()
    if reveal.animate:
        window.setWindowOpacity(0.01)
    window.installEventFilter(reveal)
    QApplication.instance().aboutToQuit.connect(close)
    window.show_initial()
    QTimer.singleShot(1000, reveal, reveal.begin)


def _system_animations_enabled() -> bool:
    if sys.platform != "win32":
        return False
    value = True
    try:
        import ctypes
        from ctypes import wintypes

        class ANIMATIONINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("iMinAnimate", ctypes.c_int)]

        info = ANIMATIONINFO()
        info.cbSize = ctypes.sizeof(ANIMATIONINFO)
        spi = ctypes.windll.user32.SystemParametersInfoW
        spi.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
        spi.restype = wintypes.BOOL
        if spi(0x0048, info.cbSize, ctypes.byref(info), 0):
            value = bool(info.iMinAnimate)
    except Exception:
        value = True
    return value
