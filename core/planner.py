"""Жадный планировщик v1.

plan(request) -> dict в формате контракта (status, missing_fields, variants).
Три варианта строятся одним и тем же жадным обходом, различается только
функция оценки следующего места:
  cheap    - максимум пользы на рубль
  fast     - максимум пользы на минуту дороги
  balanced - максимум пользы на минуту (дорога + осмотр)

Допущения v1 для статьи:
  - переезд берётся напрямую из матрицы, без поиска пути через другие точки;
  - стоимость переезда = distance_km * ставка, за машину целиком;
  - билеты считаются за всех людей (price * people);
  - дни недели не учитываются, только часы работы;
  - with_children только повышает приоритет мест с тегом «с_детьми»;
  - если турист приехал раньше открытия, он ждёт; время прибытия (arrive)
    в ответе это начало осмотра.
"""
import datetime
import json

from .config import (ALLOWED_TRANSPORT, DAYS_RANGE, DEFAULTS, RATES,
                     REQUIRED_FIELDS, TAGS)
from .loader import load_data

VARIANTS = ("cheap", "fast", "balanced")


def _fmt(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def _parse(s):
    h, m = str(s).split(":")[:2]
    return int(h) * 60 + int(m)


# ---------- подготовка запроса ----------

def normalize(req, data):
    """Возвращает (запрос с значениями по умолчанию, None) или (None, готовый ответ)."""
    missing = [f for f in REQUIRED_FIELDS if req.get(f) is None]
    if missing:
        return None, {"status": "need_clarification", "missing_fields": missing, "variants": []}

    r = dict(DEFAULTS)
    r.update({k: v for k, v in req.items() if v is not None})
    if r["month"] is None:
        r["month"] = datetime.date.today().month

    errs = []
    if not isinstance(r["days"], int) or not DAYS_RANGE[0] <= r["days"] <= DAYS_RANGE[1]:
        errs.append(f"days должно быть целым от {DAYS_RANGE[0]} до {DAYS_RANGE[1]}")
    if not isinstance(r["budget_rub"], (int, float)) or r["budget_rub"] < 0:
        errs.append("budget_rub должен быть числом не меньше 0")
    if not isinstance(r["people"], int) or r["people"] < 1:
        errs.append("people должно быть целым не меньше 1")
    if r["transport"] not in ALLOWED_TRANSPORT:
        errs.append(f"transport должен быть одним из {ALLOWED_TRANSPORT}")
    if not isinstance(r["month"], int) or not 1 <= r["month"] <= 12:
        errs.append("month должен быть от 1 до 12")
    bad_tags = [t for t in r["interests"] if t not in TAGS]
    if bad_tags:
        errs.append(f"неизвестные интересы: {', '.join(bad_tags)}")
    try:
        r["_start"], r["_end"] = _parse(r["day_start_time"]), _parse(r["day_end_time"])
        if r["_end"] <= r["_start"]:
            errs.append("day_end_time должно быть позже day_start_time")
    except (ValueError, TypeError):
        errs.append("day_start_time и day_end_time должны быть вида ЧЧ:ММ")
    hub = data.places.get(r["start_hub_id"])
    if hub is None or not hub.is_hub:
        errs.append(f"start_hub_id {r['start_hub_id']!r} не является хабом из places")
    if errs:
        return None, {"status": "error", "missing_fields": [], "variants": [],
                      "message": "; ".join(errs)}
    return r, None


# ---------- отбор мест ----------

def _skip(p, reason):
    return {"place_id": p.id, "name": p.name, "reason": reason}


def _select(r, data):
    cands, skipped = [], []
    wanted = set(r["interests"])
    for p in data.candidates():
        if wanted and not wanted & set(p.tags):
            continue                       # не интересует туриста, в skipped не попадает
        if r["month"] not in p.months:
            skipped.append(_skip(p, "season"))
        elif p.permit and not r["has_permit"]:
            skipped.append(_skip(p, "permit"))
        elif p.close_min - p.open_min < p.duration:
            skipped.append(_skip(p, "closed"))
        else:
            cands.append(p)
    return cands, skipped


def _value(p, r):
    wanted = set(r["interests"])
    v = 1.0 + (len(wanted & set(p.tags)) if wanted else 0)
    if r["with_children"] and "с_детьми" in p.tags:
        v += 0.5
    return v


def _score(variant, value, travel, duration, money):
    if variant == "cheap":
        return value / (money + 1)
    if variant == "fast":
        return value / (travel + 1)
    return value / (travel + duration + 1)


# ---------- жадный обход ----------

def _build(variant, r, data, cands):
    rate = RATES[r["transport"]]
    hub, people, back_home = r["start_hub_id"], r["people"], r["return_to_hub"]
    day_start, day_end = r["_start"], r["_end"]

    def leg(a, b):
        e = data.edge(a, b)
        return None if e is None else (e.time_min, round(e.distance_km * rate))

    remaining = r["budget_rub"]
    visited, days = set(), []
    tickets_total = transport_total = 0

    for day_no in range(1, r["days"] + 1):
        cur, t = hub, day_start
        stops, day_tickets, day_transport = [], 0, 0

        while True:
            best = None
            for p in cands:
                if p.id in visited:
                    continue
                go = leg(cur, p.id)
                if go is None:
                    continue
                tt, cc = go
                begin = max(t + tt, p.open_min)
                leave = begin + p.duration
                if leave > p.close_min:
                    continue
                back = leg(p.id, hub) if back_home else (0, 0)
                if back is None or leave + back[0] > day_end:
                    continue
                ticket = p.price * people
                if cc + ticket + back[1] > remaining:
                    continue
                s = _score(variant, _value(p, r), tt, p.duration, cc + ticket)
                if best is None or s > best[0]:
                    best = (s, p, tt, cc, begin, leave, ticket)
            if best is None:
                break
            _, p, tt, cc, begin, leave, ticket = best
            stops.append({
                "place_id": p.id, "name": p.name,
                "arrive": _fmt(begin), "leave": _fmt(leave),
                "price_rub": ticket,
                "travel_from_prev": {"mode": r["transport"], "time_min": tt, "cost_rub": cc},
            })
            visited.add(p.id)
            remaining -= cc + ticket
            day_tickets += ticket
            day_transport += cc
            cur, t = p.id, leave

        if not stops:
            break

        return_leg, end_t = None, t
        if back_home:
            bt, bc = leg(cur, hub)
            return_leg = {"mode": r["transport"], "time_min": bt, "cost_rub": bc}
            remaining -= bc
            day_transport += bc
            end_t = t + bt
        tickets_total += day_tickets
        transport_total += day_transport
        days.append({
            "day": day_no, "stops": stops, "return_leg": return_leg,
            "end_time": _fmt(end_t),
            "day_total": {"time_min": end_t - day_start,
                          "cost_rub": day_tickets + day_transport},
        })

    if not days:
        return None

    unvisited = [p for p in cands if p.id not in visited]
    skipped = []
    for p in unvisited:
        go, back = leg(hub, p.id), leg(p.id, hub)
        cheapest = (go[1] if go else 0) + p.price * people + (back[1] if back and back_home else 0)
        skipped.append(_skip(p, "budget" if cheapest > remaining else "time"))

    return {
        "type": variant,
        "days": days,
        "totals": {
            "time_min": sum(d["day_total"]["time_min"] for d in days),
            "cost_rub": tickets_total + transport_total,
            "tickets_rub": tickets_total,
            "transport_rub": transport_total,
            "places_count": sum(len(d["stops"]) for d in days),
        },
        "skipped": skipped,
    }


# ---------- публичная функция ----------

def plan(req, data=None):
    data = data or load_data()
    r, response = normalize(req, data)
    if response:
        return response

    cands, pre_skipped = _select(r, data)
    variants, seen = [], set()
    for v in VARIANTS:
        res = _build(v, r, data, cands)
        if res is None:
            continue
        key = tuple((d["day"], s["place_id"]) for d in res["days"] for s in d["stops"])
        if key in seen:                    # одинаковый маршрут второй раз не показываем
            continue
        seen.add(key)
        res["skipped"] = pre_skipped + res["skipped"]
        variants.append(res)

    if not variants:
        reason = ("нет подходящих мест (интересы, сезон или пропуск)" if not cands
                  else "с таким бюджетом и временем ни одно место не вписывается")
        return {"status": "no_route", "missing_fields": [], "variants": [],
                "reason": reason, "skipped": pre_skipped}
    return {"status": "ok", "missing_fields": [], "variants": variants}


if __name__ == "__main__":
    demo = {"days": 2, "budget_rub": 10000, "people": 2, "transport": "car",
            "interests": ["горы", "башни"], "month": 7, "has_permit": True,
            "start_hub_id": "p01"}
    out = plan(demo)
    print("status:", out["status"])
    for v in out["variants"]:
        t = v["totals"]
        print(f"\n[{v['type']}] мест {t['places_count']}, {t['time_min']} мин, {t['cost_rub']} руб")
        for d in v["days"]:
            names = " -> ".join(f"{s['name']} ({s['arrive']})" for s in d["stops"])
            print(f"  день {d['day']}: {names}; домой к {d['end_time']}")
        for s in v["skipped"]:
            print(f"  не вошло: {s['name']} [{s['reason']}]")
    if len(__import__('sys').argv) > 1:
        print(json.dumps(out, ensure_ascii=False, indent=2))
