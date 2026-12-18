"""Phase 3 AI Reply Co-Pilot powered by Gemini 4 Hydrogen (configurable via GEMINI_MODEL).

Grounds every reply draft in:
  1. Live CS Quick Reply templates & Bakery Knowledge Base (kb_entries)
  2. Live Shopify Product Catalog (prices, sizes, variants, descriptions)
  3. Matched live Shopify Orders (pickup date, shop, items, payment status, birthday plate)
  4. Learned real past CS staff tone samples (inbox_style_samples)
Never auto-sends — always generates a draft for CS human review & 1-click edit/send.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

from backend.config import AppSettings
from backend.db import get_conn
from backend.services.gemini_client import gemini_is_configured, generate_gemini_content
from backend.services.inbox_service import get_thread_detail, save_thread_ai_draft
from backend.services.kb_service import search_relevant_context

CHANNEL_STYLE_RULES = {
    "whatsapp": (
        "【渠道格式：WhatsApp 即時通訊】\n"
        "- 採用自然親切的香港 WhatsApp 客服語氣（簡潔直接、易於手機閱讀，一般 2 至 5 句即可）。\n"
        "- **嚴禁使用正式電郵格式**（切勿寫『Dear Sir/Madam』、『敬啟者』、『Best regards』、『此致』或『客服部謹啟』等電郵結尾署名）。\n"
        "- 可參考本店真實 WhatsApp 過往回覆的用字、節奏與禮貌收尾。"
    ),
    "gmail": (
        "【渠道格式：Gmail 客服電郵】\n"
        "- 採用專業有禮、結構清晰的電郵格式（親切稱呼 → 清晰分段回覆 → 禮貌結尾及公司客服團隊署名）。\n"
        "- 優先模仿本店真實過往 Gmail 客服郵件的措辭與段落節奏。"
    ),
}

TONE_INSTRUCTIONS = {
    "standard": "使用親切自然、專業有禮的香港繁體中文書面語（若客人以英文查詢，則以親切自然的香港英文回覆）。",
    "warmer": "語氣更加溫暖親切、貼心（如香港手工麵包店熟客客服），保持真誠禮貌。",
    "shorter": "精簡扼要（2至4句），適合 WhatsApp / IG DM 快速閱讀，直接答中重點。",
    "english": "Reply in warm, polite, natural Hong Kong English regardless of the customer's language.",
    "with_addresses": "回覆重點之餘，順便附上相關分店資料、營業時間或取貨須知（參考知識庫）。",
    "payment_confirmed": "禮貌確認已收到客人的轉數快/PayMe/銀行入數證明，並重申已確認的訂單編號、取貨日期及分店，祝對方用餐愉快。",
}


def _detect_english(text: str) -> bool:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    latin = len(re.findall(r"[A-Za-z]", text or ""))
    return latin > 20 and cjk < 4


def _build_grounded_prompt(
    *,
    settings: AppSettings,
    customer_text: str,
    channel: str,
    tone: str,
    customer_name: str,
    matched_orders: list[dict[str, Any]],
    extra_note: str = "",
) -> tuple[str, dict[str, Any]]:
    ctx = search_relevant_context(customer_text, channel=channel, kb_limit=8, prod_limit=14, style_limit=6)
    tone_rule = TONE_INSTRUCTIONS.get(tone, TONE_INSTRUCTIONS["standard"])
    ch_low = (channel or "gmail").strip().lower()
    channel_rule = CHANNEL_STYLE_RULES["gmail"] if ch_low == "gmail" else CHANNEL_STYLE_RULES["whatsapp"]
    channel_label = {
        "gmail": "Gmail 電郵",
        "instagram": "Instagram DM",
        "messenger": "Facebook Messenger",
    }.get(ch_low, "WhatsApp 即時訊息")

    kb_block = "\n".join(
        f"- [{e['category']}] {e['title']}: {e['content_zh'] or e['content_en']}"
        + (f" (EN: {e['content_en']})" if e["content_zh"] and e["content_en"] else "")
        for e in ctx["kb_entries"]
    ) or "（暫無知識庫條目）"

    prod_block = "\n".join(
        f"- {p['title']} ({p['price_range']}) | 類別: {p['product_type']} | 簡介: {p['body_text'][:180]}"
        for p in ctx["products"]
    ) or "（暫未比對到特定網店產品）"

    order_block = "\n".join(
        f"- 訂單 {o['order_name']} | 狀態: {o['payment_status']} / {o['fulfillment_status']} | "
        f"取貨/送貨: {o['pickup_date']} {o['time_slot']} @ {o['shop_label']} | "
        f"項目: {str(o['display_items']).replace(chr(10), ', ')} | 生日牌: {o['birthday_plate'] or '無'}"
        for o in matched_orders[:4]
    ) or "（未有匹配訂單）"

    style_block = "\n".join(
        f"真實過往 {channel_label} 回覆 {i + 1}（{s['staff_name'] or 'CS'} / 客人查詢：{s['customer_snippet'] or '一般查詢'}）：\n{s['staff_reply'][:380]}"
        for i, s in enumerate(ctx["style_samples"][:6])
    ) or f"（尚未匯入 {channel_label} 過往回覆範本，請依上方渠道格式自然作答）"

    prompt = (
        f"你是 {settings.company_name}（香港手工麵包及西餅店）的專屬資深客戶服務同事。\n"
        f"請為以下來自 {channel_label} 的客人查詢撰寫一則可直接發送的回覆草稿。\n\n"
        f"{channel_rule}\n\n"
        "【核心規則】\n"
        f"1. {tone_rule}\n"
        f"2. 語氣與措辭請**最優先模仿【本店真實過往 {channel_label} 回覆】**（只學同渠道風格，切勿混用電郵與 WhatsApp 語氣）。\n"
        "3. 【快捷回覆試算表】僅作為次要事實/結構參考，切勿生硬照抄或引用過時/季節性優惠。\n"
        "4. 嚴格根據【實時訂單】與【產品目錄】作答，切勿虛構未提供的價錢、分店地址或承諾。\n"
        "5. 如涉及退款、嚴重投訴或需要人手確認的特殊要求，請用禮貌語氣先致歉並說明同事正即時跟進。\n"
        "6. 只輸出回覆正文，不要加上『草稿：』、『回覆如下：』等前綴。\n\n"
        f"【客人名稱】{customer_name or '客人'}\n"
        f"【對話內容】\n{customer_text}\n\n"
        f"【客戶相關 Shopify 實時訂單】\n{order_block}\n\n"
        f"【最優先參考：本店真實過往 {channel_label} 客服回覆（語氣與做法黃金範本）】\n{style_block}\n\n"
        f"【相關 Shopify 產品資料】\n{prod_block}\n\n"
        f"【次要參考：快捷回覆與 FAQ（僅作輔助，請靈活改寫）】\n{kb_block}\n"
    )
    if extra_note.strip():
        prompt += f"\n【客服同事額外指示】\n{extra_note.strip()}\n"

    return prompt, {
        "kb_count": len(ctx["kb_entries"]),
        "product_count": len(ctx["products"]),
        "order_count": len(matched_orders),
        "style_count": len(ctx["style_samples"]),
        "top_kb": ctx["kb_entries"][:2],
    }


def _fallback_template_draft(
    *,
    settings: AppSettings,
    customer_text: str,
    tone: str,
    customer_name: str,
    matched_orders: list[dict[str, Any]],
    top_kb: list[dict[str, Any]],
) -> str:
    """Helpful local draft when GEMINI_API_KEY is not configured yet."""
    is_en = tone == "english" or (tone != "payment_confirmed" and _detect_english(customer_text))
    greet_name = f" {customer_name}" if customer_name and customer_name != "客人" else ""

    if tone == "payment_confirmed" and matched_orders:
        o = matched_orders[0]
        if is_en:
            return (
                f"Hi{greet_name},\n\n"
                f"Thank you! We have received your payment proof and confirmed your order {o['order_name']} "
                f"({o['pickup_date']} {o['time_slot']} @ {o['shop_label']}).\n\n"
                f"We look forward to serving you!\nBest regards,\n{settings.company_name} CS Team"
            )
        return (
            f"你好{greet_name}！\n\n"
            f"多謝你的回覆，我們已收到你的入數證明，並已確認訂單 {o['order_name']}（取貨日期：{o['pickup_date']} {o['time_slot']}，地點：{o['shop_label']}）。\n\n"
            f"如有任何疑問，歡迎隨時聯絡我們！\n{settings.company_name} 客服部"
        )

    if top_kb:
        chosen = top_kb[0]
        body = (chosen.get("content_en") or chosen.get("content_zh")) if is_en else (chosen.get("content_zh") or chosen.get("content_en"))
        if body:
            return body

    if matched_orders:
        o = matched_orders[0]
        if is_en:
            return (
                f"Hi{greet_name},\n\n"
                f"Thank you for contacting {settings.company_name}. Regarding your order {o['order_name']} "
                f"(scheduled for {o['pickup_date']} at {o['shop_label']}), we are checking this for you right away "
                f"and will follow up shortly.\n\nBest regards,\n{settings.company_name} CS Team"
            )
        return (
            f"你好{greet_name}！\n\n"
            f"多謝聯絡 {settings.company_name}。關於你的訂單 {o['order_name']}（{o['pickup_date']} · {o['shop_label']}），"
            f"我們已收到你的查詢，正在為你核實並盡快跟進回覆。\n\n{settings.company_name} 客服部"
        )

    if is_en:
        return (
            f"Hi{greet_name},\n\n"
            f"Thank you for reaching out to {settings.company_name}! We have received your inquiry and will get back to you shortly.\n\n"
            f"Best regards,\n{settings.company_name} CS Team"
        )
    return (
        f"你好{greet_name}！\n\n"
        f"多謝查詢 {settings.company_name}！我們已收到你的訊息，正在為你查詢詳情，稍後盡快回覆你。\n\n"
        f"{settings.company_name} 客服部"
    )


async def generate_reply_draft(
    *,
    settings: AppSettings,
    customer_text: str,
    channel: str = "gmail",
    tone: str = "standard",
    customer_name: str = "",
    matched_orders: list[dict[str, Any]] | None = None,
    extra_note: str = "",
) -> dict[str, Any]:
    """Generate a grounded CS reply draft using Gemini 4 Hydrogen (or smart local fallback)."""
    orders = matched_orders or []
    prompt, meta = _build_grounded_prompt(
        settings=settings,
        customer_text=customer_text,
        channel=channel,
        tone=tone,
        customer_name=customer_name,
        matched_orders=orders,
        extra_note=extra_note,
    )

    if gemini_is_configured(settings):
        try:
            draft, engine = await generate_gemini_content(
                settings,
                parts=[{"text": prompt}],
                temperature=0.35,
                timeout=30.0,
            )
            if draft:
                return {
                    "draft": draft,
                    "engine": engine,
                    "context_used": {
                        "kb_count": meta["kb_count"],
                        "product_count": meta["product_count"],
                        "order_count": meta["order_count"],
                        "style_count": meta["style_count"],
                    },
                }
        except Exception as exc:
            fallback = _fallback_template_draft(
                settings=settings,
                customer_text=customer_text,
                tone=tone,
                customer_name=customer_name,
                matched_orders=orders,
                top_kb=meta["top_kb"],
            )
            return {
                "draft": fallback,
                "engine": "fallback",
                "warning": f"Gemini 暫時無法連線（已改用本地範本）：{exc}",
                "context_used": {
                    "kb_count": meta["kb_count"],
                    "product_count": meta["product_count"],
                    "order_count": meta["order_count"],
                    "style_count": meta["style_count"],
                },
            }

    fallback = _fallback_template_draft(
        settings=settings,
        customer_text=customer_text,
        tone=tone,
        customer_name=customer_name,
        matched_orders=orders,
        top_kb=meta["top_kb"],
    )
    return {
        "draft": fallback,
        "engine": "template_fallback",
        "warning": "尚未啟用 Vertex AI 或 GEMINI_API_KEY（已使用本地快捷回覆與訂單資料生成草稿）",
        "context_used": {
            "kb_count": meta["kb_count"],
            "product_count": meta["product_count"],
            "order_count": meta["order_count"],
            "style_count": meta["style_count"],
        },
    }


async def analyze_payment_proof_image(
    settings: AppSettings,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
) -> dict[str, Any]:
    """Use Gemini 4 Hydrogen Vision to extract amount, date, payment method & reference from a bank/FPS/PayMe slip."""
    if not gemini_is_configured(settings):
        return {"analyzed": False, "detail": "請先啟用 Vertex AI 或設定 GEMINI_API_KEY 以啟用 AI 讀取入數紙功能"}

    b64 = base64.b64encode(image_bytes).decode("ascii")
    raw, engine = await generate_gemini_content(
        settings,
        parts=[
            {
                "text": (
                    "請從這張香港轉數快(FPS)/PayMe/銀行轉帳入數證明截圖中提取資料，並只回傳嚴格 JSON：\n"
                    '{"method":"FPS|PayMe|Bank|Unknown","amount_hkd":0,"date":"","reference":"","payer":"","notes":""}'
                )
            },
            {"inlineData": {"mimeType": mime_type, "data": b64}},
        ],
        response_mime_type="application/json",
        temperature=0.0,
        timeout=30.0,
    )
    parsed = json.loads(raw)
    return {"analyzed": True, "engine": engine, "result": parsed}


async def prepare_thread_ai_draft(
    settings: AppSettings,
    thread_id: int,
    *,
    tone: str = "standard",
    extra_note: str = "",
) -> dict[str, Any]:
    """Generate and persist a channel-grounded AI reply draft on a thread (human-check before send)."""
    detail = get_thread_detail(thread_id, mark_read=False)
    thread = detail["thread"]
    convo_lines = []
    if thread.get("subject"):
        convo_lines.append(f"主旨: {thread['subject']}")
    for m in detail["messages"][-8:]:
        role = "客人" if m["direction"] == "in" else "客服"
        convo_lines.append(f"[{role}] {m['body_text']}")

    res = await generate_reply_draft(
        settings=settings,
        customer_text="\n".join(convo_lines),
        channel=thread["channel"],
        tone=tone,
        customer_name=thread.get("customer_name") or "",
        matched_orders=detail["matched_orders"],
        extra_note=extra_note,
    )
    if res.get("draft"):
        save_thread_ai_draft(
            thread_id,
            res["draft"],
            {
                "engine": res.get("engine"),
                "channel": thread["channel"],
                "context_used": res.get("context_used") or {},
            },
        )
    return res


async def batch_prepare_open_drafts(
    settings: AppSettings,
    *,
    channel: str = "all",
    limit: int = 12,
) -> dict[str, Any]:
    """Pre-generate ready-to-review AI drafts for open (未回覆) threads that don't have one yet."""
    clauses = ["status = 'open'", "(ai_draft IS NULL OR ai_draft = '')"]
    params: list[Any] = []
    if channel.strip() and channel != "all":
        clauses.append("channel = ?")
        params.append(channel.strip().lower())

    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id FROM inbox_threads WHERE {' AND '.join(clauses)} ORDER BY last_message_at DESC LIMIT ?",
            params + [min(max(limit, 1), 25)],
        ).fetchall()

    drafted = 0
    failed = 0
    for r in rows:
        try:
            res = await prepare_thread_ai_draft(settings, int(r["id"]))
            if res.get("draft"):
                drafted += 1
        except Exception:
            failed += 1

    return {
        "drafted": drafted,
        "failed": failed,
        "checked": len(rows),
        "status": "ok",
    }
