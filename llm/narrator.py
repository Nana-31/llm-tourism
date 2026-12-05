"""Пересказ ответа ядра человеческим языком (контракт данных, разделы 4-6).

narrate(response, data, client) -> NarrationResult

  need_clarification -> один вопрос туристу
  no_route, error    -> шаблонный текст (LLM не нужна)
  ok                 -> LLM пересказывает JSON, код проверяет текст (check_text);
                        не прошло -> один повтор -> шаблонный текст без LLM.

Проверка текста: каждое число и время должны быть в JSON, каждое название в «ёлочках»
должно быть местом из JSON, в тексте не должно быть мест из базы, которых нет в этом
ответе, и все места из маршрута должны быть упомянуты.
"""
import json
import re
from dataclasses import dataclass, field

from .client import LLMError
from .parser import make_question

MODES = {"car": "на машине", "taxi": "на такси"}
TITLES = {"cheap": "Дешёвый", "fast": "Быстрый", "balanced": "Сбалансированный"}
REASONS = {"permit": "нужен пропуск в приграничную зону", "season": "сейчас не сезон",
           "budget": "не хватило бюджета", "time": "не хватило времени",
           "closed": "в это время закрыто"}
SUGGESTIONS = "Попробуйте увеличить бюджет, добавить дней, выбрать другой месяц или транспорт."

_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_NUMBER = re.compile(r"\d{1,3}(?:[ \u00a0]\d{3})+|\d+")


@dataclass
class NarrationResult:
    text: str
    source: str                     # "llm", "template", "question"
    problems: list = field(default_factory=list)   # что не прошло проверку (для статьи)


# ---------- шаблонный пересказ (без LLM) ----------

def _stop_line(s):
    t = s["travel_from_prev"]
    price = f"{s['price_rub']} ₽ за вход" if s["price_rub"] else "вход бесплатный"
    return (f"• «{s['name']}»: {s['arrive']}–{s['leave']}, {price}; "
            f"дорога {MODES.get(t['mode'], t['mode'])} {t['time_min']} мин, {t['cost_rub']} ₽")


def template_text(resp):
    status = resp.get("status")
    if status == "no_route":
        return (f"Маршрут построить не получилось: {resp.get('reason', 'условия слишком жёсткие')}. "
                + SUGGESTIONS)
    if status == "error":
        return f"Не получилось обработать запрос: {resp.get('message', 'ошибка в параметрах')}."
    lines = []
    for v in resp["variants"]:
        lines.append(f"Вариант: {TITLES.get(v['type'], v['type']).lower()}")
        for d in v["days"]:
            lines.append(f"День {d['day']}")
            lines += [_stop_line(s) for s in d["stops"]]
            rl = d["return_leg"]
            if rl:
                lines.append(f"Возвращение в хаб: {MODES.get(rl['mode'], rl['mode'])} "
                             f"{rl['time_min']} мин, {rl['cost_rub']} ₽.")
            lines.append(f"День заканчивается в {d['end_time']}. За день: "
                         f"{d['day_total']['time_min']} мин, {d['day_total']['cost_rub']} ₽.")
        t = v["totals"]
        lines.append(f"Итого: мест {t['places_count']}, {t['time_min']} мин, {t['cost_rub']} ₽ "
                     f"(билеты {t['tickets_rub']} ₽, транспорт {t['transport_rub']} ₽).")
        for s in v["skipped"]:
            lines.append(f"Не вошло: «{s['name']}», причина: {REASONS.get(s['reason'], s['reason'])}.")
        lines.append("")
    return "\n".join(lines).strip()


# ---------- проверка текста LLM ----------

def _json_numbers(obj, out):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(int(obj))
    elif isinstance(obj, str):
        for m in _TIME.finditer(obj):
            out.update((int(m[1]), int(m[2])))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k != "place_id":
                _json_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _json_numbers(v, out)


def _json_times(obj, out):
    if isinstance(obj, str):
        for m in _TIME.finditer(obj):
            out.add(int(m[1]) * 60 + int(m[2]))
    elif isinstance(obj, dict):
        for v in obj.values():
            _json_times(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _json_times(v, out)


def _names_in(resp):
    names = set()
    for v in resp.get("variants", []):
        for d in v["days"]:
            names.update(s["name"] for s in d["stops"])
        names.update(s["name"] for s in v["skipped"])
    names.update(s["name"] for s in resp.get("skipped", []))
    return names


def check_text(text, resp, data=None):
    """Список проблем. Пустой список = текст можно показывать."""
    problems = []
    nums, times = set(), set()
    _json_numbers(resp, nums)
    _json_times(resp, times)

    for m in _TIME.finditer(text):
        if int(m[1]) * 60 + int(m[2]) not in times:
            problems.append(f"время {m[0]} нет в JSON")
    no_times = _TIME.sub(" ", text)
    for m in _NUMBER.finditer(no_times):
        if int(re.sub(r"\D", "", m[0])) not in nums:
            problems.append(f"число {m[0]} нет в JSON")

    allowed = _names_in(resp)
    allowed_cf = {n.casefold() for n in allowed}
    for q in re.findall(r"«([^»]+)»", text):
        if q.casefold() not in allowed_cf:
            problems.append(f"название «{q}» нет в JSON")
    low = text.casefold()
    for n in allowed:
        if n.casefold() not in low:
            problems.append(f"место «{n}» не упомянуто")
    if data is not None:
        for p in data.places.values():
            if not p.is_hub and p.name not in allowed and p.name.casefold() in low:
                problems.append(f"место «{p.name}» не из этого маршрута")
    return list(dict.fromkeys(problems))


# ---------- промпт и главная функция ----------

SYSTEM = """Ты пересказываешь готовый туристический маршрут по Ингушетии человеческим языком. Ты не планируешь, не считаешь и не советуешь.

Жёсткие правила:
- Используй ТОЛЬКО данные из JSON. Не добавляй места, цены, время и факты, которых в JSON нет.
- Названия мест пиши точно как в JSON и обязательно в «ёлочках».
- Время пиши как в JSON (ЧЧ:ММ). Длительность пиши в минутах как в JSON, в часы не переводи. Деньги пиши в ₽ как в JSON.
- Не нумеруй варианты и пункты цифрами, не пиши никаких чисел, которых нет в JSON.
- Пересказывай каждый вариант (cheap = дешёвый, fast = быстрый, balanced = сбалансированный) по дням: что посмотреть, в каком порядке, как добраться, сколько времени и денег. В конце варианта итоги, и что не вошло (skipped) и почему (permit = нужен пропуск, season = не сезон, budget = не хватило бюджета, time = не хватило времени, closed = закрыто).
- Пиши по-русски, дружелюбно и коротко. Только обычный текст, без markdown-таблиц."""


def narrate(resp, data=None, client=None):
    status = resp.get("status")
    if status == "need_clarification":
        q = make_question(resp.get("missing_fields", []), data) if data else None
        return NarrationResult(q or "Уточните, пожалуйста, параметры поездки.", "question")
    if status != "ok":
        return NarrationResult(template_text(resp), "template")

    problems = []
    if client is not None:
        user = "JSON маршрута:\n" + json.dumps(resp["variants"], ensure_ascii=False)
        try:
            for attempt in range(2):                   # первая попытка и один повтор
                prompt = user if attempt == 0 else (
                    user + "\n\nПрошлый текст не прошёл проверку:\n- " + "\n- ".join(problems)
                    + "\nНапиши заново, строго по правилам.")
                text = client.complete(SYSTEM, prompt, temperature=0.2).strip()
                problems = check_text(text, resp, data)
                if not problems:
                    return NarrationResult(text, "llm")
        except LLMError as e:
            problems = [f"LLM недоступна: {e}"]
    return NarrationResult(template_text(resp), "template", problems)
