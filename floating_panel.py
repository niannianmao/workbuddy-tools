"""WorkBuddy 悬浮球助手：纯圆球常驻、贴边自动隐藏、悬浮展开、单行精致列表与后台自动签到。

零外部依赖（仅使用 Python 标准库 tkinter + ctypes + signin.py）。
无需注册 Windows 任务计划程序或系统服务，打开悬浮球即可在后台自动签到。

启动方式：
  python floating_panel.py
  pythonw floating_panel.py
  或直接双击 start-panel.vbs（无黑框）
"""

import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta
import io
import json
import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import signin


APP_TITLE = "WorkBuddy 助手"
ORB_SIZE = 52
ORB_PEEK = 12          # 贴边隐藏时在屏幕边缘露出的像素宽度
EDGE_SNAP_DIST = 20    # 拖动松手时距屏幕左右边缘 <= 该值则自动吸附贴边
PANEL_WIDTH = 372
PANEL_HEIGHT = 432
CHROMA_KEY = "#010203"
DEFAULT_AUTO_HOURS = 4

# 现代深色 Slate 主题
BG_MAIN = "#0F1117"
BG_SURFACE = "#151822"
BG_CARD = "#191E2B"
BG_CARD_HOVER = "#21283B"
BG_CARD_ACTIVE = "#132622"
BG_CARD_ACTIVE_HOVER = "#17312B"
BG_INPUT = "#1E2433"
BG_BTN = "#232A3B"
BG_BTN_HOVER = "#2E3850"
BG_TOAST = "#1E293B"
BORDER_SUBTLE = "#232939"
BORDER_ACTIVE = "#1E5A46"
ORB_FILL = "#161B26"
ORB_RING = "#334155"

ACCENT = "#3B82F6"
ACCENT_HOVER = "#2563EB"
GOLD_BG = "#2B2212"
GOLD_FG = "#FBBF24"
SUCCESS = "#10B981"
SUCCESS_BG = "#0F2E25"
WARNING = "#F59E0B"
DANGER = "#EF4444"
DANGER_HOVER = "#DC2626"
TEXT_PRIMARY = "#F3F4F6"
TEXT_SECONDARY = "#9CA3AF"
TEXT_MUTED = "#64748B"

FONT_FAMILY = "Microsoft YaHei UI" if sys.platform == "win32" else (
    "PingFang SC" if sys.platform == "darwin" else "Sans"
)


# ---- Windows HiDPI 锐度适配 + 多显示器工作区坐标支持 ----

def _enable_hidpi_awareness():
    """在创建 Tk 窗口前启用 Windows DPI 感知，消除 125%/150%/200% 缩放屏文字发糊。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


if sys.platform == "win32":
    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
        ]


def _virtual_screen_bounds(root):
    """返回完整多屏虚拟桌面边界 (left, top, right, bottom)。"""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            left = user32.GetSystemMetrics(76)    # SM_XVIRTUALSCREEN
            top = user32.GetSystemMetrics(77)     # SM_YVIRTUALSCREEN
            width = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
            height = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _monitor_work_area_at(root, x, y):
    """返回包含坐标 (x, y) 的显示器工作区 (left, top, right, bottom)。"""
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            pt = wintypes.POINT(int(x), int(y))
            hmon = user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
            if hmon:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    r = info.rcWork
                    return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _config_path():
    return os.path.join(signin.accounts_dir(), "panel_config.json")


def _load_config():
    defaults = {
        "auto_signin": True,
        "interval_hours": DEFAULT_AUTO_HOURS,
        "orb_x": None,
        "orb_y": None,
        "dock_edge": None,  # "left" | "right" | None
    }
    path = _config_path()
    if not os.path.isfile(path):
        return defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            defaults.update({k: data[k] for k in defaults if k in data})
            # 兼容旧配置的 interval_minutes
            if "interval_hours" not in data and isinstance(data.get("interval_minutes"), (int, float)):
                defaults["interval_hours"] = max(1, min(24, int(round(data["interval_minutes"] / 60.0))))
    except (OSError, ValueError):
        pass
    try:
        defaults["interval_hours"] = max(1, min(24, int(defaults["interval_hours"])))
    except (TypeError, ValueError):
        defaults["interval_hours"] = DEFAULT_AUTO_HOURS
    return defaults


def _save_config(cfg):
    try:
        os.makedirs(signin.accounts_dir(), exist_ok=True)
        signin._atomic_write(
            _config_path(),
            (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )
    except OSError:
        pass


def _capture_signin_main(argv):
    """在内存里调用 signin.main(argv) 并捕获 JSON 汇报，避免阻塞或写乱 stdout。"""
    buf = io.StringIO()
    old_stdout = sys.stdout
    try:
        sys.stdout = buf
        code = signin.main(argv)
    finally:
        sys.stdout = old_stdout
    lines = [line.strip() for line in buf.getvalue().splitlines() if line.strip()]
    parsed = None
    for line in reversed(lines):
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
                break
            except ValueError:
                pass
    return code, parsed or {"result": "ERROR" if code else "OK", "report": buf.getvalue().strip() or "完成"}


def _result_badge(last_result):
    if not last_result:
        return "", TEXT_MUTED
    code = str(last_result).upper()
    if code in ("CLAIMED", "ALREADY", "OK", "GROWTH"):
        return ("已领" if code == "CLAIMED" else "已签"), SUCCESS
    if code in ("INACTIVE", "DEFERRED", "SKIPPED"):
        return "待下轮", TEXT_SECONDARY
    if code in ("EXPIRED", "AUTH_REJECTED", "FORBIDDEN", "AUTH_ERROR", "MISSING"):
        return "需重登", DANGER
    if code in ("NETWORK", "TIMEOUT"):
        return "重试", WARNING
    return last_result[:4], WARNING


def _fmt_credits(val):
    if val is None:
        return "--"
    if isinstance(val, float) and val.is_integer():
        val = int(val)
    return f"{val:,}" if isinstance(val, int) else f"{val:,.1f}"


class SingleInstanceLock:
    """防止重复启动多个悬浮球。"""

    def __init__(self):
        self._handle = None

    def acquire(self):
        try:
            os.makedirs(signin.accounts_dir(), exist_ok=True)
            path = os.path.join(signin.accounts_dir(), ".panel.lock")
            self._handle = open(path, "a+b")
            signin._try_lock(self._handle)
            return True
        except OSError:
            if self._handle:
                try:
                    self._handle.close()
                except OSError:
                    pass
                self._handle = None
            return False

    def release(self):
        if self._handle:
            signin._unlock(self._handle)
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None


class FloatingOrbApp:
    def __init__(self, root):
        self.root = root
        # HiDPI 缩放系数（100%=1.0, 125%=1.25, 150%=1.5），用于按物理像素自适应窗口与列宽
        try:
            self.scale = max(1.0, min(2.0, float(root.winfo_fpixels("1i")) / 96.0))
        except tk.TclError:
            self.scale = 1.0
        self.orb_size = self._px(ORB_SIZE)
        self.orb_peek = self._px(ORB_PEEK)
        self.edge_snap = self._px(EDGE_SNAP_DIST)
        self.panel_w = self._px(PANEL_WIDTH)
        self.panel_h = self._px(PANEL_HEIGHT)

        self.cfg = _load_config()
        self.busy = False
        self.logs = []
        self.next_auto_at = datetime.now() + timedelta(seconds=15) if self.cfg.get("auto_signin", True) else None
        self.last_midnight_date = datetime.now().date()
        self.panel_visible = False
        self._orb_hovered = False
        self._dragging = False
        self._drag_moved = False
        self._drag_origin = (0, 0)
        self._win_origin = (0, 0)
        self._drag_bounds = None
        self._hover_job = None
        self._hide_job = None
        self._dock_job = None
        self._anim_job = None
        self._toast_job = None
        self._modal_open = 0
        self._overlay = None
        self._accounts_cache = []
        self._total_credits = None
        self._client_status = {}
        self._active_menu = None

        # 贴边隐藏状态
        self._dock_edge = self.cfg.get("dock_edge") if self.cfg.get("dock_edge") in ("left", "right") else None
        self._edge_hidden = False
        self._orb_home_x = None
        self._orb_home_y = None

        # 渲染缓存、卡片实例复用与 Canvas 图元复用
        self._last_render_key = None
        self._last_refresh_at = 0.0
        self._orb_items = {}
        self._card_widgets = {}

        self._setup_orb_window()
        self._build_orb_ui()
        self._build_panel_window()
        self.refresh_data()

        if self._dock_edge:
            self._schedule_edge_hide(1400)

        # 启动后自动后台并发查一次全部账号积分
        self.root.after(1200, lambda: self.action_refresh_credits(silent=True))
        self._tick_scheduler()

    def _px(self, value):
        return max(1, int(round(value * self.scale)))

    # ---- 悬浮球窗口与贴边微动效 ----

    def _setup_orb_window(self):
        self.root.title(APP_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        if sys.platform == "win32":
            self.root.configure(bg=CHROMA_KEY)
            try:
                self.root.attributes("-transparentcolor", CHROMA_KEY)
            except tk.TclError:
                self.root.configure(bg=BG_MAIN)
        else:
            self.root.configure(bg=BG_MAIN)

        vl, vt, vr, vb = _virtual_screen_bounds(self.root)
        x = self.cfg.get("orb_x")
        y = self.cfg.get("orb_y")
        if (not isinstance(x, int) or not isinstance(y, int)
                or x < vl - self.orb_size or x > vr
                or y < vt or y > vb - self.orb_size):
            ml, mt, mr, mb = _monitor_work_area_at(self.root, 0, 0)
            x = mr - self.orb_size
            y = max(mt + 60, mt + int((mb - mt) * 0.28))
            self._dock_edge = "right"
        self._orb_home_x = x
        self._orb_home_y = y
        self.root.geometry(f"{self.orb_size}x{self.orb_size}+{x}+{y}")

    def _build_orb_ui(self):
        canvas_bg = CHROMA_KEY if sys.platform == "win32" else BG_MAIN
        self.orb_canvas = tk.Canvas(
            self.root, width=self.orb_size, height=self.orb_size,
            bg=canvas_bg, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.orb_canvas.pack(fill="both", expand=True)

        self.orb_menu = tk.Menu(
            self.root, tearoff=0, bg=BG_CARD, fg=TEXT_PRIMARY,
            activebackground=ACCENT, activeforeground=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9), bd=0
        )
        self.quick_switch_menu = tk.Menu(
            self.orb_menu, tearoff=0, bg=BG_CARD, fg=TEXT_PRIMARY,
            activebackground=ACCENT, activeforeground=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9), bd=0
        )
        self.orb_menu.add_cascade(label="快速切号", menu=self.quick_switch_menu)
        self.orb_menu.add_separator()
        self.orb_menu.add_command(label="全部签到", command=lambda: self.run_signin_async(None))
        self.orb_menu.add_command(label="刷新全部积分", command=lambda: self.action_refresh_credits(silent=False))
        self.orb_menu.add_command(label="查看运行日志", command=self.show_logs_dialog)
        self.orb_menu.add_separator()
        self.orb_menu.add_command(label="退出悬浮球", command=self.on_close)

        self.orb_canvas.bind("<Enter>", self._on_orb_enter)
        self.orb_canvas.bind("<Leave>", self._on_orb_leave)
        self.orb_canvas.bind("<ButtonPress-1>", self._on_orb_press)
        self.orb_canvas.bind("<B1-Motion>", self._on_orb_motion)
        self.orb_canvas.bind("<ButtonRelease-1>", self._on_orb_release)
        self.orb_canvas.bind("<Button-3>", self._on_orb_right_click)

        self._init_orb_canvas_items()
        self._draw_orb()

    def _init_orb_canvas_items(self):
        c = self.orb_canvas
        s = self.orb_size
        pad = self._px(3)
        ring_w = max(2, int(round(2.4 * self.scale)))
        self._orb_items["ring"] = c.create_oval(
            pad, pad, s - pad, s - pad,
            fill=ORB_FILL, outline=ORB_RING, width=ring_w
        )
        self._orb_items["label"] = c.create_text(
            s / 2, s / 2,
            text="WB", fill=TEXT_PRIMARY,
            font=(FONT_FAMILY, 11, "bold")
        )
        self._orb_items["dot"] = c.create_oval(
            s - self._px(15), s - self._px(15), s - self._px(5), s - self._px(5),
            fill=TEXT_MUTED, outline=ORB_FILL, width=max(1, self._px(2))
        )
        self._orb_items["badge_bg"] = c.create_oval(
            s - self._px(19), self._px(2), s - self._px(2), self._px(19),
            fill=ACCENT, outline=ORB_FILL, width=max(1, int(round(1.5 * self.scale))), state="hidden"
        )
        self._orb_items["badge_txt"] = c.create_text(
            s - self._px(10.5), self._px(10.5), text="",
            fill=TEXT_PRIMARY, font=(FONT_FAMILY, 7, "bold"), state="hidden"
        )

    def _draw_orb(self):
        if not self._orb_items:
            return
        c = self.orb_canvas
        ring_color = ACCENT if (self._orb_hovered or self.panel_visible) else (
            ACCENT if self._edge_hidden else ORB_RING
        )
        dot_color = SUCCESS if self._client_status.get("logged_in") else TEXT_MUTED
        c.itemconfigure(self._orb_items["ring"], outline=ring_color)
        c.itemconfigure(self._orb_items["dot"], fill=dot_color)
        count = len(self._accounts_cache)
        if count > 0 and not self._edge_hidden:
            badge = str(count) if count < 10 else "9+"
            c.itemconfigure(self._orb_items["badge_bg"], state="normal")
            c.itemconfigure(self._orb_items["badge_txt"], text=badge, state="normal")
        else:
            c.itemconfigure(self._orb_items["badge_bg"], state="hidden")
            c.itemconfigure(self._orb_items["badge_txt"], state="hidden")

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.root.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def _animate_orb_x(self, target_x, y, on_done=None, steps=5, interval_ms=12):
        """轻量 5 帧 ease-out 贴边滑出/缩回微动效（总计 ~60ms，空闲 0 CPU）。"""
        self._cancel_anim()
        start_x = self.root.winfo_x()
        if start_x == target_x:
            if on_done:
                on_done()
            return

        def step(frame):
            t = frame / float(steps)
            ease = 1.0 - (1.0 - t) * (1.0 - t)
            cur_x = int(round(start_x + (target_x - start_x) * ease))
            try:
                self.root.geometry(f"{self.orb_size}x{self.orb_size}+{cur_x}+{y}")
            except tk.TclError:
                self._anim_job = None
                return
            if frame < steps:
                self._anim_job = self.root.after(interval_ms, lambda: step(frame + 1))
            else:
                self._anim_job = None
                if on_done:
                    on_done()

        step(1)

    def _cancel_edge_hide(self):
        if self._dock_job is not None:
            try:
                self.root.after_cancel(self._dock_job)
            except tk.TclError:
                pass
            self._dock_job = None

    def _schedule_edge_hide(self, delay=550):
        if not self._dock_edge or self._edge_hidden or self.panel_visible or self._dragging or self._modal_open > 0:
            return
        self._cancel_edge_hide()
        self._dock_job = self.root.after(delay, self._apply_edge_hide)

    def _apply_edge_hide(self):
        self._dock_job = None
        if not self._dock_edge or self.panel_visible or self._dragging or self._orb_hovered or self._modal_open > 0:
            return
        if self._pointer_inside_rect(self.root, margin=4):
            return
        hx = self._orb_home_x if self._orb_home_x is not None else self.root.winfo_x()
        hy = self._orb_home_y if self._orb_home_y is not None else self.root.winfo_y()
        ml, mt, mr, mb = _monitor_work_area_at(self.root, hx + self.orb_size // 2, hy + self.orb_size // 2)
        if self._dock_edge == "left":
            hidden_x = ml - self.orb_size + self.orb_peek
        else:
            hidden_x = mr - self.orb_peek
        self._edge_hidden = True
        self._draw_orb()
        self._animate_orb_x(hidden_x, hy)

    def _reveal_from_edge(self):
        self._cancel_edge_hide()
        if not self._edge_hidden:
            return
        hx = self._orb_home_x if self._orb_home_x is not None else self.root.winfo_x()
        hy = self._orb_home_y if self._orb_home_y is not None else self.root.winfo_y()
        self._edge_hidden = False
        self._draw_orb()
        self._animate_orb_x(hx, hy)

    def _snap_to_monitor_edge(self):
        """松手后检查是否靠近当前显示器左右边缘，靠近则自动吸附并启用贴边隐藏。"""
        self._cancel_anim()
        ox = self.root.winfo_x()
        oy = self.root.winfo_y()
        ml, mt, mr, mb = _monitor_work_area_at(self.root, ox + self.orb_size // 2, oy + self.orb_size // 2)
        oy = max(mt, min(oy, mb - self.orb_size))
        if abs(ox - ml) <= self.edge_snap:
            ox = ml
            self._dock_edge = "left"
        elif abs((ox + self.orb_size) - mr) <= self.edge_snap:
            ox = mr - self.orb_size
            self._dock_edge = "right"
        else:
            self._dock_edge = None
        self._edge_hidden = False
        self._orb_home_x = ox
        self._orb_home_y = oy
        self.root.geometry(f"{self.orb_size}x{self.orb_size}+{ox}+{oy}")
        self.cfg["orb_x"] = ox
        self.cfg["orb_y"] = oy
        self.cfg["dock_edge"] = self._dock_edge
        _save_config(self.cfg)
        if self._dock_edge:
            self._schedule_edge_hide(650)

    def _on_orb_enter(self, _event):
        self._orb_hovered = True
        self._reveal_from_edge()
        self._draw_orb()

    def _on_orb_leave(self, _event):
        self._orb_hovered = False
        self._draw_orb()
        if not self.panel_visible:
            self._schedule_edge_hide(500)

    def _on_orb_press(self, _event):
        self._dragging = True
        self._drag_moved = False
        self._cancel_anim()
        self._reveal_from_edge()
        px, py = self.root.winfo_pointerxy()
        self._drag_origin = (px, py)
        self._win_origin = (self.root.winfo_x(), self.root.winfo_y())
        self._drag_bounds = _virtual_screen_bounds(self.root)

    def _on_orb_motion(self, _event):
        if not self._dragging:
            return
        px, py = self.root.winfo_pointerxy()
        dx = px - self._drag_origin[0]
        dy = py - self._drag_origin[1]
        if abs(dx) > 4 or abs(dy) > 4:
            if not self._drag_moved:
                self._drag_moved = True
                if self.panel_visible:
                    self.hide_panel()
            vl, vt, vr, vb = self._drag_bounds or _virtual_screen_bounds(self.root)
            nx = max(vl, min(self._win_origin[0] + dx, vr - self.orb_size))
            ny = max(vt, min(self._win_origin[1] + dy, vb - self.orb_size))
            self.root.geometry(f"{self.orb_size}x{self.orb_size}+{nx}+{ny}")

    def _on_orb_release(self, _event):
        was_moved = self._drag_moved
        self._dragging = False
        self._drag_moved = False
        self._drag_bounds = None
        if was_moved:
            self._snap_to_monitor_edge()
        else:
            # 单击圆球切换展开 / 收起面板
            self.toggle_panel()

    def _rebuild_quick_switch_menu(self):
        self.quick_switch_menu.delete(0, "end")
        if not self._accounts_cache:
            self.quick_switch_menu.add_command(label="（暂无已绑定账号）", state="disabled")
            return
        active_uid = self._client_status.get("uid_full") or ""
        for acc in self._accounts_cache:
            name = acc["name"]
            is_cur = bool(active_uid and acc.get("uid_full") == active_uid)
            cred = _fmt_credits(acc.get("credits"))
            label = f"✓ {name}  ({cred})" if is_cur else f"   {name}  ({cred})"
            self.quick_switch_menu.add_command(
                label=label,
                state="disabled" if is_cur else "normal",
                command=lambda n=name: self.request_switch(n),
            )

    def _on_orb_right_click(self, event):
        self._cancel_hover()
        self._reveal_from_edge()
        self._rebuild_quick_switch_menu()
        self._begin_modal()
        try:
            self.orb_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.orb_menu.grab_release()
            self._end_modal()

    # ---- 悬浮展开 / 移出自动收起（多屏安全） ----

    def _cancel_hover(self):
        if self._hover_job is not None:
            try:
                self.root.after_cancel(self._hover_job)
            except tk.TclError:
                pass
            self._hover_job = None

    def _cancel_hide(self):
        if self._hide_job is not None:
            try:
                self.root.after_cancel(self._hide_job)
            except tk.TclError:
                pass
            self._hide_job = None

    def _schedule_hide_check(self, delay=360):
        if self._modal_open > 0 or self._overlay is not None or not self.panel_visible:
            return
        self._cancel_hide()
        self._hide_job = self.root.after(delay, self._check_pointer_and_hide)

    def _pointer_inside_rect(self, win, margin=10):
        try:
            px, py = self.root.winfo_pointerxy()
            wx = win.winfo_rootx()
            wy = win.winfo_rooty()
            ww = win.winfo_width()
            wh = win.winfo_height()
            return (wx - margin) <= px <= (wx + ww + margin) and (wy - margin) <= py <= (wy + wh + margin)
        except tk.TclError:
            return False

    def _check_pointer_and_hide(self):
        self._hide_job = None
        if self._modal_open > 0 or self._overlay is not None or not self.panel_visible:
            return
        try:
            if self.panel.focus_get() == self.hours_entry:
                return
        except tk.TclError:
            pass
        if self._pointer_inside_rect(self.root) or self._pointer_inside_rect(self.panel):
            return
        self.hide_panel()

    def _begin_modal(self):
        self._modal_open += 1
        self._cancel_hide()
        self._cancel_edge_hide()

    def _end_modal(self):
        self._modal_open = max(0, self._modal_open - 1)
        if self.panel_visible:
            try:
                self.panel.focus_force()
            except tk.TclError:
                pass
        else:
            self._schedule_edge_hide(600)

    # ---- UI 辅助组件 ----

    def _make_btn(self, parent, text, command, bg=BG_BTN, fg=TEXT_PRIMARY,
                  hover=BG_BTN_HOVER, padx=10, pady=4, font_size=9, bold=False, width=None):
        weight = "bold" if bold else "normal"
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=padx,
            pady=pady,
            font=(FONT_FAMILY, font_size, weight),
            width=width,
        )
        btn._base_bg = bg
        btn._hover_bg = hover
        btn.bind("<Enter>", lambda _e, b=btn: b.configure(bg=b._hover_bg))
        btn.bind("<Leave>", lambda _e, b=btn: b.configure(bg=b._base_bg))
        return btn

    def _set_btn_colors(self, btn, bg, hover, fg=None):
        btn._base_bg = bg
        btn._hover_bg = hover
        cfg = {"bg": bg, "activebackground": hover}
        if fg is not None:
            cfg["fg"] = fg
            cfg["activeforeground"] = fg
        btn.configure(**cfg)

    # ---- 紧凑精致悬浮面板 ----

    def _build_panel_window(self):
        self.panel = tk.Toplevel(self.root)
        self.panel.title(APP_TITLE)
        self.panel.overrideredirect(True)
        self.panel.attributes("-topmost", True)
        self.panel.configure(bg=BORDER_SUBTLE)
        self.panel.withdraw()
        self.panel.bind("<FocusOut>", self._on_panel_focus_out)

        self.shell = tk.Frame(self.panel, bg=BG_MAIN)
        self.shell.pack(fill="both", expand=True, padx=1, pady=1)

        # ===== 1. 顶部精简状态栏 =====
        header = tk.Frame(self.shell, bg=BG_SURFACE)
        header.pack(fill="x")

        header_inner = tk.Frame(header, bg=BG_SURFACE)
        header_inner.pack(fill="x", padx=12, pady=(10, 9))

        left_head = tk.Frame(header_inner, bg=BG_SURFACE)
        left_head.pack(side="left", fill="x", expand=True)

        title_row = tk.Frame(left_head, bg=BG_SURFACE)
        title_row.pack(fill="x")

        tk.Label(
            title_row, text="WorkBuddy", bg=BG_SURFACE, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 10, "bold")
        ).pack(side="left")

        self.total_credits_pill = tk.Label(
            title_row, text="✦ --", bg=GOLD_BG, fg=GOLD_FG,
            font=(FONT_FAMILY, 8, "bold"), padx=6, pady=1
        )
        self.total_credits_pill.pack(side="left", padx=(7, 0))

        self.count_pill = tk.Label(
            title_row, text="0号", bg=BG_BTN, fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 7), padx=5, pady=1
        )
        self.count_pill.pack(side="left", padx=(5, 0))

        self.client_line_lbl = tk.Label(
            left_head, text="检测中…", bg=BG_SURFACE, fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 8), anchor="w"
        )
        self.client_line_lbl.pack(fill="x", pady=(2, 0))

        right_head = tk.Frame(header_inner, bg=BG_SURFACE)
        right_head.pack(side="right", anchor="n")

        self._make_btn(
            right_head, "↻", lambda: self.action_refresh_credits(silent=False),
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=5, pady=1, font_size=10
        ).pack(side="left", padx=1)

        self._make_btn(
            right_head, "—", self.hide_panel,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=5, pady=1, font_size=9
        ).pack(side="left", padx=1)

        self._make_btn(
            right_head, "×", self.on_close,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=DANGER, padx=6, pady=1, font_size=10
        ).pack(side="left", padx=(1, 0))

        tk.Frame(self.shell, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        # ===== 2. 快捷动作条（绑定 / 导入 / 导出） =====
        toolbar = tk.Frame(self.shell, bg=BG_MAIN)
        toolbar.pack(fill="x", padx=10, pady=(8, 7))
        toolbar.grid_columnconfigure((0, 1, 2), weight=1, uniform="tb")

        self._make_btn(
            toolbar, "+ 绑定", self.open_bind_overlay,
            bg=BG_CARD, fg=TEXT_PRIMARY, hover=BG_CARD_HOVER, padx=4, pady=4, font_size=8
        ).grid(row=0, column=0, sticky="ew", padx=(0, 3))

        self._make_btn(
            toolbar, "↓ 导入", self.action_import_batch,
            bg=BG_CARD, fg=TEXT_PRIMARY, hover=BG_CARD_HOVER, padx=4, pady=4, font_size=8
        ).grid(row=0, column=1, sticky="ew", padx=2)

        self._make_btn(
            toolbar, "↑ 导出", self.open_export_overlay,
            bg=BG_CARD, fg=TEXT_PRIMARY, hover=BG_CARD_HOVER, padx=4, pady=4, font_size=8
        ).grid(row=0, column=2, sticky="ew", padx=(3, 0))

        # ===== 3. 精致单行账号列表 =====
        list_wrap = tk.Frame(self.shell, bg=BG_MAIN)
        list_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.canvas = tk.Canvas(list_wrap, bg=BG_MAIN, highlightthickness=0, bd=0)
        self.accounts_inner = tk.Frame(self.canvas, bg=BG_MAIN)

        self.accounts_inner.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas_window = self.canvas.create_window((0, 0), window=self.accounts_inner, anchor="nw")
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self.canvas_window, width=e.width)
        )
        self.canvas.pack(fill="both", expand=True)
        self.panel.bind("<MouseWheel>", self._on_mousewheel)

        # ===== 4. 舒适底栏：全部签到 + 自动签到开关 + 自定义小时输入 =====
        tk.Frame(self.shell, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        footer = tk.Frame(self.shell, bg=BG_SURFACE)
        footer.pack(fill="x", side="bottom")

        foot_row = tk.Frame(footer, bg=BG_SURFACE)
        foot_row.pack(fill="x", padx=12, pady=10)

        self.signin_all_btn = self._make_btn(
            foot_row, "✦ 全部签到", lambda: self.run_signin_async(None),
            bg=ACCENT, hover=ACCENT_HOVER, padx=14, pady=6, font_size=9, bold=True
        )
        self.signin_all_btn.pack(side="left")

        auto_group = tk.Frame(foot_row, bg=BG_SURFACE)
        auto_group.pack(side="right")

        self.auto_toggle_btn = self._make_btn(
            auto_group, "", self.toggle_auto_signin,
            bg=SUCCESS_BG, fg=SUCCESS, hover="#163F33", padx=11, pady=6, font_size=9, bold=True
        )
        self.auto_toggle_btn.pack(side="left", padx=(0, 6))

        # 自定义小时输入胶囊：每 [ 4 ] h
        hour_box = tk.Frame(auto_group, bg=BG_INPUT, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        hour_box.pack(side="left")

        tk.Label(
            hour_box, text="每", bg=BG_INPUT, fg=TEXT_MUTED,
            font=(FONT_FAMILY, 8), padx=4
        ).pack(side="left")

        self.hours_var = tk.StringVar(value=str(self.cfg.get("interval_hours", DEFAULT_AUTO_HOURS)))
        self.hours_entry = tk.Entry(
            hour_box, textvariable=self.hours_var, width=3, justify="center",
            bg=BG_INPUT, fg=TEXT_PRIMARY, insertbackground=ACCENT,
            relief="flat", bd=0, font=(FONT_FAMILY, 9, "bold")
        )
        self.hours_entry.pack(side="left", pady=5)
        self.hours_entry.bind("<FocusIn>", lambda _e: (self._cancel_hide(), hour_box.configure(highlightbackground=ACCENT)))
        self.hours_entry.bind("<FocusOut>", lambda _e: (hour_box.configure(highlightbackground=BORDER_SUBTLE), self.commit_interval_hours()))
        self.hours_entry.bind("<Return>", lambda _e: (self.commit_interval_hours(), self.panel.focus_set()))

        tk.Label(
            hour_box, text="时", bg=BG_INPUT, fg=TEXT_MUTED,
            font=(FONT_FAMILY, 8), padx=4
        ).pack(side="left")

        self._sync_auto_button()

        # 轻量浮层 Toast
        self.toast_lbl = tk.Label(
            self.shell, text="", bg=BG_TOAST, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 8), padx=10, pady=4,
            highlightbackground=ACCENT, highlightthickness=1
        )

    def _sync_auto_button(self):
        enabled = bool(self.cfg.get("auto_signin", True))
        if enabled:
            self.auto_toggle_btn.configure(text="● 自动签到")
            self._set_btn_colors(self.auto_toggle_btn, SUCCESS_BG, "#163F33", SUCCESS)
        else:
            self.auto_toggle_btn.configure(text="○ 自动签到")
            self._set_btn_colors(self.auto_toggle_btn, BG_BTN, BG_BTN_HOVER, TEXT_MUTED)

    def toggle_auto_signin(self):
        enabled = not bool(self.cfg.get("auto_signin", True))
        self.cfg["auto_signin"] = enabled
        _save_config(self.cfg)
        self._sync_auto_button()
        if enabled:
            hours = int(self.cfg.get("interval_hours", DEFAULT_AUTO_HOURS))
            self.next_auto_at = datetime.now() + timedelta(hours=hours)
            self._show_toast(f"已开启自动签到（每 {hours} 小时）")
        else:
            self.next_auto_at = None
            self._show_toast("已关闭自动签到")

    def commit_interval_hours(self):
        raw = self.hours_var.get().strip()
        try:
            val = int(raw)
        except ValueError:
            val = int(self.cfg.get("interval_hours", DEFAULT_AUTO_HOURS))
        val = max(1, min(24, val))
        self.hours_var.set(str(val))
        if val != int(self.cfg.get("interval_hours", DEFAULT_AUTO_HOURS)):
            self.cfg["interval_hours"] = val
            _save_config(self.cfg)
            if self.cfg.get("auto_signin", True):
                self.next_auto_at = datetime.now() + timedelta(hours=val)
            self._show_toast(f"自动签到间隔已设为每 {val} 小时")

    def _show_toast(self, msg, duration_ms=2400):
        short = msg if len(msg) <= 32 else msg[:31] + "…"
        self.toast_lbl.configure(text=short)
        if self.panel_visible:
            self.toast_lbl.place(relx=0.5, rely=1.0, y=-48, anchor="s")
            self.toast_lbl.lift()
        if self._toast_job is not None:
            try:
                self.root.after_cancel(self._toast_job)
            except tk.TclError:
                pass
        self._toast_job = self.root.after(duration_ms, self._hide_toast)

    def _hide_toast(self):
        self._toast_job = None
        try:
            self.toast_lbl.place_forget()
        except tk.TclError:
            pass

    def _on_mousewheel(self, event):
        if self.panel_visible and self._overlay is None:
            bbox = self.canvas.bbox("all")
            if bbox and bbox[3] > self.canvas.winfo_height():
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ---- 统一暗色内嵌弹层（绑定 / 导出 / 解绑确认） ----

    def _close_overlay(self):
        if self._overlay is not None:
            try:
                self._overlay.destroy()
            except tk.TclError:
                pass
            self._overlay = None
            self._schedule_hide_check(420)

    def open_bind_overlay(self):
        self._client_status = signin.current_client_status(edition=signin.EDITION_CN)
        if not self._client_status.get("logged_in"):
            self._show_toast("未检测到 WorkBuddy 当前登录会话")
            return
        self._close_overlay()
        self._cancel_hide()

        overlay = tk.Frame(self.shell, bg=BG_MAIN)
        overlay.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        overlay.lift()
        self._overlay = overlay

        top = tk.Frame(overlay, bg=BG_SURFACE)
        top.pack(fill="x")
        top_in = tk.Frame(top, bg=BG_SURFACE)
        top_in.pack(fill="x", padx=12, pady=9)
        tk.Label(
            top_in, text="绑定当前登录账号", bg=BG_SURFACE, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        self._make_btn(
            top_in, "×", self._close_overlay,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=6, pady=1, font_size=10
        ).pack(side="right")
        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        body = tk.Frame(overlay, bg=BG_MAIN)
        body.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(
            body, text="账号名称", bg=BG_MAIN, fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 8), anchor="w"
        ).pack(fill="x", pady=(0, 5))

        default_name = self._client_status.get("bound_name") or ""
        name_var = tk.StringVar(value=default_name)

        entry_wrap = tk.Frame(body, bg=BG_INPUT, highlightbackground=ACCENT, highlightthickness=1)
        entry_wrap.pack(fill="x")
        name_entry = tk.Entry(
            entry_wrap, textvariable=name_var,
            bg=BG_INPUT, fg=TEXT_PRIMARY, insertbackground=ACCENT,
            relief="flat", bd=0, font=(FONT_FAMILY, 9)
        )
        name_entry.pack(fill="x", padx=9, pady=7)
        name_entry.focus_set()
        name_entry.icursor("end")

        tk.Label(
            body, text="保存当前 WorkBuddy 桌面端登录态为独立快照",
            bg=BG_MAIN, fg=TEXT_MUTED, font=(FONT_FAMILY, 8), anchor="w"
        ).pack(fill="x", pady=(7, 0))

        err_lbl = tk.Label(
            body, text="", bg=BG_MAIN, fg=WARNING,
            font=(FONT_FAMILY, 8), anchor="w", wraplength=PANEL_WIDTH - 36, justify="left"
        )
        err_lbl.pack(fill="x", pady=(8, 0))

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")
        foot = tk.Frame(overlay, bg=BG_SURFACE)
        foot.pack(fill="x", side="bottom")
        btn_bar = tk.Frame(foot, bg=BG_SURFACE)
        btn_bar.pack(fill="x", padx=12, pady=8)

        self._make_btn(
            btn_bar, "取消", self._close_overlay,
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=12, pady=4, font_size=8
        ).pack(side="left")

        need_force = {"flag": False}

        def submit(force_override=False):
            name = name_var.get().strip()
            if not name:
                err_lbl.configure(text="请输入账号名称", fg=DANGER)
                return
            auth_file = self._client_status.get("auth_file") or None
            use_force = bool(force_override or need_force["flag"] or (default_name and name == default_name))
            try:
                res = signin.bind_account(name, source=auth_file, force=use_force)
                self._close_overlay()
                self._log(res["report"])
                self.refresh_data(force_render=True)
                self.root.after(300, lambda: self.action_refresh_credits(silent=True))
            except signin.AccountsError as e:
                msg = str(e)
                if not use_force and ("已绑定" in msg or "重复" in msg):
                    need_force["flag"] = True
                    err_lbl.configure(text=f"{msg}。再次点击右侧按钮将覆盖更新。", fg=WARNING)
                    confirm_btn.configure(text="覆盖更新")
                else:
                    err_lbl.configure(text=msg, fg=DANGER)

        confirm_btn = self._make_btn(
            btn_bar, "确认绑定", lambda: submit(False),
            bg=ACCENT, hover=ACCENT_HOVER, padx=14, pady=4, font_size=8, bold=True
        )
        confirm_btn.pack(side="right")

        name_entry.bind("<Return>", lambda _e: submit(False))
        name_entry.bind("<Escape>", lambda _e: self._close_overlay())

    def open_rename_overlay(self, old_name):
        """统一暗色风格的内嵌重命名弹窗，保留原排序、快照与积分缓存。"""
        self._close_overlay()
        self._cancel_hide()

        overlay = tk.Frame(self.shell, bg=BG_MAIN)
        overlay.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        overlay.lift()
        self._overlay = overlay

        top = tk.Frame(overlay, bg=BG_SURFACE)
        top.pack(fill="x")
        top_in = tk.Frame(top, bg=BG_SURFACE)
        top_in.pack(fill="x", padx=12, pady=9)
        tk.Label(
            top_in, text="重命名账号", bg=BG_SURFACE, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        self._make_btn(
            top_in, "×", self._close_overlay,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=6, pady=1, font_size=10
        ).pack(side="right")
        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        body = tk.Frame(overlay, bg=BG_MAIN)
        body.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(
            body, text=f"将「{old_name}」重命名为", bg=BG_MAIN, fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 8), anchor="w"
        ).pack(fill="x", pady=(0, 5))

        name_var = tk.StringVar(value=old_name)
        entry_wrap = tk.Frame(body, bg=BG_INPUT, highlightbackground=ACCENT, highlightthickness=1)
        entry_wrap.pack(fill="x")
        name_entry = tk.Entry(
            entry_wrap, textvariable=name_var,
            bg=BG_INPUT, fg=TEXT_PRIMARY, insertbackground=ACCENT,
            relief="flat", bd=0, font=(FONT_FAMILY, 9)
        )
        name_entry.pack(fill="x", padx=9, pady=7)
        name_entry.focus_set()
        name_entry.selection_range(0, "end")

        err_lbl = tk.Label(
            body, text="", bg=BG_MAIN, fg=DANGER,
            font=(FONT_FAMILY, 8), anchor="w", wraplength=self.panel_w - 36, justify="left"
        )
        err_lbl.pack(fill="x", pady=(8, 0))

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")
        foot = tk.Frame(overlay, bg=BG_SURFACE)
        foot.pack(fill="x", side="bottom")
        btn_bar = tk.Frame(foot, bg=BG_SURFACE)
        btn_bar.pack(fill="x", padx=12, pady=8)

        self._make_btn(
            btn_bar, "取消", self._close_overlay,
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=12, pady=4, font_size=8
        ).pack(side="left")

        def submit():
            new_name = name_var.get().strip()
            if not new_name:
                err_lbl.configure(text="请输入新名称")
                return
            try:
                res = signin.rename_account(old_name, new_name)
                self._close_overlay()
                self._log(res["report"])
                self.refresh_data(force_render=True)
            except signin.AccountsError as e:
                err_lbl.configure(text=str(e))

        self._make_btn(
            btn_bar, "确认修改", submit,
            bg=ACCENT, hover=ACCENT_HOVER, padx=14, pady=4, font_size=8, bold=True
        ).pack(side="right")

        name_entry.bind("<Return>", lambda _e: submit())
        name_entry.bind("<Escape>", lambda _e: self._close_overlay())

    def open_unbound_guard_overlay(self, target_name):
        """切号前未绑定防呆保护：检测到桌面端当前号尚未绑定时，提供先保存再切或直接切。"""
        if not self.panel_visible:
            self.show_panel()
        self._close_overlay()
        self._cancel_hide()

        overlay = tk.Frame(self.shell, bg=BG_MAIN)
        overlay.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        overlay.lift()
        self._overlay = overlay

        top = tk.Frame(overlay, bg=BG_SURFACE)
        top.pack(fill="x")
        top_in = tk.Frame(top, bg=BG_SURFACE)
        top_in.pack(fill="x", padx=12, pady=9)
        tk.Label(
            top_in, text="当前登录账号尚未绑定", bg=BG_SURFACE, fg=WARNING,
            font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        self._make_btn(
            top_in, "×", self._close_overlay,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=6, pady=1, font_size=10
        ).pack(side="right")
        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        body = tk.Frame(overlay, bg=BG_MAIN)
        body.pack(fill="both", expand=True, padx=14, pady=14)

        tk.Label(
            body,
            text=f"切换到「{target_name}」会覆盖当前桌面端会话。\n可先给当前号起个名字顺手保存，避免丢失：",
            bg=BG_MAIN, fg=TEXT_SECONDARY, font=(FONT_FAMILY, 8),
            anchor="w", justify="left", wraplength=self.panel_w - 36
        ).pack(fill="x", pady=(0, 8))

        name_var = tk.StringVar(value="")
        entry_wrap = tk.Frame(body, bg=BG_INPUT, highlightbackground=ACCENT, highlightthickness=1)
        entry_wrap.pack(fill="x")
        name_entry = tk.Entry(
            entry_wrap, textvariable=name_var,
            bg=BG_INPUT, fg=TEXT_PRIMARY, insertbackground=ACCENT,
            relief="flat", bd=0, font=(FONT_FAMILY, 9)
        )
        name_entry.pack(fill="x", padx=9, pady=7)
        name_entry.focus_set()

        err_lbl = tk.Label(
            body, text="", bg=BG_MAIN, fg=DANGER,
            font=(FONT_FAMILY, 8), anchor="w", wraplength=self.panel_w - 36, justify="left"
        )
        err_lbl.pack(fill="x", pady=(8, 0))

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")
        foot = tk.Frame(overlay, bg=BG_SURFACE)
        foot.pack(fill="x", side="bottom")
        btn_bar = tk.Frame(foot, bg=BG_SURFACE)
        btn_bar.pack(fill="x", padx=12, pady=8)

        self._make_btn(
            btn_bar, "取消", self._close_overlay,
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=10, pady=4, font_size=8
        ).pack(side="left")

        def switch_directly():
            self._close_overlay()
            self._execute_switch(target_name)

        self._make_btn(
            btn_bar, "直接切换", switch_directly,
            bg=BG_BTN, fg=WARNING, hover=BG_BTN_HOVER, padx=10, pady=4, font_size=8
        ).pack(side="left", padx=(6, 0))

        def save_and_switch():
            save_name = name_var.get().strip()
            if not save_name:
                err_lbl.configure(text="请输入当前账号名称，或点击「直接切换」")
                return
            auth_file = self._client_status.get("auth_file") or None
            try:
                signin.bind_account(save_name, source=auth_file, force=False)
                self._close_overlay()
                self.refresh_data(force_render=True)
                self._execute_switch(target_name)
            except signin.AccountsError as e:
                err_lbl.configure(text=str(e))

        self._make_btn(
            btn_bar, "保存并切号", save_and_switch,
            bg=ACCENT, hover=ACCENT_HOVER, padx=12, pady=4, font_size=8, bold=True
        ).pack(side="right")

        name_entry.bind("<Return>", lambda _e: save_and_switch())
        name_entry.bind("<Escape>", lambda _e: self._close_overlay())

    def open_unbind_overlay(self, name):
        self._close_overlay()
        self._cancel_hide()

        overlay = tk.Frame(self.shell, bg=BG_MAIN)
        overlay.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        overlay.lift()
        self._overlay = overlay

        top = tk.Frame(overlay, bg=BG_SURFACE)
        top.pack(fill="x")
        top_in = tk.Frame(top, bg=BG_SURFACE)
        top_in.pack(fill="x", padx=12, pady=9)
        tk.Label(
            top_in, text="解绑账号", bg=BG_SURFACE, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")
        self._make_btn(
            top_in, "×", self._close_overlay,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=6, pady=1, font_size=10
        ).pack(side="right")
        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        body = tk.Frame(overlay, bg=BG_MAIN)
        body.pack(fill="both", expand=True, padx=14, pady=20)

        tk.Label(
            body, text=f"确定解绑「{name}」吗？",
            bg=BG_MAIN, fg=TEXT_PRIMARY, font=(FONT_FAMILY, 9, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            body, text="将删除该账号在本地保存的凭据快照，不影响桌面端当前登录。",
            bg=BG_MAIN, fg=TEXT_SECONDARY, font=(FONT_FAMILY, 8),
            anchor="w", wraplength=PANEL_WIDTH - 36, justify="left"
        ).pack(fill="x", pady=(6, 0))

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")
        foot = tk.Frame(overlay, bg=BG_SURFACE)
        foot.pack(fill="x", side="bottom")
        btn_bar = tk.Frame(foot, bg=BG_SURFACE)
        btn_bar.pack(fill="x", padx=12, pady=8)

        self._make_btn(
            btn_bar, "取消", self._close_overlay,
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=12, pady=4, font_size=8
        ).pack(side="left")

        def do_unbind():
            try:
                res = signin.unbind_account(name)
                self._close_overlay()
                self._log(res["report"])
                self.refresh_data(force_render=True)
            except signin.AccountsError as e:
                self._close_overlay()
                self._show_toast(f"解绑失败：{e}")

        self._make_btn(
            btn_bar, "确认删除", do_unbind,
            bg=DANGER, hover=DANGER_HOVER, padx=14, pady=4, font_size=8, bold=True
        ).pack(side="right")

    def open_export_overlay(self, preselect=None):
        if not self._accounts_cache:
            self._show_toast("当前没有已绑定账号可导出")
            return
        self._close_overlay()
        self._cancel_hide()

        overlay = tk.Frame(self.shell, bg=BG_MAIN)
        overlay.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        overlay.lift()
        self._overlay = overlay

        top = tk.Frame(overlay, bg=BG_SURFACE)
        top.pack(fill="x")
        top_in = tk.Frame(top, bg=BG_SURFACE)
        top_in.pack(fill="x", padx=12, pady=9)

        tk.Label(
            top_in, text="导出凭据（单选 / 批量）", bg=BG_SURFACE, fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9, "bold")
        ).pack(side="left")

        self._make_btn(
            top_in, "×", self._close_overlay,
            bg=BG_SURFACE, fg=TEXT_SECONDARY, hover=BG_BTN, padx=6, pady=1, font_size=10
        ).pack(side="right")

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")

        names = [a["name"] for a in self._accounts_cache]
        selected = set([preselect] if preselect in names else names)
        fmt_state = {"plaintext": False}
        row_widgets = {}

        sub = tk.Frame(overlay, bg=BG_MAIN)
        sub.pack(fill="x", padx=12, pady=(8, 5))
        sel_count_lbl = tk.Label(sub, text="", bg=BG_MAIN, fg=TEXT_SECONDARY, font=(FONT_FAMILY, 8))
        sel_count_lbl.pack(side="left")

        def toggle_all():
            if len(selected) == len(names):
                selected.clear()
            else:
                selected.update(names)
            sync_rows()

        toggle_all_btn = self._make_btn(
            sub, "取消全选", toggle_all,
            bg=BG_MAIN, fg=ACCENT, hover=BG_CARD, padx=5, pady=1, font_size=8
        )
        toggle_all_btn.pack(side="right")

        list_holder = tk.Frame(overlay, bg=BG_MAIN)
        list_holder.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        exp_canvas = tk.Canvas(list_holder, bg=BG_MAIN, highlightthickness=0, bd=0)
        exp_inner = tk.Frame(exp_canvas, bg=BG_MAIN)
        exp_inner.bind("<Configure>", lambda _e: exp_canvas.configure(scrollregion=exp_canvas.bbox("all")))
        win_id = exp_canvas.create_window((0, 0), window=exp_inner, anchor="nw")
        exp_canvas.bind("<Configure>", lambda e: exp_canvas.itemconfigure(win_id, width=e.width))
        exp_canvas.pack(fill="both", expand=True)

        def on_exp_wheel(e):
            bbox = exp_canvas.bbox("all")
            if bbox and bbox[3] > exp_canvas.winfo_height():
                exp_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

        exp_canvas.bind("<MouseWheel>", on_exp_wheel)

        tk.Frame(overlay, bg=BORDER_SUBTLE, height=1).pack(fill="x")
        foot = tk.Frame(overlay, bg=BG_SURFACE)
        foot.pack(fill="x", side="bottom")

        fmt_row = tk.Frame(foot, bg=BG_SURFACE)
        fmt_row.pack(fill="x", padx=12, pady=(8, 5))

        tk.Label(fmt_row, text="导出格式", bg=BG_SURFACE, fg=TEXT_SECONDARY, font=(FONT_FAMILY, 8)).pack(side="left")

        def set_fmt(is_plain):
            fmt_state["plaintext"] = is_plain
            if is_plain:
                self._set_btn_colors(btn_raw, BG_BTN, BG_BTN_HOVER, TEXT_SECONDARY)
                self._set_btn_colors(btn_plain, ACCENT, ACCENT_HOVER, TEXT_PRIMARY)
            else:
                self._set_btn_colors(btn_raw, ACCENT, ACCENT_HOVER, TEXT_PRIMARY)
                self._set_btn_colors(btn_plain, BG_BTN, BG_BTN_HOVER, TEXT_SECONDARY)

        btn_plain = self._make_btn(
            fmt_row, "明文 JSON", lambda: set_fmt(True),
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=8, pady=2, font_size=8
        )
        btn_plain.pack(side="right")

        btn_raw = self._make_btn(
            fmt_row, "原样加密", lambda: set_fmt(False),
            bg=ACCENT, fg=TEXT_PRIMARY, hover=ACCENT_HOVER, padx=8, pady=2, font_size=8
        )
        btn_raw.pack(side="right", padx=(0, 5))

        btn_bar = tk.Frame(foot, bg=BG_SURFACE)
        btn_bar.pack(fill="x", padx=12, pady=(4, 10))

        self._make_btn(
            btn_bar, "取消", self._close_overlay,
            bg=BG_BTN, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=12, pady=4, font_size=8
        ).pack(side="left")

        def do_export():
            picked = [n for n in names if n in selected]
            if not picked:
                self._show_toast("请至少勾选 1 个账号")
                return
            is_plain = fmt_state["plaintext"]
            self._begin_modal()
            try:
                if len(picked) == 1:
                    single = picked[0]
                    ext = ".json" if is_plain else ".info"
                    default_file = f"{single}-plaintext.json" if is_plain else f"{single}-credential.info"
                    path = filedialog.asksaveasfilename(
                        parent=self.panel,
                        title=f"保存「{single}」凭据",
                        initialfile=default_file,
                        defaultextension=ext,
                        filetypes=[("凭据文件", "*.info *.json"), ("所有文件", "*.*")],
                    )
                    if not path:
                        return
                    res = signin.export_account(single, output=path, plaintext=is_plain)
                else:
                    default_file = "workbuddy-accounts-plaintext.json" if is_plain else "workbuddy-accounts-bundle.json"
                    path = filedialog.asksaveasfilename(
                        parent=self.panel,
                        title=f"保存 {len(picked)} 个账号凭据包",
                        initialfile=default_file,
                        defaultextension=".json",
                        filetypes=[("批量凭据包", "*.json"), ("所有文件", "*.*")],
                    )
                    if not path:
                        return
                    res = signin.export_accounts_bundle(
                        output=path, plaintext=is_plain, edition=signin.EDITION_CN, names=picked
                    )
                self._close_overlay()
                self._log(res["report"])
            except signin.AccountsError as e:
                self._show_toast(f"导出失败：{e}")
            finally:
                self._end_modal()

        confirm_btn = self._make_btn(
            btn_bar, "导出", do_export,
            bg=ACCENT, hover=ACCENT_HOVER, padx=14, pady=4, font_size=8, bold=True
        )
        confirm_btn.pack(side="right")

        def sync_rows():
            sel_count_lbl.configure(text=f"已选 {len(selected)} / {len(names)}")
            toggle_all_btn.configure(text="取消全选" if len(selected) == len(names) else "全选")
            mode_txt = "单账号" if len(selected) == 1 else "批量"
            confirm_btn.configure(text=f"{mode_txt}导出 ({len(selected)})")
            for n, (box, chk, lbl) in row_widgets.items():
                on = n in selected
                bg = BG_CARD_ACTIVE if on else BG_CARD
                bd = BORDER_ACTIVE if on else BORDER_SUBTLE
                box.configure(bg=bg, highlightbackground=bd)
                chk.configure(text="☑" if on else "☐", bg=bg, fg=SUCCESS if on else TEXT_MUTED)
                lbl.configure(bg=bg, fg=TEXT_PRIMARY if on else TEXT_SECONDARY)

        for acc in self._accounts_cache:
            n = acc["name"]
            box = tk.Frame(exp_inner, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1, cursor="hand2")
            box.pack(fill="x", pady=(0, 4))
            chk = tk.Label(box, text="☑", bg=BG_CARD, fg=SUCCESS, font=(FONT_FAMILY, 9), padx=8, pady=5)
            chk.pack(side="left")
            cred = _fmt_credits(acc.get("credits"))
            lbl = tk.Label(box, text=f"{n}  ·  {cred}", bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_FAMILY, 8), anchor="w")
            lbl.pack(side="left", fill="x", expand=True, pady=5)

            def toggle_one(_e, name=n):
                if name in selected:
                    selected.remove(name)
                else:
                    selected.add(name)
                sync_rows()

            for w in (box, chk, lbl):
                w.bind("<Button-1>", toggle_one)
                w.bind("<MouseWheel>", on_exp_wheel)
            row_widgets[n] = (box, chk, lbl)

        sync_rows()

    # ---- 面板多屏定位与展开/收起 ----

    def _position_panel(self, ox=None, oy=None):
        if ox is None or oy is None:
            self.root.update_idletasks()
            ox = self._orb_home_x if self._orb_home_x is not None else self.root.winfo_x()
            oy = self._orb_home_y if self._orb_home_y is not None else self.root.winfo_y()

        cx = ox + self.orb_size // 2
        cy = oy + self.orb_size // 2
        ml, mt, mr, mb = _monitor_work_area_at(self.root, cx, cy)
        gap = self._px(6)

        if cx > (ml + mr) // 2:
            px = ox - self.panel_w - gap
        else:
            px = ox + self.orb_size + gap
        px = max(ml + 8, min(px, mr - self.panel_w - 8))

        py = oy
        if py + self.panel_h > mb - 8:
            py = mb - self.panel_h - 8
        py = max(mt + 8, py)

        self.panel.geometry(f"{self.panel_w}x{self.panel_h}+{px}+{py}")

    def _on_panel_focus_out(self, _event):
        if not self.panel_visible or self._modal_open > 0:
            return
        self._cancel_hide()
        self._hide_job = self.root.after(60, self._check_focus_and_hide)

    def _check_focus_and_hide(self):
        self._hide_job = None
        if not self.panel_visible or self._modal_open > 0:
            return
        try:
            focused = self.panel.focus_get()
            if focused is not None:
                top = focused.winfo_toplevel()
                if top in (self.panel, self.root):
                    return
        except tk.TclError:
            pass
        # 若点击的是圆球本身，交由圆球 release 统一 toggle，避免先关后又立刻重开
        if self._pointer_inside_rect(self.root, margin=4):
            return
        self.hide_panel()

    def show_panel(self):
        self._cancel_hover()
        self._cancel_hide()
        self._reveal_from_edge()
        if not self.panel_visible:
            if (datetime.now().timestamp() - self._last_refresh_at) >= 2.0:
                self.refresh_data()
            self._position_panel()
            self.panel.deiconify()
            self.panel.lift()
            self.panel.focus_force()
            self.panel_visible = True
            self._draw_orb()

    def hide_panel(self):
        self._cancel_hover()
        self._cancel_hide()
        self._hide_toast()
        self._close_overlay()
        if self.panel_visible:
            self.panel.withdraw()
            self.panel_visible = False
            self._draw_orb()
            if self._dock_edge:
                self._schedule_edge_hide(480)

    def toggle_panel(self):
        if self.panel_visible:
            self.hide_panel()
        else:
            self.show_panel()

    # ---- 无闪烁就地单步上下排序 + 焦点高亮反馈 ----

    def move_account_step(self, name, delta):
        names = [a["name"] for a in self._accounts_cache]
        if name not in names:
            return
        index = names.index(name)
        target = index + delta
        if not (0 <= target < len(names)):
            return

        # 1. 交换内存顺序
        self._accounts_cache[index], self._accounts_cache[target] = (
            self._accounts_cache[target],
            self._accounts_cache[index],
        )
        new_names = [a["name"] for a in self._accounts_cache]

        # 2. 就地重排已有卡片 Frame（零 destroy、零重建、彻底消除闪烁与乱跳）
        for item_name in new_names:
            meta = self._card_widgets.get(item_name)
            if meta:
                meta["card"].pack_forget()
        total = len(new_names)
        for idx, item_name in enumerate(new_names):
            meta = self._card_widgets.get(item_name)
            if meta:
                meta["card"].pack(fill="x", pady=(0, 5))
                self._update_card_sort_buttons(meta, idx, total)

        # 3. 给移动的卡片一个柔和蓝边焦点脉冲，提升交互质感
        moved_meta = self._card_widgets.get(name)
        if moved_meta:
            card = moved_meta["card"]
            base_bd = moved_meta["border"]
            card.configure(highlightbackground=ACCENT)
            self.root.after(260, lambda c=card, bd=base_bd: self._safe_set_border(c, bd))

        # 4. 更新脏检查签名并持久化新顺序
        active_uid = self._client_status.get("uid_full") or ""
        self._last_render_key = (
            active_uid,
            tuple((a["name"], a.get("uid_full"), a.get("credits"), a.get("today_gained"), a.get("last_result"))
                  for a in self._accounts_cache),
        )
        try:
            signin.reorder_accounts(new_names)
        except signin.AccountsError as e:
            self._show_toast(f"排序保存失败：{e}")

    def _safe_set_border(self, widget, color):
        try:
            widget.configure(highlightbackground=color)
        except tk.TclError:
            pass

    def _update_card_sort_buttons(self, meta, idx, total):
        up_btn = meta["up_btn"]
        dn_btn = meta["dn_btn"]
        can_up = idx > 0
        can_dn = idx < total - 1
        up_btn.configure(
            fg=TEXT_SECONDARY if can_up else "#2D364A",
            cursor="hand2" if can_up else "arrow",
        )
        up_btn._hover_bg = "#2B354B" if can_up else "#1A202E"
        up_btn._hover_fg = TEXT_PRIMARY if can_up else "#2D364A"
        up_btn._base_fg = TEXT_SECONDARY if can_up else "#2D364A"

        dn_btn.configure(
            fg=TEXT_SECONDARY if can_dn else "#2D364A",
            cursor="hand2" if can_dn else "arrow",
        )
        dn_btn._hover_bg = "#2B354B" if can_dn else "#1A202E"
        dn_btn._hover_fg = TEXT_PRIMARY if can_dn else "#2D364A"
        dn_btn._base_fg = TEXT_SECONDARY if can_dn else "#2D364A"

    # ---- 数据刷新与精致单行账号卡片渲染 ----

    def _log(self, msg, toast=True):
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        self.logs.append(line)
        if len(self.logs) > 200:
            self.logs = self.logs[-200:]
        if toast:
            self._show_toast(msg)

    def refresh_data(self, force_render=False):
        self._last_refresh_at = datetime.now().timestamp()
        self._client_status = signin.current_client_status(edition=signin.EDITION_CN)
        try:
            summary = signin.list_accounts_summary(edition=signin.EDITION_CN)
            self._accounts_cache = summary.get("accounts", [])
            self._total_credits = summary.get("total_credits")
        except signin.AccountsError as e:
            self._accounts_cache = []
            self._total_credits = None
            self._log(f"读取账号清单失败：{e}")

        self.count_pill.configure(text=f"{len(self._accounts_cache)}号")
        if self._total_credits is not None:
            self.total_credits_pill.configure(text=f"✦ {_fmt_credits(self._total_credits)}")
        else:
            self.total_credits_pill.configure(text="✦ --")

        if self._client_status.get("logged_in"):
            bound = self._client_status.get("bound_name")
            if bound:
                self.client_line_lbl.configure(text=f"● 当前：{bound}", fg=SUCCESS)
            else:
                self.client_line_lbl.configure(text="● 当前：未绑定账号", fg=WARNING)
        else:
            self.client_line_lbl.configure(text="○ 未登录 WorkBuddy", fg=TEXT_MUTED)

        active_uid = self._client_status.get("uid_full") or ""
        render_key = (
            active_uid,
            tuple((a["name"], a.get("uid_full"), a.get("credits"), a.get("today_gained"), a.get("last_result"))
                  for a in self._accounts_cache),
        )
        if force_render or render_key != self._last_render_key:
            self._last_render_key = render_key
            self._render_account_cards()
        self._draw_orb()

    def _bind_card_hover(self, card, widgets, base_bg, hover_bg):
        state = {"on": False}

        def apply(on):
            if state["on"] == on:
                return
            state["on"] = on
            color = hover_bg if on else base_bg
            for w in widgets:
                try:
                    w.configure(bg=color)
                except tk.TclError:
                    pass

        card.bind("<Enter>", lambda _e: (self._cancel_hide(), apply(True)))
        card.bind("<Leave>", lambda _e: apply(False))

    def _render_account_cards(self):
        self._card_widgets = {}
        for child in self.accounts_inner.winfo_children():
            child.destroy()

        if not self._accounts_cache:
            empty_box = tk.Frame(self.accounts_inner, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
            empty_box.pack(fill="x", pady=10)
            tk.Label(
                empty_box,
                text="还没有已绑定的账号",
                bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_FAMILY, 9, "bold"), pady=8
            ).pack()
            tk.Label(
                empty_box,
                text="点击上方「+ 绑定」或「↓ 导入」添加",
                bg=BG_CARD, fg=TEXT_MUTED, font=(FONT_FAMILY, 8), justify="center"
            ).pack(pady=(0, 12))
            return

        active_uid = self._client_status.get("uid_full") or ""
        total = len(self._accounts_cache)

        for idx, acc in enumerate(self._accounts_cache):
            name = acc["name"]
            is_current = bool(active_uid and acc.get("uid_full") == active_uid)
            base_bg = BG_CARD_ACTIVE if is_current else BG_CARD
            hover_bg = BG_CARD_ACTIVE_HOVER if is_current else BG_CARD_HOVER
            border = BORDER_ACTIVE if is_current else BORDER_SUBTLE

            card = tk.Frame(
                self.accounts_inner, bg=base_bg,
                highlightbackground=border, highlightthickness=1
            )
            card.pack(fill="x", pady=(0, 5))

            row = tk.Frame(card, bg=base_bg)
            row.pack(fill="x", padx=9, pady=6)

            slot_h = self._px(22)

            # 列 A：固定宽度名称列（圆点 + 账号名），确保后面积分列像素级上下对齐
            name_col = tk.Frame(row, bg=base_bg, width=self._px(102), height=slot_h)
            name_col.pack_propagate(False)
            name_col.pack(side="left")

            dot_fg = SUCCESS if is_current else TEXT_MUTED
            dot_lbl = tk.Label(name_col, text="●", bg=base_bg, fg=dot_fg, font=(FONT_FAMILY, 7))
            dot_lbl.pack(side="left", padx=(0, 5))

            short_name = name if len(name) <= 8 else name[:7] + "…"
            name_lbl = tk.Label(
                name_col, text=short_name, bg=base_bg, fg=TEXT_PRIMARY,
                font=(FONT_FAMILY, 9, "bold"), anchor="w"
            )
            name_lbl.pack(side="left", fill="x", expand=True)

            # 列 B：固定起始位置的积分 + 今日增量 + 状态列（所有行上下垂直对齐）
            cred_col = tk.Frame(row, bg=base_bg, height=slot_h)
            cred_col.pack(side="left", fill="x", expand=True, padx=(4, 0))

            cred_str = _fmt_credits(acc.get("credits"))
            cred_lbl = tk.Label(
                cred_col, text=cred_str,
                bg=base_bg, fg=GOLD_FG if acc.get("credits") is not None else TEXT_MUTED,
                font=(FONT_FAMILY, 8, "bold"), anchor="w"
            )
            cred_lbl.pack(side="left")

            # 今日签到增量微标（如 +100）
            gained_lbl = None
            today_gained = acc.get("today_gained") or 0
            if today_gained > 0:
                gained_lbl = tk.Label(
                    cred_col, text=f"+{today_gained}",
                    bg=base_bg, fg=SUCCESS, font=(FONT_FAMILY, 7, "bold")
                )
                gained_lbl.pack(side="left", padx=(3, 0))

            res_text, res_color = _result_badge(acc.get("last_result"))
            res_lbl = None
            if res_text:
                res_lbl = tk.Label(cred_col, text=res_text, bg=base_bg, fg=res_color, font=(FONT_FAMILY, 7))
                res_lbl.pack(side="left", padx=(5, 0))

            # 右侧操作区（按 DPI 自适应固定列宽，所有行上下箭头像素级对齐）
            ops = tk.Frame(row, bg=base_bg)
            ops.pack(side="right", padx=(4, 0))

            pill_bg = "#1A202E"
            sort_pill = tk.Frame(
                ops, bg=pill_bg, width=self._px(44), height=slot_h,
                highlightbackground="#2A3347", highlightthickness=1
            )
            sort_pill.pack_propagate(False)
            sort_pill.pack(side="left", padx=(0, self._px(6)))

            def make_arrow(parent, symbol, delta, side):
                btn = tk.Button(
                    parent, text=symbol,
                    command=lambda n=name, d=delta: self.move_account_step(n, d),
                    bg=pill_bg, fg=TEXT_SECONDARY,
                    activebackground="#2B354B", activeforeground=ACCENT,
                    relief="flat", bd=0, padx=0, pady=0,
                    font=(FONT_FAMILY, 7), width=2
                )
                btn._base_bg = pill_bg
                btn._hover_bg = "#2B354B"
                btn._base_fg = TEXT_SECONDARY
                btn._hover_fg = TEXT_PRIMARY
                btn.bind("<Enter>", lambda _e, b=btn: b.configure(bg=b._hover_bg, fg=b._hover_fg))
                btn.bind("<Leave>", lambda _e, b=btn: b.configure(bg=b._base_bg, fg=b._base_fg))
                btn.pack(side=side, fill="both", expand=True)
                return btn

            up_btn = make_arrow(sort_pill, "▲", -1, "left")
            tk.Frame(sort_pill, bg="#2A3347", width=1).pack(side="left", fill="y", pady=3)
            dn_btn = make_arrow(sort_pill, "▼", 1, "left")

            action_slot = tk.Frame(ops, bg=base_bg, width=self._px(48), height=slot_h)
            action_slot.pack_propagate(False)
            action_slot.pack(side="left", padx=(0, self._px(3)))

            if is_current:
                tk.Label(
                    action_slot, text="当前", bg=SUCCESS_BG, fg=SUCCESS,
                    font=(FONT_FAMILY, 8, "bold")
                ).pack(fill="both", expand=True)
            else:
                self._make_btn(
                    action_slot, "切号", lambda n=name: self.request_switch(n),
                    bg=ACCENT, hover=ACCENT_HOVER, padx=0, pady=0, font_size=8, bold=True
                ).pack(fill="both", expand=True)

            more_slot = tk.Frame(ops, bg=base_bg, width=self._px(22), height=slot_h)
            more_slot.pack_propagate(False)
            more_slot.pack(side="left")

            more_btn = self._make_btn(
                more_slot, "⋯", lambda n=name: None,
                bg=base_bg, fg=TEXT_SECONDARY, hover=BG_BTN_HOVER, padx=0, pady=0, font_size=9
            )
            more_btn.configure(command=lambda n=name, b=more_btn: self._open_card_menu(n, b))
            more_btn.pack(fill="both", expand=True)

            meta = {"card": card, "border": border, "up_btn": up_btn, "dn_btn": dn_btn}
            self._update_card_sort_buttons(meta, idx, total)
            self._card_widgets[name] = meta

            hover_targets = [card, row, name_col, dot_lbl, name_lbl, cred_col, cred_lbl, ops, action_slot, more_slot, more_btn]
            if gained_lbl is not None:
                hover_targets.append(gained_lbl)
            if res_lbl is not None:
                hover_targets.append(res_lbl)
            self._bind_card_hover(card, hover_targets, base_bg, hover_bg)

    def _open_card_menu(self, name, anchor_btn):
        self._begin_modal()
        menu = tk.Menu(
            self.panel, tearoff=0, bg=BG_CARD, fg=TEXT_PRIMARY,
            activebackground=ACCENT, activeforeground=TEXT_PRIMARY,
            font=(FONT_FAMILY, 9), bd=0
        )
        menu.add_command(label=f"立即签到（{name}）", command=lambda: self.run_signin_async(name))
        menu.add_command(label="切换到此账号", command=lambda: self.request_switch(name))
        menu.add_separator()
        menu.add_command(label="重命名…", command=lambda: self.open_rename_overlay(name))
        menu.add_command(label="导出此账号凭据…", command=lambda: self.open_export_overlay(preselect=name))
        menu.add_separator()
        menu.add_command(label="解绑删除", command=lambda: self.open_unbind_overlay(name))

        x = anchor_btn.winfo_rootx()
        y = anchor_btn.winfo_rooty() + anchor_btn.winfo_height() + 2
        self._active_menu = menu
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
            self._end_modal()

    # ---- 交互操作 ----

    def action_refresh_credits(self, silent=False):
        self.refresh_data()
        if not self._accounts_cache or self.busy:
            return

        def worker():
            try:
                res = signin.refresh_all_credits(edition=signin.EDITION_CN)
                self.root.after(0, lambda: self._on_credits_refreshed(res["report"], silent))
            except Exception as e:
                if not silent:
                    self.root.after(0, lambda: self._on_action_error("刷新积分失败", str(e)))
                else:
                    self.root.after(0, self._on_silent_bg_done)

        if silent:
            self.busy = True
            threading.Thread(target=worker, daemon=True).start()
        else:
            self._run_bg("正在同步积分…", worker)

    def _on_silent_bg_done(self):
        self.busy = False
        self.signin_all_btn.configure(state="normal")
        self.refresh_data()

    def _on_credits_refreshed(self, report, silent):
        self.busy = False
        self.signin_all_btn.configure(state="normal")
        self._log(report, toast=not silent)
        self.refresh_data()

    def request_switch(self, name):
        """切号入口：若桌面端当前号尚未绑定，弹出暗色防呆保护层避免手滑丢号。"""
        self._client_status = signin.current_client_status(edition=signin.EDITION_CN)
        if self._client_status.get("logged_in") and not self._client_status.get("bound_name"):
            self.open_unbound_guard_overlay(name)
            return
        self._execute_switch(name)

    def _execute_switch(self, name):
        def worker():
            try:
                res = signin.switch_client_account(name, restart=True, backup=True)
                self.root.after(0, lambda: self._on_action_done(res["report"]))
            except signin.AccountsError as e:
                self.root.after(0, lambda: self._on_action_error("切号失败", str(e)))

        self._run_bg(f"正在切换到「{name}」…", worker)

    def action_import_batch(self):
        self._begin_modal()
        try:
            paths = filedialog.askopenfilenames(
                parent=self.panel,
                title="选择要导入的凭据文件（单选单个文件 / 多选或选批量包 .json）",
                filetypes=[("凭据与批量包", "*.info *.json"), ("所有文件", "*.*")],
            )
            if not paths:
                return
            try:
                res = signin.import_accounts_from_files(list(paths), force=False)
                if res.get("skipped"):
                    skipped_names = "、".join(res["skipped"][:6])
                    if messagebox.askyesno(
                        "覆盖确认",
                        f"{res['report']}\n\n以下账号已存在：{skipped_names}\n是否强制覆盖更新这些账号？",
                        parent=self.panel,
                    ):
                        res = signin.import_accounts_from_files(list(paths), force=True)
                self._log(res["report"])
                self.refresh_data(force_render=True)
                self.root.after(300, lambda: self.action_refresh_credits(silent=True))
            except signin.AccountsError as e:
                self._show_toast(f"导入失败：{e}")
        finally:
            self._end_modal()

    # ---- 后台任务与低唤醒自动签到 ----

    def _run_bg(self, hint, worker):
        if self.busy:
            self._show_toast("有任务正在执行，请稍候…")
            return
        self.busy = True
        self.signin_all_btn.configure(state="disabled")
        self._log(hint)
        threading.Thread(target=worker, daemon=True).start()

    def _on_action_done(self, report, toast=True):
        self.busy = False
        self.signin_all_btn.configure(state="normal")
        self._log(report, toast=toast)
        self.refresh_data()

    def _on_action_error(self, title, err):
        self.busy = False
        self.signin_all_btn.configure(state="normal")
        self._log(f"{title}：{err}")
        self.refresh_data()

    def run_signin_async(self, account_name=None, trigger="手动", silent=False):
        argv = ["auto"] if not account_name else ["auto", "--account", account_name]

        def worker():
            code, out = _capture_signin_main(argv)
            report = out.get("report") or f"执行完成（code={code}）"
            self.root.after(0, lambda: self._on_action_done(f"[{trigger}] {report}", toast=not silent))

        if silent:
            if self.busy:
                return
            self.busy = True
            threading.Thread(target=worker, daemon=True).start()
        else:
            hint = f"{trigger}签到中（{account_name or '全部账号'}）…"
            self._run_bg(hint, worker)

    def _tick_scheduler(self):
        now = datetime.now()
        hours = int(self.cfg.get("interval_hours", DEFAULT_AUTO_HOURS))
        if self.cfg.get("auto_signin", True) and not self.busy and self._accounts_cache:
            if now.date() > self.last_midnight_date and (now.hour > 0 or now.minute >= 5):
                self.last_midnight_date = now.date()
                self.next_auto_at = now + timedelta(hours=hours)
                self.run_signin_async(None, trigger="跨天自动", silent=True)
            elif self.next_auto_at is not None and now >= self.next_auto_at:
                self.next_auto_at = now + timedelta(hours=hours)
                self.run_signin_async(None, trigger="后台自动", silent=True)
        wait_ms = 60000
        if self.cfg.get("auto_signin", True) and self.next_auto_at is not None:
            rem = (self.next_auto_at - datetime.now()).total_seconds()
            if 0 < rem < 60:
                wait_ms = max(1000, int(rem * 1000) + 200)
        self.root.after(wait_ms, self._tick_scheduler)

    def show_logs_dialog(self):
        self._begin_modal()
        win = tk.Toplevel(self.root)
        win.title("运行日志")
        win.configure(bg=BG_MAIN)
        win.geometry("460x320")
        win.attributes("-topmost", True)

        txt = tk.Text(
            win, bg=BG_CARD, fg=TEXT_PRIMARY, font=(FONT_FAMILY, 9),
            wrap="word", relief="flat", padx=12, pady=10, highlightthickness=0
        )
        txt.pack(fill="both", expand=True, padx=12, pady=(12, 8))
        content = "\n".join(self.logs) if self.logs else "暂无日志记录"
        txt.insert("1.0", content)
        txt.configure(state="disabled")

        def close_log():
            win.destroy()
            self._end_modal()

        win.protocol("WM_DELETE_WINDOW", close_log)
        self._make_btn(win, "关闭", close_log, padx=16, pady=4).pack(pady=(0, 12))

    def on_close(self):
        self.cfg["orb_x"] = self._orb_home_x if self._orb_home_x is not None else self.root.winfo_x()
        self.cfg["orb_y"] = self._orb_home_y if self._orb_home_y is not None else self.root.winfo_y()
        self.cfg["dock_edge"] = self._dock_edge
        _save_config(self.cfg)
        self.root.destroy()


def main():
    _enable_hidpi_awareness()
    lock = SingleInstanceLock()
    if not lock.acquire():
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_TITLE, "WorkBuddy 悬浮球已经在运行中。")
        root.destroy()
        return 0
    try:
        root = tk.Tk()
        FloatingOrbApp(root)
        root.mainloop()
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
