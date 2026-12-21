"""Servis katmanı: iş kuralları burada, deterministik Python kodu olarak yaşar.

Temel ilke: **LLM iş kurallarının sahibi değildir.** İade süresi, hijyen kuralı,
yetki kontrolü gibi kararlar modelin yorumuna bırakılmaz; agent yalnızca bu
fonksiyonları çağırır ve sonucu kullanıcıya anlatır.

Tüm fonksiyonlar yapılandırılmış sonuç döndürür:
    {"ok": True,  "data": {...}}
    {"ok": False, "error": "HATA_KODU", "message": "Türkçe açıklama"}
"""

from __future__ import annotations

import time
import uuid
from datetime import date
from typing import Any, Callable

from .db import Database

RETURN_WINDOW_DAYS = 14

STATUS_TR = {
    "PREPARING": "Hazırlanıyor",
    "SHIPPED": "Kargoda",
    "DELIVERED": "Teslim edildi",
    "CANCELLED": "İptal edildi",
}

_TR_MAP = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def normalize(text: str) -> str:
    """Türkçe karakterlere duyarsız, küçük harfli karşılaştırma metni."""
    text = text.replace("İ", "i").replace("I", "ı").lower()
    return " ".join(text.translate(_TR_MAP).split())


def ok(data: Any) -> dict:
    return {"ok": True, "data": data}


def fail(error: str, message: str) -> dict:
    return {"ok": False, "error": error, "message": message}


class CarrierUnavailable(Exception):
    """Kargo firması servisine ulaşılamadığında fırlatılır."""


def simulated_carrier_api(carrier: str, tracking_no: str) -> dict:
    """Kargo firması API'sinin simülasyonu.

    'Hızlı Kargo' (HZ ile başlayan takip no) servisi bilerek hep zaman aşımına
    düşer; böylece araç hatası ve retry senaryosu gösterilebilir.
    """
    if tracking_no.startswith("HZ"):
        raise CarrierUnavailable(f"{carrier} servisi zaman aşımına uğradı")
    last_digit = int(tracking_no[-1]) if tracking_no[-1].isdigit() else 0
    hubs = ["İstanbul Aktarma Merkezi", "Ankara Transfer Merkezi", "İzmir Dağıtım Şubesi"]
    return {
        "last_location": hubs[last_digit % len(hubs)],
        "estimated_delivery": "1-2 iş günü içinde",
    }


def with_retry(fn: Callable[[], dict], retries: int = 3, base_delay: float = 0.2) -> dict:
    """Geçici hatalarda üstel bekleme (exponential backoff) ile tekrar dener."""
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            return fn()
        except (CarrierUnavailable, TimeoutError, ConnectionError) as error:
            last_error = error
            if attempt < retries - 1:
                time.sleep(base_delay * (2 ** attempt))
    raise CarrierUnavailable(str(last_error))


class StoreService:
    def __init__(
        self,
        db: Database,
        today: Callable[[], date] = date.today,
        carrier_api: Callable[[str, str], dict] = simulated_carrier_api,
        retry_delay: float = 0.2,
    ):
        self.db = db
        self.today = today
        self.carrier_api = carrier_api
        self.retry_delay = retry_delay

    # ------------------------------------------------------------------ yardımcılar
    def _owned_order(self, customer_id: str, order_id: str) -> dict | None:
        """Siparişi yalnızca oturumdaki müşteriye aitse döndürür.

        Başka müşterinin siparişi için de 'bulunamadı' denir; siparişin var
        olduğu bilgisi bile sızdırılmaz.
        """
        return self.db.query_one(
            """SELECT o.*, p.name AS product_name, p.category, p.price, p.returnable
               FROM orders o JOIN products p ON p.sku = o.sku
               WHERE o.order_id = ? AND o.customer_id = ?""",
            (order_id.strip().upper(), customer_id),
        )

    def _days_since(self, iso_date: str | None) -> int | None:
        if not iso_date:
            return None
        return (self.today() - date.fromisoformat(iso_date)).days

    def _alternatives(self, sku: str, category: str) -> list[dict]:
        """İade edilemeyen ürüne stokta bulunan alternatifler.

        Önce aynı ürün türü (ör. adında "mouse" geçen ürünler), yoksa aynı kategori.
        """
        current = self.db.query_one("SELECT name FROM products WHERE sku = ?", (sku,))
        rows = self.db.query(
            "SELECT sku, name, price, stock FROM products WHERE category = ? AND stock > 0 AND sku != ?",
            (category, sku),
        )
        kind = {w for w in normalize(current["name"]).split() if w.isalpha() and len(w) > 2} if current else set()
        same_kind = [r for r in rows if kind & set(normalize(r["name"]).split())]
        return [
            {"sku": r["sku"], "name": r["name"], "price_tl": r["price"], "stock": r["stock"]}
            for r in (same_kind or rows)
        ]

    @staticmethod
    def _not_found(order_id: str) -> dict:
        return fail("ORDER_NOT_FOUND", f"{order_id} numaralı sipariş bu hesapta bulunamadı.")

    # ------------------------------------------------------------------ müşteri
    def get_customer(self, customer_id: str) -> dict | None:
        return self.db.query_one("SELECT * FROM customers WHERE customer_id = ?", (customer_id,))

    def list_customers(self) -> list[dict]:
        return self.db.query("SELECT * FROM customers ORDER BY customer_id")

    # ------------------------------------------------------------------ siparişler
    def list_orders(self, customer_id: str) -> dict:
        rows = self.db.query(
            """SELECT o.order_id, p.name AS product_name, o.quantity, o.status, o.ordered_at
               FROM orders o JOIN products p ON p.sku = o.sku
               WHERE o.customer_id = ? ORDER BY o.ordered_at DESC""",
            (customer_id,),
        )
        for row in rows:
            row["status"] = STATUS_TR.get(row["status"], row["status"])
        return ok({"orders": rows, "count": len(rows)})

    def get_order(self, customer_id: str, order_id: str) -> dict:
        order = self._owned_order(customer_id, order_id)
        if order is None:
            return self._not_found(order_id)
        return ok({
            "order_id": order["order_id"],
            "product_name": order["product_name"],
            "quantity": order["quantity"],
            "total_price_tl": round(order["price"] * order["quantity"], 2),
            "status": STATUS_TR.get(order["status"], order["status"]),
            "ordered_at": order["ordered_at"],
            "delivered_at": order["delivered_at"],
            "carrier": order["carrier"],
        })

    def track_shipment(self, customer_id: str, order_id: str) -> dict:
        order = self._owned_order(customer_id, order_id)
        if order is None:
            return self._not_found(order_id)
        status = order["status"]
        if status == "PREPARING":
            return ok({"order_id": order["order_id"], "status": "Hazırlanıyor",
                       "note": "Sipariş henüz kargoya verilmedi."})
        if status == "CANCELLED":
            return ok({"order_id": order["order_id"], "status": "İptal edildi"})
        if status == "DELIVERED":
            return ok({"order_id": order["order_id"], "status": "Teslim edildi",
                       "delivered_at": order["delivered_at"]})
        try:
            info = with_retry(
                lambda: self.carrier_api(order["carrier"], order["tracking_no"]),
                base_delay=self.retry_delay,
            )
        except CarrierUnavailable:
            return fail(
                "CARRIER_UNAVAILABLE",
                f"{order['carrier']} takip servisine 3 denemede ulaşılamadı. "
                "Kullanıcıya daha sonra tekrar denemesini veya destek talebi açılmasını öner.",
            )
        return ok({
            "order_id": order["order_id"],
            "status": "Kargoda",
            "carrier": order["carrier"],
            "tracking_no": order["tracking_no"],
            **info,
        })

    # ------------------------------------------------------------------ iade
    def evaluate_return(self, customer_id: str, order_id: str) -> dict:
        """İade uygunluğunu iş kurallarına göre belirler (karar burada verilir)."""
        order = self._owned_order(customer_id, order_id)
        if order is None:
            return self._not_found(order_id)

        base = {"order_id": order["order_id"], "product_name": order["product_name"],
                "category": order["category"]}

        existing = self.db.query_one(
            "SELECT request_id, status FROM return_requests WHERE order_id = ?",
            (order["order_id"],),
        )
        if existing:
            return ok({**base, "eligible": False, "reason": "ALREADY_REQUESTED",
                       "explanation": f"Bu sipariş için zaten {existing['request_id']} numaralı iade talebi var."})

        if order["status"] != "DELIVERED":
            explanation = {
                "PREPARING": "Sipariş henüz kargoya verilmedi; iade yerine iptal talebi oluşturulabilir.",
                "SHIPPED": "Sipariş henüz teslim edilmedi; iade, teslimattan sonra başlatılabilir.",
                "CANCELLED": "Sipariş iptal edilmiş; iade edilecek ürün yok.",
            }.get(order["status"], "Sipariş iade için uygun durumda değil.")
            return ok({**base, "eligible": False, "reason": "NOT_DELIVERED", "explanation": explanation})

        if not order["returnable"] and order["opened"]:
            return ok({**base, "eligible": False, "reason": "HYGIENE_PRODUCT",
                       "explanation": "Kulak içi kulaklık gibi hijyen ürünleri ambalajı açıldıysa iade edilemez.",
                       "alternatives_in_stock": self._alternatives(order["sku"], order["category"])})

        days = self._days_since(order["delivered_at"])
        if days is not None and days > RETURN_WINDOW_DAYS:
            return ok({**base, "eligible": False, "reason": "WINDOW_EXPIRED", "days_since_delivery": days,
                       "explanation": f"Teslimattan bu yana {days} gün geçti; iade süresi {RETURN_WINDOW_DAYS} gündür.",
                       "alternatives_in_stock": self._alternatives(order["sku"], order["category"])})

        return ok({**base, "eligible": True, "reason": "WITHIN_WINDOW", "days_since_delivery": days,
                   "days_left": RETURN_WINDOW_DAYS - (days or 0),
                   "explanation": f"Teslimattan bu yana {days} gün geçti; iade süresi içinde."})

    def create_return_request(self, customer_id: str, order_id: str, reason: str) -> dict:
        """İade talebi oluşturur. Uygunluk burada **yeniden** kontrol edilir.

        Agent daha önce uygunluk sorgulamış olsa bile, kayıt anında kural tekrar
        uygulanır; model hatalı bir çağrı üretse de uygunsuz iade oluşamaz.
        """
        reason = (reason or "").strip()
        if len(reason) < 3:
            return fail("INVALID_ARGUMENTS", "İade nedeni boş olamaz; kullanıcıdan iade nedenini öğren.")
        check = self.evaluate_return(customer_id, order_id)
        if not check["ok"]:
            return check
        if not check["data"]["eligible"]:
            return fail("NOT_ELIGIBLE", check["data"]["explanation"])

        request_id = f"RET-{uuid.uuid4().hex[:6].upper()}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO return_requests VALUES (?, ?, ?, ?, ?, ?)",
                (request_id, check["data"]["order_id"], customer_id, reason[:300],
                 self.today().isoformat(), "CREATED"),
            )
        return ok({
            "request_id": request_id,
            "order_id": check["data"]["order_id"],
            "status": "Oluşturuldu",
            "next_steps": "Ücretsiz iade kargo kodu SMS ile gönderilecek; ürün 7 gün içinde kargoya verilmeli.",
        })

    # ------------------------------------------------------------------ stok
    def check_stock(self, product_query: str) -> dict:
        query = normalize(product_query or "")
        if len(query) < 2:
            return fail("INVALID_ARGUMENTS", "Ürün adı en az 2 karakter olmalı.")
        tokens = [t for t in query.split() if len(t) > 1]
        products = self.db.query("SELECT sku, name, category, price, stock FROM products")

        def score(p: dict) -> int:
            haystack = normalize(f"{p['name']} {p['category']} {p['sku']}")
            return sum(1 for t in tokens if t in haystack)

        scored = sorted(((score(p), p) for p in products), key=lambda x: -x[0])
        best = scored[0][0] if scored else 0
        if best == 0:
            return fail("PRODUCT_NOT_FOUND", f"'{product_query}' ile eşleşen ürün bulunamadı.")
        matches = [p for s, p in scored if s == best]

        result = []
        for p in matches:
            item = {"sku": p["sku"], "name": p["name"], "price_tl": p["price"],
                    "in_stock": p["stock"] > 0, "stock": p["stock"]}
            if p["stock"] == 0:
                item["alternatives_in_stock"] = [
                    {"sku": a["sku"], "name": a["name"], "price_tl": a["price"], "stock": a["stock"]}
                    for a in products
                    if a["category"] == p["category"] and a["stock"] > 0 and a["sku"] != p["sku"]
                ]
            result.append(item)
        return ok({"matches": result})

    # ------------------------------------------------------------------ destek
    def create_support_ticket(self, customer_id: str, summary: str, order_id: str | None = None) -> dict:
        summary = (summary or "").strip()
        if len(summary) < 5:
            return fail("INVALID_ARGUMENTS", "Destek talebi için kısa bir özet gerekli.")
        if order_id:
            if self._owned_order(customer_id, order_id) is None:
                return self._not_found(order_id)
            order_id = order_id.strip().upper()
        ticket_id = f"TCK-{uuid.uuid4().hex[:6].upper()}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?)",
                (ticket_id, customer_id, order_id, summary[:500], self.today().isoformat()),
            )
        return ok({"ticket_id": ticket_id, "sla": "Müşteri temsilcisi 24 saat içinde dönüş yapacak."})
