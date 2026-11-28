"""OpenAI 兼容 LLM 网关：连通性测试、对话与 JSON 输出。"""

import json
import re
import time
import urllib.error
import urllib.request


class LLMError(Exception):
    pass


def normalize_base_url(url):
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/chat/completions"):
        return url[:-len("/chat/completions")]
    if re.search(r"/v\d+$", url):
        return url
    return url + "/v1"


class LLMClient:
    def __init__(self, config, timeout=None):
        self.config = config or {}
        self.base_url = normalize_base_url(self.config.get("base_url"))
        self.api_key = self.config.get("api_key") or ""
        self.model = self.config.get("model") or ""
        self.timeout = timeout or self.config.get("timeout") or 120

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        return headers

    def _request(self, path, payload=None, timeout=None, method=None):
        if not self.base_url:
            raise LLMError("未配置 LLM 地址")
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=self._headers(), method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip().startswith(("{", "[")) else raw
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:800]
            raise LLMError("LLM HTTP %s：%s" % (exc.code, detail))
        except urllib.error.URLError as exc:
            raise LLMError("无法连接 LLM（%s）：%s" % (self.base_url, exc.reason))
        except (TimeoutError, OSError) as exc:
            raise LLMError("LLM 请求失败：%s" % exc)

    def list_models(self, timeout=None):
        result = self._request("/models", timeout=timeout)
        data = (result or {}).get("data") if isinstance(result, dict) else None
        return [item.get("id") for item in (data or []) if item.get("id")]

    def chat(self, messages, model=None, temperature=None, max_tokens=None, timeout=None):
        model = model or self.model
        if not model:
            raise LLMError("未配置 LLM 模型名")
        payload = {"model": model, "messages": messages, "stream": False}
        temperature = temperature if temperature is not None else self.config.get("temperature")
        if temperature is not None and temperature != "":
            payload["temperature"] = temperature
        max_tokens = max_tokens if max_tokens is not None else self.config.get("max_tokens")
        if max_tokens is not None and max_tokens != "":
            payload["max_tokens"] = max_tokens
        result = self._request("/chat/completions", payload, timeout=timeout)
        try:
            return result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("LLM 返回格式异常：%s" % str(result)[:500])

    def chat_json(self, messages, model=None, timeout=None):
        text = self.chat(messages, model=model, timeout=timeout)
        return parse_json_text(text)


def parse_json_text(text):
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise LLMError("无法从 LLM 输出解析 JSON：%s" % text[:400])


def test(config, timeout=8):
    """控制台用的连通性测试，失败时回退到最小对话请求。"""
    client = LLMClient(config, timeout=timeout)
    started = time.time()
    result = {
        "base_url": client.base_url or (config or {}).get("base_url", ""),
        "model": client.model,
        "ok": False,
        "latency_ms": None,
        "models": [],
        "error": "",
        "mode": "",
    }
    if not client.base_url:
        result["error"] = "未配置 base_url"
        return result
    try:
        result["models"] = client.list_models(timeout=timeout)
        result["mode"] = "models"
        result["ok"] = True
        result["latency_ms"] = int((time.time() - started) * 1000)
        return result
    except LLMError as exc:
        first_error = str(exc)
    if client.model:
        try:
            client.chat([{"role": "user", "content": "只回复 OK"}],
                        max_tokens=8, timeout=timeout)
            result["mode"] = "chat"
            result["ok"] = True
            result["latency_ms"] = int((time.time() - started) * 1000)
            return result
        except LLMError as exc:
            result["error"] = "%s；%s" % (first_error, exc)
            return result
    result["error"] = first_error
    return result
