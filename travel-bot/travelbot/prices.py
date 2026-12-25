"""Цены Авиасейлс из Data API Travelpayouts. Это цены недавних поисков, а не живое наличие.
Если источника нет или он не ответил, поднимается Unavailable: выдуманных цен бот не показывает."""
import datetime as dt
import json
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

API = "https://api.travelpayouts.com"


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class Fare:
    price: int
    depart: str
    back: str = ""
    transfers: int = 0

    @property
    def nights(self):
        return (dt.date.fromisoformat(self.back) - dt.date.fromisoformat(self.depart)).days if self.back else 0


def tp_call(token, path, data=None, opener=urllib.request.urlopen):
    req = urllib.request.Request(API + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"X-Access-Token": token, "Content-Type": "application/json"})
    try:
        with opener(req, timeout=10) as r:
            return json.load(r)
    except Exception as ex:
        raise Unavailable(type(ex).__name__) from None  # без текста: в нём могут быть данные запроса


class Prices:
    TTL = 3 * 3600

    def __init__(self, token, call=tp_call, clock=time.time):
        self.token, self.call, self.clock = token, call, clock
        self.cache, self.lock = {}, threading.Lock()
        self.slots = threading.BoundedSemaphore(8)  # не больше запросов к источнику сразу

    def fares(self, origin, dest, when, round_trip, today):
        if not self.token:
            raise Unavailable("нет ключа")
        key = (origin, dest, when, round_trip)
        with self.lock:
            hit = self.cache.get(key)
        if hit and self.clock() - hit[0] < self.TTL:
            rows = hit[1]
        else:
            with self.slots:
                res = self.call(self.token, "/aviasales/v3/prices_for_dates?" + urllib.parse.urlencode({
                    "origin": origin, "destination": dest, "departure_at": when, "currency": "rub", "sorting": "price",
                    "one_way": "false" if round_trip else "true", "limit": 100}))
            if not isinstance(res, dict) or res.get("success") is False or not isinstance(res.get("data"), list):
                raise Unavailable("неверный ответ")
            rows = [f for f in map(lambda x: self._fare(x, round_trip), res["data"]) if f]
            with self.lock:
                if len(self.cache) > 2000:
                    self.cache.clear()
                self.cache[key] = (self.clock(), rows)
        return sorted((f for f in rows if f.depart >= today.isoformat() and f.depart.startswith(when)),
                      key=lambda f: (f.price, f.transfers))

    @staticmethod
    def _fare(x, round_trip):
        try:
            back = dt.date.fromisoformat(x["return_at"][:10]).isoformat() if round_trip else ""
            f = Fare(int(x["price"]), dt.date.fromisoformat(x["departure_at"][:10]).isoformat(), back,
                     max(int(x.get("transfers") or 0), int(x.get("return_transfers") or 0)))
            return f if f.price > 0 and f.nights >= 0 else None
        except (KeyError, TypeError, ValueError):
            return None
