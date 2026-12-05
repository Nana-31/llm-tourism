"""Консольный интерфейс: текст туриста -> разбор (LLM) -> ядро -> пересказ (LLM).

Запуск:  python main.py
Команды: /new начать заново, /json показать ответ ядра, /exit выйти.
Без настроенной LLM (.env) работает на правилах и шаблонах.
"""
import json

from core.loader import load_data
from core.planner import plan
from llm.client import get_client
from llm.narrator import narrate
from llm.parser import parse_request


def main():
    data = load_data()
    client = get_client()
    print("Планировщик маршрутов по Ингушетии. "
          + ("LLM подключена." if client else "LLM не настроена, работаю на правилах."))
    print("Опишите поездку: сколько дней, бюджет, откуда стартуете, что интересно. /exit для выхода.\n")
    state, last = {}, None
    while True:
        try:
            text = input("Вы: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text == "/exit":
            break
        if text == "/new":
            state, last = {}, None
            print("Начинаем заново.\n")
            continue
        if text == "/json":
            print(json.dumps(last, ensure_ascii=False, indent=2) if last else "Пока нет ответа.")
            continue
        parsed = parse_request(text, data, client)
        state.update(parsed.request)               # уточнения дополняют запрос
        last = plan(state, data)
        result = narrate(last, data, client)
        print(f"\nБот: {result.text}\n")


if __name__ == "__main__":
    main()
