"""Phase 3 Automated Test Suite:
- Shopify Contact Form parser (hello@ emails -> extracts real customer name/email/phone)
- Payment Proof detector (FPS / PayMe / attachment + order number)
- Auto-matching customer inquiries to local SQLite Shopify orders
- 1-click Payment Proof Confirmation (marks order PAID + generates confirmation reply)
- Meta / WhatsApp webhook HMAC-SHA256 verification & inbound ingestion
- AI Co-Pilot Scratchpad & Knowledge Base CRUD + RBAC
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import clear_settings_cache, get_settings
from backend.db import get_conn, init_db, upsert_order
from backend.main import app
from backend.services.gmail_service import (
    is_likely_junk_or_automated,
    match_allowed_cs_mailbox,
    purge_non_customer_gmail_threads,
    resolve_real_gmail_sender,
)
from backend.services.inbox_service import (
    detect_payment_proof,
    parse_shopify_contact_form,
    upsert_inbound_message,
)
from backend.services.kb_service import (
    add_style_sample,
    import_style_samples_from_mbox,
    list_style_samples,
    search_relevant_context,
)


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_phase3.db"
    monkeypatch.setenv("GRAINCS_DB", str(db_file))
    monkeypatch.delenv("GRAINCS_SERVER", raising=False)
    monkeypatch.setenv("META_VERIFY_TOKEN", "verify_tok_123")
    monkeypatch.setenv("META_APP_SECRET", "meta_secret_xyz")
    monkeypatch.setenv("YCLOUD_WEBHOOK_SECRET", "ycloud_sec_789")
    monkeypatch.setenv("YCLOUD_WHATSAPP_FROM", "+85260000000")
    monkeypatch.setenv("AI_PROVIDER", "aistudio")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    clear_settings_cache()
    init_db(db_file)
    yield db_file
    clear_settings_cache()


def _seed_unpaid_order(order_id: str = "99001", order_name: str = "#16001") -> None:
    with get_conn() as conn:
        upsert_order(
            conn,
            {
                "shopify_order_id": order_id,
                "order_name": order_name,
                "order_number_int": 16001,
                "pickup_date": "2026-12-15",
                "time_slot": "14:00 - 15:00",
                "fulfillment_method": "pickup",
                "shop_code": "TKS",
                "shop_label": "6.TKS自取",
                "raw_shop": "Taikoo",
                "sku_csv": "C001",
                "item_csv": "Pistachio Cake",
                "qty_csv": "1",
                "item_count": 1,
                "total_units": 1,
                "display_items": "開心果蛋糕 x 1",
                "birthday_plate": "Happy Birthday Amy",
                "customer_note": "",
                "payment_status": "PENDING",
                "fulfillment_status": "unfulfilled",
                "customer_name": "Amy Chan",
                "customer_phone": "+852 9123 4567",
                "customer_email": "amy.chan@example.com",
            },
            [{"sku": "C001", "title_en": "Pistachio Cake", "title_zh": "開心果蛋糕", "quantity": 1}],
        )


def test_shopify_contact_form_parser_and_payment_proof():
    body = (
        "You received a new message from your online store's contact form.\n"
        "Name: Amy Chan\n"
        "Email: amy.chan@example.com\n"
        "Phone Number: 9123 4567\n"
        "Body: Hi, I just sent FPS payment proof for order #16001. Please confirm!"
    )
    parsed = parse_shopify_contact_form(
        "New customer message on Dec 12", body, "mailer@shopify.com"
    )
    assert parsed["is_contact_form"] == "1"
    assert parsed["name"] == "Amy Chan"
    assert parsed["email"] == "amy.chan@example.com"
    assert parsed["phone"] == "+852 9123 4567"
    assert "FPS payment proof" in parsed["clean_body"]
    assert detect_payment_proof("Re: #16001", parsed["clean_body"], []) is True


def test_inbox_thread_order_matching_payment_confirm_and_ai_draft(isolated_db):
    _seed_unpaid_order()
    ing = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_thread_1",
        external_message_id="gm_msg_1",
        sender_name="Shopify",
        sender_address="mailer@shopify.com",
        subject="New customer message",
        body_text=(
            "Name: Amy Chan\n"
            "Email: amy.chan@example.com\n"
            "Phone: 91234567\n"
            "Body: 你好，我已經用轉數快入數 #16001，附上入數紙！"
        ),
        attachments=[{"message_id": "gm_msg_1", "attachment_id": "att_1", "filename": "fps.jpg", "mime_type": "image/jpeg"}],
    )
    assert ing["is_payment_proof"] is True
    assert ing["matched_order_id"] == "99001"

    client = TestClient(app)

    # Thread list & detail include matched PENDING order
    r_list = client.get("/api/inbox/threads?payment_proof_only=true")
    assert r_list.status_code == 200
    assert len(r_list.json()["threads"]) == 1

    tid = ing["thread_id"]
    r_det = client.get(f"/api/inbox/threads/{tid}")
    assert r_det.status_code == 200
    det = r_det.json()
    assert det["thread"]["customer_email"] == "amy.chan@example.com"
    assert det["matched_orders"][0]["order_name"] == "#16001"

    # 1-click Payment Proof Confirmation marks order PAID & generates confirmation reply
    r_conf = client.post(
        f"/api/inbox/threads/{tid}/confirm-payment",
        json={"shopify_order_id": "99001", "sync_to_sheet": False},
    )
    assert r_conf.status_code == 200
    assert r_conf.json()["order"]["payment_status"] == "PAID"
    assert "#16001" in r_conf.json()["confirmation_draft"]

    # Scratchpad draft auto-matches by phone
    r_sp = client.post(
        "/api/inbox/scratchpad-draft",
        json={"customer_text": "你好，想問下星期二太古拎蛋糕係咪已經確認？", "customer_phone": "91234567"},
    )
    assert r_sp.status_code == 200
    assert r_sp.json()["matched_orders"][0]["order_name"] == "#16001"
    assert len(r_sp.json()["draft"]) > 10


def test_meta_and_whatsapp_webhooks_hmac_and_ingest(isolated_db):
    _seed_unpaid_order()
    client = TestClient(app)

    # 1. GET verification challenge
    r_ver = client.get(
        "/webhooks/meta?hub.mode=subscribe&hub.verify_token=verify_tok_123&hub.challenge=CHALLENGE_OK"
    )
    assert r_ver.status_code == 200
    assert r_ver.text == "CHALLENGE_OK"

    r_bad_ver = client.get(
        "/webhooks/meta?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=NO"
    )
    assert r_bad_ver.status_code == 403

    # 2. POST WhatsApp Cloud API inbound message with valid HMAC-SHA256
    wa_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "85291234567", "profile": {"name": "Amy WA"}}],
                            "messages": [
                                {
                                    "id": "wamid.12345",
                                    "from": "85291234567",
                                    "type": "text",
                                    "text": {"body": "Hi, checking my order #16001 please"},
                                }
                            ],
                        }
                    }
                ]
            }
        ],
    }
    raw = json.dumps(wa_payload).encode("utf-8")
    sig = "sha256=" + hmac.new(b"meta_secret_xyz", raw, hashlib.sha256).hexdigest()

    r_bad_sig = client.post("/webhooks/meta", content=raw, headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert r_bad_sig.status_code == 401

    r_ok = client.post("/webhooks/meta", content=raw, headers={"X-Hub-Signature-256": sig})
    assert r_ok.status_code == 200
    assert r_ok.json()["ingested"] == 1

    threads = client.get("/api/inbox/threads?channel=whatsapp").json()["threads"]
    assert len(threads) == 1
    assert threads[0]["customer_phone"] == "+852 9123 4567"
    assert threads[0]["matched_order_id"] == "99001"


def test_kb_and_style_samples_crud_and_rbac(isolated_db):
    client = TestClient(app)

    # Production role blocked from modifying KB
    r_deny = client.put(
        "/api/inbox/kb",
        headers={"X-Dev-Role": "production"},
        json={"category": "FAQ", "title": "Hours", "content_zh": "08:00-20:00"},
    )
    assert r_deny.status_code == 403

    # CS role can create & delete KB entries
    r_add = client.put(
        "/api/inbox/kb",
        headers={"X-Dev-Role": "cs"},
        json={"category": "分店地址", "title": "太古分店", "content_zh": "太古城中心地下"},
    )
    assert r_add.status_code == 200
    eid = r_add.json()["entry"]["id"]

    r_list = client.get("/api/inbox/kb?q=太古")
    assert len(r_list.json()["entries"]) == 1

    r_del = client.delete(f"/api/inbox/kb/{eid}", headers={"X-Dev-Role": "cs"})
    assert r_del.status_code == 200

    # In-store product catalog CSV upload -> searchable by AI Co-Pilot & deletable
    sample_csv = (
        "Category,Name,Product description,Price\n"
        "Pastry,Classic Croissant,25-layer butter croissant made with French butter,HK$25.00\n"
        "Bagel,Plain Bagel,Hand-rolled rye bagel with chewy crust,HK$19.00\n"
    ).encode("utf-8")
    r_cat = client.post(
        "/api/inbox/products/import-catalog",
        headers={"X-Dev-Role": "cs"},
        files={"file": ("bread_catalog.csv", sample_csv, "text/csv")},
    )
    assert r_cat.status_code == 200
    assert r_cat.json()["imported"] == 2
    prods = client.get("/api/inbox/products?q=Croissant").json()["products"]
    assert len(prods) == 1
    assert prods[0]["price_range"] == "HK$25.00"

    # Regression test: exact bread title match MUST beat verbose birthday cake descriptions in AI product retrieval!
    multi_csv = (
        "Category,Name,Product description,Price\n"
        "酥類,杏仁牛角 / Almond Croissant (A.O.P),25層牛角酥加入杏仁醬及杏仁片烘焗,HK$29.00\n"
        + "".join(
            f"蛋糕,生日蛋糕款式{i},星期六預訂生日蛋糕口味多款可選自取或送貨歡迎預訂生日蛋糕,HK$380.00\n"
            for i in range(1, 10)
        )
    ).encode("utf-8")
    assert client.post(
        "/api/inbox/products/import-catalog",
        headers={"X-Dev-Role": "cs"},
        files={"file": ("catalog_rank.csv", multi_csv, "text/csv")},
    ).status_code == 200
    ranked_ctx = search_relevant_context("請問杏仁牛角幾錢？星期六可唔可以預訂生日蛋糕？", channel="whatsapp")
    assert ranked_ctx["products"]
    assert "杏仁牛角" in ranked_ctx["products"][0]["title"]
    assert ranked_ctx["products"][0]["price_range"] == "HK$29.00"

    assert client.delete(
        f"/api/inbox/products/{prods[0]['shopify_product_id']}",
        headers={"X-Dev-Role": "cs"},
    ).status_code == 200


def test_gmail_junk_and_marketing_filter(isolated_db):
    _seed_unpaid_order()

    # 1. Newsletter with List-Unsubscribe -> filtered out
    junk, reason = is_likely_junk_or_automated(
        {"list-unsubscribe": "<mailto:unsub@promo.com>"},
        "deals@promo.com",
        "Weekly Bakery Supply Newsletter",
        "Check out our discounts",
    )
    assert junk is True and reason == "list-unsubscribe"

    # 2. Automated noreply marketing -> filtered out
    junk2, _ = is_likely_junk_or_automated({}, "noreply@saas.io", "Security alert", "New login")
    assert junk2 is True

    # 3. Real Shopify Contact Form (even from mailer@shopify.com with bulk header) -> ALWAYS KEPT!
    junk3, _ = is_likely_junk_or_automated(
        {"precedence": "bulk"},
        "mailer@shopify.com",
        "New customer message",
        "Name: Amy\nEmail: amy@test.com\nBody: Can I order a birthday cake?",
    )
    assert junk3 is False

    # 4. Real customer emailing a Google Workspace Group (Google adds List-ID + Precedence: list!) -> MUST BE KEPT!
    junk4, _ = is_likely_junk_or_automated(
        {
            "list-id": "<cs.bakery.example.com>",
            "list-unsubscribe": "<mailto:cs+unsubscribe@bakery.example.com>",
            "precedence": "list",
        },
        "newcustomer@gmail.com",
        "查詢生日蛋糕預訂",
        "你好，想問下星期六可唔可以訂一個開心果蛋糕？",
        cs_mailboxes=("cs@bakery.example.com", "hello@bakery.example.com"),
    )
    assert junk4 is False

    # 5. Vendor / system receipts routed through Google Group MUST BE FILTERED (even when saying "receipt" / "收據")!
    group_headers = {
        "list-id": "<hello.bakery.example.com>",
        "list-unsubscribe": "<mailto:hello+unsubscribe@bakery.example.com>",
        "precedence": "list",
    }
    # 5a. Apple / iCloud receipt
    j_apple, r_apple = is_likely_junk_or_automated(
        group_headers,
        "no_reply@email.apple.com",
        "Your receipt from Apple",
        "iCloud+ 200GB 收據 Receipt #991234",
        attachments=[{"filename": "receipt.pdf", "mime_type": "application/pdf"}],
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_apple is True and r_apple.startswith("vendor-domain:apple.com")

    # 5b. iCloud system subdomain notification
    j_icloud_sys, _ = is_likely_junk_or_automated(
        group_headers,
        "icloud@insideicloud.icloud.com",
        "Your iCloud storage is almost full",
        "Upgrade your iCloud+ plan",
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_icloud_sys is True

    # 5c. Real customer emailing from personal @icloud.com MUST BE KEPT!
    j_icloud_cust, _ = is_likely_junk_or_automated(
        group_headers,
        "jane.wong@icloud.com",
        "想訂生日蛋糕",
        "你好，請問星期五仲訂唔訂到士多啤梨蛋糕？",
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_icloud_cust is False

    # 5d. Lalamove delivery receipt / notification (even from info@lalamove.com with "收據"!) -> FILTERED
    j_lala, r_lala = is_likely_junk_or_automated(
        group_headers,
        "info@lalamove.com",
        "Lalamove 訂單收據 #44123",
        "您的送貨行程已完成，附上收據。",
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_lala is True and r_lala.startswith("vendor-domain:lalamove.com")

    # 5e. Routine Shopify billing/order/payout email (NOT a contact form!) -> FILTERED
    j_shop_sys, r_shop_sys = is_likely_junk_or_automated(
        group_headers,
        "mailer@shopify.com",
        "Order #16002 placed by Amy",
        "You received a new order #16002. View order in Shopify admin.",
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_shop_sys is True and r_shop_sys.startswith("vendor-domain:shopify.com")

    # 5f. Automated ESP header (Feedback-ID / SendGrid) inside Google Group from unknown vendor -> FILTERED
    j_esp, r_esp = is_likely_junk_or_automated(
        {**group_headers, "feedback-id": "12345:campaign:esp"},
        "hello@randomvendor.io",
        "Monthly partner update",
        "Hello partner, check out our new features.",
        cs_mailboxes=("hello@bakery.example.com",),
    )
    assert j_esp is True and r_esp.startswith("esp-header:")

    # 6. Google Workspace Groups DMARC rewrite ("'Sender' via CS <cs@bakery.example.com>")
    cs_mbs = ("cs@bakery.example.com", "hello@bakery.example.com")
    n_icloud, a_icloud = resolve_real_gmail_sender(
        {
            "from": "\"'iCloud' via CS\" <cs@bakery.example.com>",
            "x-original-sender": "noreply@email.apple.com",
        },
        cs_mbs,
    )
    assert n_icloud == "iCloud" and a_icloud == "noreply@email.apple.com"
    j_g_icloud, _ = is_likely_junk_or_automated(
        group_headers, a_icloud, "[CS] 你的 iCloud 儲存空間已滿", "請升級空間", cs_mailboxes=cs_mbs, sender_name=n_icloud
    )
    assert j_g_icloud is True

    # 6b. Automated store order confirmations & Shopify/Zapier Billing routed via CS -> FILTERED
    for v_name, v_subj in [
        ("'Shopify Billing' via CS", "[CS] Jan 16, 2026 bill for Bakery"),
        ("'Zapier Billing' via CS", "[CS] Your Zapier plan will renew soon"),
        ("'AsiaPay' via CS", "[CS] 信用卡代碼化服務: 安全結帳"),
        ("'WhatsApp for Business' via CS", "[CS] Important updates: WhatsApp usernames rollout"),
        ("'Sample Bakery (Shopify)' via CS", "[CS] Balance paid for order #12716"),
        ("'Sample Bakery' via CS", "[CS] Order #13856 confirmed"),
        ("'Sample Bakery' via CS", "[CS] 訂單 #13652 已確認"),
    ]:
        j_v, _ = is_likely_junk_or_automated(
            group_headers,
            "cs@bakery.example.com",
            v_subj,
            "Automated notification body",
            cs_mailboxes=cs_mbs,
            sender_name=v_name,
        )
        assert j_v is True, f"Expected vendor/automated email to be filtered: {v_name} | {v_subj}"

    # 6c. Real customer REPLIES to order confirmations routed via CS -> REAL EMAIL RECOVERED & KEPT!
    n_cust, a_cust = resolve_real_gmail_sender(
        {
            "from": "\"'Alex Chan' via CS\" <cs@bakery.example.com>",
            "x-original-sender": "alex.chan@yahoo.com",
            "reply-to": "alex.chan@yahoo.com",
        },
        cs_mbs,
    )
    assert n_cust == "Alex Chan" and a_cust == "alex.chan@yahoo.com"
    for c_subj in [
        "[CS] Re: Order #13946 confirmed",
        "[CS] 回覆︰訂單 #13322 已確認",
        "Re: [Hello] Request receipt",
    ]:
        j_c, reason_c = is_likely_junk_or_automated(
            group_headers,
            a_cust,
            c_subj,
            "Hi, can I change pickup time to 3pm?",
            cs_mailboxes=cs_mbs,
            sender_name=n_cust,
        )
        assert j_c is False, f"Real customer reply falsely dropped ({reason_c}): {c_subj}"

    # 6d. Fallback email embedded inside Google Groups via-name ("'bob@yahoo.com' via CS")
    n_emb, a_emb = resolve_real_gmail_sender(
        {"from": "\"'bob@yahoo.com' via CS\" <cs@bakery.example.com>"},
        cs_mbs,
    )
    assert a_emb == "bob@yahoo.com"


def test_gmail_purge_and_dismiss_block_sender(isolated_db):
    client = TestClient(app)

    # Seed 1 real customer thread, 2 vendor threads (Apple + Lalamove), and 1 custom vendor thread
    t_real = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_real_1",
        external_message_id="gm_real_m1",
        sender_name="Jane Wong",
        sender_address="jane.wong@icloud.com",
        subject="查詢訂購蛋糕",
        body_text="你好，請問星期日可唔可以訂蛋糕？",
    )
    upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_lala_1",
        external_message_id="gm_lala_m1",
        sender_name="Lalamove",
        sender_address="info@lalamove.com",
        subject="Lalamove 訂單收據",
        body_text="您的送貨行程已完成。",
    )
    upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_apple_1",
        external_message_id="gm_apple_m1",
        sender_name="Apple",
        sender_address="no_reply@email.apple.com",
        subject="Your receipt from Apple",
        body_text="iCloud+ 200GB Receipt",
    )
    t_custom1 = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_vendor_1",
        external_message_id="gm_vendor_m1",
        sender_name="Promo Vendor",
        sender_address="sales@noisyvendor.io",
        subject="Packaging supply quote",
        body_text="Hi, we sell boxes.",
    )
    upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_vendor_2",
        external_message_id="gm_vendor_m2",
        sender_name="Promo Vendor",
        sender_address="team@noisyvendor.io",
        subject="Follow up on boxes",
        body_text="Just checking in.",
    )

    # 1. Purge cleans Apple + Lalamove automatically while preserving real customer & unknown sender
    r_clean = client.post("/api/inbox/gmail/cleanup")
    assert r_clean.status_code == 200
    assert r_clean.json()["purged"] == 2

    remaining_ids = {t["id"] for t in client.get("/api/inbox/threads").json()["threads"]}
    assert t_real["thread_id"] in remaining_ids
    assert t_custom1["thread_id"] in remaining_ids
    assert len(remaining_ids) == 3

    # 2. CS clicks "非客人 -> 移除並封鎖" on sales@noisyvendor.io -> blocks @noisyvendor.io and removes BOTH threads
    r_dis = client.post(
        f"/api/inbox/threads/{t_custom1['thread_id']}/dismiss",
        json={"block_scope": "domain"},
    )
    assert r_dis.status_code == 200
    assert r_dis.json()["blocked_pattern"] == "@noisyvendor.io"
    assert r_dis.json()["removed_threads"] == 2

    # Future email from noisyvendor.io is automatically filtered out
    j_blocked, r_blocked = is_likely_junk_or_automated(
        {},
        "another@noisyvendor.io",
        "New catalog",
        "Please see our catalog.",
    )
    assert j_blocked is True and r_blocked == "blocked-sender:@noisyvendor.io"

    # 3. Attempting domain-block on a consumer Gmail/iCloud sender safely falls back to exact email only!
    t_spam_gmail = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_spam_1",
        external_message_id="gm_spam_m1",
        sender_name="Cold SEO",
        sender_address="coldseo123@gmail.com",
        subject="Hello",
        body_text="Need website help?",
    )
    r_dis_gmail = client.post(
        f"/api/inbox/threads/{t_spam_gmail['thread_id']}/dismiss",
        json={"block_scope": "domain"},
    )
    assert r_dis_gmail.status_code == 200
    assert r_dis_gmail.json()["blocked_pattern"] == "coldseo123@gmail.com"
    assert r_dis_gmail.json()["blocked_type"] == "email"

    # Only the real customer thread remains
    final_threads = client.get("/api/inbox/threads").json()["threads"]
    assert len(final_threads) == 1
    assert final_threads[0]["id"] == t_real["thread_id"]


def test_inbox_chronological_sort_and_out_of_order_ingest(isolated_db):
    client = TestClient(app)

    # Ingest newer message first, then older message in the same thread -> last_message_at stays newest!
    t_multi = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_multi_1",
        external_message_id="gm_m_new",
        sender_name="Customer A",
        sender_address="a@example.com",
        subject="Cake order",
        body_text="Latest follow-up on Dec 18",
        created_at="2026-12-18T03:00:00+00:00",
    )
    upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_multi_1",
        external_message_id="gm_m_old",
        sender_name="Customer A",
        sender_address="a@example.com",
        subject="Cake order",
        body_text="Initial question on Dec 10",
        created_at="2026-12-10T03:00:00+00:00",
    )
    t_older = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_old_1",
        external_message_id="gm_old_m1",
        sender_name="Customer B",
        sender_address="b@example.com",
        subject="Earlier inquiry",
        body_text="Question from Dec 12",
        created_at="2026-12-12T03:00:00+00:00",
    )

    # Thread detail shows messages in chronological order (Dec 10 before Dec 18)
    det = client.get(f"/api/inbox/threads/{t_multi['thread_id']}").json()
    assert det["thread"]["last_message_at"] == "2026-12-18T03:00:00+00:00"
    assert "Latest follow-up" in det["thread"]["last_message_preview"]
    assert [m["external_message_id"] for m in det["messages"]] == ["gm_m_old", "gm_m_new"]

    # sort=desc -> newest first (Dec 18, then Dec 12)
    desc_ids = [t["id"] for t in client.get("/api/inbox/threads?sort=desc").json()["threads"]]
    assert desc_ids == [t_multi["thread_id"], t_older["thread_id"]]

    # sort=asc -> oldest first / ascending by date (Dec 12, then Dec 18)
    asc_ids = [t["id"] for t in client.get("/api/inbox/threads?sort=asc").json()["threads"]]
    assert asc_ids == [t_older["thread_id"], t_multi["thread_id"]]

    # Threads older than 90 days (3 months) automatically move from 'open' (未回覆) to 'resolved' (已解決)
    t_stale = upsert_inbound_message(
        channel="gmail",
        external_thread_id="gm_stale_1",
        external_message_id="gm_stale_m1",
        sender_name="Old Customer",
        sender_address="old@example.com",
        subject="Old inquiry",
        body_text="Question from 6 months ago",
        created_at="2026-06-01T03:00:00+00:00",
    )
    open_ids = [t["id"] for t in client.get("/api/inbox/threads?status=open").json()["threads"]]
    resolved_ids = [t["id"] for t in client.get("/api/inbox/threads?status=resolved").json()["threads"]]
    assert t_stale["thread_id"] not in open_ids
    assert t_stale["thread_id"] in resolved_ids
    assert t_multi["thread_id"] in open_ids


def test_google_groups_mbox_baseline_importer(isolated_db):
    # Use domain matching company.toml / company.example.toml users
    s = get_settings()
    staff_email = next(iter(s.users.keys()), "cs@example.com")
    dom = staff_email.split("@")[1]
    sample_mbox = (
        f"From customer@gmail.com Sat Dec 12 10:00:00 2026\n"
        f"From: Customer <customer@gmail.com>\n"
        f"To: cs@{dom}\n"
        f"Subject: Cake Inquiry\n\n"
        f"Hi, can I order a pistachio cake for Sunday?\n\n"
        f"From {staff_email} Sat Dec 12 10:05:00 2026\n"
        f"From: CS Staff <{staff_email}>\n"
        f"To: Customer <customer@gmail.com>\n"
        f"Cc: cs@{dom}\n"
        f"Subject: Re: Cake Inquiry\n"
        f"Content-Type: text/plain; charset=utf-8\n\n"
        f"您好！多謝查詢，開心果蛋糕可提前兩日於網站預訂，並可選擇五間分店自取。\n\n"
        f"> On Sat, Dec 12, 2026 Customer wrote:\n"
        f"> Hi, can I order a pistachio cake?\n\n"
        f"From {staff_email} Sat Dec 12 11:00:00 2026\n"
        f"From: CS Staff <{staff_email}>\n"
        f"To: manager@{dom}\n"
        f"Subject: Internal chat\n\n"
        f"This internal staff-to-staff message should be skipped completely.\n"
    ).encode("utf-8")

    res = import_style_samples_from_mbox(sample_mbox, s, max_samples=10)
    assert res["scanned"] == 3
    assert res["imported"] == 1
    samples = list_style_samples()
    assert len(samples) == 1
    assert "開心果蛋糕可提前兩日" in samples[0]["staff_reply"]
    assert "Customer wrote" not in samples[0]["staff_reply"]


def test_gmail_personal_email_privacy_isolation(isolated_db):
    allowed = ("cs@bakery.example.com", "hello@bakery.example.com")

    # Personal email directly to owner -> MUST return empty string (HARD DROPPED!)
    assert match_allowed_cs_mailbox(
        {"from": "vendor@other.com", "to": "owner@bakery.example.com"},
        allowed,
    ) == ""

    # Real CS group email -> allowed and tagged
    assert match_allowed_cs_mailbox(
        {"from": "customer@gmail.com", "to": "cs@bakery.example.com"},
        allowed,
    ) == "cs@"
    assert match_allowed_cs_mailbox(
        {"from": "customer@gmail.com", "list-id": "<hello.bakery.example.com>"},
        allowed,
    ) == "hello@"

    # Attachment proxy refuses any Gmail message_id not already in synced CS inbox_messages
    client = TestClient(app)
    r_att = client.get("/api/inbox/attachments/private_personal_msg_999/att_secret")
    assert r_att.status_code == 403

    # Non-admin CS staff cannot disconnect or switch the Gmail OAuth account
    r_disc = client.post("/api/inbox/gmail/disconnect", headers={"X-Dev-Role": "cs"})
    assert r_disc.status_code == 403


def test_ycloud_coexistence_webhook_echo_history_and_continuous_learning(isolated_db):
    _seed_unpaid_order()
    client = TestClient(app)

    def _sign_ycloud(body_bytes: bytes) -> str:
        ts = str(int(time.time()))
        sig = hmac.new(b"ycloud_sec_789", f"{ts}.".encode("utf-8") + body_bytes, hashlib.sha256).hexdigest()
        return f"t={ts},s={sig}"

    # 1. Invalid signature -> 401
    inbound_payload = {
        "id": "evt_1",
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "id": "ym_1",
            "wamid": "wamid.yc.1",
            "from": "+85291234567",
            "to": "+85260000000",
            "customerProfile": {"name": "Amy HK"},
            "type": "image",
            "image": {
                "link": "https://cdn.example.com/fps_slip.jpg",
                "mime_type": "image/jpeg",
                "caption": "已用轉數快入數 #16001，麻煩確認！",
            },
        },
    }
    raw1 = json.dumps(inbound_payload).encode("utf-8")
    assert client.post("/webhooks/ycloud", content=raw1, headers={"YCloud-Signature": "t=1,s=bad"}).status_code == 401

    # 2. Valid inbound payment proof -> auto-tagged payment proof & matched to #16001
    r1 = client.post("/webhooks/ycloud", content=raw1, headers={"YCloud-Signature": _sign_ycloud(raw1)})
    assert r1.status_code == 200
    assert r1.json()["ingested"] == 1

    threads = client.get("/api/inbox/threads?channel=whatsapp").json()["threads"]
    assert len(threads) == 1
    tid = threads[0]["id"]
    assert threads[0]["is_payment_proof"] is True
    assert threads[0]["matched_order_id"] == "99001"

    # 3. Phone-app reply echo (whatsapp.smb.message.echoes) syncs 2-way into the same thread!
    echo_payload = {
        "id": "evt_2",
        "type": "whatsapp.smb.message.echoes",
        "whatsappMessage": {
            "id": "ym_echo_1",
            "wamid": "wamid.yc.echo1",
            "from": "+85260000000",
            "to": "+85291234567",
            "type": "text",
            "text": {"body": "收到喇多謝你！已經幫你確認好訂單 #16001 啦！"},
        },
    }
    raw2 = json.dumps(echo_payload).encode("utf-8")
    r2 = client.post("/webhooks/ycloud", content=raw2, headers={"YCloud-Signature": _sign_ycloud(raw2)})
    assert r2.status_code == 200
    assert r2.json()["echoes"] == 1

    det = client.get(f"/api/inbox/threads/{tid}").json()
    assert len(det["messages"]) == 2
    assert det["messages"][1]["direction"] == "out"
    assert det["messages"][1]["sender_name"] == "WhatsApp 手機 App"

    # 4. 6-month onboarding history backfill automatically learns real staff WhatsApp replies!
    hist_payload = {
        "id": "evt_3",
        "type": "whatsapp.smb.history",
        "whatsappSmbHistory": {
            "threads": [
                {
                    "id": "+85298887777",
                    "messages": [
                        {
                            "id": "hist_out_1",
                            "from": "+85260000000",
                            "to": "+85298887777",
                            "type": "text",
                            "text": {"body": "您好！多謝查詢，我們所有手工酸種麵包均每日新鮮焗製，歡迎提前兩日預訂。"},
                        }
                    ],
                }
            ]
        },
    }
    raw3 = json.dumps(hist_payload).encode("utf-8")
    r3 = client.post("/webhooks/ycloud", content=raw3, headers={"YCloud-Signature": _sign_ycloud(raw3)})
    assert r3.status_code == 200
    assert r3.json()["history_learned"] == 1

    # 5. Continuous learning checkbox saves approved CS reply to shared style_samples
    r_rep = client.post(
        f"/api/inbox/threads/{tid}/reply",
        json={
            "body_text": "您好！我們已核對您的轉數快入數紀錄，訂單 #16001 已正式確認，屆時太古分店見！",
            "record_only": True,
            "save_as_style_sample": True,
        },
    )
    assert r_rep.status_code == 200
    assert len(list_style_samples()) >= 2

    # 6. History message without profile name MUST NOT overwrite existing human contact name ('Amy HK')
    hist_no_name = {
        "id": "evt_4",
        "type": "whatsapp.smb.history",
        "whatsappInboundMessage": {
            "id": "hist_in_old_1",
            "from": "+85291234567",
            "to": "+85260000000",
            "sendTime": "2026-10-01T08:00:00.000Z",
            "type": "text",
            "text": {"body": "Old message from October"},
        },
    }
    raw4 = json.dumps(hist_no_name).encode("utf-8")
    r4 = client.post("/webhooks/ycloud", content=raw4, headers={"YCloud-Signature": _sign_ycloud(raw4)})
    assert r4.status_code == 200
    th_after = client.get(f"/api/inbox/threads/{tid}").json()["thread"]
    assert th_after["customer_name"] == "Amy HK"

    # 7. Sync WhatsApp contacts backfills phone-only threads from Shopify orders DB
    upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85291234567_alt",
        external_message_id="wa_alt_1",
        sender_name="+852 9123 4567",
        sender_address="+85291234567",
        customer_phone="+852 9123 4567",
        customer_handle="+85291234567",
        body_text="Checking cake",
    )
    r_sync_c = client.post("/api/inbox/whatsapp/sync-contacts")
    assert r_sync_c.status_code == 200
    assert r_sync_c.json()["status"] == "ok"

    # 8. Phone vCard (.vcf) contact import renames existing WhatsApp chats & auto-names future chats!
    t_phone_only = upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85261112222",
        external_message_id="wa_po_1",
        sender_name="+852 6111 2222",
        sender_address="+85261112222",
        customer_phone="+852 6111 2222",
        customer_handle="+85261112222",
        body_text="Hi, order inquiry",
    )
    sample_vcf = (
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "FN:(Cafe) Demo Contact\r\n"
        "item1.TEL;type=CELL:+852 6111 2222\r\n"
        "EMAIL;type=INTERNET:demo.contact@example.com\r\n"
        "END:VCARD\r\n"
        "BEGIN:VCARD\r\n"
        "VERSION:3.0\r\n"
        "FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=E9=99=B3=E5=A4=A7=E6=96=87\r\n"
        "TEL:9222 3333\r\n"
        "END:VCARD\r\n"
    ).encode("utf-8")
    r_imp = client.post(
        "/api/inbox/whatsapp/import-contacts",
        files={"file": ("contacts.vcf", sample_vcf, "text/vcard")},
    )
    assert r_imp.status_code == 200
    imp_json = r_imp.json()
    assert imp_json["contacts_imported"] == 2
    assert imp_json["threads_updated"] >= 1

    det_renamed = client.get(f"/api/inbox/threads/{t_phone_only['thread_id']}").json()["thread"]
    assert det_renamed["customer_name"] == "(Cafe) Demo Contact"
    assert det_renamed["customer_email"] == "demo.contact@example.com"

    # Future inbound message from Chinese phone contact automatically gets their phone-book name!
    t_future = upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85292223333",
        external_message_id="wa_fut_1",
        sender_name="+852 9222 3333",
        sender_address="+85292223333",
        customer_phone="+852 9222 3333",
        customer_handle="+85292223333",
        body_text="想訂麵包",
    )
    det_fut = client.get(f"/api/inbox/threads/{t_future['thread_id']}").json()["thread"]
    assert det_fut["customer_name"] == "陳大文"

    # 9. Channel-separated AI style learning (WhatsApp vs Gmail) — MUST exclude internal shop/staff chats!
    t_internal = upsert_inbound_message(
        channel="whatsapp",
        external_thread_id="wa_85269990000",
        external_message_id="wa_int_in_1",
        sender_name="WC 分店同事",
        sender_address="+85269990000",
        customer_phone="+852 6999 0000",
        customer_handle="+85269990000",
        body_text="個客話要改時間，報表未齊",
    )
    client.post(
        f"/api/inbox/threads/{t_internal['thread_id']}/reply",
        json={
            "body_text": "會計話你哋照喺備用金扣就OK，下次唔好接🙏🏻",
            "record_only": True,
        },
    )

    add_style_sample(
        channel="gmail",
        customer_snippet="Corporate bulk inquiry",
        staff_reply="Dear Customer, Thank you for your email inquiry. Best regards, CS Team.",
        staff_name="CS Email",
        language="en",
    )
    r_learn_wa = client.post("/api/inbox/whatsapp/learn-style?reset_existing=true")
    assert r_learn_wa.status_code == 200
    assert r_learn_wa.json()["learned"] >= 1
    assert r_learn_wa.json()["skipped_internal"] >= 1

    wa_samples = list_style_samples(channel="whatsapp")
    assert wa_samples
    assert all("備用金" not in s["staff_reply"] and "下次唔好" not in s["staff_reply"] for s in wa_samples)

    wa_ctx = search_relevant_context("訂單確認", channel="whatsapp")
    gm_ctx = search_relevant_context("Corporate bulk inquiry", channel="gmail")
    assert wa_ctx["style_samples"]
    assert all(s["channel"] == "whatsapp" for s in wa_ctx["style_samples"])
    assert gm_ctx["style_samples"]
    assert all(s["channel"] in {"gmail", "google_groups_mbox"} for s in gm_ctx["style_samples"])

    # Pre-draft prepares a draft on open unanswered threads without auto-sending
    r_pre = client.post("/api/inbox/threads/pre-draft?channel=whatsapp")
    assert r_pre.status_code == 200
    assert r_pre.json()["drafted"] >= 1
    det_drafted = client.get(f"/api/inbox/threads/{t_future['thread_id']}").json()["thread"]
    assert len(det_drafted.get("ai_draft") or "") > 10


def test_meta_ig_fb_echo_profile_enrichment_and_history_sync(isolated_db, monkeypatch):
    """Verify Meta IG/FB webhook echoes, sender profile enrichment, and 1-click history sync."""
    import asyncio
    from backend.config import get_settings
    from backend.services import meta_service

    client = TestClient(app)
    meta_service._PROFILE_CACHE.clear()

    # 1. Inbound IG DM + staff echo from IG mobile app
    ig_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "ig_page_1",
                "messaging": [
                    {
                        "sender": {"id": "ig_user_7788"},
                        "recipient": {"id": "ig_page_1"},
                        "timestamp": 1766050000000,
                        "message": {"mid": "m_ig_in_1", "text": "請問星期六有冇開心果蛋糕現貨？"},
                    },
                    {
                        "sender": {"id": "ig_page_1"},
                        "recipient": {"id": "ig_user_7788"},
                        "timestamp": 1766050120000,
                        "message": {"mid": "m_ig_echo_1", "is_echo": True, "text": "你好！蛋糕要提早預訂呀😊"},
                    },
                ],
            }
        ],
    }
    res = meta_service.ingest_meta_webhook_payload(ig_payload)
    assert res["ingested"] == 1
    assert res["echoes"] == 1
    assert len(res["live_thread_ids"]) == 1

    tid = res["live_thread_ids"][0]
    det = client.get(f"/api/inbox/threads/{tid}").json()
    assert det["thread"]["channel"] == "instagram"
    assert det["thread"]["status"] == "pending"  # Echo moved thread out of unanswered 'open'
    assert [m["direction"] for m in det["messages"]] == ["in", "out"]

    # 2. Profile enrichment replaces generic 'IG 客人 7788' with real name & @username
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

        async def get(self, url: str, params=None, timeout=None):
            if url.endswith("/ig_user_7788"):
                return FakeResp(200, {"name": "Chloe Chan", "username": "chloe_hk"})
            if url.endswith("/me"):
                return FakeResp(
                    200,
                    {
                        "id": "page_999",
                        "name": "Demo Bakery",
                        "instagram_business_account": {"id": "ig_page_1", "username": "demo_bakery"},
                    },
                )
            if "/conversations" in url and (params or {}).get("platform") == "messenger":
                return FakeResp(
                    200,
                    {
                        "data": [
                            {
                                "id": "conv_fb_1",
                                "participants": {
                                    "data": [
                                        {"id": "page_999", "name": "Demo Bakery"},
                                        {"id": "fb_user_4455", "name": "David Wong"},
                                    ]
                                },
                                "messages": {
                                    "data": [
                                        {
                                            "id": "m_fb_1",
                                            "message": "想問聽日有冇牛角包？",
                                            "from": {"id": "fb_user_4455", "name": "David Wong"},
                                            "created_time": "2026-12-18T08:00:00+0000",
                                        }
                                    ]
                                },
                            }
                        ]
                    },
                )
            if "/conversations" in url and (params or {}).get("platform") == "instagram":
                return FakeResp(200, {"data": []})
            return FakeResp(404, {})

    monkeypatch.setattr(meta_service.httpx, "AsyncClient", FakeAsyncClient)
    base_s = get_settings()
    fake_s = base_s.__class__(**{**base_s.__dict__, "meta_page_access_token": "fake-meta-token"})
    updated = asyncio.run(meta_service.enrich_meta_thread_names(fake_s, res["sender_lookups"]))
    assert updated == 1
    det2 = client.get(f"/api/inbox/threads/{tid}").json()
    assert det2["thread"]["customer_name"] == "Chloe Chan (@chloe_hk)"

    # 3. 1-click Meta historical sync pulls Messenger conversations with real participant names
    sync_res = asyncio.run(meta_service.sync_meta_conversations(fake_s, limit_per_platform=10))
    assert sync_res["status"] == "ok"
    assert sync_res["messenger_threads"] == 1
    assert sync_res["messages_synced"] == 1

    fb_threads = client.get("/api/inbox/threads?channel=messenger&status=all").json()["threads"]
    assert len(fb_threads) == 1
    assert fb_threads[0]["customer_name"] == "David Wong"

    # 4. Graph API v22–v27 Instagram entry[].changes[] webhook format (also used by Meta Test button)
    ig_changes_payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "0",
                "time": 1766051000,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "sender": {"id": "12334"},
                            "recipient": {"id": "23245"},
                            "timestamp": "1766051000",
                            "message": {"mid": "m_changes_v27_1", "text": "Hello from IG changes format"},
                        },
                    }
                ],
            }
        ],
    }
    res_ch = meta_service.ingest_meta_webhook_payload(ig_changes_payload)
    assert res_ch["ingested"] == 1
    ig_all = client.get("/api/inbox/threads?channel=instagram&status=all").json()["threads"]
    assert any("Hello from IG changes format" in t["last_message_preview"] for t in ig_all)

