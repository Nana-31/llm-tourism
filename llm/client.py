"""Единая точка вызова LLM: complete(system, user) -> str.

Остальной код (parser, narrator) не знает, какая именно модель под капотом.
Поменять модель = поменять переменные в .env, код не трогаем.

Бэкенды (LLM_BACKEND в .env):
  gigachat - GigaChat от Сбера (бесплатный freemium для физлиц, работает из России)
  openai   - любой сервис с OpenAI-совместимым API (OpenRouter, Groq, локальная
             Ollama и т.д.): нужны LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
  none     - без LLM: система работает на правилах (запасной вариант)
"""
import json
import os
import urllib.error
import urllib.request
from pathlib import Path


class LLMError(Exception):
    """Любая проблема с вызовом LLM (сеть, ключ, лимиты, пустой ответ)."""


def _load_dotenv(path=".env"):
    """Мини-загрузчик .env (чтобы не ставить лишних библиотек)."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class GigaChatClient:
    def __init__(self, credentials, model="GigaChat-2", scope="GIGACHAT_API_PERS",
                 ca_bundle=None, verify_ssl=True):
        self.credentials, self.model, self.scope = credentials, model, scope
        self.ca_bundle, self.verify_ssl = ca_bundle, verify_ssl

    def complete(self, system, user, temperature=0.0):
        try:
            from gigachat import GigaChat
            from gigachat.models import Chat, Messages, MessagesRole
        except ImportError as e:
            raise LLMError("не установлена библиотека: pip install gigachat") from e
        kwargs = dict(credentials=self.credentials, scope=self.scope, model=self.model)
        if self.ca_bundle:
            kwargs["ca_bundle_file"] = self.ca_bundle
        else:
            kwargs["verify_ssl_certs"] = self.verify_ssl
        payload = Chat(messages=[Messages(role=MessagesRole.SYSTEM, content=system),
                                 Messages(role=MessagesRole.USER, content=user)],
                       temperature=temperature or 0.01)   # у GigaChat 0 не всегда принимается
        try:
            with GigaChat(**kwargs) as giga:
                resp = giga.chat(payload)
            return resp.choices[0].message.content
        except Exception as e:            # SDK бросает разные исключения
            raise LLMError(f"GigaChat: {e}") from e


class OpenAICompatClient:
    def __init__(self, base_url, api_key, model, timeout=60):
        self.base_url, self.api_key = base_url.rstrip("/"), api_key
        self.model, self.timeout = model, timeout

    def complete(self, system, user, temperature=0.0):
        body = json.dumps({
            "model": self.model, "temperature": temperature,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
            return data["choices"][0]["message"]["content"]
        except (urllib.error.URLError, KeyError, IndexError, ValueError, TimeoutError) as e:
            raise LLMError(f"OpenAI-совместимый API: {e}") from e


def get_client():
    """Клиент по настройкам из .env / окружения. None = LLM не настроена."""
    _load_dotenv()
    backend = os.environ.get("LLM_BACKEND", "").lower()
    if not backend:
        if os.environ.get("GIGACHAT_CREDENTIALS"):
            backend = "gigachat"
        elif os.environ.get("LLM_API_KEY"):
            backend = "openai"
        else:
            backend = "none"
    if backend == "gigachat":
        return GigaChatClient(
            credentials=os.environ["GIGACHAT_CREDENTIALS"],
            model=os.environ.get("LLM_MODEL", "GigaChat-2"),
            scope=os.environ.get("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
            ca_bundle=os.environ.get("GIGACHAT_CA_BUNDLE") or None,
            verify_ssl=os.environ.get("GIGACHAT_VERIFY_SSL", "1") != "0")
    if backend == "openai":
        return OpenAICompatClient(os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"],
                                  os.environ["LLM_MODEL"])
    return None
