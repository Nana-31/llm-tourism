"""Разбор текста туриста в JSON входа ядра (контракт данных, разделы 2-3).

parse_request(text, data, client) -> ParseResult

Порядок работы:
  1. LLM получает текст и возвращает JSON (неназванное = null, ничего не угадывает).
  2. Код проверяет каждое поле (типы, диапазоны, хаб из places, теги из TAGS).
  3. Не прошло проверку -> один повтор запроса к LLM с описанием ошибок.
  4. После повтора плохие поля обнуляются, и если это обязательное поле,
     система задаёт туристу один вопрос.
  5. Если LLM недоступна или вернула мусор, работает разбор по правилам (rule_parse).
Значения по умолчанию здесь НЕ подставляются: это делает ядро (core/config.py).
"""
import json
import re
from dataclasses import dataclass, field

from core.config import ALLOWED_TRANSPORT, DAYS_RANGE, DEFAULTS, REQUIRED_FIELDS, TAGS
from .client import LLMError

FIELDS = ["days", "budget_rub", "start_hub_id", "people", "with_children", "transport",
          "interests", "month", "has_permit", "return_to_hub",
          "day_start_time", "day_end_time"]

_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")


@dataclass
class ParseResult:
    request: dict                      # только непустые поля
    missing_fields: list               # обязательные поля, которых нет
    question: str | None               # вопрос туристу, если чего-то не хватает
    errors: list = field(default_factory=list)   # что не прошло проверку
    source: str = "llm"                # "llm" или "rules"
    raw: str = ""                      # сырой ответ LLM (для отладки и статьи)

    @property
    def status(self):
        return "need_clarification" if self.missing_fields else "ok"


# ---------- промпт ----------

def _hub_names(data):
    return [re.sub(r"\s*\(.*?\)", "", h.name) for h in data.hubs()]


def build_system_prompt(data):
    hubs = "\n".join(f"  {h.id} = {h.name}" for h in data.hubs())
    return f"""Ты разбираешь запрос туриста на поездку по Ингушетии. Ты ничего не планируешь и не советуешь, ты только заполняешь JSON.

Верни ТОЛЬКО один JSON-объект: без пояснений, без текста вокруг, без обрамления ```.
Ключи (все 12 обязательно присутствуют):
  "days": целое 1-7, сколько дней поездка
  "budget_rub": целое >= 0, бюджет в рублях на билеты и переезды
  "start_hub_id": id хаба старта из списка ниже
  "people": целое >= 1, сколько человек
  "with_children": true или false
  "transport": "car" или "taxi"
  "interests": список тегов из: {", ".join(TAGS)}
  "month": целое 1-12, месяц поездки
  "has_permit": true или false, есть ли пропуск в приграничную зону
  "return_to_hub": true или false, возвращаться ли в хаб в конце дня
  "day_start_time": "ЧЧ:ММ"
  "day_end_time": "ЧЧ:ММ"

Хабы (start_hub_id):
{hubs}

Правила:
- Чего турист не назвал, то null. Не угадывай и не подставляй значения по умолчанию.
  Особенно: people, transport, return_to_hub, with_children, has_permit, day_start_time, day_end_time равны null, пока турист прямо не сказал об этом. "Один день" это days, а не people. Если машина не упомянута, transport = null, а не "car".
- "из Магаса", "из аэропорта" сопоставь с хабом из списка и верни его id. Если такого хаба нет в списке (другой город), верни null.
- interests: только теги из списка. "Красивые виды" -> подходящие теги из списка, новые теги не придумывай. Если интересов нет, null.
- "Без машины" -> transport "taxi". "На машине" -> "car". "С детьми" или "с ребёнком" -> with_children true. "Выходные" -> days 2. "Неделя" -> days 7.
- Бюджет переводи в рубли: "10 тысяч" -> 10000, "20к" -> 20000.
- Если запрос не про поездку, верни все поля null.

Пример 1. Запрос: "Хотим вдвоём на 3 дня из Назрани, без машины, 15 тысяч, любим горы"
{{"days": 3, "budget_rub": 15000, "start_hub_id": "p02", "people": 2, "with_children": null, "transport": "taxi", "interests": ["горы"], "month": null, "has_permit": null, "return_to_hub": null, "day_start_time": null, "day_end_time": null}}

Пример 2. Запрос: "Расскажи анекдот"
{{"days": null, "budget_rub": null, "start_hub_id": null, "people": null, "with_children": null, "transport": null, "interests": null, "month": null, "has_permit": null, "return_to_hub": null, "day_start_time": null, "day_end_time": null}}"""


# ---------- извлечение и проверка JSON ----------

def extract_json(text):
    """Достаёт JSON-объект из ответа LLM, даже если модель обернула его в ```."""
    s = (text or "").strip()
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b <= a:
        raise ValueError("в ответе нет JSON-объекта")
    obj = json.loads(s[a:b + 1])
    if not isinstance(obj, dict):
        raise ValueError("ожидался JSON-объект")
    return obj


def _int(v, name, lo=None, hi=None):
    if isinstance(v, bool):
        raise ValueError(f"{name}: нужно число, а не true/false")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    elif isinstance(v, str) and re.fullmatch(r"\d+", v.strip()):
        v = int(v)
    if not isinstance(v, int):
        raise ValueError(f"{name}: нужно целое число, получено {v!r}")
    if lo is not None and v < lo or hi is not None and v > hi:
        raise ValueError(f"{name}: {v} вне диапазона {lo}-{hi}")
    return v


def _bool(v, name):
    if not isinstance(v, bool):
        raise ValueError(f"{name}: нужно true или false, получено {v!r}")
    return v


def _hhmm(v, name):
    m = _TIME_RE.fullmatch(str(v).strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ValueError(f"{name}: нужно время ЧЧ:ММ, получено {v!r}")
    return f"{int(m[1]):02d}:{m[2]}"


def validate(obj, data):
    """Проверяет JSON от LLM. Возвращает (чистый dict без None, список ошибок)."""
    hub_ids = {h.id for h in data.hubs()}
    clean, errors = {}, []

    def take(name, fn):
        v = obj.get(name)
        if v is None:
            return
        try:
            clean[name] = fn(v)
        except ValueError as e:
            errors.append(str(e))

    take("days", lambda v: _int(v, "days", *DAYS_RANGE))
    take("budget_rub", lambda v: _int(v, "budget_rub", lo=0))
    take("people", lambda v: _int(v, "people", lo=1))
    take("month", lambda v: _int(v, "month", 1, 12))
    for name in ("with_children", "has_permit", "return_to_hub"):
        take(name, lambda v, n=name: _bool(v, n))
    take("day_start_time", lambda v: _hhmm(v, "day_start_time"))
    take("day_end_time", lambda v: _hhmm(v, "day_end_time"))

    def hub(v):
        if v not in hub_ids:
            raise ValueError(f"start_hub_id: {v!r} нет среди хабов {sorted(hub_ids)}")
        return v
    take("start_hub_id", hub)

    def transport(v):
        if v not in ALLOWED_TRANSPORT:
            raise ValueError(f"transport: {v!r}, допустимо {ALLOWED_TRANSPORT}")
        return v
    take("transport", transport)

    def interests(v):
        if not isinstance(v, list):
            raise ValueError("interests: нужен список")
        bad = [t for t in v if t not in TAGS]
        if bad:
            errors.append(f"interests: теги {bad} не из списка {TAGS}")
        return [t for t in dict.fromkeys(v) if t in TAGS]
    take("interests", interests)
    if clean.get("interests") == []:
        del clean["interests"]

    if "day_start_time" in clean and "day_end_time" in clean \
            and clean["day_end_time"] <= clean["day_start_time"]:
        errors.append("day_end_time должно быть позже day_start_time")
        del clean["day_start_time"], clean["day_end_time"]

    unknown = [k for k in obj if k not in FIELDS]
    if unknown:
        errors.append(f"лишние ключи: {unknown}")
    return clean, errors


# ---------- вопрос туристу ----------

def make_question(missing, data):
    parts = {
        "days": f"сколько дней поездка (от {DAYS_RANGE[0]} до {DAYS_RANGE[1]})",
        "budget_rub": "какой бюджет на билеты и переезды в рублях (без жилья и еды)",
        "start_hub_id": f"откуда стартуете каждый день ({', '.join(_hub_names(data))})",
    }
    asked = [parts[f] for f in REQUIRED_FIELDS if f in missing]
    if not asked:
        return None
    if len(asked) == 1:
        return asked[0][0].upper() + asked[0][1:] + "?"
    return "Уточните, пожалуйста: " + "; ".join(asked) + "."


def _finish(clean, errors, data, source, raw=""):
    missing = [f for f in REQUIRED_FIELDS if f not in clean]
    return ParseResult(clean, missing, make_question(missing, data), errors, source, raw)


def drop_unsupported_defaults(clean, text, data):
    """LLM любит «для порядка» подставлять значения по умолчанию (people 1, transport car,
    return_to_hub true). Контракт это запрещает: умолчания ставит ядро. Поэтому значение,
    равное умолчанию, оставляем, только если в тексте есть следы (их ищет rule_parse)."""
    evidence = rule_parse(text, data).request
    dropped = []
    for f, default in DEFAULTS.items():
        if default is None or isinstance(default, list):
            continue
        if f in clean and clean[f] == default and f not in evidence:
            del clean[f]
            dropped.append(f)
    return dropped


# ---------- главный вход ----------

def parse_request(text, data, client=None, guard_defaults=True):
    if client is not None:
        system, user = build_system_prompt(data), f"Запрос туриста: {text}"
        raw = ""
        try:
            raw = client.complete(system, user)
            clean, errors = validate(extract_json(raw), data)
            if errors:                                  # один повтор с описанием ошибок
                fix = user + ("\n\nТвой прошлый ответ не прошёл проверку:\n- " + "\n- ".join(errors)
                              + f"\nПрошлый ответ: {raw}\nВерни исправленный JSON.")
                raw = client.complete(system, fix)
                clean, errors = validate(extract_json(raw), data)
            if guard_defaults:
                drop_unsupported_defaults(clean, text, data)
            return _finish(clean, errors, data, "llm", raw)
        except (LLMError, ValueError):                  # ValueError включает JSONDecodeError
            pass                                        # падаем на правила
    return rule_parse(text, data)


# ---------- запасной разбор по правилам (без LLM) ----------

_WORD_NUM = {"один": 1, "одного": 1, "два": 2, "две": 2, "три": 3,
             "четыре": 4, "пять": 5, "шесть": 6, "семь": 7}
_MONTHS = [("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("июн", 6), ("июл", 7),
           ("август", 8), ("сентябр", 9), ("октябр", 10), ("ноябр", 11), ("декабр", 12)]
_MAY = {"май", "мая", "мае", "маю"}
_INTERESTS = [("башн", "башни"), ("водопад", "природа"), ("природ", "природа"),
              ("истори", "история"), ("музе", "музей"), ("храм", "религия"),
              ("мечет", "религия"), ("религ", "религия")]
_NUM = r"\d{1,3}(?:[ \u00a0]\d{3})+|\d+"


def _stem(w):
    return w[:max(4, len(w) - 2)]


def _find_hub(text, data):
    tokens = re.findall(r"[а-яёa-z0-9]+", text.lower())
    best = None
    for h in data.hubs():
        words = [w for w in re.findall(r"[а-яё]+", re.sub(r"\(.*?\)", "", h.name.lower()))
                 if len(w) >= 4]
        stems = [_stem(w) for w in words]
        matched = sum(any(t.startswith(s) for t in tokens) for s in stems)
        if matched and (best is None or (matched, matched / len(stems)) > best[0]):
            best = ((matched, matched / len(stems)), h.id)
    return best[1] if best else None


def _n(s):
    return int(re.sub(r"\D", "", s))


def rule_parse(text, data):
    t = text.lower().replace("ё", "е")
    out = {}

    # время ЧЧ:ММ и "в 10 утра": разбираем и вырезаем, чтобы не спутать с бюджетом
    m = re.search(r"начина\w* (?:в |с )?(\d{1,2})(?::(\d{2}))?", t)
    if m:
        out["day_start_time"] = f"{int(m[1]):02d}:{m[2] or '00'}"
    m = re.search(r"(?:заканчива\w*|до|к) (\d{1,2})(?::(\d{2}))?(?!\d| ?(?:тыс|руб|к\b))", t)
    if m and (":" in m[0] or "заканчива" in m[0]):
        out["day_end_time"] = f"{int(m[1]):02d}:{m[2] or '00'}"
    rest = _TIME_RE.sub(" ", t)
    rest = re.sub(r"\b\d{1,2} (?:утра|вечера|часов)\b", " ", rest)

    # дни
    m = re.search(rf"({_NUM}) ?(?:дн|день|суток)", rest)
    if m and 0 < _n(m[1]) < 100:
        out["days"] = _n(m[1])
    else:
        m = re.search(r"\b(один|одного|два|две|три|четыре|пять|шесть|семь)\b ?(?:дн|день|суток)", rest)
        if m:
            out["days"] = _WORD_NUM[m[1]]
        elif "выходны" in rest:
            out["days"] = 2
        elif re.search(r"недел", rest):
            out["days"] = 7

    # бюджет
    budget = None
    m = re.search(r"(\d+(?:[.,]\d+)?) ?(?:тыс\w*|т\.? ?р\.?)", rest) or re.search(r"(\d+)к\b", rest)
    if m:
        budget = int(float(m[1].replace(",", ".")) * 1000)
    if budget is None:
        m = re.search(rf"({_NUM}) ?(?:руб\w*|₽|р\b|р\.)", rest) \
            or re.search(rf"бюджет\D{{0,12}}({_NUM})", rest)
        if m:
            budget = _n(m[1])
    if budget is None:                      # просто число от 3 цифр, не дни и не люди
        cleaned = re.sub(rf"({_NUM}) ?(?:дн|день|суток|чел|взросл)\w*", " ", rest)
        m = re.search(r"\b(\d{3,6})\b", cleaned)
        if m:
            budget = int(m[1])
    if budget is not None:
        out["budget_rub"] = budget

    # люди
    people = None
    for pat, n in ((r"вдвоем|на двоих|вдвоe", 2), (r"втроем|на троих|трое", 3),
                   (r"вчетвером|на четверых|четверо", 4)):
        if re.search(pat, rest):
            people = n
    m = re.search(r"(\d+) ?(?:чел|взросл)", rest) or re.search(r"нас (\d+)", rest)
    if m:
        people = int(m[1])
    if people:
        out["people"] = people

    if re.search(r"детьми|ребенк|детей|\bдети\b", rest):
        out["with_children"] = True
    if re.search(r"без машины|такси|трансфер", rest):
        out["transport"] = "taxi"
    elif re.search(r"на машине|своя машина|на авто|за рулем|на своей", rest):
        out["transport"] = "car"
    if re.search(r"без пропуска|пропуска нет|нет пропуска|нету пропуска", rest):
        out["has_permit"] = False
    elif re.search(r"есть пропуск|с пропуском|пропуск есть", rest):
        out["has_permit"] = True
    if re.search(r"не (?:надо|нужно) возвращаться|возвращаться .{0,15}не (?:надо|нужно)", rest):
        out["return_to_hub"] = False

    tokens = re.findall(r"[а-я]+", rest)
    for tok in tokens:
        for stem, num in _MONTHS:
            if tok.startswith(stem):
                out["month"] = num
        if tok in _MAY:
            out["month"] = 5

    tags = []
    for stem, tag in _INTERESTS:
        if stem in rest and tag not in tags:
            tags.append(tag)
    if any(tok.startswith("гор") and not tok.startswith("город") for tok in tokens) \
            and "горы" not in tags:
        tags.append("горы")
    if re.search(r"\bвид[аыов]", rest):
        tags += [x for x in ("горы", "природа") if x not in tags]
    if tags:
        out["interests"] = tags

    hub = _find_hub(rest, data)
    if hub:
        out["start_hub_id"] = hub

    clean, errors = validate(out, data)
    return _finish(clean, errors, data, "rules")
