"""PyTorch 策略-价值网络：输入 15 个平面，输出 90×90 走法 logits 与红方视角估值。

棋盘编码始终从“轮到走棋的一方”的视角看（己方在下、己方棋子为正），
第 15 个平面标记“轮到的是否为红方”；估值输出统一采用红方视角（正=红优），
推理时再按行棋方转换为“轮到走棋一方”的视角。
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .engine import BLACK, RED, Move

NUM_PLANES = 15
BOARD_SQUARES = 90
ACTION_SIZE = BOARD_SQUARES * BOARD_SQUARES
DEFAULT_CONFIG = {"channels": 32, "blocks": 3, "policy_dim": 16, "value_hidden": 64}


def canonical_board(board: Sequence[Sequence[int]], side: int) -> np.ndarray:
    """返回 10×9 的规范视角棋盘：己方棋子为正，己方在下方。"""
    out = np.zeros((10, 9), dtype=np.int8)
    if side == RED:
        out[:] = np.asarray(board, dtype=np.int8)
    else:
        arr = np.asarray(board, dtype=np.int8)
        out[:] = -arr[::-1, :]
    return out


def encode_board(board: Sequence[Sequence[int]], side: int) -> np.ndarray:
    """编码为 (15, 10, 9) float32：7 个己方棋子平面 + 7 个对方棋子平面 + 红方行棋标记。"""
    cb = canonical_board(board, side)
    planes = np.zeros((NUM_PLANES, 10, 9), dtype=np.float32)
    own = cb > 0
    opp = cb < 0
    for k in range(7):
        planes[k][own & (cb == k + 1)] = 1.0
        planes[k + 7][opp & (cb == -(k + 1))] = 1.0
    if side == RED:
        planes[14][:] = 1.0
    return planes


def canonical_square(r: int, c: int, side: int) -> int:
    rr = r if side == RED else 9 - r
    return rr * 9 + c


def move_index(move: Move, side: int) -> int:
    fr, fc, tr, tc = move
    a = canonical_square(fr, fc, side)
    b = canonical_square(tr, tc, side)
    return a * 90 + b


def legal_move_indices(moves: Iterable[Move], side: int) -> np.ndarray:
    return np.fromiter((move_index(m, side) for m in moves), dtype=np.int64)


class ResBlock(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.conv1 = nn.Conv2d(channels, channels, 3, padding=1, bias=False)
        self.bn1 = nn.BatchNorm2d(channels)
        self.conv2 = nn.Conv2d(channels, channels, 3, padding=1, bias=False)
        self.bn2 = nn.BatchNorm2d(channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = F.relu(self.bn1(self.conv1(x)), inplace=True)
        y = self.bn2(self.conv2(y))
        return F.relu(x + y, inplace=True)


class XiangqiNet(nn.Module):
    def __init__(self, channels: int = 48, blocks: int = 3, policy_dim: int = 16, value_hidden: int = 96):
        super().__init__()
        self.config = {
            "channels": channels, "blocks": blocks, "policy_dim": policy_dim, "value_hidden": value_hidden,
        }
        self.stem_conv = nn.Conv2d(NUM_PLANES, channels, 3, padding=1, bias=False)
        self.stem_bn = nn.BatchNorm2d(channels)
        self.blocks = nn.ModuleList([ResBlock(channels) for _ in range(blocks)])

        # 低秩 90×90 策略头：logit(走法 a→b) = from_bias[a] + to_bias[b] + <from_feat[a], to_feat[b]>
        self.policy_conv = nn.Conv2d(channels, 32, 1)
        self.policy_from = nn.Conv2d(32, policy_dim, 1)
        self.policy_to = nn.Conv2d(32, policy_dim, 1)
        self.policy_from_bias = nn.Conv2d(32, 1, 1)
        self.policy_to_bias = nn.Conv2d(32, 1, 1)
        self.policy_scale = policy_dim ** 0.5

        self.value_conv = nn.Conv2d(channels, 8, 1)
        self.value_bn = nn.BatchNorm2d(8)
        self.value_fc1 = nn.Linear(8 * 90, value_hidden)
        self.value_fc2 = nn.Linear(value_hidden, 1)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = F.relu(self.stem_bn(self.stem_conv(x)), inplace=True)
        for block in self.blocks:
            h = block(h)

        p = F.relu(self.policy_conv(h), inplace=True)
        f_from = self.policy_from(p).flatten(2).transpose(1, 2)   # [B, 90, D]
        f_to = self.policy_to(p).flatten(2).transpose(1, 2)       # [B, 90, D]
        b_from = self.policy_from_bias(p).flatten(1)              # [B, 90]
        b_to = self.policy_to_bias(p).flatten(1)                  # [B, 90]
        logits = torch.einsum("bfd,btd->bft", f_from, f_to) / self.policy_scale
        logits = logits + b_from[:, :, None] + b_to[:, None, :]
        logits = logits.reshape(-1, ACTION_SIZE)

        v = F.relu(self.value_bn(self.value_conv(h)), inplace=True).flatten(1)
        v = F.relu(self.value_fc1(v), inplace=True)
        value = torch.tanh(self.value_fc2(v)).squeeze(-1)
        return logits, value


def save_checkpoint(path: str | Path, model: XiangqiNet, extra: dict | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"state_dict": model.state_dict(), "config": dict(model.config)}
    if extra:
        payload.update(extra)
    torch.save(payload, path)


def load_model(path: str | Path) -> tuple[XiangqiNet, dict]:
    path = Path(path)
    try:
        ckpt = torch.load(path, map_location="cpu", weights_only=True)
    except TypeError:  # 兼容旧版 PyTorch
        ckpt = torch.load(path, map_location="cpu")
    config = dict(DEFAULT_CONFIG)
    config.update(ckpt.get("config", {}))
    model = XiangqiNet(**config)
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    return model, ckpt