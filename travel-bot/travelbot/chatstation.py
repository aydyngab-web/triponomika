"""Связь с ChatStation (#38): откуда пришёл пользователь и чем закончились заказы. Контракт в CHATSTATION.md.
В событиях нет номера чата, имени и номера заказа партнёра."""
import re
import uuid

DEFAULT = "chatstation"
_START = re.compile(r"chatstation|cs_[A-Za-z0-9]{16,32}")


def campaign(payload):
    """Метка из /start или None. Параметр приходит от кого угодно, поэтому принимается только точный формат."""
    return payload if isinstance(payload, str) and _START.fullmatch(payload) else None


class Attribution:
    def __init__(self, store, enabled):
        self.store, self.enabled = store, enabled

    def opened(self, uid, payload, now):
        c = campaign(payload)
        if not self.enabled or not c:
            return None
        with self.store.lock:
            self.store.set(uid, campaign=c)
            if self.store.run("INSERT OR IGNORE INTO opens VALUES(?,?)", uid, c):
                self.store.add_event("open", c, now)
        return c

    def order(self, provider, order_id, campaign_id, commission, status, now):
        """Подтверждение или возврат из отчёта партнёра. Повтор ничего не меняет, возврат окончательный.
        Возвращает True, если создано новое событие."""
        if not self.enabled:
            return False
        if campaign(campaign_id) is None or status not in ("confirmed", "reversed"):
            raise ValueError("неверное событие")
        if type(commission) is not int or commission < 0:
            raise ValueError("комиссия в копейках, целое число")
        s = self.store
        with s.lock:
            s.db.execute("BEGIN IMMEDIATE")
            try:
                old = s.q("SELECT * FROM orders WHERE provider=? AND order_id=?", provider, order_id)
                changed = False
                if not old:
                    ref = uuid.uuid4().hex
                    s.run("INSERT INTO orders VALUES(?,?,?,?,?,?)", provider, order_id, ref, campaign_id, commission, status)
                    if status == "confirmed":
                        s.add_event("order_confirmed", campaign_id, now, ref, commission)
                        changed = True
                elif old[0]["status"] == "confirmed" and status == "reversed":
                    o = old[0]  # сторнируем ровно то, что начислили
                    s.run("UPDATE orders SET status='reversed' WHERE provider=? AND order_id=?", provider, order_id)
                    s.add_event("order_reversed", o["campaign"], now, o["ref"], -o["commission"])
                    changed = True
                s.db.execute("COMMIT")
                return changed
            except BaseException:
                s.db.execute("ROLLBACK")
                raise

    def events(self, after=0, limit=100):
        if not self.enabled:
            return []
        return [dict(r) for r in self.store.q("SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT ?", after, min(limit, 500))]
