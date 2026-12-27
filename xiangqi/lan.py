"""局域网对战：UDP 广播发现 + TCP 挑战/走棋协议。

设计目标：
- 纯标准库，不依赖 Tk / torch，方便单元测试。
- 同一局域网内自动发现（每 1.4 秒广播一次信标），也支持手动输入 IP:端口。
- 发现使用一段连续 UDP 端口（默认 39871 起 10 个），每个进程独占一个端口，
  这样同一台电脑开两个实例也能互相发现，不依赖 SO_REUSEADDR 的平台差异。
- 对局使用 TCP 长连接，消息按行分隔的 JSON；走法由界面层用规则引擎二次校验。
- 对局中支持认输（resign）以及求和/同意/拒绝和棋（draw_offer / draw_accept / draw_decline）。
"""
from __future__ import annotations

import json
import os
import queue
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Optional

MAGIC = "xiangqi-lan-v1"
RED = 1
BLACK = -1

DEFAULT_DISCOVERY_PORT = 39871
DEFAULT_TCP_PORT = 39872
PORT_SPAN = 10
BEACON_INTERVAL = 1.4
PEER_TIMEOUT = 6.0


class LanError(Exception):
    """局域网对战中的可展示错误。"""


def _encode(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


# ----------------------------------------------------------------------
# Windows 防火墙放行（首次配置需要管理员授权，之后记住结果）
# ----------------------------------------------------------------------
FIREWALL_TAG = "PY"
FIREWALL_RULE_PORTS_TCP = "39871-39881"
FIREWALL_RULE_PORTS_UDP = "39871-39880"


def _firewall_program_path() -> str:
    """返回当前 Python 解释器（pythonw.exe / python.exe）的真实可执行文件路径。"""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.windll.kernel32.GetModuleFileNameW(None, buf, 32768)
            if n:
                return os.path.abspath(buf.value)
        except Exception:
            pass
    return os.path.abspath(sys.executable)


def _firewall_marker_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "XiangqiLan", "fw_PY.flag")


def firewall_rule_ok() -> bool:
    """本机是否已完成过一次防火墙放行设置（且当前解释器路径未变）。"""
    if os.name != "nt":
        return True
    try:
        with open(_firewall_marker_path(), "r", encoding="utf-8") as f:
            saved = f.read().strip()
        return saved == os.path.normcase(_firewall_program_path())
    except OSError:
        return False


def _ps_single_quote(s: str) -> str:
    return s.replace("'", "''")


def ensure_firewall_rule(interactive: bool = True, force: bool = False) -> tuple[bool, str]:
    """请求管理员权限添加 Windows 防火墙放行规则。

    规则只针对当前游戏使用的解释器程序与联机端口（TCP 39871-39881 / UDP 39871-39880），
    同时清理该系统此前因用户点“取消”而产生的同程序入站阻止规则。
    成功返回 (True, ...)，用户取消 UAC 或失败返回 (False, 原因)。
    """
    if os.name != "nt":
        return True, "当前系统不需要设置 Windows 防火墙"
    if firewall_rule_ok() and not force:
        return True, "防火墙放行规则已就绪"

    prog = _firewall_program_path()
    norm_prog = os.path.normcase(prog)
    script_path = os.path.join(
        tempfile.gettempdir(),
        f"xq_lan_fw_py_{os.getpid()}.ps1",
    )
    tag = FIREWALL_TAG
    ps = f"""$ErrorActionPreference = 'Stop'
try {{
$prog = '{_ps_single_quote(prog)}'
$tag = '{tag}'
$lp = $prog.ToLower()
try {{
  $fw = New-Object -ComObject HNetCfg.FwPolicy2
  foreach($r in @($fw.Rules)) {{
    try {{
      if($r.Program -and $r.Program.ToLower() -eq $lp -and $r.Action -eq 0) {{ try {{ $fw.Rules.Remove($r.Name) }} catch {{}} }}
    }} catch {{}}
  }}
}} catch {{}}
$names = @("Xiangqi LAN $tag In TCP","Xiangqi LAN $tag In UDP","Xiangqi LAN $tag Out TCP","Xiangqi LAN $tag Out UDP")
foreach($n in $names){{ Get-NetFirewallRule -DisplayName $n -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue }}
New-NetFirewallRule -DisplayName $($names[0]) -Direction Inbound -Action Allow -Program $prog -Protocol TCP -LocalPort {FIREWALL_RULE_PORTS_TCP} -Profile Any -Enabled True | Out-Null
New-NetFirewallRule -DisplayName $($names[1]) -Direction Inbound -Action Allow -Program $prog -Protocol UDP -LocalPort {FIREWALL_RULE_PORTS_UDP} -Profile Any -Enabled True | Out-Null
New-NetFirewallRule -DisplayName $($names[2]) -Direction Outbound -Action Allow -Program $prog -Protocol TCP -RemotePort {FIREWALL_RULE_PORTS_TCP} -Profile Any -Enabled True | Out-Null
New-NetFirewallRule -DisplayName $($names[3]) -Direction Outbound -Action Allow -Program $prog -Protocol UDP -RemotePort {FIREWALL_RULE_PORTS_UDP} -Profile Any -Enabled True | Out-Null
exit 0
}} catch {{
  Write-Error $_.Exception.Message
  exit 1
}}
"""
    try:
        with open(script_path, "w", encoding="utf-8-sig") as f:
            f.write(ps)
    except OSError as exc:
        return False, f"无法写入临时脚本：{exc}"

    if not interactive:
        try:
            os.remove(script_path)
        except OSError:
            pass
        return False, "需要管理员授权添加防火墙规则"

    # 外层 PowerShell 用 runas 启动真正执行规则脚本的 PowerShell 并等待退出码
    inner_args = (
        f"@('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File','"
        f"{_ps_single_quote(script_path)}')"
    )
    launcher = (
        "$ErrorActionPreference='Stop';"
        "try {"
        f"$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList {inner_args} -WindowStyle Hidden -PassThru -Wait;"
        "exit $p.ExitCode"
        "} catch {"
        "Write-Output $_.Exception.Message; exit 1"
        "}"
    )
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", launcher],
            capture_output=True, text=True, timeout=120,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        try:
            os.remove(script_path)
        except OSError:
            pass
        return False, "添加防火墙规则超时，请重试"
    except OSError as exc:
        try:
            os.remove(script_path)
        except OSError:
            pass
        return False, f"无法启动 PowerShell：{exc}"
    finally:
        pass
    try:
        os.remove(script_path)
    except OSError:
        pass
    if res.returncode != 0:
        detail = (res.stdout or res.stderr or "").strip()
        if "canceled" in detail.lower() or "取消" in detail or "1223" in detail:
            return False, "已取消管理员授权，未修改防火墙规则"
        if len(detail) > 200:
            detail = detail[:200]
        return False, "添加防火墙规则失败" + (f"：{detail}" if detail else "，请确认在 UAC 提示中选择了“是”")

    marker = _firewall_marker_path()
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(norm_prog + "\n")
    except OSError:
        pass
    return True, "已放行：Windows 防火墙已允许本程序联机通信（TCP/UDP 39871-39881）"


def _local_ipv4s() -> list[str]:
    ips: set[str] = set()
    # 通过 UDP “连接” 获取默认出口网卡地址（不会真正发包）
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if ip and not ip.startswith("127.") and ip != "0.0.0.0")


def local_ipv4s() -> list[str]:
    """本机的局域网 IPv4 地址列表（界面展示用）。"""
    return _local_ipv4s()


def _broadcast_targets() -> list[str]:
    targets = {"255.255.255.255", "127.0.0.1"}
    for ip in _local_ipv4s():
        parts = ip.split(".")
        if len(parts) == 4 and not ip.startswith("169.254."):
            # 常见家庭/教室局域网都是 /24，定向广播比受限广播更容易穿过路由/防火墙
            targets.add(".".join(parts[:3] + ["255"]))
    return sorted(targets)


def _safe_close(sock: Optional[socket.socket]) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


class LanConnection:
    """一条已经建立的对局 TCP 长连接。"""

    def __init__(
        self,
        sock: socket.socket,
        peer_name: str,
        peer_pid: str,
        local_color: int,
        events: "queue.Queue",
    ):
        self.sock = sock
        self.peer_name = peer_name or "局域网玩家"
        self.peer_pid = peer_pid or ""
        self.local_color = RED if local_color == RED else BLACK
        self.remote_color = -self.local_color
        self.events = events
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._closed = False
        self._notified = False
        self.sock.settimeout(0.5)
        self._reader = threading.Thread(target=self._reader_loop, daemon=True, name="xiangqi-lan-reader")
        self._reader.start()

    @property
    def is_closed(self) -> bool:
        return self._closed

    def _notify_disconnected(self, reason: str) -> None:
        if self._notified or self._closed:
            return
        self._notified = True
        self.events.put(("lan_disconnected", self, reason))

    def _reader_loop(self) -> None:
        buf = bytearray()
        try:
            while not self._stop.is_set():
                try:
                    data = self.sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    if not self._closed and not self._stop.is_set():
                        self._notify_disconnected("与对手的连接中断")
                    return
                if not data:
                    if not self._closed and not self._stop.is_set():
                        self._notify_disconnected("对方已离开对局")
                    return
                buf.extend(data)
                if len(buf) > 65536:
                    if not self._closed and not self._stop.is_set():
                        self._notify_disconnected("收到的数据异常，连接已断开")
                    self.close(send_leave=False)
                    return
                while True:
                    idx = buf.find(b"\n")
                    if idx < 0:
                        break
                    line = bytes(buf[:idx])
                    del buf[:idx + 1]
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except Exception:
                        continue
                    if msg.get("magic") != MAGIC:
                        continue
                    typ = msg.get("type")
                    if typ == "move":
                        try:
                            move = (int(msg["fr"]), int(msg["fc"]), int(msg["tr"]), int(msg["tc"]))
                        except Exception:
                            self._notify_disconnected("收到无效着法，连接已断开")
                            self.close(send_leave=False)
                            return
                        self.events.put(("lan_move", self, move))
                    elif typ == "resign":
                        self.events.put(("lan_resign", self))
                    elif typ == "draw_offer":
                        self.events.put(("lan_draw_offer", self))
                    elif typ == "draw_accept":
                        self.events.put(("lan_draw_accept", self))
                    elif typ == "draw_decline":
                        self.events.put(("lan_draw_decline", self))
                    elif typ == "leave":
                        self._notify_disconnected("对方退出了对局")
                        self.close(send_leave=False)
                        return
        except Exception:
            if not self._closed and not self._stop.is_set():
                self._notify_disconnected("与对手的连接中断")

    def _send(self, obj: dict) -> bool:
        data = _encode(obj)
        with self._send_lock:
            if self._closed:
                return False
            try:
                self.sock.sendall(data)
                return True
            except OSError:
                return False

    def send_move(self, move) -> bool:
        """发送一步棋；返回 False 表示连接已不可用。"""
        return self._send({
            "magic": MAGIC, "type": "move",
            "fr": int(move[0]), "fc": int(move[1]), "tr": int(move[2]), "tc": int(move[3]),
        })

    def send_resign(self) -> bool:
        """向对方宣布认输。"""
        return self._send({"magic": MAGIC, "type": "resign"})

    def send_draw_offer(self) -> bool:
        """向对方提出和棋。"""
        return self._send({"magic": MAGIC, "type": "draw_offer"})

    def send_draw_accept(self) -> bool:
        """同意对方的和棋请求。"""
        return self._send({"magic": MAGIC, "type": "draw_accept"})

    def send_draw_decline(self) -> bool:
        """拒绝对方的和棋请求。"""
        return self._send({"magic": MAGIC, "type": "draw_decline"})

    def close(self, send_leave: bool = True) -> None:
        """主动关闭连接。send_leave=True 会先礼貌地通知对方退出。"""
        if self._closed:
            return
        if send_leave:
            self._send({"magic": MAGIC, "type": "leave"})
        self._closed = True
        self._stop.set()
        _safe_close(self.sock)


class IncomingChallenge:
    """对方发来、等待本机玩家确认的挑战。"""

    def __init__(self, node: "LanNode", sock: socket.socket, addr: tuple, peer_pid: str,
                 peer_name: str, challenger_color: int):
        self.node = node
        self.sock = sock
        self.addr = addr
        self.peer_pid = peer_pid
        self.peer_name = peer_name
        self.challenger_color = RED if challenger_color == RED else BLACK
        self.resolved = False
        self._lock = threading.Lock()

    def accept(self) -> Optional[LanConnection]:
        with self._lock:
            if self.resolved:
                return None
            self.resolved = True
        try:
            self.sock.settimeout(2.0)
            self.sock.sendall(_encode({"magic": MAGIC, "type": "accept", "name": self.node.name}))
            conn = LanConnection(
                self.sock, self.peer_name, self.peer_pid,
                -self.challenger_color, self.node.events,
            )
            self.node._forget_pending(self.sock)
            return conn
        except OSError:
            self.node._forget_pending(self.sock)
            _safe_close(self.sock)
            return None

    def decline(self) -> None:
        with self._lock:
            if self.resolved:
                return
            self.resolved = True
        try:
            self.sock.settimeout(1.0)
            self.sock.sendall(_encode({"magic": MAGIC, "type": "decline", "name": self.node.name}))
        except OSError:
            pass
        self.node._forget_pending(self.sock)
        _safe_close(self.sock)


class LanNode:
    """本机的局域网节点：广播发现 + TCP 监听 + 发起/接收挑战。"""

    def __init__(
        self,
        name: Optional[str] = None,
        events: Optional["queue.Queue"] = None,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        tcp_port: int = DEFAULT_TCP_PORT,
        span: int = PORT_SPAN,
    ):
        self.pid = uuid.uuid4().hex[:10]
        self.name = (name or f"玩家-{self.pid[:3].upper()}").strip()[:16] or f"玩家-{self.pid[:3].upper()}"
        self.events: "queue.Queue" = events if events is not None else queue.Queue()
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._peers: dict[str, dict] = {}
        self._pending: set[socket.socket] = set()
        self._challenge_busy = False
        self.error: Optional[str] = None

        span = max(1, int(span))
        self._discovery_ports = list(range(discovery_port, discovery_port + span))
        self.discovery_port: Optional[int] = None
        self._udp: Optional[socket.socket] = None
        last_exc: Optional[OSError] = None
        for port in self._discovery_ports:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.bind(("", port))
                s.settimeout(0.4)
                self._udp = s
                self.discovery_port = port
                break
            except OSError as exc:
                last_exc = exc
                try:
                    s.close()
                except OSError:
                    pass
        if self._udp is None:
            self.error = f"自动发现不可用（UDP 端口被占用）：{last_exc}"

        self.tcp_port: Optional[int] = None
        self._tcp: Optional[socket.socket] = None
        last_tcp_exc: Optional[OSError] = None
        for port in list(range(tcp_port, tcp_port + span)) + [0]:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind(("", port))
                s.listen(5)
                s.settimeout(0.4)
                self._tcp = s
                self.tcp_port = s.getsockname()[1]
                break
            except OSError as exc:
                last_tcp_exc = exc
                try:
                    s.close()
                except OSError:
                    pass
        if self._tcp is None or self.tcp_port is None:
            self._stop.set()
            if self._udp is not None:
                _safe_close(self._udp)
            raise LanError(f"无法监听联机端口：{last_tcp_exc}")

        self._send_sock: Optional[socket.socket] = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setblocking(False)
            self._send_sock = s
        except OSError:
            self._send_sock = None

        self._threads = [
            threading.Thread(target=self._accept_loop, daemon=True, name="xiangqi-lan-accept"),
        ]
        if self._udp is not None:
            self._threads.append(
                threading.Thread(target=self._discovery_loop, daemon=True, name="xiangqi-lan-discovery")
            )
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------------ 发现
    def _broadcast_beacon(self) -> None:
        if self._send_sock is None or self.tcp_port is None:
            return
        payload = _encode({
            "magic": MAGIC, "type": "beacon",
            "pid": self.pid, "name": self.name, "port": self.tcp_port,
        })
        targets = _broadcast_targets()
        for host in targets:
            for port in self._discovery_ports:
                try:
                    self._send_sock.sendto(payload, (host, port))
                except OSError:
                    pass

    def _discovery_loop(self) -> None:
        last_send = 0.0
        assert self._udp is not None
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last_send >= BEACON_INTERVAL:
                self._broadcast_beacon()
                last_send = now
            try:
                data, addr = self._udp.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            self._on_beacon(data, addr)

    def _on_beacon(self, data: bytes, addr: tuple) -> None:
        try:
            msg = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if msg.get("magic") != MAGIC or msg.get("type") != "beacon":
            return
        pid = str(msg.get("pid", ""))
        port = msg.get("port")
        if not pid or pid == self.pid or not isinstance(port, int) or not (1 <= port <= 65535):
            return
        name = str(msg.get("name", "未知玩家")).strip()[:16] or "未知玩家"
        with self._lock:
            self._peers[pid] = {
                "pid": pid, "name": name, "ip": addr[0], "port": port, "last": time.time(),
            }

    def get_peers(self) -> list[dict]:
        """返回当前在线的局域网对手（6 秒内收到过信标）。"""
        now = time.time()
        with self._lock:
            dead = [pid for pid, info in self._peers.items() if now - info["last"] > PEER_TIMEOUT]
            for pid in dead:
                self._peers.pop(pid, None)
            peers = [dict(info) for info in self._peers.values()]
        return sorted(peers, key=lambda p: (p["name"].lower(), p["ip"], p["port"]))

    # ------------------------------------------------------------------ TCP 接入
    def _accept_loop(self) -> None:
        assert self._tcp is not None
        while not self._stop.is_set():
            try:
                sock, addr = self._tcp.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            sock.settimeout(4.0)
            with self._lock:
                self._pending.add(sock)
            threading.Thread(target=self._handle_incoming, args=(sock, addr),
                             daemon=True, name="xiangqi-lan-incoming").start()

    def _forget_pending(self, sock: Optional[socket.socket]) -> None:
        if sock is None:
            return
        with self._lock:
            self._pending.discard(sock)

    def _handle_incoming(self, sock: socket.socket, addr: tuple) -> None:
        try:
            buf = bytearray()
            deadline = time.monotonic() + 4.0
            line: Optional[bytes] = None
            while not self._stop.is_set():
                idx = buf.find(b"\n")
                if idx >= 0:
                    line = bytes(buf[:idx])
                    break
                if time.monotonic() > deadline:
                    raise LanError("握手超时")
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    raise LanError("对方关闭了连接")
                buf.extend(chunk)
                if len(buf) > 8192:
                    raise LanError("握手数据过长")
            if line is None:
                raise LanError("节点已停止")
            msg = json.loads(line.decode("utf-8"))
            if msg.get("magic") != MAGIC or msg.get("type") != "challenge":
                raise LanError("无效的握手消息")
            pid = str(msg.get("pid", ""))
            if not pid or pid == self.pid:
                raise LanError("无效的挑战者")
            name = str(msg.get("name", "未知玩家")).strip()[:16] or "未知玩家"
            color = RED if msg.get("color") == RED else BLACK
            sock.settimeout(2.0)
            incoming = IncomingChallenge(self, sock, addr, pid, name, color)
            self.events.put(("lan_challenge", incoming))
        except Exception:
            self._forget_pending(sock)
            _safe_close(sock)

    # ------------------------------------------------------------------ 发起挑战
    def challenge(self, peer_pid: str, color: Optional[int] = None) -> None:
        """向自动发现列表中的某个对手发起挑战。"""
        peers = {p["pid"]: p for p in self.get_peers()}
        peer = peers.get(peer_pid)
        if peer is None:
            self.events.put(("lan_challenge_failed", "对手已离线，请刷新列表后重试"))
            return
        self._start_challenge(peer["ip"], peer["port"], peer["name"], color)

    def challenge_manual(self, host: str, port: int, color: Optional[int] = None) -> None:
        """手动连接指定地址（自动发现被防火墙挡住时的备选）。"""
        host = (host or "").strip()
        if not host:
            self.events.put(("lan_challenge_failed", "请输入对方 IP 地址"))
            return
        if not (1 <= int(port) <= 65535):
            self.events.put(("lan_challenge_failed", "端口必须在 1~65535 之间"))
            return
        self._start_challenge(host, int(port), f"{host}:{port}", color)

    def _start_challenge(self, ip: str, port: int, hint_name: str, color: Optional[int]) -> None:
        if self._stop.is_set():
            return
        with self._lock:
            if self._challenge_busy:
                self.events.put(("lan_challenge_failed", "正在等待上一个挑战的回应，请稍候"))
                return
            self._challenge_busy = True
        chosen = color if color in (RED, BLACK) else random.choice((RED, BLACK))
        threading.Thread(
            target=self._challenge_worker, args=(ip, port, hint_name, chosen),
            daemon=True, name="xiangqi-lan-challenge",
        ).start()

    def _challenge_worker(self, ip: str, port: int, hint_name: str, color: int) -> None:
        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2.5)
            with self._lock:
                self._pending.add(sock)
            try:
                sock.connect((ip, port))
            except OSError as exc:
                raise LanError(f"无法连接到 {ip}:{port}（{exc}）")
            sock.settimeout(0.4)
            try:
                sock.sendall(_encode({
                    "magic": MAGIC, "type": "challenge",
                    "pid": self.pid, "name": self.name, "color": color,
                }))
            except OSError:
                raise LanError("连接中断，挑战未发出")

            buf = bytearray()
            deadline = time.monotonic() + 60.0
            while not self._stop.is_set() and time.monotonic() < deadline:
                idx = buf.find(b"\n")
                if idx >= 0:
                    line = bytes(buf[:idx])
                    del buf[:idx + 1]
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except Exception:
                        raise LanError("对方回应格式错误")
                    if msg.get("magic") != MAGIC:
                        raise LanError("协议版本不匹配，请确认双方游戏版本一致")
                    typ = msg.get("type")
                    if typ == "accept":
                        name = str(msg.get("name") or hint_name).strip()[:16] or hint_name
                        sock.settimeout(0.5)
                        conn = LanConnection(sock, name, "", color, self.events)
                        self._forget_pending(sock)
                        sock = None
                        self.events.put(("lan_matched", conn))
                        return
                    if typ == "decline":
                        raise LanError(f"对方（{hint_name}）拒绝了挑战")
                    raise LanError("对方回应无效")
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    raise LanError("对方关闭了连接")
                buf.extend(chunk)
                if len(buf) > 8192:
                    raise LanError("回应数据异常")
            if self._stop.is_set():
                return
            raise LanError("对方没有回应（超时）")
        except LanError as exc:
            if not self._stop.is_set():
                self.events.put(("lan_challenge_failed", str(exc)))
        except Exception:
            if not self._stop.is_set():
                self.events.put(("lan_challenge_failed", "连接中断，挑战未完成"))
        finally:
            with self._lock:
                self._challenge_busy = False
            if sock is not None:
                self._forget_pending(sock)
                _safe_close(sock)

    # ------------------------------------------------------------------ 停止
    def stop(self) -> None:
        """停止发现与监听，并关闭尚未完成的挑战握手；不会关闭已经建立的对局连接。"""
        if self._stop.is_set():
            return
        self._stop.set()
        if self._udp is not None:
            _safe_close(self._udp)
        if self._send_sock is not None:
            _safe_close(self._send_sock)
        if self._tcp is not None:
            _safe_close(self._tcp)
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
        for sock in pending:
            _safe_close(sock)