"""Phase 3 Knowledge Base, CS Quick Reply Sheet Sync, Style Samples & Live Shopify Product Catalog."""

from __future__ import annotations

import base64
import csv
import email
import email.header
import email.utils
import hashlib
import html
import io
import json
import mailbox
import re
import tempfile
from pathlib import Path
from typing import Any

from backend.config import AppSettings
from backend.db import get_conn, log_audit, log_sync, utc_now_iso
from backend.services.gemini_client import gemini_is_configured, generate_gemini_content
from backend.services.google_sync import (
    get_spreadsheet_metadata,
    google_service_account_ready,
    read_sheet_values,
)
from backend.services.shopify_client import ShopifyClient


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
    text = re.sub(r"</p>|</div>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


async def sync_shopify_products(settings: AppSettings) -> dict[str, Any]:
    """Sync active Shopify products (titles, descriptions, variants, prices, images) into local SQLite."""
    client = ShopifyClient(settings)
    if not client.is_configured:
        return {"synced": 0, "status": "not_configured", "detail": "Shopify Admin API 未設定"}

    products = await client.fetch_active_products(limit=250)
    now = utc_now_iso()
    count = 0
    with get_conn() as conn:
        for prod in products:
            pid = str(prod.get("id") or "").strip()
            if not pid:
                continue
            variants = []
            prices: list[float] = []
            for v in prod.get("variants") or []:
                price_raw = str(v.get("price") or "").strip()
                try:
                    p_num = float(price_raw)
                    if p_num > 0:
                        prices.append(p_num)
                except ValueError:
                    pass
                variants.append(
                    {
                        "title": str(v.get("title") or ""),
                        "sku": str(v.get("sku") or "").strip().upper(),
                        "price": price_raw,
                    }
                )
            if prices:
                lo, hi = min(prices), max(prices)
                price_range = f"HK${lo:g}" if abs(lo - hi) < 0.01 else f"HK${lo:g} - HK${hi:g}"
            else:
                price_range = ""

            image_url = ""
            if isinstance(prod.get("image"), dict):
                image_url = str(prod["image"].get("src") or "")
            elif prod.get("images"):
                image_url = str((prod["images"][0] or {}).get("src") or "")

            conn.execute(
                """
                INSERT INTO shopify_products (
                    shopify_product_id, handle, title, product_type, tags, body_text,
                    variants_json, price_range, image_url, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shopify_product_id) DO UPDATE SET
                    handle = excluded.handle,
                    title = excluded.title,
                    product_type = excluded.product_type,
                    tags = excluded.tags,
                    body_text = excluded.body_text,
                    variants_json = excluded.variants_json,
                    price_range = excluded.price_range,
                    image_url = excluded.image_url,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    str(prod.get("handle") or ""),
                    str(prod.get("title") or ""),
                    str(prod.get("product_type") or ""),
                    str(prod.get("tags") or ""),
                    _strip_html(str(prod.get("body_html") or "")),
                    json.dumps(variants, ensure_ascii=False),
                    price_range,
                    image_url,
                    str(prod.get("status") or "active"),
                    now,
                ),
            )
            count += 1
        log_sync(conn, "shopify_products_sync", "ok", count, f"Synced {count} active Shopify products")

    return {"synced": count, "status": "ok"}


def list_shopify_products(q: str = "", limit: int = 500) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if q.strip():
            like = f"%{q.strip()}%"
            rows = conn.execute(
                """
                SELECT * FROM shopify_products
                WHERE title LIKE ? OR product_type LIKE ? OR tags LIKE ? OR body_text LIKE ? OR variants_json LIKE ?
                ORDER BY title ASC LIMIT ?
                """,
                (like, like, like, like, like, min(limit, 600)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM shopify_products ORDER BY product_type ASC, title ASC LIMIT ?",
                (min(limit, 600),),
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["variants"] = json.loads(d.pop("variants_json") or "[]")
        except json.JSONDecodeError:
            d["variants"] = []
        out.append(d)
    return out


def delete_product(product_id: str, actor_email: str = "") -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM shopify_products WHERE shopify_product_id = ?", (product_id,))
        if cur.rowcount == 0:
            raise KeyError("找不到此產品項目")
        log_audit(
            conn,
            actor_email=actor_email,
            action="catalog_product_delete",
            target_type="shopify_product",
            target_id=product_id,
        )


def _parse_catalog_tabular_rows(headers: list[str], rows: list[list[Any]]) -> list[dict[str, str]]:
    h_low = [str(h or "").strip().lower() for h in headers]

    def _find_col(kws: tuple[str, ...]) -> int | None:
        for i, h in enumerate(h_low):
            if any(k in h for k in kws):
                return i
        return None

    idx_cat = _find_col(("category", "類別", "分類", "type"))
    idx_name = _find_col(("name", "title", "產品", "名稱", "麵包", "品名", "item"))
    idx_desc = _find_col(("description", "desc", "簡介", "描述", "介紹", "成分", "notes"))
    idx_price = _find_col(("price", "價錢", "售價", "價格", "hk$"))

    items: list[dict[str, str]] = []
    for row in rows:
        vals = [str(c or "").strip() for c in row]
        if not any(vals):
            continue
        title = vals[idx_name] if (idx_name is not None and idx_name < len(vals)) else (vals[1] if len(vals) > 1 else vals[0])
        if not title:
            continue
        cat = vals[idx_cat] if (idx_cat is not None and idx_cat < len(vals)) else "產品目錄"
        desc = vals[idx_desc] if (idx_desc is not None and idx_desc < len(vals)) else ""
        price = vals[idx_price] if (idx_price is not None and idx_price < len(vals)) else ""
        items.append(
            {
                "category": cat[:60],
                "title": re.sub(r"\s+", " ", title)[:160],
                "price": price[:40],
                "description": re.sub(r"\s+", " ", desc)[:1000],
            }
        )
    return items


async def import_product_catalog(
    *,
    content: bytes,
    filename: str,
    settings: AppSettings,
    actor_email: str = "",
) -> dict[str, Any]:
    """Import an in-store product catalog (.pdf via Gemini Vision/PDF, or .xlsx / .csv) into
    `shopify_products` (with status='catalog') so AI Co-Pilot knows every in-store bread,
    ingredient description, and HK$ price alongside live Shopify products.
    """
    fname = (filename or "catalog").strip()
    fname_low = fname.lower()
    items: list[dict[str, str]] = []
    engine = "parser"

    if fname_low.endswith(".pdf") or content[:4] == b"%PDF":
        if not gemini_is_configured(settings):
            raise RuntimeError("解析 PDF 目錄需要啟用 Vertex AI 或設定 GEMINI_API_KEY（或改以上載 .csv / .xlsx）")
        b64 = base64.b64encode(content).decode("ascii")
        prompt = (
            "請從這份麵包／烘焙產品目錄 PDF 中，完整提取每一行產品資料，並只回傳嚴格 JSON 陣列（不要輸出任何 markdown 或說明文字）。\n"
            "每個項目格式：\n"
            '{"category":"類別（例：酥類／比高／軟包／歐包／吐司／法包）","title":"中文名稱 / English Name","price":"HK$25","description":"完整產品描述及成分"}\n'
            "請確保列出 PDF 內所有頁面的全部產品，不要遺漏，也不要合併半個／原個或不同片數的款式。"
        )
        raw, engine = await generate_gemini_content(
            settings,
            parts=[
                {"text": prompt},
                {"inlineData": {"mimeType": "application/pdf", "data": b64}},
            ],
            response_mime_type="application/json",
            temperature=0.0,
            timeout=90.0,
        )
        parsed = json.loads(raw)
        raw_list = parsed if isinstance(parsed, list) else (parsed.get("items") or parsed.get("products") or [])
        for it in raw_list:
            if not isinstance(it, dict):
                continue
            title = re.sub(r"\s+", " ", str(it.get("title") or it.get("name") or "").strip())
            if not title:
                continue
            items.append(
                {
                    "category": str(it.get("category") or "產品目錄").strip()[:60],
                    "title": title[:160],
                    "price": str(it.get("price") or "").strip()[:40],
                    "description": re.sub(r"\s+", " ", str(it.get("description") or "").strip())[:1000],
                }
            )
    elif fname_low.endswith(".xlsx"):
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        for ws in wb.worksheets:
            all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if len(all_rows) >= 2:
                items.extend(_parse_catalog_tabular_rows([str(c or "") for c in all_rows[0]], all_rows[1:]))
    else:
        text = content.decode("utf-8-sig", errors="replace")
        rows_raw = list(csv.reader(io.StringIO(text)))
        if len(rows_raw) >= 2:
            items = _parse_catalog_tabular_rows(rows_raw[0], rows_raw[1:])

    if not items:
        raise ValueError("未能從檔案中解析出任何產品資料，請確認檔案包含產品名稱與價錢欄位")

    now = utc_now_iso()
    imported = 0
    with get_conn() as conn:
        for it in items:
            key_hash = hashlib.sha1(f"{it['category']}|{it['title']}".lower().encode("utf-8")).hexdigest()[:12]
            pid = f"catalog_{key_hash}"
            price_str = it["price"]
            if price_str and not price_str.upper().startswith("HK$"):
                if re.match(r"^\d+(\.\d+)?$", price_str):
                    price_str = f"HK${price_str}"
            conn.execute(
                """
                INSERT INTO shopify_products (
                    shopify_product_id, handle, title, product_type, tags, body_text,
                    variants_json, price_range, image_url, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '[]', ?, '', 'catalog', ?)
                ON CONFLICT(shopify_product_id) DO UPDATE SET
                    title = excluded.title,
                    product_type = excluded.product_type,
                    tags = excluded.tags,
                    body_text = excluded.body_text,
                    price_range = excluded.price_range,
                    status = 'catalog',
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    pid,
                    it["title"],
                    it["category"],
                    f"目錄,{it['category']},{fname}",
                    it["description"],
                    price_str,
                    now,
                ),
            )
            imported += 1

        log_audit(
            conn,
            actor_email=actor_email,
            action="catalog_products_imported",
            target_type="shopify_products",
            target_id=fname,
            after={"imported": imported, "engine": engine},
        )
        log_sync(conn, "catalog_products_import", "ok", imported, f"Imported {imported} catalog items from {fname}")

    return {
        "imported": imported,
        "engine": engine,
        "filename": fname,
        "status": "ok",
    }


async def sync_cs_quick_reply_sheet(settings: AppSettings) -> dict[str, Any]:
    """Sync CS Quick Reply Google Sheet tabs into kb_entries (source='google_sheet')."""
    sheet_id = settings.cs_quick_reply_sheet_id
    if not google_service_account_ready(settings) or not sheet_id:
        return {"synced": 0, "status": "not_configured", "detail": "尚未設定 CS Quick Reply 試算表 ID"}

    meta = await get_spreadsheet_metadata(settings, sheet_id)
    now = utc_now_iso()
    imported_rows: list[dict[str, str]] = []

    for tab in meta["tabs"]:
        tab_title = tab["title"]
        values = await read_sheet_values(settings, sheet_id, f"'{tab_title}'!A1:H200")
        if not values:
            continue

        # Detect header row if row 1 contains header-like labels
        first_row = [str(c or "").strip() for c in values[0]]
        first_joined = " ".join(first_row).lower()
        has_header = any(
            kw in first_joined
            for kw in ("faq", "題", "topic", "title", "category", "類別", "分類", "中文", "英文", "reply", "回覆", "內容", "快捷", "zh", "en")
        )
        start_idx = 1 if has_header else 0

        # Auto-disable archived/past-year seasonal or scratch tabs (e.g. 月餅2025, Sheet5) so AI doesn't quote old promos
        tab_enabled = 1
        m_yr = re.search(r"(20\d{2})", tab_title)
        if m_yr and int(m_yr.group(1)) < int(now[:4]):
            tab_enabled = 0
        if re.match(r"^sheet\d+$", tab_title.strip(), re.I):
            tab_enabled = 0

        def _col_idx(keywords: tuple[str, ...]) -> int | None:
            if not has_header:
                return None
            for i, h in enumerate(first_row):
                low = h.lower()
                if any(k in low for k in keywords):
                    return i
            return None

        idx_cat = _col_idx(("類別", "分類", "category", "type"))
        idx_title = _col_idx(("faq", "標題", "問題", "情境", "項目", "topic", "title", "question", "name"))
        idx_zh = _col_idx(("中文", "廣東話", "繁體", "reply", "回覆", "內容", "content", "template", "zh"))
        idx_en = _col_idx(("英文", "english", "en"))
        idx_sc = _col_idx(("快捷", "shortcut", "code"))

        last_title = ""
        for row in values[start_idx:]:
            clean = [str(c or "").strip() for c in row]
            if not any(clean):
                continue

            def _get(i: int | None) -> str:
                return clean[i] if (i is not None and i < len(clean)) else ""

            if has_header and (idx_title is not None or idx_zh is not None):
                cat = _get(idx_cat) or tab_title
                title = _get(idx_title)
                zh = _get(idx_zh)
                en = _get(idx_en)
                sc = _get(idx_sc)
                if not title and last_title:
                    title = last_title
                if not zh and len(clean) > 1:
                    zh = clean[1]
            else:
                # Headerless 2- or 3-column sheet: [Title, Reply ZH, Reply EN]
                cat = tab_title
                title = clean[0] if len(clean) > 0 else ""
                zh = clean[1] if len(clean) > 1 else ""
                en = clean[2] if len(clean) > 2 else ""
                sc = ""

            if not title and not zh and not en:
                continue
            if title:
                last_title = title.splitlines()[0].strip()
            else:
                title = (zh or en)[:28]

            imported_rows.append(
                {
                    "category": cat[:40],
                    "title": title.replace("\n", " / ")[:120],
                    "shortcut": sc[:30],
                    "content_zh": zh,
                    "content_en": en,
                    "tags": tab_title,
                    "enabled": tab_enabled,
                }
            )

    with get_conn() as conn:
        conn.execute("DELETE FROM kb_entries WHERE source = 'google_sheet'")
        for r in imported_rows:
            conn.execute(
                """
                INSERT INTO kb_entries (
                    category, title, shortcut, content_zh, content_en, tags, source, enabled, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'google_sheet', ?, ?)
                """,
                (
                    r["category"],
                    r["title"],
                    r["shortcut"],
                    r["content_zh"],
                    r["content_en"],
                    r["tags"],
                    int(r["enabled"]),
                    now,
                ),
            )
        log_sync(conn, "cs_quick_reply_sync", "ok", len(imported_rows), f"Synced {len(imported_rows)} quick replies")

    active_count = sum(1 for r in imported_rows if r["enabled"] == 1)
    return {
        "synced": len(imported_rows),
        "active": active_count,
        "archived": len(imported_rows) - active_count,
        "status": "ok",
        "sheet_title": meta["title"],
    }


def list_kb_entries(q: str = "", category: str = "", enabled_only: bool = False) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    if enabled_only:
        clauses.append("enabled = 1")
    if category.strip():
        clauses.append("category = ?")
        params.append(category.strip())
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(title LIKE ? OR content_zh LIKE ? OR content_en LIKE ? OR tags LIKE ? OR shortcut LIKE ?)")
        params.extend([like, like, like, like, like])
    where = " AND ".join(clauses)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM kb_entries WHERE {where} ORDER BY source ASC, category ASC, id ASC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def save_kb_entry(
    *,
    entry_id: int | None,
    category: str,
    title: str,
    shortcut: str,
    content_zh: str,
    content_en: str,
    tags: str,
    enabled: bool,
    actor_email: str,
) -> dict[str, Any]:
    now = utc_now_iso()
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("標題不能為空")
    with get_conn() as conn:
        if entry_id:
            conn.execute(
                """
                UPDATE kb_entries
                SET category=?, title=?, shortcut=?, content_zh=?, content_en=?, tags=?, enabled=?, updated_at=?
                WHERE id=?
                """,
                (
                    category.strip() or "general",
                    clean_title,
                    shortcut.strip(),
                    content_zh.strip(),
                    content_en.strip(),
                    tags.strip(),
                    1 if enabled else 0,
                    now,
                    entry_id,
                ),
            )
            saved_id = entry_id
        else:
            cur = conn.execute(
                """
                INSERT INTO kb_entries (
                    category, title, shortcut, content_zh, content_en, tags, source, enabled, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'manual', ?, ?)
                """,
                (
                    category.strip() or "general",
                    clean_title,
                    shortcut.strip(),
                    content_zh.strip(),
                    content_en.strip(),
                    tags.strip(),
                    1 if enabled else 0,
                    now,
                ),
            )
            saved_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM kb_entries WHERE id=?", (saved_id,)).fetchone()
        log_audit(
            conn,
            actor_email=actor_email,
            action="kb_entry_save",
            target_type="kb_entry",
            target_id=str(saved_id),
            after={"title": clean_title, "category": category},
        )
    return dict(row)


def delete_kb_entry(entry_id: int, actor_email: str) -> None:
    with get_conn() as conn:
        old = conn.execute("SELECT * FROM kb_entries WHERE id=?", (entry_id,)).fetchone()
        if not old:
            raise KeyError("找不到此知識庫條目")
        conn.execute("DELETE FROM kb_entries WHERE id=?", (entry_id,))
        log_audit(
            conn,
            actor_email=actor_email,
            action="kb_entry_delete",
            target_type="kb_entry",
            target_id=str(entry_id),
            before={"title": old["title"]},
        )


def _style_channel_family(channel: str) -> str:
    ch = (channel or "").strip().lower()
    if ch in {"gmail", "email", "google_groups_mbox"}:
        return "gmail"
    if ch in {"whatsapp", "instagram", "messenger"}:
        return "whatsapp"
    return ""


def list_style_samples(channel: str = "", limit: int = 80) -> list[dict[str, Any]]:
    fam = _style_channel_family(channel)
    with get_conn() as conn:
        if fam == "gmail":
            rows = conn.execute(
                """
                SELECT * FROM inbox_style_samples
                WHERE enabled = 1 AND LOWER(channel) IN ('gmail', 'email', 'google_groups_mbox')
                ORDER BY id DESC LIMIT ?
                """,
                (min(limit, 150),),
            ).fetchall()
        elif fam == "whatsapp":
            rows = conn.execute(
                """
                SELECT * FROM inbox_style_samples
                WHERE enabled = 1 AND LOWER(channel) IN ('whatsapp', 'instagram', 'messenger')
                ORDER BY id DESC LIMIT ?
                """,
                (min(limit, 150),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM inbox_style_samples WHERE enabled = 1 ORDER BY id DESC LIMIT ?",
                (min(limit, 150),),
            ).fetchall()
    return [dict(r) for r in rows]


# Phrases that strongly indicate internal staff-to-staff, shop-ops, kitchen, accounting, or driver chatter
# (NEVER let AI imitate internal staff language when replying to real customers!)
INTERNAL_STAFF_CHAT_PHRASES = (
    "個客",
    "客人話",
    "客人冇",
    "客人想要",
    "客人有沒",
    "同客人講",
    "個客人",
    "你哋",
    "你地",
    "備用金",
    "會計",
    "報表",
    "食環",
    "下次唔好",
    "開過張",
    "按錯",
    "入錯",
    "未fulfill",
    "fulfill",
    "mark返",
    "mark落",
    "師傅",
    "司機車牌",
    "入單",
    "咁都有得嘈",
    "唔滿意報",
    "老闆",
    "經理",
    "同事",
    "寫字樓",
    "出糧",
    "返工",
    "放假",
    "更表",
    "貨van",
    "lalamove",
)

INTERNAL_CONTACT_NAME_TOKENS = (
    "分店",
    "門市",
    "廚房",
    "師傅",
    "會計",
    "司機",
    "同事",
    "寫字樓",
    "工場",
    "貨倉",
    "供應商",
    "staff",
    "shop",
    "store",
    "kitchen",
    "driver",
    "supplier",
    "vendor",
    "office",
    "admin",
    "manager",
    "hr",
    "acct",
    "accounting",
    "spk",
    "tks",
    "tst",
    "hku",
    "wc",
)


def _is_internal_contact_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return False
    # Phonebook entries tagged like "(Vendor) Name" or "[Shop] Name" are usually B2B/suppliers/internal
    if low.startswith(("(", "（", "[")):
        return True
    return any(tok in low for tok in INTERNAL_CONTACT_NAME_TOKENS)


def _looks_like_internal_staff_message(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low:
        return True
    if any(p in low for p in INTERNAL_STAFF_CHAT_PHRASES):
        return True
    # Lists of 3+ raw 5-digit order IDs (e.g. "14234, 14846, 14627...") are internal fulfillment checklists
    if len(re.findall(r"\b\d{5}\b", low)) >= 3:
        return True
    return False


async def learn_style_from_whatsapp_threads(
    settings: AppSettings | None = None,
    max_samples: int = 50,
    reset_existing: bool = True,
) -> dict[str, Any]:
    """Mine real, polite CUSTOMER-FACING `Customer Question -> CS Reply` Q&A pairs from synced
    WhatsApp conversations in SQLite, strictly excluding:
      - Self-chat threads (own WhatsApp business number)
      - Internal shop / kitchen / driver / supplier threads
      - Staff-to-staff jargon / operational checklists / venting
    Prioritizes threads matched to verified Shopify customers and optionally runs a Gemini
    quality gatekeeper pass to guarantee every saved sample is genuinely customer-facing!
    """
    own_digits = re.sub(r"\D", "", (settings.ycloud_whatsapp_from if settings else "") or "")
    scanned_threads = 0
    scanned_messages = 0
    skipped_internal = 0

    with get_conn() as conn:
        if reset_existing:
            conn.execute("DELETE FROM inbox_style_samples WHERE LOWER(channel) = 'whatsapp'")
            seen_keys: set[str] = set()
        else:
            existing_rows = conn.execute(
                "SELECT staff_reply FROM inbox_style_samples WHERE LOWER(channel) = 'whatsapp'"
            ).fetchall()
            seen_keys = {
                re.sub(r"\s+", "", str(r["staff_reply"] or "")[:70]).lower()
                for r in existing_rows
            }

        # Prioritize verified Shopify customers (matched_order_id != '') first, then other customer threads
        wa_threads = conn.execute(
            """
            SELECT t.id, t.customer_name, t.customer_phone, t.customer_handle, t.matched_order_id,
                   (SELECT COUNT(*) FROM inbox_messages m WHERE m.thread_id = t.id) AS msg_cnt
            FROM inbox_threads t
            WHERE t.channel = 'whatsapp'
              AND EXISTS (
                  SELECT 1 FROM inbox_messages m
                  WHERE m.thread_id = t.id AND m.direction = 'out'
              )
            ORDER BY CASE WHEN t.matched_order_id != '' THEN 0 ELSE 1 END,
                     t.last_message_at DESC
            LIMIT 450
            """
        ).fetchall()

        candidates: list[dict[str, str]] = []
        pool_target = min(max_samples * 2, 110)

        for th in wa_threads:
            if len(candidates) >= pool_target:
                break
            th_phone = re.sub(r"\D", "", str(th["customer_handle"] or th["customer_phone"] or ""))
            if own_digits and th_phone and (th_phone == own_digits or th_phone.endswith(own_digits[-8:])):
                skipped_internal += 1
                continue

            is_verified_customer = bool(str(th["matched_order_id"] or "").strip())
            cname = str(th["customer_name"] or "").strip()
            msg_cnt = int(th["msg_cnt"] or 0)

            # High-volume 1-on-1 threads (>65 msgs) without a Shopify order match are almost always staff/shops
            if not is_verified_customer and (_is_internal_contact_name(cname) or msg_cnt > 65):
                skipped_internal += 1
                continue

            scanned_threads += 1
            msgs = conn.execute(
                """
                SELECT direction, sender_name, body_text
                FROM inbox_messages
                WHERE thread_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (int(th["id"]),),
            ).fetchall()
            scanned_messages += len(msgs)

            # Thread-level sanity check: if the conversation itself has >= 2 internal staff markers, skip whole thread
            internal_hits = sum(1 for m in msgs if _looks_like_internal_staff_message(str(m["body_text"] or "")))
            if not is_verified_customer and internal_hits >= 2:
                skipped_internal += 1
                continue

            last_customer_q = ""
            per_thread_added = 0
            for m in msgs:
                body = str(m["body_text"] or "").strip()
                if not body or (body.startswith("[") and body.endswith("]")):
                    continue
                if "unsupported" in body.lower() or "暫不支援預覽" in body:
                    continue
                if m["direction"] == "in":
                    last_customer_q = body
                elif m["direction"] == "out":
                    if len(body) < 18 or per_thread_added >= 2:
                        continue
                    if _looks_like_internal_staff_message(body) or _looks_like_internal_staff_message(last_customer_q):
                        skipped_internal += 1
                        continue
                    # Skip replies that are just forwarded image/URL without text
                    if body.startswith("[圖片]") and len(body) < 30:
                        continue
                    dedup_key = re.sub(r"\s+", "", body[:70]).lower()
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", body))
                    candidates.append(
                        {
                            "customer_snippet": (last_customer_q or "WhatsApp 客人查詢")[:220],
                            "staff_reply": body[:800],
                            "staff_name": "WhatsApp CS",
                            "language": "zh" if has_cjk else "en",
                        }
                    )
                    per_thread_added += 1
                    if len(candidates) >= pool_target:
                        break

    # Optional Gemini Quality Gatekeeper: keep ONLY genuine, polite customer-facing CS replies
    selected = candidates[:max_samples]
    ai_filtered = False
    if settings and gemini_is_configured(settings) and len(candidates) >= 4:
        try:
            numbered = "\n".join(
                f"{idx}: 問={c['customer_snippet'][:100]} | 答={c['staff_reply'][:220]}"
                for idx, c in enumerate(candidates[:80])
            )
            prompt = (
                "以下是從烘焙店 WhatsApp 對話提取的『問｜答』候選清單。\n"
                "請嚴格篩選，只保留**真正由客服禮貌回覆『真實顧客』的優質示範**（例如查詢蛋糕、麵包、取貨、送貨、付款、改單、生日牌、分店資訊）。\n"
                "**必須剔除**任何：分店內部同事溝通、廚房/師傅對話、會計/報表、司機/供應商聯絡、背後討論客人、抱怨或不禮貌內容、缺乏上下文的單句。\n"
                f"請只回傳保留項目的索引編號 JSON 陣列（最多 {max_samples} 個），例如 [0, 3, 5]："
                f"\n\n{numbered}"
            )
            raw, _ = await generate_gemini_content(
                settings,
                parts=[{"text": prompt}],
                response_mime_type="application/json",
                temperature=0.0,
                timeout=45.0,
            )
            keep_ids = json.loads(raw)
            if isinstance(keep_ids, list):
                valid = [
                    candidates[int(i)]
                    for i in keep_ids
                    if isinstance(i, int) and 0 <= i < len(candidates)
                ]
                if valid:
                    selected = valid[:max_samples]
                    ai_filtered = True
        except Exception:
            selected = candidates[:max_samples]

    learned = 0
    for item in selected:
        add_style_sample(
            channel="whatsapp",
            customer_snippet=item["customer_snippet"],
            staff_reply=item["staff_reply"],
            staff_name=item["staff_name"],
            language=item["language"],
        )
        learned += 1

    return {
        "learned": learned,
        "scanned_threads": scanned_threads,
        "scanned_messages": scanned_messages,
        "skipped_internal": skipped_internal,
        "ai_curated": ai_filtered,
        "channel": "whatsapp",
        "status": "ok",
    }


def add_style_sample(
    *,
    channel: str,
    customer_snippet: str,
    staff_reply: str,
    staff_name: str,
    language: str,
) -> dict[str, Any]:
    if not staff_reply.strip():
        raise ValueError("範本回覆內容不能為空")
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO inbox_style_samples (
                channel, customer_snippet, staff_reply, staff_name, language, enabled, created_at
            ) VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                channel.strip() or "gmail",
                customer_snippet.strip()[:400],
                staff_reply.strip()[:1200],
                staff_name.strip()[:60],
                language.strip() or "zh",
                now,
            ),
        )
        row = conn.execute("SELECT * FROM inbox_style_samples WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_style_sample(sample_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM inbox_style_samples WHERE id=?", (sample_id,))


def _decode_mime_header(raw: str) -> str:
    if not raw:
        return ""
    parts = email.header.decode_header(raw)
    out: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return "".join(out).strip()


def _extract_plain_from_email_msg(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_disposition() == "attachment":
                continue
            ctype = (part.get_content_type() or "").lower()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(text)
            elif ctype == "text/html":
                html_parts.append(text)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(text)
            else:
                plain_parts.append(text)
    raw = "\n".join(plain_parts).strip() if plain_parts else _strip_html("\n".join(html_parts))
    # Strip quoted previous messages ('>', 'On ... wrote:', '--- Original Message ---')
    clean_lines: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if (
            s.startswith(">")
            or re.match(r"^On .+ wrote:$", s)
            or re.match(r"^在 .+ 寫道：$", s)
            or "Original Message" in s
            or s.startswith("From:") and clean_lines
        ):
            break
        clean_lines.append(line)
    return "\n".join(clean_lines).strip()


def import_style_samples_from_mbox(
    mbox_bytes: bytes,
    settings: AppSettings,
    max_samples: int = 35,
) -> dict[str, Any]:
    """Parse a Google Groups / Takeout .mbox archive and extract real staff replies to external customers
    as baseline tone samples for Gemini 4 Hydrogen.
    """
    own_domains: set[str] = set()
    for mb in settings.gmail_cs_mailboxes:
        if "@" in mb:
            own_domains.add(mb.split("@", 1)[1].strip().lower())
    for email_key in settings.users.keys():
        if "@" in email_key:
            own_domains.add(email_key.split("@", 1)[1].strip().lower())

    tmp_path = None
    extracted: list[dict[str, str]] = []
    seen_snippets: set[str] = set()
    total_scanned = 0

    try:
        with tempfile.NamedTemporaryFile(suffix=".mbox", delete=False) as tf:
            tf.write(mbox_bytes)
            tmp_path = Path(tf.name)

        box = mailbox.mbox(str(tmp_path))
        try:
            messages = list(box)
        finally:
            box.close()

        # Process newest messages first (reverse chronological order in mbox)
        for msg in reversed(messages):
            total_scanned += 1
            if len(extracted) >= max_samples:
                break
            from_raw = _decode_mime_header(str(msg.get("From") or ""))
            to_raw = _decode_mime_header(str(msg.get("To") or ""))
            cc_raw = _decode_mime_header(str(msg.get("Cc") or ""))
            subject = _decode_mime_header(str(msg.get("Subject") or ""))

            staff_name, from_addr = email.utils.parseaddr(from_raw)
            from_low = from_addr.strip().lower()
            if not from_low:
                continue

            # Must be sent by our staff (own domain)
            if own_domains and not any(from_low.endswith(f"@{d}") for d in own_domains):
                continue

            # Must have at least one external customer recipient (skip internal staff-only chatter)
            all_recips = [addr.strip().lower() for _, addr in email.utils.getaddresses([to_raw, cc_raw]) if addr]
            has_external = any(
                own_domains and not any(r.endswith(f"@{d}") for d in own_domains)
                for r in all_recips
            )
            if own_domains and all_recips and not has_external:
                continue

            reply_text = _extract_plain_from_email_msg(msg)
            if len(reply_text) < 25:
                continue
            dedup_key = re.sub(r"\s+", "", reply_text[:80])
            if dedup_key in seen_snippets:
                continue
            seen_snippets.add(dedup_key)

            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", reply_text))
            extracted.append(
                {
                    "customer_snippet": subject[:200],
                    "staff_reply": reply_text[:800],
                    "staff_name": staff_name or from_low.split("@")[0],
                    "language": "zh" if has_cjk else "en",
                }
            )
    finally:
        if tmp_path and tmp_path.is_file():
            tmp_path.unlink(missing_ok=True)

    for item in extracted:
        add_style_sample(
            channel="google_groups_mbox",
            customer_snippet=item["customer_snippet"],
            staff_reply=item["staff_reply"],
            staff_name=item["staff_name"],
            language=item["language"],
        )

    return {
        "imported": len(extracted),
        "scanned": total_scanned,
        "status": "ok",
    }


def search_relevant_context(
    query_text: str,
    *,
    channel: str = "",
    kb_limit: int = 8,
    prod_limit: int = 14,
    style_limit: int = 6,
) -> dict[str, Any]:
    """Rank relevant KB entries, Shopify + catalog products, and channel-specific real CS style samples.
    Gives exact product-name matches massive priority so specific bread/item inquiries (e.g. 杏仁牛角)
    never get crowded out by generic verbose cake descriptions.
    """
    raw = query_text.strip().lower()
    raw_compact = re.sub(r"\s+", "", raw)
    # Extract alphanumeric tokens + 2-char CJK n-grams
    ascii_tokens = set(re.findall(r"[a-z0-9]{2,}", raw))
    cjk_chars = "".join(re.findall(r"[\u4e00-\u9fff]+", raw))
    cjk_grams = {cjk_chars[i : i + 2] for i in range(max(0, len(cjk_chars) - 1))} if len(cjk_chars) >= 2 else set()
    tokens = ascii_tokens | cjk_grams

    def _score(haystack: str) -> int:
        if not tokens:
            return 1
        low = haystack.lower()
        return sum(1 for t in tokens if t in low)

    def _score_product(p: dict[str, Any]) -> int:
        title = str(p.get("title") or "").strip()
        title_low = title.lower()
        score = 6 * _score(title_low) + 2 * _score(f"{p.get('product_type', '')} {p.get('tags', '')}") + _score(str(p.get("body_text") or ""))
        # Exact match on any Chinese or English segment of the product title (e.g. "杏仁牛角" or "almond croissant")
        for seg in re.split(r"[/｜|()（）\n]+", title_low):
            clean_seg = seg.strip()
            compact_seg = re.sub(r"\s+", "", clean_seg)
            if len(compact_seg) >= 2 and (clean_seg in raw or compact_seg in raw_compact):
                score += 100
        return score

    all_kb = list_kb_entries(enabled_only=True)
    scored_kb = sorted(
        all_kb,
        key=lambda e: 4 * _score(f"{e['category']} {e['title']}") + _score(f"{e['content_zh']} {e['content_en']} {e['tags']}"),
        reverse=True,
    )
    top_kb = scored_kb[:kb_limit]

    all_prods = list_shopify_products(limit=600)
    scored_prods = [(p, _score_product(p)) for p in all_prods]
    matched_prods = [p for p, sc in sorted(scored_prods, key=lambda x: x[1], reverse=True) if sc > 0][:prod_limit]

    # Strict channel-separated style samples, ranked by topical Q&A relevance to the customer's inquiry
    channel_styles = list_style_samples(channel=channel, limit=120)
    if channel_styles:
        scored_styles = sorted(
            channel_styles,
            key=lambda s: (_score(f"{s.get('customer_snippet', '')} {s.get('staff_reply', '')}"), int(s.get("id") or 0)),
            reverse=True,
        )
        top_styles = scored_styles[:style_limit]
    else:
        top_styles = []

    # Also search deeper across ALL verified customer-only historical CS replies in SQLite for this channel
    # (strictly excluding internal staff/shop/supplier threads & internal jargon!)
    fam = _style_channel_family(channel)
    if fam and tokens:
        seen_replies = {re.sub(r"\s+", "", str(s.get("staff_reply") or "")[:60]).lower() for s in top_styles}
        with get_conn() as conn:
            hist_rows = conn.execute(
                """
                SELECT m.thread_id, m.body_text, m.sender_name, t.customer_name, t.matched_order_id
                FROM inbox_messages m
                JOIN inbox_threads t ON t.id = m.thread_id
                WHERE t.channel = ?
                  AND m.direction = 'out'
                  AND LENGTH(m.body_text) >= 18
                ORDER BY m.id DESC
                LIMIT 600
                """,
                ("gmail" if fam == "gmail" else "whatsapp",),
            ).fetchall()

        scored_hist: list[tuple[int, dict[str, Any]]] = []
        for hr in hist_rows:
            body = str(hr["body_text"] or "").strip()
            cname = str(hr["customer_name"] or "").strip()
            is_verified = bool(str(hr["matched_order_id"] or "").strip())
            if not is_verified and _is_internal_contact_name(cname):
                continue
            if _looks_like_internal_staff_message(body):
                continue
            sc = _score(body)
            if sc <= 0:
                continue
            dkey = re.sub(r"\s+", "", body[:60]).lower()
            if dkey in seen_replies:
                continue
            seen_replies.add(dkey)
            scored_hist.append(
                (
                    sc,
                    {
                        "channel": fam,
                        "customer_snippet": "過往相關客人查詢",
                        "staff_reply": body[:600],
                        "staff_name": str(hr["sender_name"] or "CS"),
                    },
                )
            )
        scored_hist.sort(key=lambda x: x[0], reverse=True)
        if scored_hist:
            top_styles = (top_styles[: max(style_limit - 2, 3)] + [item for _, item in scored_hist[:2]])[:style_limit]

    return {
        "kb_entries": top_kb,
        "products": matched_prods,
        "style_samples": top_styles,
    }
