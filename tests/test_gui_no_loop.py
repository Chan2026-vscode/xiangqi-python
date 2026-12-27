"""防死循环界面测试：连续无吃子将军达上限判和，悔棋回放会重建连续将军计数。"""
import tkinter as tk
import unittest

from xiangqi import engine as E
from xiangqi.gui import XiangqiGUI


class NoLoopGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"没有可用图形显示：{exc}")
        self.root.withdraw()
        self.app = XiangqiGUI(self.root, audio_enabled=False)
        self.root.update()

    def tearDown(self):
        try:
            self.app._on_close()
        except Exception:
            try:
                self.root.destroy()
            except Exception:
                pass

    def _custom_board(self, pieces, side):
        app = self.app
        app._reset_state(increment_token=False)
        app.mode = "ai"
        app.my_side = E.RED
        app.flip_view = False
        app.board = [[0] * 9 for _ in range(10)]
        for (r, c, piece) in pieces:
            app.board[r][c] = piece
        app.side = side
        app.legal_moves = E.generate_legal_moves(app.board, side)
        app.position_counts = {E.position_key(app.board, side): 1}
        app._draw_board()
        app._update_panel()
        self.root.update()

    def _clear_ai_delay(self):
        job = self.app._after_jobs.get("ai_delay")
        if job:
            self.root.after_cancel(job)
            self.app._after_jobs["ai_delay"] = None
        self.app.ai_thinking = False

    def test_perpetual_check_streak_ends_as_draw(self):
        # 黑车平到中路将军红帅；模拟黑方已连续将军 5 次，这次是第 6 次
        self._custom_board(
            [(0, 3, -E.KING), (9, 4, E.KING), (5, 8, -E.ROOK)], E.BLACK)
        self.app.check_streaks[E.BLACK] = self.app.PERPETUAL_CHECK_LIMIT - 1
        self.assertIn((5, 8, 5, 4), self.app.legal_moves)
        self.app._commit_move((5, 8, 5, 4))
        self.root.update()
        self._clear_ai_delay()
        self.assertTrue(self.app.game_over)
        result = self.app.game_result
        self.assertIsNotNone(result)
        self.assertEqual(result["reason"], "perpetual_check")
        self.assertEqual(result["title"], "和棋")
        self.assertIn("长将循环", result["subtitle"])
        self.assertIn("6", result["subtitle"])

    def test_check_streak_tracks_moves_and_undo_replays(self):
        self._custom_board(
            [(0, 3, -E.KING), (9, 4, E.KING), (5, 8, -E.ROOK)], E.BLACK)
        self.app._commit_move((5, 8, 5, 4))
        self.root.update()
        self._clear_ai_delay()
        self.assertEqual(self.app.check_streaks[E.BLACK], 1)
        self.assertFalse(self.app.game_over)
        # 黑方走了一步，红方尚未走；悔棋会移除这步并重建计数
        self.app.undo()
        self.root.update()
        self._clear_ai_delay()
        self.assertEqual(self.app.check_streaks[E.BLACK], 0)
        self.assertEqual(self.app.check_streaks[E.RED], 0)


if __name__ == "__main__":
    unittest.main()