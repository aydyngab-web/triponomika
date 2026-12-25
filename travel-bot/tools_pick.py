#!/usr/bin/env python3
"""Список городов для экрана выбора на сайте: python3 tools_pick.py > pick-cities.json"""
import json
from travelbot import geo

ABROAD = """IST AYT DXB BKK HKT CXR SYX BJS SEL TYO DPS MLE CMB DEL GOI SGN HAN DAD PQC KUL SIN HKG SHA CAN HRB SSH HRG CAI PAR ROM MIL VCE BCN MAD LIS
LON BER MUC FRA VIE PRG BUD BEG TGD TIV ATH HER RHO LCA NYC MIA LAX HAV PUJ CUN AUH DOH TLV BJV DLM IZM ESB UTP USM NHA""".split()
CIS = set("RU BY KZ UZ KG TJ AM GE AZ MD".split())
rows = []
for code, (name, country, forms) in geo.CITIES.items():
    if code == "NHA":  # Нячанг уже есть под кодом CXR
        continue
    rows.append([code, name, country, int(country in CIS or code in ABROAD or code in geo.DEST), geo._ALIASES.get(code, "")])
rows.sort(key=lambda r: r[1].lower().replace("ё", "е"))
print("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n]")
