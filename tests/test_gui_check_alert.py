"""界面回归测试：将军时弹出“将 军”大字提醒，并会自动消失。"""
import time
import tkinter as tk
import unittest

from xiangqi import engine as E
from xiangqi.gui import XiangqiGUI


def _pump(root, seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.01)


class CheckAlertGuiTests(unittest.TestCase):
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

    def _texts(self):
        cv = self.app.canvas
        return [cv.itemcget(i, "text") for i in cv.find_withtag("check_alert")
                if cv.type(i) == "text"]

    def _clear_ai_delay(self):
        job = self.app._after_jobs.get("ai_delay")
        if job:
            self.root.after_cancel(job)
            self.app._after_jobs["ai_delay"] = None
        self.app.ai_thinking = False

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

    def test_gives_check_shows_big_alert_and_fades(self):
        # 红车平到中路，将军黑将（黑方仍可应将，不是将死）
        self._custom_board(
            [(0, 4, -E.KING), (9, 3, E.KING), (5, 0, E.ROOK)], E.RED)
        self.assertIn((5, 0, 5, 4), self.app.legal_moves)
        self.app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._clear_ai_delay()
        self.assertTrue(E.in_check(self.app.board, self.app.side))
        self.assertFalse(self.app.game_over)
        self.assertIsNotNone(self.app._check_alert)
        texts = self._texts()
        self.assertIn("将 军", texts)
        self.assertTrue(any("你将军了" in t for t in texts), texts)
        self.assertGreaterEqual(len(self.app.canvas.find_withtag("check_alert")), 3)
        _pump(self.root, 0.38)
        self.assertIsNotNone(self.app._check_alert)
        _pump(self.root, 1.35)
        self.assertIsNone(self.app._check_alert)
        self.assertEqual(self.app.canvas.find_withtag("check_alert"), ())

    def test_being_checked_shows_warning_and_new_game_clears(self):
        # 黑车平到中路，将军红帅
        self._custom_board(
            [(0, 3, -E.KING), (9, 4, E.KING), (5, 8, -E.ROOK)], E.BLACK)
        self.assertIn((5, 8, 5, 4), self.app.legal_moves)
        self.app._commit_move((5, 8, 5, 4))
        self.root.update()
        self.assertTrue(E.in_check(self.app.board, E.RED))
        self.assertFalse(self.app.game_over)
        texts = self._texts()
        self.assertIn("将 军", texts)
        self.assertTrue(any("你被将军了" in t for t in texts), texts)
        self.app.new_game()
        self.root.update()
        self.assertIsNone(self.app._check_alert)
        self.assertEqual(self.app.canvas.find_withtag("check_alert"), ())


if __name__ == "__main__":
    unittest.main()