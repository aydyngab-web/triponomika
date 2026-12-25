"""Ссылки на сервисы. Партнёрская ссылка отдаётся только вместе с erid и подписью «Реклама».
Не получилось её создать: отдаётся обычная ссылка без комиссии, цена для пользователя та же."""
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit
from .prices import tp_call


@dataclass(frozen=True)
class Link:
    url: str
    note: str = ""


def aviasales(origin, dest, depart=None, back=None, people=1):
    ddmm = lambda d: d[8:10] + d[5:7] if d else ""
    if not depart:
        return "https://www.aviasales.ru/"
    return "https://www.aviasales.ru/search/%s%s%s%s%d" % (origin, ddmm(depart), dest, ddmm(back), people)


class Links:
    TTL = 7 * 86400

    def __init__(self, cfg, call=tp_call, clock=time.time):
        self.cfg, self.call, self.clock, self.cache = cfg, call, clock, {}

    def make(self, provider, url=None, campaign=None):
        url = url or provider.url
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != urlsplit(provider.url).hostname:
            raise ValueError("адрес не принадлежит сервису")
        if self.cfg.can_partner:  # сразу на сервис
            link = self._partner(provider, url, campaign or "travel")
            return link or Link(url)
        if self.cfg.site:  # через страницу сайта: партнёрская ссылка и пометка «Реклама» стоят там
            q = {"s": provider.key}
            if provider.key == "aviasales" and "/search/" in url:
                q["f"] = url.rsplit("/", 1)[1]
            if campaign:
                q["c"] = campaign
            return Link(self.cfg.site + "?" + urlencode(q))
        return Link(url)

    def _partner(self, provider, url, sub):
        """Номера программы и erid у сервиса постоянные: берём их у Travelpayouts один раз, дальше ссылки собираем сами."""
        hit = self.cache.get(provider.key)
        if not hit or self.clock() >= hit[0]:
            try:
                res = self.call(self.cfg.tp_token, "/links/v1/create", {
                    "trs": int(self.cfg.tp_trs), "marker": int(self.cfg.tp_marker), "shorten": False,
                    "links": [{"url": provider.url, "sub_id": "travel"}]})
                row = res["result"]["links"][0]
                parts = urlsplit(row["partner_url"])
                q = dict(parse_qsl(parts.query))
                if (row.get("code") != "success" or parts.scheme != "https" or parts.netloc != "tp.media" or q.get("u") != provider.url
                        or not re.fullmatch(r"[\w-]+", q.get("erid", ""))):
                    raise ValueError
                hit = (self.clock() + self.TTL, q)
            except Exception:
                # сбой: работают прежние данные, а без них обычная ссылка; повтор через 5 минут
                hit = (self.clock() + 300, hit[1] if hit else None)
            self.cache[provider.key] = hit
        if not hit[1]:
            return None
        return Link("https://tp.media/r?" + urlencode({**hit[1], "u": url, "sub_id": sub}),
                    "Реклама. %s, erid: %s" % (provider.advertiser, hit[1]["erid"]))
