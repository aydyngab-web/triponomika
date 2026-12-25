"""Запуск: python3 -m travelbot. Опрос Telegram, без входящих портов."""
import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from .bot import Bot
from .catalog import Catalog
from .chatstation import Attribution
from .config import load
from .links import Links
from .prices import Prices
from .store import Store

log = logging.getLogger("travelbot")


class Telegram:
    def __init__(self, token):
        self.base = "https://api.telegram.org/bot%s/" % token

    def call(self, method, http_timeout=30, **params):
        req = urllib.request.Request(self.base + method, json.dumps(params).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=http_timeout) as r:
            return json.load(r)["result"]

    def send(self, uid, text, markup):
        for attempt in range(2):
            try:
                self.call("sendMessage", chat_id=uid, text=text, parse_mode="HTML", reply_markup=markup,
                          link_preview_options={"is_disabled": True})
                return True
            except urllib.error.HTTPError as ex:
                log.warning("sendMessage: HTTP %s", ex.code)  # адрес содержит токен, его не пишем
                if ex.code != 429 or attempt:
                    return False
                time.sleep(3)
            except Exception as ex:
                log.warning("sendMessage: %s", type(ex).__name__)
                return False
        return False


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load()
    if not cfg.token:
        raise SystemExit("Не задан TRAVEL_BOT_TOKEN")
    tg, store = Telegram(cfg.token), Store(cfg.db)
    bot = Bot(cfg, store, Prices(cfg.tp_token), Links(cfg), Catalog(cfg.providers), Attribution(store, cfg.chatstation), tg.send)
    offset, next_radar = int(store.meta("offset") or 0), 0
    log.info("Бот запущен")
    while True:
        try:
            updates = tg.call("getUpdates", http_timeout=40, timeout=25, offset=offset,
                              allowed_updates=["message", "callback_query"])
        except Exception as ex:
            log.warning("getUpdates: %s", type(ex).__name__)
            time.sleep(5)
            continue
        if cfg.heartbeat:
            Path(cfg.heartbeat).touch()  # Telegram отвечает: по времени файла следит мониторинг
        for u in updates:
            offset = u["update_id"] + 1
            store.meta("offset", offset)
            try:
                if "callback_query" in u:
                    tg.call("answerCallbackQuery", callback_query_id=u["callback_query"]["id"])
            except Exception:
                pass
            try:
                bot.on_update(u)
            except Exception as ex:
                log.error("обработка: %s", type(ex).__name__)
        if time.time() >= next_radar:
            next_radar = time.time() + 300
            try:
                bot.check_radars()
            except Exception as ex:
                log.error("радар: %s", type(ex).__name__)


if __name__ == "__main__":
    main()
