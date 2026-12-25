"""Диалог и запуск. Логика ничего не знает о сети: отправка, цены и ссылки передаются снаружи."""
import datetime as dt
import html
import re
import time
from . import budget, geo, parse
from .catalog import CATEGORIES, PROVIDERS
from .links import aviasales
from .prices import Unavailable

B_FLIGHTS, B_HOTELS, B_RADAR = CATEGORIES["flights"], CATEGORIES["hotels"], "🔔 Радар цен"
B_BUDGET, B_ALL, B_HOME = "💰 Подбор по бюджету", "🧭 Все сервисы", "📍 Мой город"
EXTRAS = (("hotels", "🏨 Отель"), ("transfers", "🚕 Трансфер"), ("insurance", "🛡 Страховка"))
MAX_RADARS, RADAR_EVERY = 5, 6 * 3600
PRICE_NOTE = "Цены из недавних поисков Авиасейлс, на одного. Точную цену и наличие проверьте на сайте."
ASK = {
    "flights": "Напишите маршрут и месяц или дату. Например:\nЯкутск Москва март\nв Сочи 15 июня туда и обратно",
    "radar": "Напишите маршрут для радара. Можно указать желаемую цену. Например:\nЯкутск Москва март до 15 000",
    "budget": "Напишите сумму на всю поездку, месяц, срок и сколько вас. Например:\n150 000 июнь 7 дней вдвоём море",
    "home": "Из какого города вы обычно летаете?",
}


def rub(n):
    return "{:,} ₽".format(n).replace(",", " ")


class Bot:
    def __init__(self, cfg, store, prices, links, catalog, attribution, send, now=time.time):
        self.cfg, self.store, self.prices, self.links = cfg, store, prices, links
        self.catalog, self.attribution, self.send, self.now = catalog, attribution, send, now

    def today(self):
        return dt.datetime.fromtimestamp(self.now(), dt.timezone(dt.timedelta(hours=3))).date()

    def menu(self):
        have = self.catalog.categories()
        first = [t for c, t in (("flights", B_FLIGHTS), ("hotels", B_HOTELS)) if c in have]
        rows = [first] if first else []
        if "flights" in have:
            rows.append([B_RADAR, B_BUDGET])
        rows.append([B_ALL, B_HOME])
        return {"keyboard": [[{"text": t} for t in r] for r in rows], "resize_keyboard": True}

    def button(self, uid, provider, text, url=None):
        link = self.links.make(provider, url, self.store.user(uid)["campaign"])
        return [{"text": text, "url": link.url}], link.note

    def extras(self, uid):
        """Ряд «к поездке» под билетами: по одному подключённому сервису на раздел."""
        row, notes = [], []
        for category, label in EXTRAS:
            for p in self.catalog.providers(category)[:1]:
                buttons, note = self.button(uid, p, label)
                row += buttons
                notes += [note] if note else []
        return [(row, "\n".join(notes))] if row else []

    def reply(self, uid, text, buttons=None):
        """buttons: список (ряд кнопок, рекламная пометка). Пометки всегда попадают в текст сообщения."""
        if not buttons:
            return self.send(uid, text, self.menu())
        notes = list(dict.fromkeys(n for _, n in buttons if n))
        if notes:
            text += "\n\n" + html.escape("\n".join(notes))
        return self.send(uid, text, {"inline_keyboard": [row for row, _ in buttons]})

    # --- входящие ---
    def on_update(self, upd):
        if "callback_query" in upd:
            q = upd["callback_query"]
            m = re.fullmatch(r"radar_off:(\d{1,18})", q.get("data") or "")
            if m:
                n = self.store.run("DELETE FROM radars WHERE id=? AND uid=?", int(m[1]), q["from"]["id"])
                self.reply(q["from"]["id"], "Радар выключен." if n else "Этот радар уже выключен.")
            return
        msg = upd.get("message") or {}
        if (msg.get("chat") or {}).get("type") != "private" or not isinstance(msg.get("text"), str):
            return
        self.on_text(msg["chat"]["id"], msg["text"].strip()[:500])

    def on_text(self, uid, text):
        if re.match(r"/start\b", text):
            self.attribution.opened(uid, text[6:].strip(), self.now())
            self.store.set(uid, mode=None)
            return self.reply(uid, "Поиск билетов, радар цен и подбор поездки по бюджету. Бесплатно, без подписки и наценок.\n\n" + ASK["flights"])
        if text == "/help":
            return self.reply(uid, "Кнопки внизу открывают поиск, радар и подбор по бюджету.\n/radars покажет ваши радары, "
                              "/forget удалит ваши данные.\n\nКнопки ведут на сервисы напрямую или через сайт Трипономики. Партнёрские ссылки отмечены словом «Реклама»: "
                              "сервис может заплатить боту комиссию, для вас цена не меняется.")
        if text == "/forget":
            self.store.forget(uid)
            return self.reply(uid, "Ваш город и радары удалены.")
        if text == "/radars":
            return self.show_radars(uid)
        if text == B_ALL:
            return self.show_all(uid)
        if text == B_HOTELS:
            return self.show_category(uid, "hotels")
        mode = {B_FLIGHTS: "flights", B_RADAR: "radar", B_BUDGET: "budget", B_HOME: "home"}.get(text)
        if mode:
            if mode != "home" and not self.catalog.providers("flights"):
                return self.reply(uid, "Этот раздел пока не подключён.")
            self.store.set(uid, mode=mode)
            return self.reply(uid, ASK[mode])
        user = self.store.user(uid)
        mode = user["mode"] or "flights"
        if mode != "home" and not self.catalog.providers("flights"):
            return self.reply(uid, "Выберите раздел кнопкой внизу.")
        try:
            {"flights": self.do_flights, "radar": self.do_radar, "budget": self.do_budget, "home": self.do_home}[mode](uid, user, text)
        except parse.Unclear as ex:
            self.reply(uid, str(ex))

    # --- разделы ---
    def show_category(self, uid, category):
        providers = self.catalog.providers(category)
        if not providers:
            return self.reply(uid, "Этот раздел пока не подключён.")
        self.reply(uid, "<b>%s</b>\nПоиск и оплата проходят на сайте сервиса." % CATEGORIES[category],
                   [self.button(uid, p, p.name) for p in providers])

    def show_all(self, uid):
        rows = [self.button(uid, p, "%s · %s" % (CATEGORIES[c], p.name))
                for c in self.catalog.categories() for p in self.catalog.providers(c)]
        self.reply(uid, "<b>Сервисы для поездки</b>\nПоиск и оплата проходят на сайте сервиса." if rows
                   else "Сервисы пока не подключены.", rows)

    def do_home(self, uid, user, text):
        found = geo.find(text)
        if len(found) != 1:
            raise parse.Unclear("Город не распознан. Напишите один город, например: Якутск.")
        self.store.set(uid, home=found[0][1], mode=None)
        self.reply(uid, "Город сохранён: %s. Теперь можно писать только город назначения." % geo.name(found[0][1]))

    def do_flights(self, uid, user, text):
        t = parse.trip(text, user["home"], self.today())
        p = PROVIDERS["aviasales"]
        title = "<b>%s %s %s</b>, %s" % (geo.name(t.origin), "⇄" if t.round_trip else "→", geo.name(t.dest), parse.human(t.when))
        day = t.when if len(t.when) == 10 and not t.round_trip else None
        fallback = aviasales(t.origin, t.dest, day)
        try:
            fares = self.prices.fares(t.origin, t.dest, t.when, t.round_trip, self.today())
        except Unavailable:
            return self.reply(uid, title + "\nЦены сейчас недоступны. Их можно посмотреть на сайте.",
                              [self.button(uid, p, "Открыть Авиасейлс", fallback)] + self.extras(uid))
        if not fares:
            return self.reply(uid, title + "\nНедавних цен по этому маршруту нет. Проверьте на сайте или выберите другой месяц.",
                              [self.button(uid, p, "Открыть Авиасейлс", fallback)] + self.extras(uid))
        best, seen = [], set()
        for f in fares:
            if (f.depart, f.back) not in seen:
                seen.add((f.depart, f.back))
                best.append(f)
        best = best[:3]
        lines = ["%s: от %s, %s" % (self.dates(f), rub(f.price), "без пересадок" if not f.transfers else "пересадок: %d" % f.transfers)
                 for f in best]
        self.reply(uid, title + "\n\n" + "\n".join(lines) + "\n\n" + PRICE_NOTE,
                   [self.button(uid, p, "%s · от %s" % (self.dates(f), rub(f.price)), aviasales(t.origin, t.dest, f.depart, f.back))
                    for f in best] + self.extras(uid))

    @staticmethod
    def dates(f):
        short = lambda d: d[8:10] + "." + d[5:7]
        return short(f.depart) + (" – " + short(f.back) if f.back else "")

    def do_budget(self, uid, user, text):
        amount, month = parse.money(text), parse.when(text, self.today())
        if not amount or not 5000 <= amount <= 10_000_000:
            raise parse.Unclear("Укажите сумму от 5 000 до 10 000 000 ₽, например: 150 000 июнь 7 дней.")
        if not month:
            raise parse.Unclear("Добавьте месяц, например: 150 000 июнь 7 дней.")
        found = geo.find(text)
        origin = found[0][1] if found else user["home"]
        if not origin:
            raise parse.Unclear("Откуда летим? Допишите город, например: из Якутска 150 000 июнь 7 дней.")
        nights, people = parse.nights(text), parse.people(text)
        try:
            options = budget.pick(self.prices, origin, month[:7], amount, nights, people, budget.where(text), self.today())
        except Unavailable:
            return self.reply(uid, "Цены сейчас недоступны, поэтому подбор не рассчитан. Попробуйте позже.")
        if not options:
            return self.reply(uid, "На %s вариантов не нашлось. Попробуйте другой месяц, срок или сумму." % rub(amount))
        blocks, buttons = [], []
        for o in options[:3]:
            blocks.append("<b>%s</b>, %s: около %s\nБилеты %s, жильё %s, еда и прочее %s" % (
                geo.name(o.code), self.dates(o.fare), rub(o.total), rub(o.flight), rub(o.stay), rub(o.daily)))
            buttons.append(self.button(uid, PROVIDERS["aviasales"], "Билеты: %s" % geo.name(o.code),
                                       aviasales(origin, o.code, o.fare.depart, o.fare.back, people)))
        self.reply(uid, "Из города %s, взрослых: %d, до %s\n\n%s\n\nБилеты по недавним поискам Авиасейлс. Жильё, еда и прочее: "
                   "примерная оценка, а не цены сервисов. Страховка и визы не включены." % (
                       geo.name(origin), people, rub(amount), "\n\n".join(blocks)), buttons + self.extras(uid))

    # --- радар ---
    def do_radar(self, uid, user, text):
        t = parse.trip(text, user["home"], self.today())
        target = parse.money(text)
        fresh = not self.store.q("SELECT 1 FROM radars WHERE uid=? AND origin=? AND dest=? AND whn=? AND round=?",
                                 uid, t.origin, t.dest, t.when, t.round_trip)
        if fresh and self.store.q("SELECT count(*) n FROM radars WHERE uid=?", uid)[0]["n"] >= MAX_RADARS:
            raise parse.Unclear("Одновременно работает до %d радаров. Выключите лишний: /radars." % MAX_RADARS)
        try:
            fares = self.prices.fares(t.origin, t.dest, t.when, t.round_trip, self.today())
        except Unavailable:
            fares = []
        last = fares[0].price if fares else None
        self.store.run("INSERT INTO radars(uid,origin,dest,whn,round,target,last,checked) VALUES(?,?,?,?,?,?,?,?) "
                       "ON CONFLICT(uid,origin,dest,whn,round) DO UPDATE SET target=excluded.target, last=excluded.last, "
                       "checked=excluded.checked", uid, t.origin, t.dest, t.when, t.round_trip, target, last, int(self.now()))
        self.store.set(uid, mode=None)
        self.reply(uid, "Радар включён: %s → %s, %s%s.\n%s\n%s" % (
            geo.name(t.origin), geo.name(t.dest), parse.human(t.when), ", туда и обратно" if t.round_trip else "",
            "Сейчас от %s." % rub(last) if last else "Цены пока нет, сообщение придёт, когда она появится.",
            "Сообщение придёт при цене %s или ниже." % rub(target) if target else "Сообщение придёт при снижении хотя бы на 5%."))

    def show_radars(self, uid):
        rows = self.store.q("SELECT * FROM radars WHERE uid=? ORDER BY id", uid)
        if not rows:
            return self.reply(uid, "Радаров пока нет. Нажмите «%s»." % B_RADAR)
        self.reply(uid, "Нажмите на маршрут, чтобы выключить радар.", [
            ([{"text": "✕ %s → %s, %s" % (geo.name(r["origin"]), geo.name(r["dest"]), parse.human(r["whn"])),
               "callback_data": "radar_off:%d" % r["id"]}], "") for r in rows])

    def check_radars(self, limit=20):
        now, today = int(self.now()), self.today().isoformat()
        self.store.run("DELETE FROM radars WHERE whn < substr(?, 1, length(whn))", today)
        for r in self.store.q("SELECT * FROM radars WHERE checked<=? ORDER BY checked LIMIT ?", now - RADAR_EVERY, limit):
            self.store.run("UPDATE radars SET checked=? WHERE id=?", now, r["id"])
            try:
                fares = self.prices.fares(r["origin"], r["dest"], r["whn"], bool(r["round"]), self.today())
            except Unavailable:
                continue
            if not fares:
                continue
            f, last = fares[0], r["last"]
            if r["target"]:
                hit = f.price <= r["target"] and (last is None or last > r["target"] or f.price <= last * 0.95)
            else:
                hit = last is None or f.price <= last * 0.95
            if hit:
                note = "Цена по радару: <b>%s → %s</b>, %s: от %s" % (geo.name(r["origin"]), geo.name(r["dest"]), self.dates(f), rub(f.price))
                if last and last > f.price:
                    note += "\nБыло от %s." % rub(last)
                sent = self.reply(r["uid"], note + "\n\n" + PRICE_NOTE, [
                    self.button(r["uid"], PROVIDERS["aviasales"], "Проверить цену", aviasales(r["origin"], r["dest"], f.depart, f.back)),
                    ([{"text": "Выключить радар", "callback_data": "radar_off:%d" % r["id"]}], "")])
                if sent is False:
                    continue  # не доставлено: старая цена остаётся, повторим при следующей проверке
            # Точка отсчёта опускается только после сообщения, иначе медленное снижение осталось бы незамеченным.
            if hit or last is None or f.price > last:
                self.store.run("UPDATE radars SET last=? WHERE id=?", f.price, r["id"])
