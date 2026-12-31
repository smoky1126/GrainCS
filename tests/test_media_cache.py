"""Unit tests for v0.9.14 local WhatsApp/Meta media caching, playback routes, echoes & order-linked media."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.config import clear_settings_cache, get_settings
from backend.db import get_conn, init_db, upsert_order
from backend.main import app
from backend.services.media_cache import (
    backfill_recent_remote_media,
    cache_message_attachments,
    prune_old_media,
    resolve_cached_media_path,
)
from backend.services.ycloud_service import ingest_ycloud_webhook_payload


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_media.db"
    monkeypatch.setenv("GRAINCS_DB", str(db_file))
    monkeypatch.delenv("GRAINCS_SERVER", raising=False)
    clear_settings_cache()
    init_db(db_file)
    yield get_settings()
    clear_settings_cache()


def _seed_pending_order(phone: str = "+852 9123 4567", order_name: str = "#16001") -> None:
    with get_conn() as conn:
        upsert_order(
            conn,
            {
                "shopify_order_id": "99916001",
                "order_name": order_name,
                "order_number_int": 16001,
                "pickup_date": "2026-12-31",
                "time_slot": "2:00 PM",
                "fulfillment_method": "pickup",
                "shop_code": "WC",
                "shop_label": "3.WC自取",
                "raw_shop": "Wan Chai",
                "sku_csv": "G007",
                "item_csv": "Pistachio 1lb",
                "qty_csv": "1",
                "item_count": 1,
                "total_units": 1,
                "display_items": "開心果蛋糕 1",
                "birthday_plate": "",
                "customer_note": "",
                "internal_note": "",
                "dispatch_shop": "",
                "payment_status": "PENDING",
                "fulfillment_status": "unfulfilled",
                "kitchen_checked": 0,
                "is_large_order": 0,
                "has_mooncake": 0,
                "has_mooncake_and_cake": 0,
                "customer_name": "Test Buyer",
                "customer_phone": phone,
                "customer_email": "buyer@example.com",
                "delivery_address": "",
                "zapiet_raw_tag": "",
                "source": "shopify_webhook",
                "raw_json": "{}",
            },
            [],
        )


def test_ycloud_inbound_photo_audio_and_phone_echo_attachments(isolated_env):
    settings = isolated_env
    _seed_pending_order(phone="+852 9123 4567", order_name="#16001")

    # 1. Inbound WhatsApp photo from customer with a PENDING order -> auto-linked & payment proof flagged!
    img_payload = {
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "id": "wamid.img.1",
            "from": "85291234567",
            "type": "image",
            "customerProfile": {"name": "Test Buyer"},
            "image": {
                "id": "media_img_001",
                "mime_type": "image/jpeg",
                "link": "https://api.ycloud.com/v2/whatsapp/media/download/media_img_001?sig=ok",
                "caption": "",
            },
        },
    }
    r1 = ingest_ycloud_webhook_payload(img_payload, settings)
    assert r1["ingested"] == 1
    assert len(r1["media_message_ids"]) == 1

    # 2. Inbound WhatsApp voice note -> clean [語音訊息] label + audio/ogg attachment
    audio_payload = {
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "id": "wamid.aud.1",
            "from": "85291234567",
            "type": "audio",
            "customerProfile": {"name": "Test Buyer"},
            "audio": {
                "id": "media_aud_001",
                "mime_type": "audio/ogg; codecs=opus",
                "link": "https://api.ycloud.com/v2/whatsapp/media/download/media_aud_001?sig=ok",
            },
        },
    }
    r2 = ingest_ycloud_webhook_payload(audio_payload, settings)
    assert r2["ingested"] == 1
    assert len(r2["media_message_ids"]) == 1

    # 3. Phone-sent outbound image echo -> preserves attachment too!
    echo_payload = {
        "type": "whatsapp.smb.message.echoes",
        "whatsappMessage": {
            "id": "wamid.echo.img.1",
            "to": "85291234567",
            "type": "image",
            "image": {
                "id": "media_echo_001",
                "mime_type": "image/png",
                "link": "https://api.ycloud.com/v2/whatsapp/media/download/media_echo_001?sig=ok",
            },
        },
    }
    r3 = ingest_ycloud_webhook_payload(echo_payload, settings)
    assert r3["echoes"] == 1
    assert len(r3["media_message_ids"]) == 1

    with get_conn() as conn:
        th = conn.execute("SELECT is_payment_proof, matched_order_id FROM inbox_threads LIMIT 1").fetchone()
        assert th["is_payment_proof"] == 1
        assert th["matched_order_id"] == "99916001"
        msgs = conn.execute("SELECT id, direction, body_text, attachments_json FROM inbox_messages ORDER BY id ASC").fetchall()
        assert len(msgs) == 3
        assert msgs[1]["body_text"] == "[語音訊息]"
        assert json.loads(msgs[2]["attachments_json"])[0]["media_id"] == "media_echo_001"


def test_media_cache_download_serve_expiry_and_order_drawer(isolated_env):
    settings = isolated_env
    _seed_pending_order(phone="+852 9888 7777", order_name="#16002")

    payload = {
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "id": "wamid.live.audio",
            "from": "85298887777",
            "type": "audio",
            "customerProfile": {"name": "Voice Customer"},
            "audio": {
                "id": "aud_999",
                "mime_type": "audio/ogg; codecs=opus",
                "link": "https://api.ycloud.com/v2/whatsapp/media/download/aud_999?sig=abc",
            },
        },
    }
    res = ingest_ycloud_webhook_payload(payload, settings)
    msg_id = res["media_message_ids"][0]

    # Mock remote download returning valid OGG audio bytes
    fake_ogg = b"OggS\x00\x02fake-opus-audio-bytes-for-test"
    with patch(
        "backend.services.media_cache._download_remote_media",
        new=AsyncMock(return_value=(fake_ogg, "audio/ogg; codecs=opus", False)),
    ):
        stats = asyncio.run(cache_message_attachments(msg_id, settings))
    assert stats["cached"] == 1

    with get_conn() as conn:
        row = conn.execute("SELECT attachments_json FROM inbox_messages WHERE id = ?", (msg_id,)).fetchone()
    atts = json.loads(row["attachments_json"])
    assert len(atts) == 1
    cf = atts[0]["cached_file"]
    assert atts[0]["url"] == f"/api/inbox/media/{cf}"
    assert cf.endswith(".ogg")
    assert resolve_cached_media_path(settings, cf) is not None
    # Path traversal blocked
    assert resolve_cached_media_path(settings, "../../etc/passwd") is None

    # Serve via FastAPI with Range header (audio scrubbing) + verify Order Detail exposes attachments
    client = TestClient(app)
    r_media = client.get(f"/api/inbox/media/{cf}", headers={"Range": "bytes=0-3"})
    assert r_media.status_code in (200, 206)
    assert r_media.content[:4] == b"OggS"

    r_order = client.get("/api/orders/99916001")
    assert r_order.status_code == 200
    od = r_order.json()
    assert len(od["linked_inbox_threads"]) == 1
    assert od["linked_inbox_threads"][0]["media_count"] == 1
    linked_atts = od["linked_inbox_threads"][0]["messages"][0]["attachments"]
    assert linked_atts[0]["cached_file"] == cf

    # Test expired remote link marks expired=True gracefully during backfill
    exp_payload = {
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "id": "wamid.old.img",
            "from": "85298887777",
            "type": "image",
            "image": {
                "id": "img_old",
                "mime_type": "image/jpeg",
                "link": "https://api.ycloud.com/v2/whatsapp/media/download/img_old?sig=old",
            },
        },
    }
    res_exp = ingest_ycloud_webhook_payload(exp_payload, settings)
    exp_mid = res_exp["media_message_ids"][0]
    with patch(
        "backend.services.media_cache._download_remote_media",
        new=AsyncMock(return_value=(None, "", True)),
    ):
        bf = asyncio.run(backfill_recent_remote_media(settings, limit=20))
    assert bf["expired"] == 1
    with get_conn() as conn:
        exp_row = conn.execute("SELECT attachments_json FROM inbox_messages WHERE id = ?", (exp_mid,)).fetchone()
    assert json.loads(exp_row["attachments_json"])[0]["expired"] is True

    # Prune doesn't crash on fresh files
    assert prune_old_media(settings, max_age_days=120, max_total_mb=600) == 0
