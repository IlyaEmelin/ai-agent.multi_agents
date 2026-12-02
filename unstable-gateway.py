import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# Доля сбоев и фиксированный seed: у всех одинаковая «нестабильность»
FAIL_RATE = 0.3
random.seed(42)

REFUNDS = {}         # order_id -> сколько возвратов реально создано
SEEN_REQUESTS = set()  # Ключи идемпотентности обработанных записей

def roll_failure() -> str:
    """Разыгрывает исход запроса: ok или один из видов сбоя."""
    roll = random.random()
    if roll >= FAIL_RATE:
        return "ok"
    if roll < 0.04:
        return "limit"      # 429: упёрлись в лимит
    if roll < 0.12:
        return "rejected"   # 503: отказ до обработки
    if roll < 0.24:
        return "crashed"    # 500: сбой после обработки
    return "hang"           # Зависание дольше таймаута клиента

class PartnerGateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Глушим встроенный лог сервера, чтобы не шумел

    def _reply(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass  # Клиент ушёл по таймауту и ответа уже не ждёт

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        order_id = query.get("order_id", ["?"])[0]
        # служебная ручка для проверок: в бою её не будет
        if url.path == "/refund_count":
            self._reply(200, {"order_id": order_id,
                              "count": REFUNDS.get(order_id, 0)})
            return
        if url.path != "/payment_status":
            self._reply(404, {"error": "unknown path"})
            return
        outcome = roll_failure()
        if outcome == "limit":
            self._reply(429, {"error": "too many requests"})
        elif outcome == "rejected":
            self._reply(503, {"error": "temporarily unavailable"})
        elif outcome == "crashed":
            self._reply(500, {"error": "internal error"})
        elif outcome == "hang":
            time.sleep(7)
            self._reply(200, {"order_id": order_id, "late": True})
        else:
            self._reply(200, {"order_id": order_id, "status": "paid"})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/refund":
            self._reply(404, {"error": "unknown path"})
            return
        size = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(size) or b"{}")
        order_id = str(payload.get("order_id", "?"))
        request_id = payload.get("request_id")
        # Знакомый ключ идемпотентности: не создаём дубль
        if request_id and request_id in SEEN_REQUESTS:
            self._reply(200, {"order_id": order_id,
                              "duplicate": True})
            return
        outcome = roll_failure()
        # 429 и 503 — отказ ДО обработки: возврат не создан
        if outcome == "limit":
            self._reply(429, {"error": "too many requests"})
            return
        if outcome == "rejected":
            self._reply(503, {"error": "temporarily unavailable"})
            return
        # Дальше возврат СОЗДАЁТСЯ — даже если ответ не доедет
        REFUNDS[order_id] = REFUNDS.get(order_id, 0) + 1
        if request_id:
            SEEN_REQUESTS.add(request_id)
        if outcome == "crashed":
            self._reply(500, {"error": "internal error"})
        elif outcome == "hang":
            time.sleep(7)
            self._reply(200, {"order_id": order_id, "late": True})
        else:
            self._reply(200, {"order_id": order_id,
                              "refund": "created"})

try:
    server = ThreadingHTTPServer(("127.0.0.1", 8010),
                                 PartnerGateway)
except OSError:
    raise SystemExit(
        "Порт 8010 занят: шлюз уже поднят — например, в этом "
        "же ноутбуке. Перезапустите ядро или закройте старый "
        "запуск и прогоните файл с нуля."
    )
if __name__ == "__main__":
    print("Шлюз партнёра поднят: http://127.0.0.1:8010")
    print("Нажмите Ctrl+C, чтобы остановить шлюз.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nШлюз партнёра остановлен")
    finally:
        server.server_close()
else:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("Шлюз партнёра поднят: http://127.0.0.1:8010")