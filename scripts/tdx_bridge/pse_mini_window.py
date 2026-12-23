# -*- coding: utf-8 -*-
"""PSE 桌面复盘助手悬浮小窗（M3 L2 / 与 tdx_bridge_agent 合一）。

布局规范（分层渐进披露）：
- 标题栏（折叠态始终保留）：证券代码与名称、连接/未同步状态、折叠按钮。
- 信息栏：进度、日期、一键复制纯数字代码（适配通达信键盘搜索）。
- 主操作区（高频评价）：完美 / 符合 / 差一点 / 不符合。
- 次操作区（低对比度）：跳过 / 复看 / 备注 / 撤销 / 更多。
- 按需抽屉（默认收起）：复看安排、备注/上一只补注、更多工具（同步复盘板块/刷新补交）。
"""

from __future__ import annotations

import base64
import json
import os
import re
import ssl
import threading
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Callable

import tdx_controller

DEFAULT_API_BASE = os.getenv("PSE_API_BASE", "http://127.0.0.1:8000")
PENDING_FILE = Path(__file__).resolve().parent / "pse_pending_ops.json"

THEME = {
    "bg": "#0f172a",
    "surface": "#1e293b",
    "border": "#334155",
    "text": "#f8fafc",
    "muted": "#94a3b8",
    "subtext": "#cbd5e1",
    "ok": "#34d399",
    "warn": "#fbbf24",
    "err": "#fca5a5",
    "perfect": "#059669",
    "good": "#2563eb",
    "near": "#d97706",
    "reject": "#dc2626",
    "ghost": "#263348",
    "ghost_active": "#3b82f6",
}


def digits_only_code(code: str) -> str:
    """去除市场前缀，仅保留数字代码（用于通达信键盘搜索）。"""
    return re.sub(r"[^0-9]", "", str(code or ""))


class OfflineOpQueue:
    """持久化离线待提交操作队列（原子写入、按序幂等补交）。"""

    def __init__(self, path: Path = PENDING_FILE) -> None:
        self.path = path

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def save(self, items: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def enqueue(self, item: dict[str, Any]) -> None:
        items = self.load()
        items.append(item)
        self.save(items)

    def count(self) -> int:
        return len(self.load())


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
    ssl_verify: bool = True,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    ctx = None
    if url.lower().startswith("https://") and not ssl_verify:
        ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        raw = ex.read().decode("utf-8", errors="replace")
        try:
            return ex.code, json.loads(raw)
        except Exception:
            return ex.code, {"success": False, "error": {"code": "HTTP_ERROR", "message": raw[:200]}}


class PseMiniWindow:
    WIDTH = 352
    HEIGHT_BASE = 258
    HEIGHT_COLLAPSED = 44

    def __init__(
        self,
        root: tk.Tk | tk.Toplevel,
        api_base: str = DEFAULT_API_BASE,
        on_sync_review_blocks: Callable[[], None] | None = None,
        ssl_verify: bool = True,
    ) -> None:
        self.root = root
        self.api_base = api_base.rstrip("/")
        self.on_sync_review_blocks = on_sync_review_blocks
        self.ssl_verify = bool(ssl_verify)
        self.queue = OfflineOpQueue()
        self.collapsed = False
        self.current_task: dict[str, Any] | None = None
        self.current_followups: list[dict[str, Any]] = []
        self.last_action: dict[str, str] | None = None
        self.active_drawer: str | None = None  # None | schedule | note | more
        self.note_target: str = "current"  # current | previous
        self.note_mode = False
        self.schedule_kind = tk.StringVar(master=root, value="once")
        self.tdx_link_enabled = tk.BooleanVar(master=root, value=True)
        self.tdx_seq = 0
        self.tdx_status = "idle"  # idle | switching | confirmed | mismatch | manual_confirm | not_found
        self.tdx_observed_name: str | None = None
        self.pattern_key_filter: str = ""
        self.source_filter: str = ""
        self._cached_all_total: int = 0
        self._cached_followup_count: int = 0
        self._cached_pattern_groups: list[dict[str, Any]] = []
        self.pattern_groups: list[dict[str, Any]] = []
        self._pattern_label_to_filter: dict[str, tuple[str, str]] = {}
        self.pattern_var = tk.StringVar(master=root, value="全部任务")

        root.title("PSE 复盘小窗")
        root.attributes("-topmost", True)
        root.geometry(f"{self.WIDTH}x{self.HEIGHT_BASE}+40+80")
        root.resizable(False, False)
        root.configure(bg=THEME["bg"])

        # 1. 标题栏（折叠态始终保留）
        self.header = tk.Frame(root, bg=THEME["surface"], padx=10, pady=7)
        self.header.pack(fill=tk.X)
        self.code_label = tk.Label(
            self.header,
            text="暂无任务",
            fg=THEME["text"],
            bg=THEME["surface"],
            font=("Consolas", 11, "bold"),
        )
        self.code_label.pack(side=tk.LEFT)
        self.status_label = tk.Label(
            self.header,
            text="连接中",
            fg=THEME["warn"],
            bg=THEME["surface"],
            font=("Microsoft YaHei UI", 8),
        )
        self.status_label.pack(side=tk.LEFT, padx=(8, 0))
        self.toggle_btn = tk.Button(
            self.header,
            text="折叠",
            command=self.toggle_collapse,
            bg=THEME["border"],
            fg=THEME["text"],
            activebackground="#475569",
            activeforeground=THEME["text"],
            relief=tk.FLAT,
            padx=8,
            pady=1,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self.toggle_btn.pack(side=tk.RIGHT)

        # 2. 主体
        self.body = tk.Frame(root, bg=THEME["bg"], padx=10, pady=8)
        self.body.pack(fill=tk.BOTH, expand=True)

        # 2a. 信息栏 + 轻量复制按钮
        meta_row = tk.Frame(self.body, bg=THEME["bg"])
        meta_row.pack(fill=tk.X, pady=(0, 6))
        self.info_label = tk.Label(
            meta_row,
            text="进度 0/0 · —",
            fg=THEME["subtext"],
            bg=THEME["bg"],
            font=("Microsoft YaHei UI", 9),
        )
        self.info_label.pack(side=tk.LEFT)
        self.copy_btn = tk.Button(
            meta_row,
            text="复制代码",
            command=self.copy_code,
            bg=THEME["ghost"],
            fg=THEME["subtext"],
            activebackground=THEME["border"],
            activeforeground=THEME["text"],
            relief=tk.FLAT,
            padx=7,
            pady=1,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self.copy_btn.pack(side=tk.RIGHT)
        self.jump_btn = tk.Button(
            meta_row,
            text="定位",
            command=self.jump_current_to_tdx,
            bg="#1d4ed8",
            fg="#ffffff",
            activebackground="#2563eb",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=1,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
        )
        self.jump_btn.pack(side=tk.RIGHT, padx=(0, 4))

        # 2a-1. 布林编排规则过滤下拉（优先复盘指定规则）
        self.pattern_row = tk.Frame(self.body, bg=THEME["bg"])
        self.pattern_row.pack(fill=tk.X, pady=(0, 5))
        tk.Label(
            self.pattern_row,
            text="编排",
            fg=THEME["muted"],
            bg=THEME["bg"],
            font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.pattern_combo = ttk.Combobox(
            self.pattern_row,
            textvariable=self.pattern_var,
            state="readonly",
            font=("Microsoft YaHei UI", 8),
        )
        self.pattern_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.pattern_combo.bind("<<ComboboxSelected>>", self._on_pattern_selected)

        # 2a-2. 通达信 L4 核对状态行
        self.tdx_label = tk.Label(
            self.body,
            text="通达信: 未检测",
            fg=THEME["muted"],
            bg=THEME["bg"],
            font=("Microsoft YaHei UI", 8),
            anchor=tk.W,
        )
        self.tdx_label.pack(fill=tk.X, pady=(0, 4))

        # 2b. 主评价按钮（视觉焦点）
        rate_row = tk.Frame(self.body, bg=THEME["bg"])
        rate_row.pack(fill=tk.X, pady=(0, 6))
        for idx, (text, grade, color) in enumerate([
            ("完美", "perfect", THEME["perfect"]),
            ("符合", "good", THEME["good"]),
            ("差一点", "near", THEME["near"]),
            ("不符合", "reject", THEME["reject"]),
        ]):
            btn = tk.Button(
                rate_row,
                text=text,
                bg=color,
                fg="#ffffff",
                activebackground=color,
                activeforeground="#ffffff",
                relief=tk.FLAT,
                pady=7,
                font=("Microsoft YaHei UI", 9, "bold"),
                cursor="hand2",
                command=lambda g=grade: self.submit_action({"action": "rate", "grade": g}),
            )
            btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0 if idx == 0 else 4, 0))

        # 2c. 次操作栏（简洁单行，弱视觉权重）
        sec_row = tk.Frame(self.body, bg=THEME["bg"])
        sec_row.pack(fill=tk.X)

        def mk_sec(parent, label, cmd):
            return tk.Button(
                parent,
                text=label,
                command=cmd,
                bg=THEME["ghost"],
                fg=THEME["subtext"],
                activebackground=THEME["border"],
                activeforeground=THEME["text"],
                relief=tk.FLAT,
                pady=4,
                font=("Microsoft YaHei UI", 8),
                cursor="hand2",
            )

        self.skip_btn = mk_sec(sec_row, "跳过", lambda: self.submit_action({"action": "skip"}))
        self.skip_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.schedule_btn = mk_sec(sec_row, "复看", lambda: self.toggle_drawer("schedule"))
        self.schedule_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        self.note_btn = mk_sec(sec_row, "备注", lambda: self.toggle_drawer("note"))
        self.note_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        self.undo_btn = mk_sec(sec_row, "撤销", self.undo_last)
        self.undo_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        self.more_btn = mk_sec(sec_row, "更多", lambda: self.toggle_drawer("more"))
        self.more_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))

        # 2d. 状态反馈条
        self.notice_label = tk.Label(
            self.body,
            text="",
            fg=THEME["ok"],
            bg=THEME["bg"],
            font=("Microsoft YaHei UI", 8),
            anchor=tk.W,
        )
        self.notice_label.pack(fill=tk.X, pady=(6, 0))

        # 3. 按需抽屉容器（默认全部收起）
        self.drawer_host = tk.Frame(self.body, bg=THEME["surface"], padx=8, pady=7)

        # 3a. 复看抽屉
        self.schedule_drawer = tk.Frame(self.drawer_host, bg=THEME["surface"])
        sch_top = tk.Frame(self.schedule_drawer, bg=THEME["surface"])
        sch_top.pack(fill=tk.X)
        tk.Radiobutton(
            sch_top, text="单次", variable=self.schedule_kind, value="once",
            bg=THEME["surface"], fg=THEME["text"], selectcolor=THEME["bg"],
            activebackground=THEME["surface"], font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.LEFT)
        tk.Radiobutton(
            sch_top, text="连续", variable=self.schedule_kind, value="continuous",
            bg=THEME["surface"], fg=THEME["text"], selectcolor=THEME["bg"],
            activebackground=THEME["surface"], font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.LEFT, padx=(4, 8))
        for off in (1, 3, 5):
            tk.Button(
                sch_top,
                text=f"+{off}日",
                bg=THEME["good"],
                fg="#ffffff",
                relief=tk.FLAT,
                padx=7,
                pady=2,
                font=("Microsoft YaHei UI", 8),
                cursor="hand2",
                command=lambda o=off: self.schedule_followup(o),
            ).pack(side=tk.LEFT, padx=2)
        self.fu_list_frame = tk.Frame(self.schedule_drawer, bg=THEME["surface"])
        self.fu_list_frame.pack(fill=tk.X, pady=(5, 0))

        # 3b. 备注抽屉（支持切换当前股 / 上一只补注）
        self.note_drawer = tk.Frame(self.drawer_host, bg=THEME["surface"])
        note_top = tk.Frame(self.note_drawer, bg=THEME["surface"])
        note_top.pack(fill=tk.X, pady=(0, 4))
        self.note_target_cur_btn = tk.Button(
            note_top, text="当前股", relief=tk.FLAT, padx=7, pady=1,
            font=("Microsoft YaHei UI", 8), cursor="hand2",
            command=lambda: self.set_note_target("current"),
        )
        self.note_target_cur_btn.pack(side=tk.LEFT)
        self.note_target_prev_btn = tk.Button(
            note_top, text="上一只补注", relief=tk.FLAT, padx=7, pady=1,
            font=("Microsoft YaHei UI", 8), cursor="hand2",
            state=tk.DISABLED,
            command=lambda: self.set_note_target("previous"),
        )
        self.note_target_prev_btn.pack(side=tk.LEFT, padx=(6, 0))

        note_input_row = tk.Frame(self.note_drawer, bg=THEME["surface"])
        note_input_row.pack(fill=tk.X)
        self.note_entry = tk.Entry(
            note_input_row,
            bg=THEME["bg"],
            fg=THEME["text"],
            insertbackground=THEME["text"],
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=THEME["border"],
            highlightcolor=THEME["good"],
        )
        self.note_entry.pack(side=tk.LEFT, expand=True, fill=tk.X, ipady=3, padx=(0, 6))
        self.note_entry.bind("<FocusIn>", lambda _e: setattr(self, "note_mode", True))
        self.note_entry.bind("<FocusOut>", lambda _e: setattr(self, "note_mode", False))
        self.note_entry.bind("<Return>", lambda _e: self.save_note())
        tk.Button(
            note_input_row,
            text="保存",
            bg=THEME["good"],
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
            command=self.save_note,
        ).pack(side=tk.RIGHT)

        # 3c. 更多抽屉（低频工具）
        self.more_drawer = tk.Frame(self.drawer_host, bg=THEME["surface"])
        tk.Checkbutton(
            self.more_drawer,
            text="启用通达信自动联动 (L3 切股 / L4 标题核对)",
            variable=self.tdx_link_enabled,
            bg=THEME["surface"],
            fg=THEME["subtext"],
            selectcolor=THEME["bg"],
            activebackground=THEME["surface"],
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor=tk.W, pady=(0, 4))
        more_row = tk.Frame(self.more_drawer, bg=THEME["surface"])
        more_row.pack(fill=tk.X)
        tk.Button(
            more_row,
            text="同步复盘板块 (新增/待看)",
            bg="#0d9488",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=4,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
            command=self.sync_review_blocks,
        ).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
        tk.Button(
            more_row,
            text="刷新 / 补交",
            bg=THEME["border"],
            fg=THEME["text"],
            relief=tk.FLAT,
            padx=8,
            pady=4,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
            command=self.refresh_and_flush,
        ).pack(side=tk.LEFT)
        tk.Button(
            self.more_drawer,
            text="采集当前通达信历史形态 (Alt+C)",
            bg="#4f46e5",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=4,
            font=("Microsoft YaHei UI", 8),
            cursor="hand2",
            command=self.open_capture_dialog,
        ).pack(fill=tk.X, pady=(4, 0))

        # 快捷键（仅 Alt+组合键，输入备注期间禁用）
        for key, grade in [("1", "perfect"), ("2", "good"), ("3", "near"), ("4", "reject")]:
            root.bind(f"<Alt-Key-{key}>", lambda _e, g=grade: self._on_hotkey(g))
        root.bind("<Alt-Key-t>", lambda _e: self.copy_code() if not self.note_mode else None)
        root.bind("<Alt-Key-r>", lambda _e: self.toggle_drawer("schedule") if not self.note_mode else None)
        root.bind("<Alt-Key-n>", lambda _e: self.toggle_drawer("note") if not self.note_mode else None)
        root.bind("<Alt-Key-c>", lambda _e: self.open_capture_dialog() if not self.note_mode else None)
        root.bind("<Escape>", lambda _e: self.close_drawer())

        self._update_note_target_styles()
        self.refresh_and_flush()
        self._resize_to_fit()
        self.root.after(800, self._poll_tdx_title)

    def _api(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> tuple[int, dict[str, Any]]:
        return _http_json(
            method,
            f"{self.api_base}{path}",
            payload,
            timeout=timeout,
            ssl_verify=self.ssl_verify,
        )

    def _resize_to_fit(self) -> None:
        if self.collapsed:
            self.root.geometry(f"{self.WIDTH}x{self.HEIGHT_COLLAPSED}")
            return
        self.root.update_idletasks()
        needed = max(self.HEIGHT_BASE, self.body.winfo_reqheight() + self.header.winfo_reqheight() + 8)
        self.root.geometry(f"{self.WIDTH}x{needed}")

    def _set_notice(self, text: str, color: str | None = None) -> None:
        self.notice_label.config(text=text, fg=color or THEME["ok"])
        self._resize_to_fit()

    def _on_hotkey(self, grade: str) -> None:
        if self.note_mode or not self.current_task:
            return
        if self.tdx_link_enabled.get() and self.tdx_status == "mismatch":
            self._set_notice(
                f"通达信显示 {self.tdx_observed_name} ≠ {self.current_task.get('name')}，已阻止快捷评价",
                THEME["warn"],
            )
            return
        self.submit_action({"action": "rate", "grade": grade})

    def _render_tdx_status(self) -> None:
        if not self.tdx_link_enabled.get():
            self.tdx_label.config(text="通达信: 自动联动已关（手动核对）", fg=THEME["muted"])
            return
        cur_name = str((self.current_task or {}).get("name") or "")
        st = self.tdx_status
        obs = self.tdx_observed_name
        if st == "confirmed":
            self.tdx_label.config(text=f"通达信: 已核对 {obs}", fg=THEME["ok"])
        elif st == "switching":
            self.tdx_label.config(text=f"通达信: 正在切换至 {cur_name}…", fg=THEME["warn"])
        elif st == "mismatch":
            self.tdx_label.config(text=f"通达信: 当前「{obs}」≠「{cur_name}」（已锁快捷键）", fg=THEME["err"])
        elif st == "not_found":
            self.tdx_label.config(text="通达信: 未检测到窗口（手动模式）", fg=THEME["muted"])
        elif st == "manual_confirm":
            self.tdx_label.config(text="通达信: 未在K线分析图，请人工核对", fg=THEME["warn"])
        else:
            self.tdx_label.config(text="通达信: 待核对", fg=THEME["muted"])

    def _poll_tdx_title(self) -> None:
        try:
            if self.tdx_link_enabled.get() and self.current_task and self.tdx_status != "switching":
                hwnd = tdx_controller.find_tdx_main_hwnd()
                if not hwnd:
                    self.tdx_status = "not_found"
                    self.tdx_observed_name = None
                else:
                    obs, _title = tdx_controller.read_active_chart_name(hwnd)
                    self.tdx_observed_name = obs
                    exp_name = str(self.current_task.get("name") or "")
                    if not obs:
                        self.tdx_status = "manual_confirm"
                    elif tdx_controller.normalize_stock_name(obs) == tdx_controller.normalize_stock_name(exp_name):
                        self.tdx_status = "confirmed"
                    else:
                        self.tdx_status = "mismatch"
            self._render_tdx_status()
        except Exception:
            pass
        try:
            if self.root.winfo_exists():
                self.root.after(700, self._poll_tdx_title)
        except Exception:
            pass

    def jump_current_to_tdx(self) -> None:
        if not self.current_task:
            return
        code = str(self.current_task["code"])
        expected_name = str(self.current_task.get("name") or "")
        self.tdx_seq += 1
        my_seq = self.tdx_seq
        self.tdx_status = "switching"
        self.tdx_observed_name = None
        self._render_tdx_status()

        def _worker():
            ok, msg = tdx_controller.jump_to_stock_digits(code)
            if my_seq != self.tdx_seq:
                return
            if not ok:
                self.root.after(0, lambda: (
                    setattr(self, "tdx_status", "not_found"),
                    self._render_tdx_status(),
                    self._set_notice(msg, THEME["warn"]),
                ))
                return
            res = tdx_controller.verify_switched(
                expected_name,
                timeout_sec=2.0,
                poll_sec=0.1,
                is_cancelled=lambda: my_seq != self.tdx_seq,
            )
            if my_seq != self.tdx_seq or res["status"] == "cancelled":
                return

            def _apply():
                self.tdx_status = str(res["status"])
                self.tdx_observed_name = res.get("observed_name")
                self._render_tdx_status()
                if self.tdx_status == "confirmed":
                    self._set_notice(f"已切到并核对：{self.tdx_observed_name}")
                elif self.tdx_status == "mismatch":
                    self._set_notice(f"切股后标题仍是 {self.tdx_observed_name}", THEME["warn"])

            self.root.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.body.pack_forget()
            self.toggle_btn.config(text="展开")
        else:
            self.body.pack(fill=tk.BOTH, expand=True)
            self.toggle_btn.config(text="折叠")
        self._resize_to_fit()

    def close_drawer(self) -> None:
        if self.active_drawer is None:
            return
        self.active_drawer = None
        for d in (self.schedule_drawer, self.note_drawer, self.more_drawer):
            d.pack_forget()
        self.drawer_host.pack_forget()
        self._sync_drawer_btn_styles()
        self._resize_to_fit()

    def toggle_drawer(self, name: str) -> None:
        if self.collapsed:
            self.toggle_collapse()
        if self.active_drawer == name:
            self.close_drawer()
            return
        self.active_drawer = name
        for d in (self.schedule_drawer, self.note_drawer, self.more_drawer):
            d.pack_forget()
        self.drawer_host.pack(fill=tk.X, pady=(4, 0))
        if name == "schedule":
            self.schedule_drawer.pack(fill=tk.X)
            self._render_followups()
        elif name == "note":
            self.note_drawer.pack(fill=tk.X)
            self.set_note_target("current")
            self.note_entry.focus_set()
        elif name == "more":
            self.more_drawer.pack(fill=tk.X)
        self._sync_drawer_btn_styles()
        self._resize_to_fit()

    def _sync_drawer_btn_styles(self) -> None:
        mapping = [
            (self.schedule_btn, "schedule"),
            (self.note_btn, "note"),
            (self.more_btn, "more"),
        ]
        for btn, name in mapping:
            active = self.active_drawer == name
            btn.config(
                bg=THEME["ghost_active"] if active else THEME["ghost"],
                fg="#ffffff" if active else THEME["subtext"],
            )

    def _update_note_target_styles(self) -> None:
        is_cur = self.note_target == "current"
        self.note_target_cur_btn.config(
            bg=THEME["good"] if is_cur else THEME["bg"],
            fg="#ffffff" if is_cur else THEME["muted"],
        )
        self.note_target_prev_btn.config(
            bg=THEME["near"] if not is_cur else THEME["bg"],
            fg="#ffffff" if not is_cur else THEME["muted"],
        )

    def set_note_target(self, target: str) -> None:
        if target == "previous" and not self.last_action:
            return
        self.note_target = target
        self._update_note_target_styles()
        self.note_entry.focus_set()

    def _render_followups(self) -> None:
        for child in self.fu_list_frame.winfo_children():
            child.destroy()
        for fu in self.current_followups[:3]:
            row = tk.Frame(self.fu_list_frame, bg=THEME["bg"])
            row.pack(fill=tk.X, pady=1)
            tag = "自动" if fu.get("is_auto") else "手动"
            kind = "单次" if fu.get("kind") == "once" else "连续"
            tk.Label(
                row,
                text=f"{tag}·{kind}·{fu.get('due_date')}",
                fg=THEME["subtext"],
                bg=THEME["bg"],
                font=("Microsoft YaHei UI", 8),
            ).pack(side=tk.LEFT, padx=6, pady=2)
            tk.Button(
                row,
                text="取消",
                bg="#7f1d1d",
                fg="#fecaca",
                relief=tk.FLAT,
                font=("Microsoft YaHei UI", 8),
                padx=6,
                cursor="hand2",
                command=lambda fid=fu["followup_id"]: self.submit_action(
                    {"action": "cancel_schedule", "followup_id": fid}
                ),
            ).pack(side=tk.RIGHT, padx=2, pady=1)

    def open_capture_dialog(self) -> None:
        """弹出「采集历史形态」对话框（场景三）。"""
        dlg = tk.Toplevel(self.root)
        dlg.title("采集历史形态")
        dlg.attributes("-topmost", True)
        dlg_w, dlg_h = 360, 368
        self.root.update_idletasks()
        px = self.root.winfo_rootx()
        py = self.root.winfo_rooty()
        pw = max(self.WIDTH, self.root.winfo_width())
        ph = self.root.winfo_height()
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        # 优先贴在复盘小窗正下方并右对齐；下方空间不够则贴在上方
        dx = max(8, min(px + pw - dlg_w, sw - dlg_w - 8))
        dy = py + ph + 8
        if dy + dlg_h > sh - 40:
            dy = max(8, py - dlg_h - 8)
        dlg.geometry(f"{dlg_w}x{dlg_h}+{dx}+{dy}")
        dlg.configure(bg=THEME["bg"])
        dlg.resizable(False, False)

        # 自动尝试读取通达信当前分析图股票名称并反查代码
        init_code = str((self.current_task or {}).get("code") or "")
        init_name = str((self.current_task or {}).get("name") or "")
        obs_name, _title = tdx_controller.read_active_chart_name()
        if obs_name:
            init_name = obs_name
            try:
                q = urllib.parse.urlencode({"q": obs_name, "limit": 5})
                st, resp = self._api("GET", f"/api/stocks/search?{q}", timeout=3.0)
                if st == 200 and resp.get("success"):
                    items = (resp.get("data") or {}).get("items") or []
                    exact = next((i for i in items if tdx_controller.normalize_stock_name(i.get("name")) == tdx_controller.normalize_stock_name(obs_name)), None)
                    picked = exact or (items[0] if items else None)
                    if picked:
                        init_code = str(picked.get("code") or init_code)
                        init_name = str(picked.get("name") or obs_name)
            except Exception:
                pass

        frame = tk.Frame(dlg, bg=THEME["bg"], padx=14, pady=12)
        frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(frame, text="采集历史形态（不计入日常认可率）", fg=THEME["text"], bg=THEME["bg"], font=("Microsoft YaHei UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 8))

        def mk_row(label: str):
            r = tk.Frame(frame, bg=THEME["bg"])
            r.pack(fill=tk.X, pady=3)
            tk.Label(r, text=label, width=9, anchor=tk.W, fg=THEME["subtext"], bg=THEME["bg"], font=("Microsoft YaHei UI", 9)).pack(side=tk.LEFT)
            return r

        r_code = mk_row("股票代码")
        code_var = tk.StringVar(master=dlg, value=init_code)
        tk.Entry(r_code, textvariable=code_var, bg=THEME["surface"], fg=THEME["text"], insertbackground=THEME["text"], relief=tk.FLAT).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=2)
        if init_name:
            tk.Label(r_code, text=init_name, fg=THEME["ok"], bg=THEME["bg"], font=("Microsoft YaHei UI", 9)).pack(side=tk.LEFT, padx=(6, 0))

        r_period = mk_row("周期")
        period_var = tk.StringVar(master=dlg, value="日线")
        ttk.Combobox(r_period, textvariable=period_var, values=("日线", "周线", "月线"), state="readonly", width=10).pack(side=tk.LEFT)

        r_date = mk_row("理想日期")
        date_var = tk.StringVar(master=dlg, value="")
        tk.Entry(r_date, textvariable=date_var, bg=THEME["surface"], fg=THEME["text"], insertbackground=THEME["text"], relief=tk.FLAT).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=2)
        tk.Label(r_date, text="YYYY-MM-DD 可空", fg=THEME["muted"], bg=THEME["bg"], font=("Microsoft YaHei UI", 7)).pack(side=tk.LEFT, padx=(4, 0))

        r_grade = mk_row("评价")
        grade_var = tk.StringVar(master=dlg, value="完美")
        ttk.Combobox(r_grade, textvariable=grade_var, values=("完美", "符合", "差一点", "不符合"), state="readonly", width=10).pack(side=tk.LEFT)

        save_shot_var = tk.BooleanVar(master=dlg, value=True)
        open_web_var = tk.BooleanVar(master=dlg, value=False)
        tk.Checkbutton(frame, text="保存当前通达信图表截图（含未来走势标记）", variable=save_shot_var, bg=THEME["bg"], fg=THEME["subtext"], selectcolor=THEME["surface"], activebackground=THEME["bg"], font=("Microsoft YaHei UI", 8)).pack(anchor=tk.W, pady=(6, 1))
        tk.Checkbutton(frame, text="保存后打开 PSE 网页精细标注", variable=open_web_var, bg=THEME["bg"], fg=THEME["subtext"], selectcolor=THEME["surface"], activebackground=THEME["bg"], font=("Microsoft YaHei UI", 8)).pack(anchor=tk.W, pady=(0, 6))

        tk.Label(frame, text="备注：", fg=THEME["subtext"], bg=THEME["bg"], font=("Microsoft YaHei UI", 8)).pack(anchor=tk.W)
        note_text = tk.Text(frame, height=3, bg=THEME["surface"], fg=THEME["text"], insertbackground=THEME["text"], relief=tk.FLAT, font=("Microsoft YaHei UI", 9))
        note_text.pack(fill=tk.X, pady=(2, 8))

        grade_map = {"完美": "perfect", "符合": "good", "差一点": "near", "不符合": "reject"}

        def do_save(force_open_web: bool = False) -> None:
            raw_code = code_var.get().strip().lower()
            if not raw_code:
                messagebox.showwarning("提示", "请填写证券代码（如 sh600612）", parent=dlg)
                return
            payload: dict[str, Any] = {
                "code": raw_code,
                "grade": grade_map.get(grade_var.get(), "perfect"),
                "note": f"[{period_var.get()}] {note_text.get('1.0', tk.END).strip()}".strip(),
            }
            dt_str = date_var.get().strip()
            if dt_str:
                payload["as_of"] = dt_str
            try:
                st, resp = self._api("POST", "/api/pse/v1/samples", payload, timeout=8.0)
                if st not in (200, 201) or not resp.get("success"):
                    messagebox.showerror("保存失败", (resp.get("error") or {}).get("message") or f"HTTP {st}", parent=dlg)
                    return
                sample_id = resp["data"]["sample_id"]
                shot_msg = ""
                if save_shot_var.get():
                    png_bytes, shot_err = tdx_controller.capture_window_png_bytes()
                    if png_bytes:
                        att_st, att_resp = self._api(
                            "POST",
                            f"/api/pse/v1/samples/{sample_id}/attachments",
                            {
                                "filename": f"tdx_{digits_only_code(raw_code)}.png",
                                "content_type": "image/png",
                                "content_base64": base64.b64encode(png_bytes).decode("ascii"),
                                "source": "original_screenshot",
                                "contains_future": True,
                            },
                            timeout=15.0,
                        )
                        shot_msg = "（含截图）" if (att_st in (200, 201) and att_resp.get("success")) else "（截图上传失败）"
                    else:
                        shot_msg = f"（截图跳过：{shot_err}）"
                self._set_notice(f"已采集样本 #{sample_id} {digits_only_code(raw_code)}{shot_msg}")
                if force_open_web or open_web_var.get():
                    base_web = os.getenv("PSE_WEB_URL", "http://localhost:5173").rstrip("/")
                    webbrowser.open(f"{base_web}/?tab=pse_samples&sample_id={sample_id}")
                dlg.destroy()
            except Exception as ex:
                messagebox.showerror("网络错误", str(ex), parent=dlg)

        btn_row = tk.Frame(frame, bg=THEME["bg"])
        btn_row.pack(fill=tk.X)
        tk.Button(btn_row, text="快速保存", bg=THEME["perfect"], fg="#ffffff", relief=tk.FLAT, padx=14, pady=5, cursor="hand2", command=lambda: do_save(False)).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 4))
        tk.Button(btn_row, text="精细录入", bg=THEME["good"], fg="#ffffff", relief=tk.FLAT, padx=14, pady=5, cursor="hand2", command=lambda: do_save(True)).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(4, 0))

    def copy_code(self) -> None:
        if not self.current_task:
            return
        pure = digits_only_code(str(self.current_task["code"]))
        if not pure:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(pure)
            self.root.update()
            self._set_notice(f"已复制 {pure}")
        except Exception:
            self._set_notice(f"代码: {pure}", THEME["warn"])

    def sync_review_blocks(self) -> None:
        if self.on_sync_review_blocks is not None:
            self._set_notice("已触发同步 PSE新增 / PSE待看…", THEME["warn"])
            self.on_sync_review_blocks()
            return

        def _push():
            try:
                self._api("POST", "/api/pse/v1/desktop/blocks/push", {"kind": "new"})
                code, resp = self._api("POST", "/api/pse/v1/desktop/blocks/push", {"kind": "pending"})
                if code == 200 and resp.get("success"):
                    n = resp["data"].get("code_count", 0)
                    self.root.after(0, lambda: self._set_notice(f"已推送 PSE待看({n}只)"))
                else:
                    self.root.after(0, lambda: self._set_notice("推送失败，请检查后端", THEME["err"]))
            except Exception:
                self.root.after(0, lambda: self._set_notice("网络错误，推送失败", THEME["err"]))

        threading.Thread(target=_push, daemon=True).start()

    def schedule_followup(self, offset_sessions: int) -> None:
        if not self.current_task:
            return
        self.submit_action({"action": "schedule", "kind": self.schedule_kind.get(), "offset_sessions": offset_sessions})
        self._set_notice(f"已安排 +{offset_sessions} 个交易日复看")
        self.close_drawer()

    def _on_pattern_selected(self, _event=None) -> None:
        label = self.pattern_var.get()
        new_source, new_key = self._pattern_label_to_filter.get(label, ("", ""))
        if new_source == self.source_filter and new_key == self.pattern_key_filter:
            return
        self.source_filter = new_source
        self.pattern_key_filter = new_key
        self.refresh_and_flush()
        if self.tdx_link_enabled.get() and self.current_task:
            self.jump_current_to_tdx()

    def _update_pattern_combo(
        self,
        groups: list[dict[str, Any]],
        *,
        all_total: int = 0,
        followup_count: int = 0,
    ) -> None:
        self.pattern_groups = list(groups or [])
        fallback_total = sum(int(g.get("count") or 0) for g in self.pattern_groups)
        total_cnt = all_total if all_total > 0 else fallback_total
        all_label = f"全部任务 ({total_cnt})" if total_cnt else "全部任务"
        labels = [all_label]
        mapping: dict[str, tuple[str, str]] = {all_label: ("", "")}
        cur_label = all_label

        if followup_count > 0 or self.source_filter == "followup":
            fu_label = f"到期复看 ({followup_count})"
            labels.append(fu_label)
            mapping[fu_label] = ("followup", "")
            if self.source_filter == "followup":
                cur_label = fu_label

        for g in self.pattern_groups:
            pk = str(g.get("pattern_key") or "").strip()
            if not pk:
                continue
            pname = str(g.get("pattern_name") or pk)
            cnt = int(g.get("count") or 0)
            lb = f"{pname} ({cnt})"
            # 防止重名冲突
            if lb in mapping:
                lb = f"{pname} [{pk[:6]}] ({cnt})"
            labels.append(lb)
            mapping[lb] = ("", pk)
            if not self.source_filter and pk == self.pattern_key_filter:
                cur_label = lb

        self._pattern_label_to_filter = mapping
        self.pattern_combo["values"] = labels
        self.pattern_var.set(cur_label)
        if (self.pattern_key_filter or self.source_filter) and cur_label == all_label:
            self.pattern_key_filter = ""
            self.source_filter = ""

    def refresh_and_flush(self) -> None:
        self.flush_pending()
        try:
            params: dict[str, Any] = {"group": "today", "limit": 200}
            if self.source_filter:
                params["source"] = self.source_filter
            if self.pattern_key_filter:
                params["pattern_key"] = self.pattern_key_filter
            qs = urllib.parse.urlencode(params)
            code, resp = self._api("GET", f"/api/pse/v1/reviews?{qs}")
            if code != 200 or not resp.get("success"):
                self.status_label.config(text="同步异常", fg=THEME["err"])
                return
            data = resp["data"]
            items = data.get("items") or []
            counts = data.get("counts") or {}
            is_filtered = bool(self.pattern_key_filter or self.source_filter)

            raw_groups = list(data.get("pattern_groups") or [])
            if not self.source_filter:
                self._cached_pattern_groups = raw_groups
            if not is_filtered:
                self._cached_all_total = int(counts.get("total") or len(items))
                self._cached_followup_count = sum(
                    1 for t in items if "followup" in (t.get("sources") or [])
                )
            elif self.source_filter == "followup":
                self._cached_followup_count = int(data.get("total") or len(items))
                if int(counts.get("total") or 0) > 0:
                    self._cached_all_total = int(counts.get("total") or 0)
            elif int(counts.get("total") or 0) > 0:
                self._cached_all_total = int(counts.get("total") or 0)

            self._update_pattern_combo(
                self._cached_pattern_groups if self.source_filter else raw_groups,
                all_total=self._cached_all_total,
                followup_count=self._cached_followup_count,
            )

            pending_items = [t for t in items if t.get("state") == "pending"]
            resume_id = data.get("resume_task_id")
            if is_filtered:
                self.current_task = pending_items[0] if pending_items else (items[0] if items else None)
            else:
                self.current_task = next(
                    (t for t in items if t["task_id"] == resume_id),
                    pending_items[0] if pending_items else (items[0] if items else None),
                )
            if is_filtered:
                done = sum(1 for t in items if t.get("state") in ("rated", "skipped"))
                total = int(data.get("total") or len(items))
            else:
                done = int(counts.get("rated") or 0) + int(counts.get("skipped") or 0)
                total = int(counts.get("total") or 0)
            pending_offline = self.queue.count()
            self.status_label.config(
                text=f"未同步:{pending_offline}" if pending_offline else "已连接",
                fg=THEME["warn"] if pending_offline else THEME["ok"],
            )
            if self.current_task:
                pure = digits_only_code(self.current_task["code"])
                name = str(self.current_task.get("name") or "").strip()
                self.code_label.config(text=f"{pure} {name}".strip())
                self.info_label.config(text=f"进度 {done}/{total} · {self.current_task['target_date']}")
                self._fetch_current_followups(self.current_task["task_id"])
            else:
                self.code_label.config(text="暂无待看")
                self.info_label.config(text=f"进度 {done}/{total}")
                self.current_followups = []
            if self.last_action:
                prev_pure = digits_only_code(self.last_action["code"])
                self.note_target_prev_btn.config(state=tk.NORMAL, text=f"上一只 {prev_pure}")
            else:
                self.note_target_prev_btn.config(state=tk.DISABLED, text="上一只补注")
        except Exception as ex:
            self.status_label.config(text="离线", fg=THEME["err"])
            self._set_notice(f"连接失败：{ex}", THEME["err"])

    def _fetch_current_followups(self, task_id: str) -> None:
        try:
            code, resp = self._api("GET", f"/api/pse/v1/reviews/{task_id}")
            if code == 200 and resp.get("success"):
                self.current_followups = list(resp["data"].get("followups") or [])
                if self.active_drawer == "schedule":
                    self._render_followups()
                    self._resize_to_fit()
        except Exception:
            pass

    def flush_pending(self) -> None:
        items = self.queue.load()
        if not items:
            return
        remaining: list[dict[str, Any]] = []
        for item in items:
            task_id = item["task_id"]
            body = item["body"]
            try:
                status, resp = self._api("POST", f"/api/pse/v1/reviews/{task_id}/actions", body)
                if status == 200 and resp.get("success"):
                    continue
                if status == 409:
                    messagebox.showwarning("离线操作冲突", f"任务 {body.get('code')} 存在冲突：{resp.get('error', {}).get('message')}")
                    continue
                remaining.append(item)
            except Exception:
                remaining.append(item)
        self.queue.save(remaining)

    def submit_action(self, extra: dict[str, Any], target_task: dict[str, Any] | None = None) -> None:
        t = target_task or self.current_task
        if not t:
            return
        body = {
            "op_id": str(uuid.uuid4()),
            "expected_version": t["version"],
            "target_date": t["target_date"],
            "code": t["code"],
            "candidate_id": t["candidate_id"],
            "evidence_id": t["evidence_id"],
            "client": "desktop",
            **extra,
        }
        try:
            status, resp = self._api("POST", f"/api/pse/v1/reviews/{t['task_id']}/actions", body)
            if status == 200 and resp.get("success"):
                self.last_action = {
                    "task_id": t["task_id"],
                    "code": t["code"],
                    "revision_id": resp["data"]["revision_id"],
                }
                if resp["data"].get("auto_followup"):
                    self._set_notice(f"已自动安排复看 {digits_only_code(t['code'])}（{resp['data']['auto_followup']['due_date']}）")
                prev_task_id = t["task_id"]
                self.refresh_and_flush()
                if (
                    extra.get("action") in ("rate", "skip")
                    and self.tdx_link_enabled.get()
                    and self.current_task
                    and self.current_task["task_id"] != prev_task_id
                ):
                    self.jump_current_to_tdx()
            elif status == 409:
                messagebox.showwarning("冲突提示", resp.get("error", {}).get("message", "任务已变化，请刷新核对"))
                self.refresh_and_flush()
            else:
                self.queue.enqueue({"task_id": t["task_id"], "body": body})
                self.status_label.config(text=f"未同步:{self.queue.count()}", fg=THEME["warn"])
        except Exception:
            self.queue.enqueue({"task_id": t["task_id"], "body": body})
            self.status_label.config(text=f"未同步:{self.queue.count()}", fg=THEME["warn"])

    def undo_last(self) -> None:
        if not self.last_action:
            return
        try:
            code, resp = self._api("GET", f"/api/pse/v1/reviews/{self.last_action['task_id']}")
            if code == 200 and resp.get("success"):
                self.submit_action(
                    {"action": "undo", "revision_id": self.last_action["revision_id"]},
                    target_task=resp["data"]["task"],
                )
        except Exception:
            self._set_notice("撤销失败，请检查网络", THEME["err"])

    def save_note(self) -> None:
        note = self.note_entry.get().strip()
        if not note:
            return
        if self.note_target == "previous" and self.last_action:
            try:
                code, resp = self._api("GET", f"/api/pse/v1/reviews/{self.last_action['task_id']}")
                if code == 200 and resp.get("success"):
                    self.submit_action({"action": "annotate", "note": note}, target_task=resp["data"]["task"])
                    self._set_notice(f"已为上一只 {digits_only_code(self.last_action['code'])} 补注")
            except Exception:
                self._set_notice("补注失败，请检查网络", THEME["err"])
        elif self.current_task:
            self.submit_action({"action": "annotate", "note": note})
            self._set_notice(f"已保存 {digits_only_code(self.current_task['code'])} 备注")
        self.note_entry.delete(0, tk.END)
        self.close_drawer()


def main() -> None:
    root = tk.Tk()
    PseMiniWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
