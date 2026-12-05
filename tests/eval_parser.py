"""Метрика «доля верно разобранных» для статьи.

Запуск:  python -m tests.eval_parser          (LLM из .env, если настроена)
         python -m tests.eval_parser --rules  (только разбор по правилам)
         python -m tests.eval_parser --no-guard  (LLM без защиты от значений по умолчанию:
                                                  «голый» результат модели для статьи)
Фраза считается верной, если все 12 полей совпали с ожидаемыми
(interests сравниваются как множества, пустое = null).
"""
import json
import sys
from pathlib import Path

from core.loader import load_data
from llm.client import get_client
from llm.parser import FIELDS, parse_request


def same(field, got, want):
    if field == "interests":
        return set(got or []) == set(want or [])
    return got == want


def evaluate(client=None, path=None, guard=True):
    path = path or Path(__file__).with_name("phrases.json")
    phrases = json.loads(Path(path).read_text(encoding="utf-8"))
    data, ok, details = load_data(), 0, []
    for item in phrases:
        res = parse_request(item["text"], data, client, guard_defaults=guard)
        bad = [f for f in FIELDS
               if not same(f, res.request.get(f), item["expected"].get(f))]
        ok += not bad
        details.append((item["text"], res.source, bad, res.request, item["expected"]))
    return ok, len(phrases), details


if __name__ == "__main__":
    client = None if "--rules" in sys.argv else get_client()
    ok, total, details = evaluate(client, guard="--no-guard" not in sys.argv)
    for text, source, bad, got, want in details:
        if bad:
            print(f"✗ [{source}] {text}\n    не совпало: {bad}\n    получено: {got}\n    ожидалось: {want}")
    print(f"\nВерно разобрано: {ok} из {total} ({100 * ok / total:.0f}%)")
