"""界面回归测试：棋子移动使用缓动平移动画，而不是瞬间传送。"""
import time
import tkinter as tk
import unittest

from xiangqi import engine as E
from xiangqi.gui import MODE_AI, XiangqiGUI


def _pump(root, seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.008)


class MoveAnimationGuiTests(unittest.TestCase):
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

    def _custom_board(self, pieces, side=E.RED):
        app = self.app
        app._reset_state(increment_token=False)
        app.mode = MODE_AI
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

    def _cancel_ai_delay(self):
        job = self.app._after_jobs.get("ai_delay")
        if job:
            self.root.after_cancel(job)
            self.app._after_jobs["ai_delay"] = None
        self.app.ai_thinking = False

    def test_move_animation_is_eased_and_finishes(self):
        self._custom_board([(0, 4, -E.KING), (9, 3, E.KING), (5, 0, E.ROOK)])
        app = self.app
        app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._cancel_ai_delay()
        anim = app._piece_anim
        self.assertIsNotNone(anim)
        self.assertEqual(anim["piece"], E.ROOK)
        self.assertEqual(anim["captured_piece"], 0)
        self.assertEqual(anim["duration_ms"], 344)  # 4 格：260 + 28 * 3
        self.assertIsNotNone(app._after_jobs.get("piece_anim"))

        x_start, x_end = app._px(0), app._px(4)
        # 四分之一时间：缓入阶段，位移应明显小于 1/4
        anim["start"] = time.perf_counter() - anim["duration"] * 0.25
        _, mx, my, t = app._piece_animation_frame()
        self.assertAlmostEqual(t, 0.25, places=2)
        progress_q = (mx - x_start) / (x_end - x_start)
        self.assertGreater(progress_q, 0.08)
        self.assertLess(progress_q, 0.2)
        app._draw_board()
        # 画布上确实存在一张位于插值坐标的棋子图片（而非只在终点）
        coords = []
        for item in app.canvas.find_all():
            if app.canvas.type(item) == "image":
                ix, iy = app.canvas.coords(item)
                if abs(ix - mx) < 1.5 and abs(iy - my) < 1.5:
                    coords.append((ix, iy))
        self.assertTrue(coords, "未在插值位置找到移动中的棋子")

        # 一半时间：应位于起点与终点中间
        anim["start"] = time.perf_counter() - anim["duration"] * 0.5
        _, mx2, _, t2 = app._piece_animation_frame()
        self.assertAlmostEqual(t2, 0.5, places=2)
        self.assertAlmostEqual((mx2 - x_start) / (x_end - x_start), 0.5, places=2)

        # 恢复真实起点，等待动画自然结束
        anim["start"] = time.perf_counter()
        _pump(self.root, 0.55)
        self.assertIsNone(app._piece_anim)
        self.assertIsNone(app._after_jobs.get("piece_anim"))
        # 落定后棋子棋盘点位正确，且不再处于动画中
        self.assertEqual(app.board[5][4], E.ROOK)
        self.assertIsNone(app._piece_animation_frame())

    def test_capture_animation_and_new_game_cancels(self):
        self._custom_board([
            (0, 4, -E.KING), (9, 3, E.KING), (5, 0, E.ROOK), (5, 4, -E.PAWN),
        ])
        app = self.app
        app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertFalse(app.game_over)
        self.assertIsNotNone(app._piece_anim)
        self.assertEqual(app._piece_anim["captured_piece"], -E.PAWN)
        self.assertEqual(app.board[5][4], E.ROOK)
        self.assertEqual(app.board[5][0], 0)
        # 中途点击选择/重绘不应打断动画；新开局会立即取消并清理定时器
        app._draw_board()
        self.assertIsNotNone(app._piece_anim)
        _pump(self.root, 0.08)
        self.assertIsNotNone(app._piece_anim)
        app.new_game()
        self.root.update()
        self.assertIsNone(app._piece_anim)
        self.assertIsNone(app._after_jobs.get("piece_anim"))
        self.assertEqual(app.board, E.initial_board())

    def test_game_over_skips_animation(self):
        # 一步将死：红车走到 (2,4) 后黑将无路可走，直接显示终局横幅而不播放平移动画
        self._custom_board([
            (0, 4, -E.KING), (9, 4, E.KING), (1, 0, E.ROOK),
            (4, 4, E.ROOK), (2, 2, E.HORSE), (2, 6, E.HORSE),
        ])
        app = self.app
        self.assertIn((4, 4, 2, 4), app.legal_moves)
        app._commit_move((4, 4, 2, 4))
        self.root.update()
        self.assertTrue(app.game_over)
        self.assertEqual(app.game_result["reason"], "checkmate")
        self.assertIsNone(app._piece_anim)
        self.assertIsNone(app._after_jobs.get("piece_anim"))


if __name__ == "__main__":
    unittest.main()