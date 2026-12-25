"""Диалог и запуск. Логика ничего не знает о сети: отправка, цены и ссылки передаются снаружи."""
import datetime as dt
import html
import json
import re
import time
from urllib.parse import urlencode
from . import budget, geo, parse
from .catalog import CATEGORIES, PROVIDERS
from .links import aviasales
from .prices import Unavailable

B_FLIGHTS, B_HOTELS, B_RADAR = CATEGORIES["flights"], CATEGORIES["hotels"], "🔔 Радар цен"
B_BUDGET, B_ALL, B_HOME = "💰 Подбор по бюджету", "🧭 Все сервисы", "📍 Мой город"
EXTRAS = (("hotels", "🏨 Отель"), ("transfers", "🚕 Трансфер"), ("insurance", "🛡 Страховка"))
MAX_RADARS, RADAR_EVERY = 5, 6 * 3600
PRICE_NOTE = "Цены из недавних поисков Авиасейлс, на одного. Точную цену и наличие проверьте на сайте."
HOMES = ("MOW", "LED", "YKS", "OVB", "SVX", "KZN", "KJA", "IKT", "VVO", "KHV", "KRR", "UFA")
POPULAR = ("MOW", "LED", "AER", "KZN", "KGD", "MRV", "IST", "AYT", "DXB", "BKK", "HKT", "BJS")
AMOUNTS = (50, 100, 150, 200, 300, 500)  # тысяч рублей
MODES = {"f": None, "r": "radar", "b": "budget"}
PEOPLE = ("Один", "Вдвоём", "Втроём", "Вчетвером")


def rub(n):
    return "{:,} ₽".format(n).replace(",", " ")


class Bot:
    def __init__(self, cfg, store, prices, links, catalog, attribution, send, now=time.time):
        self.cfg, self.store, self.prices, self.links = cfg, store, prices, links
        self.catalog, self.attribution, self.send, self.now = catalog, attribution, send, now

    def today(self):
        return dt.datetime.fromtimestamp(self.now(), dt.timezone(dt.timedelta(hours=3))).date()

    def menu(self, uid=None):
        """Нижние кнопки. С сайтом билеты, радар и бюджет сразу открывают экран выбора pick.html."""
        have = self.catalog.categories()
        first = [t for c, t in (("flights", B_FLIGHTS), ("hotels", B_HOTELS)) if c in have]
        rows = [first] if first else []
        if "flights" in have:
            rows.append([B_RADAR, B_BUDGET])
        rows.append([B_ALL] if self.cfg.site else [B_ALL, B_HOME])
        pages = {}
        if self.cfg.site:
            home = self.store.user(uid)["home"] if uid else None
            page = self.cfg.site.rsplit("/", 1)[0] + "/pick.html?"
            pages = {t: {"web_app": {"url": page + urlencode({"k": k, **({"h": home} if home else {})})}}
                     for t, k in ((B_FLIGHTS, "f"), (B_RADAR, "r"), (B_BUDGET, "b"))}
        return {"keyboard": [[{"text": t, **pages.get(t, {})} for t in r] for r in rows], "resize_keyboard": True}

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
            return self.send(uid, text, self.menu(uid))
        notes = list(dict.fromkeys(n for _, n in buttons if n))
        if notes:
            text += "\n\n" + html.escape("\n".join(notes))
        return self.send(uid, text, {"inline_keyboard": [row for row, _ in buttons]})

    # --- входящие ---
    @staticmethod
    def grid(items, width=3):
        """Кнопки [(текст, данные)] рядами в формате reply()."""
        row = [{"text": t, "callback_data": d} for t, d in items]
        return [(row[i:i + width], "") for i in range(0, len(row), width)]

    def months(self, data, count=9):
        """Кнопки ближайших месяцев. data: строка, куда подставляется месяц."""
        y, m = self.today().year, self.today().month
        items = []
        for i in range(count):
            n = m - 1 + i
            year, month = y + n // 12, n % 12 + 1
            items.append((parse.MONTH_NAMES[month - 1] + (" %d" % year if month == 1 and i else ""), data % ("%d-%02d" % (year, month))))
        return self.grid(items)

    def ask_home(self, uid, kind="f", dest=""):
        self.store.set(uid, mode="home:%s:%s" % (kind, dest))  # помним, зачем спросили
        self.reply(uid, "Откуда летим? Выберите город или напишите его.",
                   self.grid([(geo.name(c), "h:%s:%s:%s" % (kind, c, dest)) for c in HOMES if c != dest]))

    def home_chosen(self, uid, kind, home, dest):
        self.store.set(uid, home=home, mode=MODES[kind])
        if kind == "b":
            return self.ask_amount(uid)
        if dest in geo.CITIES and dest != home:
            return self.ask_month(uid, kind, home, dest)
        return self.ask_dest(uid, kind, home)

    def ask_dest(self, uid, kind, home):
        self.reply(uid, "<b>%s → ?</b>\nВыберите город или напишите запрос: «в Сочи 15 июня туда и обратно»." % geo.name(home),
                   self.grid([(geo.name(c), "d:%s:%s:%s" % (kind, home, c)) for c in POPULAR if c != home]))

    def ask_month(self, uid, kind, origin, dest, both=False):
        self.reply(uid, "<b>%s %s %s</b>\nКогда летим? Выберите месяц." % (geo.name(origin), "⇄" if both else "→", geo.name(dest)),
                   self.months("m:%s:%s:%s:%%s:%d" % (kind, origin, dest, both)))

    def ask_amount(self, uid):
        self.reply(uid, "Сумма на всю поездку? Выберите или напишите всё сразу: «150 000 июнь 7 дней вдвоём море».",
                   self.grid([("%d тыс." % a, "b:%d" % a) for a in AMOUNTS]))

    def on_button(self, uid, data):
        """Данные кнопок приходят от клиента, поэтому проверяются так же строго, как текст."""
        kind, _, rest = data.partition(":")
        a = rest.split(":")
        city = lambda c: c in geo.CITIES
        month = lambda s: re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])(-[0-3]\d)?", s)
        if kind == "radar_off" and re.fullmatch(r"\d{1,18}", rest):
            n = self.store.run("DELETE FROM radars WHERE id=? AND uid=?", int(rest), uid)
            return self.reply(uid, "Радар выключен." if n else "Этот радар уже выключен.")
        if not self.catalog.providers("flights"):
            return self.reply(uid, "Этот раздел пока не подключён.")
        user = self.store.user(uid)
        if kind == "h" and len(a) == 3 and a[0] in MODES and city(a[1]):
            return self.home_chosen(uid, *a)
        if kind == "d" and len(a) == 3 and a[0] in ("f", "r") and city(a[1]) and city(a[2]) and a[1] != a[2]:
            return self.ask_month(uid, *a)
        if kind == "m" and len(a) == 5 and a[0] in ("f", "r") and city(a[1]) and city(a[2]) and a[1] != a[2] and month(a[3]) and a[4] in ("0", "1"):
            if a[3] < self.today().isoformat()[:len(a[3])]:
                return self.ask_month(uid, a[0], a[1], a[2], a[4] == "1")
            t = parse.Trip(a[1], a[2], a[3], a[4] == "1")
            return self.show_flights(uid, t) if a[0] == "f" else self.set_radar(uid, t, None)
        if kind == "b" and a[0].isdigit() and int(a[0]) in AMOUNTS:
            if len(a) == 1:
                return self.reply(uid, "Когда поездка?", self.months("b:%s:%%s" % a[0]))
            if len(a) == 2 and month(a[1]):
                return self.reply(uid, "Сколько взрослых?", self.grid(
                    [(p, "b:%s:%s:%d" % (a[0], a[1], i)) for i, p in enumerate(PEOPLE, 1)], 2))
            if len(a) == 3 and month(a[1]) and a[2] in ("1", "2", "3", "4") and user["home"]:
                return self.show_budget(uid, user["home"], int(a[0]) * 1000, a[1], 7, int(a[2]), "all")
        self.reply(uid, "Кнопка устарела. Выберите раздел внизу.")

    def on_update(self, upd):
        if "callback_query" in upd:
            q = upd["callback_query"]
            if isinstance(q.get("data"), str):
                self.on_button(q["from"]["id"], q["data"][:64])
            return
        msg = upd.get("message") or {}
        app = (msg.get("web_app_data") or {}).get("data")
        if (msg.get("chat") or {}).get("type") == "private" and isinstance(app, str):
            return self.on_app(msg["chat"]["id"], app[:500])
        if (msg.get("chat") or {}).get("type") != "private" or not isinstance(msg.get("text"), str):
            return
        self.on_text(msg["chat"]["id"], msg["text"].strip()[:500])

    def on_app(self, uid, raw):
        """Выбор с экрана pick.html. Данные приходят от клиента: принимается только ожидаемое."""
        try:
            q = json.loads(raw)
            k, o, m = q["k"], q["o"], q["m"]
            number = lambda key, low, high: q[key] if type(q[key]) is int and low <= q[key] <= high else 1 / 0
            if not (k in MODES and o in geo.CITIES and re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m)
                    and self.today().isoformat()[:7] <= m <= (self.today() + dt.timedelta(days=360)).isoformat()[:7]):
                raise ValueError
            if k == "b":
                if q["z"] not in ("all", "russia", "abroad", "sea"):
                    raise ValueError
                args = number("a", 5000, 10_000_000), m, number("n", 1, 30), number("p", 1, 9), q["z"]
            else:
                if q["d"] not in geo.CITIES or q["d"] == o:
                    raise ValueError
                t = parse.Trip(o, q["d"], m, bool(number("r", 0, 1)))
                target = number("t", 0, 9_999_999) if k == "r" else 0
        except (ValueError, KeyError, TypeError, ZeroDivisionError, RecursionError):
            return self.reply(uid, "Выбор не распознан. Откройте экран ещё раз кнопкой внизу.")
        if not self.catalog.providers("flights"):
            return self.reply(uid, "Этот раздел пока не подключён.")
        self.store.set(uid, home=o, mode=None)
        if k == "b":
            return self.show_budget(uid, o, *args)
        return self.show_flights(uid, t) if k == "f" else self.set_radar(uid, t, target or None)

    def on_text(self, uid, text):
        if re.match(r"/start\b", text):
            self.attribution.opened(uid, text[6:].strip(), self.now())
            self.store.set(uid, mode=None)
            about = "Поиск билетов, радар цен и подбор поездки по бюджету. Бесплатно, без подписки и наценок."
            if self.cfg.site:
                return self.reply(uid, about + "\n\nНажмите «%s» внизу. Можно и написать: «Якутск Москва март»." % B_FLIGHTS)
            self.reply(uid, about)
            if not self.catalog.providers("flights"):
                return None
            home = self.store.user(uid)["home"]
            return self.ask_dest(uid, "f", home) if home else self.ask_home(uid)
        if text == "/help":
            return self.reply(uid, "Кнопки внизу открывают поиск, радар и подбор по бюджету.\n/radars покажет ваши радары, "
                              "/forget удалит ваши данные.\n\nКнопки ведут на сервисы напрямую или через сайт Трипономики. Партнёрские ссылки отмечены словом «Реклама»: "
                              "сервис может заплатить боту комиссию, для вас цена не меняется.")
        if text == "/forget":
            self.store.forget(uid)
            return self.reply(uid, "Ваш город и радары удалены. Из резервных копий они исчезнут через 7 дней.")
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
            self.store.set(uid, mode=None if mode in ("flights", "home") else mode)
            home = self.store.user(uid)["home"]
            if mode == "home" or not home:
                return self.ask_home(uid, {"radar": "r", "budget": "b"}.get(mode, "f"))
            return self.ask_amount(uid) if mode == "budget" else self.ask_dest(uid, "r" if mode == "radar" else "f", home)
        user = self.store.user(uid)
        mode = user["mode"] or "flights"
        if mode.startswith("home:"):
            _, kind, dest = mode.split(":")
            found = geo.find(text)
            if len(found) == 1 and not parse.money(text) and not re.search(r"\d", text) and not self.has_date(text):
                return self.home_chosen(uid, kind, found[0][1], dest)
            mode = MODES[kind] or "flights"  # вместо города человек сразу написал весь запрос
            self.store.set(uid, mode=MODES[kind])
        if not self.catalog.providers("flights"):
            return self.reply(uid, "Выберите раздел кнопкой внизу.")
        try:
            {"flights": self.do_flights, "radar": self.do_radar, "budget": self.do_budget}.get(mode, self.do_flights)(uid, user, text)
        except parse.NeedOrigin as ex:
            self.ask_home(uid, "r" if mode == "radar" else "f", ex.dest)
        except parse.NeedDate as ex:
            self.ask_month(uid, "r" if mode == "radar" else "f", ex.origin, ex.dest, ex.round_trip)
        except parse.NoCity as ex:
            names = [geo.name(c) for c in geo.suggest(text)]
            self.reply(uid, "Город не распознан. Возможно, это %s? Напишите запрос ещё раз." % " или ".join(names) if names else str(ex))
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

    def has_date(self, text):
        try:
            return parse.when(text, self.today()) is not None
        except parse.Unclear:
            return True

    def do_flights(self, uid, user, text):
        self.show_flights(uid, parse.trip(text, user["home"], self.today()))

    def more(self, t):
        """Ряд под ценами: другой вид поиска и радар в одно нажатие."""
        data = "%s:%s:%s:" % (t.origin, t.dest, t.when)
        return self.grid([("→ В одну сторону" if t.round_trip else "⇄ Туда и обратно", "m:f:%s%d" % (data, not t.round_trip)),
                          ("🔔 Следить за ценой", "m:r:%s%d" % (data, t.round_trip))], 2)

    def show_flights(self, uid, t):
        p = PROVIDERS["aviasales"]
        title = "<b>%s %s %s</b>, %s" % (geo.name(t.origin), "⇄" if t.round_trip else "→", geo.name(t.dest), parse.human(t.when))
        day = t.when if len(t.when) == 10 and not t.round_trip else None
        fallback = aviasales(t.origin, t.dest, day)
        try:
            fares = self.prices.fares(t.origin, t.dest, t.when, t.round_trip, self.today())
        except Unavailable:
            return self.reply(uid, title + "\nЦены сейчас недоступны. Их можно посмотреть на сайте.",
                              [self.button(uid, p, "Открыть Авиасейлс", fallback)] + self.more(t) + self.extras(uid))
        if not fares:
            return self.reply(uid, title + "\nНедавних цен по этому маршруту нет. Проверьте на сайте или выберите другой месяц.",
                              [self.button(uid, p, "Открыть Авиасейлс", fallback)] + self.more(t) + self.extras(uid))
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
                    for f in best] + self.more(t) + self.extras(uid))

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
        self.show_budget(uid, origin, amount, month[:7], parse.nights(text), parse.people(text), budget.where(text))

    def show_budget(self, uid, origin, amount, month, nights, people, zone):
        try:
            options = budget.pick(self.prices, origin, month, amount, nights, people, zone, self.today())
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
        self.set_radar(uid, parse.trip(text, user["home"], self.today()), parse.money(text))

    def set_radar(self, uid, t, target):
        fresh = not self.store.q("SELECT 1 FROM radars WHERE uid=? AND origin=? AND dest=? AND whn=? AND round=?",
                                 uid, t.origin, t.dest, t.when, t.round_trip)
        if fresh and self.store.q("SELECT count(*) n FROM radars WHERE uid=?", uid)[0]["n"] >= MAX_RADARS:
            return self.reply(uid, "Одновременно работает до %d радаров. Выключите лишний: /radars." % MAX_RADARS)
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
