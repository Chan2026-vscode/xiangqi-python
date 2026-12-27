"""局域网对战协议测试：自动发现、挑战/接受/拒绝、手动连接、走法收发与断开。"""
from __future__ import annotations

import queue
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from xiangqi.lan import BLACK, LanNode, RED

_port_counter = 45000


def _next_base() -> int:
    global _port_counter
    _port_counter += 20
    return _port_counter


def _wait_event(q: "queue.Queue", kind: str, timeout: float = 6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            ev = q.get(timeout=0.1)
        except queue.Empty:
            continue
        if ev and ev[0] == kind:
            return ev
    raise AssertionError(f"等待事件 {kind} 超时")


def _wait_peer(node: LanNode, pid: str, timeout: float = 6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for p in node.get_peers():
            if p["pid"] == pid:
                return p
        time.sleep(0.1)
    raise AssertionError("自动发现超时")


class TestLan(unittest.TestCase):
    def setUp(self):
        self.base = _next_base()
        self.nodes: list[LanNode] = []
        self.conns = []

    def tearDown(self):
        for c in self.conns:
            try:
                c.close(send_leave=False)
            except Exception:
                pass
        for n in self.nodes:
            try:
                n.stop()
            except Exception:
                pass

    def _node(self, name: str, base: int | None = None, events: "queue.Queue | None" = None):
        b = self.base if base is None else base
        node = LanNode(name=name, events=events, discovery_port=b, tcp_port=b, span=10)
        self.nodes.append(node)
        return node

    def test_discover_challenge_and_moves(self):
        qa, qb = queue.Queue(), queue.Queue()
        a = self._node("红方玩家", events=qa)
        b = self._node("黑方玩家", events=qb)
        self.assertIsNotNone(a.discovery_port)
        self.assertIsNotNone(b.discovery_port)
        self.assertNotEqual(a.discovery_port, b.discovery_port)

        pa = _wait_peer(a, b.pid)
        pb = _wait_peer(b, a.pid)
        self.assertEqual(pa["name"], "黑方玩家")
        self.assertEqual(pb["name"], "红方玩家")
        self.assertEqual(pa["port"], b.tcp_port)

        a.challenge(b.pid, color=RED)
        ev = _wait_event(qb, "lan_challenge")
        incoming = ev[1]
        self.assertEqual(incoming.peer_name, "红方玩家")
        self.assertEqual(incoming.challenger_color, RED)
        conn_b = incoming.accept()
        self.assertIsNotNone(conn_b)
        self.conns.append(conn_b)
        self.assertEqual(conn_b.local_color, BLACK)
        self.assertEqual(conn_b.remote_color, RED)

        ev = _wait_event(qa, "lan_matched")
        conn_a = ev[1]
        self.conns.append(conn_a)
        self.assertEqual(conn_a.local_color, RED)
        self.assertEqual(conn_a.peer_name, "黑方玩家")

        move1 = (7, 1, 7, 4)
        self.assertTrue(conn_a.send_move(move1))
        ev = _wait_event(qb, "lan_move")
        self.assertIs(ev[1], conn_b)
        self.assertEqual(ev[2], move1)

        move2 = (2, 7, 2, 4)
        self.assertTrue(conn_b.send_move(move2))
        ev = _wait_event(qa, "lan_move")
        self.assertIs(ev[1], conn_a)
        self.assertEqual(ev[2], move2)

        conn_a.close(send_leave=True)
        ev = _wait_event(qb, "lan_disconnected")
        self.assertIs(ev[1], conn_b)
        self.assertIn("退出", ev[2])

    def test_decline_challenge(self):
        qa, qb = queue.Queue(), queue.Queue()
        a = self._node("甲", events=qa)
        b = self._node("乙", events=qb)
        _wait_peer(a, b.pid)
        _wait_peer(b, a.pid)
        a.challenge(b.pid)
        incoming = _wait_event(qb, "lan_challenge")[1]
        incoming.decline()
        ev = _wait_event(qa, "lan_challenge_failed")
        self.assertIn("拒绝", ev[1])

    def test_manual_connect_without_discovery(self):
        qa, qb = queue.Queue(), queue.Queue()
        # 两个节点使用互不重叠的发现端口段，验证手动 IP:端口 连接
        a = self._node("手动甲", base=self.base, events=qa)
        b = self._node("手动乙", base=self.base + 30, events=qb)
        self.assertEqual(a.get_peers(), [])
        a.challenge_manual("127.0.0.1", b.tcp_port, color=BLACK)
        incoming = _wait_event(qb, "lan_challenge")[1]
        self.assertEqual(incoming.challenger_color, BLACK)
        conn_b = incoming.accept()
        self.conns.append(conn_b)
        self.assertEqual(conn_b.local_color, RED)
        ev = _wait_event(qa, "lan_matched")
        conn_a = ev[1]
        self.conns.append(conn_a)
        self.assertEqual(conn_a.local_color, BLACK)
        self.assertEqual(conn_a.peer_name, "手动乙")

    def test_resign_and_draw_control_messages(self):
        qa, qb = queue.Queue(), queue.Queue()
        a = self._node("控制甲", events=qa)
        b = self._node("控制乙", events=qb)
        _wait_peer(a, b.pid)
        _wait_peer(b, a.pid)
        a.challenge(b.pid, color=RED)
        incoming = _wait_event(qb, "lan_challenge")[1]
        conn_b = incoming.accept()
        self.conns.append(conn_b)
        conn_a = _wait_event(qa, "lan_matched")[1]
        self.conns.append(conn_a)

        # 认输消息
        self.assertTrue(conn_a.send_resign())
        ev = _wait_event(qb, "lan_resign")
        self.assertIs(ev[1], conn_b)

        # 求和 / 拒绝 / 求和 / 同意
        self.assertTrue(conn_a.send_draw_offer())
        ev = _wait_event(qb, "lan_draw_offer")
        self.assertIs(ev[1], conn_b)
        self.assertTrue(conn_b.send_draw_decline())
        ev = _wait_event(qa, "lan_draw_decline")
        self.assertIs(ev[1], conn_a)
        self.assertTrue(conn_b.send_draw_offer())
        ev = _wait_event(qa, "lan_draw_offer")
        self.assertIs(ev[1], conn_a)
        self.assertTrue(conn_a.send_draw_accept())
        ev = _wait_event(qb, "lan_draw_accept")
        self.assertIs(ev[1], conn_b)

    def test_challenge_offline_and_invalid_manual(self):
        qa = queue.Queue()
        a = self._node("甲", events=qa)
        a.challenge("no-such-peer", color=RED)
        ev = _wait_event(qa, "lan_challenge_failed")
        self.assertIn("离线", ev[1])

        a.challenge_manual("", 39872)
        ev = _wait_event(qa, "lan_challenge_failed")
        self.assertIn("IP", ev[1])

        a.challenge_manual("127.0.0.1", 70000)
        ev = _wait_event(qa, "lan_challenge_failed")
        self.assertIn("端口", ev[1])


if __name__ == "__main__":
    unittest.main()