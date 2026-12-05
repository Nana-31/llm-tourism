"""Загрузка и проверка данных: places.csv и matrix.csv.

Читает файлы в том виде, в каком их отдаёт русский Excel / Google Таблицы:
разделитель ';' или ',', десятичная запятая, BOM, пустые строки в конце.
Все ошибки собираются вместе и выбрасываются одним DataError, чтобы
Хади видела весь список правок сразу, а не по одной.
"""
import csv
import io
import re
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from .config import TAGS


class DataError(Exception):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Ошибки в данных:\n" + "\n".join(f"  - {e}" for e in errors))


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    is_hub: bool
    lat: float
    lon: float
    duration: int          # минуты осмотра
    price: int             # руб. за человека
    open_min: int          # минуты от полуночи
    close_min: int
    months: frozenset      # месяцы, когда место доступно
    permit: bool           # нужен пропуск
    tags: tuple
    source: str
    comment: str

    @property
    def plannable(self) -> bool:
        """Можно ли ставить в маршрут: не хаб и есть теги интересов."""
        return (not self.is_hub) and bool(self.tags)


@dataclass(frozen=True)
class Edge:
    time_min: int
    distance_km: int


@dataclass
class Data:
    places: dict           # id -> Place
    edges: dict            # (from_id, to_id) -> Edge, в обе стороны
    warnings: list

    def edge(self, a, b):
        if a == b:
            return Edge(0, 0)
        return self.edges.get((a, b))

    def hubs(self):
        return [p for p in self.places.values() if p.is_hub]

    def candidates(self):
        return [p for p in self.places.values() if p.plannable]


# ---------- разбор значений ----------

def _int(s):
    v = float(s.strip().replace(",", "."))
    if v != int(v):
        raise ValueError("нужно целое число")
    return int(v)


def _float(s):
    return float(s.strip().replace(",", "."))


def _time(s):
    parts = s.strip().split(":")
    if len(parts) < 2:
        raise ValueError("время должно быть ЧЧ:ММ")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("время вне диапазона")
    return h * 60 + m


def _yes_no(s):
    v = s.strip().lower()
    if v == "да":
        return True
    if v == "нет":
        return False
    raise ValueError("только «да» или «нет»")


def _seasons(s):
    """'5-10' -> {5..10}; '11-3' -> {11,12,1,2,3}; '7' -> {7}."""
    s = s.strip()
    if "-" in s:
        a, b = (int(x) for x in s.split("-", 1))
    else:
        a = b = int(s)
    if not (1 <= a <= 12 and 1 <= b <= 12):
        raise ValueError("месяцы должны быть от 1 до 12")
    if a <= b:
        return frozenset(range(a, b + 1))
    return frozenset(list(range(a, 13)) + list(range(1, b + 1)))


# ---------- чтение файла ----------

def _read_rows(path, required, errors):
    """Возвращает список (номер_строки, dict). Пустые строки пропускаются."""
    path = Path(path)
    name = path.name
    if not path.exists():
        errors.append(f"{name}: файл не найден ({path})")
        return []
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if not lines:
        errors.append(f"{name}: файл пустой")
        return []
    header = lines[0]
    delim = ";" if header.count(";") >= header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    missing = [c for c in required if c not in (reader.fieldnames or [])]
    if missing:
        errors.append(f"{name}: нет колонок {', '.join(missing)}")
        return []
    rows = []
    for row in reader:
        if None in row:
            errors.append(f"{name}, строка {reader.line_num}: лишние значения (в тексте есть разделитель?)")
            continue
        if all(not (v or "").strip() for v in row.values()):
            continue
        rows.append((reader.line_num, {k: (v or "").strip() for k, v in row.items()}))
    return rows


# ---------- places ----------

PLACES_COLS = ["id", "name", "is_hub", "lat", "lon", "duration", "price",
               "open_time", "close_time", "seasons", "permit", "tags"]


def _load_places(path, errors):
    places, seen_ids = {}, set()
    fname = Path(path).name
    for n, r in _read_rows(path, PLACES_COLS, errors):
        tag = f"{fname}, строка {n} ({r['id'] or '?'})"
        before = len(errors)

        def check(field, fn):
            try:
                return fn(r[field])
            except (ValueError, TypeError) as e:
                errors.append(f"{tag}: поле {field} = «{r[field]}»: {e}")
                return None

        pid = r["id"]
        if not re.fullmatch(r"\S+", pid):
            errors.append(f"{tag}: id пустой или с пробелами")
        elif pid in seen_ids:
            errors.append(f"{tag}: повторяющийся id")
        seen_ids.add(pid)
        if not r["name"]:
            errors.append(f"{tag}: пустое название")

        is_hub = check("is_hub", _yes_no)
        lat, lon = check("lat", _float), check("lon", _float)
        if lat is not None and not 41 <= lat <= 45:
            errors.append(f"{tag}: lat = {lat} вне диапазона 41–45")
        if lon is not None and not 43 <= lon <= 47:
            errors.append(f"{tag}: lon = {lon} вне диапазона 43–47")

        duration, price = check("duration", _int), check("price", _int)
        for fld, v in (("duration", duration), ("price", price)):
            if v is not None and v < 0:
                errors.append(f"{tag}: {fld} не может быть отрицательным")
        if is_hub is False and duration is not None and duration <= 0:
            errors.append(f"{tag}: у места duration должно быть больше 0")

        # хаб без часов работы = круглосуточно
        if is_hub and not r["open_time"] and not r["close_time"]:
            open_min, close_min = 0, 23 * 60 + 59
        else:
            open_min, close_min = check("open_time", _time), check("close_time", _time)
            if open_min is not None and close_min is not None and close_min <= open_min:
                errors.append(f"{tag}: закрытие не позже открытия")

        months = check("seasons", _seasons)
        permit = check("permit", _yes_no)

        tags = tuple(t.strip() for t in r["tags"].split(",") if t.strip())
        unknown = [t for t in tags if t not in TAGS]
        if unknown:
            errors.append(f"{tag}: теги не из списка: {', '.join(unknown)}")

        if len(errors) == before:
            places[pid] = Place(pid, r["name"], is_hub, lat, lon, duration, price,
                                open_min, close_min, months, permit, tags,
                                r.get("source", ""), r.get("comment", ""))
    return places


# ---------- matrix ----------

MATRIX_COLS = ["from_id", "to_id", "car_time", "distance_km"]


def _load_matrix(path, places, errors, warnings):
    edges, seen = {}, set()
    fname = Path(path).name
    estimated = total = 0
    for n, r in _read_rows(path, MATRIX_COLS, errors):
        a, b = r["from_id"], r["to_id"]
        tag = f"{fname}, строка {n} ({a}->{b})"
        before = len(errors)
        for pid in (a, b):
            if pid not in places:
                errors.append(f"{tag}: id {pid!r} нет в places")
        if a == b:
            errors.append(f"{tag}: пара из одного и того же места")
        if frozenset((a, b)) in seen:
            errors.append(f"{tag}: пара уже есть (в одну сторону достаточно)")
        try:
            t, km = _int(r["car_time"]), _int(r["distance_km"])
            if t <= 0 or km <= 0:
                errors.append(f"{tag}: car_time и distance_km должны быть больше 0")
        except ValueError as e:
            errors.append(f"{tag}: car_time/distance_km: {e}")
            continue
        if len(errors) > before:
            continue
        seen.add(frozenset((a, b)))
        e = Edge(t, km)
        edges[(a, b)] = e
        edges[(b, a)] = e
        total += 1
        if "оценк" in r.get("verified_by", "").lower():
            estimated += 1

    # полнота матрицы
    ids = list(places)
    missing = [(a, b) for a, b in combinations(ids, 2) if frozenset((a, b)) not in seen]
    if missing:
        sample = ", ".join(f"{a}-{b}" for a, b in missing[:5])
        warnings.append(f"matrix: нет {len(missing)} пар из {len(ids) * (len(ids) - 1) // 2} (например {sample}); "
                        "такие переезды считаются невозможными")
    if total:
        warnings.append(f"matrix: {estimated} из {total} пар помечены как оценка (нужна сверка)")

    # неравенство треугольника 
    violations = []
    for a, b, c in combinations(ids, 3):
        for x, y, z in ((a, b, c), (a, c, b), (b, a, c)):
            exy, eyz, exz = edges.get((x, y)), edges.get((y, z)), edges.get((x, z))
            if exy and eyz and exz and exz.time_min > exy.time_min + eyz.time_min:
                violations.append((x, y, z))
    if violations:
        x, y, z = violations[0]
        warnings.append(f"matrix: {len(violations)} нарушений неравенства треугольника по времени "
                        f"(например {x}->{z} дольше, чем {x}->{y}->{z}); проверить данные")
    return edges


# ---------- публичная функция ----------

def load_data(places_path="data/places.csv", matrix_path="data/matrix.csv") -> Data:
    errors, warnings = [], []
    places = _load_places(places_path, errors)
    edges = _load_matrix(matrix_path, places, errors, warnings) if places else {}
    if errors:
        raise DataError(errors)

    for p in places.values():
        if not p.is_hub and not p.tags:
            warnings.append(f"{p.id} ({p.name}): нет тегов, в маршрут не попадёт")
    return Data(places, edges, warnings)


if __name__ == "__main__":
    import sys
    pp = sys.argv[1] if len(sys.argv) > 1 else "data/places.csv"
    mp = sys.argv[2] if len(sys.argv) > 2 else "data/matrix.csv"
    try:
        d = load_data(pp, mp)
    except DataError as e:
        print(e)
        raise SystemExit(1)
    print(f"Мест: {len(d.places)} (хабов {len(d.hubs())}, для маршрутов {len(d.candidates())})")
    print(f"Переездов: {len(d.edges) // 2} пар")
    for w in d.warnings:
        print("ВНИМАНИЕ:", w)
