"""人机终局自动续局测试：胜负后等待 4 秒自动开新局，和棋与联机不触发。"""
import tkinter as tk
import unittest

from xiangqi import engine as E
from xiangqi.gui import MODE_AI, MODE_LAN, XiangqiGUI


class AutoNextGameGuiTests(unittest.TestCase):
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

    def test_player_win_schedules_auto_next_and_starts_new_game(self):
        self._custom_board([
            (0, 4, -E.KING), (9, 4, E.KING), (1, 0, E.ROOK),
            (4, 4, E.ROOK), (2, 2, E.HORSE), (2, 6, E.HORSE),
        ], E.RED)
        app = self.app
        app._commit_move((4, 4, 2, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertTrue(app.game_over)
        self.assertEqual(app.game_result["winner"], E.RED)
        self.assertEqual(app.AUTO_NEXT_DELAY_MS, 4000)
        job = app._after_jobs.get("auto_next")
        self.assertTrue(job, "玩家获胜后未安排自动开局定时器")
        self.assertIn("4 秒后自动开始下一局", app.status_sub.cget("text"))

        token = app.game_id
        self.root.after_cancel(job)
        app._after_jobs["auto_next"] = None
        app._auto_next_game(token)
        self.root.update()
        self.assertEqual(app.game_id, token + 1)
        self.assertEqual(app.board, E.initial_board())
        self.assertFalse(app.game_over)
        self.assertIsNone(app.game_result)
        self.assertEqual(app.move_log, [])
        self.assertEqual(app.side, E.RED)

    def test_player_loss_schedules_auto_next(self):
        self._custom_board([
            (9, 4, -E.KING), (0, 4, E.KING), (8, 0, -E.ROOK),
            (5, 4, -E.ROOK), (7, 2, -E.HORSE), (7, 6, -E.HORSE),
        ], E.BLACK)
        app = self.app
        app._commit_move((5, 4, 7, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertTrue(app.game_over)
        self.assertEqual(app.game_result["winner"], E.BLACK)
        self.assertTrue(app._after_jobs.get("auto_next"), "玩家失败后未安排自动开局定时器")
        self.assertIn("4 秒后自动开始下一局", app.status_sub.cget("text"))

    def test_draw_and_lan_do_not_schedule_auto_next(self):
        app = self.app
        app.mode = MODE_AI
        app.game_over = True
        app.game_result = {"winner": 0, "reason": "repetition", "title": "和棋", "subtitle": "三次重复局面"}
        app._schedule_auto_next_game()
        self.assertIsNone(app._after_jobs.get("auto_next"))

        app.game_over = True
        app.game_result = {"winner": E.RED, "reason": "resign", "title": "红方胜", "subtitle": "认输"}
        app.mode = MODE_LAN
        app._schedule_auto_next_game()
        self.assertIsNone(app._after_jobs.get("auto_next"))

    def test_manual_new_game_cancels_pending_auto_next(self):
        self._custom_board([
            (0, 4, -E.KING), (9, 4, E.KING), (1, 0, E.ROOK),
            (4, 4, E.ROOK), (2, 2, E.HORSE), (2, 6, E.HORSE),
        ], E.RED)
        app = self.app
        app._commit_move((4, 4, 2, 4))
        self.root.update()
        self._cancel_ai_delay()
        old_id = app.game_id
        self.assertTrue(app._after_jobs.get("auto_next"))
        app.new_game()
        self.root.update()
        self.assertIsNone(app._after_jobs.get("auto_next"))
        self.assertEqual(app.game_id, old_id + 1)
        # 旧定时器即使误触发，也会因为 token 过期而被忽略
        app._auto_next_game(old_id)
        self.assertEqual(app.game_id, old_id + 1)


if __name__ == "__main__":
    unittest.main()