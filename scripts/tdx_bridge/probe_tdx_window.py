# -*- coding: utf-8 -*-
"""通达信窗口只读探测脚本（L4 可行性验证）。

严格只读：仅枚举主窗口/子窗口标题与类名，提取 6 位股票代码特征。
不发送任何按键、不切换焦点、不读取账户/交易信息。
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

KEYWORDS = ("通达信", "tdxw", "金融终端", "富易", "gtja")
CODE_RE = re.compile(r"(?<!\d)([036489]\d{5})(?!\d)")


def get_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def get_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value.strip()


def get_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def find_tdx_windows() -> list[int]:
    matches: list[int] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        title = get_text(hwnd)
        cls = get_class(hwnd)
        blob = f"{title} {cls}".lower()
        if any(k in blob for k in KEYWORDS):
            matches.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return matches


def dump_children(parent_hwnd: int) -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []

    def _child_cb(hwnd: int, _lparam: int) -> bool:
        title = get_text(hwnd)
        cls = get_class(hwnd)
        if title:
            out.append((hwnd, cls, title))
        return True

    user32.EnumChildWindows(parent_hwnd, EnumWindowsProc(_child_cb), 0)
    return out


def main() -> None:
    hwnds = find_tdx_windows()
    if not hwnds:
        print("未检测到可见的通达信/富易窗口。请先打开通达信并切换到某只股票的 K 线图后重试。")
        return

    print(f"检测到 {len(hwnds)} 个候选窗口：")
    for hwnd in hwnds:
        title = get_text(hwnd)
        cls = get_class(hwnd)
        pid = get_pid(hwnd)
        codes = CODE_RE.findall(title)
        print(f"\n[主窗口] hwnd={hex(hwnd)} pid={pid} class={cls!r}")
        print(f"  title={title!r}")
        if codes:
            print(f"  >>> 主窗口标题命中代码: {codes}")

        children = dump_children(hwnd)
        code_hits = []
        shown = 0
        for ch_hwnd, ch_cls, ch_title in children:
            if len(ch_title) > 120:
                continue
            ch_codes = CODE_RE.findall(ch_title)
            if ch_codes:
                code_hits.append((hex(ch_hwnd), ch_cls, ch_title, ch_codes))
            elif shown < 20:
                print(f"  [子窗口] hwnd={hex(ch_hwnd)} class={ch_cls!r} title={ch_title!r}")
                shown += 1

        if code_hits:
            print("  >>> 子窗口标题命中 6 位代码：")
            for ch_hwnd, ch_cls, ch_title, ch_codes in code_hits[:15]:
                print(f"      hwnd={ch_hwnd} class={ch_cls!r} title={ch_title!r} codes={ch_codes}")
        else:
            print("  (子窗口标题中未直接发现 6 位股票代码)")


if __name__ == "__main__":
    main()
