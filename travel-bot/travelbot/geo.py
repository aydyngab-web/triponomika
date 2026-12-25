"""Города: справочник с падежами (cities.json, собирает tools_cities.py) и ориентиры расходов в рублях.
Ориентиры (номер за ночь, еда и прочее на человека в день) это оценка, а не цены партнёров."""
import difflib
import json
import re
from pathlib import Path

# Направления для подбора по бюджету. Код: (название, за границей, море, номер за ночь, расходы в день на человека)
DEST = {
    "YKS": ("Якутск", 0, 0, 5000, 3500),
    "MOW": ("Москва", 0, 0, 6000, 4400),
    "LED": ("Санкт-Петербург", 0, 0, 5500, 4200),
    "KZN": ("Казань", 0, 0, 4500, 3500),
    "AER": ("Сочи", 0, 1, 6000, 4300),
    "KGD": ("Калининград", 0, 1, 4500, 3400),
    "IKT": ("Иркутск", 0, 0, 4500, 4100),
    "VVO": ("Владивосток", 0, 1, 5000, 3600),
    "KHV": ("Хабаровск", 0, 0, 4500, 3100),
    "OVB": ("Новосибирск", 0, 0, 4000, 2900),
    "MRV": ("Минеральные Воды", 0, 0, 4000, 3200),
    "SVX": ("Екатеринбург", 0, 0, 4500, 3200),
    "MMK": ("Мурманск", 0, 0, 5000, 5800),
    "BJS": ("Пекин", 1, 0, 5500, 4000),
    "SYX": ("Санья", 1, 1, 6000, 3700),
    "BKK": ("Бангкок", 1, 0, 3500, 2900),
    "HKT": ("Пхукет", 1, 1, 4500, 3500),
    "CXR": ("Нячанг", 1, 1, 3500, 2600),
    "DXB": ("Дубай", 1, 1, 7000, 5700),
    "IST": ("Стамбул", 1, 0, 5500, 4500),
    "AYT": ("Анталья", 1, 1, 5000, 3700),
    "TAS": ("Ташкент", 1, 0, 3500, 2600),
    "EVN": ("Ереван", 1, 0, 4000, 2900),
    "SEL": ("Сеул", 1, 0, 6000, 4200),
}

# код: [название, страна, [формы названия]]
CITIES = json.loads(Path(__file__).with_name("cities.json").read_text(encoding="utf-8"))
CITIES.setdefault("CXR", ["Нячанг", "VN", []])
_FORMS = {f: code for code, c in CITIES.items() for f in c[2]}
_ALIASES = {
    "MOW": "мск", "LED": "питер питера питере питеру спб петербург петербурга петербурге", "SVX": "екб", "OVB": "нск новосиб",
    "AER": "адлер адлера адлере", "IKT": "байкал байкале", "UUS": "сахалин сахалина сахалине", "PKC": "камчатка камчатки камчатку камчатке",
    "MRV": "минводы минвод минводах кисловодск пятигорск ессентуки", "SIP": "крым крыма крыму", "ROV": "ростов ростова ростове",
    "AAQ": "анапа анапы анапу анапе", "GOJ": "нижний", "DPS": "бали", "SYX": "хайнань хайнаня хайнане", "SSH": "шарм", "AYT": "анталия анталии анталию",
    "CXR": "нячанг нячанга нячанге камрань", "USM": "самуи", "MLE": "мальдивы мальдив мальдивах", "BKK": "банкок", "IST": "истанбул",
    "SUI": "абхазия абхазии абхазию"}
_FORMS.update({w: code for code, words in _ALIASES.items() if code in CITIES for w in words.split()})
_LONGEST = max(f.count(" ") + 1 for f in _FORMS)


def name(code):
    return CITIES[code][0]


def normalize(text):
    return re.sub(r"(?<=[а-я])-(?=[а-я])", " ", text.lower().replace("ё", "е"))


def _words(text):
    return re.findall(r"[А-Яа-я]+|[A-Za-z]+", text.replace("ё", "е").replace("Ё", "Е"))


def find(text):
    """[(номер слова, код, стоит ли перед городом «из»)] в порядке появления, без повторов."""
    words = _words(text)
    low = [w.lower() for w in words]
    found, i = [], 0
    while i < len(words):
        code = words[i] if re.fullmatch("[A-Z]{3}", words[i]) and words[i] in CITIES else None
        size = 1
        for n in range(min(_LONGEST, len(words) - i), 0, -1):
            hit = _FORMS.get(" ".join(low[i:i + n]))
            if hit:
                code, size = hit, n
                break
        if code and code not in [f[1] for f in found]:
            found.append((i, code, i > 0 and low[i - 1] in ("из", "от", "с", "со")))
        i += size
    return found


def suggest(text):
    """До трёх похожих городов для слова с опечаткой."""
    result = []
    for w in _words(text):
        w = w.lower()
        if len(w) < 5 or w in _FORMS:
            continue
        for f in difflib.get_close_matches(w, _FORMS, n=3, cutoff=0.8):
            if _FORMS[f] not in result:
                result.append(_FORMS[f])
    return result[:3]
