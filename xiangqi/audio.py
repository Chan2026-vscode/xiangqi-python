"""配乐与音效播放（优先使用 Windows 自带 winsound，无第三方依赖）。

- 背景音乐循环播放；播放吃子/将军/绝杀音效时短暂让出音频通道，音效结束后自动恢复配乐。
- 非 Windows 或缺少音频设备时自动降级为静音，不影响游戏运行。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
AUDIO_DIR = ROOT_DIR / "assets" / "audio"

SFX_FILES = {
    "capture": "capture.wav",
    "check": "check.wav",
    "checkmate": "checkmate.wav",
}
# 与 tools/generate_audio.py 生成的文件时长保持一致（毫秒）
SFX_DURATIONS_MS = {
    "capture": 420,
    "check": 720,
    "checkmate": 1150,
}


class _NullBackend:
    def play_loop(self, path: Path) -> None:
        pass

    def play_once(self, path: Path) -> None:
        pass

    def stop(self) -> None:
        pass


class _WinsoundBackend:
    def __init__(self) -> None:
        import winsound  # type: ignore
        self._ws = winsound

    def play_loop(self, path: Path) -> None:
        self._ws.PlaySound(str(path), self._ws.SND_FILENAME | self._ws.SND_ASYNC | self._ws.SND_LOOP)

    def play_once(self, path: Path) -> None:
        self._ws.PlaySound(str(path), self._ws.SND_FILENAME | self._ws.SND_ASYNC)

    def stop(self) -> None:
        self._ws.PlaySound(None, 0)


def _make_backend():
    if sys.platform == "win32":
        try:
            return _WinsoundBackend()
        except Exception:
            return _NullBackend()
    return _NullBackend()


class AudioManager:
    """管理循环配乐与三个事件音效。可注入 backend 便于测试。"""

    def __init__(
        self,
        root=None,
        enabled: bool = True,
        audio_dir: Path | None = None,
        backend=None,
    ) -> None:
        self.root = root
        self.enabled = bool(enabled)
        self.audio_dir = Path(audio_dir) if audio_dir else AUDIO_DIR
        self.backend = backend if backend is not None else (_make_backend() if self.enabled else _NullBackend())
        self._music_on = False
        self._resume_job = None

    @property
    def bgm_path(self) -> Path:
        return self.audio_dir / "bgm.wav"

    def sfx_path(self, name: str) -> Path:
        return self.audio_dir / SFX_FILES.get(name, "")

    def _cancel_resume(self) -> None:
        job = self._resume_job
        self._resume_job = None
        if job is not None and self.root is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass

    def _play_loop(self) -> None:
        if not self.enabled or not self._music_on:
            return
        if not self.bgm_path.exists():
            return
        try:
            self.backend.play_loop(self.bgm_path)
        except Exception:
            pass

    def start_bgm(self) -> None:
        self._music_on = True
        self._cancel_resume()
        self._play_loop()

    def stop_bgm(self) -> None:
        self._music_on = False
        self._cancel_resume()
        try:
            self.backend.stop()
        except Exception:
            pass

    def play_sfx(self, name: str) -> None:
        """播放一次音效，结束后若配乐开启则恢复循环。"""
        path = self.sfx_path(name)
        if not self.enabled or name not in SFX_FILES or not path.exists():
            return
        self._cancel_resume()
        try:
            self.backend.play_once(path)
        except Exception:
            return
        if self.root is not None and self._music_on:
            delay = SFX_DURATIONS_MS.get(name, 600) + 100
            try:
                self._resume_job = self.root.after(delay, self._resume_bgm)
            except Exception:
                self._resume_job = None

    def _resume_bgm(self) -> None:
        self._resume_job = None
        if self.enabled and self._music_on:
            self._play_loop()

    def toggle(self) -> bool:
        """开关全部声音；返回切换后的状态（True=开启）。"""
        if self.enabled:
            self.enabled = False
            self._music_on = False
            self._cancel_resume()
            try:
                self.backend.stop()
            except Exception:
                pass
        else:
            self.enabled = True
            self._music_on = True
            self._play_loop()
        return self.enabled

    def close(self) -> None:
        self.stop_bgm()