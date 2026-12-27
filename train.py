"""生成自对弈棋谱并训练 PyTorch 象棋策略-价值网络。

用法：
    python train.py --games 28 --epochs 10
输出：
    model/xiangqi_net.pt          # 网络权重 + 训练元数据
    model/training_history.json   # 每轮损失与验证指标

数据来源：内置 α-β 教师引擎自对弈产生的局面，标签为教师着法（策略）
与最终胜负/局面评估混合目标（估值），再加左右镜像增强。
"""
from __future__ import annotations

import argparse
import json
import random
import time
from datetime import date
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from xiangqi import engine as E
from xiangqi.ai import MATE, INF, PIECE_VALUE, static_eval
from xiangqi.engine import BLACK, RED
from xiangqi.model import (
    ACTION_SIZE, XiangqiNet, encode_board, legal_move_indices, move_index, save_checkpoint,
)

ROOT = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# 教师引擎（快速 α-β）
# ---------------------------------------------------------------------------
def _order_moves(board, moves):
    def key(m):
        fr, fc, tr, tc = m
        cap = board[tr][tc]
        if cap:
            return PIECE_VALUE[abs(cap)] * 12 - PIECE_VALUE[abs(board[fr][fc])]
        return (4 - abs(tc - 4)) * 2 + (15 if abs(board[fr][fc]) == E.PAWN else 0)
    return sorted(moves, key=key, reverse=True)


def _teacher_quiesce(board, side, alpha, beta, ply, qleft):
    """吃子延伸：避免教师把“能立即吃回的子”误判为净赚。"""
    checked = E.in_check(board, side)
    if checked:
        moves = E.generate_legal_moves(board, side)
        if not moves:
            return -MATE + ply
        if ply > 24:
            return static_eval(board, side)
        moves = _order_moves(board, moves)
        best = -INF
        for m in moves:
            cap = E.make_move(board, m)
            sc = -_teacher_quiesce(board, -side, -beta, -alpha, ply + 1, max(0, qleft - 1))
            E.unmake_move(board, m, cap)
            if sc > best:
                best = sc
            if sc > alpha:
                alpha = sc
            if alpha >= beta:
                break
        return best
    stand = static_eval(board, side)
    if qleft <= 0 or stand >= beta:
        return stand
    if stand > alpha:
        alpha = stand
    caps = []
    for m in E.generate_pseudo_moves(board, side):
        fr, fc, tr, tc = m
        target = board[tr][tc]
        if target == 0 or abs(target) == E.KING:
            continue
        caps.append((PIECE_VALUE[abs(target)] * 12 - PIECE_VALUE[abs(board[fr][fc])], m, target))
    caps.sort(key=lambda x: -x[0])
    for _, m, captured in caps[:10]:
        fr, fc, tr, tc = m
        mover = board[fr][fc]
        board[fr][fc] = 0
        board[tr][tc] = mover
        if E.in_check(board, side):
            board[fr][fc] = mover
            board[tr][tc] = captured
            continue
        sc = -_teacher_quiesce(board, -side, -beta, -alpha, ply + 1, qleft - 1)
        board[fr][fc] = mover
        board[tr][tc] = captured
        if sc >= beta:
            return sc
        if sc > alpha:
            alpha = sc
    return alpha


def _teacher_negamax(board, side, depth, alpha, beta, ply):
    if depth <= 0:
        return _teacher_quiesce(board, side, alpha, beta, ply, 3)
    moves = E.generate_legal_moves(board, side)
    if not moves:
        return -MATE + ply
    moves = _order_moves(board, moves)
    best = -INF
    for m in moves:
        cap = E.make_move(board, m)
        sc = -_teacher_negamax(board, -side, depth - 1, -beta, -alpha, ply + 1)
        E.unmake_move(board, m, cap)
        if sc > best:
            best = sc
        if sc > alpha:
            alpha = sc
        if alpha >= beta:
            break
    return best


def teacher_root_scores(board, side, depth=2, shortlist_size=12):
    """返回 [(move, score)]，score 从 side 视角。

    先用一步静态评估粗筛出 shortlist_size 个候选（并保留所有吃子），
    再对候选做完整 α-β + 吃子延伸搜索，兼顾数据质量与生成速度。
    """
    legal = E.generate_legal_moves(board, side)
    quick = []
    for m in legal:
        fr, fc, tr, tc = m
        is_cap = board[tr][tc] != 0
        cap = E.make_move(board, m)
        q = -static_eval(board, -side)  # 走完后的静态分（转回 side 视角）
        E.unmake_move(board, m, cap)
        if is_cap:
            q += 60  # 粗筛阶段给吃子一点加权，避免漏掉战术着
        quick.append((q, m))
    quick.sort(key=lambda x: -x[0])
    shortlist = [m for _, m in quick[:shortlist_size]]
    # 若有吃子没进前 shortlist，再补少量（最多 4 个）
    extra = [m for _, m in quick[shortlist_size:] if board[m[2]][m[3]] != 0][:4]
    shortlist.extend(extra)
    scored = []
    for m in shortlist:
        cap = E.make_move(board, m)
        if depth <= 1:
            sc = -_teacher_quiesce(board, -side, -INF, INF, 1, 2)
        else:
            sc = -_teacher_negamax(board, -side, depth - 1, -INF, INF, 1)
        E.unmake_move(board, m, cap)
        scored.append((m, sc))
    scored.sort(key=lambda x: -x[1])
    return scored


def choose_teacher_move(board, side, rng, ply, depth=2):
    scored = teacher_root_scores(board, side, depth)
    if not scored:
        return None, scored
    if abs(scored[0][1]) > MATE - 200 or len(scored) == 1:
        return scored[0][0], scored
    top_k = 5 if ply < 6 else 3
    cand = scored[:top_k]
    temp = 95.0 if ply < 8 else 38.0
    best = cand[0][1]
    weights = np.array([np.exp((sc - best) / temp) for _, sc in cand], dtype=np.float64)
    weights /= weights.sum()
    r = rng.random()
    acc = 0.0
    pick = len(cand) - 1
    for i, w in enumerate(weights):
        acc += float(w)
        if r <= acc:
            pick = i
            break
    return cand[pick][0], scored


# ---------------------------------------------------------------------------
# 自对弈数据生成
# ---------------------------------------------------------------------------
def generate_games(num_games: int, seed: int = 20261219, max_plies: int = 96, depth: int = 2):
    rng = random.Random(seed)
    games = []
    t0 = time.perf_counter()
    for g in range(num_games):
        board = E.initial_board()
        side = RED
        history = []
        seen = {E.position_key(board, side): 1}
        no_capture = 0
        winner = 0
        reason = "max_plies"
        for ply in range(max_plies):
            moves = E.generate_legal_moves(board, side)
            if not moves:
                winner = -side
                reason = "mate" if E.in_check(board, side) else "stalemate"
                break
            planes = encode_board(board, side)
            mask = np.zeros(ACTION_SIZE, dtype=bool)
            mask[legal_move_indices(moves, side)] = True
            move, _scored = choose_teacher_move(board, side, rng, ply, depth=depth)
            action = move_index(move, side)
            history.append((planes, mask, action, side, static_eval(board, RED)))
            captured = E.make_move(board, move)
            no_capture = 0 if captured else no_capture + 1
            side = -side
            key = E.position_key(board, side)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] >= 3:
                winner, reason = 0, "repetition"
                break
            if no_capture >= 80:
                ev = static_eval(board, RED)
                winner = RED if ev > 120 else (BLACK if ev < -120 else 0)
                reason = "no_progress_adjudication"
                break
        else:
            ev = static_eval(board, RED)
            winner = RED if ev > 120 else (BLACK if ev < -120 else 0)
            reason = "max_plies_adjudication"

        # 若 history 为空（极少见），跳过
        if not history:
            continue
        X = np.stack([h[0] for h in history]).astype(np.float16)
        M = np.stack([h[1] for h in history])
        A = np.array([h[2] for h in history], dtype=np.int64)
        static_red = np.array([h[4] for h in history], dtype=np.float32)
        # 估值目标统一用红方视角：35% 终局胜负 + 65% 静态评估（tanh 压缩），
        # 教师对局红胜率很高，若胜负权重过大，网络会退化为常数；以静态评估为主可学到真实的大小关系。
        z_red = 0.0 if winner == 0 else (1.0 if winner == RED else -1.0)
        V = (0.35 * z_red + 0.65 * np.tanh(static_red / 350.0)).astype(np.float32)
        games.append({"X": X, "M": M, "A": A, "V": V, "winner": winner, "reason": reason,
                      "plies": len(history)})
        print(f"  对局 {g + 1:02d}/{num_games}: {len(history):3d} 步, "
              f"{'红胜' if winner == RED else ('黑胜' if winner == BLACK else '和棋')} ({reason}), "
              f"累计 {time.perf_counter() - t0:.1f}s", flush=True)
    return games


# ---------------------------------------------------------------------------
# 数据集构建与镜像增强
# ---------------------------------------------------------------------------
def _flip_action(a: int) -> int:
    f, t = divmod(a, 90)
    fr, fc = divmod(f, 9)
    tr, tc = divmod(t, 9)
    return (fr * 9 + (8 - fc)) * 90 + (tr * 9 + (8 - tc))


FLIP_ACTION = np.array([_flip_action(a) for a in range(ACTION_SIZE)], dtype=np.int64)


def stack_games(games):
    X = np.concatenate([g["X"] for g in games], axis=0).astype(np.float32)
    M = np.concatenate([g["M"] for g in games], axis=0)
    A = np.concatenate([g["A"] for g in games], axis=0)
    V = np.concatenate([g["V"] for g in games], axis=0)
    return X, M, A, V


def augment(X, M, A, V):
    Xm = X[:, :, :, ::-1].copy()
    Mm = M[:, FLIP_ACTION].copy()
    Am = FLIP_ACTION[A].copy()
    return (np.concatenate([X, Xm]), np.concatenate([M, Mm]),
            np.concatenate([A, Am]), np.concatenate([V, V]))


def split_and_augment(games, val_ratio=0.15):
    n_val = max(1, min(max(1, len(games) - 1), int(round(len(games) * val_ratio))))
    n_train = len(games) - n_val
    train = augment(*stack_games(games[:n_train]))
    val = stack_games(games[n_train:])  # 验证集不做镜像，指标更直观
    return train, val


# ---------------------------------------------------------------------------
# 训练
# ---------------------------------------------------------------------------
def evaluate(model, X, M, A, V, batch_size=128):
    model.eval()
    n = len(X)
    tot_loss = tot_pol = tot_val = 0.0
    correct = 0
    with torch.inference_mode():
        for i in range(0, n, batch_size):
            xb = torch.from_numpy(X[i:i + batch_size])
            mb = torch.from_numpy(M[i:i + batch_size])
            ab = torch.from_numpy(A[i:i + batch_size])
            vb = torch.from_numpy(V[i:i + batch_size])
            logits, value = model(xb)
            masked = logits.masked_fill(~mb, -1e9)
            pol = F.cross_entropy(masked, ab)
            val = F.mse_loss(value, vb)
            loss = pol + 1.0 * val
            bs = len(xb)
            tot_loss += float(loss) * bs
            tot_pol += float(pol) * bs
            tot_val += float(val) * bs
            correct += int((masked.argmax(dim=1) == ab).sum())
    return {
        "loss": tot_loss / n, "policy_loss": tot_pol / n, "value_loss": tot_val / n,
        "top1": correct / n,
    }


def train_model(games, args):
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    random.seed(args.seed)
    try:
        torch.set_num_threads(args.threads)
    except Exception:
        pass

    (Xtr, Mtr, Atr, Vtr), (Xva, Mva, Ava, Vva) = split_and_augment(games)
    Xva_t = Xva.astype(np.float32)
    print(f"\n训练样本 {len(Xtr)}（含镜像增强），验证样本 {len(Xva)}，"
          f"网络参数量 {sum(p.numel() for p in XiangqiNet().parameters()):,}", flush=True)

    model = XiangqiNet()
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-3)
    steps_per_epoch = max(1, (len(Xtr) + args.batch_size - 1) // args.batch_size)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs, eta_min=args.lr * 0.08)

    history = []
    best_val = float("inf")
    best_state = None
    best_epoch = 0
    t0 = time.perf_counter()
    for epoch in range(1, args.epochs + 1):
        model.train()
        perm = np.random.permutation(len(Xtr))
        ep_loss = ep_pol = ep_val = 0.0
        seen = 0
        for i in range(0, len(perm), args.batch_size):
            idx = perm[i:i + args.batch_size]
            xb = torch.from_numpy(Xtr[idx])
            mb = torch.from_numpy(Mtr[idx])
            ab = torch.from_numpy(Atr[idx])
            vb = torch.from_numpy(Vtr[idx])
            logits, value = model(xb)
            masked = logits.masked_fill(~mb, -1e9)
            # 注意：不能对含非法着法掩码的 8100 维 logits 使用 label_smoothing，
            # 否则平滑项会分给 -1e9 的非法着法，导致损失爆表。
            loss_p = F.cross_entropy(masked, ab)
            loss_v = F.mse_loss(value, vb)
            loss = loss_p + 1.0 * loss_v
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            bs = len(idx)
            seen += bs
            ep_loss += float(loss.detach()) * bs
            ep_pol += float(loss_p.detach()) * bs
            ep_val += float(loss_v.detach()) * bs
        sched.step()
        metrics = evaluate(model, Xva_t, Mva, Ava, Vva)
        row = {
            "epoch": epoch,
            "train_loss": round(ep_loss / seen, 4),
            "train_policy_loss": round(ep_pol / seen, 4),
            "train_value_loss": round(ep_val / seen, 4),
            "val_loss": round(metrics["loss"], 4),
            "val_policy_loss": round(metrics["policy_loss"], 4),
            "val_value_loss": round(metrics["value_loss"], 4),
            "val_top1": round(metrics["top1"], 4),
            "lr": round(opt.param_groups[0]["lr"], 6),
            "elapsed": round(time.perf_counter() - t0, 1),
        }
        history.append(row)
        print(f"  Epoch {epoch:02d}/{args.epochs} | train {row['train_loss']:.3f} "
              f"(P {row['train_policy_loss']:.3f}, V {row['train_value_loss']:.3f}) | "
              f"val {row['val_loss']:.3f} (P {row['val_policy_loss']:.3f}, "
              f"V {row['val_value_loss']:.3f}, top1 {row['val_top1'] * 100:.1f}%) "
              f"| {row['elapsed']:.1f}s", flush=True)
        if metrics["loss"] < best_val:
            best_val = metrics["loss"]
            best_epoch = epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    return model, history, {"best_epoch": best_epoch, "best_val_loss": round(best_val, 4),
                            "train_samples": int(len(Xtr)), "val_samples": int(len(Xva))}


def main():
    parser = argparse.ArgumentParser(description="训练 PyTorch 中国象棋机器人")
    parser.add_argument("--games", type=int, default=28, help="自对弈对局数")
    parser.add_argument("--max-plies", type=int, default=96, help="单局最大步数")
    parser.add_argument("--teacher-depth", type=int, default=2, help="教师搜索深度")
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1.8e-3)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--out", type=str, default=str(ROOT / "model" / "xiangqi_net.pt"))
    args = parser.parse_args()

    print("=== 第 1 步：α-β 教师自对弈生成数据 ===", flush=True)
    t0 = time.perf_counter()
    games = generate_games(args.games, seed=args.seed, max_plies=args.max_plies, depth=args.teacher_depth)
    gen_time = time.perf_counter() - t0
    wins = {RED: sum(g["winner"] == RED for g in games), BLACK: sum(g["winner"] == BLACK for g in games),
            0: sum(g["winner"] == 0 for g in games)}
    total_positions = sum(g["plies"] for g in games)
    print(f"数据生成完成：{len(games)} 局 / {total_positions} 个局面，"
          f"红胜 {wins[RED]}、黑胜 {wins[BLACK]}、和棋 {wins[0]}，用时 {gen_time:.1f}s\n", flush=True)

    print("=== 第 2 步：训练策略-价值网络 ===", flush=True)
    t1 = time.perf_counter()
    model, history, summary = train_model(games, args)
    train_time = time.perf_counter() - t1

    training_meta = {
        "title": "中国象棋策略-价值网络（PyTorch）",
        "trained_on": date.today().isoformat(),
        "method": "α-β 教师自对弈生成局面；监督学习走法策略 + 红方视角估值（终局胜负 35% + 静态评估 65%）；左右镜像增强",
        "games": len(games),
        "positions": total_positions,
        "red_wins": wins[RED], "black_wins": wins[BLACK], "draws": wins[0],
        "epochs": args.epochs,
        "best_epoch": summary["best_epoch"],
        "best_val_loss": summary["best_val_loss"],
        "train_samples": summary["train_samples"],
        "val_samples": summary["val_samples"],
        "final_val": {k: round(v, 4) for k, v in history[-1].items()},
        "best_val": next(h for h in history if h["epoch"] == summary["best_epoch"]),
        "train_seconds": round(train_time, 1),
        "data_seconds": round(gen_time, 1),
        "seed": args.seed,
        "architecture": "ResNet 32ch×3blocks；15 平面输入；低秩 90×90 策略头；红方视角 tanh 估值头",
    }
    out = Path(args.out)
    save_checkpoint(out, model, extra={"training": training_meta})
    hist_path = out.parent / "training_history.json"
    hist_path.write_text(json.dumps({"summary": training_meta, "history": history}, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    print(f"\n模型已保存：{out} ({out.stat().st_size / 1024:.1f} KB)")
    print(f"训练历史：{hist_path}")
    print(f"最佳轮次 {summary['best_epoch']}，验证损失 {summary['best_val_loss']:.4f}，总用时 {train_time:.1f}s")


if __name__ == "__main__":
    main()