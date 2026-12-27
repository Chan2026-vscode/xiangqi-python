"""Tkinter 界面：楚河汉界 · 中国象棋人机对弈。"""
from __future__ import annotations

import base64
import math
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import messagebox, simpledialog

from . import engine as E
from . import lan as L
from . import llm as LLM
from . import websearch as WS
from .ai import ChessAI, DIFFICULTIES, DIFFICULTY_ORDER, hint_position_bias
from .audio import AudioManager

ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT_DIR / "assets"

HUMAN_SIDE = E.RED
AI_SIDE = E.BLACK
MODE_AI = "ai"
MODE_LAN = "lan"

# 配色：墨绿 + 宣纸 + 朱砂 + 鎏金
C_BG = "#0F211D"
C_BG_DEEP = "#081411"
C_PANEL = "#F5EFE1"
C_CARD = "#FFFBF2"
C_CARD_LINE = "#E2D6BC"
C_INK = "#1F2D29"
C_INK_SOFT = "#5D665F"
C_MUTED = "#8A8578"
C_RED = "#B5382D"
C_RED_SOFT = "#C85A4D"
C_GREEN = "#1E4D45"
C_GREEN_HOVER = "#28645A"
C_GOLD = "#C6943A"
C_GOLD_BRIGHT = "#F2C766"
C_GOLD_HOVER = "#D4A54B"
C_HINT = "#0B7F8C"
C_BTN_IDLE = "#EEE5D2"
C_BTN_IDLE_HOVER = "#E5D9C0"
C_HISTORY_BG = "#FBF6EA"
C_HISTORY_LINE = "#EFE5D1"


def _pick_family(candidates: list[str], fallback: str = "Arial") -> str:
    try:
        families = set(tkfont.families())
    except Exception:
        return fallback
    for c in candidates:
        if c in families:
            return c
    return fallback


def _fmt_int(n: int) -> str:
    return f"{int(n):,}"


class XiangqiGUI:
    PERPETUAL_CHECK_LIMIT = 6
    AUTO_NEXT_DELAY_MS = 4000
    CELL = 56
    PIECE_SIZE = 54
    PAD_X = 18
    PAD_Y = 16
    WIN_W = 1020
    WIN_H = 688
    PANEL_X = 578
    PANEL_Y = 26
    PANEL_W = 424
    PANEL_H = 636

    def __init__(self, root: tk.Tk, model_path: str | Path | None = None,
                 audio_enabled: bool = True):
        self.root = root
        self._closing = False
        self._after_jobs: dict[str, str | None] = {
            "poll": None, "think": None, "ai_delay": None, "check_alert": None,
            "piece_anim": None, "alert_queue": None, "auto_next": None,
        }
        self._check_alert: dict | None = None
        self._check_alert_start = 0.0
        self._piece_anim: dict | None = None

        self._setup_fonts()
        self._setup_window()
        self._load_images()
        self.audio = AudioManager(root=self.root, enabled=audio_enabled)
        self._build_ui()

        self.ai = ChessAI(model_path)
        self._ai_lock = threading.Lock()
        self.ai_queue: queue.Queue = queue.Queue()
        self.model_ready = False
        self.model_error: str | None = None
        self.difficulty = "medium"
        self.game_id = 0
        self._ai_cancel: threading.Event | None = None
        self.ai_thinking = False
        self.ai_failed: str | None = None
        self._ai_using_llm = False
        self._thinking_started = 0.0
        self._think_dots = 0
        self.hint_id = 0
        self._hint_cancel: threading.Event | None = None
        self.hint_thinking = False
        self.hint_move: E.Move | None = None
        self.hint_info: dict | None = None
        self.hint_failed: str | None = None

        # 对局模式 / 局域网状态
        self.mode = MODE_AI
        self.my_side = HUMAN_SIDE
        self.opponent_name = ""
        self.flip_view = False
        self.lan_node: L.LanNode | None = None
        self.lan_conn: L.LanConnection | None = None
        self.lan_lobby: tk.Toplevel | None = None
        self.lan_error: str | None = None
        self.lan_draw_pending: str | None = None
        self._action_mode: str | None = None
        self.lan_challenging: str | None = None
        self._lobby_poll_job = None
        self._lobby_peers: list[dict] = []
        self._lobby_list_sig: list[tuple] = []
        self._poll_busy = False

        # 外部大模型配置弹窗
        self.llm_dialog: tk.Toplevel | None = None
        self._llm_autosave_job = None
        self._llm_save_callback = None
        self._llm_req_id = 0
        self._llm_set_busy = None
        self._llm_cancel_event = None
        self.llm_play = False
        self._llm_play_requested = False

        self._reset_state(increment_token=False)
        self._select_difficulty("medium", initial=True)
        self._draw_board()
        self._update_panel()
        self._update_history()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-z>", lambda _e: self.undo())
        self.root.bind("<Control-Z>", lambda _e: self.undo())
        self.root.bind("<Control-n>", lambda _e: self.new_game())
        self.root.bind("<Control-N>", lambda _e: self.new_game())
        self.root.bind("<F2>", lambda _e: self.new_game())
        self.root.bind("<Control-h>", lambda _e: self.hint())
        self.root.bind("<Control-H>", lambda _e: self.hint())

        self._after_jobs["poll"] = self.root.after(50, self._poll_queue)
        self._preload_model()
        if audio_enabled:
            self.audio.start_bgm()

    # ------------------------------------------------------------------ 窗口与字体
    def _setup_fonts(self) -> None:
        self.sans = _pick_family(
            ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC",
             "WenQuanYi Micro Hei", "Source Han Sans SC", "SimHei"], "Arial")
        self.kai = _pick_family(
            ["STKaiti", "KaiTi", "Kaiti SC", "AR PL UKai CN", "Noto Serif CJK SC",
             "Source Han Serif SC", "SimSun", "Microsoft YaHei UI"], self.sans)

    def _setup_window(self) -> None:
        root = self.root
        root.title("楚河汉界 · 中国象棋")
        root.configure(bg=C_BG)
        root.resizable(False, False)
        w, h = self.WIN_W, self.WIN_H
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2 - 12)
        except Exception:
            x = y = 0
        root.geometry(f"{w}x{h}+{x}+{y}")

    @staticmethod
    def _load_photo(path: Path) -> tk.PhotoImage:
        """用 base64 数据创建 Tk 图片，避开 Windows 中文路径在 Tcl 下的编码差异。"""
        return tk.PhotoImage(data=base64.b64encode(path.read_bytes()))

    def _load_images(self) -> None:
        ui_dir = ASSETS_DIR / "ui"
        self._board_photo = self._load_photo(ui_dir / "board.png")
        self.BOARD_W = self._board_photo.width()
        self.BOARD_H = self._board_photo.height()
        self._off_x = 24 * self.CELL / 49
        self._off_y = 24 * self.CELL / 49
        self._canvas_w = self.BOARD_W + 2 * self.PAD_X
        self._canvas_h = self.BOARD_H + 2 * self.PAD_Y
        self._board_x = self.PAD_X
        self._board_y = self.PAD_Y

        self._piece_photos: dict[tuple[int, int], tk.PhotoImage] = {}
        for side, prefix in ((E.RED, "red"), (E.BLACK, "black")):
            for t, name in E.PIECE_ASSET.items():
                path = ui_dir / "pieces" / f"{prefix}_{name}.png"
                self._piece_photos[(side, t)] = self._load_photo(path)

        self._icon_photo = self._load_photo(ui_dir / "pieces" / "red_king.png")
        try:
            self.root.iconphoto(True, self._icon_photo)
        except Exception:
            pass

    # ------------------------------------------------------------------ 界面搭建
    def _build_ui(self) -> None:
        sans, kai = self.sans, self.kai
        root = self.root

        # 棋盘画布
        cy = (self.WIN_H - self._canvas_h) // 2
        self.canvas = tk.Canvas(
            root, width=self._canvas_w, height=self._canvas_h,
            bg=C_BG, highlightthickness=0, bd=0, cursor="arrow",
        )
        self.canvas.place(x=18, y=cy)
        self.canvas.bind("<Button-1>", self._on_board_click)
        self.canvas.bind("<Motion>", self._on_board_motion)

        # 右侧宣纸面板
        self.panel = tk.Frame(root, bg=C_PANEL, highlightbackground="#CDBE9F", highlightthickness=1)
        self.panel.place(x=self.PANEL_X, y=self.PANEL_Y, width=self.PANEL_W, height=self.PANEL_H)

        # 标题区
        header = tk.Frame(self.panel, bg=C_PANEL)
        header.pack(fill="x", padx=22, pady=(8, 0))
        tk.Label(header, text="楚河汉界", font=(kai, -34, "bold"), fg=C_INK, bg=C_PANEL).pack(side="left")
        badge = tk.Label(
            header, text=" PyTorch AI ", font=(sans, -12, "bold"), fg="#FFF9EC", bg=C_RED,
            padx=6, pady=3,
        )
        badge.pack(side="right", pady=(9, 0))
        self.lan_btn = tk.Button(
            header, text="局域网对战", font=(sans, -12, "bold"), fg="#5E3A1E", bg="#EFE3CA",
            activebackground="#E3D4B4", activeforeground="#5E3A1E", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, padx=9, pady=4,
            command=self._on_lan_button,
        )
        self.lan_btn.pack(side="right", padx=(0, 8), pady=(9, 0))
        tk.Label(
            self.panel, text="中国象棋 · 人机对弈", font=(sans, -12), fg=C_INK_SOFT, bg=C_PANEL,
        ).pack(anchor="w", padx=23, pady=(0, 4))
        tk.Frame(self.panel, bg=C_CARD_LINE, height=1).pack(fill="x", padx=20)

        # 难度卡片
        diff_card = tk.Frame(
            self.panel, bg=C_CARD, highlightbackground=C_CARD_LINE, highlightthickness=1,
        )
        diff_card.pack(fill="x", padx=20, pady=(6, 5))
        diff_head = tk.Frame(diff_card, bg=C_CARD)
        diff_head.pack(fill="x", padx=14, pady=(5, 2))
        tk.Label(diff_head, text="对手难度", font=(sans, -13, "bold"), fg=C_INK, bg=C_CARD).pack(side="left")
        tk.Label(diff_head, text="随时切换 · 下一步生效", font=(sans, -11), fg=C_MUTED, bg=C_CARD).pack(side="right")

        btn_row = tk.Frame(diff_card, bg=C_CARD)
        btn_row.pack(fill="x", padx=12, pady=(0, 4))
        for i in range(len(DIFFICULTY_ORDER)):
            btn_row.grid_columnconfigure(i, weight=1, uniform="diff")
        self.diff_buttons: dict[str, tk.Button] = {}
        for i, key in enumerate(DIFFICULTY_ORDER):
            cfg = DIFFICULTIES[key]
            btn = tk.Button(
                btn_row, text=f"{cfg['name']}\n{cfg['tag']}", font=(sans, -13, "bold"),
                height=2, pady=2, relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                takefocus=0, command=lambda k=key: self._select_difficulty(k),
            )
            btn.grid(row=0, column=i, sticky="nsew", padx=3)
            self.diff_buttons[key] = btn
        self.diff_desc = tk.Label(
            diff_card, text="", font=(sans, -12), fg=C_INK_SOFT, bg=C_CARD,
            justify="left", anchor="nw", wraplength=365, height=2,
        )
        self.diff_desc.pack(fill="x", padx=15, pady=(0, 5))

        # 状态卡片
        status_card = tk.Frame(
            self.panel, bg=C_CARD, highlightbackground=C_CARD_LINE, highlightthickness=1,
        )
        status_card.pack(fill="x", padx=20, pady=(0, 5))
        status_head = tk.Frame(status_card, bg=C_CARD)
        status_head.pack(fill="x", padx=14, pady=(4, 0))
        tk.Label(status_head, text="当前局面", font=(sans, -12, "bold"), fg=C_MUTED, bg=C_CARD).pack(side="left")
        self.music_btn = tk.Button(
            status_head, text=("声音：开" if self.audio.enabled else "声音：关"),
            font=(sans, -10, "bold"), fg=C_INK_SOFT, bg=C_CARD,
            activebackground="#EFE4CF", activeforeground=C_INK, relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, padx=4, pady=0,
            command=self.toggle_audio,
        )
        self.music_btn.pack(side="right")
        self.llm_play_btn = tk.Button(
            status_head, text="大模型对弈", font=(sans, -10, "bold"), fg=C_INK_SOFT, bg=C_CARD,
            activebackground="#EFE4CF", activeforeground=C_INK, relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, padx=4, pady=0,
            command=self._toggle_llm_play,
        )
        self.llm_play_btn.pack(side="right", padx=(0, 6))
        self.llm_btn = tk.Button(
            status_head, text="大模型", font=(sans, -10, "bold"), fg=C_INK_SOFT, bg=C_CARD,
            activebackground="#EFE4CF", activeforeground=C_INK, relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, padx=4, pady=0,
            command=self._open_llm_settings,
        )
        self.llm_btn.pack(side="right", padx=(0, 8))
        self._update_llm_play_btn()
        row = tk.Frame(status_card, bg=C_CARD)
        row.pack(fill="x", padx=14)
        self.turn_dot = tk.Canvas(row, width=15, height=15, bg=C_CARD, highlightthickness=0)
        self.turn_dot.pack(side="left", pady=(4, 0))
        self.turn_label = tk.Label(row, text="", font=(sans, -20, "bold"), fg=C_INK, bg=C_CARD)
        self.turn_label.pack(side="left", padx=(6, 0))
        self.status_sub = tk.Label(
            status_card, text="", font=(sans, -12), fg=C_INK_SOFT, bg=C_CARD,
            justify="left", anchor="w", wraplength=365, height=2,
        )
        self.status_sub.pack(fill="x", padx=15, pady=(0, 4))

        # 棋谱卡片
        hist_card = tk.Frame(
            self.panel, bg=C_CARD, highlightbackground=C_CARD_LINE, highlightthickness=1,
        )
        hist_card.pack(fill="both", expand=True, padx=20, pady=(0, 5))
        hist_head = tk.Frame(hist_card, bg=C_CARD)
        hist_head.pack(fill="x", padx=14, pady=(4, 2))
        tk.Label(hist_head, text="棋谱", font=(sans, -13, "bold"), fg=C_INK, bg=C_CARD).pack(side="left")
        tk.Label(hist_head, text="红方 / 黑方 · 中文记谱", font=(sans, -11), fg=C_MUTED, bg=C_CARD).pack(side="right")
        self.history_text = tk.Text(
            hist_card, height=5, bg=C_HISTORY_BG, fg=C_INK, relief="flat", bd=0,
            highlightthickness=0, font=(sans, -13), wrap="none", padx=10, pady=5,
            cursor="arrow", takefocus=0, spacing1=2, spacing3=2,
        )
        self.history_text.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.history_text.tag_configure("round", foreground=C_MUTED)
        self.history_text.tag_configure("red", foreground=C_RED, font=(sans, -13, "bold"))
        self.history_text.tag_configure("black", foreground="#26342F", font=(sans, -13, "bold"))
        self.history_text.tag_configure("dim", foreground=C_MUTED, font=(sans, -12))

        # 操作按钮
        actions = tk.Frame(self.panel, bg=C_PANEL)
        actions.pack(fill="x", padx=20, pady=(0, 3))
        self.new_btn = tk.Button(
            actions, text="重新开局", font=(sans, -15, "bold"), bg=C_GREEN, fg="#FFF9EC",
            activebackground=C_GREEN_HOVER, activeforeground="#FFF9EC", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=6, command=self.new_game,
        )
        self.new_btn.pack(side="left", expand=True, fill="x")
        self.undo_btn = tk.Button(
            actions, text="悔棋", font=(sans, -15, "bold"), bg=C_BTN_IDLE, fg="#352F26",
            activebackground=C_BTN_IDLE_HOVER, activeforeground="#352F26", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=6, command=self.undo,
        )
        self.undo_btn.pack(side="left", expand=True, fill="x", padx=(8, 0))
        self.hint_btn = tk.Button(
            actions, text="提示", font=(sans, -15, "bold"), bg=C_GOLD, fg="#FFF9EC",
            activebackground=C_GOLD_HOVER, activeforeground="#FFF9EC", disabledforeground="#9B907C",
            relief="flat", bd=0, highlightthickness=0, cursor="hand2", takefocus=0, pady=6,
            command=self.hint,
        )
        self.hint_btn.pack(side="left", expand=True, fill="x", padx=(8, 0))
        self._bind_hover(self.new_btn, C_GREEN, C_GREEN_HOVER)
        self._bind_hover(self.undo_btn, C_BTN_IDLE, C_BTN_IDLE_HOVER)
        self.hint_btn.bind("<Enter>", lambda _e: self._hint_btn_hover(True))
        self.hint_btn.bind("<Leave>", lambda _e: self._hint_btn_hover(False))
        # 局域网专用按钮（只在联机模式显示，位置与“重新开局 / 悔棋”复用同一行）
        self.lan_resign_btn = tk.Button(
            actions, text="认输", font=(sans, -15, "bold"), bg=C_RED, fg="#FFF9EC",
            activebackground=C_RED_SOFT, activeforeground="#FFF9EC", disabledforeground="#9B907C",
            relief="flat", bd=0, highlightthickness=0, cursor="hand2", takefocus=0, pady=6,
            command=self.lan_resign,
        )
        self.lan_draw_btn = tk.Button(
            actions, text="求和", font=(sans, -15, "bold"), bg=C_GREEN, fg="#FFF9EC",
            activebackground=C_GREEN_HOVER, activeforeground="#FFF9EC", disabledforeground="#9B907C",
            relief="flat", bd=0, highlightthickness=0, cursor="hand2", takefocus=0, pady=6,
            command=self.lan_offer_draw,
        )
        self._bind_hover(self.lan_resign_btn, C_RED, C_RED_SOFT)
        self._bind_hover(self.lan_draw_btn, C_GREEN, C_GREEN_HOVER)
        self.shortcut_label = tk.Label(
            self.panel, text="快捷键：Ctrl+Z 悔棋 · Ctrl+H 提示 · Ctrl+N 新局",
            font=(sans, -11), fg=C_MUTED, bg=C_PANEL,
        )
        self.shortcut_label.pack(pady=(0, 3))

    @staticmethod
    def _bind_hover(widget: tk.Button, normal: str, hover: str) -> None:
        def enter(_e):
            if str(widget.cget("state")) != "disabled":
                widget.configure(bg=hover)

        def leave(_e):
            if str(widget.cget("state")) != "disabled":
                widget.configure(bg=normal)

        widget.bind("<Enter>", enter)
        widget.bind("<Leave>", leave)

    # ------------------------------------------------------------------ 状态管理
    def _reset_state(self, increment_token: bool = True) -> None:
        self._cancel_auto_next_game()
        if increment_token:
            self.game_id += 1
        if self._ai_cancel is not None:
            self._ai_cancel.set()
            self._ai_cancel = None
        self.ai_thinking = False
        self.ai_failed = None
        self._ai_using_llm = False
        self._cancel_hint()
        self._cancel_check_alert()
        self._cancel_piece_animation()
        if self._after_jobs.get("think"):
            try:
                self.root.after_cancel(self._after_jobs["think"])
            except Exception:
                pass
            self._after_jobs["think"] = None
        if self._after_jobs.get("ai_delay"):
            try:
                self.root.after_cancel(self._after_jobs["ai_delay"])
            except Exception:
                pass
            self._after_jobs["ai_delay"] = None

        self.board = E.initial_board()
        self.side = E.RED
        self.selected: tuple[int, int] | None = None
        self.legal_targets: set[tuple[int, int]] = set()
        self.legal_moves = E.generate_legal_moves(self.board, self.side)
        self.last_move: E.Move | None = None
        self.last_ai_info: dict | None = None
        self.move_log: list[dict] = []
        self.position_counts = {E.position_key(self.board, self.side): 1}
        self.check_streaks = {E.RED: 0, E.BLACK: 0}
        self.no_capture = 0
        self.game_over = False
        self.game_result: dict | None = None
        self.lan_draw_pending = None

    def new_game(self) -> None:
        if self.mode == MODE_LAN:
            return
        token = self.game_id + 1
        self.game_id = token
        self._reset_state(increment_token=False)
        self._draw_board()
        self._update_panel()
        self._update_history()

    def _cancel_auto_next_game(self) -> None:
        job = self._after_jobs.get("auto_next")
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._after_jobs["auto_next"] = None

    def _schedule_auto_next_game(self) -> None:
        """人机模式分出胜负后等待 4 秒自动开新局；和棋与联机模式不自动开局。"""
        self._cancel_auto_next_game()
        if (self._closing or self.mode != MODE_AI or not self.game_over
                or not self.game_result or self.game_result.get("winner") == 0):
            return
        token = self.game_id
        self._after_jobs["auto_next"] = self.root.after(
            self.AUTO_NEXT_DELAY_MS,
            lambda tok=token: self._auto_next_game(tok),
        )

    def _auto_next_game(self, token: int) -> None:
        self._after_jobs["auto_next"] = None
        if (self._closing or token != self.game_id or self.mode != MODE_AI
                or not self.game_over or not self.game_result
                or self.game_result.get("winner") == 0):
            return
        self.new_game()

    def undo(self) -> None:
        if self.mode == MODE_LAN:
            return
        if not self.move_log and not self.ai_thinking:
            return
        # 若 AI 正在思考 / 等待出手，只撤销玩家刚走的一步；否则撤销一整回合（AI + 玩家）
        keep = len(self.move_log) - (1 if (self.ai_thinking or self.side == AI_SIDE) else 2)
        keep = max(0, keep)
        saved = [dict(entry) for entry in self.move_log[:keep]]
        self.game_id += 1
        self._reset_state(increment_token=False)
        for entry in saved:
            self._replay_entry(entry)
        self._evaluate_game_state()
        self.selected = None
        self.legal_targets = set()
        self._draw_board()
        self._update_panel()
        self._update_history()

    def _replay_entry(self, entry: dict) -> None:
        move = entry["move"]
        mover_side = self.side
        captured = E.make_move(self.board, move)
        self.move_log.append(dict(entry))
        self.last_move = move
        self.side = -self.side
        gives_check = E.in_check(self.board, self.side)
        if gives_check and not captured:
            self.check_streaks[mover_side] = self.check_streaks.get(mover_side, 0) + 1
        else:
            self.check_streaks[mover_side] = 0
        key = E.position_key(self.board, self.side)
        self.position_counts[key] = self.position_counts.get(key, 0) + 1
        self.no_capture = 0 if captured else self.no_capture + 1
        self.legal_moves = E.generate_legal_moves(self.board, self.side)

    # ------------------------------------------------------------------ 提示
    def _cancel_hint(self) -> None:
        """作废正在计算或已显示的提示。"""
        self.hint_id += 1
        if self._hint_cancel is not None:
            self._hint_cancel.set()
            self._hint_cancel = None
        self.hint_thinking = False
        self.hint_move = None
        self.hint_info = None
        self.hint_failed = None

    def _hint_btn_hover(self, inside: bool) -> None:
        try:
            if str(self.hint_btn.cget("state")) == "disabled":
                return
            self.hint_btn.configure(bg=C_GOLD_HOVER if inside else C_GOLD)
        except Exception:
            pass

    def _ensure_action_layout(self, lan_mode: bool) -> None:
        """人机模式显示“重新开局 / 悔棋 / 提示”，联机模式换成“认输 / 求和 / 提示”。"""
        mode_key = "lan" if lan_mode else "ai"
        if getattr(self, "_action_mode", None) == mode_key:
            return
        self._action_mode = mode_key
        for w in (self.new_btn, self.undo_btn, self.lan_resign_btn, self.lan_draw_btn):
            w.pack_forget()
        if lan_mode:
            self.lan_resign_btn.pack(side="left", expand=True, fill="x", before=self.hint_btn)
            self.lan_draw_btn.pack(side="left", expand=True, fill="x", padx=(8, 0),
                                    before=self.hint_btn)
        else:
            self.new_btn.pack(side="left", expand=True, fill="x", before=self.hint_btn)
            self.undo_btn.pack(side="left", expand=True, fill="x", padx=(8, 0),
                               before=self.hint_btn)

    def _update_action_buttons(self) -> None:
        """根据对局模式、轮到谁走与 AI 状态刷新底部三个操作按钮。"""
        lan_mode = self.mode == MODE_LAN
        self._ensure_action_layout(lan_mode)
        # 提示按钮
        btn = getattr(self, "hint_btn", None)
        if btn is not None:
            if self.hint_thinking:
                btn.configure(text="计算中…", state="disabled", bg="#DED3BF", fg="#9B907C",
                              disabledforeground="#9B907C", cursor="arrow")
            else:
                can_hint = (not self.game_over and not self.ai_thinking
                            and not self._closing and self.side == self.my_side
                            and (self.mode == MODE_AI
                                 or (self.lan_conn is not None and self.lan_error is None)))
                if can_hint:
                    btn.configure(text="提示", state="normal", bg=C_GOLD, fg="#FFF9EC",
                                  disabledforeground="#9B907C", cursor="hand2")
                else:
                    btn.configure(text="提示", state="disabled", bg="#DED3BF", fg="#9B907C",
                                  disabledforeground="#9B907C", cursor="arrow")
        # 重新开局 / 悔棋：局域网对战期间禁用，避免单方面改动棋局导致不同步
        if getattr(self, "new_btn", None) is not None:
            if lan_mode:
                self.new_btn.configure(state="disabled", bg="#DED3BF", fg="#9B907C",
                                       disabledforeground="#9B907C", cursor="arrow")
            else:
                self.new_btn.configure(state="normal", bg=C_GREEN, fg="#FFF9EC",
                                       disabledforeground="#9B907C", cursor="hand2")
        if getattr(self, "undo_btn", None) is not None:
            if lan_mode:
                self.undo_btn.configure(state="disabled", bg="#DED3BF", fg="#9B907C",
                                        disabledforeground="#9B907C", cursor="arrow")
            else:
                self.undo_btn.configure(state="normal", bg=C_BTN_IDLE, fg="#352F26",
                                        disabledforeground="#9B907C", cursor="hand2")
        # 局域网专用：认输 / 求和
        if lan_mode and getattr(self, "lan_resign_btn", None) is not None:
            conn_ok = self.lan_conn is not None and self.lan_error is None
            can_control = not self.game_over and not self._closing and conn_ok
            if can_control:
                self.lan_resign_btn.configure(
                    text="认输", state="normal", bg=C_RED, fg="#FFF9EC",
                    activebackground=C_RED_SOFT, activeforeground="#FFF9EC",
                    disabledforeground="#9B907C", cursor="hand2")
            else:
                self.lan_resign_btn.configure(
                    text="认输", state="disabled", bg="#DED3BF", fg="#9B907C",
                    activebackground="#DED3BF", activeforeground="#9B907C",
                    disabledforeground="#9B907C", cursor="arrow")
            if self.lan_draw_pending == "sent":
                self.lan_draw_btn.configure(
                    text="已求和", state="disabled", bg="#DED3BF", fg="#9B907C",
                    activebackground="#DED3BF", activeforeground="#9B907C",
                    disabledforeground="#9B907C", cursor="arrow")
            elif can_control and self.lan_draw_pending is None:
                self.lan_draw_btn.configure(
                    text="求和", state="normal", bg=C_GREEN, fg="#FFF9EC",
                    activebackground=C_GREEN_HOVER, activeforeground="#FFF9EC",
                    disabledforeground="#9B907C", cursor="hand2")
            else:
                self.lan_draw_btn.configure(
                    text="求和", state="disabled", bg="#DED3BF", fg="#9B907C",
                    activebackground="#DED3BF", activeforeground="#9B907C",
                    disabledforeground="#9B907C", cursor="arrow")

    def hint(self) -> None:
        """请进阶引擎为玩家计算一步推荐着法，在棋盘上以青色箭头标出。"""
        if self._closing or self.game_over or self.ai_thinking or self.hint_thinking:
            return
        if self.mode == MODE_LAN and (self.lan_conn is None or self.lan_error):
            return
        if self.side != self.my_side:
            return
        self._cancel_hint()
        token = self.hint_id
        self.hint_thinking = True
        self.selected = None
        self.legal_targets = set()
        self._draw_board()
        self._update_panel()

        board_copy = E.clone_board(self.board)
        side = self.side
        history_counts = dict(self.position_counts)
        check_streak = self.check_streaks.get(side, 0)
        cancel = threading.Event()
        self._hint_cancel = cancel
        cfg = LLM.load_config()
        # 顶级严格只走 Bing国内版 / 百度 搜索，不主动调用外部大模型
        use_llm = bool(self.llm_play and self.difficulty != "top"
                       and cfg["api_key"].strip() and cfg["model"].strip())
        hint_diff = "top" if self.difficulty == "top" else "hard"
        hint_adv_time = 2.8 if hint_diff == "top" else 1.3

        def run() -> None:
            started = time.perf_counter()
            if use_llm:
                fallback_reason = ""
                advisor = self._llm_candidates(board_copy, side, history_counts, check_streak, cancel,
                                               difficulty=hint_diff, time_limit=hint_adv_time)
                if advisor is not None:
                    cand_moves, cand_notes, deltas, best_move = advisor
                    prompt = self._llm_move_prompt(board_copy, side, cand_moves, cand_notes,
                                                   hint=True, deltas=deltas)
                    try:
                        sys_prompt = "你是中国象棋大师，只从候选着法中选择，严格按要求只输出一行 MOVE 坐标。"
                        reply = LLM.chat(cfg, prompt, timeout=35.0, system=sys_prompt, cancel_event=cancel)
                        move = LLM.parse_move_reply(reply, cand_moves, cand_notes)
                        if move is None:
                            retry = (prompt + "\n\n注意：你上一条回复是：\n" + reply[:240] +
                                     "\n无法解析。请只从上面的候选着法中选一步，严格只输出一行："
                                     "MOVE fr fc tr tc（四个数字必须来自候选列表）。")
                            reply2 = LLM.chat(cfg, retry, timeout=35.0, system=sys_prompt, cancel_event=cancel)
                            move = LLM.parse_move_reply(reply2, cand_moves, cand_notes)
                        if move is not None:
                            self.ai_queue.put(("hint_done", token, move, {
                                "llm": True, "model": cfg["model"],
                                "time": time.perf_counter() - started,
                            }))
                            return
                        fallback_reason = "大模型回复偏离候选"
                    except Exception as exc:
                        if cancel.is_set():
                            return
                        fallback_reason = f"大模型提示失败：{exc}"
                    # 大模型失败/乱答：直接采用本地大师引擎候选首选，绝不瞎提示
                    self.ai_queue.put(("hint_done", token, best_move, {
                        "llm_fallback": fallback_reason or "大模型不可用",
                        "llm_fallback_move": True,
                        "time": time.perf_counter() - started,
                    }))
                    return
            legal = list(self.legal_moves)
            notes = [E.move_to_chinese(board_copy, m, side) for m in legal]
            web_thread = None
            web_box: dict = {}
            if hint_diff == "top":
                q = self._top_web_query()
                def _web_job():
                    try:
                        web_box["text"] = WS.search_both(q, timeout=4.0)[0]
                    except Exception:
                        web_box["text"] = ""
                web_thread = threading.Thread(target=_web_job, daemon=True, name="xiangqi-web-hint")
                web_thread.start()
            try:
                with self._ai_lock:
                    move, info = self.ai.choose_move(
                        board_copy, side, difficulty=hint_diff,
                        time_limit=(3.2 if hint_diff == "top" else 1.2),
                        cancel_event=cancel, position_counts=history_counts,
                        check_streak=check_streak, hint_random=True)
                if hint_diff == "top":
                    if web_thread is not None:
                        web_thread.join(timeout=2.5)
                    move, info = self._apply_web_search_pick(
                        board_copy, side, move, info, web_box.get("text", ""))
                if use_llm:
                    info = dict(info or {})
                    info["llm_fallback"] = fallback_reason or "大模型不可用"
                self.ai_queue.put(("hint_done", token, move, info))
            except Exception as exc:
                self.ai_queue.put(("hint_error", token, f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=run, daemon=True, name="xiangqi-hint").start()

    def _on_hint_done(self, token: int, move: E.Move | None, info: dict) -> None:
        if token != self.hint_id or not self.hint_thinking:
            return
        self.hint_thinking = False
        self._hint_cancel = None
        if move is None:
            if info.get("cancelled"):
                self._update_panel()
                return
            self.hint_failed = "没有找到可用的着法"
            self._update_panel()
            return
        if (self.game_over or self.ai_thinking or self.side != self.my_side
                or move not in self.legal_moves):
            self.hint_failed = "提示已失效，请再点一次「提示」"
            self._update_panel()
            return
        self.hint_move = move
        self.hint_info = info
        self.hint_failed = None
        fr, fc, _, _ = move
        self.selected = (fr, fc)
        self.legal_targets = {(m[2], m[3]) for m in self.legal_moves
                              if (m[0], m[1]) == self.selected}
        self._draw_board()
        self._update_panel()

    # ------------------------------------------------------------------ 难度
    def _style_diff_buttons(self) -> None:
        for k, btn in self.diff_buttons.items():
            if self.mode == MODE_LAN:
                btn.configure(state="disabled", cursor="arrow", bg="#E7DECD", fg="#948A78",
                              disabledforeground="#948A78", activebackground="#E7DECD",
                              activeforeground="#948A78")
            elif k == self.difficulty:
                btn.configure(state="normal", cursor="hand2", bg=C_RED, fg="#FFF9EC",
                              activebackground=C_RED_SOFT, activeforeground="#FFF9EC")
            else:
                btn.configure(state="normal", cursor="hand2", bg=C_BTN_IDLE, fg="#4B4237",
                              activebackground=C_BTN_IDLE_HOVER, activeforeground="#4B4237")

    def _select_difficulty(self, key: str, initial: bool = False) -> None:
        if key not in DIFFICULTIES:
            return
        if not initial and self.mode == MODE_LAN:
            return
        self.difficulty = key
        self._style_diff_buttons()
        cfg = DIFFICULTIES[key]
        self.diff_desc.configure(text=cfg["description"])
        if not initial:
            self._update_panel()

    # ------------------------------------------------------------------ 模型加载 / 后台线程
    def _preload_model(self) -> None:
        def run() -> None:
            try:
                with self._ai_lock:
                    self.ai.load()
                self.ai_queue.put(("model", True, None))
            except Exception as exc:
                self.ai_queue.put(("model", False, self.ai.load_error or str(exc)))
        threading.Thread(target=run, daemon=True, name="xiangqi-model-preload").start()

    def _poll_queue(self) -> None:
        if self._closing or self._poll_busy:
            return
        self._poll_busy = True
        try:
            while True:
                kind, *payload = self.ai_queue.get_nowait()
                if kind == "model":
                    ok, msg = payload
                    self.model_ready = bool(ok)
                    self.model_error = None if ok else msg
                    self._update_panel()
                elif kind == "ai_done":
                    token, move, info = payload
                    self._on_ai_done(token, move, info)
                elif kind == "ai_error":
                    token, msg = payload
                    if token == self.game_id and self.ai_thinking:
                        self.ai_thinking = False
                        self._ai_cancel = None
                        self.ai_failed = msg
                        self.model_error = msg
                        self._stop_thinking_anim()
                        self._update_panel()
                elif kind == "hint_done":
                    token, move, info = payload
                    self._on_hint_done(token, move, info)
                elif kind == "hint_error":
                    token, msg = payload
                    if token == self.hint_id and self.hint_thinking:
                        self.hint_thinking = False
                        self._hint_cancel = None
                        self.hint_failed = msg
                        self._update_panel()
                elif kind == "lan_challenge":
                    self._on_lan_challenge_event(payload[0])
                elif kind == "lan_matched":
                    self._on_lan_matched(payload[0])
                elif kind == "lan_challenge_failed":
                    self._on_lan_challenge_failed(payload[0])
                elif kind == "lan_move":
                    conn, move = payload
                    self._on_lan_move(conn, move)
                elif kind == "lan_resign":
                    self._on_lan_resign(payload[0])
                elif kind == "lan_draw_offer":
                    self._on_lan_draw_offer(payload[0])
                elif kind == "lan_draw_accept":
                    self._on_lan_draw_accept(payload[0])
                elif kind == "lan_draw_decline":
                    self._on_lan_draw_decline(payload[0])
                elif kind == "lan_disconnected":
                    conn, reason = payload
                    self._on_lan_disconnected(conn, reason)
        except queue.Empty:
            pass
        finally:
            self._poll_busy = False
        if not self._closing:
            self._after_jobs["poll"] = self.root.after(50, self._poll_queue)

    # ------------------------------------------------------------------ 人类走棋
    def _px(self, c: int) -> float:
        # 执黑时棋盘旋转 180°，让己方棋子位于下方
        dc = 8 - c if self.flip_view else c
        return self._board_x + self._off_x + dc * self.CELL

    def _py(self, r: int) -> float:
        dr = 9 - r if self.flip_view else r
        return self._board_y + self._off_y + dr * self.CELL

    def _hit(self, x: float, y: float) -> tuple[int, int] | None:
        dc = round((x - self._board_x - self._off_x) / self.CELL)
        dr = round((y - self._board_y - self._off_y) / self.CELL)
        if not (0 <= dr <= 9 and 0 <= dc <= 8):
            return None
        dx = x - (self._board_x + self._off_x + dc * self.CELL)
        dy = y - (self._board_y + self._off_y + dr * self.CELL)
        if dx * dx + dy * dy <= (self.CELL * 0.55) ** 2:
            r = 9 - dr if self.flip_view else dr
            c = 8 - dc if self.flip_view else dc
            return r, c
        return None

    def _is_local_turn(self) -> bool:
        """现在是本机玩家可以走棋/请求提示的状态。"""
        if self.game_over or self.ai_thinking or self.side != self.my_side or self._closing:
            return False
        if self.mode == MODE_LAN:
            return self.lan_conn is not None and self.lan_error is None
        return True

    def _on_board_motion(self, event: tk.Event) -> None:
        hit = self._hit(event.x, event.y)
        cursor = "arrow"
        if self._is_local_turn() and hit is not None:
            r, c = hit
            p = self.board[r][c]
            if (p != 0 and E.side_of(p) == self.my_side) or (r, c) in self.legal_targets:
                cursor = "hand2"
        try:
            self.canvas.configure(cursor=cursor)
        except Exception:
            pass

    def _on_board_click(self, event: tk.Event) -> None:
        if not self._is_local_turn():
            return
        hit = self._hit(event.x, event.y)
        if hit is None:
            # 点击空白处：取消选中
            if self.selected is not None:
                self.selected = None
                self.legal_targets = set()
                self._draw_board()
            return
        r, c = hit
        if self.selected is not None and (r, c) in self.legal_targets:
            move = (self.selected[0], self.selected[1], r, c)
            self._commit_move(move)
            return
        p = self.board[r][c]
        if p != 0 and E.side_of(p) == self.my_side:
            if self.selected == (r, c):
                self.selected = None
                self.legal_targets = set()
            else:
                self.selected = (r, c)
                self.legal_targets = {(m[2], m[3]) for m in self.legal_moves
                                      if (m[0], m[1]) == self.selected}
            self._draw_board()
        else:
            if self.selected is not None:
                self.selected = None
                self.legal_targets = set()
                self._draw_board()

    def _commit_move(self, move: E.Move, ai_info: dict | None = None, from_remote: bool = False) -> None:
        self._cancel_hint()
        self._cancel_check_alert()
        mover_side = self.side
        moving_piece = self.board[move[0]][move[1]]
        captured_piece = self.board[move[2]][move[3]]
        notation = E.move_to_chinese(self.board, move, mover_side)
        captured = E.make_move(self.board, move)
        self.last_move = move
        self.selected = None
        self.legal_targets = set()
        self.side = -self.side
        gives_check = E.in_check(self.board, self.side)
        # 记录同一方连续“无吃子将军”的次数，用于长将判和与 AI 防死循环
        if gives_check and not captured:
            self.check_streaks[mover_side] = self.check_streaks.get(mover_side, 0) + 1
        else:
            self.check_streaks[mover_side] = 0
        self.move_log.append({
            "move": move, "side": mover_side, "notation": notation,
            "captured": captured, "gave_check": gives_check,
        })
        key = E.position_key(self.board, self.side)
        self.position_counts[key] = self.position_counts.get(key, 0) + 1
        self.no_capture = 0 if captured else self.no_capture + 1
        if ai_info is not None:
            self.last_ai_info = ai_info
        self.legal_moves = E.generate_legal_moves(self.board, self.side)
        self._evaluate_game_state()
        if not self.game_over and moving_piece:
            self._start_piece_animation(move, moving_piece, captured_piece)
        else:
            self._cancel_piece_animation()
        if self.game_over:
            if self.game_result and self.game_result.get("reason") == "checkmate":
                self.audio.play_sfx("checkmate")
        else:
            gives_check = E.in_check(self.board, self.side)
            if captured_piece:
                self._start_capture_alert(captured_piece)
                if gives_check:
                    self._schedule_check_alert(self.CAPTURE_ALERT_MS + 40)
            elif gives_check:
                self._start_check_alert()
        self._draw_board()
        self._update_panel()
        self._update_history()
        if self.mode == MODE_LAN and not from_remote:
            # 把着法发给对手（包括将死对方的最后一步）
            conn = self.lan_conn
            if conn is None or not conn.send_move(move):
                if conn is not None:
                    self._on_lan_disconnected(conn, "无法发送着法，连接已断开")
                else:
                    self.lan_error = "与对手的连接已断开，请退出联机"
                    self._update_panel()
        elif not self.game_over and self.mode == MODE_AI and self.side == AI_SIDE:
            expected = self.game_id
            # 等棋子平移落定后再让 AI 开始思考，避免动画被下一步打断
            delay = max(170, self._piece_animation_remaining_ms() + 60)
            self._after_jobs["ai_delay"] = self.root.after(
                delay, lambda tok=expected: self._begin_ai_turn_if_needed(tok))
        if self.game_over:
            self._schedule_auto_next_game()

    def _evaluate_game_state(self) -> None:
        self.game_over = False
        self.game_result = None
        if not self.legal_moves:
            winner = -self.side
            checked = E.in_check(self.board, self.side)
            reason = "checkmate" if checked else "stalemate"
            title = "红方胜" if winner == E.RED else "黑方胜"
            human_won = winner == self.my_side
            reason_cn = "将死" if reason == "checkmate" else "困毙"
            pattern = E.classify_checkmate(self.board, self.side) if reason == "checkmate" else None
            reason_label = f"{reason_cn}（{pattern}）" if pattern else reason_cn
            if self.mode == MODE_LAN:
                tail = "你赢了！" if human_won else f"对手 {self.opponent_name} 获胜，再接再厉"
                subtitle = f"{reason_label} · {tail}"
            elif reason == "checkmate":
                subtitle = f"{reason_label} · 你赢了！" if human_won else f"{reason_label} · AI 获胜，再接再厉"
            else:
                subtitle = f"{reason_label} · 你赢了！" if human_won else f"{reason_label} · AI 获胜，再接再厉"
            self.game_result = {
                "winner": winner, "reason": reason, "title": title, "subtitle": subtitle,
                "pattern": pattern,
            }
            self.game_over = True
            return
        key = E.position_key(self.board, self.side)
        if self.position_counts.get(key, 0) >= 3:
            self.game_result = {
                "winner": 0, "reason": "repetition", "title": "和棋", "subtitle": "三次重复局面",
            }
            self.game_over = True
        elif self.no_capture >= 120:
            self.game_result = {
                "winner": 0, "reason": "no_capture", "title": "和棋", "subtitle": "60 回合无吃子",
            }
            self.game_over = True
        else:
            # 防止“玩家一直跑、AI 一直杀”的长将死循环：同一方连续无吃子将军达到上限判和
            for s in (E.RED, E.BLACK):
                n = self.check_streaks.get(s, 0)
                if n >= self.PERPETUAL_CHECK_LIMIT:
                    side_cn = "红方" if s == E.RED else "黑方"
                    self.game_result = {
                        "winner": 0, "reason": "perpetual_check", "title": "和棋",
                        "subtitle": f"长将循环 · {side_cn}连续将军 {n} 次，判和",
                    }
                    self.game_over = True
                    break

    # ------------------------------------------------------------------ AI 回合
    def _begin_ai_turn_if_needed(self, token: int) -> None:
        self._after_jobs["ai_delay"] = None
        if (self._closing or token != self.game_id or self.game_over
                or self.mode != MODE_AI or self.side != AI_SIDE or self.ai_thinking):
            return
        self._start_ai_turn()

    def _start_ai_turn(self) -> None:
        self.ai_thinking = True
        self.ai_failed = None
        self._ai_using_llm = bool(self.llm_play and self.difficulty != "top")
        self._thinking_started = time.perf_counter()
        self._think_dots = 1
        self.selected = None
        self.legal_targets = set()
        self._draw_board()
        self._update_panel()
        self._schedule_thinking_tick()

        token = self.game_id
        diff = self.difficulty
        board_copy = E.clone_board(self.board)
        side = self.side
        history_counts = dict(self.position_counts)
        check_streak = self.check_streaks.get(side, 0)
        cancel = threading.Event()
        self._ai_cancel = cancel
        use_llm = self._ai_using_llm

        def run() -> None:
            started = time.perf_counter()
            if use_llm:
                fallback_reason = ""
                adv_diff = "top" if diff == "top" else "hard"
                adv_time = 2.8 if adv_diff == "top" else 1.3
                advisor = self._llm_candidates(board_copy, side, history_counts, check_streak, cancel,
                                               difficulty=adv_diff, time_limit=adv_time)
                if advisor is not None:
                    cand_moves, cand_notes, deltas, best_move = advisor
                    prompt = self._llm_move_prompt(board_copy, side, cand_moves, cand_notes,
                                                   hint=False, deltas=deltas)
                    try:
                        cfg = LLM.load_config()
                        if not cfg["api_key"].strip() or not cfg["model"].strip():
                            fallback_reason = "大模型未配置"
                        else:
                            sys_prompt = "你是中国象棋棋手，只从候选着法中选择，严格按要求只输出一行 MOVE 坐标。"
                            reply = LLM.chat(cfg, prompt, timeout=35.0, system=sys_prompt, cancel_event=cancel)
                            move = LLM.parse_move_reply(reply, cand_moves, cand_notes)
                            if move is None:
                                retry = (prompt + "\n\n注意：你上一条回复是：\n" + reply[:240] +
                                         "\n无法解析。请只从上面的候选着法中选一步，严格只输出一行："
                                         "MOVE fr fc tr tc（四个数字必须来自候选列表）。")
                                reply2 = LLM.chat(cfg, retry, timeout=35.0, system=sys_prompt, cancel_event=cancel)
                                move = LLM.parse_move_reply(reply2, cand_moves, cand_notes)
                            if move is not None:
                                self.ai_queue.put(("ai_done", token, move, {
                                    "difficulty": "llm", "llm": True, "model": cfg["model"],
                                    "time": time.perf_counter() - started,
                                }))
                                return
                            fallback_reason = "大模型回复偏离候选"
                    except Exception as exc:
                        if cancel.is_set():
                            return
                        fallback_reason = f"大模型请求失败：{exc}"
                    # 大模型失败/乱答：直接采用本地大师引擎候选首选，绝不瞎走
                    self.ai_queue.put(("ai_done", token, best_move, {
                        "difficulty": "llm", "llm_fallback": fallback_reason or "大模型不可用",
                        "llm_fallback_move": True,
                        "time": time.perf_counter() - self._thinking_started,
                    }))
                    return
                fallback_reason = "候选计算失败"
            try:
                web_thread = None
                web_box: dict = {}
                if diff == "top":
                    q = self._top_web_query()
                    def _web_job():
                        try:
                            web_box["text"] = WS.search_both(q, timeout=4.0)[0]
                        except Exception:
                            web_box["text"] = ""
                    web_thread = threading.Thread(target=_web_job, daemon=True, name="xiangqi-web-ai")
                    web_thread.start()
                with self._ai_lock:
                    move, info = self.ai.choose_move(
                        board_copy, side, difficulty=diff, cancel_event=cancel,
                        position_counts=history_counts, check_streak=check_streak)
                if diff == "top":
                    if web_thread is not None:
                        web_thread.join(timeout=2.5)
                    move, info = self._apply_web_search_pick(
                        board_copy, side, move, info, web_box.get("text", ""))
                if use_llm:
                    info = dict(info or {})
                    info["llm_fallback"] = fallback_reason or "大模型不可用"
                    info["time"] = time.perf_counter() - self._thinking_started
                self.ai_queue.put(("ai_done", token, move, info))
            except Exception as exc:  # 线程内兜底，交给主线程展示
                self.ai_queue.put(("ai_error", token, f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=run, daemon=True, name="xiangqi-ai-search").start()

    def _schedule_thinking_tick(self) -> None:
        if self._after_jobs.get("think"):
            try:
                self.root.after_cancel(self._after_jobs["think"])
            except Exception:
                pass
        self._after_jobs["think"] = self.root.after(280, self._thinking_tick)

    def _thinking_tick(self) -> None:
        self._after_jobs["think"] = None
        if not self.ai_thinking or self._closing:
            return
        self._think_dots = self._think_dots % 3 + 1
        self._update_panel()
        self._schedule_thinking_tick()

    def _stop_thinking_anim(self) -> None:
        if self._after_jobs.get("think"):
            try:
                self.root.after_cancel(self._after_jobs["think"])
            except Exception:
                pass
            self._after_jobs["think"] = None

    def _on_ai_done(self, token: int, move: E.Move | None, info: dict) -> None:
        if token != self.game_id or not self.ai_thinking:
            return
        self.ai_thinking = False
        self._ai_using_llm = False
        self._ai_cancel = None
        self._stop_thinking_anim()
        if move is None:
            if info.get("cancelled"):
                return
            self.ai_failed = "没有返回合法着法"
            self._update_panel()
            return
        if info.get("error"):
            self.model_error = str(info["error"])
        self._commit_move(move, ai_info=info)

    # ------------------------------------------------------------------ 面板刷新
    def _format_ai_stats(self, info: dict | None) -> str:
        if not info:
            return ""
        if info.get("llm"):
            model = str(info.get("model", "") or "外部大模型")
            ms = info.get("time", 0.0)
            return f"大模型 · {model} · {ms:.2f}s"
        if info.get("llm_fallback"):
            ms = info.get("time", 0.0)
            return f"{info['llm_fallback']} · 内置 AI 代走 · {ms:.2f}s"
        diff = info.get("difficulty", self.difficulty)
        name = DIFFICULTIES.get(diff, {}).get("name", diff)
        ms = info.get("time", 0.0)
        if diff == "easy":
            if info.get("used_net", False):
                return f"{name} · 策略采样 · {ms:.2f}s"
            return f"{name} · 随机落子 · {ms:.2f}s（兜底）"
        stats = f"{name} · 深度 {info.get('depth', 0)} · {ms:.2f}s · {_fmt_int(info.get('nodes', 0))} 节点"
        if not info.get("used_net", False):
            stats += "（兜底）"
        elif info.get("net_evals"):
            stats += f" · 估值 {_fmt_int(info['net_evals'])} 次"
        return stats

    def _set_turn_dot(self, color: str, ring: str | None = None) -> None:
        c = self.turn_dot
        c.delete("all")
        if ring:
            c.create_oval(1, 1, 14, 14, outline=ring, width=1)
        c.create_oval(3, 3, 12, 12, fill=color, outline="")

    def _update_panel(self) -> None:
        self._update_status_panel()
        self._update_action_buttons()

    def toggle_audio(self) -> None:
        """开关配乐与音效。"""
        on = self.audio.toggle()
        try:
            self.music_btn.configure(text="声音：开" if on else "声音：关")
        except Exception:
            pass

    # ------------------------------------------------------------------ 外部大模型
    def _update_llm_play_btn(self) -> None:
        btn = getattr(self, "llm_play_btn", None)
        if btn is None:
            return
        try:
            if self.llm_play:
                btn.configure(text="大模型：开", fg="#1E4D45", bg="#E2F0EC")
            else:
                btn.configure(text="大模型对弈", fg=C_INK_SOFT, bg=C_CARD)
        except Exception:
            pass

    def _toggle_llm_play(self) -> None:
        if self._closing or self.mode == MODE_LAN:
            return
        if not self.llm_play:
            cfg = LLM.load_config()
            if not cfg["api_key"].strip() or not cfg["model"].strip():
                self._llm_play_requested = True
                self._open_llm_settings()
                return
            self.llm_play = True
            self._update_llm_play_btn()
            if (not self.game_over and self.mode == MODE_AI
                    and self.side == AI_SIDE and not self.ai_thinking):
                job = self._after_jobs.get("ai_delay")
                if job:
                    try:
                        self.root.after_cancel(job)
                    except Exception:
                        pass
                    self._after_jobs["ai_delay"] = None
                self._begin_ai_turn_if_needed(self.game_id)
            self._update_panel()
        else:
            self.llm_play = False
            self._update_llm_play_btn()
            self._update_panel()

    def _top_web_query(self) -> str:
        try:
            notes = [str(e.get("notation", "")) for e in self.move_log[-12:]
                     if e.get("notation")]
        except Exception:
            notes = []
        return ("中国象棋 " + " ".join(notes) + " 最佳着法").strip()

    def _apply_web_search_pick(self, board, side: int, move, info, web_text: str):
        """顶级：联网搜索只作为参考，不覆盖本地顶级引擎的战术首选。"""
        info = dict(info or {})
        info["web_search"] = "Bing国内版+百度" if web_text else "Bing国内版/百度无结果"
        return move, info

    def _llm_candidates(self, board, side: int, history_counts, check_streak, cancel,
                        difficulty: str = "hard", time_limit: float = 1.3):
        """本地强引擎短搜索，产出少量强候选给外部大模型选择，防止弱模型瞎走。"""
        try:
            with self._ai_lock:
                adv_move, adv_info = self.ai.choose_move(
                    board, side, difficulty=difficulty, time_limit=time_limit,
                    cancel_event=cancel, position_counts=history_counts,
                    check_streak=check_streak)
        except Exception:
            return None
        if adv_move is None:
            return None
        top = list((adv_info or {}).get("top_moves") or [])
        if not top:
            top = [(tuple(adv_move), int((adv_info or {}).get("score", 0) or 0))]
        raw_map = {}
        for tm, ts in top:
            raw_map[tuple(int(x) for x in tm)] = float(ts)
        # 尽量拿完整的根节点评分表，避免只取前 8 个时漏掉“当头炮”等开局好棋
        try:
            for rm, rs in (getattr(self.ai, "_last_root_scores", {}) or {}).items():
                raw_map[tuple(int(x) for x in rm)] = float(rs)
        except Exception:
            pass
        adv_t = tuple(adv_move)
        if adv_t not in raw_map:
            raw_map[adv_t] = float((adv_info or {}).get("score", 0) or 0)
        # 用与提示相同的位置偏置排序并收紧分差，避免把“炮二退一”这类着法放进候选
        items = []
        for tm, raw in raw_map.items():
            bias = int(hint_position_bias(board, side, tm))
            items.append((tm, raw, raw + bias))
        items.sort(key=lambda x: -x[2])
        best_eff = max(x[2] for x in items)
        cand_moves: list[E.Move] = []
        deltas: list[int] = []
        ordered = [x[0] for x in items]
        for item in ordered:
            if item in cand_moves:
                continue
            raw = raw_map.get(item, raw_map[adv_t])
            eff = raw + int(hint_position_bias(board, side, item))
            d = int(round(eff - best_eff))
            if d > 0:
                d = 0
            if d < -5:
                continue
            cand_moves.append(item)
            deltas.append(d)
            if len(cand_moves) >= 3:
                break
        if not cand_moves:
            cand_moves = [adv_t]
            deltas = [0]
        notes = [E.move_to_chinese(board, m, side) for m in cand_moves]
        return cand_moves, notes, deltas, tuple(cand_moves[0])

    def _llm_move_prompt(self, board, side: int, legal, notes, hint: bool = False,
                         deltas=None) -> str:
        side_cn = "红方" if side == E.RED else "黑方"
        if hint:
            intro = f"你是中国象棋大师，正在为{side_cn}玩家提供最佳着法提示。"
        else:
            intro = f"你是中国象棋棋手，执{side_cn}与玩家对弈。"
        rows = []
        for r in range(10):
            cells = []
            for c in range(9):
                p = board[r][c]
                if p == 0:
                    cells.append("·")
                else:
                    names = E.RED_NAMES if p > 0 else E.BLACK_NAMES
                    cells.append(names.get(abs(p), "?"))
            rows.append(f"{r + 1:>2}: " + " ".join(cells))
        lines = []
        for i, (move, note) in enumerate(zip(legal, notes)):
            extra = ""
            if deltas is not None and i < len(deltas):
                d = int(deltas[i])
                extra = f" ｜ {'0（最佳）' if d == 0 else d}"
            lines.append(f"MOVE {move[0]} {move[1]} {move[2]} {move[3]} ｜ {note}{extra}")
        return (
            intro + "\n下面给出的候选着法已由本地大师引擎验证，全部合法且按评分从高到低排列；"
            "评分差 0 是最佳，负数绝对值越小越好。\n"
            "坐标规则：行号 0 是黑方底线（屏幕最上方），行号 9 是红方底线（屏幕最下方）；列号 0 在最左边，列号 8 在最右边。\n"
            "当前棋盘（第 1 行对应 r=0，第 10 行对应 r=9，· 表示空位）：\n"
            + "\n".join(rows)
            + "\n\n大师引擎候选着法（只能从以下候选中选，每行格式：MOVE 起点行 起点列 终点行 终点列 ｜ 中文记谱 ｜ 评分差）：\n"
            + "\n".join(lines)
            + "\n\n请只从上面的候选着法中选一步。优先选择评分差为 0 或最接近 0 的着法。\n"
              "只允许输出一行，格式严格为：MOVE fr fc tr tc（四个数字必须原样复制自上面的某一行候选）。\n"
              "例如：MOVE 6 4 4 4\n不要解释，不要输出其他内容。"
        )

    def _llm_position_prompt(self) -> str:
        rows = []
        for r in range(10):
            cells = []
            for c in range(9):
                p = self.board[r][c]
                if p == 0:
                    cells.append("·")
                else:
                    names = E.RED_NAMES if p > 0 else E.BLACK_NAMES
                    cells.append(names.get(abs(p), "?"))
            rows.append(f"{r + 1:>2}: " + " ".join(cells))
        side_cn = "红方" if self.side == E.RED else "黑方"
        moves = " ".join(str(e.get("notation", "")) for e in self.move_log[-36:]) or "（尚无走子）"
        return (
            "你是中国象棋教练。请用简洁中文点评当前局面，并给当前走子方 1 个最佳着法。\n"
            "棋盘坐标：第 1 行是黑方底线，第 10 行是红方底线，· 表示空位。\n"
            + "\n".join(rows)
            + f"\n\n当前轮到：{side_cn}\n最近棋谱：{moves}\n\n"
            "请按以下格式回答：\n1. 局面点评（2~3 句）\n2. 推荐着法（尽量用中文记谱，如“炮二平五”，也可附坐标）\n3. 理由（1~2 句）"
        )

    def _close_llm_settings(self) -> None:
        self._llm_req_id += 1
        if self._llm_cancel_event is not None:
            try:
                self._llm_cancel_event.set()
            except Exception:
                pass
            self._llm_cancel_event = None
        if self._llm_autosave_job is not None:
            try:
                self.root.after_cancel(self._llm_autosave_job)
            except Exception:
                pass
            self._llm_autosave_job = None
        if self._llm_save_callback is not None:
            try:
                self._llm_save_callback()
            except Exception:
                pass
        self._llm_save_callback = None
        self._llm_set_busy = None
        dlg = self.llm_dialog
        self.llm_dialog = None
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.destroy()
            except Exception:
                pass
        if self._llm_play_requested:
            self._llm_play_requested = False
            cfg = LLM.load_config()
            if cfg["api_key"].strip() and cfg["model"].strip():
                self.llm_play = True
                self._update_llm_play_btn()
                if (not self.game_over and self.mode == MODE_AI
                        and self.side == AI_SIDE and not self.ai_thinking):
                    job = self._after_jobs.get("ai_delay")
                    if job:
                        try:
                            self.root.after_cancel(job)
                        except Exception:
                            pass
                        self._after_jobs["ai_delay"] = None
                    self._begin_ai_turn_if_needed(self.game_id)
            else:
                self.llm_play = False
                self._update_llm_play_btn()
            self._update_panel()

    def _open_llm_settings(self) -> None:
        if self.llm_dialog is not None:
            try:
                if self.llm_dialog.winfo_exists():
                    self.llm_dialog.lift()
                    self.llm_dialog.focus_force()
                    return
            except Exception:
                pass
            self.llm_dialog = None

        cfg = LLM.load_config()
        sans, kai = self.sans, self.kai
        dlg = tk.Toplevel(self.root)
        self.llm_dialog = dlg
        self._llm_req_id += 1
        self._llm_busy = False
        dlg.title("外部大模型设置")
        dlg.configure(bg=C_PANEL)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.geometry(f"620x590+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 45}")
        dlg.protocol("WM_DELETE_WINDOW", self._close_llm_settings)

        body = tk.Frame(dlg, bg=C_PANEL)
        body.pack(fill="both", expand=True, padx=26, pady=18)
        tk.Label(body, text="外部大模型", font=(kai, -26, "bold"), fg=C_INK, bg=C_PANEL).pack(anchor="w")
        tk.Label(
            body, text="OpenAI 兼容接口 · 修改后自动保存为 JSON 配置",
            font=(sans, -11), fg=C_INK_SOFT, bg=C_PANEL,
        ).pack(anchor="w", pady=(0, 10))

        key_var = tk.StringVar(value=cfg["api_key"])
        url_var = tk.StringVar(value=cfg["url"])
        model_var = tk.StringVar(value=cfg["model"])
        for title, var in (("API Key", key_var), ("URL", url_var), ("大模型 ID", model_var)):
            tk.Label(body, text=title, font=(sans, -12, "bold"), fg=C_INK, bg=C_PANEL).pack(anchor="w", pady=(6, 2))
            ent = tk.Entry(
                body, textvariable=var, font=(sans, -12), bg=C_CARD, fg=C_INK,
                relief="flat", highlightthickness=1, highlightbackground=C_CARD_LINE,
                highlightcolor=C_GREEN, insertbackground=C_INK,
            )
            ent.pack(fill="x", ipady=5)
            if title == "API Key":
                ent.configure(show="•")
        tk.Label(
            body, text="URL 可填完整 .../chat/completions，也可只填 https://.../v1",
            font=(sans, -10), fg=C_MUTED, bg=C_PANEL,
        ).pack(anchor="w", pady=(4, 0))

        status_var = tk.StringVar(value=f"配置文件：{LLM.config_path()}")
        status_lbl = tk.Label(
            body, textvariable=status_var, font=(sans, -10), fg=C_GREEN, bg=C_PANEL,
            justify="left", anchor="w", wraplength=550,
        )
        status_lbl.pack(fill="x", pady=(6, 8))

        def current_cfg() -> dict[str, str]:
            return {
                "api_key": key_var.get().strip(),
                "url": url_var.get().strip(),
                "model": model_var.get().strip(),
            }

        def save_now() -> bool:
            try:
                path = LLM.save_config(current_cfg())
                status_var.set(f"已自动保存：{path}")
                return True
            except Exception as exc:
                status_var.set(f"自动保存失败：{exc}")
                return False

        self._llm_save_callback = save_now

        def schedule_save(*_args) -> None:
            if self._llm_autosave_job is not None:
                try:
                    self.root.after_cancel(self._llm_autosave_job)
                except Exception:
                    pass
            self._llm_autosave_job = self.root.after(180, _autosave_fire)

        def _autosave_fire() -> None:
            self._llm_autosave_job = None
            if self.llm_dialog is not None:
                save_now()

        for var in (key_var, url_var, model_var):
            var.trace_add("write", schedule_save)

        btn_row = tk.Frame(body, bg=C_PANEL)
        btn_row.pack(fill="x", pady=(2, 8))
        result_text = tk.Text(
            body, height=11, bg=C_HISTORY_BG, fg=C_INK, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=C_CARD_LINE, font=(sans, -12),
            wrap="word", padx=10, pady=8,
        )

        def set_result(text: str) -> None:
            try:
                result_text.configure(state="normal")
                result_text.delete("1.0", "end")
                result_text.insert("1.0", text)
                result_text.configure(state="disabled")
            except Exception:
                pass

        def set_busy(busy: bool) -> None:
            self._llm_busy = busy
            state = "disabled" if busy else "normal"
            test_btn.configure(state=state)
            analyze_btn.configure(state=state)

        self._llm_set_busy = set_busy

        def start_request(kind: str) -> None:
            if self._llm_busy:
                return
            if not save_now():
                return
            loc_cfg = current_cfg()
            if not loc_cfg["api_key"] or not loc_cfg["model"]:
                set_result("请先填写 API Key 和大模型 ID。")
                return
            prompt = "请只回复：连接成功" if kind == "test" else self._llm_position_prompt()
            self._llm_req_id += 1
            rid = self._llm_req_id
            if self._llm_cancel_event is not None:
                self._llm_cancel_event.set()
            cancel_evt = threading.Event()
            self._llm_cancel_event = cancel_evt
            set_busy(True)
            set_result("正在请求外部大模型…（失败会自动重试，最多 5 次）")
            status_var.set("正在连接外部大模型，请稍候…")

            def finish(reply: str | None, err: str | None) -> None:
                if rid != self._llm_req_id or self.llm_dialog is None:
                    return
                if self._llm_cancel_event is cancel_evt:
                    self._llm_cancel_event = None
                try:
                    if not self.llm_dialog.winfo_exists():
                        return
                except Exception:
                    return
                set_busy(False)
                if err is not None:
                    set_result(f"请求失败：\n{err}")
                    status_var.set("请求失败，请检查 API Key、URL 和模型 ID。")
                else:
                    set_result(reply or "（模型返回了空内容）")
                    status_var.set("请求成功 · 配置已自动保存")

            def worker() -> None:
                try:
                    reply = LLM.chat(
                        loc_cfg, prompt, timeout=35.0,
                        system="你是中国象棋教练，回答简洁、准确，使用中文。",
                        cancel_event=cancel_evt,
                    )
                except Exception as exc:
                    self.root.after(0, lambda r=rid, e=str(exc): finish(None, e))
                else:
                    self.root.after(0, lambda r=rid, t=reply: finish(t, None))

            threading.Thread(target=worker, daemon=True, name="xiangqi-llm").start()

        test_btn = tk.Button(
            btn_row, text="测试连接", font=(sans, -12, "bold"), bg=C_BTN_IDLE, fg=C_INK,
            activebackground=C_BTN_IDLE_HOVER, activeforeground=C_INK, relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", padx=14, pady=6,
            command=lambda: start_request("test"),
        )
        test_btn.pack(side="left")
        analyze_btn = tk.Button(
            btn_row, text="分析当前局面", font=(sans, -12, "bold"), bg=C_GREEN, fg="#FFF9EC",
            activebackground=C_GREEN_HOVER, activeforeground="#FFF9EC", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", padx=14, pady=6,
            command=lambda: start_request("analyze"),
        )
        analyze_btn.pack(side="left", padx=(8, 0))
        close_btn = tk.Button(
            btn_row, text="关闭", font=(sans, -12, "bold"), bg=C_BTN_IDLE, fg=C_INK,
            activebackground=C_BTN_IDLE_HOVER, activeforeground=C_INK, relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", padx=14, pady=6,
            command=self._close_llm_settings,
        )
        close_btn.pack(side="right")

        set_result("配置会实时保存到 JSON。点击「测试连接」验证接口；回到主界面点「大模型对弈」即可让外部大模型执黑与你下棋；配好大模型后「提示」也会优先由大模型给出着法。")
        result_text.pack(fill="both", expand=True)

    def _update_status_panel(self) -> None:
        cfg = DIFFICULTIES[self.difficulty]
        if self.game_over and self.game_result:
            res = self.game_result
            winner = res["winner"]
            dot = C_RED if winner == E.RED else ("#2B3A36" if winner == E.BLACK else C_GOLD)
            self._set_turn_dot(dot, "#FFF9EC")
            self.turn_label.configure(text=f"{res['title']} · {res['subtitle'].split(' · ')[0]}")
            auto_note = "（4 秒后自动开始下一局）" if self.mode == MODE_AI and winner != 0 else ""
            if winner == AI_SIDE and self.last_ai_info:
                self.status_sub.configure(
                    text=f"{res['subtitle']}｜{self._format_ai_stats(self.last_ai_info)}{auto_note}")
            else:
                self.status_sub.configure(text=f"{res['subtitle']}{auto_note}")
            return

        if self.mode == MODE_LAN:
            self._update_lan_status()
            return

        if self.ai_thinking:
            self._set_turn_dot(C_GOLD, "#FFF4D6")
            dots = "·" * self._think_dots
            self.turn_label.configure(text=f"AI 正在思考{dots}")
            elapsed = time.perf_counter() - self._thinking_started
            if self._ai_using_llm:
                self.status_sub.configure(text=f"外部大模型对手 · 已思考 {elapsed:.1f}s（窗口可正常操作）")
            else:
                self.status_sub.configure(text=f"{cfg['name']} · {cfg['short']} · 已思考 {elapsed:.1f}s")
            return

        if self.side == self.my_side:
            checked = E.in_check(self.board, self.my_side)
            self._set_turn_dot(C_RED, "#F6DAD5" if checked else None)
            self.turn_label.configure(text="轮到你走（红方）")
            hint_note = ""
            if self.hint_move is not None:
                hint_src = ""
                if self.hint_info and self.hint_info.get("llm"):
                    hint_src = "（大模型）"
                elif self.hint_info and self.hint_info.get("llm_fallback"):
                    hint_src = "（本地兜底）"
                hint_note = E.move_to_chinese(self.board, self.hint_move, self.my_side) + hint_src
            if self.hint_thinking:
                self.status_sub.configure(text="正在计算提示…")
            elif checked:
                if hint_note:
                    self.status_sub.configure(text=f"你正被将军！提示：{hint_note}，点击高亮落点。")
                else:
                    self.status_sub.configure(text="你正被将军，必须先解除将军！")
            elif self.hint_failed:
                self.status_sub.configure(text=f"提示暂时不可用：{self.hint_failed}")
            elif hint_note:
                self.status_sub.configure(text=f"提示：{hint_note} · 点击青色箭头所指落点即可走子")
            elif self.last_ai_info:
                self.status_sub.configure(text=f"AI 上一步：{self._format_ai_stats(self.last_ai_info)}")
            elif self.move_log:
                self.status_sub.configure(text="点击己方棋子选择，再点落点。")
            elif self.model_error:
                self.status_sub.configure(text="AI 模型加载失败，暂用启发式兜底。点击棋子开始。")
            elif self.model_ready:
                self.status_sub.configure(text="AI 已就绪。点击红方棋子开始对局。")
            else:
                self.status_sub.configure(text="AI 神经网络加载中… 你可以先走棋。")
        else:
            if self.ai_failed:
                self._set_turn_dot(C_RED, "#F6DAD5")
                self.turn_label.configure(text="AI 思考出错")
                self.status_sub.configure(text="请点击「悔棋」或「重新开局」重试。")
            elif self.llm_play:
                self._set_turn_dot(C_GOLD, "#FFF4D6")
                self.turn_label.configure(text="AI 准备落子…")
                self.status_sub.configure(text="外部大模型对手 · 即将请求着法")
            else:
                self._set_turn_dot("#2B3A36")
                self.turn_label.configure(text="AI 准备落子…")
                self.status_sub.configure(text=f"{cfg['name']} · {cfg['short']}")

    def _update_lan_status(self) -> None:
        """局域网对战时的状态卡片文案。"""
        side_cn = {E.RED: "红方", E.BLACK: "黑方"}
        if self.lan_error:
            self._set_turn_dot(C_RED, "#F6DAD5")
            self.turn_label.configure(text="局域网连接已断开")
            self.status_sub.configure(text=f"{self.lan_error}。点击右上角「退出联机」返回人机模式。")
            return
        if self.lan_draw_pending == "sent":
            self._set_turn_dot(C_GOLD, "#FFF4D6")
            self.turn_label.configure(text="等待对手回应…")
            self.status_sub.configure(text="已向对手求和，等待对方同意或拒绝。")
            return
        if self.side == self.my_side:
            checked = E.in_check(self.board, self.my_side)
            dot = C_RED if self.my_side == E.RED else "#2B3A36"
            ring = "#F6DAD5" if (checked and self.my_side == E.RED) else ("#C9D6D0" if checked else None)
            self._set_turn_dot(dot, ring)
            self.turn_label.configure(text=f"轮到你走（{side_cn[self.my_side]}）")
            hint_note = ""
            if self.hint_move is not None:
                hint_src = ""
                if self.hint_info and self.hint_info.get("llm"):
                    hint_src = "（大模型）"
                elif self.hint_info and self.hint_info.get("llm_fallback"):
                    hint_src = "（本地兜底）"
                hint_note = E.move_to_chinese(self.board, self.hint_move, self.my_side) + hint_src
            if self.hint_thinking:
                self.status_sub.configure(text="正在计算提示…")
            elif checked:
                if hint_note:
                    self.status_sub.configure(text=f"你正被将军！提示：{hint_note}，点击高亮落点。")
                else:
                    self.status_sub.configure(text="你正被将军，必须先解除将军！")
            elif self.hint_failed:
                self.status_sub.configure(text=f"提示暂时不可用：{self.hint_failed}")
            elif hint_note:
                self.status_sub.configure(text=f"提示：{hint_note} · 点击青色箭头所指落点即可走子")
            else:
                self.status_sub.configure(
                    text=f"局域网对战 · 你执{side_cn[self.my_side]} · 对手：{self.opponent_name}")
        else:
            remote_side = -self.my_side
            self._set_turn_dot(C_RED if remote_side == E.RED else "#2B3A36", None)
            self.turn_label.configure(text="等待对手落子…")
            self.status_sub.configure(text=f"对手：{self.opponent_name}（{side_cn[remote_side]}）正在走棋。")

    def _update_history(self) -> None:
        txt = self.history_text
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        if not self.move_log:
            txt.insert("end", "开局，红方先行。\n点击棋子选中，再点落点走棋。", "dim")
        else:
            reds = [e for e in self.move_log if e["side"] == E.RED]
            blacks = [e for e in self.move_log if e["side"] == E.BLACK]
            for i, rmove in enumerate(reds):
                txt.insert("end", f"{i + 1:>2}   ", "round")
                txt.insert("end", f"{rmove['notation']:<7}", "red")
                txt.insert("end", "  ")
                if i < len(blacks):
                    txt.insert("end", f"{blacks[i]['notation']:<7}", "black")
                txt.insert("end", "\n")
        txt.configure(state="disabled")
        txt.yview_moveto(1.0)

    # ------------------------------------------------------------------ 棋盘绘制
    def _round_rect(self, x1: float, y1: float, x2: float, y2: float, r: float, **kw) -> int:
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.canvas.create_polygon(pts, smooth=True, splinesteps=24, **kw)

    def _corner_marks(self, x: float, y: float, half: float, length: float, color: str, width: int) -> None:
        cv = self.canvas
        for sx in (-1, 1):
            for sy in (-1, 1):
                cx, cy = x + sx * half, y + sy * half
                cv.create_line(cx, cy, cx - sx * length, cy, fill=color, width=width, capstyle="round")
                cv.create_line(cx, cy, cx, cy - sy * length, fill=color, width=width, capstyle="round")

    # ------------------------------------------------------------------ 吃子 / 将军大字提醒
    CHECK_ALERT_MS = 1550
    CAPTURE_ALERT_MS = 900

    def _start_capture_alert(self, captured_piece: int) -> None:
        """吃子时在棋盘中央弹出大字“吃”，并播放吃子音效。"""
        self._cancel_check_alert()
        side = E.side_of(captured_piece)
        names = E.RED_NAMES if side == E.RED else E.BLACK_NAMES
        side_cn = "红方" if side == E.RED else "黑方"
        piece_cn = names.get(abs(captured_piece), "棋子")
        self._check_alert = {
            "kind": "capture", "title": "吃", "subtitle": f"吃掉{side_cn}{piece_cn}！",
            "duration_ms": self.CAPTURE_ALERT_MS,
        }
        self._check_alert_start = time.perf_counter()
        self.audio.play_sfx("capture")
        self._render_check_alert()
        self._after_jobs["check_alert"] = self.root.after(20, self._tick_check_alert)

    def _schedule_check_alert(self, delay_ms: int) -> None:
        """在吃子大字之后延迟弹出将军提醒，避免两张卡片重叠。"""
        job = self._after_jobs.get("alert_queue")
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._after_jobs["alert_queue"] = self.root.after(delay_ms, self._fire_queued_check_alert)

    def _fire_queued_check_alert(self) -> None:
        self._after_jobs["alert_queue"] = None
        if self._closing or self.game_over:
            return
        self._start_check_alert()

    def _start_check_alert(self) -> None:
        """被将军（或将军对方）时，在棋盘中央弹出大字提醒并自动淡出。"""
        self._cancel_check_alert()
        checked_is_me = self.side == self.my_side
        if checked_is_me:
            subtitle = "你被将军了，快解围！"
        elif self.mode == MODE_LAN:
            subtitle = "你将军了！对方必须应将"
        else:
            subtitle = "你将军了！轮到 AI 应将"
        self._check_alert = {
            "kind": "check", "title": "将 军", "subtitle": subtitle,
            "duration_ms": self.CHECK_ALERT_MS,
        }
        self._check_alert_start = time.perf_counter()
        self.audio.play_sfx("check")
        self._render_check_alert()
        self._after_jobs["check_alert"] = self.root.after(20, self._tick_check_alert)

    def _cancel_check_alert(self) -> None:
        self._clear_check_alert(cancel_queue=True)

    def _clear_check_alert(self, cancel_queue: bool = True) -> None:
        keys = ("alert_queue", "check_alert") if cancel_queue else ("check_alert",)
        for key in keys:
            job = self._after_jobs.get(key)
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
                self._after_jobs[key] = None
        self._check_alert = None
        canvas = getattr(self, "canvas", None)
        if canvas is not None:
            try:
                canvas.delete("check_alert")
            except tk.TclError:
                pass

    def _tick_check_alert(self) -> None:
        self._after_jobs["check_alert"] = None
        alert = self._check_alert
        if self._closing or alert is None:
            return
        elapsed = (time.perf_counter() - self._check_alert_start) * 1000.0
        if elapsed >= float(alert.get("duration_ms", self.CHECK_ALERT_MS)):
            # 自然结束只收起卡片，不能取消排队中的下一张“将军”提醒
            self._clear_check_alert(cancel_queue=False)
            return
        self._render_check_alert()
        self._after_jobs["check_alert"] = self.root.after(20, self._tick_check_alert)

    def _render_check_alert(self) -> None:
        cv = self.canvas
        cv.delete("check_alert")
        alert = self._check_alert
        if alert is None or self.game_over:
            return
        kind = alert.get("kind", "check")
        duration = float(alert.get("duration_ms", self.CHECK_ALERT_MS))
        fade_start = max(330.0, duration - 330.0)
        elapsed = max(0.0, (time.perf_counter() - self._check_alert_start) * 1000.0)
        lift = 0.0
        if elapsed < 170:
            p = elapsed / 170.0
            scale = 0.48 + 0.60 * (1.0 - (1.0 - p) ** 3)
        elif elapsed < 300:
            p = (elapsed - 170.0) / 130.0
            scale = 1.08 - 0.08 * p
        elif elapsed < fade_start:
            hold = max(1.0, fade_start - 300.0)
            scale = 1.0 + 0.012 * math.sin((elapsed - 300.0) / hold * math.pi * 2.0)
        else:
            p = min(1.0, (elapsed - fade_start) / max(1.0, duration - fade_start))
            scale = 1.0 - 0.14 * p
            lift = 16.0 * p

        cx = self._board_x + self.BOARD_W / 2
        cy = self._board_y + self._off_y + 4.5 * self.CELL - lift
        hw, hh = 204.0 * scale, 102.0 * scale
        r = max(6.0, 20.0 * scale)
        outline = C_RED if kind == "check" else "#C6943A"
        # 阴影与米色底、朱砂/鎏金描边、内层金线
        self._round_rect(cx - hw + 4, cy - hh + 6, cx + hw + 4, cy + hh + 6,
                         r=r, fill="#0B1B17", outline="", tags="check_alert")
        self._round_rect(cx - hw, cy - hh, cx + hw, cy + hh, r=r,
                         fill="#FFF5E1", outline=outline,
                         width=max(2, int(round(3.5 * scale))), tags="check_alert")
        inset = max(3.0, 7.0 * scale)
        self._round_rect(cx - hw + inset, cy - hh + inset, cx + hw - inset, cy + hh - inset,
                         r=max(4.0, r - inset), fill="", outline="#D9AE68", width=1,
                         tags="check_alert")
        # 大字（“吃”更大更醒目）
        title_y = cy - (18.0 if kind == "capture" else 24.0) * scale
        title_px = 88 if kind == "capture" else 70
        title_font = (self.kai, max(8, int(round(title_px * scale))), "bold")
        cv.create_text(cx + 2.5 * scale, title_y + 3.5 * scale, text=alert["title"],
                       font=title_font, fill="#E2C398", tags="check_alert")
        cv.create_text(cx, title_y, text=alert["title"], font=title_font,
                       fill=C_RED if kind == "check" else "#9A5A16", tags="check_alert")
        # 副标题说明
        sub_font = (self.sans, max(7, int(round(15 * scale))), "bold")
        cv.create_text(cx, cy + 62.0 * scale, text=alert["subtitle"], font=sub_font,
                       fill="#7A2B21" if kind == "check" else "#7A4B12", tags="check_alert")

    # ------------------------------------------------------------------ 棋子平移动画
    def _start_piece_animation(self, move: E.Move, piece: int, captured_piece: int) -> None:
        """记录一步棋的起点/终点，用缓动插值让棋子从起点缓缓平移到落点。"""
        self._cancel_piece_animation(redraw=False)
        fr, fc, tr, tc = move
        steps = max(abs(tr - fr), abs(tc - fc), 1)
        # 短距离 260ms，长距离逐渐加长，最多 480ms
        duration_ms = min(480, 260 + 28 * (steps - 1))
        self._piece_anim = {
            "move": move,
            "piece": piece,
            "captured_piece": captured_piece,
            "start": time.perf_counter(),
            "duration": duration_ms / 1000.0,
            "duration_ms": duration_ms,
        }
        if not self._closing:
            self._after_jobs["piece_anim"] = self.root.after(16, self._tick_piece_animation)

    def _cancel_piece_animation(self, redraw: bool = False) -> None:
        job = self._after_jobs.get("piece_anim")
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            self._after_jobs["piece_anim"] = None
        self._piece_anim = None
        if redraw and not self._closing:
            canvas = getattr(self, "canvas", None)
            if canvas is not None:
                self._draw_board()

    def _piece_animation_remaining_ms(self) -> int:
        anim = self._piece_anim
        if anim is None:
            return 0
        remain = anim["duration"] - (time.perf_counter() - anim["start"])
        return max(0, int(remain * 1000))

    def _piece_animation_frame(self) -> tuple[dict, float, float, float] | None:
        """返回 (动画信息, 当前 x, 当前 y, 线性进度 0~1)。"""
        anim = self._piece_anim
        if anim is None or self.game_over:
            return None
        t = (time.perf_counter() - anim["start"]) / anim["duration"]
        t = max(0.0, min(1.0, t))
        # 余弦缓入缓出：起步慢、落点前减速，看起来是“缓缓平移”
        ease = 0.5 - 0.5 * math.cos(math.pi * t)
        fr, fc, tr, tc = anim["move"]
        x1, y1 = self._px(fc), self._py(fr)
        x2, y2 = self._px(tc), self._py(tr)
        return anim, x1 + (x2 - x1) * ease, y1 + (y2 - y1) * ease, t

    def _tick_piece_animation(self) -> None:
        self._after_jobs["piece_anim"] = None
        anim = self._piece_anim
        if self._closing or anim is None:
            return
        if time.perf_counter() - anim["start"] >= anim["duration"]:
            self._piece_anim = None
            self._draw_board()
            return
        self._draw_board()
        self._after_jobs["piece_anim"] = self.root.after(16, self._tick_piece_animation)

    def _draw_board(self) -> None:
        cv = self.canvas
        cv.delete("all")
        bx, by = self._board_x, self._board_y
        # 阴影与描边
        self._round_rect(bx - 7, by - 2, bx + self.BOARD_W + 7, by + self.BOARD_H + 12,
                         r=16, fill=C_BG_DEEP, outline="")
        self._round_rect(bx - 4, by - 4, bx + self.BOARD_W + 4, by + self.BOARD_H + 4,
                         r=10, fill="#CBB889", outline="")
        cv.create_image(bx, by, image=self._board_photo, anchor="nw")

        # 上一步落点标记
        if self.last_move is not None and not self.game_over:
            fr, fc, tr, tc = self.last_move
            self._corner_marks(self._px(fc), self._py(fr), 25, 9, "#8E7B55", 2)
            self._corner_marks(self._px(tc), self._py(tr), 26.5, 11, C_GOLD, 3)

        # 可落点提示（空位圆点）
        for (r, c) in self.legal_targets:
            if self.board[r][c] == 0:
                x, y = self._px(c), self._py(r)
                cv.create_oval(x - 7, y - 7, x + 7, y + 7, fill="#1F7A5C", outline="#F7F1DF", width=2)

        # 被将军的将/帅红圈
        checked_pos = None
        if not self.game_over and E.in_check(self.board, self.side):
            checked_pos = E.find_king(self.board, self.side)
        if checked_pos is not None:
            x, y = self._px(checked_pos[1]), self._py(checked_pos[0])
            cv.create_oval(x - 29, y - 29, x + 29, y + 29, outline="#E04B37", width=4)

        # 棋子（选中棋子最后绘制，保证在最上层）
        anim_frame = self._piece_animation_frame()
        anim_dest = None
        if anim_frame is not None:
            afr, afc, atr, atc = anim_frame[0]["move"]
            anim_dest = (atr, atc)

        selected_piece = None
        for r in range(10):
            for c in range(9):
                p = self.board[r][c]
                if p == 0:
                    continue
                # 正在移动的棋子先不画在终点，稍后按插值位置画在最上层
                if anim_frame is not None and (r, c) == anim_dest:
                    continue
                if self.selected == (r, c):
                    selected_piece = (r, c, p)
                    continue
                self._draw_piece(r, c, p)
        if selected_piece is not None:
            r, c, p = selected_piece
            self._draw_piece(r, c, p)

        # 移动中的棋子：被吃的棋子先留在终点，移动棋子缓缓滑过去盖住它
        if anim_frame is not None:
            anim, mx, my, _t = anim_frame
            atr, atc = anim_dest
            if anim["captured_piece"]:
                self._draw_piece(atr, atc, anim["captured_piece"])
            self._draw_piece_at(mx, my, anim["piece"])

        # 吃子提示红圈（画在棋子上层）
        for (r, c) in self.legal_targets:
            if self.board[r][c] != 0:
                x, y = self._px(c), self._py(r)
                cv.create_oval(x - 28, y - 28, x + 28, y + 28, outline="#D44633", width=4)

        # 选中高亮
        if self.selected is not None:
            sx, sy = self._px(self.selected[1]), self._py(self.selected[0])
            cv.create_oval(sx - 29, sy - 29, sx + 29, sy + 29, outline=C_GOLD_BRIGHT, width=4)
            cv.create_oval(sx - 32, sy - 32, sx + 32, sy + 32, outline="#7B5316", width=1)

        # 提示箭头（青色，画在最上层）
        if self.hint_move is not None and not self.game_over:
            hfr, hfc, htr, htc = self.hint_move
            hx1, hy1 = self._px(hfc), self._py(hfr)
            hx2, hy2 = self._px(htc), self._py(htr)
            cv.create_oval(hx2 - 31, hy2 - 31, hx2 + 31, hy2 + 31, outline="#FFFFFF", width=6)
            cv.create_oval(hx2 - 31, hy2 - 31, hx2 + 31, hy2 + 31, outline=C_HINT, width=3)
            cv.create_line(hx1, hy1, hx2, hy2, fill="#FFFFFF", width=8,
                           arrow=tk.LAST, arrowshape=(15, 20, 8), capstyle="round")
            cv.create_line(hx1, hy1, hx2, hy2, fill=C_HINT, width=4.5,
                           arrow=tk.LAST, arrowshape=(15, 20, 8), capstyle="round")
            label = f"提示 · {E.move_to_chinese(self.board, self.hint_move, self.my_side)}"
            lx = (hx1 + hx2) / 2
            ly = (hy1 + hy2) / 2
            ly = ly - 34 if ly - 34 > by + 20 else ly + 34
            lx = min(max(lx, bx + 62), bx + self.BOARD_W - 62)
            half = 16 + 7.0 * len(label)
            self._round_rect(lx - half, ly - 15, lx + half, ly + 15, r=15,
                             fill="#FFF9EA", outline=C_HINT, width=2)
            cv.create_text(lx, ly, text=label, font=(self.sans, 9, "bold"), fill=C_HINT)

        # 终局横幅
        if self.game_over and self.game_result:
            res = self.game_result
            mid_x = bx + self.BOARD_W / 2
            mid_y = by + self._off_y + 4.5 * self.CELL
            pattern = res.get("pattern")
            half_w, half_h = 172, 50
            if pattern:
                tail = res["subtitle"].split(" · ", 1)[1] if " · " in res["subtitle"] else res["subtitle"]
                half_w, half_h = max(178, min(232, 30 + int(len(tail) * 6.4))), 60
            self._round_rect(mid_x - half_w - 3, mid_y - half_h + 2, mid_x + half_w + 3,
                             mid_y + half_h + 8, r=18, fill="#0A1915", outline="")
            self._round_rect(mid_x - half_w, mid_y - half_h, mid_x + half_w, mid_y + half_h,
                             r=16, fill="#FFF9EA", outline=C_RED if res["winner"] == E.RED else "#9C7A3B",
                             width=2)
            title_color = C_RED if res["winner"] == E.RED else ("#273531" if res["winner"] == E.BLACK else C_GOLD)
            if pattern:
                cv.create_text(mid_x, mid_y - 26, text=res["title"], font=(self.kai, -28, "bold"),
                               fill=title_color)
                cv.create_text(mid_x, mid_y + 4, text=f"死法 · {pattern}", font=(self.sans, -14, "bold"),
                               fill=C_RED)
                cv.create_text(mid_x, mid_y + 32, text=tail, font=(self.sans, -12),
                               fill=C_INK_SOFT)
            else:
                cv.create_text(mid_x, mid_y - 12, text=res["title"], font=(self.kai, -30, "bold"),
                               fill=title_color)
                cv.create_text(mid_x, mid_y + 22, text=res["subtitle"], font=(self.sans, -13),
                               fill=C_INK_SOFT)

        # 将军大字提醒（画在最上层，不阻挡点击）
        self._render_check_alert()

    def _draw_piece(self, r: int, c: int, p: int) -> None:
        self._draw_piece_at(self._px(c), self._py(r), p)

    def _draw_piece_at(self, x: float, y: float, p: int) -> None:
        cv = self.canvas
        # 阴影
        cv.create_oval(x - 22 + 2, y - 20 + 4, x + 22 + 2, y + 20 + 4,
                       fill="#244434", outline="", stipple="gray50")
        photo = self._piece_photos[(E.side_of(p), abs(p))]
        cv.create_image(x, y, image=photo, anchor="center")

    # ------------------------------------------------------------------ 局域网对战
    def _on_lan_button(self) -> None:
        if self._closing:
            return
        if self.mode == MODE_LAN:
            if not messagebox.askyesno(
                    "退出局域网对战", "退出后将结束当前联机对局并返回人机模式，确定吗？", parent=self.root):
                return
            self._exit_lan_mode(notify_peer=True)
            return
        if self.ai_thinking:
            messagebox.showinfo("请稍候", "AI 正在思考，请等这一步走完再打开局域网匹配。", parent=self.root)
            return
        if self.move_log and not messagebox.askyesno(
                "进入局域网对战",
                "匹配成功后将开始新的局域网对局，当前人机棋局不会保留。\n是否继续？",
                parent=self.root):
            return
        if self.hint_thinking:
            self._cancel_hint()
            self._draw_board()
            self._update_panel()
        self._open_lan_lobby()

    def _update_mode_ui(self) -> None:
        """同步人机 / 局域网模式下的标题、按钮和难度卡片。"""
        if self.mode == MODE_LAN:
            self.lan_btn.configure(text="退出联机", bg=C_RED, fg="#FFF9EC",
                                   activebackground=C_RED_SOFT, activeforeground="#FFF9EC")
            self._style_diff_buttons()
            side_cn = "红方" if self.my_side == E.RED else "黑方"
            self.diff_desc.configure(
                text=f"局域网对战：你执{side_cn} vs {self.opponent_name}。AI 难度暂不生效。")
            self.shortcut_label.configure(text="认输立即判负 · 求和需对方同意 · Ctrl+H 提示")
            self.root.title("楚河汉界 · 局域网对战")
        else:
            self.lan_btn.configure(text="局域网对战", bg="#EFE3CA", fg="#5E3A1E",
                                   activebackground="#E3D4B4", activeforeground="#5E3A1E")
            self._style_diff_buttons()
            self.diff_desc.configure(text=DIFFICULTIES[self.difficulty]["description"])
            self.shortcut_label.configure(text="快捷键：Ctrl+Z 悔棋 · Ctrl+H 提示 · Ctrl+N 新局")
            self.root.title("楚河汉界 · 中国象棋")

    def _set_lobby_status(self, text: str) -> None:
        lbl = getattr(self, "lobby_status_lbl", None)
        if lbl is None:
            return
        try:
            lbl.configure(text=text)
        except tk.TclError:
            pass

    def _update_lobby_challenge_state(self) -> None:
        btn = getattr(self, "lobby_challenge_btn", None)
        if btn is None:
            return
        try:
            if self.lan_challenging is not None:
                btn.configure(text="等待回应…", state="disabled", bg="#DED3BF", fg="#9B907C",
                              disabledforeground="#9B907C", cursor="arrow")
            else:
                btn.configure(text="向选中对手发起挑战", state="normal", bg=C_GREEN, fg="#FFF9EC",
                              disabledforeground="#9B907C", cursor="hand2")
        except tk.TclError:
            pass

    def _open_lan_lobby(self) -> None:
        if self.lan_lobby is not None:
            try:
                self.lan_lobby.lift()
                self.lan_lobby.focus_force()
            except tk.TclError:
                pass
            return
        fw_ok = L.firewall_rule_ok()
        if not fw_ok:
            try:
                want_fw = messagebox.askyesno(
                    "局域网联机 · 防火墙放行",
                    "为了不让 Windows 防火墙拦截局域网联机，需要管理员权限添加一次放行规则"
                    "（端口 39871-39881）。\n\n现在设置吗？之后大厅里也可以随时点「防火墙放行」重新添加。",
                    parent=self.root,
                )
            except tk.TclError:
                want_fw = False
            if want_fw:
                ok, msg = L.ensure_firewall_rule()
                fw_ok = ok
                if not ok:
                    try:
                        messagebox.showwarning(
                            "防火墙放行",
                            msg + "\n\n仍会继续打开大厅，可稍后点「防火墙放行」重试。",
                            parent=self.root,
                        )
                    except tk.TclError:
                        pass
        try:
            node = L.LanNode(events=self.ai_queue)
        except Exception as exc:
            messagebox.showerror("无法开启局域网", f"无法启动局域网匹配：{exc}", parent=self.root)
            return
        self.lan_node = node
        self.lan_challenging = None
        self._lobby_peers = []
        self._lobby_list_sig = []

        sans, kai = self.sans, self.kai
        lobby = tk.Toplevel(self.root)
        self.lan_lobby = lobby
        lobby.title("局域网匹配 · 中国象棋")
        lobby.configure(bg=C_PANEL)
        lobby.resizable(False, False)
        w, h = 560, 520
        try:
            x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 2
        except Exception:
            x, y = 120, 90
        lobby.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        lobby.transient(self.root)
        lobby.protocol("WM_DELETE_WINDOW", self._close_lan_lobby)

        head = tk.Frame(lobby, bg=C_PANEL)
        head.pack(fill="x", padx=24, pady=(16, 2))
        tk.Label(head, text="局域网匹配", font=(kai, -28, "bold"), fg=C_INK, bg=C_PANEL).pack(side="left")
        tk.Label(head, text="自动发现 · 对战", font=(sans, -12, "bold"), fg="#FFF9EC", bg=C_HINT,
                 padx=8, pady=3).pack(side="right", pady=(8, 0))
        tk.Label(lobby, text="同一 Wi-Fi / 局域网内自动发现对手，选中后发起挑战", font=(sans, -12),
                 fg=C_INK_SOFT, bg=C_PANEL).pack(anchor="w", padx=24, pady=(0, 8))

        info = tk.Frame(lobby, bg=C_CARD, highlightbackground=C_CARD_LINE, highlightthickness=1)
        info.pack(fill="x", padx=20, pady=(0, 8))
        tk.Label(info, text=f"你的昵称：{node.name}", font=(sans, -13, "bold"), fg=C_INK, bg=C_CARD,
                 anchor="w").pack(fill="x", padx=14, pady=(9, 2))
        ips = L.local_ipv4s()
        ip_text = "、".join(ips) if ips else "未检测到局域网地址"
        tk.Label(info, text=f"本机地址：{ip_text}", font=(sans, -12), fg=C_INK_SOFT, bg=C_CARD,
                 anchor="w", wraplength=420, justify="left").pack(fill="x", padx=14, pady=1)
        if node.discovery_port is not None:
            net_line = f"自动发现：UDP {node.discovery_port} · 对局端口：TCP {node.tcp_port}"
        else:
            net_line = f"自动发现不可用 · 对局端口：TCP {node.tcp_port}（可用手动连接）"
        tk.Label(info, text=net_line, font=(sans, -11), fg=C_MUTED, bg=C_CARD,
                 anchor="w").pack(fill="x", padx=14, pady=(1, 8))
        if node.error:
            tk.Label(info, text=node.error + "；仍可让对方向你发起挑战，或使用「手动连接…」。",
                     font=(sans, -11), fg=C_RED, bg=C_CARD, anchor="w", wraplength=420,
                     justify="left").pack(fill="x", padx=14, pady=(0, 7))

        self.lobby_status_lbl = tk.Label(lobby, text="正在搜索局域网内的对手…", font=(sans, -12, "bold"),
                                        fg=C_GREEN, bg=C_PANEL, anchor="w")
        self.lobby_status_lbl.pack(fill="x", padx=22, pady=(2, 4))

        list_frame = tk.Frame(lobby, bg=C_PANEL)
        list_frame.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        self.lobby_list = tk.Listbox(
            list_frame, height=7, font=(sans, -13), bg=C_HISTORY_BG, fg=C_INK,
            selectbackground=C_GOLD, selectforeground="#1F2D29", relief="flat", bd=0,
            highlightthickness=1, highlightbackground=C_CARD_LINE, highlightcolor=C_GOLD,
            activestyle="none", takefocus=1,
        )
        scroll = tk.Scrollbar(list_frame, orient="vertical", command=self.lobby_list.yview)
        self.lobby_list.configure(yscrollcommand=scroll.set)
        self.lobby_list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.lobby_list.bind("<Double-Button-1>", lambda _e: self._lobby_challenge_selected())

        btns = tk.Frame(lobby, bg=C_PANEL)
        btns.pack(fill="x", padx=20, pady=(0, 8))
        self.lobby_challenge_btn = tk.Button(
            btns, text="向选中对手发起挑战", font=(sans, -13, "bold"), bg=C_GREEN, fg="#FFF9EC",
            activebackground=C_GREEN_HOVER, activeforeground="#FFF9EC", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=7,
            command=self._lobby_challenge_selected,
        )
        self.lobby_challenge_btn.pack(side="left", expand=True, fill="x")
        manual_btn = tk.Button(
            btns, text="手动连接…", font=(sans, -13, "bold"), bg=C_BTN_IDLE, fg="#352F26",
            activebackground=C_BTN_IDLE_HOVER, activeforeground="#352F26", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=7,
            command=self._lobby_manual_connect,
        )
        manual_btn.pack(side="left", padx=(8, 0))
        firewall_btn = tk.Button(
            btns, text="防火墙放行", font=(sans, -13, "bold"), bg=C_BTN_IDLE, fg="#352F26",
            activebackground=C_BTN_IDLE_HOVER, activeforeground="#352F26", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=7, padx=8,
            command=self._lobby_firewall_fix,
        )
        firewall_btn.pack(side="left", padx=(8, 0))
        close_btn = tk.Button(
            btns, text="关闭", font=(sans, -13, "bold"), bg=C_BTN_IDLE, fg="#352F26",
            activebackground=C_BTN_IDLE_HOVER, activeforeground="#352F26", relief="flat", bd=0,
            highlightthickness=0, cursor="hand2", takefocus=0, pady=7, padx=10,
            command=self._close_lan_lobby,
        )
        close_btn.pack(side="left", padx=(8, 0))
        hint_text = (
            "找不到对手？确认双方在同一局域网；若被 Windows 防火墙拦截，"
            "点击「防火墙放行」添加规则。\n也可由对方发起挑战，或点击「手动连接…」输入对方 IP。"
            if fw_ok else
            "未完成防火墙放行，可能搜不到对手或被拦截；点击「防火墙放行」添加规则。\n"
            "也可由对方发起挑战，或点击「手动连接…」输入对方 IP。"
        )
        tk.Label(lobby, text=hint_text,
                 font=(sans, -11), fg=C_MUTED, bg=C_PANEL, justify="center").pack(pady=(0, 8))

        lobby.update_idletasks()
        try:
            lobby.grab_set()
        except tk.TclError:
            pass
        self._lobby_poll_job = lobby.after(200, self._poll_lobby)

    def _poll_lobby(self) -> None:
        self._lobby_poll_job = None
        lobby = self.lan_lobby
        node = self.lan_node
        if lobby is None or node is None or self._closing:
            return
        self._refresh_lobby_peers()
        try:
            self._lobby_poll_job = lobby.after(300, self._poll_lobby)
        except tk.TclError:
            pass

    def _refresh_lobby_peers(self) -> None:
        node = self.lan_node
        lb = getattr(self, "lobby_list", None)
        if node is None or lb is None:
            return
        try:
            peers = node.get_peers()
            sig = [(p["pid"], p["name"], p["ip"], p["port"]) for p in peers]
            if sig != self._lobby_list_sig:
                selected_pid = None
                try:
                    cur = lb.curselection()
                    if cur and cur[0] < len(self._lobby_peers):
                        selected_pid = self._lobby_peers[cur[0]]["pid"]
                    lb.delete(0, "end")
                    for p in peers:
                        lb.insert("end", f"  {p['name']}    {p['ip']}  （TCP {p['port']}）")
                    if selected_pid is not None:
                        for i, p in enumerate(peers):
                            if p["pid"] == selected_pid:
                                lb.selection_set(i)
                                break
                except tk.TclError:
                    pass
                self._lobby_list_sig = sig
            self._lobby_peers = peers
            if self.lan_challenging is None:
                if node.discovery_port is None:
                    self._set_lobby_status("自动发现不可用：请让对方发起挑战，或点击「手动连接…」。")
                elif peers:
                    self._set_lobby_status(f"发现 {len(peers)} 位局域网对手，选中后点击「发起挑战」。")
                else:
                    self._set_lobby_status("正在搜索局域网内的对手…（请确认双方连接同一 Wi-Fi）")
        except tk.TclError:
            pass

    def _lobby_challenge_selected(self) -> None:
        node = self.lan_node
        lobby = self.lan_lobby
        lb = getattr(self, "lobby_list", None)
        if node is None or lobby is None or lb is None:
            return
        if self.lan_challenging is not None:
            messagebox.showinfo("请稍候", "已发起挑战，正在等待对方回应。", parent=lobby)
            return
        try:
            cur = lb.curselection()
        except tk.TclError:
            return
        if not cur:
            messagebox.showinfo("选择对手", "请先在列表中选中一位对手。", parent=lobby)
            return
        idx = cur[0]
        if idx >= len(self._lobby_peers):
            return
        peer = self._lobby_peers[idx]
        self.lan_challenging = peer["pid"]
        self._set_lobby_status(f"已向「{peer['name']}」发起挑战，等待对方接受…")
        self._update_lobby_challenge_state()
        node.challenge(peer["pid"])

    def _lobby_manual_connect(self) -> None:
        node = self.lan_node
        lobby = self.lan_lobby
        if node is None or lobby is None:
            return
        if self.lan_challenging is not None:
            messagebox.showinfo("请稍候", "已发起挑战，正在等待对方回应。", parent=lobby)
            return
        text = simpledialog.askstring(
            "手动连接", "请输入对方 IP（可加 :端口，默认 39872）：", parent=lobby)
        if text is None:
            return
        text = text.strip()
        if not text:
            return
        host, port = text, L.DEFAULT_TCP_PORT
        if ":" in text:
            host, port_text = text.rsplit(":", 1)
            host = host.strip()
            try:
                port = int(port_text.strip())
            except ValueError:
                messagebox.showwarning("地址格式不对", "端口应为数字，例如 192.168.1.20:39872", parent=lobby)
                return
        if not host or not (1 <= port <= 65535):
            messagebox.showwarning("地址格式不对", "请输入有效的 IP 和端口，例如 192.168.1.20:39872", parent=lobby)
            return
        self.lan_challenging = f"{host}:{port}"
        self._set_lobby_status(f"正在连接 {host}:{port}，等待对方接受…")
        self._update_lobby_challenge_state()
        node.challenge_manual(host, port)

    def _lobby_firewall_fix(self) -> None:
        lobby = self.lan_lobby
        if lobby is None or self._closing:
            return
        self._set_lobby_status("正在请求管理员权限添加防火墙放行规则…")
        try:
            lobby.update_idletasks()
        except tk.TclError:
            pass
        ok, msg = L.ensure_firewall_rule(force=True)
        if self.lan_lobby is not lobby:
            return
        if ok:
            self._set_lobby_status(msg)
        else:
            self._set_lobby_status("防火墙放行失败：" + msg)
            try:
                messagebox.showwarning("防火墙放行", msg, parent=lobby)
            except tk.TclError:
                pass

    def _close_lan_lobby(self) -> None:
        lobby = self.lan_lobby
        self.lan_lobby = None
        job = self._lobby_poll_job
        self._lobby_poll_job = None
        if job is not None:
            try:
                (lobby or self.root).after_cancel(job)
            except Exception:
                pass
        if lobby is not None:
            try:
                lobby.grab_release()
            except Exception:
                pass
            try:
                lobby.destroy()
            except Exception:
                pass
        node = self.lan_node
        self.lan_node = None
        if node is not None:
            try:
                node.stop()
            except Exception:
                pass
        self.lan_challenging = None
        self._lobby_peers = []
        self._lobby_list_sig = []
        self.lobby_list = None
        self.lobby_status_lbl = None
        self.lobby_challenge_btn = None

    def _on_lan_challenge_failed(self, msg: str) -> None:
        self.lan_challenging = None
        self._update_lobby_challenge_state()
        if self.lan_lobby is None:
            return
        self._set_lobby_status(f"挑战失败：{msg}")
        try:
            messagebox.showwarning("挑战失败", msg, parent=self.lan_lobby)
        except tk.TclError:
            pass

    def _on_lan_challenge_event(self, incoming: L.IncomingChallenge) -> None:
        lobby = self.lan_lobby
        if lobby is None or self._closing or self.mode == MODE_LAN:
            incoming.decline()
            return
        mine = -incoming.challenger_color
        text = (
            f"玩家「{incoming.peer_name}」向你发起挑战！\n\n"
            f"对方执{'红方' if incoming.challenger_color == E.RED else '黑方'}，"
            f"你执{'红方' if mine == E.RED else '黑方'}。\n是否接受？"
        )
        try:
            accepted = messagebox.askyesno("收到挑战", text, parent=lobby)
        except tk.TclError:
            accepted = False
        if not accepted:
            incoming.decline()
            if self.lan_lobby is lobby:
                self._set_lobby_status(f"已拒绝「{incoming.peer_name}」的挑战。")
            return
        if self.lan_lobby is not lobby:
            incoming.decline()
            return
        conn = incoming.accept()
        if conn is None:
            try:
                messagebox.showwarning("挑战失败", "接受挑战时连接中断，请让对方重试。", parent=lobby)
            except tk.TclError:
                pass
            return
        self._start_lan_game(conn)

    def _on_lan_matched(self, conn: L.LanConnection) -> None:
        if self.lan_lobby is None or self._closing:
            try:
                conn.close(send_leave=True)
            except Exception:
                pass
            return
        self._start_lan_game(conn)

    def _start_lan_game(self, conn: L.LanConnection) -> None:
        self._close_lan_lobby()
        self.mode = MODE_LAN
        self.my_side = conn.local_color
        self.opponent_name = conn.peer_name or "局域网玩家"
        self.lan_conn = conn
        self.lan_error = None
        self.flip_view = self.my_side == E.BLACK
        self._reset_state(increment_token=True)
        self._update_mode_ui()
        self._draw_board()
        self._update_panel()
        self._update_history()

    def _exit_lan_mode(self, notify_peer: bool = True) -> None:
        conn = self.lan_conn
        self.lan_conn = None
        self.lan_error = None
        if conn is not None:
            try:
                conn.close(send_leave=notify_peer)
            except Exception:
                pass
        self.mode = MODE_AI
        self.my_side = HUMAN_SIDE
        self.opponent_name = ""
        self.flip_view = False
        self._reset_state(increment_token=True)
        self._update_mode_ui()
        self._draw_board()
        self._update_panel()
        self._update_history()

    def _on_lan_move(self, conn: L.LanConnection, move: E.Move) -> None:
        if self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if self.lan_error or self.game_over:
            return
        if self.side == self.my_side:
            self._fail_lan(conn, "对手发来了不该收到的着法，对局已中断")
            return
        try:
            move = (int(move[0]), int(move[1]), int(move[2]), int(move[3]))
        except Exception:
            self._fail_lan(conn, "收到无效着法，对局已中断")
            return
        if move not in self.legal_moves:
            self._fail_lan(conn, "对手的着法不符合规则，对局已中断")
            return
        self._commit_move(move, from_remote=True)

    # ------------------------------------------------------------------ 局域网：认输 / 和棋
    def _finish_lan_game(self, winner: int, reason: str, title: str, subtitle: str) -> None:
        """以认输或协议和棋结束联机对局，保留连接，方便双方查看结果后点击「退出联机」。"""
        self._cancel_hint()
        self._cancel_check_alert()
        self._cancel_piece_animation()
        self.selected = None
        self.legal_targets = set()
        self.lan_draw_pending = None
        self.game_over = True
        self.game_result = {
            "winner": winner, "reason": reason, "title": title, "subtitle": subtitle,
        }
        self._draw_board()
        self._update_panel()

    def lan_resign(self) -> None:
        """本机玩家认输：先确认，再通知对手并判对手获胜。"""
        if self._closing or self.mode != MODE_LAN or self.game_over or self.lan_error:
            return
        conn = self.lan_conn
        if conn is None:
            return
        if not messagebox.askyesno(
                "认输", f"确定认输吗？本局将判对手 {self.opponent_name} 获胜。", parent=self.root):
            return
        if not conn.send_resign():
            self._on_lan_disconnected(conn, "无法发送认输消息，连接已断开")
            return
        winner = -self.my_side
        title = "红方胜" if winner == E.RED else "黑方胜"
        self._finish_lan_game(
            winner, "resign", title,
            f"认输 · 你已认输，{self.opponent_name} 获胜")

    def _on_lan_resign(self, conn: L.LanConnection) -> None:
        """对手认输：本机判胜。"""
        if self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if self.game_over or self.lan_error:
            return
        winner = self.my_side
        title = "红方胜" if winner == E.RED else "黑方胜"
        self._finish_lan_game(
            winner, "resign", title,
            f"认输 · 对手 {self.opponent_name} 认输，你赢了！")

    def lan_offer_draw(self) -> None:
        """向对手求和；对方接受后判和棋，对方拒绝则继续对局。"""
        if self._closing or self.mode != MODE_LAN or self.game_over or self.lan_error:
            return
        if self.lan_draw_pending is not None:
            return
        conn = self.lan_conn
        if conn is None:
            return
        if not conn.send_draw_offer():
            self._on_lan_disconnected(conn, "无法发送求和请求，连接已断开")
            return
        self.lan_draw_pending = "sent"
        self._update_panel()

    def _on_lan_draw_offer(self, conn: L.LanConnection) -> None:
        """对手求和：弹窗询问是否同意；若双方同时求和则直接判和。"""
        if self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if self.game_over or self.lan_error:
            return
        if self.lan_draw_pending == "sent":
            if not conn.send_draw_accept():
                self._on_lan_disconnected(conn, "无法发送和棋回应，连接已断开")
                return
            self._finish_lan_game(0, "agreed_draw", "和棋", "协议和棋 · 双方同时求和")
            return
        if self.lan_draw_pending == "received":
            return
        self.lan_draw_pending = "received"
        try:
            accepted = messagebox.askyesno(
                "对方求和", f"对手 {self.opponent_name} 提议和棋，是否同意？", parent=self.root)
        except tk.TclError:
            accepted = False
        if self._closing or self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if accepted:
            if not conn.send_draw_accept():
                self._on_lan_disconnected(conn, "无法发送和棋回应，连接已断开")
                return
            self._finish_lan_game(0, "agreed_draw", "和棋", "协议和棋 · 双方同意和棋")
        else:
            if not conn.send_draw_decline():
                self._on_lan_disconnected(conn, "无法发送和棋回应，连接已断开")
                return
            self.lan_draw_pending = None
            self._update_panel()

    def _on_lan_draw_accept(self, conn: L.LanConnection) -> None:
        """对手同意和棋：本机也判和棋。"""
        if self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if self.game_over or self.lan_error or self.lan_draw_pending != "sent":
            return
        self._finish_lan_game(0, "agreed_draw", "和棋", "协议和棋 · 双方同意和棋")

    def _on_lan_draw_decline(self, conn: L.LanConnection) -> None:
        """对手拒绝和棋：恢复“求和”按钮并提示继续对局。"""
        if self.mode != MODE_LAN or conn is not self.lan_conn:
            return
        if self.game_over or self.lan_error or self.lan_draw_pending != "sent":
            return
        self.lan_draw_pending = None
        self._update_panel()
        try:
            messagebox.showinfo(
                "求和被拒绝", f"对手 {self.opponent_name} 拒绝了和棋请求，继续下棋吧。",
                parent=self.root)
        except tk.TclError:
            pass

    def _fail_lan(self, conn: L.LanConnection, reason: str) -> None:
        if conn is not self.lan_conn:
            return
        self.lan_conn = None
        self.lan_error = reason
        self.lan_draw_pending = None
        self._cancel_hint()
        self._cancel_check_alert()
        self._cancel_piece_animation()
        try:
            conn.close(send_leave=False)
        except Exception:
            pass
        self._draw_board()
        self._update_panel()

    def _on_lan_disconnected(self, conn: L.LanConnection, reason: str) -> None:
        if conn is not self.lan_conn:
            return
        self.lan_conn = None
        self.lan_error = reason or "与对手的连接已断开"
        self.lan_draw_pending = None
        self._cancel_hint()
        self._cancel_check_alert()
        self._cancel_piece_animation()
        try:
            conn.close(send_leave=False)
        except Exception:
            pass
        self._draw_board()
        self._update_panel()

    # ------------------------------------------------------------------ 退出
    def _on_close(self) -> None:
        self._closing = True
        try:
            self.audio.close()
        except Exception:
            pass
        if self._ai_cancel is not None:
            self._ai_cancel.set()
        if self._hint_cancel is not None:
            self._hint_cancel.set()
        if self.lan_lobby is not None:
            self._close_lan_lobby()
        if self.lan_conn is not None:
            conn = self.lan_conn
            self.lan_conn = None
            try:
                conn.close(send_leave=True)
            except Exception:
                pass
        for job in list(self._after_jobs.values()):
            if job:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass


def run(model_path: str | Path | None = None) -> None:
    root = tk.Tk()
    XiangqiGUI(root, model_path=model_path)
    root.mainloop()