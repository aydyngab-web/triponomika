#!/usr/bin/env python3
"""Собирает travelbot/cities.json из открытого справочника Travelpayouts (с готовыми падежами).
python3 tools_cities.py cities.json   # https://api.travelpayouts.com/data/ru/cities.json"""
import json
import re
import sys
from pathlib import Path

# при одинаковых названиях выигрывает страна, стоящая раньше
ORDER = "RU BY KZ UZ KG TJ AM GE AZ MD TR AE TH VN CN EG ES IT FR GB DE GR PT CY ME RS HU CZ AT CH NL BE PL FI SE NO JP KR IN ID MY SG LK MV NZ AU CA IL QA CU MX BR US".split()
# слова обычной речи, совпадающие с формами названий городов
STOP = set("""по тур тура туры туре туром туру мама мамой маме мамы маму дали дала пай пая куча кучу кучи рота сага мужи муж ван бор бора бол боле боль
рен сал сала сале ям яма яму ямы ном анн март марта марте май мая мае июнь июня июль июля ноль на в из до от с и или мы я нам нас все всех для
билет билеты билета один два три дня дней ночей неделя неделю отель море моря город города россия россии отпуск семья дети ребенок взрослый взрослых
туда обратно прямой прямые дешево дешевле цена цены рубль рублей тысяч лето летом зима зимой весна весной осень осенью хочу надо нужно можно куда откуда
когда лететь летим полет рейс как где кто что это есть нет да мир мира оба обе доль доля дол мэн палу орта тур лех муш ван ка ик бата мори""".split())
# короткие названия вне СНГ часто совпадают с обычными словами («либо», «идея»), поэтому оставляем только известные
CIS = set("RU BY KZ UZ KG TJ AM GE AZ MD".split())
SHORT = set("""рим рима риме риму баку дели доха дохи доху дохе гоа лион вена вены вене вену бари пиза пизы пизу пизе осло рига риги ригу риге
мале фес сеул киев лима лимы лиму лиме кито линц брно хюэ каир кипр""".split())


def norm(s):
    return " ".join(re.findall(r"[а-яa-z]+", s.lower().replace("ё", "е")))


def main(src):
    rows = [c for c in json.loads(Path(src).read_text()) if c.get("has_flightable_airport") and c.get("name") and re.fullmatch("[A-Z]{3}", c["code"])]
    rank = lambda c: ORDER.index(c["country_code"]) if c["country_code"] in ORDER else len(ORDER)
    out, owner, dropped = {}, {}, set()
    for c in sorted(rows, key=lambda c: (rank(c), c["code"])):
        cases = dict(c.get("cases") or {})
        forms = [c["name"], *cases.values(), re.sub(r"^(?:в|во|на)\s+", "", cases.get("vi") or "")]
        keep = []
        for f in forms:
            f = re.sub(r"^(?:в|во|на) ", "", norm(re.sub(r"\(.*?\)", "", f)))
            if not f or f in keep:
                continue
            if f in STOP or (len(f) < 3 and f != "ош") or (len(f) < 5 and c["country_code"] not in CIS and f not in SHORT):
                dropped.add(f)
            elif owner.setdefault(f, c["code"]) == c["code"]:
                keep.append(f)
        out[c["code"]] = [c["name"].replace("(", "· ").replace(")", "").strip() if "(" in c["name"] else c["name"], c["country_code"], keep]
    path = Path(__file__).parent / "travelbot" / "cities.json"
    path.write_text("{\n" + ",\n".join('%s:%s' % (json.dumps(k), json.dumps(v, ensure_ascii=False, separators=(",", ":"))) for k, v in sorted(out.items())) + "\n}\n")
    print(len(out), "городов;", path.stat().st_size // 1024, "КБ; отброшены формы:", " ".join(sorted(dropped)))


if __name__ == "__main__":
    main(sys.argv[1])
