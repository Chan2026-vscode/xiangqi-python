"""中国象棋规则引擎（纯 Python，无第三方依赖）。

棋盘坐标：row 0 为黑方底线（上方），row 9 为红方底线（下方），col 0..8 从左到右。
棋子编码：红方为正，黑方为负；绝对值 1..7 对应 帅/将、仕/士、相/象、马、车、炮、兵/卒。
"""
from __future__ import annotations

from typing import Iterable, Optional

RED = 1
BLACK = -1
EMPTY = 0

KING, ADVISOR, ELEPHANT, HORSE, ROOK, CANNON, PAWN = range(1, 8)

RED_NAMES = {KING: "帅", ADVISOR: "仕", ELEPHANT: "相", HORSE: "马", ROOK: "车", CANNON: "炮", PAWN: "兵"}
BLACK_NAMES = {KING: "将", ADVISOR: "士", ELEPHANT: "象", HORSE: "马", ROOK: "车", CANNON: "炮", PAWN: "卒"}
PIECE_ASSET = {
    KING: "king", ADVISOR: "advisor", ELEPHANT: "elephant", HORSE: "horse",
    ROOK: "rook", CANNON: "cannon", PAWN: "pawn",
}

Move = tuple[int, int, int, int]

_DIRS4 = ((-1, 0), (1, 0), (0, -1), (0, 1))
_DIRS4_DIAG = ((-1, -1), (-1, 1), (1, -1), (1, 1))
# (行偏移, 列偏移, 马腿行偏移, 马腿列偏移)
_KNIGHT_DELTAS = (
    (-2, -1, -1, 0), (-2, 1, -1, 0), (2, -1, 1, 0), (2, 1, 1, 0),
    (-1, -2, 0, -1), (1, -2, 0, -1), (-1, 2, 0, 1), (1, 2, 0, 1),
)


def initial_board() -> list[list[int]]:
    """返回标准初始局面。"""
    row0 = [-ROOK, -HORSE, -ELEPHANT, -ADVISOR, -KING, -ADVISOR, -ELEPHANT, -HORSE, -ROOK]
    row2 = [0, -CANNON, 0, 0, 0, 0, 0, -CANNON, 0]
    row3 = [-PAWN, 0, -PAWN, 0, -PAWN, 0, -PAWN, 0, -PAWN]
    row6 = [PAWN, 0, PAWN, 0, PAWN, 0, PAWN, 0, PAWN]
    row7 = [0, CANNON, 0, 0, 0, 0, 0, CANNON, 0]
    row9 = [ROOK, HORSE, ELEPHANT, ADVISOR, KING, ADVISOR, ELEPHANT, HORSE, ROOK]
    empty = lambda: [0] * 9
    return [row0, empty(), row2, row3, empty(), empty(), row6, row7, empty(), row9]


def clone_board(board: list[list[int]]) -> list[list[int]]:
    return [row[:] for row in board]


def side_of(piece: int) -> int:
    return RED if piece > 0 else (BLACK if piece < 0 else 0)


def in_palace(r: int, c: int, side: int) -> bool:
    return 3 <= c <= 5 and ((7 <= r <= 9) if side == RED else (0 <= r <= 2))


def find_king(board: list[list[int]], side: int) -> Optional[tuple[int, int]]:
    target = side * KING
    for r in range(10):
        row = board[r]
        for c in range(9):
            if row[c] == target:
                return r, c
    return None


def make_move(board: list[list[int]], move: Move) -> int:
    """在棋盘上执行一步，返回被吃棋子（无则为 0）。"""
    fr, fc, tr, tc = move
    captured = board[tr][tc]
    board[tr][tc] = board[fr][fc]
    board[fr][fc] = 0
    return captured


def unmake_move(board: list[list[int]], move: Move, captured: int) -> None:
    fr, fc, tr, tc = move
    board[fr][fc] = board[tr][tc]
    board[tr][tc] = captured


def is_attacked(board: list[list[int]], r: int, c: int, by_side: int) -> bool:
    """判断 (r, c) 是否被 by_side 方攻击（用于将帅安全判定）。"""
    # 兵/卒
    if by_side == RED:
        if r + 1 <= 9 and board[r + 1][c] == RED * PAWN:
            return True
        if r <= 4:
            if c > 0 and board[r][c - 1] == RED * PAWN:
                return True
            if c < 8 and board[r][c + 1] == RED * PAWN:
                return True
    else:
        if r - 1 >= 0 and board[r - 1][c] == BLACK * PAWN:
            return True
        if r >= 5:
            if c > 0 and board[r][c - 1] == BLACK * PAWN:
                return True
            if c < 8 and board[r][c + 1] == BLACK * PAWN:
                return True

    # 马
    for dr, dc, ldr, ldc in _KNIGHT_DELTAS:
        hr, hc = r - dr, c - dc
        if 0 <= hr <= 9 and 0 <= hc <= 8 and board[hr][hc] == by_side * HORSE:
            lr, lc = hr + ldr, hc + ldc
            if 0 <= lr <= 9 and 0 <= lc <= 8 and board[lr][lc] == 0:
                return True

    # 仕/士（仅可能在己方九宫内攻击到目标）
    if in_palace(r, c, by_side):
        for dr, dc in _DIRS4_DIAG:
            ar, ac = r + dr, c + dc
            if 0 <= ar <= 9 and 0 <= ac <= 8 and board[ar][ac] == by_side * ADVISOR:
                return True

    # 车、炮、将帅（含白脸将）
    for dr, dc in _DIRS4:
        rr, cc = r + dr, c + dc
        seen = 0
        while 0 <= rr <= 9 and 0 <= cc <= 8:
            p = board[rr][cc]
            if p:
                if seen == 0:
                    if side_of(p) == by_side:
                        t = abs(p)
                        if t == ROOK:
                            return True
                        if t == KING and (dc == 0 or (abs(rr - r) + abs(cc - c) == 1)):
                            return True
                    seen = 1
                else:
                    if side_of(p) == by_side and abs(p) == CANNON:
                        return True
                    break
            rr += dr
            cc += dc
    return False


def in_check(board: list[list[int]], side: int) -> bool:
    pos = find_king(board, side)
    if pos is None:
        return True
    return is_attacked(board, pos[0], pos[1], -side)


def generate_pseudo_moves(board: list[list[int]], side: int) -> list[Move]:
    moves: list[Move] = []
    append = moves.append
    for r in range(10):
        row = board[r]
        for c in range(9):
            p = row[c]
            if p == 0 or side_of(p) != side:
                continue
            t = abs(p)

            if t == ROOK:
                for dr, dc in _DIRS4:
                    rr, cc = r + dr, c + dc
                    while 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if q == 0:
                            append((r, c, rr, cc))
                        else:
                            if side_of(q) != side:
                                append((r, c, rr, cc))
                            break
                        rr += dr
                        cc += dc

            elif t == CANNON:
                for dr, dc in _DIRS4:
                    rr, cc = r + dr, c + dc
                    jumped = False
                    while 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if not jumped:
                            if q == 0:
                                append((r, c, rr, cc))
                            else:
                                jumped = True
                        elif q != 0:
                            if side_of(q) != side:
                                append((r, c, rr, cc))
                            break
                        rr += dr
                        cc += dc

            elif t == HORSE:
                for dr, dc, ldr, ldc in _KNIGHT_DELTAS:
                    rr, cc = r + dr, c + dc
                    if 0 <= rr <= 9 and 0 <= cc <= 8:
                        q = board[rr][cc]
                        if q != 0 and side_of(q) == side:
                            continue
                        lr, lc = r + ldr, c + ldc
                        if board[lr][lc] == 0:
                            append((r, c, rr, cc))

            elif t == ELEPHANT:
                for dr, dc in _DIRS4_DIAG:
                    rr, cc = r + 2 * dr, c + 2 * dc
                    er, ec = r + dr, c + dc
                    if 0 <= rr <= 9 and 0 <= cc <= 8:
                        if side == RED and rr < 5:
                            continue
                        if side == BLACK and rr > 4:
                            continue
                        q = board[rr][cc]
                        if board[er][ec] == 0 and (q == 0 or side_of(q) != side):
                            append((r, c, rr, cc))

            elif t == ADVISOR:
                for dr, dc in _DIRS4_DIAG:
                    rr, cc = r + dr, c + dc
                    if in_palace(rr, cc, side):
                        q = board[rr][cc]
                        if q == 0 or side_of(q) != side:
                            append((r, c, rr, cc))

            elif t == KING:
                for dr, dc in _DIRS4:
                    rr, cc = r + dr, c + dc
                    if in_palace(rr, cc, side):
                        q = board[rr][cc]
                        if q == 0 or side_of(q) != side:
                            append((r, c, rr, cc))

            elif t == PAWN:
                dr = -1 if side == RED else 1
                rr = r + dr
                if 0 <= rr <= 9:
                    q = board[rr][c]
                    if q == 0 or side_of(q) != side:
                        append((r, c, rr, c))
                crossed = (r <= 4) if side == RED else (r >= 5)
                if crossed:
                    for dc in (-1, 1):
                        cc = c + dc
                        if 0 <= cc <= 8:
                            q = board[r][cc]
                            if q == 0 or side_of(q) != side:
                                append((r, c, r, cc))
    return moves


def is_legal_move(board: list[list[int]], side: int, move: Move) -> bool:
    fr, fc, tr, tc = move
    if not (0 <= fr <= 9 and 0 <= tr <= 9 and 0 <= fc <= 8 and 0 <= tc <= 8):
        return False
    p = board[fr][fc]
    if p == 0 or side_of(p) != side:
        return False
    # 先验证棋子走法本身是否符合规则（含蹩马腿、塞象眼）
    if move not in generate_pseudo_moves(board, side):
        return False
    captured = board[tr][tc]
    if captured != 0 and (side_of(captured) == side or abs(captured) == KING):
        return False
    board[fr][fc] = 0
    board[tr][tc] = p
    ok = not in_check(board, side)
    board[fr][fc] = p
    board[tr][tc] = captured
    return ok


def generate_legal_moves(board: list[list[int]], side: int) -> list[Move]:
    """生成己方所有合法走法（走后己方将帅不被攻击/不白脸）。"""
    legal: list[Move] = []
    for move in generate_pseudo_moves(board, side):
        fr, fc, tr, tc = move
        captured = board[tr][tc]
        if captured != 0 and (side_of(captured) == side or abs(captured) == KING):
            continue
        p = board[fr][fc]
        board[fr][fc] = 0
        board[tr][tc] = p
        if not in_check(board, side):
            legal.append(move)
        board[fr][fc] = p
        board[tr][tc] = captured
    return legal


def game_status(board: list[list[int]], side: int) -> Optional[dict]:
    """判断轮到 side 走时是否已结束。无合法走法即负（将死或困毙）。"""
    moves = generate_legal_moves(board, side)
    if moves:
        return None
    checked = in_check(board, side)
    return {
        "over": True,
        "winner": -side,
        "reason": "checkmate" if checked else "stalemate",
        "checked": checked,
    }


def position_key(board: list[list[int]], side: int) -> tuple:
    return (side, tuple(v for row in board for v in row))


# ---------------------------------------------------------------------------
# 将死杀法（死法）识别
# ---------------------------------------------------------------------------
def _attackers_of(board: list[list[int]], r: int, c: int, by_side: int) -> list[tuple[int, int, int]]:
    """返回正在攻击 (r, c) 的 by_side 棋子列表：(行, 列, 棋子类型)。"""
    attackers: list[tuple[int, int, int]] = []
    # 兵/卒
    if by_side == RED:
        if r + 1 <= 9 and board[r + 1][c] == PAWN:
            attackers.append((r + 1, c, PAWN))
        if r <= 4:
            for ac in (c - 1, c + 1):
                if 0 <= ac <= 8 and board[r][ac] == PAWN:
                    attackers.append((r, ac, PAWN))
    else:
        if r - 1 >= 0 and board[r - 1][c] == -PAWN:
            attackers.append((r - 1, c, PAWN))
        if r >= 5:
            for ac in (c - 1, c + 1):
                if 0 <= ac <= 8 and board[r][ac] == -PAWN:
                    attackers.append((r, ac, PAWN))
    # 马（检查马腿）
    for dr, dc, ldr, ldc in _KNIGHT_DELTAS:
        hr, hc = r - dr, c - dc
        if 0 <= hr <= 9 and 0 <= hc <= 8 and board[hr][hc] == by_side * HORSE:
            lr, lc = hr + ldr, hc + ldc
            if 0 <= lr <= 9 and 0 <= lc <= 8 and board[lr][lc] == 0:
                attackers.append((hr, hc, HORSE))
    # 车、炮、将帅（含白脸将）
    for dr, dc in _DIRS4:
        rr, cc = r + dr, c + dc
        seen = 0
        while 0 <= rr <= 9 and 0 <= cc <= 8:
            p = board[rr][cc]
            if p:
                if seen == 0:
                    if side_of(p) == by_side:
                        t = abs(p)
                        if t == ROOK:
                            attackers.append((rr, cc, ROOK))
                        elif t == KING and (dc == 0 or abs(rr - r) + abs(cc - c) == 1):
                            attackers.append((rr, cc, KING))
                    seen = 1
                else:
                    if side_of(p) == by_side and abs(p) == CANNON:
                        attackers.append((rr, cc, CANNON))
                    break
            rr += dr
            cc += dc
    return sorted(set(attackers))


def _between_pieces(board: list[list[int]], start: tuple[int, int],
                    end: tuple[int, int]) -> list[int]:
    """返回同一直线上 start 与 end 之间的非空棋子（不含两端）。"""
    sr, sc = start
    er, ec = end
    if sr == er:
        step = 1 if ec > sc else -1
        return [board[sr][c] for c in range(sc + step, ec, step) if board[sr][c]]
    if sc == ec:
        step = 1 if er > sr else -1
        return [board[r][sc] for r in range(sr + step, er, step) if board[r][sc]]
    return []


def _palace_corner(r: int, c: int, side: int) -> bool:
    """(r, c) 是否为 side 方九宫的四个士角之一。"""
    rows = (0, 2) if side == BLACK else (7, 9)
    return r in rows and c in (3, 5)


def _is_smothered(board: list[list[int]], kr: int, kc: int, side: int) -> bool:
    """将/帅在九宫内可走的相邻格是否全部被己方棋子堵死（闷宫）。"""
    for dr, dc in _DIRS4:
        rr, cc = kr + dr, kc + dc
        if in_palace(rr, cc, side):
            p = board[rr][cc]
            if p == 0 or side_of(p) != side:
                return False
    return True


def classify_checkmate(board: list[list[int]], loser_side: int) -> str:
    """给将死局面识别一个通俗杀法名（死法）。

    说明：采用常见棋谱命名，按局面中将军/控将子力判断；无法归入特定杀法时
    回退为“车将绝杀 / 马将绝杀 / 炮将绝杀 / 兵卒绝杀 / 绝杀”。
    """
    king_pos = find_king(board, loser_side)
    if king_pos is None or not in_check(board, loser_side):
        return "绝杀"
    kr, kc = king_pos
    winner = -loser_side
    attackers = _attackers_of(board, kr, kc, winner)
    if not attackers:
        return "绝杀"
    types = [t for _, _, t in attackers]

    # 白脸将（将帅照面）
    if KING in types:
        return "白脸将"

    winner_rooks = [(r, c) for r in range(10) for c in range(9) if board[r][c] == winner * ROOK]
    checking_rooks = [(r, c) for r, c, t in attackers if t == ROOK]
    if checking_rooks and len(winner_rooks) >= 2:
        return "双车错"

    # 炮将：重炮、马后炮、闷宫
    checking_cannons = [(r, c) for r, c, t in attackers if t == CANNON]
    for cr, cc in checking_cannons:
        between = _between_pieces(board, (cr, cc), (kr, kc))
        if len(between) == 1:
            screen = between[0]
            if side_of(screen) == winner and abs(screen) == CANNON:
                return "重炮"
            if side_of(screen) == winner and abs(screen) == HORSE:
                return "马后炮"
    if checking_cannons and _is_smothered(board, kr, kc, loser_side):
        return "闷宫"
    if len(checking_cannons) >= 2:
        return "重炮"

    # 马将：双马饮泉、卧槽马、挂角马
    checking_horses = [(r, c) for r, c, t in attackers if t == HORSE]
    if len(checking_horses) >= 2:
        return "双马饮泉"
    for hr, hc in checking_horses:
        # 卧槽马：马在对方底象（相）前一格 —— 黑方底线 (0,2)/(0,6) 前一格为 (1,2)/(1,6)
        if loser_side == BLACK and hr == 1 and hc in (2, 6):
            return "卧槽马"
        if loser_side == RED and hr == 8 and hc in (2, 6):
            return "卧槽马"
    for hr, hc in checking_horses:
        if _palace_corner(hr, hc, loser_side):
            return "挂角马"
    if checking_horses:
        return "马将绝杀"

    # 八角马：马占住对方九宫士角，配合车/兵/炮将死
    winner_horses = [(r, c) for r in range(10) for c in range(9) if board[r][c] == winner * HORSE]
    if winner_horses and any(_palace_corner(hr, hc, loser_side) for hr, hc in winner_horses):
        if ROOK in types or PAWN in types or CANNON in types:
            return "八角马"

    if checking_cannons:
        return "炮将绝杀"
    if checking_rooks:
        return "车将绝杀"
    if PAWN in types:
        return "兵卒绝杀"
    if len(attackers) >= 2:
        return "双将绝杀"
    return "绝杀"


# ---------------------------------------------------------------------------
# 中文记谱
# ---------------------------------------------------------------------------
_RED_DIGITS = "九八七六五四三二一"
_BLACK_DIGITS = "123456789"
_CN_NUM = "零一二三四五六七八九"


def _file_label(c: int, side: int) -> str:
    return _RED_DIGITS[c] if side == RED else _BLACK_DIGITS[c]


def move_to_chinese(board: list[list[int]], move: Move, side: int) -> str:
    """把走法转为传统中文记谱（同列多子时使用前/后区分，复杂多兵场景从简）。"""
    fr, fc, tr, tc = move
    piece = board[fr][fc]
    t = abs(piece)
    names = RED_NAMES if side == RED else BLACK_NAMES
    name = names[t]
    digits = _CN_NUM if side == RED else "0123456789"

    same_file = [r for r in range(10) if board[r][fc] == piece]
    prefix = ""
    if len(same_file) >= 2 and t not in (KING, ADVISOR, ELEPHANT):
        # 靠近对方底线的为“前”
        order = sorted(same_file, reverse=(side == RED))
        idx = order.index(fr)
        if len(order) == 2:
            prefix = "前" if idx == 0 else "后"
        elif len(order) == 3:
            prefix = ("前", "中", "后")[idx]
        else:
            prefix = "前" if idx == 0 else ("后" if idx == len(order) - 1 else digits[idx + 1])
    if prefix:
        head = prefix + name
    else:
        head = name + _file_label(fc, side)

    if fr == tr:
        tail = "平" + _file_label(tc, side)
    else:
        forward = tr < fr if side == RED else tr > fr
        verb = "进" if forward else "退"
        if fc == tc:
            steps = abs(tr - fr)
            tail = verb + (digits[steps] if steps < len(digits) else str(steps))
        else:
            tail = verb + _file_label(tc, side)
    return head + tail


def format_move_coord(move: Move) -> str:
    fr, fc, tr, tc = move
    return f"{chr(97 + fc)}{9 - fr}{chr(97 + tc)}{9 - tr}"