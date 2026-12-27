"""界面回归测试：局域网对战中的认输与求和/和棋。"""
import tkinter as tk
import unittest
from unittest import mock

from xiangqi import engine as E
from xiangqi import gui as G
from xiangqi.gui import XiangqiGUI


class FakeLanConnection:
    """替代真实 TCP 连接，记录界面发出的控制消息。"""

    def __init__(self, local_color=E.RED, peer_name="对手小王"):
        self.local_color = local_color
        self.remote_color = -local_color
        self.peer_name = peer_name
        self.sent = []
        self.fail = set()
        self.closed = []
        self.is_closed = False

    def _record(self, name):
        self.sent.append(name)
        return name not in self.fail

    def send_move(self, move):
        return self._record(("move", move))

    def send_resign(self):
        return self._record("resign")

    def send_draw_offer(self):
        return self._record("draw_offer")

    def send_draw_accept(self):
        return self._record("draw_accept")

    def send_draw_decline(self):
        return self._record("draw_decline")

    def close(self, send_leave=True):
        self.closed.append(send_leave)
        self.is_closed = True


class LanActionsGuiTests(unittest.TestCase):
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

    def _start_lan(self, color=E.RED, name="对手小王"):
        conn = FakeLanConnection(local_color=color, peer_name=name)
        self.app._start_lan_game(conn)  # type: ignore[arg-type]
        self.root.update()
        return conn

    def _visible_action_texts(self):
        actions = self.app.new_btn.master
        return [w.cget("text") for w in actions.pack_slaves()]

    def test_action_row_switches_between_ai_and_lan(self):
        self.assertEqual(self._visible_action_texts(), ["重新开局", "悔棋", "提示"])
        conn = self._start_lan(E.BLACK, "同桌")
        self.assertEqual(self._visible_action_texts(), ["认输", "求和", "提示"])
        self.assertEqual(str(self.app.lan_resign_btn.cget("state")), "normal")
        self.assertEqual(str(self.app.lan_draw_btn.cget("state")), "normal")
        self.assertIn("求和需对方同意", self.app.shortcut_label.cget("text"))
        self.assertIn("你执黑方", self.app.diff_desc.cget("text"))
        self.app._exit_lan_mode(notify_peer=True)
        self.root.update()
        self.assertEqual(self._visible_action_texts(), ["重新开局", "悔棋", "提示"])
        self.assertTrue(conn.closed)
        self.assertIn("Ctrl+Z", self.app.shortcut_label.cget("text"))

    def test_local_resign_with_confirm_and_send_failure(self):
        conn = self._start_lan(E.RED, "小李")
        with mock.patch.object(G.messagebox, "askyesno", return_value=False) as ask:
            self.app.lan_resign()
        ask.assert_called_once()
        self.assertEqual(conn.sent, [])
        self.assertFalse(self.app.game_over)

        with mock.patch.object(G.messagebox, "askyesno", return_value=True):
            self.app.lan_resign()
        self.assertEqual(conn.sent, ["resign"])
        self.assertTrue(self.app.game_over)
        res = self.app.game_result
        self.assertEqual(res["winner"], E.BLACK)
        self.assertEqual(res["reason"], "resign")
        self.assertEqual(res["title"], "黑方胜")
        self.assertIn("你已认输", res["subtitle"])
        self.assertIn("小李", res["subtitle"])
        for btn in (self.app.lan_resign_btn, self.app.lan_draw_btn, self.app.hint_btn):
            self.assertEqual(str(btn.cget("state")), "disabled")
        # 终局后再点求和/认输不会发消息
        self.app.lan_offer_draw()
        self.assertEqual(conn.sent, ["resign"])

        # 发送失败：标记断线并恢复禁用状态
        self.app._exit_lan_mode(notify_peer=False)
        conn2 = self._start_lan(E.RED, "断线对手")
        conn2.fail.add("resign")
        with mock.patch.object(G.messagebox, "askyesno", return_value=True):
            self.app.lan_resign()
        self.assertIsNotNone(self.app.lan_error)
        self.assertFalse(self.app.game_over)
        self.assertEqual(str(self.app.lan_resign_btn.cget("state")), "disabled")
        self.assertEqual(str(self.app.lan_draw_btn.cget("state")), "disabled")

    def test_incoming_resign_gives_local_win(self):
        conn = self._start_lan(E.BLACK, "对手甲")
        self.app._on_lan_resign(conn)
        self.assertTrue(self.app.game_over)
        res = self.app.game_result
        self.assertEqual(res["winner"], E.BLACK)
        self.assertEqual(res["reason"], "resign")
        self.assertEqual(res["title"], "黑方胜")
        self.assertIn("对手", res["subtitle"])
        self.assertIn("你赢了", res["subtitle"])
        self.assertEqual(conn.sent, [])
        self.assertEqual(str(self.app.lan_resign_btn.cget("state")), "disabled")

    def test_offer_draw_decline_then_accept(self):
        conn = self._start_lan(E.RED, "对手乙")
        self.app.lan_offer_draw()
        self.assertEqual(conn.sent, ["draw_offer"])
        self.assertEqual(self.app.lan_draw_pending, "sent")
        self.assertEqual(self.app.lan_draw_btn.cget("text"), "已求和")
        self.assertEqual(str(self.app.lan_draw_btn.cget("state")), "disabled")
        self.assertIn("求和", self.app.status_sub.cget("text"))
        self.assertIn("等待", self.app.status_sub.cget("text"))
        # 等待期间再次点击不会重复发送
        self.app.lan_offer_draw()
        self.assertEqual(conn.sent, ["draw_offer"])

        # 对手拒绝：恢复“求和”按钮并弹窗告知
        with mock.patch.object(G.messagebox, "showinfo") as info:
            self.app._on_lan_draw_decline(conn)
        info.assert_called_once()
        self.assertFalse(self.app.game_over)
        self.assertIsNone(self.app.lan_draw_pending)
        self.assertEqual(self.app.lan_draw_btn.cget("text"), "求和")
        self.assertEqual(str(self.app.lan_draw_btn.cget("state")), "normal")

        # 再次求和，对手同意 -> 和棋
        self.app.lan_offer_draw()
        self.assertEqual(conn.sent, ["draw_offer", "draw_offer"])
        self.app._on_lan_draw_accept(conn)
        self.assertTrue(self.app.game_over)
        res = self.app.game_result
        self.assertEqual(res["winner"], 0)
        self.assertEqual(res["reason"], "agreed_draw")
        self.assertEqual(res["title"], "和棋")
        self.assertIn("双方同意和棋", res["subtitle"])
        self.assertIsNone(self.app.lan_draw_pending)
        for btn in (self.app.lan_resign_btn, self.app.lan_draw_btn, self.app.hint_btn):
            self.assertEqual(str(btn.cget("state")), "disabled")

    def test_incoming_draw_offer_decline_accept_and_simultaneous(self):
        conn = self._start_lan(E.RED, "对手丙")
        with mock.patch.object(G.messagebox, "askyesno", return_value=False) as ask:
            self.app._on_lan_draw_offer(conn)
        ask.assert_called_once()
        self.assertEqual(conn.sent, ["draw_decline"])
        self.assertFalse(self.app.game_over)
        self.assertIsNone(self.app.lan_draw_pending)
        self.assertEqual(str(self.app.lan_draw_btn.cget("state")), "normal")

        with mock.patch.object(G.messagebox, "askyesno", return_value=True):
            self.app._on_lan_draw_offer(conn)
        self.assertEqual(conn.sent, ["draw_decline", "draw_accept"])
        self.assertTrue(self.app.game_over)
        res = self.app.game_result
        self.assertEqual(res["winner"], 0)
        self.assertEqual(res["reason"], "agreed_draw")
        self.assertEqual(res["title"], "和棋")

        # 双方同时求和：不再弹窗，直接互相同意并判和
        self.app._exit_lan_mode(notify_peer=False)
        conn2 = self._start_lan(E.RED, "对手丁")
        self.app.lan_offer_draw()
        with mock.patch.object(G.messagebox, "askyesno") as ask2:
            self.app._on_lan_draw_offer(conn2)
        ask2.assert_not_called()
        self.assertEqual(conn2.sent, ["draw_offer", "draw_accept"])
        self.assertTrue(self.app.game_over)
        self.assertIn("同时求和", self.app.game_result["subtitle"])


if __name__ == "__main__":
    unittest.main()