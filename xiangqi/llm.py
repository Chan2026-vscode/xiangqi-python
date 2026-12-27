"""外部大模型（OpenAI 兼容接口）配置与请求。配置自动保存到 JSON。"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://api.openai.com/v1/chat/completions"
# 请求失败时自动重试（404 / 401 / 402 除外）：最多 5 次，每次间隔 2 秒
RETRY_MAX = 5
RETRY_INTERVAL = 2.0
NO_RETRY_HTTP = (401, 402, 404)


class LLMError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False, http_status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.http_status = http_status


def config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "XiangqiCpp" / "llm_config.json"
    return Path.home() / ".xiangqi_llm.json"


def default_config() -> dict[str, str]:
    return {"api_key": "", "url": DEFAULT_URL, "model": ""}


def load_config() -> dict[str, str]:
    cfg = default_config()
    path = config_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in ("api_key", "url", "model"):
                    val = data.get(key)
                    if isinstance(val, str):
                        cfg[key] = val
    except Exception:
        pass
    if not cfg["url"].strip():
        cfg["url"] = DEFAULT_URL
    return cfg


def save_config(cfg: dict[str, str]) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "api_key": str(cfg.get("api_key", "")),
        "url": str(cfg.get("url", "")).strip() or DEFAULT_URL,
        "model": str(cfg.get("model", "")).strip(),
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def normalize_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        u = DEFAULT_URL
    if "://" not in u:
        u = "https://" + u
    u = u.rstrip("/")
    low = u.lower()
    if low.endswith("/chat/completions"):
        return u
    rest = u.split("://", 1)[1]
    slash = rest.find("/")
    if slash < 0 or rest[slash + 1:].strip("/") == "":
        return u + "/v1/chat/completions"
    return u + "/chat/completions"


def _extract_content(data: dict) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            raise LLMError(str(err["message"]), retryable=True)
        raise LLMError("响应中没有 choices", retryable=True)
    first = choices[0]
    if not isinstance(first, dict):
        raise LLMError("响应格式不正确", retryable=True)
    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            if parts:
                return "\n".join(parts).strip()
    text = first.get("text")
    if isinstance(text, str):
        return text.strip()
    raise LLMError("响应中没有可读文本", retryable=True)


def _chat_once(cfg: dict[str, str], prompt: str, timeout: float,
               system: str | None) -> str:
    api_key = str(cfg.get("api_key", "")).strip()
    model = str(cfg.get("model", "")).strip()
    url = normalize_url(str(cfg.get("url", "")))
    if not api_key:
        raise LLMError("请先填写 API Key", retryable=False)
    if not model:
        raise LLMError("请先填写大模型 ID", retryable=False)
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 900,
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        status = int(getattr(exc, "code", 0) or 0)
        retryable = status not in NO_RETRY_HTTP
        raise LLMError(f"HTTP {status}：{detail or exc.reason}", retryable=retryable,
                       http_status=status) from exc
    except urllib.error.URLError as exc:
        raise LLMError(f"网络连接失败：{exc.reason}", retryable=True) from exc
    except Exception as exc:
        raise LLMError(f"请求失败：{exc}", retryable=True) from exc
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise LLMError(f"响应不是有效 JSON：{raw[:300]}", retryable=True) from exc
    if isinstance(data, dict) and data.get("error"):
        err = data["error"]
        if isinstance(err, dict) and err.get("message"):
            raise LLMError(str(err["message"]), retryable=True)
        raise LLMError(str(err), retryable=True)
    if not isinstance(data, dict):
        raise LLMError("响应格式不正确", retryable=True)
    return _extract_content(data)


def chat(cfg: dict[str, str], prompt: str, timeout: float = 30.0,
         system: str | None = None, cancel_event=None) -> str:
    """请求外部大模型；除 HTTP 401/402/404 外，失败最多自动重试 5 次，每次间隔 2 秒。"""
    last_exc: LLMError | None = None
    for attempt in range(RETRY_MAX + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise LLMError("已取消", retryable=False)
        try:
            return _chat_once(cfg, prompt, timeout, system)
        except LLMError as exc:
            last_exc = exc
            if not exc.retryable:
                raise
            if attempt >= RETRY_MAX:
                raise LLMError(f"{exc}（已自动重试{RETRY_MAX}次）", retryable=False) from exc
            if cancel_event is not None:
                if cancel_event.wait(RETRY_INTERVAL):
                    raise LLMError("已取消", retryable=False)
            else:
                time.sleep(RETRY_INTERVAL)
    raise last_exc if last_exc is not None else LLMError("请求失败", retryable=False)


def _find_move_from_numbers(text: str, legal_set: set[tuple[int, int, int, int]]):
    nums = [int(x) for x in re.findall(r"-?\d+", text)[:24]]
    for i in range(len(nums) - 3):
        cand = (nums[i], nums[i + 1], nums[i + 2], nums[i + 3])
        if cand in legal_set:
            return cand
    return None


def parse_move_reply(reply: str, legal_moves, notations=None):
    """从大模型回复中解析一个合法着法；支持 MOVE r c r c、坐标数字或中文记谱。"""
    legal = [tuple(m) for m in legal_moves]
    legal_set = set(legal)
    text = reply or ""
    match = re.search(r"MOVE", text, re.I)
    if match:
        found = _find_move_from_numbers(text[match.end():], legal_set)
        if found is not None:
            return found
    found = _find_move_from_numbers(text, legal_set)
    if found is not None:
        return found
    if notations:
        best = None
        best_len = 0
        for move, note in zip(legal, notations):
            if note and note in text and len(note) > best_len:
                best = move
                best_len = len(note)
        if best is not None:
            return best
    return None