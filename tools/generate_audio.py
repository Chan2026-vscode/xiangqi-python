#!/usr/bin/env python3
"""生成中国象棋界面配乐与音效（纯标准库，离线可复现）。

输出到 assets/audio/：
  bgm.wav       循环背景音乐（古筝五声音阶 + 柔和长音）
  capture.wav   吃子音效
  check.wav     将军音效
  checkmate.wav 绝杀音效
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

SR = 22050
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "audio"

# 五声音阶：D 宫调（D E F# A B）
D4, E4, FS4, A4, B4 = 293.66, 329.63, 369.99, 440.00, 493.88
D5, E5, FS5, A5, B5 = 587.33, 659.25, 739.99, 880.00, 987.77
D3, A3 = 146.83, 220.00
D2 = 73.42


def _tone(freq: float, dur: float, amp: float = 0.3, attack: float = 0.008,
          decay: float = 4.0, vibrato: float = 0.0, harmonics: tuple[float, ...] = (1.0, 0.35, 0.16, 0.07)) -> list[float]:
    n = int(dur * SR)
    out = [0.0] * n
    for i in range(n):
        t = i / SR
        env = min(1.0, t / attack) * math.exp(-decay * t)
        phase_mod = 1.0 + vibrato * math.sin(2 * math.pi * 5.2 * t) * min(1.0, t * 3)
        v = 0.0
        for k, h in enumerate(harmonics, start=1):
            v += h * math.sin(2 * math.pi * freq * k * t * phase_mod)
        out[i] = v * env * amp
    return out


def _noise(dur: float, amp: float, seed: int = 7) -> list[float]:
    rng = random.Random(seed)
    n = int(dur * SR)
    out = [0.0] * n
    for i in range(n):
        t = i / SR
        out[i] = (rng.random() * 2 - 1) * math.exp(-28 * t) * amp
    return out


def _mix(buf: list[float], src: list[float], start: float, gain: float = 1.0) -> None:
    s = int(start * SR)
    for i, v in enumerate(src):
        j = s + i
        if 0 <= j < len(buf):
            buf[j] += v * gain


def _normalize(buf: list[float], peak: float) -> None:
    m = max(1e-9, max(abs(x) for x in buf))
    g = peak / m
    for i in range(len(buf)):
        buf[i] *= g


def _write_wav(path: Path, buf: list[float], peak: float = 0.55, fade: float = 0.01) -> None:
    _normalize(buf, peak)
    n = len(buf)
    fade_n = max(1, int(fade * SR))
    for i in range(min(fade_n, n // 2)):
        buf[i] *= i / fade_n
        buf[n - 1 - i] *= i / fade_n
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        frames = bytearray()
        for x in buf:
            frames += struct.pack("<h", max(-32767, min(32767, int(x * 32767))))
        w.writeframes(bytes(frames))


def make_bgm() -> list[float]:
    beat = 0.8
    total = 16 * beat  # 12.8 秒
    buf = [0.0] * int(total * SR)
    # 主旋律：每项 (频率, 拍数)
    melody = [
        (D4, 1), (E4, 0.5), (FS4, 0.5), (A4, 1), (B4, 1),
        (A4, 1), (FS4, 0.5), (E4, 0.5), (D4, 2),
        (FS4, 0.5), (A4, 0.5), (B4, 1), (D5, 1), (B4, 0.5), (A4, 0.5),
        (FS4, 1), (E4, 0.5), (D4, 0.5), (E4, 1), (D4, 1),
    ]
    pos = 0.0
    for freq, beats in melody:
        dur = beats * beat
        _mix(buf, _tone(freq, dur * 1.15, amp=0.36, attack=0.01, decay=2.6, vibrato=0.004), pos, 1.0)
        _mix(buf, _tone(freq * 2, dur * 0.6, amp=0.07, attack=0.005, decay=4.5), pos, 1.0)
        pos += dur
    # 低音与分解和弦，每拍一个轻柔拨弦
    chords = [
        (D3, A3, D4, A4), (D3, A3, D4, FS4), (B4 * 0.5, FS4 * 0.5, D4, A3),
        (D3, A3, E4, A4),
    ]
    for b in range(16):
        chord = chords[(b // 4) % len(chords)]
        note = chord[b % len(chord)]
        _mix(buf, _tone(note, 0.9, amp=0.10, attack=0.01, decay=4.0), b * beat, 1.0)
        _mix(buf, _tone(D2, 1.6, amp=0.20, attack=0.05, decay=1.2, harmonics=(1.0, 0.2)), b * beat, 1.0)
    # 简单回声
    delay = int(0.24 * SR)
    for i in range(len(buf) - delay - 1, delay, -1):
        buf[i] += buf[i - delay] * 0.12
    _write_wav(OUT / "bgm.wav", buf, peak=0.34, fade=0.02)
    return buf


def make_capture() -> list[float]:
    dur = 0.42
    buf = [0.0] * int(dur * SR)
    _mix(buf, _tone(520, 0.18, amp=0.50, attack=0.004, decay=12.0), 0.0)
    _mix(buf, _tone(300, 0.30, amp=0.55, attack=0.004, decay=9.0), 0.06)
    _mix(buf, _tone(120, 0.25, amp=0.55, attack=0.002, decay=14.0, harmonics=(1.0, 0.5, 0.2)), 0.0)
    _mix(buf, _noise(0.09, 0.35, seed=3), 0.0)
    _write_wav(OUT / "capture.wav", buf, peak=0.78)
    return buf


def make_check() -> list[float]:
    dur = 0.72
    buf = [0.0] * int(dur * SR)
    for i, (freq, start, amp) in enumerate([(392.0, 0.0, 0.45), (587.33, 0.14, 0.50)]):
        _mix(buf, _tone(freq, 0.55, amp=amp, attack=0.006, decay=4.2, harmonics=(1.0, 0.55, 0.3, 0.15)), start)
        _mix(buf, _tone(freq * 1.5, 0.35, amp=amp * 0.25, attack=0.004, decay=6.0), start)
    _mix(buf, _noise(0.08, 0.18, seed=11), 0.0)
    _write_wav(OUT / "check.wav", buf, peak=0.80)
    return buf


def make_checkmate() -> list[float]:
    dur = 1.15
    buf = [0.0] * int(dur * SR)
    # 低沉大鼓 + 铜锣和弦 + 上行提示音
    _mix(buf, _tone(82, 0.45, amp=0.75, attack=0.002, decay=8.0, harmonics=(1.0, 0.4, 0.2)), 0.0)
    _mix(buf, _noise(0.15, 0.35, seed=19), 0.0)
    for start, freq, amp in [(0.0, 196.0, 0.45), (0.0, 293.66, 0.40), (0.0, 392.0, 0.35),
                             (0.28, 587.33, 0.40), (0.46, 739.99, 0.38)]:
        _mix(buf, _tone(freq, 0.75, amp=amp, attack=0.006, decay=2.7,
                        harmonics=(1.0, 0.5, 0.28, 0.14)), start)
    _mix(buf, _tone(73.42, 1.0, amp=0.35, attack=0.01, decay=2.2, harmonics=(1.0, 0.3)), 0.0)
    _write_wav(OUT / "checkmate.wav", buf, peak=0.85)
    return buf


def main() -> None:
    make_bgm()
    make_capture()
    make_check()
    make_checkmate()
    for name in ("bgm.wav", "capture.wav", "check.wav", "checkmate.wav"):
        p = OUT / name
        print(f"{p.name}: {p.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()