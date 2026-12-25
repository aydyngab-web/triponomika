"""Каталог сервисов. Здесь только открытые адреса, никаких партнёрских номеров.
Сервис виден пользователю, только если владелец перечислил его в TRAVEL_PROVIDERS."""
from dataclasses import dataclass

CATEGORIES = {
    "flights": "✈️ Авиабилеты", "hotels": "🏨 Отели", "trains": "🚆 Поезда", "buses": "🚌 Автобусы",
    "tours": "🏝 Туры", "apartments": "🏠 Апартаменты", "transfers": "🚕 Трансферы",
    "excursions": "🎭 Экскурсии", "insurance": "🛡 Страховки", "esim": "📱 eSIM",
}


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    url: str
    categories: tuple

    @property
    def advertiser(self):
        return "%s (%s)" % (self.name, self.url.split("/")[2].removeprefix("www."))


PROVIDERS = {p.key: p for p in (
    Provider("aviasales", "Авиасейлс", "https://www.aviasales.ru/", ("flights",)),
    Provider("ostrovok", "Островок", "https://ostrovok.ru/", ("hotels", "apartments")),
    Provider("tutu", "Туту.ру", "https://www.tutu.ru/", ("trains", "buses")),
    Provider("leveltravel", "Level.Travel", "https://level.travel/", ("tours",)),
    Provider("kiwitaxi", "Kiwitaxi", "https://kiwitaxi.ru/", ("transfers",)),
    Provider("tripster", "Трипстер", "https://experience.tripster.ru/", ("excursions",)),
    Provider("sputnik8", "Спутник8", "https://www.sputnik8.com/", ("excursions",)),
    Provider("cherehapa", "Черехапа", "https://cherehapa.ru/", ("insurance",)),
    Provider("yesim", "Yesim", "https://yesim.app/", ("esim",)),
)}


class Catalog:
    def __init__(self, enabled):
        unknown = [k for k in enabled if k not in PROVIDERS]
        if unknown:
            raise ValueError("Неизвестные сервисы в TRAVEL_PROVIDERS: " + ", ".join(unknown))
        self.enabled = [PROVIDERS[k] for k in dict.fromkeys(enabled)]

    def providers(self, category):
        return [p for p in self.enabled if category in p.categories]

    def categories(self):
        return [c for c in CATEGORIES if self.providers(c)]
