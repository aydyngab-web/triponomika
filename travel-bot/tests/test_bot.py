import datetime as dt
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from travelbot import budget, geo, parse
from travelbot.bot import B_ALL, B_BUDGET, B_HOME, B_HOTELS, B_RADAR, MAX_RADARS, Bot
from travelbot.catalog import PROVIDERS, Catalog
from travelbot.chatstation import Attribution, campaign
from travelbot.config import Config, load
from travelbot.links import Links, aviasales
from travelbot.prices import Fare, Prices, Unavailable, tp_call
from travelbot.store import Store
from travelbot.worker import Dispatcher

TODAY = dt.date(2027, 2, 10)
NOW = dt.datetime(2027, 2, 10, 12, tzinfo=dt.timezone.utc).timestamp()
CS = "cs_" + "a1B2" * 5


class FakePrices:
    def __init__(self, fares=(), down=False):
        self.rows, self.down, self.calls = list(fares), down, []

    def fares(self, *a):
        self.calls.append(a)
        if self.down:
            raise Unavailable
        return self.rows


class Clock:
    t = NOW

    def __call__(self):
        return self.t


def partner_call(token, path, data=None):
    q = {"campaign_id": "7", "erid": "TESTerid1", "marker": data["marker"], "p": "9", "sub_id": "travel", "trs": data["trs"], "u": data["links"][0]["url"]}
    return {"result": {"links": [{"code": "success", "partner_url": "https://tp.media/r?" + urlencode(q)}]}}


class Base(unittest.TestCase):
    def make(self, prices=None, cfg=None, call=partner_call, sent_ok=True):
        self.cfg = cfg or Config(providers=("aviasales", "ostrovok"), chatstation=True)
        self.store, self.out, self.clock = Store(), [], Clock()
        self.prices = prices or FakePrices([Fare(9000, "2027-03-05"), Fare(9500, "2027-03-07", transfers=1)])
        self.ok = sent_ok

        def send(uid, text, markup):
            self.out.append((uid, text, markup))
            return self.ok
        return Bot(self.cfg, self.store, self.prices, Links(self.cfg, call, self.clock), Catalog(self.cfg.providers),
                   Attribution(self.store, self.cfg.chatstation), send, self.clock)

    def urls(self, i=-1):
        return [b["url"] for r in self.out[i][2].get("inline_keyboard", []) for b in r if "url" in b]


class ParseTest(unittest.TestCase):
    def trip(self, text, home=None):
        return parse.trip(text, home, TODAY)

    def test_routes(self):
        T = parse.Trip
        self.assertEqual(self.trip("Якутск Москва март"), T("YKS", "MOW", "2027-03"))
        self.assertEqual(self.trip("в Москву из Якутска 15 марта"), T("YKS", "MOW", "2027-03-15"))
        self.assertEqual(self.trip("из Санкт-Петербурга в Сочи 05.06 туда и обратно"), T("LED", "AER", "2027-06-05", True))
        self.assertEqual(self.trip("в Казань в мае", "YKS"), T("YKS", "KZN", "2027-05"))

    def test_past_month_moves_to_next_year(self):
        self.assertEqual(parse.when("январь", TODAY), "2028-01")
        self.assertEqual(parse.when("9 февраля", dt.date(2027, 2, 20)), "2028-02-09")
        self.assertEqual(parse.when("февраль", TODAY), "2027-02")

    def test_unclear(self):
        for text in ("привет", "Москва март", "Якутск Москва", "Якутск Москва 31 июня", "Якутск Москва 01.02.2027",
                     "Якутск Москва Сочи март", "Якутск Москва 05.13", "Якутск Москва март 2029", "из Якутска март"):
            with self.subTest(text), self.assertRaises(parse.Unclear):
                self.trip(text)
        with self.assertRaises(parse.Unclear):
            self.trip("Якутск март", "YKS")

    def test_money(self):
        for text, n in (("100000 июнь", 100000), ("100 000 июнь", 100000), ("150к", 150000), ("80 тыс на двоих", 80000),
                        ("1,5 млн", 1500000), ("март 2027 до 15 000", 15000), ("Якутск Москва март 2027", None),
                        ("15.03.2027", None), ("7 дней", None)):
            with self.subTest(text):
                self.assertEqual(parse.money(text), n)
        self.assertEqual(parse.when("1.5 млн июнь", TODAY), "2027-06")

    def test_party_and_nights(self):
        self.assertEqual((parse.people("вдвоём"), parse.people("3 взрослых"), parse.people("июнь")), (2, 3, 1))
        self.assertEqual((parse.nights("10 дней"), parse.nights("5 ночей"), parse.nights("")), (10, 5, 7))

    def test_every_city_is_found_by_name(self):
        for code, c in geo.DEST.items():
            self.assertEqual([x[1] for x in geo.find(c[0])], [code])
        for text, codes in (("Из Нижнего Новгорода в Ростов-на-Дону", ["GOJ", "ROV"]), ("Красноярск Тбилиси", ["KJA", "TBS"]),
                            ("KJA TBS", ["KJA", "TBS"]), ("в Южно-Сахалинск", ["UUS"]), ("на Бали", ["DPS"])):
            self.assertEqual([x[1] for x in geo.find(text)], codes)

    def test_plain_words_are_not_cities(self):
        self.assertEqual(geo.find("хочу полететь по России в мае с мамой, тур или билеты туда и обратно вдвоём на море до 50 тысяч, либо летом"), [])

    def test_typos_are_suggested(self):
        self.assertEqual(geo.suggest("Краснаярск"), ["KJA"])
        self.assertEqual(geo.suggest("спасибо большое"), [])


class PricesTest(unittest.TestCase):
    ROWS = [{"price": 9000, "departure_at": "2027-03-05T10:00:00+09:00", "transfers": 0},
            {"price": 5000, "departure_at": "2027-02-01T10:00:00+09:00"}, {"price": 0, "departure_at": "2027-03-06"},
            {"price": "x", "departure_at": "2027-03-06"}, {"departure_at": "2027-03-06"}, None]

    def test_filters_and_caches(self):
        calls = []
        p = Prices("T", lambda *a: calls.append(a) or {"success": True, "data": self.ROWS}, Clock())
        for _ in range(2):
            self.assertEqual(p.fares("YKS", "MOW", "2027-03", False, TODAY), [Fare(9000, "2027-03-05")])
        self.assertEqual(len(calls), 1)
        self.assertNotIn("T", calls[0][1].split("?")[0].split("/"))

    def test_no_key_or_bad_answer_is_unavailable(self):
        for p in (Prices(""), Prices("T", lambda *a: {"success": False}), Prices("T", lambda *a: [])):
            with self.assertRaises(Unavailable):
                p.fares("YKS", "MOW", "2027-03", False, TODAY)

    def test_network_error_hides_details(self):
        def boom(*a, **k):
            raise OSError("секрет T0KEN")
        with self.assertRaises(Unavailable) as c:
            tp_call("T0KEN", "/x", opener=boom)
        self.assertNotIn("T0KEN", str(c.exception))

    def test_token_only_in_header(self):
        seen = []
        tp_call("T0KEN", "/x", opener=lambda r, timeout: seen.append(r) or io.BytesIO(b"{}"))
        self.assertNotIn("T0KEN", seen[0].full_url)
        self.assertEqual(seen[0].get_header("X-access-token"), "T0KEN")


class LinksTest(unittest.TestCase):
    ON = Config(partner_links=True, tp_token="t", tp_marker="1", tp_trs="2")
    P = PROVIDERS["aviasales"]

    def test_off_by_default(self):
        def never(*a):
            self.fail("запрос при выключенных партнёрских ссылках")
        link = Links(Config(tp_token="t", tp_marker="1", tp_trs="2"), never).make(self.P)
        self.assertEqual((link.url, link.note), (self.P.url, ""))

    def test_partner_link_is_marked_and_carries_campaign(self):
        calls = []
        links = Links(self.ON, lambda *a: calls.append(a) or partner_call(*a), Clock())
        for people in (1, 2):
            url = aviasales("YKS", "MOW", "2027-03-05", people=people)
            link = links.make(self.P, url, CS)
            q = parse_qs(urlsplit(link.url).query)
            self.assertEqual((q["u"], q["sub_id"], q["marker"], q["trs"], q["erid"]), ([url], [CS], ["1"], ["2"], ["TESTerid1"]))
            self.assertIn("Реклама. Авиасейлс (aviasales.ru), erid: TESTerid1", link.note)
        self.assertEqual(len(calls), 1)

    def test_bad_answer_gives_plain_link(self):
        for url in ("https://tp.media/r?u=https://www.aviasales.ru/", "http://tp.media/r?erid=a&u=https://www.aviasales.ru/",
                    "https://evil.test/r?erid=a&u=https://www.aviasales.ru/", "https://tp.media/r?erid=a&u=https://evil.test/"):
            bad = lambda *a: {"result": {"links": [{"code": "success", "partner_url": url}]}}
            self.assertEqual(Links(self.ON, bad).make(self.P).url, self.P.url)

    def test_outage_keeps_known_links_and_retries(self):
        clock, state = Clock(), {"ok": False}

        def call(*a):
            if not state["ok"]:
                raise Unavailable
            return partner_call(*a)
        links = Links(self.ON, call, clock)
        self.assertEqual(links.make(self.P).note, "")
        state["ok"] = True
        clock.t += 301
        self.assertTrue(links.make(self.P).note)
        state["ok"] = False
        clock.t += 8 * 86400
        self.assertTrue(links.make(self.P).note)

    def test_site_mode(self):
        links = Links(Config(site="https://site.test/go.html"),
                      lambda *a: self.fail("сеть не нужна"))
        link = links.make(self.P, aviasales("YKS", "MOW", "2027-03-05", people=2), CS)
        self.assertEqual((link.url, link.note), ("https://site.test/go.html?s=aviasales&f=YKS0503MOW2&c=" + CS, ""))
        self.assertEqual(links.make(PROVIDERS["ostrovok"]).url, "https://site.test/go.html?s=ostrovok")
        for bad in ("http://site.test/", "https://site.test/?a=1", "https://u@site.test/"):
            with self.assertRaises(ValueError):
                load({"TRAVEL_SITE": bad})

    def test_foreign_address_rejected(self):
        with self.assertRaises(ValueError):
            Links(Config()).make(self.P, "https://evil.test/")

    def test_aviasales_url(self):
        self.assertEqual(aviasales("YKS", "MOW", "2027-03-05", "2027-03-12"), "https://www.aviasales.ru/search/YKS0503MOW12031")


class DialogTest(Base):
    def test_flights(self):
        b = self.make()
        b.on_text(1, "Якутск Москва март")
        self.assertIn("9 000 ₽", self.out[-1][1])
        self.assertEqual(self.urls()[0], "https://www.aviasales.ru/search/YKS0503MOW1")
        self.assertNotIn("Реклама", self.out[-1][1])

    def test_no_invented_prices_when_source_down(self):
        b = self.make(FakePrices(down=True))
        b.on_text(1, "Якутск Москва 5 марта")
        self.assertNotIn("₽", self.out[-1][1])
        self.assertEqual(self.urls(), ["https://www.aviasales.ru/search/YKS0503MOW1", "https://ostrovok.ru/"])
        b.on_text(1, B_BUDGET)
        b.on_text(1, "из Якутска 150 000 июнь")
        self.assertIn("подбор не рассчитан", self.out[-1][1])

    def test_ad_note_visible_with_partner_links(self):
        b = self.make(cfg=Config(partner_links=True, tp_token="t", tp_marker="1", tp_trs="2"))
        b.on_text(1, "Якутск Москва март")
        self.assertEqual(self.out[-1][1].count("Реклама."), 1)

    def test_trip_extras_under_tickets(self):
        site = "https://site.test/go.html"
        b = self.make(cfg=Config(providers=tuple(PROVIDERS), site=site))
        b.on_text(1, "Якутск Москва март")
        rows = self.out[-1][2]["inline_keyboard"]
        self.assertEqual([x["text"] for x in rows[-1]], ["🏨 Отель", "🚕 Трансфер", "🛡 Страховка"])
        self.assertEqual([x["url"] for x in rows[-1]], [site + "?s=" + k for k in ("ostrovok", "kiwitaxi", "cherehapa")])
        self.assertIn("s=aviasales", rows[0][0]["url"])
        b = self.make(cfg=Config())
        b.on_text(1, "Якутск Москва март")
        self.assertEqual(len(self.out[-1][2]["inline_keyboard"]), 3)  # неподключённых кнопок нет

    def test_home(self):
        b = self.make()
        b.on_text(1, B_HOME)
        b.on_text(1, "живу в Якутске")
        b.on_text(1, "Москва март")
        self.assertEqual(self.prices.calls[-1][:2], ("YKS", "MOW"))

    def test_only_connected_services_visible(self):
        b = self.make(cfg=Config())
        b.on_text(1, B_HOTELS)
        self.assertIn("не подключён", self.out[-1][1])
        self.assertNotIn(B_HOTELS, json.dumps(b.menu(), ensure_ascii=False))
        b.on_text(1, B_ALL)
        self.assertEqual(self.urls(), ["https://www.aviasales.ru/"])
        b = self.make(cfg=Config(providers=()))
        b.on_text(1, "Якутск Москва март")
        self.assertEqual((self.prices.calls, self.urls()), ([], []))
        with self.assertRaises(ValueError):
            Catalog(("casino",))

    def test_groups_and_odd_updates_ignored(self):
        b = self.make()
        for u in ({}, {"message": {"chat": {"id": 1, "type": "group"}, "text": "Якутск"}},
                  {"message": {"chat": {"id": 1, "type": "private"}, "photo": []}}, {"callback_query": {"from": {"id": 1}}}):
            b.on_update(u)
        self.assertEqual(self.out, [])

    def test_forget(self):
        b = self.make()
        b.on_text(1, "/start " + CS)
        b.on_text(1, B_RADAR)
        b.on_text(1, "Якутск Москва март")
        b.on_text(1, "/forget")
        for t in ("radars", "opens"):
            self.assertEqual(self.store.q("SELECT * FROM %s" % t), [])
        self.assertIsNone(self.store.user(1)["campaign"])


class ButtonsTest(Base):
    def tap(self, b, label, uid=1):
        """Нажимает кнопку с таким текстом в последнем сообщении."""
        data = [x["callback_data"] for r in self.out[-1][2]["inline_keyboard"] for x in r if x["text"] == label and "callback_data" in x]
        self.assertEqual(len(data), 1, label)
        self.assertLessEqual(len(data[0].encode()), 64)
        b.on_update({"callback_query": {"id": "1", "from": {"id": uid}, "data": data[0]}})

    def test_flight_without_typing(self):
        b = self.make()
        b.on_text(1, "/start chatstation")
        for label in ("Якутск", "Москва", "март"):
            self.tap(b, label)
        self.assertEqual(self.prices.calls[-1][:4], ("YKS", "MOW", "2027-03", False))
        self.tap(b, "⇄ Туда и обратно")
        self.assertTrue(self.prices.calls[-1][3])
        self.tap(b, "🔔 Следить за ценой")
        self.assertIn("Радар включён", self.out[-1][1])
        self.assertEqual(self.store.q("SELECT round FROM radars")[0]["round"], 1)

    def test_radar_and_budget_without_typing(self):
        b = self.make(FakePrices([Fare(20000, "2027-06-01", "2027-06-08")]))
        b.on_text(1, B_RADAR)
        for label in ("Казань", "Сочи", "июнь"):
            self.tap(b, label)
        self.assertIn("Радар включён: Казань → Сочи", self.out[-1][1])
        b.on_text(1, B_BUDGET)
        for label in ("200 тыс.", "июнь", "Вдвоём"):
            self.tap(b, label)
        self.assertIn("взрослых: 2, до 200 000 ₽", self.out[-1][1])

    def test_missing_parts_are_asked(self):
        b = self.make()
        b.on_text(1, "Сочи июнь")
        self.assertIn("Откуда", self.out[-1][1])
        b.on_text(1, "Красноярск")
        self.assertIn("Красноярск → Сочи", self.out[-1][1])
        self.tap(b, "июнь")
        self.assertEqual(self.prices.calls[-1][:3], ("KJA", "AER", "2027-06"))
        b.on_text(1, "в Тбилиси туда и обратно")
        self.assertIn("Красноярск ⇄ Тбилиси", self.out[-1][1])
        b.on_text(1, "Краснаярск март")
        self.assertIn("Возможно, это Красноярск?", self.out[-1][1])

    def test_months_cross_year(self):
        b = self.make()
        self.clock.t += 280 * 86400  # ноябрь 2027
        rows = [x for row, _ in b.months("%s") for x in row]
        self.assertEqual([(x["text"], x["callback_data"]) for x in rows[:3]],
                         [("ноябрь", "2027-11"), ("декабрь", "2027-12"), ("январь 2028", "2028-01")])

    def test_forged_and_old_buttons(self):
        b = self.make()
        for data in ("", "m", "m:f:YKS:MOW:2027-13:0", "m:f:YKS:YKS:2027-03:0", "m:f:YKS:XXX:2027-03:0", "m:x:YKS:MOW:2027-03:0", "h:f:XXX:",
                     "h::YKS:", "d:f:YKS", "b:7", "b:50:2027-06:9", "b:50:2027-06:", "b:50:2027-06:1", "radar_off:x", "radar_off:1;DROP"):
            with self.subTest(data):
                b.on_update({"callback_query": {"id": "1", "from": {"id": 1}, "data": data}})
                self.assertIn("устарела", self.out[-1][1])
        b.on_update({"callback_query": {"id": "1", "from": {"id": 1}, "data": "m:f:YKS:MOW:2027-01:0"}})
        self.assertIn("Выберите месяц", self.out[-1][1])
        self.assertEqual(self.prices.calls, [])
        self.store.set(1, home="YKS")
        for data in ("b:50:2027-06:", "m:f:YKS:MOW:2027-03:"):
            b.on_button(1, data)
            self.assertIn("устарела", self.out[-1][1])


class PickScreenTest(Base):
    def app(self, **q):
        self.b.on_update({"message": {"chat": {"id": 1, "type": "private"}, "web_app_data": {"data": json.dumps(q)}}})

    def setUp(self):
        self.b = self.make(FakePrices([Fare(20000, "2027-06-01", "2027-06-08")]), Config(providers=tuple(PROVIDERS), site="https://site.test/t/go.html"))

    def test_menu_opens_screen_with_home(self):
        self.b.on_text(1, "/start")
        self.assertEqual(len(self.out), 1)
        first = self.out[-1][2]["keyboard"][0][0]
        self.assertEqual(first["web_app"]["url"], "https://site.test/t/pick.html?k=f")
        self.store.set(1, home="IKT")
        self.assertEqual(self.b.menu(1)["keyboard"][1][1]["web_app"]["url"], "https://site.test/t/pick.html?k=b&h=IKT")
        self.assertNotIn("web_app", json.dumps(self.make().menu(1)))

    def test_choices(self):
        self.app(k="f", o="IKT", d="MOW", m="2027-06", r=1)
        self.assertEqual(self.prices.calls[-1][:4], ("IKT", "MOW", "2027-06", True))
        self.assertEqual(self.store.user(1)["home"], "IKT")
        self.app(k="r", o="IKT", d="MOW", m="2027-06", r=1, t=15000)
        self.assertIn("при цене 15 000 ₽", self.out[-1][1])
        self.app(k="r", o="IKT", d="LED", m="2027-06", r=1, t=0)
        self.assertIn("хотя бы на 5%", self.out[-1][1])
        self.app(k="b", o="IKT", a=300000, m="2027-06", n=7, p=2, z="sea")
        self.assertIn("взрослых: 2, до 300 000 ₽", self.out[-1][1])

    def test_bad_choices(self):
        good = dict(k="f", o="IKT", d="MOW", m="2027-06", r=1)
        bud = dict(k="b", o="IKT", a=300000, m="2027-06", n=7, p=2, z="sea")
        for q in ({}, dict(good, k="x"), dict(good, k=[]), dict(good, o="XXX"), dict(good, d="IKT"), dict(good, m="2027-01"), dict(good, m="2029-01"),
                  dict(good, r="1"), dict(good, r=True), dict(good, k="r", t=-1), dict(good, k="r"), dict(bud, a=1), dict(bud, p=10), dict(bud, n=0), dict(bud, z="<b>")):
            with self.subTest(q):
                self.app(**q)
                self.assertIn("не распознан", self.out[-1][1])
        self.b.on_app(1, "[" * 400)
        self.b.on_app(1, "5")
        self.assertEqual(self.prices.calls, [])


class WorkerTest(unittest.TestCase):
    def test_people_do_not_wait_for_each_other_and_order_is_kept(self):
        gate, done, seen = threading.Event(), threading.Event(), []

        def handler(uid, item):
            if uid == 1:
                gate.wait(5)
            seen.append((uid, item))
            if item == "сбой":
                raise RuntimeError
            if item == "конец":
                done.set()
        d = Dispatcher(handler, workers=2, per_user=4)
        with self.assertLogs("travelbot", "ERROR"):
            self.assertEqual([d.submit(1, i) for i in ("а", "сбой", "б", "конец", "лишнее")], [True] * 4 + [False])
            self.assertTrue(d.submit(2, "в"))
            for _ in range(200):
                if seen:
                    break
                time.sleep(0.01)
            self.assertEqual(seen, [(2, "в")])
            gate.set()
            self.assertTrue(done.wait(5))
            d.pool.shutdown()
        self.assertEqual([i for u, i in seen if u == 1], ["а", "сбой", "б", "конец"])
        self.assertEqual((d.size, d.queues), (0, {}))


class BackupTest(unittest.TestCase):
    def test_daily_copy_and_rotation(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(os.path.join(d, "a.sqlite3"))
            s.set(5, home="YKS")
            folder = Path(d, "backup")
            self.assertEqual([s.backup(folder, "2027-02-%02d" % i) for i in (1, 1, *range(2, 10))], [True, False] + [True] * 8)
            names = sorted(p.name for p in folder.iterdir())
            self.assertEqual((len(names), names[0]), (7, "travel-2027-02-03.sqlite3"))
            self.assertEqual((folder / names[-1]).stat().st_mode & 0o077, 0)
            copy = sqlite3.connect(folder / names[-1])
            self.assertEqual(copy.execute("SELECT home FROM users WHERE id=5").fetchone()[0], "YKS")
            copy.close()


class BudgetTest(Base):
    def test_total_for_party_fits(self):
        p = FakePrices([Fare(20000, "2027-06-01", "2027-06-08"), Fare(1000, "2027-06-01", "2027-06-02")])
        r = budget.pick(p, "YKS", "2027-06", 150000, 7, 2, "russia", TODAY)
        self.assertTrue(r)
        self.assertTrue(all(o.total <= 150000 and o.flight == 40000 and o.fare.nights == 7 for o in r))
        self.assertTrue(all(not geo.DEST[o.code][1] for o in r))
        self.assertEqual([o.total for o in r], sorted(o.total for o in r))
        kzn = next(o for o in r if o.code == "KZN")
        self.assertEqual((kzn.stay, kzn.daily), (4500 * 7, 3500 * 7 * 2))

    def test_dialog(self):
        b = self.make(FakePrices([Fare(20000, "2027-06-01", "2027-06-08")]))
        b.on_text(1, B_BUDGET)
        b.on_text(1, "150 000 июнь")
        self.assertIn("Откуда", self.out[-1][1])
        b.on_text(1, "из Якутска 150 000 июнь 7 дней вдвоём")
        self.assertIn("примерная оценка", self.out[-1][1])
        self.assertEqual(len(self.urls()), 4)
        self.assertTrue(all(u.endswith("08062") for u in self.urls()[:3]))  # поиск сразу на двоих


class RadarTest(Base):
    def start(self, text="Якутск Москва март", **kw):
        b = self.make(FakePrices([Fare(10000, "2027-03-05")]), **kw)
        b.on_text(1, B_RADAR)
        b.on_text(1, text)
        self.out.clear()
        return b

    def step(self, b, price):
        self.prices.rows = [Fare(price, "2027-03-05")]
        self.clock.t += 6 * 3600
        n = len(self.out)
        b.check_radars()
        return len(self.out) - n

    def test_drop_and_slow_slide(self):
        b = self.start()
        b.check_radars()
        self.assertEqual(self.out, [])  # рано
        self.assertEqual([self.step(b, p) for p in (9800, 9600, 9500, 9400, 9000)], [0, 0, 1, 0, 1])

    def test_target(self):
        b = self.start("Якутск Москва март до 8 000")
        self.assertEqual([self.step(b, p) for p in (9000, 8000, 7900, 9000, 7900)], [0, 1, 0, 0, 1])

    def test_failed_delivery_is_retried(self):
        b = self.start()
        self.ok = False
        self.assertEqual(self.step(b, 9000), 1)
        self.ok = True
        self.assertEqual(self.step(b, 9000), 1)
        self.assertEqual(self.step(b, 9000), 0)

    def test_source_down_keeps_radar(self):
        b = self.start()
        self.prices.down = True
        self.assertEqual(self.step(b, 1), 0)
        self.prices.down = False
        self.assertEqual(self.step(b, 9000), 1)

    def test_limit_expiry_and_owner_only_off(self):
        b = self.start()
        for m in ("апрель", "май", "июнь", "июль", "август"):
            b.on_text(1, B_RADAR)
            b.on_text(1, "Якутск Москва " + m)
        self.assertIn("Одновременно работает", self.out[-1][1])
        rows = self.store.q("SELECT * FROM radars")
        self.assertEqual(len(rows), MAX_RADARS)
        cb = lambda uid: b.on_update({"callback_query": {"id": "1", "from": {"id": uid}, "data": "radar_off:%d" % rows[0]["id"]}})
        cb(2)
        self.assertEqual(len(self.store.q("SELECT * FROM radars")), MAX_RADARS)
        cb(1)
        self.assertEqual(len(self.store.q("SELECT * FROM radars")), MAX_RADARS - 1)
        self.clock.t += 70 * 86400  # апрель идёт: он остаётся
        self.prices.rows = []
        b.check_radars()
        self.assertEqual(self.store.q("SELECT min(whn) m FROM radars")[0]["m"], "2027-04")


class ChatStationTest(Base):
    def test_start_values(self):
        self.assertEqual((campaign("chatstation"), campaign(CS)), ("chatstation", CS))
        for bad in ("", "cs_short", CS + "\n", CS + "'; DROP", "cs_" + "a" * 33, "ivan@mail.ru", "cs_" + "я" * 20, None):
            self.assertIsNone(campaign(bad))

    def test_open_counted_once_without_personal_data(self):
        b = self.make()
        for _ in range(3):
            b.on_text(777001, "/start " + CS)
        b.on_text(777001, "/start мусор")
        ev = b.attribution.events()
        self.assertEqual([(e["type"], e["campaign"]) for e in ev], [("open", CS)])
        self.assertNotIn("777001", json.dumps({k: v for k, v in ev[0].items() if k != "event_id"}))

    def test_order_once_and_reversal(self):
        a = Attribution(Store(), True)
        self.assertEqual([a.order("tp", "ORDER-9", CS, 5000, s, NOW) for s in
                          ("confirmed", "confirmed", "reversed", "reversed", "confirmed")], [True, False, True, False, False])
        ev = a.events()
        self.assertEqual([e["commission"] for e in ev], [5000, -5000])
        self.assertEqual(ev[0]["order_ref"], ev[1]["order_ref"])
        self.assertNotIn("ORDER-9", json.dumps(ev))
        self.assertEqual(a.events(after=ev[0]["seq"]), ev[1:])

    def test_reversal_first_blocks_late_confirmation(self):
        a = Attribution(Store(), True)
        self.assertFalse(a.order("tp", "1", CS, 5000, "reversed", NOW))
        self.assertFalse(a.order("tp", "1", CS, 5000, "confirmed", NOW))
        self.assertEqual(a.events(), [])

    def test_bad_orders(self):
        a = Attribution(Store(), True)
        for args in ((CS, 1.5, "confirmed"), (CS, -1, "confirmed"), (CS, 1, "paid"), ("x", 1, "confirmed"), (CS, True, "confirmed")):
            with self.assertRaises(ValueError):
                a.order("tp", "1", *args, NOW)

    def test_disabled_module_keeps_bot_working(self):
        b = self.make(cfg=Config())
        b.on_text(1, "/start " + CS)
        self.assertEqual(len(self.out), 2)
        self.assertFalse(b.attribution.order("tp", "1", CS, 1, "confirmed", NOW))
        self.assertEqual(self.store.q("SELECT * FROM events"), [])


class ConfigTest(unittest.TestCase):
    def test_defaults_are_safe_and_secrets_hidden(self):
        c = load({})
        self.assertEqual((c.partner_links, c.chatstation, c.providers), (False, False, ("aviasales",)))
        c = load({"TRAVEL_BOT_TOKEN": "SEC1", "TRAVEL_TP_TOKEN": "SEC2", "TRAVEL_TP_MARKER": "SEC3"})
        self.assertNotIn("SEC", repr(c))


if __name__ == "__main__":
    unittest.main()
