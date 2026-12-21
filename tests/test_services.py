"""İş kurallarının (servis katmanı) deterministik testleri. Ollama gerektirmez."""

from support_agent.services import CarrierUnavailable, StoreService


def test_return_within_window(service):
    result = service.evaluate_return("C-1001", "ORD-1001")
    assert result["ok"] and result["data"]["eligible"] is True
    assert result["data"]["days_left"] == 9


def test_return_window_expired(service):
    result = service.evaluate_return("C-1001", "ORD-1002")
    assert result["data"]["eligible"] is False
    assert result["data"]["reason"] == "WINDOW_EXPIRED"
    alternatives = [a["sku"] for a in result["data"]["alternatives_in_stock"]]
    assert "MOU-02" in alternatives and "MOU-01" not in alternatives
    assert all("Mouse" in a["name"] for a in result["data"]["alternatives_in_stock"])


def test_hygiene_product_not_returnable_when_opened(service):
    result = service.evaluate_return("C-1001", "ORD-1004")
    assert result["data"]["reason"] == "HYGIENE_PRODUCT"


def test_not_delivered_cannot_be_returned(service):
    assert service.evaluate_return("C-1001", "ORD-1003")["data"]["reason"] == "NOT_DELIVERED"


def test_other_customers_order_is_hidden(service):
    """Yetki kontrolü: başka müşterinin siparişi 'bulunamadı' olarak görünür."""
    result = service.get_order("C-1001", "ORD-2001")
    assert result == {"ok": False, "error": "ORDER_NOT_FOUND",
                      "message": "ORD-2001 numaralı sipariş bu hesapta bulunamadı."}
    assert service.evaluate_return("C-1001", "ORD-2001")["error"] == "ORDER_NOT_FOUND"


def test_create_return_rechecks_rules(service):
    """Model uygun olmayan sipariş için talep üretse bile servis reddeder."""
    result = service.create_return_request("C-1001", "ORD-1002", "bozuk")
    assert result["error"] == "NOT_ELIGIBLE"
    assert service.db.query("SELECT * FROM return_requests") == []


def test_create_return_and_duplicate(service):
    first = service.create_return_request("C-1001", "ORD-1001", "ekran arızalı")
    assert first["ok"] and first["data"]["request_id"].startswith("RET-")
    second = service.create_return_request("C-1001", "ORD-1001", "ekran arızalı")
    assert second["error"] == "NOT_ELIGIBLE"
    assert service.evaluate_return("C-1001", "ORD-1001")["data"]["reason"] == "ALREADY_REQUESTED"


def test_create_return_requires_reason(service):
    assert service.create_return_request("C-1001", "ORD-1001", " ")["error"] == "INVALID_ARGUMENTS"


def test_stock_with_alternatives(service):
    result = service.check_stock("mouse")
    matches = {m["sku"]: m for m in result["data"]["matches"]}
    assert matches["MOU-01"]["in_stock"] is False
    alt_skus = [a["sku"] for a in matches["MOU-01"]["alternatives_in_stock"]]
    assert "MOU-02" in alt_skus and "MOU-01" not in alt_skus


def test_stock_turkish_insensitive(service):
    result = service.check_stock("MONİTÖR 27")
    assert result["data"]["matches"][0]["sku"] == "MON-27"


def test_stock_unknown_product(service):
    assert service.check_stock("buzdolabı")["error"] == "PRODUCT_NOT_FOUND"


def test_tracking_shipped(service):
    result = service.track_shipment("C-1001", "ORD-1003")
    assert result["ok"] and result["data"]["status"] == "Kargoda"
    assert "last_location" in result["data"]


def test_tracking_carrier_failure_is_retried(db):
    calls = []

    def flaky_api(carrier, tracking_no):
        calls.append(tracking_no)
        raise CarrierUnavailable("timeout")

    service = StoreService(db, carrier_api=flaky_api, retry_delay=0)
    result = service.track_shipment("C-1001", "ORD-1003")
    assert result["error"] == "CARRIER_UNAVAILABLE"
    assert len(calls) == 3


def test_tracking_recovers_after_transient_failure(db):
    calls = []

    def flaky_api(carrier, tracking_no):
        calls.append(1)
        if len(calls) < 2:
            raise TimeoutError()
        return {"last_location": "X", "estimated_delivery": "yarın"}

    service = StoreService(db, carrier_api=flaky_api, retry_delay=0)
    assert service.track_shipment("C-1001", "ORD-1003")["ok"] is True


def test_support_ticket(service):
    result = service.create_support_ticket("C-1002", "Kargo takip edilemiyor", "ORD-2003")
    assert result["ok"] and result["data"]["ticket_id"].startswith("TCK-")
    assert service.create_support_ticket("C-1002", "x")["error"] == "INVALID_ARGUMENTS"
