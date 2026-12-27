"""界面回归测试：吃子大字提醒、事件音效、配乐开关与大师预判显示。"""
import time
import tkinter as tk
import unittest
from pathlib import Path

from xiangqi import engine as E
from xiangqi.audio import AudioManager, AUDIO_DIR
from xiangqi.gui import MODE_AI, XiangqiGUI


class FakeAudioBackend:
    def __init__(self):
        self.events = []

    def play_loop(self, path):
        self.events.append(("loop", Path(path).name))

    def play_once(self, path):
        self.events.append(("once", Path(path).name))

    def stop(self):
        self.events.append(("stop", ""))


def _pump(root, seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.01)


class AudioFilesTests(unittest.TestCase):
    def test_generated_audio_assets_exist(self):
        for name in ("bgm.wav", "capture.wav", "check.wav", "checkmate.wav"):
            p = AUDIO_DIR / name
            self.assertTrue(p.exists(), f"缺少音频素材 {p}")
            self.assertGreater(p.stat().st_size, 5000)

    def test_audio_manager_loop_and_sfx_and_toggle(self):
        backend = FakeAudioBackend()
        audio = AudioManager(root=None, enabled=True, backend=backend)
        audio.start_bgm()
        self.assertEqual(backend.events[-1], ("loop", "bgm.wav"))
        audio.play_sfx("capture")
        self.assertEqual(backend.events[-1], ("once", "capture.wav"))
        audio.play_sfx("check")
        self.assertEqual(backend.events[-1], ("once", "check.wav"))
        audio.play_sfx("checkmate")
        self.assertEqual(backend.events[-1], ("once", "checkmate.wav"))
        self.assertFalse(audio.toggle())
        self.assertEqual(backend.events[-1], ("stop", ""))
        self.assertTrue(audio.toggle())
        self.assertEqual(backend.events[-1], ("loop", "bgm.wav"))


class CaptureAndAudioGuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"没有可用图形显示：{exc}")
        self.root.withdraw()
        self.app = XiangqiGUI(self.root, audio_enabled=False)
        self.backend = FakeAudioBackend()
        self.app.audio = AudioManager(root=self.root, enabled=True, backend=self.backend)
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

    def _canvas_texts(self):
        cv = self.app.canvas
        return [cv.itemcget(i, "text") for i in cv.find_withtag("check_alert")
                if cv.type(i) == "text"]

    def test_capture_shows_big_eat_and_plays_capture_sound(self):
        self._custom_board([
            (0, 3, -E.KING), (9, 5, E.KING), (5, 0, E.ROOK), (5, 4, -E.ROOK),
        ])
        app = self.app
        self.assertIn((5, 0, 5, 4), app.legal_moves)
        app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertFalse(app.game_over)
        self.assertIsNotNone(app._check_alert)
        self.assertEqual(app._check_alert["kind"], "capture")
        self.assertEqual(app._check_alert["title"], "吃")
        texts = self._canvas_texts()
        self.assertIn("吃", texts)
        self.assertTrue(any("吃掉黑方车" in t for t in texts), texts)
        self.assertIn(("once", "capture.wav"), self.backend.events)
        _pump(self.root, 1.05)
        self.assertIsNone(app._check_alert)
        self.assertEqual(app.canvas.find_withtag("check_alert"), ())

    def test_capture_then_check_queues_big_check_and_sounds(self):
        self._custom_board([
            (0, 4, -E.KING), (9, 3, E.KING), (5, 0, E.ROOK), (5, 4, -E.PAWN),
        ])
        app = self.app
        app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertFalse(app.game_over)
        self.assertEqual(app._check_alert["kind"], "capture")
        self.assertIn(("once", "capture.wav"), self.backend.events)
        _pump(self.root, 1.08)
        self.assertIsNotNone(app._check_alert)
        self.assertEqual(app._check_alert["kind"], "check")
        self.assertIn("将 军", self._canvas_texts())
        self.assertIn(("once", "check.wav"), self.backend.events)
        app.new_game()
        self.root.update()
        self.assertIsNone(app._check_alert)

    def test_check_sound_and_checkmate_sound(self):
        # 普通将军：只弹“将 军”并播放 check 音效
        self._custom_board([(0, 4, -E.KING), (9, 3, E.KING), (5, 0, E.ROOK)])
        app = self.app
        app._commit_move((5, 0, 5, 4))
        self.root.update()
        self._cancel_ai_delay()
        self.assertEqual(app._check_alert["kind"], "check")
        self.assertIn(("once", "check.wav"), self.backend.events)

        # 一步将死：播放 checkmate 音效，且不覆盖终局横幅
        self._custom_board([
            (0, 4, -E.KING), (9, 4, E.KING), (1, 0, E.ROOK),
            (4, 4, E.ROOK), (2, 2, E.HORSE), (2, 6, E.HORSE),
        ])
        self.backend.events.clear()
        app._commit_move((4, 4, 2, 4))
        self.root.update()
        self.assertTrue(app.game_over)
        self.assertEqual(app.game_result["reason"], "checkmate")
        self.assertIsNone(app._check_alert)
        self.assertIn(("once", "checkmate.wav"), self.backend.events)
        self.assertNotIn(("once", "capture.wav"), self.backend.events)

    def test_music_toggle_button(self):
        app = self.app
        app.music_btn.configure(text="声音：开")
        app.audio.start_bgm()
        self.assertEqual(app.music_btn.cget("text"), "声音：开")
        app.toggle_audio()
        self.assertEqual(app.music_btn.cget("text"), "声音：关")
        self.assertEqual(self.backend.events[-1], ("stop", ""))
        app.toggle_audio()
        self.assertEqual(app.music_btn.cget("text"), "声音：开")
        self.assertEqual(self.backend.events[-1], ("loop", "bgm.wav"))

    def test_master_format_does_not_show_predicted_move(self):
        info = {
            "difficulty": "hard", "depth": 4, "time": 2.8, "nodes": 50000,
            "used_net": True, "net_evals": 80,
            "prediction": {"notation": "炮二平五", "prob": 0.42},
        }
        text = self.app._format_ai_stats(info)
        self.assertNotIn("预判你走", text)
        self.assertNotIn("炮二平五", text)
        self.assertIn("深度 4", text)


if __name__ == "__main__":
    unittest.main()