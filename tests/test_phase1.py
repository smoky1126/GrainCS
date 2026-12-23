"""Comprehensive Phase 1 test suite — Zapiet parser, AppSheet parity, HMAC webhooks, RBAC, FTS5 & PDF."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import clear_settings_cache, get_settings
from backend.db import get_conn, init_db, upsert_sku
from backend.services.google_sync import build_gcal_event_payload, build_zapiet_sync_row
from backend.services.zapiet_parser import (
    compute_order_group,
    normalize_hk_phone,
    parse_shopify_webhook_order,
    parse_zapiet_tag,
    verify_shopify_hmac,
)


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_graincs.db"
    monkeypatch.setenv("GRAINCS_DB", str(db_file))
    monkeypatch.setenv("GRAINCS_CONFIG", "company.example.toml")
    monkeypatch.setenv("GRAINCS_SERVER", "0")
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "test-secret-key-123")
    clear_settings_cache()
    init_db(db_file)
    yield db_file
    clear_settings_cache()


def test_parse_zapiet_tag_and_online_birthday_plate():
    tag = "Happy Birthday Alex,M=D&L=231647&D=2026-12-12T13:30:00Z&E=14:30,Happy Birthday Alex"
    res = parse_zapiet_tag(tag)
    assert res["method"] == "delivery"
    assert res["location_id"] == "231647"
    assert res["date"] == "2026-12-12"
    assert res["time_slot"] == "13:30-14:30"
    assert res["birthday_plate"] == "Happy Birthday Alex"
    assert res["raw_tag"].startswith("M=D&L=231647")


def test_normalize_hk_phone():
    assert normalize_hk_phone("91234567") == "+852 9123 4567"
    assert normalize_hk_phone("852 9123-4567") == "+852 9123 4567"
    assert normalize_hk_phone("+852 9123 4567") == "+852 9123 4567"


def test_appsheet_order_group_parity():
    today = date(2026, 12, 11)
    assert compute_order_group("2026-12-11", 2, today) == "TODAY"
    assert compute_order_group("2026-12-12", 2, today) == "TOMORROW"
    assert compute_order_group("2026-12-15", 2, today) == "PENDING"
    assert compute_order_group("2026-12-09", 2, today) == "FINISHED"
    assert compute_order_group("2026-12-09", 0, today) == "PENDING"


def test_shopify_parser_flags_and_staff_note_plate(isolated_env):
    settings = get_settings()
    sku_map = {
        "G004": {"sku": "G004", "name_en": "Earl Grey 1lb", "name_zh": "伯爵紅茶 (1磅)", "category": ""},
        "P013": {"sku": "P013", "name_en": "Chocolate Greeting Plate", "name_zh": "生日牌", "category": ""},
        "M001": {"sku": "M001", "name_en": "Custard Mooncake Box", "name_zh": "流心月餅", "category": ""},
    }
    payload = {
        "id": 900012345,
        "name": "#15001",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "Happy Birthday Mom",
        "tags": "",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "pickup"},
            {"name": "Pickup-Location-Company", "value": "Wan Chai"},
            {"name": "Pickup-Date", "value": "2026-12-12"},
            {"name": "Pickup-Time", "value": "15:00-16:00"},
        ],
        "line_items": [
            {"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1},
            {"sku": "M001", "title": "Custard Mooncake Box", "quantity": 16},
            {"sku": "P013", "title": "Chocolate Greeting Plate", "quantity": 1},
        ],
        "customer": {"first_name": "Mei", "last_name": "Chan", "phone": "61234567", "email": "mei@example.com"},
    }
    order, items = parse_shopify_webhook_order(payload, settings, sku_map)
    assert order["order_name"] == "#15001"
    assert order["shop_code"] == "WC"
    assert order["shop_label"] == "3.WC自取"
    assert order["pickup_date"] == "2026-12-12"
    assert order["time_slot"] == "15:00-16:00"
    assert order["birthday_plate"] == "Happy Birthday Mom"
    assert order["is_large_order"] is True  # single SKU 16 >= 15
    assert order["has_mooncake"] is True
    assert order["has_mooncake_and_cake"] is True  # Mooncake + 1lb cake
    assert order["customer_phone"] == "+852 6123 4567"
    assert "伯爵紅茶 (1磅) 1" in order["display_items"]
    assert len(items) == 3

    # Verify AppSheet Zapiet Sync mirror row has exact 11 columns
    mirror_row = build_zapiet_sync_row(order)
    assert len(mirror_row) == 11
    assert mirror_row[1] == "#15001"

    # Verify CS BG Google Calendar payload
    gcal = build_gcal_event_payload(order, settings)
    assert "【大單】" in gcal["summary"]
    assert "#15001" in gcal["summary"]
    assert gcal["colorId"] == "5"


def test_webhook_hmac_and_end_to_end_api(isolated_env):
    from backend.main import app

    client = TestClient(app)
    today_s = date.today().isoformat()
    tomorrow_s = (date.today() + timedelta(days=1)).isoformat()

    with get_conn() as conn:
        upsert_sku(conn, "H002", "Caramel Chocolate Tartlet", "焦糖朱古力撻")

    payload = {
        "id": 777001,
        "name": "#20001",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "No nuts please",
        "tags": f"Happy Birthday Sam,M=P&L=101&D={today_s}T11:00:00Z&E=12:00",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "pickup"},
            {"name": "Pickup-Location-Company", "value": "Jordan"},
            {"name": "Pickup-Date", "value": today_s},
            {"name": "Pickup-Time", "value": "11:00-12:00"},
        ],
        "line_items": [{"sku": "H002", "title": "Caramel Chocolate Tartlet", "quantity": 4}],
    }
    raw = json.dumps(payload).encode("utf-8")

    # 1. Invalid HMAC must be rejected with 401
    bad_resp = client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": "invalid-sig", "Content-Type": "application/json"},
    )
    assert bad_resp.status_code == 401

    # 2. Valid HMAC succeeds and writes to SQLite + FTS5
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    assert verify_shopify_hmac(raw, sig, "test-secret-key-123")
    ok_resp = client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["order_name"] == "#20001"

    # 3. Query Today slice + FTS5 instant search
    res = client.get(f"/api/orders?slice=today&ref_date={today_s}")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["orders"][0]["birthday_plate"] == "Happy Birthday Sam"
    assert data["sku_totals"][0]["total_qty"] == 4

    search_res = client.get("/api/orders?slice=all&q=Sam")
    assert search_res.status_code == 200
    assert search_res.json()["total"] == 1

    # 4. RBAC check: production role can toggle kitchen_checked, cannot edit internal_note
    prod_ok = client.patch(
        "/api/orders/777001",
        json={"kitchen_checked": True},
        headers={"X-Dev-Role": "production"},
    )
    assert prod_ok.status_code == 200
    assert prod_ok.json()["order"]["kitchen_checked"] is True

    prod_denied = client.patch(
        "/api/orders/777001",
        json={"internal_note": "Trying to edit"},
        headers={"X-Dev-Role": "production"},
    )
    assert prod_denied.status_code == 403

    # 5. Printable Kitchen PDF endpoint works cleanly
    pdf_resp = client.get(f"/api/orders/export/kitchen-pdf?target_date={today_s}")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF")

    # 6. Dashboard summary returns expected counts
    dash = client.get(f"/api/dashboard/summary?ref_date={today_s}")
    assert dash.status_code == 200
    assert dash.json()["counts"]["today"] == 1
    assert dash.json()["counts"]["today_checked"] == 1
    assert dash.json()["tomorrow_date"] == tomorrow_s


def test_cs_correction_override_lock_and_needs_check(isolated_env):
    from backend.main import app

    client = TestClient(app)
    today_s = date.today().isoformat()

    # Order with P013 (birthday plate SKU) but missing plate text & missing pickup date
    bad_order = {
        "id": 888001,
        "name": "#20002",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "",
        "tags": "",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "delivery"},
        ],
        "line_items": [
            {"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1},
            {"sku": "P013", "title": "Chocolate Greeting Plate", "quantity": 1},
        ],
    }
    raw = json.dumps(bad_order).encode("utf-8")
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    resp = client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200

    # Should automatically appear in needs_check filter!
    flagged = client.get("/api/orders?slice=all&needs_check_only=true").json()
    assert flagged["total"] == 1
    assert "缺少取貨日期" in flagged["orders"][0]["needs_check_reasons"]
    assert "已訂生日牌但漏填字句" in flagged["orders"][0]["needs_check_reasons"]

    # CS corrects pickup_date, shop_label -> 3.WC送貨, and fills birthday_plate
    fix = client.patch(
        "/api/orders/888001",
        json={
            "pickup_date": today_s,
            "shop_label": "3.WC送貨",
            "birthday_plate": "Happy Birthday Amy",
            "sync_to_sheet": True,
        },
    )
    assert fix.status_code == 200
    fixed = fix.json()["order"]
    assert fixed["pickup_date"] == today_s
    assert fixed["shop_label"] == "3.WC送貨"
    assert fixed["birthday_plate"] == "Happy Birthday Amy"
    assert fixed["has_manual_override"] is True
    assert fixed["needs_check_reasons"] == ""
    assert fix.json()["sheet_sync"]["status"] == "pending_google_config"

    # Subsequent Shopify webhook with old wrong data MUST NOT clobber CS's locked fix!
    replay = client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    )
    assert replay.status_code == 200
    after_replay = client.get("/api/orders/888001").json()["order"]
    assert after_replay["pickup_date"] == today_s
    assert after_replay["shop_label"] == "3.WC送貨"
    assert after_replay["birthday_plate"] == "Happy Birthday Amy"

    # Unlocking overrides allows Shopify webhook to update again
    client.patch("/api/orders/888001", json={"clear_overrides": True})
    client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    )
    after_unlock = client.get("/api/orders/888001").json()["order"]
    assert after_unlock["has_manual_override"] is False
    assert after_unlock["birthday_plate"] == ""


def test_triggers_4_5_6_conflicts_post_prep_and_delivery(isolated_env):
    from backend.main import app

    client = TestClient(app)
    today_s = date.today().isoformat()
    next_s = (date.today() + timedelta(days=2)).isoformat()

    def _post_wh(payload_dict):
        raw = json.dumps(payload_dict).encode("utf-8")
        sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
        return client.post(
            "/webhooks/shopify",
            content=raw,
            headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
        )

    # Trigger #6: Unassigned active delivery order gets flagged
    order_payload = {
        "id": 999001,
        "name": "#20009",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "",
        "tags": f"M=D&L=231647&D={today_s}T14:00:00Z&E=15:00",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "delivery"},
            {"name": "Delivery-Date", "value": today_s},
        ],
        "line_items": [{"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1}],
    }
    assert _post_wh(order_payload).status_code == 200
    o1 = client.get("/api/orders/999001").json()["order"]
    assert "送貨單未分配出車分店" in o1["needs_check_reasons"]

    # CS assigns 3.WC送貨, shifts pickup_date to tomorrow, + marks kitchen_checked -> clears Trigger #6
    tomorrow_s = (date.today() + timedelta(days=1)).isoformat()
    client.patch("/api/orders/999001", json={"shop_label": "3.WC送貨", "pickup_date": tomorrow_s, "kitchen_checked": True})
    o2 = client.get("/api/orders/999001").json()["order"]
    assert o2["needs_check_reasons"] == ""
    assert o2["kitchen_checked"] is True

    # Trigger #4 & #5: Retail staff later edits Shopify pickup date to next_s (conflict!) AND quantity 1 -> 3 (post-prep change!)
    retail_edit = dict(order_payload)
    retail_edit["tags"] = f"M=D&L=231647&D={next_s}T14:00:00Z&E=15:00"
    retail_edit["note_attributes"] = [
        {"name": "Checkout-Method", "value": "delivery"},
        {"name": "Delivery-Date", "value": next_s},
    ]
    retail_edit["line_items"] = [{"sku": "G004", "title": "Earl Grey 1lb", "quantity": 3}]
    assert _post_wh(retail_edit).status_code == 200

    o3 = client.get("/api/orders/999001").json()["order"]
    assert o3["total_units"] == 3  # Line item quantity updated automatically!
    assert o3["kitchen_checked"] is False  # Auto-unchecked because items changed after prep!
    assert o3["post_prep_change_alert"] is True
    assert o3["pickup_date"] == tomorrow_s  # CS lock protected!
    assert o3["shopify_conflicts"]["pickup_date"] == {"cs": tomorrow_s, "shopify": next_s}
    assert "Shopify 有新修改（與 CS 鎖定不同）" in o3["needs_check_reasons"]
    assert "Shopify 已修改項目（請重新確認備貨）" in o3["needs_check_reasons"]

    # CS resolves conflict by accepting Shopify's newer pickup date
    resolved = client.post(
        "/api/orders/999001/resolve-conflict",
        json={"decision": "accept_shopify", "sync_to_sheet": False},
    )
    assert resolved.status_code == 200
    o4 = resolved.json()["order"]
    assert o4["pickup_date"] == next_s
    assert o4["shopify_conflicts"] == {}

    # Kitchen re-checks prep -> clears Trigger #5 completely
    client.patch("/api/orders/999001", json={"kitchen_checked": True})
    o5 = client.get("/api/orders/999001").json()["order"]
    assert o5["post_prep_change_alert"] is False
    assert o5["needs_check_reasons"] == ""


def test_working_file_manual_override_sync_and_xlookup_compat(isolated_env, monkeypatch):
    import asyncio
    from backend.config import get_settings
    from backend.main import app
    from backend.services import google_sync

    client = TestClient(app)
    today_s = date.today().isoformat()

    # 1. Delivery row in Zapiet Sync must keep Column D = 'Delivery' so Working File XLOOKUP never returns blank
    row = google_sync.build_zapiet_sync_row(
        {
            "shopify_order_id": "555001",
            "order_name": "#30001",
            "pickup_date": today_s,
            "fulfillment_method": "delivery",
            "shop_label": "3.WC送貨",
            "raw_shop": "3.WC送貨",
            "sku_csv": "G004",
            "item_csv": "Earl Grey 1lb",
            "qty_csv": "1",
            "payment_status": "PAID",
            "fulfillment_status": "unfulfilled",
        }
    )
    assert row[3] == "Delivery"

    # 2. _parse_sheet_date & _parse_working_file_shop handle serial dates and branch delivery labels
    settings = get_settings()
    assert google_sync._parse_sheet_date(46372) == "2026-12-16"
    assert google_sync._parse_sheet_date("2026/12/18") == "2026-12-18"
    sc_code, disp, meth = google_sync._parse_working_file_shop("3.WC送貨", settings)
    assert sc_code == "WC"
    assert disp == "3.WC"
    assert meth == "delivery"

    # 3. Ingest a generic Delivery Shopify order (#30001) -> initially 1.SPK送貨
    order_payload = {
        "id": 555001,
        "name": "#30001",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "",
        "tags": f"M=D&L=231647&D={today_s}T14:00:00Z&E=15:00",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "delivery"},
            {"name": "Delivery-Date", "value": today_s},
        ],
        "line_items": [{"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1}],
    }
    raw = json.dumps(order_payload).encode("utf-8")
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    assert client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    ).status_code == 200
    assert client.get("/api/orders/555001").json()["order"]["shop_label"] == "1.SPK送貨"

    # 4. Mock Working File having a manual literal edit '3.WC送貨' in Col D (not starting with '=')
    monkeypatch.setattr(google_sync, "google_service_account_ready", lambda _s: True)
    fake_settings = settings.__class__(**{**settings.__dict__, "order_summary_sheet_id": "fake-sheet"})

    async def fake_read(_s, _sid, rng, value_render_option="UNFORMATTED_VALUE"):
        if rng.endswith("B:B"):
            return [["訂單編號"], ["#30001"]]
        if value_render_option == "FORMULA":
            return [["='Zapiet Sync'!A2", "='Zapiet Sync'!B2", "='Zapiet Sync'!C2", "3.WC送貨", "", "", "", "", "", ""]]
        return [["555001", "#30001", today_s, "3.WC送貨", "", "", "", "", "", ""]]

    monkeypatch.setattr(google_sync, "read_sheet_values", fake_read)
    res = asyncio.run(google_sync.sync_working_file_overrides_from_sheet(fake_settings, tail_rows=50))
    assert res["synced"] == 1

    o_after = client.get("/api/orders/555001").json()["order"]
    assert o_after["shop_label"] == "3.WC送貨"
    assert o_after["shop_code"] == "WC"
    assert o_after["dispatch_shop"] == "3.WC"
    assert o_after["needs_check_reasons"] == ""

    # 5. Re-receiving the original Shopify webhook must NOT revert 3.WC送貨 OR raise a false conflict alarm!
    assert client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    ).status_code == 200
    o_replayed = client.get("/api/orders/555001").json()["order"]
    assert o_replayed["shop_label"] == "3.WC送貨"
    assert o_replayed["shopify_conflicts"] == {}
    assert o_replayed["needs_check_reasons"] == ""


def test_protected_zapiet_sync_falls_back_to_working_file_and_patch_never_500s(isolated_env, monkeypatch):
    """When 'Zapiet Sync' has a protected range (HTTP 400), Working File Col D must still update
    and PATCH /api/orders must save locally instead of crashing with 500 Internal Server Error.
    """
    import asyncio
    import httpx
    from backend.main import app
    from backend.routers import orders as orders_router
    from backend.services import google_sync

    settings = get_settings()
    fake_settings = settings.__class__(**{**settings.__dict__, "order_summary_sheet_id": "fake-sheet"})
    monkeypatch.setattr(google_sync, "google_service_account_ready", lambda _s: True)
    monkeypatch.setattr(google_sync, "_get_google_access_token", lambda _s: "fake-token")
    monkeypatch.setattr(google_sync, "_get_service_account_email", lambda _s: "bot@example.iam.gserviceaccount.com")

    put_calls: list[tuple[str, dict]] = []

    class FakeResponse:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body
            self.text = json.dumps(body)

        @property
        def is_success(self) -> bool:
            return 200 <= self.status_code < 300

        def json(self) -> dict:
            return self._body

        def raise_for_status(self) -> None:
            if not self.is_success:
                raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=None, response=None)

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str, headers=None):
            if "Working%20File" in url:
                return FakeResponse(200, {"values": [["ID", "Order"], ["900099", "#15503"]]})
            return FakeResponse(200, {"values": [["ID", "Order"], ["900099", "#15503"]]})

        async def put(self, url: str, headers=None, json=None):
            put_calls.append((url, json or {}))
            if "Zapiet%20Sync" in url:
                return FakeResponse(
                    400,
                    {"error": {"code": 400, "message": "You are trying to edit a protected cell or object."}},
                )
            return FakeResponse(200, {"updatedCells": 1})

    monkeypatch.setattr(google_sync.httpx, "AsyncClient", FakeAsyncClient)

    order_dict = {
        "shopify_order_id": "900099",
        "order_name": "#15503",
        "pickup_date": "2026-12-29",
        "fulfillment_method": "delivery",
        "shop_label": "3.WC送貨",
        "manual_overrides": ["shop_label", "customer_note"],
        "customer_note": "Delivery address note",
        "payment_status": "paid",
        "fulfillment_status": "unfulfilled",
    }
    res = asyncio.run(google_sync.upsert_order_to_appsheet_google_sheet(order_dict, fake_settings))
    assert res["synced"] is True
    assert res["status"] == "partial_working_file_only"
    assert res["row"] == 2
    assert "bot@example.iam.gserviceaccount.com" in res["detail"]
    assert any("Working%20File" in url and payload == {"values": [["3.WC送貨"]]} for url, payload in put_calls)

    # Also verify PATCH /api/orders/{id} never returns 500 even if Google Sheets throws an unexpected error
    client = TestClient(app)
    today_s = date.today().isoformat()
    order_payload = {
        "id": 900099,
        "name": "#15503",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "",
        "tags": f"M=D&L=231647&D={today_s}T12:30:00Z&E=13:00",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "delivery"},
            {"name": "Delivery-Date", "value": today_s},
        ],
        "line_items": [{"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1}],
    }
    raw = json.dumps(order_payload).encode("utf-8")
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    assert client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    ).status_code == 200

    async def boom(_order, _settings):
        raise RuntimeError("simulated Google network outage")

    monkeypatch.setattr(orders_router, "upsert_order_to_appsheet_google_sheet", boom)
    patch_resp = client.patch(
        "/api/orders/900099",
        json={"shop_label": "3.WC送貨", "customer_note": "Updated note", "sync_to_sheet": True},
    )
    assert patch_resp.status_code == 200
    body = patch_resp.json()
    assert body["order"]["shop_label"] == "3.WC送貨"
    assert body["order"]["customer_note"] == "Updated note"
    assert body["sheet_sync"]["synced"] is False
    assert body["sheet_sync"]["status"] == "error"
    assert "simulated Google network outage" in body["sheet_sync"]["detail"]


def test_birthday_plate_bypass_alarm_shopify_writeback_and_contact_email(isolated_env, monkeypatch):
    """Verify Trigger #7 (+$20 birthday plate bypass), Shopify write-back, and 1-click contact email."""
    import asyncio
    from backend.main import app
    from backend.routers import orders as orders_router
    from backend.services import shopify_client as sc_mod

    client = TestClient(app)
    today_s = date.today().isoformat()

    # 1. Customer typed a birthday plate message but deleted P013 (+$20) from cart -> Trigger #7 fires!
    bypass_payload = {
        "id": 910001,
        "name": "#15901",
        "financial_status": "pending",
        "fulfillment_status": None,
        "note": "",
        "tags": f"Happy Birthday Cheater,M=P&L=227780&D={today_s}T15:00:00Z",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "pickup"},
            {"name": "Pickup-Location-Company", "value": "Jordan"},
            {"name": "Pickup-Date", "value": today_s},
        ],
        "line_items": [{"sku": "G007", "title": "Pistachio 1lb", "quantity": 1}],
        "customer": {"first_name": "Alex", "last_name": "Ng", "phone": "98887777", "email": "alex@example.com"},
    }
    raw = json.dumps(bypass_payload).encode("utf-8")
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    assert client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    ).status_code == 200

    o_bypass = client.get("/api/orders/910001").json()["order"]
    assert o_bypass["birthday_plate"] == "Happy Birthday Cheater"
    assert "寫了生日牌字但未加購牌 (+$20)" in o_bypass["needs_check_reasons"]

    # 2. Verify Shopify Admin write-back preserves unrelated tags/attributes & updates Zapiet fields
    captured_puts: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body
            self.text = json.dumps(body)

        @property
        def is_success(self) -> bool:
            return 200 <= self.status_code < 300

        def json(self) -> dict:
            return self._body

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url: str, headers=None, params=None):
            return FakeResp(
                200,
                {
                    "order": {
                        "id": 910001,
                        "note": "",
                        "tags": f"Happy Birthday Cheater,M=P&L=227780&D={today_s}T15:00:00Z,VIP",
                        "note_attributes": [
                            {"name": "Checkout-Method", "value": "pickup"},
                            {"name": "Pickup-Date", "value": today_s},
                            {"name": "Custom-Attr", "value": "keep-me"},
                        ],
                    }
                },
            )

        async def put(self, url: str, headers=None, json=None):
            captured_puts.append(json or {})
            return FakeResp(200, {"order": {"id": 910001}})

    monkeypatch.setattr(sc_mod.httpx, "AsyncClient", FakeAsyncClient)
    base_s = get_settings()
    fake_s = base_s.__class__(
        **{**base_s.__dict__, "shopify_store_domain": "demo.myshopify.com", "shopify_admin_token": "shpat_test"}
    )
    sc = sc_mod.ShopifyClient(fake_s)
    wb_res = asyncio.run(
        sc.sync_order_edits_to_shopify(
            {
                "shopify_order_id": "910001",
                "pickup_date": "2026-12-28",
                "time_slot": "16:00-17:00",
                "fulfillment_method": "pickup",
                "raw_shop": "Wan Chai",
                "shop_label": "3.WC自取",
                "birthday_plate": "Happy Birthday Alex",
                "customer_note": "Call on arrival",
            }
        )
    )
    assert wb_res["synced"] is True
    assert len(captured_puts) == 1
    sent_order = captured_puts[0]["order"]
    assert sent_order["note"] == "Call on arrival"
    assert "Happy Birthday Alex,M=P&L=227780&D=2026-12-28T16:00:00Z&E=17:00" in sent_order["tags"]
    assert "VIP" in sent_order["tags"]
    attrs_dict = {a["name"]: a["value"] for a in sent_order["note_attributes"]}
    assert attrs_dict["Pickup-Date"] == "2026-12-28"
    assert attrs_dict["Pickup-Time"] == "16:00-17:00"
    assert attrs_dict["Pickup-Location-Company"] == "Wan Chai"
    assert attrs_dict["Custom-Attr"] == "keep-me"

    # 3. 1-click order contact email endpoint sends via Gmail, records in Unified Inbox & audit history
    sent_emails: list[dict] = []

    async def fake_send_direct(_settings, *, to_email, subject, body_text, from_alias=""):
        sent_emails.append({"to": to_email, "subject": subject, "body": body_text})
        return {"sent": True, "to": to_email, "external_message_id": "gm_out_1", "thread_id": "gm_thread_910001"}

    monkeypatch.setattr(orders_router, "send_direct_gmail", fake_send_direct)
    r_mail = client.post(
        "/api/orders/910001/contact-email",
        json={"subject": "訂單 #15901 生日牌確認", "body_text": "您好，請問需要加購 HK$20 生日牌嗎？"},
    )
    assert r_mail.status_code == 200
    assert r_mail.json()["sent"] is True
    assert r_mail.json()["inbox_thread_id"] is not None
    assert sent_emails[0]["to"] == "alex@example.com"

    # Verify outbound Gmail reminder appears in Unified Inbox thread
    gm_tid = r_mail.json()["inbox_thread_id"]
    gm_det = client.get(f"/api/inbox/threads/{gm_tid}").json()
    assert gm_det["thread"]["channel"] == "gmail"
    assert gm_det["thread"]["matched_order_id"] == "910001"
    assert len(gm_det["messages"]) == 1
    assert gm_det["messages"][0]["direction"] == "out"

    # 4. 1-click WhatsApp contact: log_only when outside 24h, and direct YCloud send when within 24h!
    r_wa_log = client.post(
        "/api/orders/910001/contact-whatsapp",
        json={"body_text": "您好，請問需要加購生日牌嗎？", "mode": "log_only"},
    )
    assert r_wa_log.status_code == 200
    assert r_wa_log.json()["sent_via"] == "wa_me_logged"

    from backend.services.inbox_service import upsert_inbound_message

    wa_in = upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85298887777",
        external_message_id="wamid_in_910001",
        sender_name="Alex Ng",
        sender_address="+85298887777",
        customer_phone="+852 9888 7777",
        customer_handle="+85298887777",
        body_text="請問我張單點樣比錢？",
    )
    monkeypatch.setattr(orders_router, "ycloud_is_configured", lambda _s: True)

    async def fake_ycloud_send(_settings, _thread, text):
        return {"sent": True, "external_message_id": "wamid_out_910001"}

    monkeypatch.setattr(orders_router, "send_ycloud_whatsapp_reply", fake_ycloud_send)

    det_after = client.get("/api/orders/910001").json()
    assert det_after["whatsapp_direct_ready"] is True
    assert len(det_after["contact_history"]) >= 2

    r_wa_direct = client.post(
        "/api/orders/910001/contact-whatsapp",
        json={"body_text": "您好！可以經 FPS 轉數快付款並發送截圖比我哋確認🙏", "mode": "auto"},
    )
    assert r_wa_direct.status_code == 200
    assert r_wa_direct.json()["sent_via"] == "ycloud_api"
    wa_det = client.get(f"/api/inbox/threads/{wa_in['thread_id']}").json()
    assert [m["direction"] for m in wa_det["messages"]] == ["in", "out"]

    # 5. Order Change History merges GrainCS edits + Shopify/Zapiet webhook diffs + live Shopify events
    # Trigger a GrainCS edit + a Shopify/Zapiet webhook update (payment pending -> paid)
    assert client.patch(
        "/api/orders/910001",
        json={"customer_note": "CS added delivery instructions", "sync_to_sheet": False},
    ).status_code == 200

    paid_update = {**bypass_payload, "financial_status": "paid"}
    raw_paid = json.dumps(paid_update).encode("utf-8")
    sig_paid = base64.b64encode(hmac.new(b"test-secret-key-123", raw_paid, hashlib.sha256).digest()).decode("ascii")
    assert client.post(
        "/webhooks/shopify",
        content=raw_paid,
        headers={"X-Shopify-Hmac-Sha256": sig_paid, "Content-Type": "application/json"},
    ).status_code == 200

    async def fake_events(self, oid, limit=25):
        return [
            {
                "id": "shopify_ev_1",
                "created_at": "2026-12-23T08:00:00Z",
                "author": "Mary",
                "message": "Mary marked this order as paid.",
                "verb": "confirmed",
            },
            {
                "id": "shopify_ev_2",
                "created_at": "2026-12-23T07:55:00Z",
                "author": "Zapiet",
                "message": "Zapiet updated pickup date.",
                "verb": "updated",
            },
        ]

    monkeypatch.setattr(sc_mod.ShopifyClient, "fetch_order_events", fake_events)
    monkeypatch.setattr(sc_mod.ShopifyClient, "is_configured", property(lambda self: True))

    hist = client.get("/api/orders/910001/history").json()
    sources = {e["source"] for e in hist["entries"]}
    assert "graincs" in sources
    assert "shopify_webhook" in sources
    assert "shopify_event" in sources
    assert "zapiet" in sources
    assert any(e["actor"] == "Mary" for e in hist["entries"])
    assert any(
        any(c["field"] == "payment_status" and c["after"] == "PAID" for c in e["changes"])
        for e in hist["entries"]
    )


def test_order_channel_and_draft_creator_staff(isolated_env, monkeypatch):
    """Verify Online Store vs Draft Order channel parsing, creator staff resolution, and API filter."""
    import asyncio

    from backend.main import app
    from backend.services import shopify_client as sc_mod

    settings = get_settings()
    today_s = date.today().isoformat()
    sku_map = {"G001": {"sku": "G001", "name_en": "Pistachio 1lb", "name_zh": "開心果 (1磅)", "category": ""}}

    web_payload = {
        "id": 920001,
        "name": "#22001",
        "source_name": "web",
        "financial_status": "paid",
        "fulfillment_status": None,
        "note": "",
        "tags": f"M=P&L=101&D={today_s}T12:00:00Z",
        "note_attributes": [
            {"name": "Checkout-Method", "value": "pickup"},
            {"name": "Pickup-Location-Company", "value": "Jordan"},
            {"name": "Pickup-Date", "value": today_s},
        ],
        "line_items": [{"sku": "G001", "title": "Pistachio 1lb", "quantity": 1}],
    }
    draft_payload = {
        **web_payload,
        "id": 920002,
        "name": "#22002",
        "source_name": "shopify_draft_order",
    }

    web_rec, web_items = parse_shopify_webhook_order(web_payload, settings, sku_map)
    draft_rec, draft_items = parse_shopify_webhook_order(draft_payload, settings, sku_map)
    assert web_rec["order_channel"] == "online_store"
    assert draft_rec["order_channel"] == "draft_order"

    with get_conn() as conn:
        from backend.db import upsert_order

        upsert_order(conn, web_rec, web_items)
        upsert_order(conn, draft_rec, draft_items)

    # Creator extractor ignores Zapiet/Shopify bot events and picks the earliest human creator
    async def fake_events(self, oid, limit=25):
        return [
            {
                "id": "ev_2",
                "created_at": "2026-12-23T09:05:00Z",
                "author": "Zapiet",
                "message": "Zapiet added pickup tags.",
                "verb": "updated",
            },
            {
                "id": "ev_1",
                "created_at": "2026-12-23T09:00:00Z",
                "author": "Jordan Shop",
                "message": "Jordan Shop created this order from draft order #D901.",
                "verb": "placed",
            },
        ]

    monkeypatch.setattr(sc_mod.ShopifyClient, "fetch_order_events", fake_events)
    monkeypatch.setattr(sc_mod.ShopifyClient, "is_configured", property(lambda self: True))

    updated = asyncio.run(sc_mod.enrich_missing_order_creators(settings, limit=5))
    assert updated == 1

    client = TestClient(app)
    draft_list = client.get(f"/api/orders?slice=today&channel=draft_order&ref_date={today_s}").json()
    assert draft_list["total"] == 1
    assert draft_list["orders"][0]["order_name"] == "#22002"
    assert draft_list["orders"][0]["order_channel"] == "draft_order"
    assert draft_list["orders"][0]["created_by_staff"] == "Jordan Shop"

    web_list = client.get(f"/api/orders?slice=today&channel=online_store&ref_date={today_s}").json()
    assert web_list["total"] == 1
    assert web_list["orders"][0]["order_name"] == "#22001"
    assert web_list["orders"][0]["order_channel"] == "online_store"
    assert web_list["orders"][0]["created_by_staff"] == ""


def test_shopify_writeback_updates_zapiet_location_id_and_company(isolated_env, monkeypatch):
    """Verify changing pickup shop in GrainCS swaps L=<loc_id>, Pickup-Location-Id, and Pickup-Location-Company on Shopify."""
    import asyncio
    import httpx
    from backend.db import upsert_order
    from backend.services.shopify_client import ShopifyClient

    settings = get_settings()
    sku_map = {"G001": {"sku": "G001", "name_en": "Pistachio 1lb", "name_zh": "開心果 (1磅)", "category": ""}}

    # Seed one existing WC order so GrainCS knows WC's Zapiet Location ID (227781)
    wc_seed, wc_items = parse_shopify_webhook_order(
        {
            "id": 930001,
            "name": "#23001",
            "financial_status": "paid",
            "tags": "M=P&L=227781&D=2026-12-26T12:00:00Z",
            "note_attributes": [
                {"name": "Checkout-Method", "value": "pickup"},
                {"name": "Pickup-Location-Company", "value": "Wan Chai"},
                {"name": "Pickup-Date", "value": "2026-12-26"},
            ],
            "line_items": [{"sku": "G001", "title": "Pistachio 1lb", "quantity": 1}],
        },
        settings,
        sku_map,
    )
    with get_conn() as conn:
        upsert_order(conn, wc_seed, wc_items)

    captured: dict = {}

    class FakeResp:
        def __init__(self, payload: dict):
            self.status_code = 200
            self.is_success = True
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None, params=None):
            if url.endswith("/locations.json"):
                return FakeResp(
                    {
                        "locations": [
                            {"id": 5001, "name": "Jordan", "active": True, "address1": "Shop J, Jordan", "city": "Hong Kong"},
                            {"id": 5002, "name": "Wan Chai", "active": True, "address1": "Shop W, Wan Chai", "city": "Hong Kong", "phone": "+852 2111 2222"},
                        ]
                    }
                )
            if url.endswith("/fulfillment_orders.json"):
                return FakeResp(
                    {
                        "fulfillment_orders": [
                            {"id": 7001, "status": "open", "assigned_location_id": 5001}
                        ]
                    }
                )
            return FakeResp(
                {
                    "order": {
                        "id": 930002,
                        "note": "",
                        "tags": "Happy Bday,M=P&L=227780&D=2026-12-26T12:30:00Z",
                        "shipping_address": {"first_name": "Alex", "last_name": "Test", "company": "Jordan", "address1": "Shop J, Jordan"},
                        "note_attributes": [
                            {"name": "Checkout-Method", "value": "pickup"},
                            {"name": "Pickup-Location-Company", "value": "Jordan"},
                            {"name": "Pickup-Location-Id", "value": "227780"},
                            {"name": "Pickup-Date", "value": "2026-12-26"},
                        ],
                    }
                }
            )

        async def put(self, url, headers=None, json=None):
            captured["put"] = json
            return FakeResp({"order": {"id": 930002}})

        async def post(self, url, headers=None, json=None):
            captured["move_url"] = url
            captured["move_body"] = json
            return FakeResp({"moved_fulfillment_order": {"id": 7001}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(ShopifyClient, "is_configured", property(lambda self: True))
    monkeypatch.setattr(ShopifyClient, "_headers", lambda self: asyncio.sleep(0, result={"X-Shopify-Access-Token": "tok"}))

    client = ShopifyClient(settings)
    res = asyncio.run(
        client.sync_order_edits_to_shopify(
            {
                "shopify_order_id": "930002",
                "pickup_date": "2026-12-27",
                "time_slot": "14:00-15:00",
                "fulfillment_method": "pickup",
                "shop_code": "WC",
                "shop_label": "3.WC自取",
                "raw_shop": "3.WC自取",
                "birthday_plate": "Happy Bday",
                "customer_note": "Changed to WC",
                "zapiet_raw_tag": "M=P&L=227780&D=2026-12-26T12:30:00Z",
            }
        )
    )
    assert res["synced"] is True
    assert res["fulfillment_moved"] is True
    assert res["fulfillment_move_status"] == "moved"
    assert captured["move_url"].endswith("/fulfillment_orders/7001/move.json")
    assert captured["move_body"] == {"fulfillment_order": {"new_location_id": 5002}}
    put_order = captured["put"]["order"]
    assert "M=P&L=227781&D=2026-12-27T14:00:00Z&E=15:00" in put_order["tags"]
    attrs = {a["name"]: a["value"] for a in put_order["note_attributes"]}
    assert attrs["Pickup-Location-Id"] == "227781"
    assert attrs["Pickup-Location-Company"] == "Wan Chai"
    assert attrs["Pickup-Location-Address-Line-1"] == "Shop W, Wan Chai"
    assert attrs["Pickup-Date"] == "2026-12-27"
    assert attrs["Pickup-Time"] == "14:00-15:00"
    assert put_order["shipping_address"]["company"] == "Wan Chai"
    assert put_order["shipping_address"]["address1"] == "Shop W, Wan Chai"
    assert put_order["shipping_address"]["first_name"] == "Alex"







