"""Настройки только из окружения. Секреты не выводятся в журнал."""
import os
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    token: str = field(default="", repr=False)
    db: str = "travel.sqlite3"
    tp_token: str = field(default="", repr=False)
    tp_marker: str = field(default="", repr=False)
    tp_trs: str = field(default="", repr=False)
    partner_links: bool = False
    providers: tuple = ("aviasales",)
    chatstation: bool = False
    heartbeat: str = ""
    site: str = ""
    backup_dir: str = ""

    @property
    def can_partner(self):
        return bool(self.partner_links and self.tp_token and self.tp_marker.isdigit() and self.tp_trs.isdigit())


def load(env=None):
    e = os.environ if env is None else env
    site = (e.get("TRAVEL_SITE") or "").strip()
    if site and not re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9._/-]*", site):
        raise ValueError("TRAVEL_SITE: нужен адрес https без параметров")
    get = lambda k, d="": (e.get("TRAVEL_" + k) or d).strip()
    return Config(token=get("BOT_TOKEN"), db=get("DB", "travel.sqlite3"), tp_token=get("TP_TOKEN"),
                  tp_marker=get("TP_MARKER"), tp_trs=get("TP_TRS"), partner_links=get("PARTNER_LINKS") == "1",
                  providers=tuple(p.strip() for p in get("PROVIDERS", "aviasales").split(",") if p.strip()),
                  chatstation=get("CHATSTATION") == "1", heartbeat=get("HEARTBEAT"), site=site, backup_dir=get("BACKUP_DIR"))
