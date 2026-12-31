"""Phase 3 Core Inbox Service:
- SQLite omnichannel thread & message persistence (Gmail, WhatsApp, IG DM, FB Messenger)
- Shopify contact form parser (extracts real customer Name/Email/Phone from hello@ form emails)
- Payment Proof detector (FPS / PayMe / bank slip / screenshot detection)
- Sub-ms customer-to-Shopify-order auto-matcher (by #order, email, or HK +852 phone)
"""

from __future__ import annotations

import csv
import io
import json
import quopri
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.db import get_conn, log_audit, utc_now_iso
from backend.services.zapiet_parser import normalize_hk_phone

PAYMENT_PROOF_KEYWORDS = (
    "payment proof",
    "bank slip",
    "bank transfer",
    "transfer receipt",
    "fps receipt",
    "payme",
    "fps",
    "轉數快",
    "入數",
    "過數",
    "付款證明",
    "入數紙",
    "入數收據",
    "轉帳收據",
    "轉賬收據",
    "銀行轉帳",
    "銀行轉賬",
    "已付款",
    "已轉帳",
    "已轉賬",
    "已過數",
)

CONSUMER_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.com.hk",
        "yahoo.com.tw",
        "hotmail.com",
        "hotmail.com.hk",
        "outlook.com",
        "live.com",
        "live.hk",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "qq.com",
        "163.com",
        "126.com",
        "proton.me",
        "protonmail.com",
        "hkbn.net",
        "netvigator.com",
        "biznetvigator.com",
    }
)


def parse_shopify_contact_form(subject: str, body: str, sender_email: str) -> dict[str, str]:
    """Detect & parse Shopify storefront Contact Us emails forwarded to hello@.

    Requires genuine contact-form subject/body structure — NEVER treats routine
    Shopify billing, payout, order-confirmation, or platform emails as contact forms.
    """
    subj_low = (subject or "").lower()
    body_str = body or ""
    body_low = body_str.lower()

    has_contact_subject = any(
        tok in subj_low or tok in (subject or "")
        for tok in (
            "new customer message",
            "顧客的新訊息",
            "online store's contact form",
            "聯絡表單",
        )
    )
    has_contact_banner = (
        "online store's contact form" in body_low
        or "網上商店的聯絡表單" in body_str
        or "contact form submission" in body_low
    )

    # Match common Shopify contact email fields (EN & ZH)
    m_email = re.search(r"(?:^|\n)\s*(?:Email|電郵|電子郵件)\s*[:：]\s*([^\s<>]+@[^\s<>]+)", body_str, re.I)
    m_name = re.search(r"(?:^|\n)\s*(?:Name|姓名|名字)\s*[:：]\s*(.+)", body_str, re.I)
    m_phone = re.search(r"(?:^|\n)\s*(?:Phone(?:\s*Number)?|電話|聯絡電話)\s*[:：]\s*(.+)", body_str, re.I)
    m_body = re.search(r"(?:^|\n)\s*(?:Body|Message|Comment|內容|訊息|查詢內容)\s*[:：]\s*([\s\S]+)", body_str, re.I)

    cust_email = m_email.group(1).strip().lower() if m_email else ""
    has_structured_fields = bool(
        m_email
        and m_body
        and not any(tok in cust_email for tok in ("noreply", "no-reply", "shopify.com"))
    )

    if not (has_contact_subject or has_contact_banner or has_structured_fields):
        return {
            "is_contact_form": "",
            "name": "",
            "email": "",
            "phone": "",
            "clean_body": body_str.strip(),
        }

    cust_name = m_name.group(1).strip() if m_name else ""
    cust_phone = normalize_hk_phone(m_phone.group(1).strip()) if m_phone else ""
    clean_body = m_body.group(1).strip() if m_body else body_str.strip()

    return {
        "is_contact_form": "1",
        "name": cust_name,
        "email": cust_email,
        "phone": cust_phone,
        "clean_body": clean_body,
    }


def detect_payment_proof(subject: str, body: str, attachments: list[dict[str, Any]] | None = None) -> bool:
    """Detect whether an inbound message is likely a customer payment proof (FPS / PayMe / bank slip).

    Deliberately avoids triggering on bare 'receipt' / '收據' without an attachment + order/payment
    context, so automated vendor invoices/receipts (Apple, iCloud, Lalamove, etc.) aren't misflagged.
    """
    haystack = f"{subject or ''} {body or ''}".lower()
    atts = attachments or []
    has_visual_att = any(
        str(a.get("mime_type") or "").startswith("image/")
        or str(a.get("mime_type") or "") == "application/pdf"
        or str(a.get("filename") or "").lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"))
        for a in atts
    )

    if any(kw in haystack for kw in PAYMENT_PROOF_KEYWORDS):
        return True
    if has_visual_att and re.search(r"#\d{4,6}\b|order\s*#?\d{4,6}|訂單|receipt|收據|入數|付款", haystack, re.I):
        return True
    return False


def _extract_order_numbers(text: str) -> list[str]:
    found = re.findall(r"#(\d{4,6})\b", text or "")
    if not found:
        found = re.findall(r"(?:order|訂單)\s*#?\s*(\d{4,6})\b", text or "", re.I)
    return list(dict.fromkeys(found))


def find_matching_orders(
    *,
    customer_email: str = "",
    customer_phone: str = "",
    text: str = "",
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Fast local SQLite lookup matching a customer's inquiry to their live Shopify orders."""
    order_nums = _extract_order_numbers(text)
    clean_email = (customer_email or "").strip().lower()
    digits = re.sub(r"\D", "", customer_phone or "")
    phone_tail = digits[-8:] if len(digits) >= 8 else ""

    matched_ids: list[str] = []
    with get_conn() as conn:
        if order_nums:
            for num in order_nums[:4]:
                rows = conn.execute(
                    "SELECT shopify_order_id FROM orders WHERE order_name = ? OR order_number_int = ? LIMIT 3",
                    (f"#{num}", int(num)),
                ).fetchall()
                for r in rows:
                    if r["shopify_order_id"] not in matched_ids:
                        matched_ids.append(r["shopify_order_id"])

        if clean_email:
            rows = conn.execute(
                "SELECT shopify_order_id FROM orders WHERE LOWER(customer_email) = ? ORDER BY order_number_int DESC LIMIT ?",
                (clean_email, limit),
            ).fetchall()
            for r in rows:
                if r["shopify_order_id"] not in matched_ids:
                    matched_ids.append(r["shopify_order_id"])

        if phone_tail:
            rows = conn.execute(
                """
                SELECT shopify_order_id FROM orders
                WHERE REPLACE(REPLACE(customer_phone, ' ', ''), '-', '') LIKE ?
                ORDER BY order_number_int DESC LIMIT ?
                """,
                (f"%{phone_tail}", limit),
            ).fetchall()
            for r in rows:
                if r["shopify_order_id"] not in matched_ids:
                    matched_ids.append(r["shopify_order_id"])

        if not matched_ids:
            return []

        placeholders = ",".join("?" for _ in matched_ids[:limit])
        rows = conn.execute(
            f"""
            SELECT shopify_order_id, order_name, pickup_date, time_slot, fulfillment_method,
                   shop_code, shop_label, display_items, total_units, birthday_plate,
                   payment_status, fulfillment_status, kitchen_checked, customer_name,
                   customer_phone, customer_email, customer_note, internal_note, is_large_order
            FROM orders
            WHERE shopify_order_id IN ({placeholders})
            ORDER BY CASE WHEN UPPER(payment_status) = 'PENDING' THEN 0 ELSE 1 END,
                     order_number_int DESC
            """,
            matched_ids[:limit],
        ).fetchall()
    return [dict(r) for r in rows]


def _is_phone_like_name(val: str) -> bool:
    """Return True if a display name is empty or just a raw phone number like '+852 9061 2556'."""
    s = (val or "").strip()
    if not s:
        return True
    stripped = re.sub(r"[\s+\-()]", "", s)
    return stripped.isdigit() and len(stripped) >= 6


def _normalize_contact_phone_digits(raw: str) -> tuple[str, str]:
    """Return (canonical_digits, tail_8_digits) for matching HK & international phone numbers."""
    digits = re.sub(r"\D", "", raw or "")
    if not digits or len(digits) < 7:
        return "", ""
    # Strip common international 00 prefix (e.g. 00852...)
    if digits.startswith("00") and len(digits) > 10:
        digits = digits[2:]
    if len(digits) == 8 and digits[0] in {"2", "3", "4", "5", "6", "7", "8", "9"}:
        digits = "852" + digits
    tail = digits[-8:] if len(digits) >= 8 else digits
    return digits, tail


def lookup_saved_contact(phone: str) -> dict[str, str] | None:
    """Look up a phone number in locally imported phone contacts (`inbox_contacts`)."""
    digits, tail = _normalize_contact_phone_digits(phone)
    if not digits:
        return None
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT display_name, email FROM inbox_contacts WHERE phone_digits = ? LIMIT 1",
                (digits,),
            ).fetchone()
            if not row and tail:
                row = conn.execute(
                    "SELECT display_name, email FROM inbox_contacts WHERE phone_tail = ? LIMIT 1",
                    (tail,),
                ).fetchone()
        if row and str(row["display_name"] or "").strip():
            return {
                "display_name": str(row["display_name"]).strip(),
                "email": str(row["email"] or "").strip().lower(),
            }
    except Exception:
        return None
    return None


def _decode_vcard_value(params_upper: str, raw_val: str) -> str:
    val = raw_val.strip()
    if "QUOTED-PRINTABLE" in params_upper:
        try:
            val = quopri.decodestring(val.encode("utf-8", errors="ignore")).decode("utf-8", errors="replace")
        except Exception:
            pass
    # Unescape RFC 6350 backslash escapes (\, \; \\ \n)
    val = val.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
    return re.sub(r"\s+", " ", val).strip()


def parse_contacts_file(content: bytes, filename: str = "") -> list[dict[str, str]]:
    """Parse phone contacts from iPhone/iCloud/Android vCard (.vcf) or Google Contacts (.csv).
    Returns list of dicts: {phone_digits, phone_tail, display_name, email}.
    """
    text = content.decode("utf-8-sig", errors="replace")
    fname_low = (filename or "").lower()
    out: list[dict[str, str]] = []

    if "BEGIN:VCARD" in text.upper() or fname_low.endswith((".vcf", ".vcard")):
        # Handle quoted-printable soft line breaks before standard RFC line unfolding
        unfolded = re.sub(r"=\r?\n", "", text)
        unfolded = re.sub(r"\r?\n[ \t]", "", unfolded)
        blocks = re.findall(r"BEGIN:VCARD([\s\S]*?)END:VCARD", unfolded, flags=re.I)

        for block in blocks:
            fn = ""
            n_fallback = ""
            org_fallback = ""
            phones: list[str] = []
            email_val = ""

            for raw_line in block.splitlines():
                line = raw_line.strip()
                if not line or ":" not in line:
                    continue
                prop_part, val_part = line.split(":", 1)
                # Strip Apple vCard grouping prefix like "item1.TEL" -> "TEL"
                prop_clean = prop_part.split(".", 1)[1] if "." in prop_part.split(";", 1)[0] else prop_part
                prop_upper = prop_clean.upper()
                prop_name = prop_upper.split(";", 1)[0].strip()

                if prop_name == "FN":
                    cand = _decode_vcard_value(prop_upper, val_part)
                    if cand:
                        fn = cand
                elif prop_name == "N":
                    parts = [_decode_vcard_value(prop_upper, p) for p in val_part.split(";")]
                    # N:Last;First;Middle;Prefix;Suffix
                    last_p = parts[0] if len(parts) > 0 else ""
                    first_p = parts[1] if len(parts) > 1 else ""
                    joined = " ".join(p for p in (first_p, last_p) if p).strip()
                    if joined:
                        n_fallback = joined
                elif prop_name == "ORG":
                    org_parts = [_decode_vcard_value(prop_upper, p) for p in val_part.split(";") if p.strip()]
                    if org_parts:
                        org_fallback = " ".join(org_parts).strip()
                elif prop_name == "TEL":
                    tel_val = re.sub(r"^tel:", "", val_part.strip(), flags=re.I)
                    if tel_val:
                        phones.append(tel_val)
                elif prop_name == "EMAIL" and not email_val:
                    em = _decode_vcard_value(prop_upper, val_part).lower()
                    if "@" in em:
                        email_val = em

            display_name = fn or n_fallback or org_fallback
            if not display_name or _is_phone_like_name(display_name):
                continue
            for ph in phones:
                digits, tail = _normalize_contact_phone_digits(ph)
                if digits:
                    out.append(
                        {
                            "phone_digits": digits,
                            "phone_tail": tail,
                            "display_name": display_name,
                            "email": email_val,
                        }
                    )
        return out

    # Fallback: CSV (Google Contacts export or simple Name,Phone CSV)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return out
    fields = list(reader.fieldnames)
    phone_cols = [f for f in fields if any(k in f.lower() for k in ("phone", "tel", "mobile", "電話", "手機"))]
    email_cols = [f for f in fields if "mail" in f.lower() or "電郵" in f]
    for row in reader:
        name = ""
        for k in ("Name", "Full Name", "Display Name", "姓名", "聯絡人", "Nickname"):
            if row.get(k) and str(row[k]).strip():
                name = str(row[k]).strip()
                break
        if not name:
            first = str(row.get("First Name") or row.get("Given Name") or "").strip()
            last = str(row.get("Last Name") or row.get("Family Name") or "").strip()
            name = " ".join(p for p in (first, last) if p).strip()
        if not name:
            name = str(row.get("Organization Name") or row.get("Organization 1 - Name") or row.get("Company") or "").strip()
        if not name or _is_phone_like_name(name):
            continue

        email_val = ""
        for ec in email_cols:
            v = str(row.get(ec) or "").strip().lower()
            if "@" in v:
                email_val = v.split(":::")[0].strip()
                break

        for pc in phone_cols:
            raw_cell = str(row.get(pc) or "").strip()
            if not raw_cell:
                continue
            for piece in re.split(r":::|[,;/\n]", raw_cell):
                digits, tail = _normalize_contact_phone_digits(piece)
                if digits:
                    out.append(
                        {
                            "phone_digits": digits,
                            "phone_tail": tail,
                            "display_name": name,
                            "email": email_val,
                        }
                    )
    return out


def import_phone_contacts(
    content: bytes,
    filename: str = "",
    actor_email: str = "",
) -> dict[str, Any]:
    """Import phone address-book contacts (.vcf / .csv) into SQLite `inbox_contacts`
    and immediately rename all matching WhatsApp threads in `inbox_threads`.
    """
    parsed = parse_contacts_file(content, filename)
    now = utc_now_iso()
    deduped: dict[str, dict[str, str]] = {}
    for item in parsed:
        deduped[item["phone_digits"]] = item

    threads_updated = 0
    total_saved = 0
    with get_conn() as conn:
        for item in deduped.values():
            conn.execute(
                """
                INSERT INTO inbox_contacts (phone_digits, phone_tail, display_name, email, source, updated_at)
                VALUES (?, ?, ?, ?, 'phone_import', ?)
                ON CONFLICT(phone_digits) DO UPDATE SET
                    phone_tail = excluded.phone_tail,
                    display_name = excluded.display_name,
                    email = CASE WHEN excluded.email != '' THEN excluded.email ELSE inbox_contacts.email END,
                    updated_at = excluded.updated_at
                """,
                (
                    item["phone_digits"],
                    item["phone_tail"],
                    item["display_name"],
                    item["email"],
                    now,
                ),
            )

        # Build fast lookup maps from all saved contacts
        all_contacts = conn.execute(
            "SELECT phone_digits, phone_tail, display_name, email FROM inbox_contacts"
        ).fetchall()
        total_saved = len(all_contacts)
        by_digits = {str(r["phone_digits"]): dict(r) for r in all_contacts}
        by_tail = {str(r["phone_tail"]): dict(r) for r in all_contacts if r["phone_tail"]}

        # Immediately apply phone contact names to all matching WhatsApp threads
        wa_threads = conn.execute(
            "SELECT id, external_thread_id, customer_name, customer_phone, customer_handle, customer_email "
            "FROM inbox_threads WHERE channel = 'whatsapp'"
        ).fetchall()
        for th in wa_threads:
            raw_phone = (
                str(th["customer_handle"] or "")
                or str(th["customer_phone"] or "")
                or str(th["external_thread_id"] or "").replace("wa_", "")
            )
            digits, tail = _normalize_contact_phone_digits(raw_phone)
            hit = by_digits.get(digits) or (by_tail.get(tail) if tail else None)
            if not hit:
                continue
            new_name = str(hit["display_name"]).strip()
            new_email = str(th["customer_email"] or "").strip() or str(hit["email"] or "").strip().lower()
            if new_name != str(th["customer_name"] or "").strip() or new_email != str(th["customer_email"] or "").strip():
                conn.execute(
                    """
                    UPDATE inbox_threads
                    SET customer_name = ?,
                        customer_email = CASE WHEN ? != '' THEN ? ELSE customer_email END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (new_name, new_email, new_email, now, int(th["id"])),
                )
                threads_updated += 1

        log_audit(
            conn,
            actor_email=actor_email,
            action="inbox_contacts_imported",
            target_type="inbox_contacts",
            target_id=filename or "upload",
            after={
                "contacts_imported": len(deduped),
                "threads_updated": threads_updated,
                "total_saved": total_saved,
            },
        )

    return {
        "contacts_imported": len(deduped),
        "threads_updated": threads_updated,
        "total_saved_contacts": total_saved,
        "status": "ok",
    }


def upsert_inbound_message(
    *,
    channel: str,
    external_thread_id: str,
    external_message_id: str,
    sender_name: str,
    sender_address: str,
    body_text: str,
    subject: str = "",
    mailbox_tag: str = "",
    customer_email: str = "",
    customer_phone: str = "",
    customer_handle: str = "",
    attachments: list[dict[str, Any]] | None = None,
    created_at: str | None = None,
    initial_status: str = "open",
    initial_unread: int = 1,
    is_stub: bool = False,
) -> dict[str, Any]:
    """Idempotently ingest an inbound message into inbox_threads + inbox_messages."""
    now = created_at or utc_now_iso()
    atts = attachments or []
    init_status = initial_status if initial_status in {"open", "pending", "resolved"} else "open"
    init_unread = max(0, int(initial_unread))

    # Parse Shopify contact form automatically for Gmail
    final_name = (sender_name or "").strip()
    final_email = (customer_email or "").strip().lower()
    final_phone = normalize_hk_phone(customer_phone) if customer_phone else ""
    final_body = (body_text or "").strip()

    if channel == "gmail":
        parsed_form = parse_shopify_contact_form(subject, final_body, sender_address)
        if parsed_form["is_contact_form"]:
            if parsed_form["name"]:
                final_name = parsed_form["name"]
            if parsed_form["email"]:
                final_email = parsed_form["email"]
            if parsed_form["phone"]:
                final_phone = parsed_form["phone"]
            final_body = parsed_form["clean_body"]
            if not mailbox_tag:
                mailbox_tag = "hello@ (Shopify查詢)"
        elif not final_email and "@" in (sender_address or ""):
            final_email = sender_address.strip().lower()

    # Extract HK phone from message body if not set
    if not final_phone:
        m_hk = re.search(r"(?:\+?852[\s-]?)?([5689]\d{3}[\s-]?\d{4})\b", final_body)
        if m_hk:
            final_phone = normalize_hk_phone(m_hk.group(1))

    # Priority 1 for WhatsApp: exact phone contact name from locally imported phone address book
    saved_contact = lookup_saved_contact(customer_handle or final_phone) if channel == "whatsapp" else None
    if saved_contact:
        final_name = saved_contact["display_name"]
        if not final_email and saved_contact.get("email"):
            final_email = saved_contact["email"]

    is_proof = detect_payment_proof(subject, final_body, atts)
    matched = find_matching_orders(
        customer_email=final_email,
        customer_phone=final_phone,
        text=f"{subject} {final_body}",
        limit=3,
    )
    matched_order_id = matched[0]["shopify_order_id"] if matched else ""
    # If a customer with a PENDING (unpaid) order sends a photo or PDF (even without typing "入數"),
    # automatically flag it as a potential payment proof and link it to that pending order.
    if not is_proof and matched and any(
        str(m.get("payment_status") or "").upper() == "PENDING" for m in matched
    ):
        has_visual = any(
            str(a.get("mime_type") or "").startswith("image/")
            or str(a.get("mime_type") or "") == "application/pdf"
            for a in atts
        )
        if has_visual:
            is_proof = True
    shopify_fallback_name = ""
    if _is_phone_like_name(final_name) and matched and matched[0].get("customer_name"):
        cand_name = str(matched[0]["customer_name"]).strip()
        if cand_name and not _is_phone_like_name(cand_name):
            shopify_fallback_name = cand_name
    if not final_email and matched and matched[0].get("customer_email"):
        final_email = str(matched[0]["customer_email"]).strip().lower()
    preview = re.sub(r"\s+", " ", final_body)[:140]

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM inbox_threads WHERE channel = ? AND external_thread_id = ?",
            (channel, external_thread_id),
        ).fetchone()

        if existing:
            thread_id = int(existing["id"])
            # Deduplicate exact external_message_id
            if external_message_id:
                dup = conn.execute(
                    "SELECT id FROM inbox_messages WHERE thread_id = ? AND external_message_id = ?",
                    (thread_id, external_message_id),
                ).fetchone()
                if dup:
                    return {"thread_id": thread_id, "message_id": int(dup["id"]), "duplicate": True}

            # Never overwrite an existing human contact name (e.g. 'Drew') with a bare phone number
            existing_name = str(existing["customer_name"] or "").strip()
            if _is_phone_like_name(final_name):
                if existing_name and not _is_phone_like_name(existing_name):
                    resolved_name = ""
                else:
                    resolved_name = shopify_fallback_name or final_name
            else:
                resolved_name = final_name

            # Avoid letting an unsupported/system stub overwrite a real customer message preview
            existing_preview = str(existing["last_message_preview"] or "").strip()
            keep_existing_preview = bool(
                is_stub
                and existing_preview
                and "[unsupported" not in existing_preview.lower()
                and "暫不支援預覽" not in existing_preview
            )
            next_preview = existing_preview if keep_existing_preview else preview

            conn.execute(
                """
                UPDATE inbox_threads SET
                    subject = CASE WHEN ? != '' THEN ? ELSE subject END,
                    mailbox_tag = CASE WHEN ? != '' THEN ? ELSE mailbox_tag END,
                    customer_name = CASE WHEN ? != '' THEN ? ELSE customer_name END,
                    customer_email = CASE WHEN ? != '' THEN ? ELSE customer_email END,
                    customer_phone = CASE WHEN ? != '' THEN ? ELSE customer_phone END,
                    customer_handle = CASE WHEN ? != '' THEN ? ELSE customer_handle END,
                    status = CASE WHEN status = 'resolved' AND ? >= last_message_at AND ? = 'open' THEN 'open' ELSE status END,
                    is_payment_proof = CASE WHEN ? = 1 THEN 1 ELSE is_payment_proof END,
                    matched_order_id = CASE WHEN ? != '' THEN ? ELSE matched_order_id END,
                    unread_count = CASE WHEN ? >= last_message_at THEN unread_count + ? ELSE unread_count END,
                    last_message_preview = CASE WHEN ? >= last_message_at THEN ? ELSE last_message_preview END,
                    last_message_at = CASE WHEN ? >= last_message_at THEN ? ELSE last_message_at END,
                    last_inbound_at = CASE WHEN ? >= last_inbound_at THEN ? ELSE last_inbound_at END,
                    ai_draft = CASE WHEN ? >= last_message_at THEN '' ELSE ai_draft END,
                    ai_draft_at = CASE WHEN ? >= last_message_at THEN '' ELSE ai_draft_at END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    subject,
                    subject,
                    mailbox_tag,
                    mailbox_tag,
                    resolved_name,
                    resolved_name,
                    final_email,
                    final_email,
                    final_phone,
                    final_phone,
                    customer_handle,
                    customer_handle,
                    now,
                    init_status,
                    1 if is_proof else 0,
                    matched_order_id,
                    matched_order_id,
                    now,
                    init_unread,
                    now,
                    next_preview,
                    now,
                    now,
                    now,
                    now,
                    now,
                    now,
                    utc_now_iso(),
                    thread_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO inbox_threads (
                    channel, external_thread_id, mailbox_tag, subject,
                    customer_name, customer_email, customer_phone, customer_handle,
                    status, is_payment_proof, matched_order_id, unread_count,
                    last_message_preview, last_message_at, last_inbound_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel,
                    external_thread_id,
                    mailbox_tag,
                    subject,
                    (shopify_fallback_name if _is_phone_like_name(final_name) and shopify_fallback_name else final_name)
                    or final_email
                    or final_phone
                    or customer_handle
                    or "客人",
                    final_email,
                    final_phone,
                    customer_handle,
                    init_status,
                    1 if is_proof else 0,
                    matched_order_id,
                    init_unread,
                    preview,
                    now,
                    now,
                    now,
                    utc_now_iso(),
                ),
            )
            thread_id = int(cur.lastrowid)

        msg_cur = conn.execute(
            """
            INSERT INTO inbox_messages (
                thread_id, external_message_id, direction, sender_name, sender_address,
                body_text, attachments_json, ai_draft_used, sent_by, created_at
            ) VALUES (?, ?, 'in', ?, ?, ?, ?, 0, '', ?)
            """,
            (
                thread_id,
                external_message_id,
                final_name or sender_name,
                final_email or sender_address,
                final_body,
                json.dumps(atts, ensure_ascii=False),
                now,
            ),
        )
        message_id = int(msg_cur.lastrowid)

    return {
        "thread_id": thread_id,
        "message_id": message_id,
        "duplicate": False,
        "is_payment_proof": is_proof,
        "matched_order_id": matched_order_id,
    }


def record_outbound_message(
    *,
    thread_id: int,
    body_text: str,
    actor_email: str,
    actor_name: str,
    external_message_id: str = "",
    attachments: list[dict[str, Any]] | None = None,
    ai_draft_used: bool = False,
    resolve_thread: bool = False,
    created_at: str | None = None,
    log_audit_entry: bool = True,
) -> dict[str, Any]:
    now = created_at or utc_now_iso()
    atts = attachments or []
    preview = re.sub(r"\s+", " ", body_text.strip())[:140]
    with get_conn() as conn:
        if external_message_id:
            dup = conn.execute(
                "SELECT * FROM inbox_messages WHERE thread_id = ? AND external_message_id = ?",
                (thread_id, external_message_id),
            ).fetchone()
            if dup:
                return dict(dup)
        cur = conn.execute(
            """
            INSERT INTO inbox_messages (
                thread_id, external_message_id, direction, sender_name, sender_address,
                body_text, attachments_json, ai_draft_used, sent_by, created_at
            ) VALUES (?, ?, 'out', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                thread_id,
                external_message_id,
                actor_name,
                actor_email,
                body_text.strip(),
                json.dumps(atts, ensure_ascii=False),
                1 if ai_draft_used else 0,
                actor_email,
                now,
            ),
        )
        next_status = "resolved" if resolve_thread else "pending"
        conn.execute(
            """
            UPDATE inbox_threads
            SET status = CASE WHEN ? >= last_message_at THEN ? ELSE status END,
                unread_count = CASE WHEN ? >= last_message_at THEN 0 ELSE unread_count END,
                last_message_preview = CASE WHEN ? >= last_message_at THEN ? ELSE last_message_preview END,
                last_message_at = CASE WHEN ? >= last_message_at THEN ? ELSE last_message_at END,
                ai_draft = CASE WHEN ? >= last_message_at THEN '' ELSE ai_draft END,
                ai_draft_at = CASE WHEN ? >= last_message_at THEN '' ELSE ai_draft_at END,
                updated_at = ?
            WHERE id = ?
            """,
            (now, next_status, now, now, f"你：{preview}", now, now, now, now, utc_now_iso(), thread_id),
        )
        if log_audit_entry:
            log_audit(
                conn,
                actor_email=actor_email,
                action="inbox_reply_sent",
                target_type="inbox_thread",
                target_id=str(thread_id),
                after={"ai_draft_used": ai_draft_used, "status": next_status},
            )
        row = conn.execute("SELECT * FROM inbox_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def save_thread_ai_draft(thread_id: int, draft: str, meta: dict[str, Any] | None = None) -> None:
    """Persist a pre-generated AI reply draft on a thread for human review before sending."""
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE inbox_threads
            SET ai_draft = ?, ai_draft_at = ?, ai_draft_meta_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                (draft or "").strip(),
                now if (draft or "").strip() else "",
                json.dumps(meta or {}, ensure_ascii=False),
                now,
                thread_id,
            ),
        )


def auto_resolve_stale_open_threads(max_age_days: int = 90) -> int:
    """Move any 'open' (未回覆) thread older than `max_age_days` (default 90 days / 3 months)
    to 'resolved' (已解決) with unread_count = 0 so the active queue stays focused on recent inquiries.
    Threads are never deleted — they remain searchable under 已解決 and 全部.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat(timespec="seconds")
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE inbox_threads
            SET status = 'resolved', unread_count = 0, updated_at = ?
            WHERE status = 'open' AND last_message_at != '' AND last_message_at < ?
            """,
            (now, cutoff),
        )
    return int(cur.rowcount or 0)


def _within_24h_window(last_inbound_at: str) -> bool:
    if not last_inbound_at:
        return True
    try:
        dt = datetime.fromisoformat(last_inbound_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) <= timedelta(hours=24)
    except ValueError:
        return True


def list_threads(
    *,
    channel: str = "",
    status: str = "",
    payment_proof_only: bool = False,
    q: str = "",
    sort: str = "desc",
    limit: int = 150,
) -> dict[str, Any]:
    # Keep 未回覆 focused on the last 3 months (90 days); older open threads move to 已解決
    auto_resolve_stale_open_threads(max_age_days=90)

    clauses = ["1=1"]
    params: list[Any] = []
    if channel.strip() and channel != "all":
        clauses.append("channel = ?")
        params.append(channel.strip().lower())
    if status.strip() and status != "all":
        clauses.append("status = ?")
        params.append(status.strip().lower())
    if payment_proof_only:
        clauses.append("is_payment_proof = 1")
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(customer_name LIKE ? OR customer_email LIKE ? OR customer_phone LIKE ? OR subject LIKE ? OR last_message_preview LIKE ?)"
        )
        params.extend([like, like, like, like, like])

    where = " AND ".join(clauses)
    order_dir = "ASC" if (sort or "").strip().lower() == "asc" else "DESC"
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM inbox_threads WHERE {where} ORDER BY last_message_at {order_dir}, id {order_dir} LIMIT ?",
            params + [min(limit, 200)],
        ).fetchall()
        counts_rows = conn.execute(
            """
            SELECT
                COUNT(*) AS all_count,
                SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_count,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending_count,
                SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) AS resolved_count,
                SUM(CASE WHEN is_payment_proof = 1 AND status != 'resolved' THEN 1 ELSE 0 END) AS proof_count
            FROM inbox_threads
            """
        ).fetchone()

    threads = []
    for r in rows:
        d = dict(r)
        d["is_payment_proof"] = bool(d["is_payment_proof"])
        d["within_24h"] = _within_24h_window(d.get("last_inbound_at") or "")
        threads.append(d)

    return {
        "threads": threads,
        "counts": {
            "all": int(counts_rows["all_count"] or 0),
            "open": int(counts_rows["open_count"] or 0),
            "pending": int(counts_rows["pending_count"] or 0),
            "resolved": int(counts_rows["resolved_count"] or 0),
            "payment_proof": int(counts_rows["proof_count"] or 0),
        },
    }


def get_thread_detail(thread_id: int, mark_read: bool = True) -> dict[str, Any]:
    with get_conn() as conn:
        thread_row = conn.execute("SELECT * FROM inbox_threads WHERE id = ?", (thread_id,)).fetchone()
        if not thread_row:
            raise KeyError("找不到此對話")
        if mark_read and int(thread_row["unread_count"] or 0) > 0:
            conn.execute("UPDATE inbox_threads SET unread_count = 0 WHERE id = ?", (thread_id,))
        msg_rows = conn.execute(
            "SELECT * FROM inbox_messages WHERE thread_id = ? ORDER BY created_at ASC, id ASC",
            (thread_id,),
        ).fetchall()

    thread = dict(thread_row)
    thread["is_payment_proof"] = bool(thread["is_payment_proof"])
    thread["within_24h"] = _within_24h_window(thread.get("last_inbound_at") or "")
    if mark_read:
        thread["unread_count"] = 0

    messages = []
    combined_text_parts = [thread.get("subject") or ""]
    for m in msg_rows:
        md = dict(m)
        try:
            md["attachments"] = json.loads(md.pop("attachments_json") or "[]")
        except json.JSONDecodeError:
            md["attachments"] = []
        md["ai_draft_used"] = bool(md["ai_draft_used"])
        messages.append(md)
        combined_text_parts.append(md["body_text"])

    matched_orders = find_matching_orders(
        customer_email=thread.get("customer_email") or "",
        customer_phone=thread.get("customer_phone") or "",
        text=" ".join(combined_text_parts),
        limit=8,
    )

    return {
        "thread": thread,
        "messages": messages,
        "matched_orders": matched_orders,
    }


def update_thread_meta(
    *,
    thread_id: int,
    status: str | None = None,
    is_payment_proof: bool | None = None,
    assigned_to: str | None = None,
    actor_email: str = "",
) -> dict[str, Any]:
    sets: list[str] = ["updated_at = ?"]
    params: list[Any] = [utc_now_iso()]
    if status is not None:
        if status not in {"open", "pending", "resolved"}:
            raise ValueError("狀態必須為 open / pending / resolved")
        sets.append("status = ?")
        params.append(status)
    if is_payment_proof is not None:
        sets.append("is_payment_proof = ?")
        params.append(1 if is_payment_proof else 0)
    if assigned_to is not None:
        sets.append("assigned_to = ?")
        params.append(assigned_to.strip())
    params.append(thread_id)
    with get_conn() as conn:
        cur = conn.execute(f"UPDATE inbox_threads SET {', '.join(sets)} WHERE id = ?", params)
        if cur.rowcount == 0:
            raise KeyError("找不到此對話")
        row = conn.execute("SELECT * FROM inbox_threads WHERE id = ?", (thread_id,)).fetchone()
    d = dict(row)
    d["is_payment_proof"] = bool(d["is_payment_proof"])
    return d


def list_blocked_senders() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM inbox_blocked_senders ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def load_blocked_sender_patterns() -> set[str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT pattern FROM inbox_blocked_senders").fetchall()
    return {str(r["pattern"]).strip().lower() for r in rows if r["pattern"]}


def unblock_sender(block_id: int) -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM inbox_blocked_senders WHERE id = ?", (block_id,))
        if cur.rowcount == 0:
            raise KeyError("找不到此封鎖規則")


def dismiss_or_block_thread(
    *,
    thread_id: int,
    block_scope: str = "dismiss_only",
    actor_email: str = "",
    protected_mailboxes: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Dismiss a non-customer thread (and optionally block the sender email or vendor domain
    so future Gmail syncs automatically skip them, plus clean up other unreplied threads from them).
    Never blocks consumer webmail domains or our own company CS mailboxes/domains.
    """
    scope = (block_scope or "dismiss_only").strip().lower()
    if scope not in {"dismiss_only", "email", "domain"}:
        raise ValueError("block_scope 必須為 dismiss_only / email / domain")

    protected_emails = {m.strip().lower() for m in protected_mailboxes if m.strip()}
    protected_domains = {
        m.strip().lower().split("@", 1)[1] for m in protected_emails if "@" in m
    }

    now = utc_now_iso()
    blocked_pattern = ""
    blocked_type = ""
    removed_threads = 0

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM inbox_threads WHERE id = ?", (thread_id,)).fetchone()
        if not row:
            raise KeyError("找不到此對話")

        sender_email = str(row["customer_email"] or "").strip().lower()
        if not sender_email or sender_email in protected_emails:
            m = conn.execute(
                "SELECT sender_address FROM inbox_messages WHERE thread_id = ? AND direction = 'in' ORDER BY id ASC LIMIT 1",
                (thread_id,),
            ).fetchone()
            cand = str(m["sender_address"] or "").strip().lower() if m else ""
            if cand and "@" in cand and cand not in protected_emails:
                sender_email = cand

        if scope in {"email", "domain"} and "@" in sender_email and sender_email not in protected_emails:
            domain = sender_email.split("@", 1)[1].strip().lower()
            # Protect consumer webmail domains & our own company domain from accidental whole-domain blocks
            if (
                scope == "domain"
                and domain
                and domain not in CONSUMER_EMAIL_DOMAINS
                and domain not in protected_domains
            ):
                blocked_pattern = f"@{domain}"
                blocked_type = "domain"
            elif domain not in protected_domains:
                blocked_pattern = sender_email
                blocked_type = "email"

            if blocked_pattern:
                conn.execute(
                    """
                    INSERT INTO inbox_blocked_senders (pattern, pattern_type, reason, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(pattern) DO NOTHING
                    """,
                    (blocked_pattern, blocked_type, "Marked non-customer by CS", actor_email, now),
                )

        # Delete the target thread
        conn.execute("DELETE FROM inbox_threads WHERE id = ?", (thread_id,))
        removed_threads = 1

        # If a sender/domain was blocked, also purge other unreplied Gmail threads from that sender/domain
        if blocked_pattern:
            if blocked_type == "domain":
                like_pat = f"%{blocked_pattern}"
                extra = conn.execute(
                    """
                    DELETE FROM inbox_threads
                    WHERE channel = 'gmail'
                      AND LOWER(customer_email) LIKE ?
                      AND NOT EXISTS (
                          SELECT 1 FROM inbox_messages m
                          WHERE m.thread_id = inbox_threads.id AND m.direction = 'out'
                      )
                    """,
                    (like_pat,),
                )
            else:
                extra = conn.execute(
                    """
                    DELETE FROM inbox_threads
                    WHERE channel = 'gmail'
                      AND LOWER(customer_email) = ?
                      AND NOT EXISTS (
                          SELECT 1 FROM inbox_messages m
                          WHERE m.thread_id = inbox_threads.id AND m.direction = 'out'
                      )
                    """,
                    (blocked_pattern,),
                )
            removed_threads += int(extra.rowcount or 0)

        log_audit(
            conn,
            actor_email=actor_email,
            action="inbox_sender_blocked" if blocked_pattern else "inbox_thread_dismissed",
            target_type="inbox_thread",
            target_id=str(thread_id),
            after={
                "blocked_pattern": blocked_pattern,
                "blocked_type": blocked_type,
                "removed_threads": removed_threads,
            },
        )

    return {
        "removed_threads": removed_threads,
        "blocked_pattern": blocked_pattern,
        "blocked_type": blocked_type,
    }
