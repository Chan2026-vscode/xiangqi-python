"""PyTorch 机器人测试：模型加载、三档难度合法性、一步杀与搜索深度差异。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from xiangqi import engine as E
from xiangqi.engine import BLACK, RED
from xiangqi.ai import ChessAI, DEFAULT_MODEL_PATH, MATE


def empty_board():
    return [[0] * 9 for _ in range(10)]


@unittest.skipUnless(DEFAULT_MODEL_PATH.exists(), "模型文件尚未训练")
class TestAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ai = ChessAI()
        t0 = time.perf_counter()
        cls.ai.load()
        cls.load_time = time.perf_counter() - t0

    def test_model_loaded(self):
        self.assertTrue(self.ai.is_loaded)
        meta = self.ai.training_meta
        self.assertIn("training", meta)
        self.assertGreaterEqual(meta["training"]["games"], 10)
        self.assertIsNone(self.ai.load_error)

    def test_three_difficulties_legal_and_use_network(self):
        board = E.initial_board()
        legal = set(E.generate_legal_moves(board, RED))
        for diff, expected_depth in (("easy", 0), ("medium", 2)):
            move, info = self.ai.choose_move(board, RED, difficulty=diff, seed=11)
            self.assertIn(move, legal)
            self.assertTrue(info["used_net"], f"{diff} 未使用网络: {info['error']}")
            self.assertEqual(info["depth"], expected_depth)
        move, info = self.ai.choose_move(board, RED, difficulty="hard", seed=11)
        self.assertIn(move, legal)
        self.assertTrue(info["used_net"])
        self.assertGreaterEqual(info["depth"], 2)
        self.assertLess(info["time"], 4.2)
        # 大师会给出“预判玩家下一手”的结果，且预测着法在 AI 落子后的局面中合法
        pred = info.get("prediction")
        self.assertIsNotNone(pred, "大师未返回玩家下一手预判")
        self.assertEqual(pred["after_move"], move)
        after = E.clone_board(board)
        cap = E.make_move(after, move)
        opp = BLACK
        opp_legal = E.generate_legal_moves(after, opp)
        self.assertIn(pred["move"], opp_legal)
        self.assertTrue(pred["notation"])
        self.assertGreaterEqual(pred["prob"], 0.0)
        self.assertLessEqual(pred["prob"], 1.0)
        E.unmake_move(after, move, cap)

    def test_master_predicts_player_mate_in_one(self):
        # 红方（玩家）一步可绝杀黑方，大师的预判函数应能识别这步杀棋
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[1][0] = E.ROOK
        b[4][4] = E.ROOK
        b[2][2] = E.HORSE
        b[2][6] = E.HORSE
        move, prob = self.ai._predict_reply(b, ai_side=BLACK)
        self.assertIsNotNone(move)
        self.assertEqual(prob, 1.0)
        cap = E.make_move(b, move)
        status = E.game_status(b, BLACK)
        E.unmake_move(b, move, cap)
        self.assertIsNotNone(status)
        self.assertEqual(status["reason"], "checkmate")

    def test_hard_searches_more_than_medium(self):
        board = E.initial_board()
        _, info_m = self.ai.choose_move(board, RED, difficulty="medium", seed=3)
        _, info_h = self.ai.choose_move(board, RED, difficulty="hard", seed=3)
        self.assertGreater(info_h["nodes"], info_m["nodes"] * 10)
        self.assertGreater(info_h["time"], info_m["time"])

    def test_all_levels_find_mate_in_one(self):
        b = empty_board()
        b[0][4] = -E.KING
        b[9][4] = E.KING
        b[1][0] = E.ROOK
        b[4][4] = E.ROOK
        b[2][2] = E.HORSE
        b[2][6] = E.HORSE
        winning_moves = []
        for m in E.generate_legal_moves(b, RED):
            cap = E.make_move(b, m)
            if E.game_status(b, BLACK) is not None:
                winning_moves.append(m)
            E.unmake_move(b, m, cap)
        self.assertIn((4, 4, 2, 4), winning_moves)
        for diff in ("easy", "medium", "hard"):
            board = E.clone_board(b)
            move, info = self.ai.choose_move(board, RED, difficulty=diff, seed=5)
            self.assertIn(move, winning_moves, f"{diff} 没找到一步杀: {move}")

    def test_master_finds_forced_mate_in_two(self):
        # 红方双车兵对黑方孤将+士：红方存在两步强制杀，大师档需要算到 3 层才能发现
        b = empty_board()
        b[0][3] = -E.ADVISOR
        b[0][4] = -E.KING
        b[2][8] = E.ROOK
        b[6][6] = E.ROOK
        b[7][4] = E.PAWN
        b[9][4] = E.KING
        self.assertFalse(E.in_check(b, BLACK))
        self.assertFalse(E.in_check(b, RED))
        move, info = self.ai.choose_move(E.clone_board(b), RED, difficulty="hard", seed=1)
        self.assertGreaterEqual(info["score"], MATE - 500)
        cap = E.make_move(b, move)
        replies = E.generate_legal_moves(b, BLACK)
        self.assertTrue(replies)
        for reply in replies:
            cap2 = E.make_move(b, reply)
            found = False
            for mating in E.generate_legal_moves(b, RED):
                cap3 = E.make_move(b, mating)
                if not E.generate_legal_moves(b, BLACK):
                    found = True
                E.unmake_move(b, mating, cap3)
                if found:
                    break
            E.unmake_move(b, reply, cap2)
            self.assertTrue(found, f"大师着法 {move} 未形成两步强制杀")
        E.unmake_move(b, move, cap)

    def test_anti_loop_avoids_perpetual_check(self):
        # 黑车平到中路会连续将军红帅；已有两次连续将军时不应再无脑长将
        b = empty_board()
        b[0][3] = -E.KING
        b[9][4] = E.KING
        b[5][8] = -E.ROOK
        legal = E.generate_legal_moves(b, BLACK)
        check_move = (5, 8, 5, 4)
        self.assertIn(check_move, legal)
        penalties = self.ai._anti_loop_penalties(b, BLACK, legal, None, 2)
        self.assertIn(check_move, penalties)
        self.assertGreaterEqual(penalties[check_move], 600)
        move, info = self.ai.choose_move(
            E.clone_board(b), BLACK, difficulty="hard", seed=1, check_streak=2)
        self.assertIn(move, legal)
        after = E.clone_board(b)
        E.make_move(after, move)
        self.assertFalse(E.in_check(after, RED), f"AI 仍选择长将: {move}")

    def test_anti_loop_penalizes_repeated_position(self):
        b = empty_board()
        b[0][3] = -E.KING
        b[9][4] = E.KING
        b[5][8] = -E.ROOK
        legal = E.generate_legal_moves(b, BLACK)
        repeat_move = (5, 8, 5, 7)
        self.assertIn(repeat_move, legal)
        after = E.clone_board(b)
        cap = E.make_move(after, repeat_move)
        E.unmake_move(after, repeat_move, cap)
        E.make_move(after, repeat_move)
        key = E.position_key(after, RED)
        penalties = self.ai._anti_loop_penalties(b, BLACK, legal, {key: 2}, 0)
        self.assertEqual(penalties.get(repeat_move), 600)

    def test_ai_cancel_returns_quickly(self):
        import threading
        board = E.initial_board()
        cancel = threading.Event()
        cancel.set()
        move, info = self.ai.choose_move(board, RED, difficulty="hard", cancel_event=cancel)
        self.assertIsNone(move)
        self.assertTrue(info.get("cancelled"))
        self.assertLess(info["time"], 1.0)


if __name__ == "__main__":
    unittest.main()