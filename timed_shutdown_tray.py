import tkinter as tk
from tkinter import messagebox
import threading
import os
import sys
import subprocess
import datetime
from pathlib import Path
import winreg
import ctypes
from ctypes import wintypes

import pystray
from PIL import Image, ImageDraw

# ---------------- 配置 ----------------
REMINDER_START_HOUR = 21
REMINDER_END_HOUR = 24
REPEAT_MINUTES = 1

APP_DATA_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "TimedShutdownTray"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
FLAG_FILE = APP_DATA_DIR / "shutdown.flag"


def log(msg: str) -> None:
    try:
        if sys.stderr is not None:
            print(msg, file=sys.stderr, flush=True)
    except Exception:
        pass


# ---------------- 工具函数 ----------------
def has_flag_today() -> bool:
    try:
        if not FLAG_FILE.exists():
            return False
        return FLAG_FILE.read_text().strip() == datetime.date.today().isoformat()
    except Exception:
        return False


def write_flag_today() -> None:
    try:
        FLAG_FILE.write_text(datetime.date.today().isoformat())
    except Exception as e:
        log(f"写标记失败: {e}")


def in_reminder_window(now=None) -> bool:
    now = now or datetime.datetime.now()
    return REMINDER_START_HOUR <= now.hour < REMINDER_END_HOUR


def do_shutdown() -> None:
    write_flag_today()
    try:
        subprocess.Popen(
            ["shutdown", "/s", "/t", "0"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        log(f"关机命令失败: {e}")


def create_tray_icon():
    img = Image.new("RGB", (64, 64), "white")
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill="#D32F2F")
    return img


def install_console_shutdown_handler():
    HandlerRoutine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def handler(ctrl_type):
        if ctrl_type == 6:  # CTRL_SHUTDOWN_EVENT
            if in_reminder_window():
                write_flag_today()
        return False

    h = HandlerRoutine(handler)
    try:
        ctypes.windll.kernel32.SetConsoleCtrlHandler(h, True)
    except Exception as e:
        log(f"注册关机处理器失败: {e}")
    return h


# ---------------- 托盘应用 ----------------
class TrayApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()

        self.icon = None
        self.reminder_active = False
        self.next_prompt_time = None
        self.entered_date = None

        # 跨线程标志
        self._quit_requested = False
        self._show_window_requested = False
        self._window_visible = False

        self._build_status_window()
        self._ctrl_handler = install_console_shutdown_handler()
        self._build_tray()
        self._set_startup()

        self.root.after(1000, self._tick)

    # ---------- 状态窗口 ----------
    def _build_status_window(self):
        self.root.title("定时关机助手")
        w, h = 380, 200
        self.root.resizable(False, False)

        # 居中
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

        self.status_label = tk.Label(
            self.root,
            text="正在读取状态...",
            font=("Microsoft YaHei", 13),
            justify="center",
            wraplength=350,
        )
        self.status_label.pack(expand=True, fill="both", padx=12, pady=12)

        # 点 × 只隐藏回托盘，不退出程序
        self.root.protocol("WM_DELETE_WINDOW", self._hide_window)

    def _show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._window_visible = True
        self._update_status_text()

    def _hide_window(self):
        self._window_visible = False
        self.root.withdraw()

    def _get_status_text(self, now: datetime.datetime) -> str:
        # 今天已经关过机
        if has_flag_today():
            return "✅ 今日的关机提醒已完成\n\n晚安！"

        # 21:00 之前 → 倒计时
        if now.hour < REMINDER_START_HOUR:
            target = now.replace(
                hour=REMINDER_START_HOUR, minute=0, second=0, microsecond=0
            )
            total = int((target - now).total_seconds())
            hh, rem = divmod(total, 3600)
            mm, ss = divmod(rem, 60)
            return (
                f"距离今晚 {REMINDER_START_HOUR:02d}:00 关机提醒\n"
                f"还有 {hh} 小时 {mm} 分 {ss} 秒"
            )

        # 21:00 ~ 24:00 → 提醒时段
        return "⚠ 已进入关机提醒时段\n请保存工作并关机"

    def _update_status_text(self):
        try:
            self.status_label.config(text=self._get_status_text(datetime.datetime.now()))
        except Exception as e:
            log(f"刷新窗口失败: {e}")

    # ---------- 托盘 ----------
    def _build_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("显示状态", self._request_show_window, default=True),
            pystray.MenuItem("退出", self._request_quit),
        )
        self.icon = pystray.Icon(
            "TimedShutdownTray",
            create_tray_icon(),
            "定时关机助手",
            menu,
        )
        threading.Thread(target=self.icon.run, daemon=True).start()

    def _set_startup(self):
        try:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}"'
            else:
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                launcher = str(pythonw) if pythonw.exists() else sys.executable
                script = os.path.abspath(sys.argv[0])
                cmd = f'"{launcher}" "{script}"'

            key = winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            )
            winreg.SetValueEx(key, "TimedShutdownTray", 0, winreg.REG_SZ, cmd)
            winreg.CloseKey(key)
            log(f"开机自启已设置: {cmd}")
        except Exception as e:
            log(f"设置开机自启失败: {e}")

    # ---------- 主循环 ----------
    def _tick(self):
        if self._quit_requested:
            self._do_quit()
            return

        if self._show_window_requested:
            self._show_window_requested = False
            self._show_window()

        try:
            self._check()
        except Exception as e:
            log(f"检查出错: {e}")

        if self._window_visible:
            self._update_status_text()

        self.root.after(1000, self._tick)

    def _check(self):
        now = datetime.datetime.now()

        if not in_reminder_window(now):
            self.reminder_active = False
            self.next_prompt_time = None
            self.entered_date = None
            return

        if has_flag_today():
            self.reminder_active = False
            self.next_prompt_time = None
            return

        if self.entered_date != now.date():
            self.entered_date = now.date()
            self.reminder_active = True
            self.next_prompt_time = now

        if not self.reminder_active:
            return

        if self.next_prompt_time is None or now >= self.next_prompt_time:
            self._show_reminder()

    def _show_reminder(self):
        self.next_prompt_time = None

        result = messagebox.askokcancel(
            "关机提醒",
            "现在是晚上 9 点，请及时保存工作并关机。\n\n"
            "点击「确定」立即关机；\n"
            "点击「取消」1 分钟后再次提醒。",
            icon="warning",
            default="ok",
        )

        if result:
            do_shutdown()
            self._quit_requested = True
        else:
            self.next_prompt_time = datetime.datetime.now() + datetime.timedelta(
                minutes=REPEAT_MINUTES
            )
            self.reminder_active = True

    # ---------- 跨线程请求 ----------
    def _request_show_window(self, icon=None, item=None):
        self._show_window_requested = True

    def _request_quit(self, icon=None, item=None):
        self._quit_requested = True

    def _do_quit(self):
        try:
            if self.icon:
                self.icon.stop()
        except Exception as e:
            log(f"停止托盘失败: {e}")
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    TrayApp().run()