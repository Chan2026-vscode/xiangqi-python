"""界面回归测试：被将死时终局横幅和状态栏显示“死法”。"""
import tkinter as tk
import unittest

from xiangqi import engine as E
from xiangqi.gui import MODE_AI, MODE_LAN, XiangqiGUI


class CheckmatePatternGuiTests(unittest.TestCase):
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

    def _set_mate_board(self, mode, my_side, pieces, opponent_name="小李"):
        app = self.app
        app._reset_state(increment_token=False)
        app.mode = mode
        app.my_side = my_side
        app.flip_view = False
        app.opponent_name = opponent_name
        app.board = [[0] * 9 for _ in range(10)]
        for (r, c, piece) in pieces:
            app.board[r][c] = piece
        app.side = my_side  # 轮到被将死的一方，且已无合法走法
        app.legal_moves = E.generate_legal_moves(app.board, app.side)
        app.position_counts = {E.position_key(app.board, app.side): 1}
        app._evaluate_game_state()
        app._draw_board()
        app._update_panel()
        self.root.update()

    def _canvas_texts(self):
        texts = []
        for item in self.app.canvas.find_all():
            if self.app.canvas.type(item) == "text":
                texts.append(self.app.canvas.itemcget(item, "text"))
        return texts

    def test_ai_checkmate_shows_pattern_banner_and_status(self):
        # 红方（玩家）被黑方重炮将死
        self._set_mate_board(MODE_AI, E.RED, [
            (0, 4, -E.KING), (9, 4, E.KING), (9, 3, E.ADVISOR), (9, 5, E.ADVISOR),
            (8, 4, -E.CANNON), (7, 4, -E.CANNON), (8, 3, -E.PAWN),
        ])
        res = self.app.game_result
        self.assertIsNotNone(res)
        self.assertEqual(res["reason"], "checkmate")
        self.assertEqual(res["pattern"], "重炮")
        self.assertEqual(res["winner"], E.BLACK)
        self.assertIn("将死（重炮）", res["subtitle"])
        self.assertIn("AI 获胜", res["subtitle"])
        self.assertIn("死法 · 重炮", self._canvas_texts())
        self.assertIn("将死（重炮）", self.app.turn_label.cget("text"))

    def test_lan_checkmate_shows_pattern_with_opponent_name(self):
        # 联机执黑，被对手卧槽马将死
        self._set_mate_board(MODE_LAN, E.BLACK, [
            (0, 4, -E.KING), (0, 3, -E.ADVISOR), (0, 5, -E.ADVISOR),
            (9, 3, E.KING), (1, 2, E.HORSE), (1, 8, E.ROOK),
        ], opponent_name="同桌的小明")
        res = self.app.game_result
        self.assertEqual(res["reason"], "checkmate")
        self.assertEqual(res["pattern"], "卧槽马")
        self.assertIn("将死（卧槽马）", res["subtitle"])
        self.assertIn("同桌的小明", res["subtitle"])
        self.assertIn("死法 · 卧槽马", self._canvas_texts())

    def test_stalemate_has_no_pattern(self):
        app = self.app
        app._reset_state(increment_token=False)
        app.mode = MODE_AI
        app.my_side = E.RED
        app.flip_view = False
        app.board = [[0] * 9 for _ in range(10)]
        for (r, c, piece) in [
            (0, 4, -E.KING), (9, 4, E.KING), (5, 4, E.PAWN),
            (1, 0, E.ROOK), (2, 2, E.HORSE), (2, 6, E.HORSE),
        ]:
            app.board[r][c] = piece
        app.side = E.BLACK
        app.legal_moves = []
        app._evaluate_game_state()
        res = app.game_result
        self.assertEqual(res["reason"], "stalemate")
        self.assertIsNone(res.get("pattern"))
        self.assertNotIn("（", res["subtitle"])


if __name__ == "__main__":
    unittest.main()