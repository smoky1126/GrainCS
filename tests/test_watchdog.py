"""Automated tests for v0.8.0 AI Ops Watchdog & Anomaly Scanner."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import clear_settings_cache
from backend.db import init_db
from backend.main import app
from backend.services import ops_watchdog
from backend.services.inbox_service import upsert_inbound_message


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_watchdog.db"
    monkeypatch.setenv("GRAINCS_DB", str(db_file))
    monkeypatch.setenv("GRAINCS_CONFIG", "company.example.toml")
    monkeypatch.setenv("GRAINCS_SERVER", "0")
    monkeypatch.setenv("SHOPIFY_WEBHOOK_SECRET", "test-secret-key-123")
    monkeypatch.setenv("AUTO_MIRROR_SHEET", "1")
    clear_settings_cache()
    init_db(db_file)
    yield db_file
    clear_settings_cache()


def _post_shopify(client: TestClient, payload: dict) -> None:
    raw = json.dumps(payload).encode("utf-8")
    sig = base64.b64encode(hmac.new(b"test-secret-key-123", raw, hashlib.sha256).digest()).decode("ascii")
    resp = client.post(
        "/webhooks/shopify",
        content=raw,
        headers={"X-Shopify-Hmac-Sha256": sig, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200


def test_watchdog_sync_drift_auto_heal_ai_contradictions_and_dismiss(isolated_env, monkeypatch):
    """Verify Layer 1 sync drift detection + 1-click Auto-Heal, Layer 2 Gemini semantic contradiction
    detection (including zero false alarms on orders without Inbox chat), persistent dismissal, and RBAC.
    """
    client = TestClient(app)
    tomorrow_s = (date.today() + timedelta(days=1)).isoformat()

    # Order 1: Delivery order with CS-edited note + delivery branch (will drift vs mocked Sheet)
    _post_shopify(
        client,
        {
            "id": 980001,
            "name": "#16001",
            "financial_status": "paid",
            "fulfillment_status": None,
            "note": "3pm 送灣仔",
            "tags": f"M=D&L=231647&D={tomorrow_s}T12:00:00Z&E=13:00",
            "note_attributes": [
                {"name": "Checkout-Method", "value": "delivery"},
                {"name": "Delivery-Date", "value": tomorrow_s},
            ],
            "line_items": [{"sku": "G004", "title": "Earl Grey 1lb", "quantity": 1}],
            "customer": {"first_name": "May", "last_name": "Lam", "phone": "91112222", "email": "may@example.com"},
        },
    )
    # CS overrides delivery shop to 3.WC送貨 (without Sheet sync yet so drift exists)
    assert client.patch(
        "/api/orders/980001",
        json={"shop_label": "3.WC送貨", "customer_note": "3pm 送灣仔", "sync_to_sheet": False},
    ).status_code == 200

    # Order 2: Plain pickup order with NO note and NO Inbox chat -> MUST produce zero false alarms!
    _post_shopify(
        client,
        {
            "id": 980002,
            "name": "#16002",
            "financial_status": "paid",
            "fulfillment_status": None,
            "note": "",
            "tags": f"M=P&L=227780&D={tomorrow_s}T15:00:00Z",
            "note_attributes": [
                {"name": "Checkout-Method", "value": "pickup"},
                {"name": "Pickup-Location-Company", "value": "Jordan"},
                {"name": "Pickup-Date", "value": tomorrow_s},
            ],
            "line_items": [{"sku": "G007", "title": "Pistachio 1lb", "quantity": 1}],
            "customer": {"first_name": "Ben", "last_name": "Ho", "phone": "93334444", "email": "ben@example.com"},
        },
    )

    # Linked WhatsApp chat for Order #16001 requesting a time change
    upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85291112222",
        external_message_id="wamid_wd_1",
        sender_name="May Lam",
        sender_address="+85291112222",
        customer_phone="+852 9111 2222",
        customer_handle="+85291112222",
        body_text="你好，#16001 想改 3pm 先送到灣仔🙏",
    )

    # Mock Google Sheets: #16001 has empty Note in Zapiet Sync and stale 1.SPK送貨 in Working File; #16002 matches!
    monkeypatch.setattr(ops_watchdog, "google_service_account_ready", lambda _s: True)
    base_get_settings = ops_watchdog.get_conn  # keep db intact

    from backend.routers import watchdog as wd_router
    from backend.config import get_settings

    real_settings = get_settings()
    fake_settings = real_settings.__class__(
        **{
            **real_settings.__dict__,
            "order_summary_sheet_id": "fake-order-sheet",
            "auto_mirror_sheet": True,
        }
    )
    monkeypatch.setattr(wd_router, "get_settings", lambda: fake_settings)

    async def fake_batch_read(_settings, _sid, _ranges, value_render_option="FORMATTED_VALUE"):
        return [
            {
                "values": [
                    ["ID", "Order Name", "Pick-up Date", "Shop", "SKU", "Item", "Qty", "Tag", "Note", "Pay", "Fulfill"],
                    ["980001", "#16001", tomorrow_s, "Delivery", "G004", "Earl Grey 1lb", "1", f"M=D&L=231647&D={tomorrow_s}T12:00:00Z&E=13:00", "", "paid", "Unfulfilled"],
                    ["980002", "#16002", tomorrow_s, "Jordan", "G007", "Pistachio 1lb", "1", f"M=P&L=227780&D={tomorrow_s}T15:00:00Z", "", "paid", "Unfulfilled"],
                ]
            },
            {
                "values": [
                    ["ID", "Order Name", "Date", "Shop"],
                    ["980001", "#16001", tomorrow_s, "1.SPK送貨"],
                    ["980002", "#16002", tomorrow_s, "2.JD自取"],
                ]
            },
        ]

    monkeypatch.setattr(ops_watchdog, "batch_read_sheet_values", fake_batch_read)

    # Mock Gemini semantic contradiction audit
    monkeypatch.setattr(ops_watchdog, "gemini_is_configured", lambda _s: True)
    gemini_seen_orders: list[str] = []

    async def fake_gemini(_settings, *, parts, response_mime_type=None, temperature=None, timeout=30.0, model_override=""):
        txt = parts[0]["text"]
        if "#16001" in txt:
            gemini_seen_orders.append("#16001")
        if "#16002" in txt:
            gemini_seen_orders.append("#16002")
        return (
            json.dumps(
                {
                    "summary_zh": "發現 #16001 同步異常及時間段與 WhatsApp 對話不符。",
                    "findings": [
                        {
                            "order_name": "#16001",
                            "issue_type": "date_time_mismatch",
                            "severity": "warning",
                            "title": "送貨時段與客人 WhatsApp 要求不符",
                            "detail": "客人 WhatsApp 要求 3pm 送灣仔，但系統時段仍為 12:00-13:00。",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            "gemini-test (Vertex AI)",
        )

    monkeypatch.setattr(ops_watchdog, "generate_gemini_content", fake_gemini)

    # 1. Run Watchdog via API
    r_run = client.post("/api/watchdog/run")
    assert r_run.status_code == 200
    body = r_run.json()
    assert body["has_run"] is True
    assert body["run"]["health_score"] < 100
    assert gemini_seen_orders == ["#16001"]  # Order #16002 (no note, no chat) was skipped with zero false alarms!

    findings = body["findings"]
    drift_f = next(f for f in findings if f["category"] == "sync_drift" and f["order_id"] == "980001")
    ai_f = next(f for f in findings if f["category"] == "ai_contradiction" and f["order_id"] == "980001")
    assert drift_f["can_auto_heal"] is True
    assert drift_f["severity"] == "critical"
    assert ai_f["thread_id"] is not None

    # 2. RBAC: shop role cannot trigger run, heal, or dismiss
    assert client.post("/api/watchdog/run", headers={"X-Dev-Role": "shop"}).status_code == 403
    assert client.post(f"/api/watchdog/findings/{drift_f['id']}/heal", headers={"X-Dev-Role": "shop"}).status_code == 403
    assert client.post(f"/api/watchdog/findings/{ai_f['id']}/dismiss", headers={"X-Dev-Role": "shop"}).status_code == 403

    # 3. 1-click Auto-Heal repairs the sync drift finding
    healed_orders: list[str] = []

    async def fake_upsert(order_dict, _s):
        healed_orders.append(order_dict["shopify_order_id"])
        return {"synced": True, "status": "updated", "row": 2}

    monkeypatch.setattr(ops_watchdog, "upsert_order_to_appsheet_google_sheet", fake_upsert)
    r_heal = client.post(f"/api/watchdog/findings/{drift_f['id']}/heal")
    assert r_heal.status_code == 200
    assert r_heal.json()["healed"] is True
    assert healed_orders == ["980001"]

    # 4. Dismiss AI warning and verify it stays silenced on a subsequent Watchdog re-run!
    r_dis = client.post(f"/api/watchdog/findings/{ai_f['id']}/dismiss")
    assert r_dis.status_code == 200
    assert r_dis.json()["dismissed"] is True

    r_run2 = client.post("/api/watchdog/run")
    assert r_run2.status_code == 200
    open_ai = [f for f in r_run2.json()["findings"] if f["category"] == "ai_contradiction" and f["order_id"] == "980001"]
    assert open_ai == []

    # 5. Scheduled run with unchanged order+chat skips Gemini ($0 cached_no_change)!
    import asyncio

    prev_calls = len(gemini_seen_orders)
    sched_res = asyncio.run(
        ops_watchdog.run_ops_watchdog(fake_settings, trigger_source="scheduled", include_ai=True)
    )
    assert sched_res["run"]["ai_engine"] == "cached_no_change"
    assert len(gemini_seen_orders) == prev_calls  # Zero extra Gemini API calls!

    # 6. Duplicate active row detection in Zapiet Sync (ignoring already-voided duplicate rows)
    async def fake_batch_read_dup(_settings, _sid, _ranges, value_render_option="FORMATTED_VALUE"):
        return [
            {
                "values": [
                    ["ID", "Order Name", "Pick-up Date", "Shop", "SKU", "Item", "Qty", "Tag", "Note", "Pay", "Fulfill"],
                    ["980001", "#16001", tomorrow_s, "Delivery", "G004", "Earl Grey 1lb", "1", f"M=D&L=231647&D={tomorrow_s}T12:00:00Z&E=13:00", "3pm 送灣仔", "paid", "Unfulfilled"],
                    ["980001", "#16001", tomorrow_s, "Delivery", "G004", "Earl Grey 1lb", "1", f"M=D&L=231647&D={tomorrow_s}T12:00:00Z&E=13:00", "3pm 送灣仔", "voided", "Unfulfilled"],
                    ["980002", "#16002", tomorrow_s, "Jordan", "G007", "Pistachio 1lb", "1", f"M=P&L=227780&D={tomorrow_s}T15:00:00Z", "", "paid", "Unfulfilled"],
                    ["980002", "#16002", tomorrow_s, "Jordan", "G007", "Pistachio 1lb", "1", f"M=P&L=227780&D={tomorrow_s}T15:00:00Z", "", "paid", "Unfulfilled"],
                ]
            },
            {
                "values": [
                    ["ID", "Order Name", "Date", "Shop"],
                    ["980001", "#16001", tomorrow_s, "3.WC送貨"],
                    ["980002", "#16002", tomorrow_s, "2.JD自取"],
                ]
            },
        ]

    monkeypatch.setattr(ops_watchdog, "batch_read_sheet_values", fake_batch_read_dup)
    dup_res = asyncio.run(
        ops_watchdog.run_ops_watchdog(fake_settings, trigger_source="scheduled", include_ai=False)
    )
    dup_titles = [f["title"] for f in dup_res["findings"]]
    assert any("#16002" in t and "重複列" in t for t in dup_titles)
    assert not any("#16001" in t for t in dup_titles)  # Voided duplicate row does NOT false-alarm as paid!=voided!

    # 7. Orders list marks has_inbox_contact=True for #16001 (WhatsApp) and False for #16002,
    #    and Order Detail includes linked_inbox_threads with the customer's actual messages!
    list_orders = client.get("/api/orders?slice=all").json()["orders"]
    by_oid = {o["shopify_order_id"]: o for o in list_orders}
    assert by_oid["980001"]["has_inbox_contact"] is True
    assert "whatsapp" in by_oid["980001"]["inbox_channels"]
    assert by_oid["980002"]["has_inbox_contact"] is False

    det_1 = client.get("/api/orders/980001").json()
    assert len(det_1["linked_inbox_threads"]) == 1
    assert det_1["linked_inbox_threads"][0]["channel"] == "whatsapp"
    assert any("3pm" in m["body_text"] for m in det_1["linked_inbox_threads"][0]["messages"])
