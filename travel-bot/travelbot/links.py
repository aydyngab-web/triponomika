"""Ссылки на сервисы. Партнёрская ссылка отдаётся только вместе с erid и подписью «Реклама».
Не получилось её создать: отдаётся обычная ссылка без комиссии, цена для пользователя та же."""
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit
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
        if self.cfg.site:  # партнёрская ссылка и пометка «Реклама» стоят на странице сайта
            q = {"s": provider.key}
            if provider.key == "aviasales" and "/search/" in url:
                q["f"] = url.rsplit("/", 1)[1]
            if campaign:
                q["c"] = campaign
            return Link(self.cfg.site + "?" + urlencode(q))
        if not self.cfg.can_partner:
            return Link(url)
        sub = campaign or "travel"
        hit = self.cache.get((url, sub))
        if hit and self.clock() - hit[0] < self.TTL:
            return hit[1]
        try:
            res = self.call(self.cfg.tp_token, "/links/v1/create", {
                "trs": int(self.cfg.tp_trs), "marker": int(self.cfg.tp_marker), "shorten": True,
                "links": [{"url": url, "sub_id": sub}]})
            row = res["result"]["links"][0]
            partner = row["partner_url"]
            erid = parse_qs(urlsplit(partner).query).get("erid", [""])[0]
            if row.get("code") != "success" or urlsplit(partner).scheme != "https" or not re.fullmatch(r"[\w-]+", erid):
                raise ValueError
        except Exception:
            return Link(url)
        link = Link(partner, "Реклама. %s, erid: %s" % (provider.advertiser, erid))
        if len(self.cache) > 5000:
            self.cache.clear()
        self.cache[(url, sub)] = (self.clock(), link)
        return link
