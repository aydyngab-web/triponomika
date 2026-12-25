"""Подбор направлений под бюджет: билет из источника цен плюс ориентиры на жильё и расходы."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from . import geo
from .prices import Fare, Unavailable


@dataclass(frozen=True)
class Option:
    code: str
    fare: Fare
    flight: int
    stay: int
    daily: int

    @property
    def total(self):
        return self.flight + self.stay + self.daily


def where(text):
    s = geo.normalize(text)
    if "границ" in s or "зарубеж" in s:
        return "abroad"
    if "росси" in s:
        return "russia"
    return "sea" if "мор" in s else "all"


def pick(prices, origin, month, budget, nights, people, zone, today):
    """Варианты, которые помещаются в бюджет целиком, от самых выгодных. Unavailable, если цен нет ни по одному."""
    codes = [c for c, x in geo.CITIES.items() if c != origin and
             (zone == "all" or (zone == "abroad" and x[2]) or (zone == "russia" and not x[2]) or (zone == "sea" and x[3]))]

    def load(code):
        try:
            return prices.fares(origin, code, month, True, today)
        except Unavailable:
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(load, codes))
    if all(r is None for r in rows):
        raise Unavailable("нет ответа")
    result = []
    for code, fares in zip(codes, rows):
        best = None
        for f in fares or []:
            if f.nights < 1 or abs(f.nights - nights) > 2:
                continue
            _, _, _, _, hotel, daily = geo.CITIES[code]
            o = Option(code, f, f.price * people, hotel * f.nights * ((people + 1) // 2), daily * f.nights * people)
            if best is None or o.total < best.total:
                best = o
        if best and best.total <= budget:
            result.append(best)
    return sorted(result, key=lambda o: o.total)
