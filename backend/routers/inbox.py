"""Phase 3 API Router: Omnichannel Unified Inbox, Payment Proof Workflow, AI Co-Pilot, KB & Products."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.db import get_conn, log_audit, utc_now_iso
from backend.services.ai_copilot import (
    analyze_payment_proof_image,
    batch_prepare_open_drafts,
    generate_reply_draft,
    prepare_thread_ai_draft,
)
from backend.services.gemini_client import gemini_display_label, gemini_is_configured
from backend.services.gmail_service import (
    build_gmail_auth_url,
    disconnect_gmail,
    exchange_gmail_code,
    fetch_gmail_attachment_bytes,
    gmail_connected,
    gmail_oauth_client_ready,
    learn_style_from_sent_gmail,
    purge_non_customer_gmail_threads,
    send_gmail_reply,
    sync_gmail_inbox,
)
from backend.services.google_sync import upsert_order_to_appsheet_google_sheet
from backend.services.media_cache import (
    cache_message_attachments,
    guess_mime_from_filename,
    resolve_cached_media_path,
)
from backend.services.inbox_service import (
    dismiss_or_block_thread,
    find_matching_orders,
    get_thread_detail,
    import_phone_contacts,
    list_blocked_senders,
    list_threads,
    record_outbound_message,
    unblock_sender,
    update_thread_meta,
    upsert_inbound_message,
)
from backend.services.kb_service import (
    add_style_sample,
    delete_kb_entry,
    delete_product,
    delete_style_sample,
    import_product_catalog,
    import_style_samples_from_mbox,
    learn_style_from_whatsapp_threads,
    list_kb_entries,
    list_shopify_products,
    list_style_samples,
    save_kb_entry,
    sync_cs_quick_reply_sheet,
    sync_shopify_products,
)
from backend.services.meta_service import send_meta_reply, sync_meta_conversations
from backend.services.ycloud_service import (
    send_ycloud_whatsapp_reply,
    sync_ycloud_contact_names,
    ycloud_is_configured,
)

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


@router.get("/meta")
def get_inbox_meta(_user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    with get_conn() as conn:
        kb_count = int(conn.execute("SELECT COUNT(*) FROM kb_entries WHERE enabled = 1").fetchone()[0])
        prod_count = int(conn.execute("SELECT COUNT(*) FROM shopify_products").fetchone()[0])
        style_count = int(conn.execute("SELECT COUNT(*) FROM inbox_style_samples WHERE enabled = 1").fetchone()[0])
    return {
        "channels": {
            "gmail_oauth_ready": gmail_oauth_client_ready(settings),
            "gmail_connected": gmail_connected(settings),
            "gmail_mailboxes": list(settings.gmail_cs_mailboxes),
            "meta_connected": bool(settings.meta_page_access_token),
            "whatsapp_connected": bool(
                ycloud_is_configured(settings)
                or (settings.whatsapp_phone_number_id and settings.whatsapp_access_token)
            ),
            "whatsapp_provider": (
                "ycloud"
                if ycloud_is_configured(settings)
                else ("meta" if (settings.whatsapp_phone_number_id and settings.whatsapp_access_token) else "")
            ),
        },
        "ai": {
            "gemini_ready": gemini_is_configured(settings),
            "gemini_model": gemini_display_label(settings) or settings.gemini_model,
        },
        "counts": {
            "kb_entries": kb_count,
            "shopify_products": prod_count,
            "style_samples": style_count,
        },
        "cs_quick_reply_sheet_ready": bool(settings.cs_quick_reply_sheet_id),
    }


@router.get("/threads")
def get_threads_endpoint(
    channel: str = Query(default="all"),
    status: str = Query(default="all"),
    payment_proof_only: bool = Query(default=False),
    q: str = Query(default=""),
    sort: str = Query(default="desc"),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return list_threads(
        channel=channel,
        status=status,
        payment_proof_only=payment_proof_only,
        q=q,
        sort=sort,
    )


@router.get("/threads/{thread_id}")
def get_thread_detail_endpoint(
    thread_id: int,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return get_thread_detail(thread_id, mark_read=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class ThreadPatchPayload(BaseModel):
    status: str | None = None
    is_payment_proof: bool | None = None
    assigned_to: str | None = None


@router.patch("/threads/{thread_id}")
def patch_thread_endpoint(
    thread_id: int,
    body: ThreadPatchPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        updated = update_thread_meta(
            thread_id=thread_id,
            status=body.status,
            is_payment_proof=body.is_payment_proof,
            assigned_to=body.assigned_to,
            actor_email=user.email,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"thread": updated}


class ThreadDismissPayload(BaseModel):
    block_scope: str = "dismiss_only"  # dismiss_only | email | domain


@router.post("/threads/{thread_id}/dismiss")
def dismiss_thread_endpoint(
    thread_id: int,
    body: ThreadDismissPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Dismiss a non-customer/system thread and optionally block its sender or vendor domain."""
    try:
        return dismiss_or_block_thread(
            thread_id=thread_id,
            block_scope=body.block_scope,
            actor_email=user.email,
            protected_mailboxes=get_settings().gmail_cs_mailboxes,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/blocked-senders")
def get_blocked_senders_endpoint(
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    return {"blocked_senders": list_blocked_senders()}


@router.delete("/blocked-senders/{block_id}")
def delete_blocked_sender_endpoint(
    block_id: int,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        unblock_sender(block_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": block_id}


class ReplyPayload(BaseModel):
    body_text: str
    from_alias: str = ""
    ai_draft_used: bool = False
    resolve_thread: bool = False
    save_as_style_sample: bool = False
    record_only: bool = False


@router.post("/threads/{thread_id}/reply")
async def reply_thread_endpoint(
    thread_id: int,
    body: ReplyPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    if not body.body_text.strip():
        raise HTTPException(status_code=400, detail="回覆內容不能為空")
    settings = get_settings()
    try:
        detail = get_thread_detail(thread_id, mark_read=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    thread = detail["thread"]
    channel = thread["channel"]
    ext_msg_id = ""
    delivered_via = "local_record"

    if not body.record_only:
        if channel == "gmail" and gmail_connected(settings):
            sent = await send_gmail_reply(settings, thread, body.body_text, from_alias=body.from_alias)
            ext_msg_id = sent.get("external_message_id", "")
            delivered_via = "gmail"
        elif channel == "whatsapp" and ycloud_is_configured(settings):
            sent = await send_ycloud_whatsapp_reply(settings, thread, body.body_text)
            ext_msg_id = sent.get("external_message_id", "")
            delivered_via = "whatsapp_ycloud"
        elif channel in {"whatsapp", "instagram", "messenger"}:
            has_creds = (
                (channel == "whatsapp" and settings.whatsapp_phone_number_id and settings.whatsapp_access_token)
                or (channel in {"instagram", "messenger"} and settings.meta_page_access_token)
            )
            if has_creds:
                sent = await send_meta_reply(settings, thread, body.body_text)
                ext_msg_id = sent.get("external_message_id", "")
                delivered_via = channel

    msg = record_outbound_message(
        thread_id=thread_id,
        body_text=body.body_text,
        actor_email=user.email,
        actor_name=user.name,
        external_message_id=ext_msg_id,
        ai_draft_used=body.ai_draft_used,
        resolve_thread=body.resolve_thread,
    )

    # Continuous shared-brain AI learning when CS approves saving this reply as a gold sample
    if body.save_as_style_sample and len(body.body_text.strip()) >= 15:
        import re

        last_in = next((m["body_text"] for m in reversed(detail["messages"]) if m["direction"] == "in"), "")
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", body.body_text))
        add_style_sample(
            channel=channel,
            customer_snippet=(thread.get("subject") or last_in)[:200],
            staff_reply=body.body_text.strip()[:800],
            staff_name=user.name,
            language="zh" if has_cjk else "en",
        )

    return {"message": msg, "delivered_via": delivered_via}


class AiDraftPayload(BaseModel):
    tone: str = "standard"
    extra_note: str = ""


@router.post("/threads/{thread_id}/ai-draft")
async def ai_draft_for_thread(
    thread_id: int,
    body: AiDraftPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    settings = get_settings()
    try:
        return await prepare_thread_ai_draft(
            settings=settings,
            thread_id=thread_id,
            tone=body.tone,
            extra_note=body.extra_note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/threads/pre-draft")
async def pre_draft_open_threads_endpoint(
    channel: str = Query(default="all"),
    limit: int = Query(default=12, ge=1, le=25),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Batch pre-generate ready-to-review AI reply drafts for open (未回覆) threads (human-check before send)."""
    return await batch_prepare_open_drafts(get_settings(), channel=channel, limit=limit)


class ScratchpadDraftPayload(BaseModel):
    customer_text: str
    channel: str = "whatsapp"
    tone: str = "standard"
    customer_name: str = ""
    customer_phone: str = ""
    customer_email: str = ""
    extra_note: str = ""


@router.post("/scratchpad-draft")
async def ai_scratchpad_draft(
    body: ScratchpadDraftPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Quick AI Reply Scratchpad: paste any WhatsApp/IG message -> auto-match Shopify orders -> draft reply."""
    if not body.customer_text.strip():
        raise HTTPException(status_code=400, detail="請先貼上客人查詢內容")
    settings = get_settings()
    matched_orders = find_matching_orders(
        customer_email=body.customer_email,
        customer_phone=body.customer_phone,
        text=body.customer_text,
        limit=5,
    )
    res = await generate_reply_draft(
        settings=settings,
        customer_text=body.customer_text,
        channel=body.channel,
        tone=body.tone,
        customer_name=body.customer_name,
        matched_orders=matched_orders,
        extra_note=body.extra_note,
    )
    return {**res, "matched_orders": matched_orders}


class ConfirmPaymentPayload(BaseModel):
    shopify_order_id: str
    sync_to_sheet: bool = True


@router.post("/threads/{thread_id}/confirm-payment")
async def confirm_payment_proof_endpoint(
    thread_id: int,
    body: ConfirmPaymentPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """1-click Payment Proof confirmation: mark matched order PAID, mirror to AppSheet, & draft confirmation reply."""
    settings = get_settings()
    try:
        detail = get_thread_detail(thread_id, mark_read=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE shopify_order_id = ?",
            (body.shopify_order_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到指定的 Shopify 訂單")
        old_status = row["payment_status"]
        conn.execute(
            "UPDATE orders SET payment_status = 'PAID', updated_at = ? WHERE shopify_order_id = ?",
            (now, body.shopify_order_id),
        )
        log_audit(
            conn,
            actor_email=user.email,
            action="payment_proof_confirmed",
            target_type="order",
            target_id=body.shopify_order_id,
            before={"payment_status": old_status},
            after={"payment_status": "PAID", "inbox_thread_id": thread_id},
        )
        updated_order = dict(
            conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (body.shopify_order_id,)).fetchone()
        )

    sheet_sync = None
    if body.sync_to_sheet:
        try:
            sheet_sync = await upsert_order_to_appsheet_google_sheet(updated_order, settings)
        except Exception as exc:
            sheet_sync = {"synced": False, "status": "error", "detail": str(exc)}

    draft_res = await generate_reply_draft(
        settings=settings,
        customer_text=f"客人已提交入數證明，訂單 {updated_order['order_name']} 已確認付款。",
        channel=detail["thread"]["channel"],
        tone="payment_confirmed",
        customer_name=detail["thread"].get("customer_name") or updated_order.get("customer_name") or "",
        matched_orders=[updated_order],
    )
    return {
        "order": updated_order,
        "sheet_sync": sheet_sync,
        "confirmation_draft": draft_res["draft"],
    }


def _assert_attachment_belongs_to_synced_cs_inbox(external_message_id: str) -> None:
    """Hard privacy guard: only allow fetching attachments for CS messages already verified & stored in SQLite."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM inbox_messages WHERE external_message_id = ? LIMIT 1",
            (external_message_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail="僅限存取已同步的客服查詢附件")


@router.get("/attachments/{external_message_id}/{attachment_id}")
async def proxy_gmail_attachment(
    external_message_id: str,
    attachment_id: str,
    mime_type: str = Query(default="application/octet-stream"),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    _assert_attachment_belongs_to_synced_cs_inbox(external_message_id)
    settings = get_settings()
    try:
        data = await fetch_gmail_attachment_bytes(settings, external_message_id, attachment_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"讀取附件失敗：{exc}") from exc
    return Response(content=data, media_type=mime_type)


@router.post("/attachments/{external_message_id}/{attachment_id}/analyze")
async def analyze_gmail_payment_proof(
    external_message_id: str,
    attachment_id: str,
    mime_type: str = Query(default="image/jpeg"),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    _assert_attachment_belongs_to_synced_cs_inbox(external_message_id)
    settings = get_settings()
    data = await fetch_gmail_attachment_bytes(settings, external_message_id, attachment_id)
    return await analyze_payment_proof_image(settings, data, mime_type=mime_type)


@router.get("/media/{filename}")
def serve_cached_inbox_media(
    filename: str,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> FileResponse:
    """Serve locally cached WhatsApp / Meta media with native HTTP Range support for audio/video."""
    settings = get_settings()
    path = resolve_cached_media_path(settings, filename)
    if not path:
        raise HTTPException(status_code=404, detail="媒體檔案不存在或已過期")
    mime = guess_mime_from_filename(path.name)
    return FileResponse(
        path=path,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.post("/media/{filename}/analyze")
async def analyze_cached_media_payment_proof(
    filename: str,
    mime_type: str = Query(default=""),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Run Gemini Vision OCR on a cached WhatsApp / IG / FB payment-proof image."""
    settings = get_settings()
    path = resolve_cached_media_path(settings, filename)
    if not path:
        raise HTTPException(status_code=404, detail="媒體檔案不存在或已過期")
    data = path.read_bytes()
    resolved_mime = (mime_type or "").strip() or guess_mime_from_filename(path.name, "image/jpeg")
    return await analyze_payment_proof_image(settings, data, mime_type=resolved_mime)


@router.get("/messages/{message_id}/attachments/{att_idx}")
async def serve_or_cache_message_attachment(
    message_id: int,
    att_idx: int,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> FileResponse:
    """On-demand lazy cache-and-serve fallback for a remote attachment on `inbox_messages`."""
    import json as _json

    settings = get_settings()
    await cache_message_attachments(message_id, settings)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT attachments_json FROM inbox_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="找不到訊息")
    try:
        atts = _json.loads(row["attachments_json"] or "[]")
    except Exception:
        atts = []
    if att_idx < 0 or att_idx >= len(atts) or not isinstance(atts[att_idx], dict):
        raise HTTPException(status_code=404, detail="找不到附件")
    att = atts[att_idx]
    cf = str(att.get("cached_file") or "").strip()
    path = resolve_cached_media_path(settings, cf) if cf else None
    if not path:
        raise HTTPException(status_code=410, detail="媒體連結已過期，請於手機 App 查看")
    mime = (str(att.get("mime_type") or "").split(";", 1)[0].strip()) or guess_mime_from_filename(path.name)
    return FileResponse(
        path=path,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=86400"},
    )


# ---------- Gmail OAuth & Sync ----------
@router.get("/gmail/auth-url")
def get_gmail_oauth_url(
    request: Request,
    _user: AuthenticatedUser = Depends(require_roles("admin")),
) -> dict[str, str]:
    settings = get_settings()
    if not gmail_oauth_client_ready(settings):
        raise HTTPException(status_code=400, detail="尚未上載 gmail_oauth_client.json 至伺服器")
    redirect_uri = str(request.base_url).rstrip("/") + "/api/inbox/gmail/oauth-callback"
    return {"auth_url": build_gmail_auth_url(settings, redirect_uri)}


@router.get("/gmail/oauth-callback")
async def gmail_oauth_callback(
    request: Request,
    code: str = Query(...),
) -> HTMLResponse:
    settings = get_settings()
    redirect_uri = str(request.base_url).rstrip("/") + "/api/inbox/gmail/oauth-callback"
    await exchange_gmail_code(settings, code, redirect_uri)
    return HTMLResponse(
        "<html><body style='font-family:sans-serif;padding:40px;text-align:center;'>"
        "<h2>Gmail 連線成功！</h2><p>請返回 GrainCS 統一收件箱並按「同步郵件」。</p>"
        "<script>setTimeout(()=>window.location.href='/inbox',1200)</script></body></html>"
    )


@router.post("/gmail/sync")
async def trigger_gmail_sync(
    max_results: int = Query(default=100, ge=5, le=150),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    return await sync_gmail_inbox(get_settings(), max_results=max_results)


@router.post("/gmail/cleanup")
def trigger_gmail_cleanup(
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Re-filter already-synced unreplied Gmail threads and remove automated/vendor notifications."""
    return purge_non_customer_gmail_threads(get_settings())


@router.post("/whatsapp/sync-contacts")
async def trigger_whatsapp_sync_contacts(
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Sync real WhatsApp contact names from phone book + YCloud Contacts directory + Shopify orders DB."""
    return await sync_ycloud_contact_names(get_settings())


@router.post("/whatsapp/import-contacts")
async def import_whatsapp_phone_contacts_endpoint(
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Import phone address-book contacts (.vcf vCard from iPhone/iCloud or .csv from Google Contacts)
    into local SQLite and immediately rename matching WhatsApp chats.
    """
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上載檔案為空")
    return import_phone_contacts(
        content=content,
        filename=file.filename or "contacts.vcf",
        actor_email=user.email,
    )


@router.post("/gmail/learn-style")
async def trigger_gmail_learn_style(
    years_back: int = Query(default=3, ge=1, le=5),
    sender_filter: str = Query(default=""),
    reset_existing: bool = Query(default=True),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    return await learn_style_from_sent_gmail(
        get_settings(),
        years_back=years_back,
        sender_filter=sender_filter,
        reset_existing=reset_existing,
    )


@router.post("/gmail/disconnect")
def trigger_gmail_disconnect(
    clear_threads: bool = Query(default=True),
    _user: AuthenticatedUser = Depends(require_roles("admin")),
) -> dict[str, Any]:
    return disconnect_gmail(get_settings(), clear_threads=clear_threads)


# ---------- Knowledge Base, CS Quick Reply Sheet & Shopify Products ----------
@router.get("/kb")
def get_kb_list(
    q: str = Query(default=""),
    category: str = Query(default=""),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return {"entries": list_kb_entries(q=q, category=category)}


class KbEntryPayload(BaseModel):
    id: int | None = None
    category: str = "general"
    title: str
    shortcut: str = ""
    content_zh: str = ""
    content_en: str = ""
    tags: str = ""
    enabled: bool = True


@router.put("/kb")
def upsert_kb_endpoint(
    body: KbEntryPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        saved = save_kb_entry(
            entry_id=body.id,
            category=body.category,
            title=body.title,
            shortcut=body.shortcut,
            content_zh=body.content_zh,
            content_en=body.content_en,
            tags=body.tags,
            enabled=body.enabled,
            actor_email=user.email,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"entry": saved}


@router.delete("/kb/{entry_id}")
def delete_kb_endpoint(
    entry_id: int,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        delete_kb_entry(entry_id, user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": entry_id}


@router.post("/kb/sync-sheet")
async def sync_kb_google_sheet_endpoint(
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        return await sync_cs_quick_reply_sheet(get_settings())
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"同步 CS Quick Reply 試算表失敗（請確認已分享給 Service Account）：{exc}") from exc


@router.get("/products")
def get_products_endpoint(
    q: str = Query(default=""),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return {"products": list_shopify_products(q=q)}


@router.post("/products/sync")
async def sync_products_endpoint(
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        return await sync_shopify_products(get_settings())
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"同步 Shopify 產品目錄失敗：{exc}") from exc


@router.post("/products/import-catalog")
async def import_product_catalog_endpoint(
    file: UploadFile = File(...),
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Import an in-store Bread / Cake Product Catalog (.pdf, .xlsx, or .csv) into the AI product brain."""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上載檔案為空")
    try:
        return await import_product_catalog(
            content=content,
            filename=file.filename or "catalog.pdf",
            settings=get_settings(),
            actor_email=user.email,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"匯入產品目錄失敗：{exc}") from exc


@router.delete("/products/{product_id}")
def delete_product_endpoint(
    product_id: str,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        delete_product(product_id, user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": product_id}


@router.post("/meta/sync")
async def sync_meta_inbox_endpoint(
    limit_per_platform: int = Query(default=20, ge=3, le=50),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Pull recent FB Messenger and Instagram DM conversations & history via Meta Graph API."""
    try:
        return await sync_meta_conversations(get_settings(), limit_per_platform=limit_per_platform)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"同步 IG / FB 對話失敗：{exc}") from exc


@router.post("/whatsapp/learn-style")
async def trigger_whatsapp_learn_style(
    max_samples: int = Query(default=50, ge=5, le=80),
    reset_existing: bool = Query(default=True),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Learn authentic customer-facing WhatsApp CS tone (strictly excluding internal staff/shop chats)."""
    return await learn_style_from_whatsapp_threads(
        settings=get_settings(),
        max_samples=max_samples,
        reset_existing=reset_existing,
    )


@router.get("/style-samples")
def get_style_samples_endpoint(
    channel: str = Query(default="all"),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    wa_count = len(list_style_samples(channel="whatsapp", limit=150))
    gm_count = len(list_style_samples(channel="gmail", limit=150))
    return {
        "samples": list_style_samples(channel="" if channel == "all" else channel, limit=100),
        "counts": {
            "all": wa_count + gm_count,
            "whatsapp": wa_count,
            "gmail": gm_count,
        },
    }


class StyleSamplePayload(BaseModel):
    channel: str = "gmail"
    customer_snippet: str = ""
    staff_reply: str
    staff_name: str = ""
    language: str = "zh"


@router.post("/style-samples")
def create_style_sample_endpoint(
    body: StyleSamplePayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        saved = add_style_sample(
            channel=body.channel,
            customer_snippet=body.customer_snippet,
            staff_reply=body.staff_reply,
            staff_name=body.staff_name,
            language=body.language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"sample": saved}


@router.delete("/style-samples/{sample_id}")
def delete_style_sample_endpoint(
    sample_id: int,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    delete_style_sample(sample_id)
    return {"deleted": sample_id}


@router.post("/style-samples/import-mbox")
async def import_style_samples_mbox_endpoint(
    file: UploadFile = File(...),
    max_samples: int = Query(default=35, ge=5, le=80),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上載檔案為空")
    return import_style_samples_from_mbox(content, get_settings(), max_samples=max_samples)


class ManualThreadPayload(BaseModel):
    channel: str = "whatsapp"
    customer_name: str = ""
    customer_email: str = ""
    customer_phone: str = ""
    subject: str = ""
    body_text: str


@router.post("/threads/manual")
def create_manual_thread_endpoint(
    body: ManualThreadPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Allow CS to log an ad-hoc phone/WhatsApp inquiry into the unified inbox."""
    if not body.body_text.strip():
        raise HTTPException(status_code=400, detail="查詢內容不能為空")
    import uuid

    ext_id = f"manual_{uuid.uuid4().hex[:10]}"
    res = upsert_inbound_message(
        channel=body.channel.strip().lower() or "whatsapp",
        external_thread_id=ext_id,
        external_message_id=f"{ext_id}_1",
        sender_name=body.customer_name or "客人",
        sender_address=body.customer_email or body.customer_phone or "manual",
        body_text=body.body_text,
        subject=body.subject,
        customer_email=body.customer_email,
        customer_phone=body.customer_phone,
    )
    return res
