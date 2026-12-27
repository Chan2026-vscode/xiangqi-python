"""规则引擎单元测试：python -m unittest discover -s tests -v"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from xiangqi import engine as E
from xiangqi.engine import BLACK, RED


def empty_board():
    return [[0] * 9 for _ in range(10)]


def perft(board, side, depth):
    moves = E.generate_legal_moves(board, side)
    if depth == 1:
        return len(moves)
    total = 0
    for m in moves:
        cap = E.make_move(board, m)
        total += perft(board, -side, depth - 1)
        E.unmake_move(board, m, cap)
    return total


class TestEngine(unittest.TestCase):
    def test_initial_perft(self):
        self.assertEqual(perft(E.initial_board(), RED, 1), 44)
        self.assertEqual(perft(E.initial_board(), RED, 2), 1920)
        self.assertEqual(perft(E.initial_board(), RED, 3), 79666)

    def test_flying_general(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        self.assertTrue(E.in_check(b, RED))
        self.assertTrue(E.in_check(b, BLACK))
        b[5][4] = E.PAWN
        self.assertFalse(E.in_check(b, RED))
        self.assertFalse(E.in_check(b, BLACK))

    def test_move_into_flying_general_is_illegal(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[5][4] = E.ROOK  # 红车是唯一遮挡，不能离开第 4 列
        self.assertFalse(E.is_legal_move(b, RED, (5, 4, 5, 3)))
        self.assertTrue(E.is_legal_move(b, RED, (5, 4, 4, 4)))

    def test_horse_leg(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][3] = E.KING
        b[7][4] = E.HORSE
        b[6][4] = E.PAWN  # 蹩马腿，阻止马跳向 (5,3)/(5,5)
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (7, 4)}
        self.assertNotIn((5, 3), moves)
        self.assertNotIn((5, 5), moves)
        self.assertIn((6, 2), moves)
        self.assertIn((8, 2), moves)

    def test_cannon_screen(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][3] = E.KING
        b[7][4] = E.CANNON
        b[3][4] = -E.ROOK
        # 无炮架不能吃
        targets = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (7, 4)}
        self.assertNotIn((3, 4), targets)
        # 加一个炮架（任意棋子）即可隔山打牛
        b[5][4] = E.PAWN
        targets = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (7, 4)}
        self.assertIn((3, 4), targets)
        self.assertNotIn((4, 4), targets)  # 炮架之后的空位不能落

    def test_elephant_eye_and_river(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][3] = E.KING
        b[9][2] = E.ELEPHANT
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (9, 2)}
        self.assertEqual(moves, {(7, 0), (7, 4)})
        b[8][3] = E.PAWN  # 塞象眼
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (9, 2)}
        self.assertEqual(moves, {(7, 0)})
        # 红相不能过河
        b = empty_board()
        b[0][3] = -E.KING
        b[9][4] = E.KING
        b[5][2] = E.ELEPHANT
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (5, 2)}
        self.assertNotIn((3, 4), moves)
        self.assertNotIn((3, 0), moves)
        # 黑象也不能过河
        b[4][2] = -E.ELEPHANT
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, BLACK) if (m[0], m[1]) == (4, 2)}
        self.assertNotIn((6, 4), moves)
        self.assertNotIn((6, 0), moves)

    def test_pawn_rules(self):
        b = empty_board()
        b[0][3] = -E.KING
        b[9][4] = E.KING
        b[6][4] = E.PAWN
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (6, 4)}
        self.assertEqual(moves, {(5, 4)})
        b[6][4] = 0
        b[4][4] = E.PAWN  # 已过河
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (4, 4)}
        self.assertEqual(moves, {(3, 4), (4, 3), (4, 5)})
        b[4][4] = 0
        b[3][4] = -E.PAWN
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, BLACK) if (m[0], m[1]) == (3, 4)}
        self.assertEqual(moves, {(4, 4)})
        b[3][4] = 0
        b[5][4] = -E.PAWN
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, BLACK) if (m[0], m[1]) == (5, 4)}
        self.assertEqual(moves, {(6, 4), (5, 3), (5, 5)})

    def test_advisor_and_king_palace(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[8][4] = E.ADVISOR  # 红仕在九宫边
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (8, 4)}
        self.assertEqual(moves, {(7, 3), (7, 5), (9, 3), (9, 5)})
        b[8][4] = 0
        b[9][4] = 0
        b[8][3] = E.KING  # 红帅不能出九宫（列 2 不属于九宫）
        moves = {(m[2], m[3]) for m in E.generate_pseudo_moves(b, RED) if (m[0], m[1]) == (8, 3)}
        self.assertTrue(all(3 <= c <= 5 and 7 <= r <= 9 for r, c in moves))
        self.assertNotIn((8, 2), moves)

    def test_checkmate_position(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[1][0] = E.ROOK
        b[4][4] = E.ROOK
        b[2][2] = E.HORSE
        b[2][6] = E.HORSE
        self.assertIsNone(E.game_status(b, RED))
        move = (4, 4, 2, 4)
        self.assertTrue(E.is_legal_move(b, RED, move))
        E.make_move(b, move)
        status = E.game_status(b, BLACK)
        self.assertIsNotNone(status)
        self.assertEqual(status["winner"], RED)
        self.assertEqual(status["reason"], "checkmate")

    def _assert_mate_pattern(self, b, loser, expected):
        status = E.game_status(b, loser)
        self.assertIsNotNone(status, f"{expected} 局面未结束")
        self.assertEqual(status["reason"], "checkmate", f"{expected} 不是将死")
        self.assertEqual(E.classify_checkmate(b, loser), expected)

    def test_checkmate_patterns(self):
        # 双车错：双车分占两线，一车将军、一车封住中路
        b = empty_board()
        b[0][4] = -E.KING
        b[9][3] = E.KING
        b[0][0] = E.ROOK
        b[2][4] = E.ROOK
        self._assert_mate_pattern(b, BLACK, "双车错")

        # 重炮：前炮作炮架，后炮将军
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[9][4] = E.KING
        b[1][4] = E.CANNON
        b[2][4] = E.CANNON
        b[1][3] = E.PAWN  # 保护前炮，黑将不能吃
        self._assert_mate_pattern(b, BLACK, "重炮")

        # 马后炮：马作炮架，后炮将军
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[9][4] = E.KING
        b[1][4] = E.HORSE
        b[2][4] = E.CANNON
        b[1][3] = E.PAWN  # 保护马，黑将不能吃
        self._assert_mate_pattern(b, BLACK, "马后炮")

        # 闷宫：黑将周围全被己方棋子堵死，被炮闷杀
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[1][4] = -E.CANNON
        b[1][3] = -E.ROOK
        b[1][5] = -E.ROOK
        b[9][0] = E.KING
        b[3][4] = E.CANNON
        self._assert_mate_pattern(b, BLACK, "闷宫")

        # 卧槽马：马在对方底象前一格 (1,2) 将军
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[9][3] = E.KING
        b[1][2] = E.HORSE
        b[1][8] = E.ROOK  # 控制 (1,4)，黑将无处可走
        self._assert_mate_pattern(b, BLACK, "卧槽马")

        # 挂角马：马在九宫士角 (2,3) 将军
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[9][3] = E.KING
        b[2][3] = E.HORSE
        b[1][8] = E.ROOK
        self._assert_mate_pattern(b, BLACK, "挂角马")

        # 双马饮泉：两匹马同时照将
        b = empty_board()
        b[0][4] = -E.KING
        b[0][3] = -E.ADVISOR
        b[0][5] = -E.ADVISOR
        b[9][3] = E.KING
        b[1][2] = E.HORSE
        b[2][3] = E.HORSE
        b[1][8] = E.ROOK
        self._assert_mate_pattern(b, BLACK, "双马饮泉")

        # 红方被绝杀也应对称识别：黑马在 (8,2) 卧槽将红帅
        b = empty_board()
        b[9][4] = E.KING
        b[9][3] = E.ADVISOR
        b[9][5] = E.ADVISOR
        b[0][5] = -E.KING
        b[8][2] = -E.HORSE
        b[8][6] = -E.ROOK
        self._assert_mate_pattern(b, RED, "卧槽马")

    def test_stalemate_is_loss(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[5][4] = E.PAWN  # 挡住将帅照面
        b[1][0] = E.ROOK  # 控制 (1,4)
        b[2][2] = E.HORSE  # 控制 (0,3)
        b[2][6] = E.HORSE  # 控制 (0,5)
        self.assertFalse(E.in_check(b, BLACK))
        status = E.game_status(b, BLACK)
        self.assertIsNotNone(status)
        self.assertEqual(status["winner"], RED)
        self.assertEqual(status["reason"], "stalemate")

    def test_chinese_notation(self):
        b = E.initial_board()
        self.assertEqual(E.move_to_chinese(b, (7, 7, 7, 4), RED), "炮二平五")
        self.assertEqual(E.move_to_chinese(b, (0, 1, 2, 2), BLACK), "马2进3")
        self.assertEqual(E.move_to_chinese(b, (9, 0, 9, 0), RED), "车九平九")  # 仅验证不崩溃的边界
        self.assertEqual(E.move_to_chinese(b, (7, 1, 7, 4), RED), "炮八平五")
        self.assertEqual(E.move_to_chinese(b, (3, 0, 4, 0), BLACK), "卒1进1")

    def test_no_king_capture_in_legal_moves(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][3] = E.KING
        b[1][4] = E.ROOK
        # 红车正将军黑将，黑将必须应将；轮红走时不能把“吃将”当作合法着法
        self.assertTrue(E.in_check(b, BLACK))
        for m in E.generate_legal_moves(b, RED):
            self.assertNotEqual((m[2], m[3]), (0, 4))


if __name__ == "__main__":
    unittest.main()