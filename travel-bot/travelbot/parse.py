"""Разбор запросов обычным текстом, без нейросети."""
import calendar
import datetime as dt
import re
from dataclasses import dataclass
from . import geo

MONTHS = ("январ", "феврал", "март", "апрел", "ма(?=[йяе])", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
MONTH_NAMES = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")
_MONTH = r"\b(?:%s)[а-я]{0,3}\b"


@dataclass(frozen=True)
class Trip:
    origin: str
    dest: str
    when: str  # ГГГГ-ММ или ГГГГ-ММ-ДД
    round_trip: bool = False


class Unclear(ValueError):
    """Текст ошибки показывается пользователю."""


class NeedOrigin(Unclear):
    def __init__(self, dest):
        super().__init__("Откуда летим?")
        self.dest = dest


class NeedDate(Unclear):
    def __init__(self, origin, dest, round_trip):
        super().__init__("Когда летим?")
        self.origin, self.dest, self.round_trip = origin, dest, round_trip


class NoCity(Unclear):
    pass


def when(text, today):
    """Месяц или дата. Прошедшие переносятся на следующий год. None, если даты нет."""
    s = geo.normalize(text)
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(20\d\d))?\b(?!\s*(?:млн|тыс|к\b))", s)
    day = month = None
    if m:
        day, month, year = int(m[1]), int(m[2]), m[3]
    else:
        for i, root in enumerate(MONTHS, 1):
            m = re.search(r"(?:\b(\d{1,2})\s+)?" + _MONTH % root, s)
            if m:
                month, day = i, int(m[1]) if m[1] else None
                y = re.search(r"\b(20\d\d)\b", s)
                year = y[1] if y else None
                break
    if month is None:
        return None
    if not 1 <= month <= 12:
        raise Unclear("Дата не распознана. Напишите, например: 15 марта.")
    y = int(year) if year else today.year
    if not year and (month, day or 31) < (today.month, today.day):
        y += 1
    if day is None:
        if (y, month) < (today.year, today.month):
            raise Unclear("Этот месяц уже прошёл. Укажите будущую дату.")
        result, first = "%04d-%02d" % (y, month), dt.date(y, month, 1)
    else:
        if not 1 <= day <= calendar.monthrange(y, month)[1]:
            raise Unclear("Такой даты нет в календаре. Проверьте число.")
        first = dt.date(y, month, day)
        if first < today:
            raise Unclear("Эта дата уже прошла. Укажите будущую дату.")
        result = first.isoformat()
    if (first - today).days > 360:
        raise Unclear("Поиск работает не дальше чем на год вперёд.")
    return result


def trip(text, home, today):
    found = geo.find(text)
    if not found:
        raise NoCity("Город не распознан. Напишите, например: Якутск Москва март.")
    if len(found) > 2:
        raise Unclear("В запросе больше двух городов. Напишите один маршрут.")
    if len(found) == 2:
        (_, a, _), (_, b, b_from) = found
        if b_from:
            a, b = b, a
    else:
        _, code, is_from = found[0]
        if is_from:
            raise Unclear("Куда летим? Напишите оба города.")
        a, b = home, code
        if not a:
            raise NeedOrigin(b)
        if a == b:
            raise Unclear("Город вылета и прилёта совпали. Напишите оба города.")
    date = when(text, today)
    both = bool(re.search(r"\bобратно\b", geo.normalize(text)))
    if not date:
        raise NeedDate(a, b, both)
    return Trip(a, b, date, both)


def money(text):
    """Сумма в рублях: 100000, 100 000, 100к, 100 тыс, 1,5 млн."""
    s = geo.normalize(text)
    m = re.search(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(к|k|тыс[а-я]*|млн)\b", s)
    if m:
        return round(float(m[1].replace(",", ".")) * (1_000_000 if m[2] == "млн" else 1000))
    m = re.search(r"(?<![\d.])(\d{1,3}(?:[ \u00a0]\d{3})+|\d{4,8})(?![\d.])", re.sub(r"\b20\d\d\b(?! \d{3})", "", s))
    return int(re.sub(r"\D", "", m[1])) if m else None


def nights(text, default=7):
    m = re.search(r"\b(\d{1,2})\s*(?:дн|ден|ноч)", geo.normalize(text))
    return min(max(int(m[1]), 1), 30) if m else default


def people(text):
    s = geo.normalize(text)
    m = re.search(r"\b([1-9])\s*(?:чел|взросл)", s)
    if m:
        return int(m[1])
    for n, words in ((2, r"вдвоем|двое|на двоих"), (3, r"втроем|трое|на троих"), (4, r"вчетвером|четверо|на четверых")):
        if re.search(r"\b(?:%s)\b" % words, s):
            return n
    return 1


def human(when_):
    y, m, *d = when_.split("-")
    return ("%s.%s.%s" % (d[0], m, y)) if d else "%s %s" % (MONTH_NAMES[int(m) - 1], y)
