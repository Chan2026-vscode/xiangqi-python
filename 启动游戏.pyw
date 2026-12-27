#!/usr/bin/env python3
"""楚河汉界 · 中国象棋 双击启动入口（.pyw，无黑色控制台窗口）。

用法：直接双击本文件；需要从源码运行时可执行 `pythonw 启动游戏.pyw`。
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "model" / "xiangqi_net.pt"


def _show_error(message: str) -> None:
    """pythonw 没有控制台，启动失败时用系统弹窗告知原因。"""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("中国象棋启动失败", message, parent=root)
        root.destroy()
    except Exception:
        pass


def _run() -> None:
    # 用 py -3 / pythonw 启动时工作目录可能不是项目目录，统一切到脚本所在目录
    try:
        os.chdir(ROOT)
    except OSError:
        pass
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    import main as app_main

    app_main._enable_windows_dpi_awareness()
    from xiangqi.gui import run

    run(model_path=str(MODEL_PATH))


if __name__ == "__main__":
    try:
        _run()
    except SystemExit:
        raise
    except Exception as exc:
        _show_error(
            "启动失败：" + str(exc) +
            "\n\n请确认已安装依赖：\n"
            "py -3 -m pip install -r requirements.txt\n\n"
            "详细信息：\n" + traceback.format_exc()
        )