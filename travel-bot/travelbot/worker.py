"""Параллельная обработка: разные люди не ждут друг друга, сообщения одного идут строго по порядку."""
import logging
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("travelbot")


class Dispatcher:
    def __init__(self, handler, workers=8, per_user=5, total=500):
        self.handler, self.per_user, self.total = handler, per_user, total
        self.pool, self.lock, self.queues, self.size = ThreadPoolExecutor(workers), threading.Lock(), {}, 0

    def submit(self, uid, item):
        """False, если очередь человека или общая переполнена: лишнее отбрасывается, бот не захлёбывается."""
        with self.lock:
            q = self.queues.get(uid)
            if self.size >= self.total or (q is not None and len(q) >= self.per_user):
                return False
            self.size += 1
            if q is not None:
                q.append(item)
                return True
            self.queues[uid] = deque([item])
        self.pool.submit(self._drain, uid)
        return True

    def _drain(self, uid):
        """Одно сообщение за раз, потом место уступается другим."""
        with self.lock:
            item = self.queues[uid][0]
        try:
            self.handler(uid, item)
        except Exception as ex:
            log.error("обработка: %s", type(ex).__name__)
        with self.lock:
            q = self.queues[uid]
            q.popleft()
            self.size -= 1
            if not q:
                del self.queues[uid]
                return
        self.pool.submit(self._drain, uid)
