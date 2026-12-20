"""HTTP-обёртка над Python-ядром. Слушает только localhost: наружу смотрит Go-сервис.

Запуск из корня проекта:  python -m service.server   (порт 8001, меняется через PORT)

Эндпоинты:
  GET  /health     -> {"ok": true, "places": 21, "llm": "GigaChatClient"}
  GET  /api/meta   -> хабы, теги и ограничения для формы на фронтенде
  POST /api/plan   -> {"text": "2 дня, 10 000 ₽, горы"}        (свободный текст, LLM)
                      или {"request": {"days": 2, ...}}        (форма, без LLM-разбора)
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.config import ALLOWED_TRANSPORT, DAYS_RANGE, TAGS
from core.loader import load_data
from core.planner import plan
from llm.client import get_client
from llm.narrator import narrate
from llm.parser import parse_request

MAX_BODY = 8 * 1024
MAX_TEXT = 600

DATA = load_data()          # один раз при старте, дальше только чтение
CLIENT = get_client()       # None = LLM не настроена, работают правила и шаблоны


def _answer(resp, parsed):
    nr = narrate(resp, DATA, CLIENT)
    return 200, {"status": resp["status"], "message": nr.text, "message_source": nr.source,
                 "plan": resp, "parsed": parsed, "problems": nr.problems}


def run_pipeline(body):
    """Текст или форма -> разбор -> ядро -> пересказ. Возвращает (http-код, словарь)."""
    if "request" in body:                                  # режим формы: LLM-разбор не нужен
        req = body["request"]
        if not isinstance(req, dict):
            return 400, {"status": "error", "message": "request должен быть объектом"}
        parsed = {"source": "form", "request": req, "errors": []}
    else:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            return 400, {"status": "error", "message": "Нужно поле text с запросом"}
        if len(text) > MAX_TEXT:
            return 400, {"status": "error", "message": f"Запрос длиннее {MAX_TEXT} символов"}
        pr = parse_request(text.strip(), DATA, CLIENT)
        parsed = {"source": pr.source, "request": pr.request, "errors": pr.errors}
        if pr.missing_fields:                              # не хватает данных: ядро не нужно
            return _answer({"status": "need_clarification",
                            "missing_fields": pr.missing_fields, "variants": []}, parsed)
    return _answer(plan(parsed["request"], DATA), parsed)


def meta():
    return {
        "hubs": [{"id": h.id, "name": h.name} for h in DATA.hubs()],
        "tags": TAGS, "transport": ALLOWED_TRANSPORT,
        "days_min": DAYS_RANGE[0], "days_max": DAYS_RANGE[1],
        "llm": type(CLIENT).__name__ if CLIENT else "none",
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"ok": True, "places": len(DATA.places),
                             "llm": type(CLIENT).__name__ if CLIENT else "none"})
        elif self.path == "/api/meta":
            self._send(200, meta())
        else:
            self._send(404, {"status": "error", "message": "не найдено"})

    def do_POST(self):
        if self.path != "/api/plan":
            return self._send(404, {"status": "error", "message": "не найдено"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return self._send(400, {"status": "error", "message": "пустое или слишком большое тело"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, UnicodeDecodeError):
            return self._send(400, {"status": "error", "message": "ожидался JSON-объект"})
        try:
            code, out = run_pipeline(body)
        except Exception as e:                      # сервис не должен падать из-за одного запроса
            self.log_error("pipeline: %r", e)
            code, out = 500, {"status": "error", "message": "внутренняя ошибка сервиса"}
        self._send(code, out)

    def log_message(self, fmt, *args):
        print("[py]", self.address_string(), fmt % args, flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    print(f"Python-сервис: http://127.0.0.1:{port}  (LLM: {meta()['llm']})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
