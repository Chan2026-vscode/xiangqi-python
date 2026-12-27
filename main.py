#!/usr/bin/env python3
"""楚河汉界 · 中国象棋（Tkinter + PyTorch）启动入口。

用法：
    python main.py
    python main.py --model model/xiangqi_net.pt
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="中国象棋 Tkinter + PyTorch 人机对弈")
    parser.add_argument("--model", default=str(ROOT / "model" / "xiangqi_net.pt"),
                        help="PyTorch 模型权重路径")
    args = parser.parse_args()

    _enable_windows_dpi_awareness()
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from xiangqi.gui import run
    except Exception as exc:
        print("启动失败：", exc)
        print("请确认已安装依赖：python -m pip install -r requirements.txt")
        return 1
    run(model_path=args.model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())