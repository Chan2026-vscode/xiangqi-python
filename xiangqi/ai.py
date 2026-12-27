"""PyTorch 象棋机器人：策略/估值网络 + 分级搜索。

难度：
  easy   —— 入门：策略网络直接采样落子（会漏招，适合熟悉规则）
  medium —— 进阶：网络先验排序 + 2 层 α-β 搜索
  hard   —— 大师：网络先验 + 增强评估 + 限时迭代加深（通常 3 层） + 置换表/杀手着法/静态搜索
  top    —— 顶级：超深限时搜索 + 更强静态搜索；界面层会自动联网调用已配置的大模型共同校验候选
"""
from __future__ import annotations

import math
import os
import random
import threading
import time
from pathlib import Path
from typing import Optional

from . import engine as E
from .engine import BLACK, RED, Move

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODEL_PATH = ROOT_DIR / "model" / "xiangqi_net.pt"


def _move_allows_mate_in_one(board: list[list[int]], side: int, move: Move) -> bool:
    """顶级零漏招保护：走完 move 后对手是否立刻有一招将死/困毙。"""
    try:
        b = E.clone_board(board)
        E.make_move(b, move)
        for reply in E.generate_legal_moves(b, -side):
            cap = E.make_move(b, reply)
            replies = E.generate_legal_moves(b, side)
            E.unmake_move(b, reply, cap)
            if not replies:
                return True
    except Exception:
        return False
    return False


DIFFICULTIES: dict[str, dict] = {
    "easy": {
        "name": "入门",
        "tag": "策略直觉",
        "short": "直接按网络策略采样，偶尔漏招",
        "description": "不加深算，直接让 PyTorch 策略网络凭“棋感”落子，并保留一点随机性。适合刚熟悉规则、想轻松赢棋。",
        "depth": 0,
        "time": 0.8,
    },
    "medium": {
        "name": "进阶",
        "tag": "2 层搜索",
        "short": "网络先验 + 两层战术搜索",
        "description": "网络负责给候选着法排序并参与估值，再配合两层 α-β 搜索，会抓住明显的送子与一步杀。",
        "depth": 2,
        "time": 1.6,
    },
    "hard": {
        "name": "大师",
        "tag": "深层·强攻防",
        "short": "限时深层搜索 + 置换表 + 强化评估",
        "description": "在限定时间内迭代加深（通常 3 层，快机可到 4~5 层），结合置换表、杀手着法、历史启发、PVS/LMR 与静态吃子搜索，并在内部预判玩家重点应手；每步最多思考约 1.2 秒。",
        "depth": 5,
        "time": 1.2,
    },
    "top": {
        "name": "顶级",
        "tag": "超深·联网",
        "short": "超深搜索 + 自动联网大模型校验",
        "description": "在更深的迭代加深、长静态搜索与置换表基础上，自动联网调用已配置的大模型共同校验候选着法；比大师思考更深、漏招更少。未配置大模型时会自动退回顶级本地搜索。",
        "depth": 8,
        "time": 5.0,
    },
}
DIFFICULTY_ORDER = ("easy", "medium", "hard", "top")

MATE = 100_000
INF = 1_000_000
PIECE_VALUE = {
    E.KING: 10_000, E.ROOK: 900, E.CANNON: 450, E.HORSE: 400,
    E.ELEPHANT: 200, E.ADVISOR: 200, E.PAWN: 100,
}

# 固定种子的 Zobrist 哈希表：用于置换表，避免每个节点重新构造整盘棋的 key。
_zrng = random.Random(20261220)
_ZOBRIST_PIECE = [[0] * 90 for _ in range(15)]
for _pi in list(range(7)) + list(range(8, 15)):
    for _sq in range(90):
        _ZOBRIST_PIECE[_pi][_sq] = _zrng.getrandbits(64)
_ZOBRIST_SIDE = _zrng.getrandbits(64)
del _zrng, _pi, _sq


class SearchCancelled(Exception):
    pass


class SearchTimeout(Exception):
    pass


# ---------------------------------------------------------------------------
# 手工评估函数（叶子估值 / 搜索底噪）
# ---------------------------------------------------------------------------
def _horse_mobility(board: list[list[int]], r: int, c: int, side: int) -> int:
    """统计马在当前局面下的可走落点数，严格检查马腿是否被挡住。"""
    cnt = 0
    for dr, dc, ldr, ldc in E._KNIGHT_DELTAS:
        rr, cc = r + dr, c + dc
        if not (0 <= rr <= 9 and 0 <= cc <= 8):
            continue
        lr, lc = r + ldr, c + ldc
        if board[lr][lc] != 0:
            continue
        q = board[rr][cc]
        if q == 0 or (q > 0) != (side > 0):
            cnt += 1
    return cnt


def _elephant_mobility(board: list[list[int]], r: int, c: int, side: int) -> int:
    """统计象/相在当前局面下的可走落点数，严格检查象眼是否被塞住。"""
    cnt = 0
    for dr, dc in E._DIRS4_DIAG:
        rr, cc = r + 2 * dr, c + 2 * dc
        if not (0 <= rr <= 9 and 0 <= cc <= 8):
            continue
        if side == RED and rr < 5:
            continue
        if side == BLACK and rr > 4:
            continue
        if board[r + dr][c + dc] != 0:
            continue
        q = board[rr][cc]
        if q == 0 or (q > 0) != (side > 0):
            cnt += 1
    return cnt


def _piece_score(board: list[list[int]], r: int, c: int, p: int) -> int:
    t = abs(p)
    side = 1 if p > 0 else -1
    col_bonus = 4 - abs(c - 4)
    crossed = (r <= 4) if side == RED else (r >= 5)
    if t == E.PAWN:
        s = 100
        if side == RED:
            progress = 9 - r
            if r <= 4:
                s += 75 + (4 - r) * 8
                if 3 <= c <= 5:
                    s += 10
            else:
                s += max(0, progress - 3) * 3
            if r <= 2:
                s += 35
        else:
            progress = r
            if r >= 5:
                s += 75 + (r - 5) * 8
                if 3 <= c <= 5:
                    s += 10
            else:
                s += max(0, progress - 3) * 3
            if r >= 7:
                s += 35
        s += col_bonus * 6
        return s
    if t == E.HORSE:
        s = 400 + col_bonus * 9
        if 2 <= r <= 7:
            s += 14
        if crossed:
            s += 10
            if 3 <= c <= 5 and ((side == RED and r <= 3) or (side == BLACK and r >= 6)):
                s += 8
        # 机动性：蹩马腿会直接降低马的价值，让 AI 懂得避开/制造蹩马腿
        mob = _horse_mobility(board, r, c, side)
        s += mob * 8
        if mob == 0:
            s -= 50
        elif mob == 1:
            s -= 28
        elif mob == 2:
            s -= 10
        return s
    if t == E.CANNON:
        s = 450 + col_bonus * 5
        if c == 4:
            s += 10
        if crossed:
            s += 12
        return s
    if t == E.ROOK:
        s = 900 + col_bonus * 5
        own_pawn_on_file = any(board[rr][c] == side * E.PAWN for rr in range(10))
        if not own_pawn_on_file:
            s += 18
        if crossed:
            s += 14
        if c == 4:
            s += 8
        return s
    if t == E.ADVISOR:
        return 200
    if t == E.ELEPHANT:
        s = 200
        if (side == RED and r == 7) or (side == BLACK and r == 2):
            s += 6
        # 机动性：塞象眼会降低象/相的价值，让 AI 懂得保护象眼和堵塞对手象眼
        mob = _elephant_mobility(board, r, c, side)
        s += mob * 10
        if mob == 0:
            s -= 40
        elif mob == 1:
            s -= 15
        return s
    return 0


def static_eval(board: list[list[int]], side: int) -> int:
    """从轮到走棋一方视角评估局面（单位近似厘兵）。"""
    red_score = 0
    advisors = {RED: 0, BLACK: 0}
    elephants = {RED: 0, BLACK: 0}
    for r in range(10):
        row = board[r]
        for c in range(9):
            p = row[c]
            if p == 0:
                continue
            s = _piece_score(board, r, c, p)
            t = abs(p)
            if p > 0:
                red_score += s
                if t == E.ADVISOR:
                    advisors[RED] += 1
                elif t == E.ELEPHANT:
                    elephants[RED] += 1
            else:
                red_score -= s
                if t == E.ADVISOR:
                    advisors[BLACK] += 1
                elif t == E.ELEPHANT:
                    elephants[BLACK] += 1
    for s in (RED, BLACK):
        safety = advisors[s] * 14 + elephants[s] * 8
        safety -= (35 if advisors[s] == 0 else 0) + (22 if elephants[s] == 0 else 0)
        red_score += s * safety
    return int(red_score * side) + 6  # 转为行棋方视角，并给先手小加分


def hint_position_bias(board: list[list[int]], side: int, m: Move) -> int:
    """提示选着时的轻量位置分：只在同分好棋中偏向正常出子与当头炮，
    避免把“炮二退一”之类的着法随机出来；不参与正式搜索评估。"""
    fr, fc, tr, tc = m
    piece = abs(board[fr][fc])
    if piece == 0:
        return 0
    cap = board[tr][tc]
    fwd = (tr - fr) * (-1 if side == E.RED else 1)  # >0 表示向前推进
    home_row = 9 if side == E.RED else 0
    cannon_row = 7 if side == E.RED else 2
    bias = 4 - abs(tc - 4)
    if piece == E.PAWN:
        if fwd > 0:
            bias += 4
    elif piece == E.CANNON:
        if cap == 0 and fwd < 0:
            bias -= 10
        if fr == cannon_row and tc == 4:
            bias += 14  # 当头炮（炮二平五 / 炮八平五）
        if fwd > 0:
            bias += 1
    elif piece == E.HORSE:
        if fr == home_row and fwd > 0:
            bias += 6
        if fwd < 0:
            bias -= 6
        if tr == home_row:
            bias -= 4
    elif piece == E.ROOK:
        if fr == home_row and fwd >= 0:
            bias += 2
        if fwd < 0:
            bias -= 3
    elif piece in (E.ADVISOR, E.ELEPHANT, E.KING):
        if cap == 0:
            bias -= 3
    return bias


def _generate_captures(board: list[list[int]], side: int) -> list[Move]:
    """只生成吃子着法（不含吃将），供静态搜索使用，避免生成大量安静着法。"""
    moves: list[Move] = []
    append = moves.append
    for r in range(10):
        row = board[r]
        for c in range(9):
            p = row[c]
            if p == 0 or (p > 0) != (side == RED):
                continue
            t = abs(p)
            if t == E.ROOK:
                for dr, dc in E._DIRS4:
                    rr, cc = r + dr, c + dc
                    while 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if q:
                            if (q > 0) != (p > 0) and abs(q) != E.KING:
                                append((r, c, rr, cc))
                            break
                        rr += dr
                        cc += dc
            elif t == E.CANNON:
                for dr, dc in E._DIRS4:
                    rr, cc = r + dr, c + dc
                    jumped = False
                    while 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if not jumped:
                            if q:
                                jumped = True
                        elif q:
                            if (q > 0) != (p > 0) and abs(q) != E.KING:
                                append((r, c, rr, cc))
                            break
                        rr += dr
                        cc += dc
            elif t == E.HORSE:
                for dr, dc, ldr, ldc in E._KNIGHT_DELTAS:
                    rr, cc = r + dr, c + dc
                    if 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if q and (q > 0) != (p > 0) and abs(q) != E.KING:
                            lr, lc = r + ldr, c + ldc
                            if board[lr][lc] == 0:
                                append((r, c, rr, cc))
            elif t == E.ELEPHANT:
                for dr, dc in E._DIRS4_DIAG:
                    rr, cc = r + 2 * dr, c + 2 * dc
                    if 0 <= rr <= 9 and 0 <= cc <= 8:
                        if side == RED and rr < 5:
                            continue
                        if side == BLACK and rr > 4:
                            continue
                        q = board[rr][cc]
                        if (q and (q > 0) != (p > 0) and abs(q) != E.KING
                                and board[r + dr][c + dc] == 0):
                            append((r, c, rr, cc))
            elif t == E.ADVISOR:
                for dr, dc in E._DIRS4_DIAG:
                    rr, cc = r + dr, c + dc
                    if E.in_palace(rr, cc, side):
                        q = board[rr][cc]
                        if q and (q > 0) != (p > 0) and abs(q) != E.KING:
                            append((r, c, rr, cc))
            elif t == E.KING:
                for dr, dc in E._DIRS4:
                    rr, cc = r + dr, c + dc
                    if E.in_palace(rr, cc, side):
                        q = board[rr][cc]
                        if q and (q > 0) != (p > 0) and abs(q) != E.KING:
                            append((r, c, rr, cc))
            elif t == E.PAWN:
                dr = -1 if side == RED else 1
                targets = [(r + dr, c)]
                if (r <= 4) if side == RED else (r >= 5):
                    targets.append((r, c - 1))
                    targets.append((r, c + 1))
                for rr, cc in targets:
                    if 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if q and (q > 0) != (p > 0) and abs(q) != E.KING:
                            append((r, c, rr, cc))
    return moves


# ---------------------------------------------------------------------------
# 机器人
# ---------------------------------------------------------------------------
class ChessAI:
    """封装 PyTorch 模型的加载与推理；可被后台线程调用。"""

    def __init__(self, model_path: str | Path | None = None):
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL_PATH
        self.model = None
        self.torch = None
        self.device = "cpu"
        self.load_seconds: float | None = None
        self.load_error: str | None = None
        self.training_meta: dict = {}
        self._load_lock = threading.Lock()

    # -- 模型加载 ---------------------------------------------------------
    def load(self, force: bool = False) -> None:
        if self.model is not None and not force:
            return
        with self._load_lock:
            if self.model is not None and not force:
                return
            if not self.model_path.exists():
                self.load_error = f"未找到模型文件：{self.model_path}"
                raise FileNotFoundError(self.load_error)
            t0 = time.perf_counter()
            try:
                import torch
                from .model import load_model
                try:
                    torch.set_num_threads(max(1, min(4, os.cpu_count() or 2)))
                except Exception:
                    pass
                model, ckpt = load_model(self.model_path)
                model.eval()
                self.torch = torch
                self.model = model
                self.training_meta = {k: v for k, v in ckpt.items() if k not in ("state_dict", "config")}
                self.load_error = None
                self.load_seconds = time.perf_counter() - t0
            except Exception as exc:  # 让 GUI 能友好提示
                self.load_error = f"{type(exc).__name__}: {exc}"
                raise

    @property
    def is_loaded(self) -> bool:
        return self.model is not None

    # -- 网络推理 ---------------------------------------------------------
    def policy_value(self, board: list[list[int]], side: int) -> tuple:
        """返回 (logits[8100] numpy, value_side float)；模型原生输出红方视角估值，这里转为行棋方视角。"""
        from .model import encode_board
        torch = self.torch
        x = torch.from_numpy(encode_board(board, side)).unsqueeze(0)
        with torch.inference_mode():
            logits, value_red = self.model(x)
        value_side = float(value_red[0].item()) * (1.0 if side == RED else -1.0)
        return logits[0].cpu().numpy(), value_side

    def _net_value(self, board: list[list[int]], side: int) -> float:
        """单局面网络估值（从 side 视角，[-1,1]）。"""
        from .model import encode_board
        torch = self.torch
        x = torch.from_numpy(encode_board(board, side)).unsqueeze(0)
        with torch.inference_mode():
            _, value_red = self.model(x)
        return float(value_red[0].item()) * (1.0 if side == RED else -1.0)

    # -- 对外接口 ---------------------------------------------------------
    def choose_move(
        self,
        board: list[list[int]],
        side: int,
        difficulty: str = "medium",
        time_limit: float | None = None,
        cancel_event: threading.Event | None = None,
        seed: int | None = None,
        position_counts: dict | None = None,
        check_streak: int = 0,
        hint_random: bool = False,
    ) -> tuple[Optional[Move], dict]:
        """为 side 选择一步棋；返回 (move, info)。无线程/Tk 依赖。

        position_counts / check_streak 由界面传入历史局面计数与当前方连续无吃子将军次数，
        用于防止“玩家一直跑、AI 一直杀”的长将/重复循环。
        """
        if difficulty not in DIFFICULTIES:
            raise ValueError(f"未知难度：{difficulty}")
        cfg = DIFFICULTIES[difficulty]
        t_start = time.perf_counter()
        b = E.clone_board(board)
        info: dict = {
            "difficulty": difficulty, "used_net": False, "depth": 0, "nodes": 0,
            "net_evals": 0, "time": 0.0, "score": 0, "policy_top": [], "error": None,
            "prediction": None,
        }
        rng = random.Random(seed if seed is not None else random.randrange(1 << 30))

        legal = E.generate_legal_moves(b, side)
        if not legal:
            info["time"] = time.perf_counter() - t_start
            return None, info

        # 调用前已被取消（例如界面刚点了悔棋/重开）：立即返回，不做网络推理
        if cancel_event is not None and cancel_event.is_set():
            info.update(time=time.perf_counter() - t_start, cancelled=True)
            return None, info

        # 立即成杀/困毙的棋任何难度都会下
        for m in legal:
            cap = E.make_move(b, m)
            over = not E.generate_legal_moves(b, -side)
            E.unmake_move(b, m, cap)
            if over:
                info.update(depth=1, time=time.perf_counter() - t_start, score=MATE - 1)
                return m, info

        logits = None
        value = 0.0
        try:
            self.load()
            logits, value = self.policy_value(b, side)
            info["used_net"] = True
        except Exception as exc:
            info["error"] = str(exc)

        # 网络推理期间用户可能已经悔棋/重开，搜索开始前再确认一次
        if cancel_event is not None and cancel_event.is_set():
            info.update(time=time.perf_counter() - t_start, cancelled=True)
            return None, info

        # 防死循环：避免重复回到已出现局面，连续将军过多时优先变招
        loop_penalties = self._anti_loop_penalties(
            b, side, legal, position_counts, int(check_streak or 0))
        self._root_penalties = loop_penalties

        if logits is not None:
            from .model import legal_move_indices
            import numpy as np
            idx = legal_move_indices(legal, side)
            z = logits[idx].astype(np.float64)
            if loop_penalties:
                for i, m in enumerate(legal):
                    z[i] -= loop_penalties.get(m, 0) / 100.0
            z = z - z.max()
            log_p = z - np.log(np.exp(z).sum())
            probs = np.exp(log_p)
            order = sorted(range(len(legal)), key=lambda i: -float(log_p[i]))
            info["policy_top"] = [
                {
                    "move": legal[i],
                    "notation": E.move_to_chinese(b, legal[i], side),
                    "prob": round(float(probs[i]), 3),
                }
                for i in order[:3]
            ]
            root_rank = {m: float(log_p[i]) for i, m in enumerate(legal)}
        else:
            probs = None
            root_rank = {m: 0.0 for m in legal}

        # ---------- 入门：轻量一层评估 + 防白送子，带一点随机性 ----------
        if difficulty == "easy":
            scored: list[tuple[float, Move]] = []
            for i, m in enumerate(legal):
                cap = E.make_move(b, m)
                # 走完后轮到对方，static_eval 从对方视角给分，取负转成己方视角
                base = -static_eval(b, -side)
                # 只检查对手下一步的立即吃子，并考虑我方立即吃回，
                # 避免入门 AI 白送子或做“吃一个、送一个”的亏换
                worst = base
                for om in E.generate_legal_moves(b, -side):
                    target = b[om[2]][om[3]]
                    if target == 0:
                        continue
                    c2 = E.make_move(b, om)
                    val = static_eval(b, side)
                    # 我方在同一落点立即吃回（反吃），避免把别处的收益误算成补偿
                    best_reply = val
                    for rm in E.generate_legal_moves(b, side):
                        if rm[2] != om[2] or rm[3] != om[3]:
                            continue
                        if b[rm[2]][rm[3]] == 0:
                            continue
                        c3 = E.make_move(b, rm)
                        rv = static_eval(b, side)
                        E.unmake_move(b, rm, c3)
                        if rv > best_reply:
                            best_reply = rv
                    E.unmake_move(b, om, c2)
                    if best_reply < worst:
                        worst = best_reply
                E.unmake_move(b, m, cap)
                # 以双方最理性吃子交换后的最坏局面评分为主
                score = float(worst)
                if probs is not None:
                    score += max(-3.0, min(1.0, float(log_p[i]))) * 5.0
                score -= float(loop_penalties.get(m, 0))
                score += rng.random() * 5.0
                scored.append((score, m))
            scored.sort(key=lambda x: -x[0])
            k = min(4, len(scored))
            weights = [8, 5, 3, 1][:k]
            r = rng.random() * sum(weights)
            acc = 0.0
            m = scored[0][1]
            for (sc, mv), w in zip(scored[:k], weights):
                acc += w
                if r <= acc:
                    m = mv
                    break
            info.update(time=time.perf_counter() - t_start, score=int(value * 600), value=round(value, 3))
            return m, info

        # ---------- 进阶 / 大师 / 顶级：α-β 搜索 ----------
        is_deep = difficulty in ("hard", "top")
        max_depth = int(cfg["depth"])
        limit = float(cfg["time"] if time_limit is None else time_limit)
        if difficulty == "medium":
            limit = min(limit, 2.0)
        # 大师/顶级预留最后一点时间用于“预判玩家下一手”，避免搜索把时间耗尽；
        # 搜索因超时被异常中断时棋盘副本可能来不及回退，因此预测使用单独的干净副本
        reserve = 0.25 if difficulty == "top" else (0.15 if difficulty == "hard" else 0.0)
        search_deadline = t_start + max(0.15, limit - reserve)
        prediction_board = E.clone_board(b) if is_deep else None
        self._init_search(b, side, logits, root_rank, diff=difficulty,
                          deadline=search_deadline, cancel_event=cancel_event, value=value)
        self._last_root_scores = {}

        ordered = sorted(legal, key=lambda m: -self._root_order(b, m, side))
        best_move = ordered[0]
        best_score = -INF
        completed_depth = 0
        prediction = None
        try:
            for d in range(1, max_depth + 1):
                m, sc = self._search_root(b, side, d, ordered, best_move)
                best_move, best_score = m, sc
                completed_depth = d
                # 把上一层最佳提到最前，并保持其余按根排序
                ordered = [m] + [x for x in ordered if x != m]
                if abs(sc) > MATE - 200:  # 已找到必胜/必败杀棋，不必再深挖
                    break
                if time.perf_counter() > self._deadline:
                    break
        except SearchTimeout:
            pass
        except SearchCancelled:
            info.update(time=time.perf_counter() - t_start, depth=completed_depth,
                        nodes=self._nodes, net_evals=self._net_evals,
                        score=int(best_score), cancelled=True)
            return None, info

        # 提示随机性：用“搜索评分 + 策略先验”一起排序，避免同分时随机到
        # 没有意义的后退着法（例如开局炮二退一）；只在评分最接近的前几个
        # 好着法里按分数权重抽一个，随机性小，而且重复点提示会有变化。
        if (hint_random and is_deep and completed_depth > 0
                and abs(best_score) <= MATE - 500 and self._last_root_scores):
            penalties = getattr(self, "_root_penalties", {}) or {}
            hint_board = prediction_board if prediction_board is not None else board
            ranked = []
            for m, raw in self._last_root_scores.items():
                adj = raw - float(penalties.get(m, 0))
                # 策略先验 + 轻量位置分只用于接近评分时的次序参考，
                # 保证开局优先给当头炮等正常出子，不压过明显战术分差
                lp = max(-8.0, min(0.0, float(root_rank.get(m, 0.0))))
                pos = hint_position_bias(hint_board, side, m)
                ranked.append((adj + pos + lp * 6.0, adj, m))
            ranked.sort(key=lambda x: -x[0])
            best_hint = ranked[0][0]
            pool = [x for x in ranked[:4] if x[0] >= best_hint - 6.0]
            if pool:
                weights = [math.exp((x[0] - best_hint) / 2.5) for x in pool]
                # 同一局面连续点“提示”时，降低上一次推荐着法的权重，
                # 让多次提示尽量给出不同的好棋，而不是机械重复同一步。
                last_hint = getattr(self, "_last_hint_move", None)
                if len(pool) > 1 and last_hint is not None:
                    for i, x in enumerate(pool):
                        if x[2] == last_hint:
                            weights[i] *= 0.02
                r = rng.random() * sum(weights)
                acc = 0.0
                chosen = pool[0]
                for x, w in zip(pool, weights):
                    acc += w
                    if r <= acc:
                        chosen = x
                        break
                best_move = chosen[2]
                best_score = int(round(chosen[1]))
                self._last_hint_move = chosen[2]

        if is_deep and completed_depth > 0 and abs(best_score) <= MATE - 500:
            best_move, best_score, prediction = self._apply_opponent_prediction(
                prediction_board, side, best_move, best_score, t_start + limit, cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                info.update(time=time.perf_counter() - t_start, depth=completed_depth,
                            nodes=self._nodes, net_evals=self._net_evals,
                            score=int(best_score), cancelled=True)
                return None, info

        # 顶级零漏招兜底：若最终选着会让对手立刻一步杀，改走评分最高的安全着法。
        if (difficulty == "top" and completed_depth > 0
                and abs(best_score) <= MATE - 500
                and _move_allows_mate_in_one(board, side, best_move)):
            raw_scores = dict(getattr(self, "_last_root_scores", {}) or {})
            candidates = sorted(raw_scores.items(), key=lambda kv: -float(kv[1]))
            candidates += [(m, raw_scores.get(m, best_score)) for m in legal]
            for cand, cand_score in candidates:
                if cand == best_move:
                    continue
                if not _move_allows_mate_in_one(board, side, cand):
                    best_move = cand
                    best_score = int(round(float(cand_score)))
                    break

        top_moves = []
        try:
            raw_scores = dict(getattr(self, "_last_root_scores", {}) or {})
            best_sc = float(raw_scores.get(best_move, best_score))
            items = sorted(raw_scores.items(), key=lambda kv: -float(kv[1]))
            ordered = [best_move] + [m for m, _ in items if m != best_move]
            seen = set()
            for m in ordered:
                tm = tuple(int(x) for x in m)
                if tm in seen:
                    continue
                seen.add(tm)
                sc = float(raw_scores.get(tm, raw_scores.get(m, best_sc)))
                top_moves.append((tm, int(round(sc))))
                if len(top_moves) >= 8:
                    break
        except Exception:
            top_moves = []
        if not top_moves:
            top_moves = [(tuple(int(x) for x in best_move), int(round(float(best_score))))]
        info.update(
            depth=completed_depth, nodes=self._nodes, net_evals=self._net_evals,
            time=time.perf_counter() - t_start, score=int(best_score),
            value=round(value, 3), prediction=prediction, top_moves=top_moves,
        )
        return best_move, info

    # -- 防死循环：重复局面与长将惩罚 ------------------------------------
    def _anti_loop_penalties(
        self,
        board: list[list[int]],
        side: int,
        legal: list[Move],
        position_counts: dict | None,
        check_streak: int,
    ) -> dict[Move, int]:
        """给会回到旧局面或继续无意义长将的根着法加惩罚（单位：厘兵）。"""
        if not position_counts and check_streak < 2:
            return {}
        penalties: dict[Move, int] = {}
        for m in legal:
            fr, fc, tr, tc = m
            captured = board[tr][tc]
            cap = E.make_move(board, m)
            try:
                gives_check = E.in_check(board, -side)
                key = E.position_key(board, -side)
                seen = (position_counts or {}).get(key, 0)
                check_loop = gives_check and not captured and check_streak >= 2
                if seen < 1 and not check_loop:
                    continue
                # 能将死/困毙对方的着法不惩罚，避免错过绝杀
                if not E.generate_legal_moves(board, -side):
                    continue
                penalty = 0
                if seen >= 1:
                    penalty += 350 if seen == 1 else 600
                if check_loop:
                    penalty += 650 + (check_streak - 2) * 350
                if penalty:
                    penalties[m] = penalty
            finally:
                E.unmake_move(board, m, cap)
        return penalties

    # -- 搜索实现 ---------------------------------------------------------
    def _init_search(self, board, side, logits, root_rank, diff, deadline, cancel_event, value):
        self._side = side
        self._logits = logits
        self._root_rank = root_rank
        self._diff = diff
        self._deadline = deadline
        self._cancel_event = cancel_event
        self._nodes = 0
        self._net_evals = 0
        self._cache: dict[tuple, float] = {}
        # 大师档把时间用在更深的 α-β 搜索上：叶子估值改用增强的静态评估，
        # 网络只负责根节点策略排序与内部预判，避免每个叶子做一次昂贵的卷积推理。
        self._net_cap = 80 if diff == "medium" else 0
        self._qdepth = 2 if diff == "medium" else (6 if diff == "top" else 4)
        self._tt: dict[int, tuple[int, int, int, Optional[Move]]] = {}
        self._tt_limit = 160_000
        self._killers: list[list[Optional[Move]]] = [[None, None] for _ in range(64)]
        self._history: dict[int, int] = {}
        self._root_key = self._hash_board(board, side)
        self._next_tick = 0

    @staticmethod
    def _hash_board(board: list[list[int]], side: int) -> int:
        h = _ZOBRIST_SIDE if side == BLACK else 0
        zp = _ZOBRIST_PIECE
        sq = 0
        for row in board:
            for p in row:
                if p:
                    h ^= zp[p + 7][sq]
                sq += 1
        return h

    @staticmethod
    def _next_key(board: list[list[int]], m: Move, key: int) -> int:
        fr, fc, tr, tc = m
        mover = board[fr][fc]
        cap = board[tr][tc]
        k = (key ^ _ZOBRIST_PIECE[mover + 7][fr * 9 + fc]
             ^ _ZOBRIST_PIECE[mover + 7][tr * 9 + tc])
        if cap:
            k ^= _ZOBRIST_PIECE[cap + 7][tr * 9 + tc]
        return k ^ _ZOBRIST_SIDE

    def _tick(self) -> None:
        self._nodes += 1
        if self._nodes >= self._next_tick:
            self._next_tick = self._nodes + 64
            if self._cancel_event is not None and self._cancel_event.is_set():
                raise SearchCancelled()
            if time.perf_counter() >= self._deadline:
                raise SearchTimeout()

    def _root_order(self, board: list[list[int]], m: Move, side: int) -> float:
        fr, fc, tr, tc = m
        pri = self._root_rank.get(m, 0.0)
        cap = board[tr][tc]
        if cap:
            pri += 0.35 + min(PIECE_VALUE[abs(cap)], 900) / 2600.0
            # 用被吃价值减己方损失做微调
            pri += (PIECE_VALUE[abs(cap)] - PIECE_VALUE[abs(board[fr][fc])]) / 5000.0
        elif tr < fr if side == RED else tr > fr:
            pri += 0.05
        return pri

    @staticmethod
    def _move_order(board: list[list[int]], m: Move) -> int:
        fr, fc, tr, tc = m
        cap = board[tr][tc]
        mover = abs(board[fr][fc])
        if cap:
            return 10_000 + PIECE_VALUE[abs(cap)] * 12 - PIECE_VALUE[mover]
        # 轻量位置分：车炮占中、兵过河
        center = 4 - abs(tc - 4)
        return center * 2 + (20 if mover == E.PAWN else 0)

    def _order_moves(self, board: list[list[int]], moves: list[Move], ply: int,
                     tt_move: Optional[Move] = None) -> list[Move]:
        if ply < len(self._killers):
            k1, k2 = self._killers[ply]
        else:
            k1 = k2 = None
        pv = PIECE_VALUE
        hist = self._history
        scored: list[tuple[int, Move]] = []
        for m in moves:
            if m == tt_move:
                sc = 1_000_000
            else:
                fr, fc, tr, tc = m
                cap = board[tr][tc]
                if cap:
                    sc = 100_000 + pv[abs(cap)] * 16 - pv[abs(board[fr][fc])]
                elif m == k1:
                    sc = 90_000
                elif m == k2:
                    sc = 80_000
                else:
                    sc = hist.get((fr * 9 + fc) * 90 + tr * 9 + tc, 0)
                    sc += (4 - abs(tc - 4)) * 2
                    if abs(board[fr][fc]) == E.PAWN:
                        sc += 12
            scored.append((sc, m))
        scored.sort(key=lambda x: -x[0])
        return [m for _, m in scored]

    def _record_cutoff(self, m: Move, ply: int, depth: int) -> None:
        if ply < len(self._killers):
            killers = self._killers[ply]
            if killers[0] != m:
                killers[1] = killers[0]
                killers[0] = m
        key = (m[0] * 9 + m[1]) * 90 + m[2] * 9 + m[3]
        value = self._history.get(key, 0) + depth * depth * 8
        self._history[key] = 20_000 if value > 20_000 else value

    def _leaf_eval(self, board: list[list[int]], side: int, ply: int) -> int:
        s = static_eval(board, side)
        if self._logits is None or self._net_evals >= self._net_cap:
            return s
        key = (side, bytes(v + 7 for row in board for v in row))
        cached = self._cache.get(key)
        if cached is not None:
            net_cp = cached
        else:
            try:
                v = self._net_value(board, side)
            except Exception:
                self._net_cap = 0
                return s
            net_cp = v * 560.0
            self._net_evals += 1
            if len(self._cache) < 6000:
                self._cache[key] = net_cp
        return int(0.22 * net_cp + 0.78 * s)

    def _quiesce(self, board, side, alpha: int, beta: int, ply: int, qleft: int, key: int) -> int:
        self._tick()
        checked = E.in_check(board, side)
        if checked:
            moves = E.generate_legal_moves(board, side)
            if not moves:
                return -MATE + ply
            if ply > 28:
                return self._leaf_eval(board, side, ply)
            moves.sort(key=lambda m: -self._move_order(board, m))
            best = -INF
            for m in moves:
                child_key = self._next_key(board, m, key)
                cap = E.make_move(board, m)
                sc = -self._quiesce(board, -side, -beta, -alpha, ply + 1, max(0, qleft - 1), child_key)
                E.unmake_move(board, m, cap)
                if sc > best:
                    best = sc
                if sc > alpha:
                    alpha = sc
                if alpha >= beta:
                    break
            return best

        stand = self._leaf_eval(board, side, ply)
        if qleft <= 0 or stand >= beta:
            return stand
        if stand > alpha:
            alpha = stand

        # 只扩展吃子；按 MVV-LVA 排序
        caps: list[tuple[int, Move, int]] = []
        pv = PIECE_VALUE
        for m in _generate_captures(board, side):
            fr, fc, tr, tc = m
            target = board[tr][tc]
            if target == 0:
                continue
            caps.append((pv[abs(target)] * 16 - pv[abs(board[fr][fc])], m, target))
        caps.sort(key=lambda x: -x[0])
        for _, m, captured in caps[:14]:
            fr, fc, tr, tc = m
            mover = board[fr][fc]
            child_key = self._next_key(board, m, key)
            board[fr][fc] = 0
            board[tr][tc] = mover
            if E.in_check(board, side):
                board[fr][fc] = mover
                board[tr][tc] = captured
                continue
            sc = -self._quiesce(board, -side, -beta, -alpha, ply + 1, qleft - 1, child_key)
            board[fr][fc] = mover
            board[tr][tc] = captured
            if sc >= beta:
                return sc
            if sc > alpha:
                alpha = sc
        return alpha

    def _negamax(self, board, side, depth: int, alpha: int, beta: int, ply: int, key: int) -> int:
        self._tick()
        if depth <= 0:
            return self._quiesce(board, side, alpha, beta, ply, self._qdepth, key)

        orig_alpha, orig_beta = alpha, beta
        tt_move = None
        entry = self._tt.get(key)
        if entry is not None:
            e_depth, e_score, e_flag, e_move = entry
            tt_move = e_move
            if e_depth >= depth and abs(e_score) < MATE - 1000:
                if e_flag == 0:
                    return e_score
                if e_flag == 1 and e_score >= beta:
                    return e_score
                if e_flag == 2 and e_score <= alpha:
                    return e_score

        moves = E.generate_legal_moves(board, side)
        if not moves:
            return -MATE + ply
        moves = self._order_moves(board, moves, ply, tt_move)
        best = -INF
        best_move = moves[0]
        use_lmr = depth >= 3
        for i, m in enumerate(moves):
            fr, fc, tr, tc = m
            is_quiet = board[tr][tc] == 0
            child_key = self._next_key(board, m, key)
            cap = E.make_move(board, m)
            if i == 0:
                sc = -self._negamax(board, -side, depth - 1, -beta, -alpha, ply + 1, child_key)
            else:
                # Late Move Reduction + PVS：后段安静着法先做窄窗浅搜，发现可能更优再全深度复核
                reduce = 0
                if use_lmr and is_quiet and i >= 3:
                    reduce = 1
                    if depth >= 4 and i >= 10:
                        reduce = 2
                sc = -self._negamax(board, -side, depth - 1 - reduce, -alpha - 1, -alpha, ply + 1, child_key)
                if sc > alpha and (reduce or sc < beta):
                    sc = -self._negamax(board, -side, depth - 1, -beta, -alpha, ply + 1, child_key)
            E.unmake_move(board, m, cap)
            if sc > best:
                best = sc
                best_move = m
            if sc > alpha:
                alpha = sc
            if alpha >= beta:
                if is_quiet:
                    self._record_cutoff(m, ply, depth)
                break

        if abs(best) < MATE - 1000 and len(self._tt) < self._tt_limit:
            if best <= orig_alpha:
                flag = 2  # upper bound
            elif best >= orig_beta:
                flag = 1  # lower bound
            else:
                flag = 0  # exact
            self._tt[key] = (depth, best, flag, best_move)
        return best

    def _search_root(self, board, side, depth: int, ordered: list[Move], fallback: Move) -> tuple[Move, int]:
        self._tick()
        alpha_adj = -INF  # 防循环惩罚后的“调整分”下界；每个根着法惩罚不同，换回原始分再开窗口
        best_move = fallback
        best_score = -INF
        best_adjusted = -INF
        root_scores: dict[Move, int] = {}
        penalties = getattr(self, "_root_penalties", {}) or {}
        root_key = self._root_key
        for m in ordered:
            penalty = penalties.get(m, 0)
            threshold = alpha_adj + penalty
            child_beta = INF if threshold <= -INF else -threshold
            child_key = self._next_key(board, m, root_key)
            cap = E.make_move(board, m)
            sc = -self._negamax(board, -side, depth - 1, -INF, child_beta, 1, child_key)
            E.unmake_move(board, m, cap)
            root_scores[m] = sc
            adjusted = sc - penalty
            if adjusted > best_adjusted:
                best_adjusted = adjusted
                best_score = sc
                best_move = m
            if adjusted > alpha_adj:
                alpha_adj = adjusted
        self._last_root_scores = root_scores
        return best_move, best_score

    # -- 大师专属：预判玩家下一手落点 ------------------------------------
    def _predict_reply(self, board: list[list[int]], ai_side: int,
                       deadline: float | None = None) -> tuple[Optional[Move], float]:
        """预测玩家在 board 上最可能走的一步，返回 (着法, 估计概率)。

        先看玩家有没有一步将死/困毙；否则用策略网络 log 概率加“吃大子、将军、
        应将优先”等实战倾向打分，取最高分着法。时间不够时跳过网络推理，直接用启发式。
        """
        import numpy as np
        opp = -ai_side
        legal = E.generate_legal_moves(board, opp)
        if not legal:
            return None, 1.0
        # 先找出所有将军着法；只有将军/困毙才可能是一步绝杀，避免对每个着法都生成应手
        gives_check: dict[Move, bool] = {}
        for m in legal:
            cap = E.make_move(board, m)
            gc = E.in_check(board, ai_side)
            gives_check[m] = gc
            mate_now = gc and not E.generate_legal_moves(board, ai_side)
            E.unmake_move(board, m, cap)
            if mate_now:
                return m, 1.0

        logp = {m: 0.0 for m in legal}
        logits = None
        time_enough = deadline is None or time.perf_counter() < deadline - 0.08
        try:
            if time_enough and self.torch is not None and self.model is not None:
                logits, _ = self.policy_value(board, opp)
        except Exception:
            logits = None
        if logits is not None:
            from .model import legal_move_indices
            idx = legal_move_indices(legal, opp)
            z = logits[idx].astype(np.float64)
            z = z - z.max()
            logp_arr = z - float(np.log(np.exp(z).sum()))
            for i, m in enumerate(legal):
                logp[m] = float(logp_arr[i])

        checked = E.in_check(board, opp)
        scores: dict[Move, float] = {}
        for m in legal:
            fr, fc, tr, tc = m
            pri = logp[m]
            cap = board[tr][tc]
            mover = board[fr][fc]
            if cap:
                pri += 0.55 + min(PIECE_VALUE[abs(cap)], 900) / 1800.0
                pri -= PIECE_VALUE[abs(mover)] / 6000.0
            if gives_check[m]:
                pri += 0.30
            if checked:
                pri += 0.12
            if abs(mover) == E.PAWN and (tr <= 4 if opp == RED else tr >= 5):
                pri += 0.04
            scores[m] = pri

        best = max(legal, key=lambda m: scores[m])
        mx = max(scores.values())
        exps = {m: math.exp((s - mx) / 0.7) for m, s in scores.items()}
        total = sum(exps.values()) or 1.0
        return best, exps[best] / total

    def _apply_opponent_prediction(
        self,
        board: list[list[int]],
        side: int,
        best_move: Move,
        best_score: int,
        deadline: float,
        cancel_event: threading.Event | None,
    ) -> tuple[Move, int, Optional[dict]]:
        """为已经由极小极大搜索选出的最佳着法计算玩家最可能的应手。

        预判只在内部记录，不再用启发式猜测覆盖搜索结论，避免“猜错玩家应手”
        反而放弃更稳妥的棋。返回的着法始终与传入的 best_move 一致。
        """
        cap = E.make_move(board, best_move)
        try:
            reply, prob = self._predict_reply(board, side, deadline=deadline)
        finally:
            E.unmake_move(board, best_move, cap)

        if reply is None:
            pred_score = MATE - 2
        else:
            cap = E.make_move(board, best_move)
            try:
                cap2 = E.make_move(board, reply)
                try:
                    if E.game_status(board, side) is not None:
                        pred_score = -(MATE - 2)
                    else:
                        pred_score = self._leaf_eval(board, side, 2)
                finally:
                    E.unmake_move(board, reply, cap2)
            finally:
                E.unmake_move(board, best_move, cap)

        prediction: dict = {
            "move": reply,
            "notation": "",
            "prob": round(float(prob), 3),
            "player_side": -side,
            "after_move": best_move,
            "expected_score": int(pred_score),
        }
        if reply is not None:
            cap = E.make_move(board, best_move)
            try:
                prediction["notation"] = E.move_to_chinese(board, reply, -side)
            finally:
                E.unmake_move(board, best_move, cap)
        return best_move, best_score, prediction


# 兼容旧命名
XiangqiAI = ChessAI