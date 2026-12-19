# -*- coding: utf-8 -*-
"""Windows 通达信 L3 自动切股 / L4 窗口标题读码控制器（零外部依赖）。

基于实测结果（通达信金融终端 V7.73）：
- 主窗口类名：TdxW_MainFrame_Class
- K线分析图标题：通达信金融终端V7.73 - [分析图表-中科金财]
- 行情报价标题：通达信金融终端V7.73 - [行情报价-PSE日线]（不视为已定位个股）

安全原则：
1. 发送按键只代表“指令已发出”，必须轮询标题确认目标名称一致才视为 confirmed。
2. 切股验证支持 is_cancelled 回调，任务变更时立即丢弃旧的验证线程结果。
3. 仅模拟 6 位数字 + 回车，不读取或操作任何账户/交易控件。
"""

from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

TDX_CLASS = "TdxW_MainFrame_Class"
CHART_TITLE_RE = re.compile(r"\[(?:分析图表|分时走势|个股全景)-([^\]]+)\]")

VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002
SW_RESTORE = 9


def normalize_stock_name(name: str | None) -> str:
    if not name:
        return ""
    s = str(name).strip().replace(" ", "").replace("\u3000", "")
    return s.upper()


def digits_only(code: str | None) -> str:
    return re.sub(r"[^0-9]", "", str(code or ""))


def _get_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def _get_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value.strip()


def find_tdx_main_hwnd() -> int | None:
    found: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        if _get_class(hwnd) == TDX_CLASS:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return found[0] if found else None


def read_active_chart_name(hwnd: int | None = None) -> tuple[str | None, str | None]:
    """读取通达信当前分析图表中的股票名称。

    返回 (stock_name | None, main_title | None)。
    """
    target = hwnd if hwnd is not None else find_tdx_main_hwnd()
    if not target:
        return None, None
    title = _get_text(target)
    m = CHART_TITLE_RE.search(title)
    if m:
        return m.group(1).strip(), title
    return None, title


def _tap_vk(vk: int, delay_sec: float = 0.025) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(delay_sec)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(delay_sec)


def jump_to_stock_digits(code: str, *, hwnd: int | None = None) -> tuple[bool, str]:
    """将通达信切到前台并发送 6 位纯数字代码 + 回车。

    仅返回指令是否发出，不代表已切换成功。
    """
    pure = digits_only(code)
    if len(pure) != 6:
        return False, f"无效的 6 位代码: {code}"

    target = hwnd if hwnd is not None else find_tdx_main_hwnd()
    if not target:
        return False, "未检测到运行中的通达信窗口"

    try:
        if user32.IsIconic(target):
            user32.ShowWindow(target, SW_RESTORE)
            time.sleep(0.08)
        user32.SetForegroundWindow(target)
        time.sleep(0.08)

        # 先按 Esc 关掉可能开着的键盘精灵残余输入
        _tap_vk(VK_ESCAPE, 0.015)
        for ch in pure:
            _tap_vk(ord(ch), 0.02)
        _tap_vk(VK_RETURN, 0.03)
        return True, f"已向通达信发送 {pure} + Enter"
    except Exception as ex:
        return False, f"发送切股按键失败: {ex}"


def verify_switched(
    expected_name: str,
    *,
    hwnd: int | None = None,
    timeout_sec: float = 2.0,
    poll_sec: float = 0.1,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, str | None]:
    """轮询主窗口标题核对是否已切换到 expected_name。

    返回 status:
      - confirmed: 标题股票名与预期一致
      - mismatch: 标题显示的是另一只股票
      - manual_confirm: 未在分析图表页或无法识别名称
      - cancelled: 任务已变化，旧验证结果已丢弃
      - not_found: 通达信窗口未运行
    """
    target_norm = normalize_stock_name(expected_name)
    deadline = time.monotonic() + max(0.2, float(timeout_sec))
    last_obs: str | None = None
    last_title: str | None = None

    while time.monotonic() <= deadline:
        if is_cancelled and is_cancelled():
            return {"status": "cancelled", "observed_name": last_obs, "title": last_title}
        h = hwnd if hwnd is not None else find_tdx_main_hwnd()
        if not h:
            return {"status": "not_found", "observed_name": None, "title": None}
        obs, title = read_active_chart_name(h)
        last_obs = obs
        last_title = title
        if obs and target_norm and normalize_stock_name(obs) == target_norm:
            return {"status": "confirmed", "observed_name": obs, "title": title}
        time.sleep(poll_sec)

    if last_obs and target_norm and normalize_stock_name(last_obs) != target_norm:
        return {"status": "mismatch", "observed_name": last_obs, "title": last_title}
    return {"status": "manual_confirm", "observed_name": last_obs, "title": last_title}


def capture_window_png_bytes(hwnd: int | None = None) -> tuple[bytes | None, str | None]:
    """抓取通达信主窗口区域为 PNG 字节（需要 Pillow）。返回 (png_bytes, error_msg)。"""
    target = hwnd if hwnd is not None else find_tdx_main_hwnd()
    if not target:
        return None, "未检测到运行中的通达信窗口"
    try:
        from io import BytesIO
        from PIL import ImageGrab
    except ImportError:
        return None, "未安装 Pillow，无法自动截图"

    try:
        rect = wintypes.RECT()
        if not user32.GetWindowRect(target, ctypes.byref(rect)):
            return None, "无法获取通达信窗口坐标"
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None, "通达信窗口坐标无效（可能已最小化）"
        img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), None
    except Exception as ex:
        return None, f"截图失败: {ex}"
