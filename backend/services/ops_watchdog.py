"""AI Ops Watchdog & Anomaly Scanner (v0.8.0).

Two-layer operational health monitor for GrainCS:
  - Layer 1 (Deterministic, $0, 100% exact):
      1. Sync Drift Audit: GrainCS SQLite <-> Zapiet Sync <-> Working File (with 1-click Auto-Heal)
      2. Channel Heartbeats: Shopify, Sheet sync, YCloud WhatsApp, Gmail, Meta IG/FB, M18 cut-off
      3. Production Qty Outlier Check: detects accidental numeric typos (e.g. 150 instead of 15)
  - Layer 2 (Vertex AI Gemini):
      4. Semantic Order-vs-Note & Linked Inbox Chat Contradiction Scanner (upcoming 72h orders)
      5. Plain-Cantonese executive health summary for the Dashboard
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from backend.config import AppSettings
from backend.db import get_conn, log_audit, log_sync, utc_now_iso
from backend.services.gemini_client import gemini_is_configured, generate_gemini_content
from backend.services.gmail_service import gmail_connected
from backend.services.google_sync import (
    _parse_sheet_date,
    batch_read_sheet_values,
    build_zapiet_sync_row,
    google_service_account_ready,
    upsert_order_to_appsheet_google_sheet,
)
from backend.services.production_qty_service import load_production_workbook
from backend.services.ycloud_service import ycloud_is_configured

HK_TZ = timezone(timedelta(hours=8))


def _hk_now() -> datetime:
    return datetime.now(HK_TZ)


def _norm_cmp(val: Any) -> str:
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]", "", str(val or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_plate_from_tag(tag_str: str) -> str:
    s = str(tag_str or "")
    pos = s.find("M=")
    if pos > 0:
        return s[:pos].rstrip(" ,").strip()
    return ""


async def _audit_sheet_sync_drift(settings: AppSettings, today_hk: date) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compare upcoming/recent SQLite orders against live 'Zapiet Sync' and 'Working File' tabs."""
    findings: list[dict[str, Any]] = []
    metrics = {"orders_checked": 0, "sheet_drift_count": 0, "sheet_audit_status": "skipped"}

    if not google_service_account_ready(settings) or not settings.order_summary_sheet_id:
        return findings, metrics

    start_s = (today_hk - timedelta(days=2)).isoformat()
    end_s = (today_hk + timedelta(days=14)).isoformat()

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM orders
            WHERE item_count > 0
              AND pickup_date BETWEEN ? AND ?
              AND LOWER(payment_status) NOT IN ('refunded', 'voided', 'cancelled')
            ORDER BY pickup_date ASC, order_number_int ASC
            LIMIT 120
            """,
            (start_s, end_s),
        ).fetchall()
    orders = [dict(r) for r in rows]
    metrics["orders_checked"] = len(orders)
    if not orders:
        metrics["sheet_audit_status"] = "ok"
        return findings, metrics

    tab = settings.order_summary_tab or "Zapiet Sync"
    try:
        vr = await batch_read_sheet_values(
            settings,
            settings.order_summary_sheet_id,
            [f"'{tab}'!A:K", "'Working File'!A:D"],
            value_render_option="FORMATTED_VALUE",
        )
    except Exception as exc:
        metrics["sheet_audit_status"] = f"error:{str(exc)[:120]}"
        findings.append(
            {
                "fingerprint": "channel_health:google_sheets_read_failed",
                "category": "channel_health",
                "severity": "critical",
                "title": "無法讀取 Google Sheets 進行同步巡檢",
                "detail": f"讀取「{tab}」或「Working File」失敗：{str(exc)[:180]}",
                "order_id": "",
                "order_name": "",
                "thread_id": None,
                "can_auto_heal": False,
            }
        )
        return findings, metrics

    zs_rows = vr[0].get("values") or [] if len(vr) > 0 else []
    wf_rows = vr[1].get("values") or [] if len(vr) > 1 else []

    zs_by_id: dict[str, list[tuple[int, list[str]]]] = {}
    zs_by_name: dict[str, list[tuple[int, list[str]]]] = {}
    for row_num, row in enumerate(zs_rows[1:], start=2):
        padded = [str(x or "").strip() for x in row] + [""] * max(0, 11 - len(row))
        if padded[0]:
            zs_by_id.setdefault(padded[0], []).append((row_num, padded))
        if padded[1]:
            zs_by_name.setdefault(padded[1], []).append((row_num, padded))

    wf_by_id: dict[str, list[str]] = {}
    wf_by_name: dict[str, list[str]] = {}
    for row in wf_rows[1:]:
        padded = [str(x or "").strip() for x in row] + [""] * max(0, 4 - len(row))
        if padded[0]:
            wf_by_id[padded[0]] = padded
        if padded[1]:
            wf_by_name[padded[1]] = padded

    for order in orders:
        oid = str(order["shopify_order_id"]).strip()
        oname = str(order["order_name"]).strip()
        expected = build_zapiet_sync_row(order)
        try:
            overrides = json.loads(order.get("manual_overrides_json") or "{}") or {}
        except Exception:
            overrides = {}

        matched_rows = zs_by_id.get(oid) or zs_by_name.get(oname) or []
        if not matched_rows:
            if settings.auto_mirror_sheet or overrides:
                findings.append(
                    {
                        "fingerprint": f"sync_drift:{oid}:missing_row",
                        "category": "sync_drift",
                        "severity": "critical",
                        "title": f"{oname} 尚未寫入 {tab} 試算表",
                        "detail": f"GrainCS 已有此訂單（{order.get('pickup_date')} · {order.get('shop_label')}），但「{tab}」找不到對應列，AppSheet 可能未顯示。",
                        "order_id": oid,
                        "order_name": oname,
                        "thread_id": None,
                        "can_auto_heal": True,
                    }
                )
            continue

        # Detect active duplicate rows in Zapiet Sync (ignoring rows already manually marked voided/cancelled)
        active_sheet_rows = [
            (rn, r) for rn, r in matched_rows if _norm_cmp(r[9]).lower() not in {"voided", "cancelled", "refunded"}
        ]
        if len(active_sheet_rows) > 1:
            row_nums_str = "、".join(f"第 {rn} 列" for rn, _ in active_sheet_rows)
            findings.append(
                {
                    "fingerprint": f"sync_drift:{oid}:duplicate_rows:{len(active_sheet_rows)}",
                    "category": "sync_drift",
                    "severity": "warning",
                    "title": f"{oname} 在 {tab} 出現 {len(active_sheet_rows)} 筆重複列",
                    "detail": f"於「{tab}」{row_nums_str} 重複出現此訂單，建議刪除或將多餘列標記為 voided，以免 AppSheet 重複顯示。",
                    "order_id": oid,
                    "order_name": oname,
                    "thread_id": None,
                    "can_auto_heal": False,
                }
            )

        # Prefer an active (non-voided) matching row for field comparison so manually-voided duplicate rows don't false-alarm
        zrow = active_sheet_rows[-1][1] if active_sheet_rows else matched_rows[-1][1]

        diffs: list[str] = []
        # Col C: Pick-up Date (normalize Google Sheets date formats like 2026/12/26 or 12/26/2026)
        sh_date = _parse_sheet_date(zrow[2]) or _norm_cmp(zrow[2])[:10]
        if _norm_cmp(expected[2]) and sh_date != _norm_cmp(expected[2])[:10]:
            diffs.append(f"取貨日期（系統 {expected[2]} ≠ Sheet {zrow[2] or '空'}）")
        # Col I: Customer Note (ignore empty-vs-empty after zero-width/control char normalization)
        exp_note = _norm_cmp(expected[8])
        sh_note = _norm_cmp(zrow[8])
        if exp_note != sh_note and (exp_note or sh_note):
            diffs.append(f"訂單備註未同步（系統「{exp_note[:36] or '空'}」≠ Sheet「{sh_note[:36] or '空'}」）")
        # Col J: Payment Status
        if _norm_cmp(expected[9]).lower() != _norm_cmp(zrow[9]).lower():
            diffs.append(f"付款狀態（系統 {expected[9]} ≠ Sheet {zrow[9] or '空'}）")
        # Col H: Birthday plate text inside Tag (don't false-alarm if staff already put it in Col I Note)
        exp_plate = _norm_cmp(order.get("birthday_plate"))
        sh_plate = _norm_cmp(_extract_plate_from_tag(zrow[7]))
        if exp_plate and exp_plate != sh_plate and exp_plate.lower() not in sh_note.lower():
            diffs.append(f"生日牌字句（系統「{exp_plate[:24]}」≠ Sheet「{sh_plate[:24] or '空'}」）")

        # Working File Col D delivery branch check
        shop_label = str(order.get("shop_label") or "").strip()
        wf_row = wf_by_id.get(oid) or wf_by_name.get(oname)
        needs_wf_check = bool(shop_label) and (
            ("送貨" in shop_label and shop_label != "1.SPK送貨") or ("shop_label" in overrides)
        )
        wf_mismatch = False
        if needs_wf_check and wf_row and _norm_cmp(wf_row[3]) != _norm_cmp(shop_label):
            diffs.append(f"Working File 送貨分店（系統 {shop_label} ≠ Sheet {wf_row[3] or '空'}）")
            wf_mismatch = True

        if diffs:
            fp_suffix = "|".join(sorted(d.split("（")[0] for d in diffs))
            findings.append(
                {
                    "fingerprint": f"sync_drift:{oid}:{fp_suffix}",
                    "category": "sync_drift",
                    "severity": "critical" if wf_mismatch else "warning",
                    "title": f"{oname} 與 AppSheet 試算表資料不一致",
                    "detail": "；".join(diffs),
                    "order_id": oid,
                    "order_name": oname,
                    "thread_id": None,
                    "can_auto_heal": True,
                }
            )

    metrics["sheet_drift_count"] = sum(1 for f in findings if f["category"] == "sync_drift")
    metrics["sheet_audit_status"] = "ok"
    return findings, metrics


def _audit_channel_heartbeats(settings: AppSettings, now_hk: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Inspect sync_log timestamps, recent failures, and daily M18 cut-off status."""
    findings: list[dict[str, Any]] = []
    now_utc = datetime.now(timezone.utc)
    cutoff_24h = (now_utc - timedelta(hours=24)).isoformat(timespec="seconds")

    with get_conn() as conn:
        def _latest_job(like_pat: str) -> dict[str, Any] | None:
            r = conn.execute(
                "SELECT job_name, status, detail, created_at FROM sync_log WHERE job_name LIKE ? ORDER BY id DESC LIMIT 1",
                (like_pat,),
            ).fetchone()
            return dict(r) if r else None

        def _recent_errors(like_pat: str) -> int:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM sync_log WHERE job_name LIKE ? AND status = 'error' AND created_at >= ?",
                    (like_pat, cutoff_24h),
                ).fetchone()[0]
            )

        last_shopify = _latest_job("shopify_reconcile") or _latest_job("webhook:orders/%")
        last_sheet = _latest_job("appsheet_sheet_sync")
        last_wa = _latest_job("webhook:ycloud:%")
        last_gmail = _latest_job("gmail_inbox_sync")
        sheet_errs = _recent_errors("appsheet_sheet_sync")

        today_s = now_hk.date().isoformat()
        yesterday_s = (now_hk.date() - timedelta(days=1)).isoformat()
        # M18 daily exports process yesterday's closed sales
        m18_uploaded = int(
            conn.execute(
                "SELECT COUNT(*) FROM m18_export_log WHERE target_date = ? AND status = 'uploaded'",
                (yesterday_s,),
            ).fetchone()[0]
        )

    def _age_hours(rec: dict[str, Any] | None) -> float | None:
        if not rec or not rec.get("created_at"):
            return None
        try:
            dt = datetime.fromisoformat(str(rec["created_at"]).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return round((now_utc - dt).total_seconds() / 3600.0, 1)
        except Exception:
            return None

    shopify_age = _age_hours(last_shopify)
    gmail_age = _age_hours(last_gmail)
    wa_age = _age_hours(last_wa)

    heartbeats = {
        "shopify": {
            "ok": bool(settings.shopify_store_domain and (shopify_age is None or shopify_age < 4.0)),
            "label": "Shopify",
            "last_at": (last_shopify or {}).get("created_at", ""),
        },
        "sheet": {
            "ok": bool(google_service_account_ready(settings) and sheet_errs == 0),
            "label": "AppSheet 試算表",
            "last_at": (last_sheet or {}).get("created_at", ""),
        },
        "whatsapp": {
            "ok": ycloud_is_configured(settings),
            "label": "WhatsApp",
            "last_at": (last_wa or {}).get("created_at", ""),
        },
        "gmail": {
            "ok": gmail_connected(settings),
            "label": "Gmail",
            "last_at": (last_gmail or {}).get("created_at", ""),
        },
        "meta": {
            "ok": bool(settings.meta_page_access_token),
            "label": "IG / FB",
            "last_at": "",
        },
    }

    if sheet_errs >= 2:
        findings.append(
            {
                "fingerprint": f"channel_health:sheet_errors:{today_s}",
                "category": "channel_health",
                "severity": "warning",
                "title": f"過去 24 小時有 {sheet_errs} 次試算表同步錯誤",
                "detail": f"最近一次錯誤：{(last_sheet or {}).get('detail', '')[:160]}",
                "order_id": "",
                "order_name": "",
                "thread_id": None,
                "can_auto_heal": False,
            }
        )

    if gmail_connected(settings) and gmail_age is not None and gmail_age > 6.0:
        findings.append(
            {
                "fingerprint": f"channel_health:gmail_stale:{today_s}",
                "category": "channel_health",
                "severity": "warning",
                "title": f"Gmail 客服信箱已逾 {int(gmail_age)} 小時未同步",
                "detail": "建議確認背景同步排程，或到 AI 統一收件箱按「同步郵件」。",
                "order_id": "",
                "order_name": "",
                "thread_id": None,
                "can_auto_heal": False,
            }
        )

    if ycloud_is_configured(settings) and wa_age is not None and wa_age > 48.0:
        findings.append(
            {
                "fingerprint": f"channel_health:wa_silent:{today_s}",
                "category": "channel_health",
                "severity": "warning",
                "title": f"WhatsApp 已超過 {int(wa_age)} 小時未收到新 Webhook",
                "detail": "請檢查 YCloud 後台確認 WhatsApp Coexistence 連線狀態是否仍為 Connected。",
                "order_id": "",
                "order_name": "",
                "thread_id": None,
                "can_auto_heal": False,
            }
        )

    # M18 daily submission cutoff check (yesterday's sales due by 14:30 HK time)
    if (now_hk.hour > 14 or (now_hk.hour == 14 and now_hk.minute >= 30)) and 0 < m18_uploaded < 15:
        findings.append(
            {
                "fingerprint": f"m18_cutoff:{yesterday_s}:{m18_uploaded}",
                "category": "m18_cutoff",
                "severity": "warning",
                "title": f"{yesterday_s} M18 每日匯出進度：{m18_uploaded} / 15",
                "detail": f"已過香港時間 14:30，尚有 {15 - m18_uploaded} 份分店 M18 檔案未標記已上傳。",
                "order_id": "",
                "order_name": "",
                "thread_id": None,
                "can_auto_heal": False,
            }
        )

    return findings, {"heartbeats": heartbeats, "m18_uploaded": m18_uploaded}


async def _audit_production_qty_outliers(settings: AppSettings) -> list[dict[str, Any]]:
    """Catch accidental extreme numeric typos in 分店熟包落貨表_v3 (e.g. 150 instead of 15)."""
    if not google_service_account_ready(settings) or not settings.production_qty_sheet_id:
        return []
    try:
        wb = await load_production_workbook(settings, force_refresh=False)
    except Exception:
        return []

    findings: list[dict[str, Any]] = []
    day_keys = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    day_zh = {"mon": "星期一", "tue": "星期二", "wed": "星期三", "thu": "星期四", "fri": "星期五", "sat": "星期六", "sun": "日/假"}

    for sc, sdata in (wb.get("shops") or {}).items():
        for prod in sdata.get("products") or []:
            vals = []
            for dk in day_keys:
                cell = (prod.get("cells") or {}).get(dk)
                if cell and not cell.get("locked") and cell.get("value") is not None and float(cell["value"]) > 0:
                    vals.append((dk, float(cell["value"]), str(cell.get("a1") or "")))
            if len(vals) < 4:
                continue
            med = statistics.median(v for _, v, _ in vals)
            if med < 5:
                continue
            for dk, v, a1 in vals:
                if v >= 60 and v >= med * 3.0:
                    pname = str(prod.get("name") or prod.get("sku") or "產品")
                    findings.append(
                        {
                            "fingerprint": f"qty_outlier:{sc}:{a1}:{int(v)}",
                            "category": "qty_outlier",
                            "severity": "warning",
                            "title": f"落貨表異常高數值：{sc} {pname} ({day_zh[dk]} = {int(v)})",
                            "detail": f"儲存格 {sc}!{a1} 數值為 {int(v)}，遠高於該產品平日中位數（約 {int(round(med))}），請確認是否手誤輸入。",
                            "order_id": "",
                            "order_name": "",
                            "thread_id": None,
                            "can_auto_heal": False,
                        }
                    )
                    if len(findings) >= 8:
                        return findings
    return findings


def _find_linked_inbox_messages_for_order(conn: Any, order: dict[str, Any]) -> tuple[int | None, list[dict[str, Any]]]:
    """Locate any recent Unified Inbox thread matching this order by matched_order_id, phone, email, or #order_name."""
    oid = str(order["shopify_order_id"]).strip()
    oname = str(order["order_name"]).strip()
    email = str(order.get("customer_email") or "").strip().lower()
    digits = re.sub(r"\D", "", str(order.get("customer_phone") or ""))
    tail = digits[-8:] if len(digits) >= 8 else ""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat(timespec="seconds")

    thread = conn.execute(
        "SELECT id, channel, customer_name FROM inbox_threads WHERE matched_order_id = ? AND last_message_at >= ? ORDER BY last_message_at DESC LIMIT 1",
        (oid, cutoff),
    ).fetchone()

    if not thread and tail:
        thread = conn.execute(
            """
            SELECT id, channel, customer_name FROM inbox_threads
            WHERE last_message_at >= ?
              AND (
                REPLACE(REPLACE(REPLACE(customer_phone, ' ', ''), '-', ''), '+', '') LIKE ?
                OR REPLACE(REPLACE(REPLACE(customer_handle, ' ', ''), '-', ''), '+', '') LIKE ?
              )
            ORDER BY last_message_at DESC LIMIT 1
            """,
            (cutoff, f"%{tail}", f"%{tail}"),
        ).fetchone()

    if not thread and email:
        thread = conn.execute(
            "SELECT id, channel, customer_name FROM inbox_threads WHERE LOWER(customer_email) = ? AND last_message_at >= ? ORDER BY last_message_at DESC LIMIT 1",
            (email, cutoff),
        ).fetchone()

    if not thread and oname:
        msg_hit = conn.execute(
            """
            SELECT m.thread_id FROM inbox_messages m
            JOIN inbox_threads t ON t.id = m.thread_id
            WHERE m.body_text LIKE ? AND m.created_at >= ?
            ORDER BY m.id DESC LIMIT 1
            """,
            (f"%{oname}%", cutoff),
        ).fetchone()
        if msg_hit:
            thread = conn.execute(
                "SELECT id, channel, customer_name FROM inbox_threads WHERE id = ?",
                (int(msg_hit["thread_id"]),),
            ).fetchone()

    if not thread:
        return None, []

    tid = int(thread["id"])
    msgs = conn.execute(
        """
        SELECT id, direction, sender_name, body_text, created_at
        FROM inbox_messages
        WHERE thread_id = ? AND created_at >= ?
        ORDER BY id DESC
        LIMIT 6
        """,
        (tid, cutoff),
    ).fetchall()
    ordered = [dict(m) for m in reversed(msgs)]
    return tid, ordered


async def _audit_orders_with_gemini(
    settings: AppSettings,
    today_hk: date,
    existing_findings_summary: list[str],
    *,
    allow_cache_skip: bool = False,
) -> tuple[list[dict[str, Any]], str, str, int, str, bool]:
    """Run Vertex AI Gemini semantic contradiction audit on upcoming 72-hour orders.

    Returns (findings, summary_zh, engine_label, orders_scanned, ai_input_hash, skipped_cached).
    On scheduled runs, skips Gemini ($0) when no upcoming order or linked chat changed since last scan.
    """
    if not gemini_is_configured(settings):
        return [], "", "deterministic_only", 0, "", False

    start_s = today_hk.isoformat()
    end_s = (today_hk + timedelta(days=3)).isoformat()

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM orders
            WHERE item_count > 0
              AND pickup_date BETWEEN ? AND ?
              AND LOWER(fulfillment_status) != 'fulfilled'
              AND LOWER(payment_status) NOT IN ('refunded', 'voided', 'cancelled')
            ORDER BY pickup_date ASC, order_number_int ASC
            LIMIT 40
            """,
            (start_s, end_s),
        ).fetchall()

        order_contexts: list[dict[str, Any]] = []
        order_meta_by_name: dict[str, dict[str, Any]] = {}
        for r in rows:
            o = dict(r)
            tid, msgs = _find_linked_inbox_messages_for_order(conn, o)
            has_unstructured = bool(
                _norm_cmp(o.get("customer_note"))
                or _norm_cmp(o.get("internal_note"))
                or _norm_cmp(o.get("birthday_plate"))
                or msgs
            )
            if not has_unstructured:
                continue
            last_msg_id = int(msgs[-1]["id"]) if msgs else 0
            order_meta_by_name[str(o["order_name"]).strip()] = {
                "order_id": str(o["shopify_order_id"]),
                "updated_at": str(o.get("updated_at") or ""),
                "thread_id": tid,
                "last_msg_id": last_msg_id,
            }
            order_contexts.append(
                {
                    "order_name": o["order_name"],
                    "pickup_date": o["pickup_date"],
                    "time_slot": o["time_slot"],
                    "fulfillment_method": o["fulfillment_method"],
                    "shop_label": o["shop_label"],
                    "payment_status": o["payment_status"],
                    "display_items": str(o.get("display_items") or "")[:160],
                    "birthday_plate": _norm_cmp(o.get("birthday_plate"))[:100],
                    "customer_note": _norm_cmp(o.get("customer_note"))[:220],
                    "internal_note": _norm_cmp(o.get("internal_note"))[:160],
                    "delivery_address": _norm_cmp(o.get("delivery_address"))[:140],
                    "linked_inbox_messages": [
                        {
                            "dir": m["direction"],
                            "at": str(m["created_at"])[:16],
                            "text": _norm_cmp(m["body_text"])[:180],
                        }
                        for m in msgs[-4:]
                    ],
                }
            )
            if len(order_contexts) >= 12:
                break

    if not order_contexts:
        return [], "未來 72 小時暫無需要 AI 語意核對的特殊備註或對話。", settings.watchdog_gemini_model or settings.gemini_model, 0, "empty", False

    ai_input_hash = hashlib.sha1(
        json.dumps(order_contexts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]

    if allow_cache_skip:
        with get_conn() as conn:
            prev_run = conn.execute("SELECT summary_zh, metrics_json, ai_engine FROM watchdog_runs ORDER BY id DESC LIMIT 1").fetchone()
        if prev_run:
            try:
                prev_m = json.loads(prev_run["metrics_json"] or "{}") or {}
            except Exception:
                prev_m = {}
            if prev_m.get("ai_input_hash") == ai_input_hash and str(prev_run["summary_zh"] or "").strip():
                return [], str(prev_run["summary_zh"]), "cached_no_change", len(order_contexts), ai_input_hash, True

    prompt = (
        f"你是 {settings.company_name} 的資深營運稽核 AI（今日香港日期：{today_hk.isoformat()}）。\n"
        "請逐一檢查以下未來 72 小時的烘焙訂單，專門找出**程式規則無法發現的語意矛盾或遺漏風險**：\n"
        "1. 備註 / 地址 / 對話要求更改取貨日期、時間或分店，但訂單欄位尚未更新。\n"
        "2. 客人備註或地址寫明特定地區（如灣仔、銅鑼灣、太古、佐敦、荃灣），但送貨出車分店明顯未匹配或仍留預設。\n"
        "3. 對話中客人要求改寫生日牌、加急、改項目、或註明嚴重過敏/特殊包裝，但訂單欄位未反映。\n\n"
        "嚴格規則：\n"
        "- 若訂單沒有 `linked_inbox_messages`（空陣列），屬完全正常，**絕不要**因此報警。\n"
        "- 只回報**高信心、真正會導致出錯貨/送錯店/做錯牌**的矛盾，不要吹毛求疵。\n"
        "- 不要重複回報已經很正常的送貨地址文字。\n"
        "- 同時撰寫一段 1 至 2 句簡潔香港繁體中文總結（`summary_zh`），概述整體訂單健康狀況。\n\n"
        f"系統規則層已偵測到以下項目（僅供參考，勿重複回報）：\n{json.dumps(existing_findings_summary[:10], ensure_ascii=False)}\n\n"
        f"待檢查訂單資料：\n{json.dumps(order_contexts, ensure_ascii=False)}\n\n"
        "請嚴格輸出 JSON：\n"
        '{"summary_zh": "簡潔香港繁體中文總結", "findings": ['
        '{"order_name": "#15503", "issue_type": "shop_mismatch|date_time_mismatch|unapplied_chat_change|plate_or_allergy_risk", '
        '"severity": "critical|warning", "title": "18字內精簡標題", "detail": "清楚指出矛盾點及建議核對方向"}]}'
    )

    try:
        raw_text, engine = await generate_gemini_content(
            settings,
            parts=[{"text": prompt}],
            response_mime_type="application/json",
            temperature=0.1,
            timeout=75.0,
            model_override=settings.watchdog_gemini_model,
        )
        # Strip optional markdown code fences if model wrapped JSON
        clean_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.I)
        parsed = json.loads(clean_json)
    except Exception as exc:
        with get_conn() as conn:
            log_sync(conn, "watchdog_ai_error", "error", 0, f"{type(exc).__name__}: {str(exc)[:220]}")
        return [], "", f"gemini_error:{type(exc).__name__}", len(order_contexts), "", False

    summary_zh = str(parsed.get("summary_zh") or "").strip()[:320]
    ai_findings: list[dict[str, Any]] = []
    for item in parsed.get("findings") or []:
        if not isinstance(item, dict):
            continue
        oname = str(item.get("order_name") or "").strip()
        meta = order_meta_by_name.get(oname)
        if not meta:
            continue
        issue_type = re.sub(r"[^a-z0-9_]+", "", str(item.get("issue_type") or "semantic_check").lower()) or "semantic_check"
        sev = str(item.get("severity") or "warning").strip().lower()
        if sev not in {"critical", "warning", "info"}:
            sev = "warning"
        title = str(item.get("title") or "").strip()[:120]
        detail = str(item.get("detail") or "").strip()[:360]
        if not title:
            continue
        fp = f"ai_contradiction:{meta['order_id']}:{issue_type}:{meta['updated_at'][:16]}:{meta['last_msg_id']}"
        ai_findings.append(
            {
                "fingerprint": fp,
                "category": "ai_contradiction",
                "severity": sev,
                "title": f"{oname} {title}" if oname not in title else title,
                "detail": detail,
                "order_id": meta["order_id"],
                "order_name": oname,
                "thread_id": meta["thread_id"],
                "can_auto_heal": False,
            }
        )

    return ai_findings, summary_zh, engine, len(order_contexts), ai_input_hash, False


async def run_ops_watchdog(
    settings: AppSettings,
    *,
    trigger_source: str = "manual",
    include_ai: bool = True,
) -> dict[str, Any]:
    """Execute full Layer 1 + Layer 2 operational health & anomaly scan and persist results."""
    t0 = time.monotonic()
    now_hk = _hk_now()
    today_hk = now_hk.date()
    now_utc = utc_now_iso()

    # Layer 1: Deterministic checks
    drift_findings, drift_metrics = await _audit_sheet_sync_drift(settings, today_hk)
    hb_findings, hb_metrics = _audit_channel_heartbeats(settings, now_hk)
    qty_findings = await _audit_production_qty_outliers(settings)

    all_findings: list[dict[str, Any]] = [*drift_findings, *hb_findings, *qty_findings]
    existing_titles = [f["title"] for f in all_findings]

    # Layer 2: Gemini semantic audit (scheduled runs auto-skip when orders & linked chats are unchanged!)
    ai_summary = ""
    ai_engine = "deterministic_only"
    ai_scanned = 0
    ai_input_hash = ""
    ai_skipped_cached = False
    if include_ai:
        ai_findings, ai_summary, ai_engine, ai_scanned, ai_input_hash, ai_skipped_cached = await _audit_orders_with_gemini(
            settings,
            today_hk,
            existing_titles,
            allow_cache_skip=(trigger_source == "scheduled"),
        )
        all_findings.extend(ai_findings)

    # Deduplicate by fingerprint within this run
    deduped: dict[str, dict[str, Any]] = {}
    for f in all_findings:
        deduped[f["fingerprint"]] = f
    active_fps = set(deduped.keys())

    duration_ms = int((time.monotonic() - t0) * 1000)

    with get_conn() as conn:
        # Insert placeholder run first to get run_id
        cur = conn.execute(
            """
            INSERT INTO watchdog_runs (
                trigger_source, health_score, summary_zh, metrics_json, ai_engine, duration_ms, created_at
            ) VALUES (?, 100, '', '{}', ?, ?, ?)
            """,
            (trigger_source, ai_engine, duration_ms, now_utc),
        )
        run_id = int(cur.lastrowid)

        # Resolve previously open findings that no longer reproduce
        # (preserve open ai_contradiction findings when Gemini was skipped due to unchanged input hash)
        prev_open = conn.execute("SELECT id, fingerprint, category FROM watchdog_findings WHERE status = 'open'").fetchall()
        for pr in prev_open:
            if ai_skipped_cached and pr["category"] == "ai_contradiction":
                continue
            if pr["fingerprint"] not in active_fps:
                conn.execute(
                    "UPDATE watchdog_findings SET status = 'resolved', updated_at = ? WHERE id = ?",
                    (now_utc, int(pr["id"])),
                )

        # Upsert current findings, strictly respecting previously dismissed fingerprints!
        for fp, f in deduped.items():
            existing = conn.execute(
                "SELECT id, status FROM watchdog_findings WHERE fingerprint = ?",
                (fp,),
            ).fetchone()
            if existing:
                if existing["status"] == "dismissed":
                    # Stay silenced unless order/chat changes (which changes fingerprint)
                    conn.execute(
                        "UPDATE watchdog_findings SET run_id = ?, updated_at = ? WHERE id = ?",
                        (run_id, now_utc, int(existing["id"])),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE watchdog_findings
                        SET run_id = ?, severity = ?, title = ?, detail = ?,
                            order_id = ?, order_name = ?, thread_id = ?, can_auto_heal = ?,
                            status = 'open', updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            run_id,
                            f["severity"],
                            f["title"],
                            f["detail"],
                            f["order_id"],
                            f["order_name"],
                            f["thread_id"],
                            1 if f.get("can_auto_heal") else 0,
                            now_utc,
                            int(existing["id"]),
                        ),
                    )
            else:
                conn.execute(
                    """
                    INSERT INTO watchdog_findings (
                        run_id, fingerprint, category, severity, title, detail,
                        order_id, order_name, thread_id, can_auto_heal, status,
                        dismissed_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', '', ?, ?)
                    """,
                    (
                        run_id,
                        fp,
                        f["category"],
                        f["severity"],
                        f["title"],
                        f["detail"],
                        f["order_id"],
                        f["order_name"],
                        f["thread_id"],
                        1 if f.get("can_auto_heal") else 0,
                        now_utc,
                        now_utc,
                    ),
                )

        open_rows = conn.execute(
            """
            SELECT * FROM watchdog_findings
            WHERE status = 'open'
            ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, id DESC
            """
        ).fetchall()
        open_findings = [dict(r) for r in open_rows]

        crit_cnt = sum(1 for r in open_findings if r["severity"] == "critical")
        warn_cnt = sum(1 for r in open_findings if r["severity"] == "warning")
        health_score = max(0, min(100, 100 - crit_cnt * 15 - warn_cnt * 5))

        if not ai_summary:
            if not open_findings:
                ai_summary = f"系統健康良好：已核對 {drift_metrics['orders_checked']} 張訂單與試算表同步一致，暫無異常。"
            else:
                ai_summary = (
                    f"已巡檢 {drift_metrics['orders_checked']} 張訂單，發現 {crit_cnt} 項緊急與 {warn_cnt} 項提醒項目，建議優先核對處理。"
                )

        metrics = {
            **drift_metrics,
            **hb_metrics,
            "ai_orders_scanned": ai_scanned,
            "ai_input_hash": ai_input_hash,
            "ai_skipped_cached": ai_skipped_cached,
            "open_critical": crit_cnt,
            "open_warning": warn_cnt,
            "open_total": len(open_findings),
        }

        conn.execute(
            """
            UPDATE watchdog_runs
            SET health_score = ?, summary_zh = ?, metrics_json = ?
            WHERE id = ?
            """,
            (health_score, ai_summary, json.dumps(metrics, ensure_ascii=False), run_id),
        )
        log_sync(
            conn,
            "ops_watchdog",
            "ok" if crit_cnt == 0 else "warn",
            len(open_findings),
            f"score={health_score} crit={crit_cnt} warn={warn_cnt} ai={ai_scanned}",
        )

    return get_latest_watchdog_report(settings)


def get_latest_watchdog_report(settings: AppSettings) -> dict[str, Any]:
    """Return latest Watchdog run, open findings, and live channel heartbeats."""
    with get_conn() as conn:
        run_row = conn.execute("SELECT * FROM watchdog_runs ORDER BY id DESC LIMIT 1").fetchone()
        open_rows = conn.execute(
            """
            SELECT * FROM watchdog_findings
            WHERE status = 'open'
            ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, id DESC
            LIMIT 40
            """
        ).fetchall()

    run_dict: dict[str, Any] | None = None
    heartbeats: dict[str, Any] = {}
    metrics: dict[str, Any] = {}
    if run_row:
        run_dict = dict(run_row)
        try:
            metrics = json.loads(run_dict.get("metrics_json") or "{}") or {}
        except Exception:
            metrics = {}
        heartbeats = metrics.get("heartbeats") or {}

    if not heartbeats:
        _, hb_m = _audit_channel_heartbeats(settings, _hk_now())
        heartbeats = hb_m.get("heartbeats") or {}

    findings = []
    for r in open_rows:
        d = dict(r)
        d["can_auto_heal"] = bool(d.get("can_auto_heal"))
        findings.append(d)

    crit_cnt = sum(1 for f in findings if f["severity"] == "critical")
    warn_cnt = sum(1 for f in findings if f["severity"] == "warning")
    health_score = max(0, min(100, 100 - crit_cnt * 15 - warn_cnt * 5)) if run_dict else 100

    return {
        "has_run": run_dict is not None,
        "run": (
            {
                "id": int(run_dict["id"]),
                "trigger_source": run_dict["trigger_source"],
                "health_score": health_score,
                "summary_zh": run_dict["summary_zh"],
                "ai_engine": run_dict["ai_engine"],
                "duration_ms": int(run_dict["duration_ms"] or 0),
                "created_at": run_dict["created_at"],
                "orders_checked": int(metrics.get("orders_checked") or 0),
                "ai_orders_scanned": int(metrics.get("ai_orders_scanned") or 0),
            }
            if run_dict
            else None
        ),
        "counts": {
            "critical": crit_cnt,
            "warning": warn_cnt,
            "total": len(findings),
        },
        "heartbeats": heartbeats,
        "findings": findings,
    }


async def heal_watchdog_finding(
    finding_id: int,
    settings: AppSettings,
    actor_email: str,
) -> dict[str, Any]:
    """Execute 1-click Auto-Heal for a sync_drift finding by re-syncing the order to Google Sheets."""
    with get_conn() as conn:
        f_row = conn.execute("SELECT * FROM watchdog_findings WHERE id = ?", (finding_id,)).fetchone()
        if not f_row:
            raise KeyError("找不到此巡檢異常項目")
        finding = dict(f_row)
        if not finding.get("can_auto_heal") or not finding.get("order_id"):
            raise ValueError("此項目不支援一鍵自動修復，請點開訂單手動核對")
        order_row = conn.execute(
            "SELECT * FROM orders WHERE shopify_order_id = ?",
            (finding["order_id"],),
        ).fetchone()
        if not order_row:
            raise KeyError("找不到對應的本地訂單")
        order_dict = dict(order_row)
        try:
            order_dict["manual_overrides"] = sorted((json.loads(order_dict.get("manual_overrides_json") or "{}") or {}).keys())
        except Exception:
            order_dict["manual_overrides"] = []

    res = await upsert_order_to_appsheet_google_sheet(order_dict, settings)
    now = utc_now_iso()
    if res.get("synced"):
        with get_conn() as conn:
            conn.execute(
                "UPDATE orders SET sheet_synced_at = ? WHERE shopify_order_id = ?",
                (now, finding["order_id"]),
            )
            conn.execute(
                "UPDATE watchdog_findings SET status = 'resolved', updated_at = ? WHERE id = ?",
                (now, finding_id),
            )
            log_audit(
                conn,
                actor_email=actor_email,
                action="watchdog_auto_heal",
                target_type="order",
                target_id=finding["order_id"],
                after={"finding_id": finding_id, "sheet_status": res.get("status"), "row": res.get("row")},
            )
    return {"healed": bool(res.get("synced")), "sheet_sync": res, "finding_id": finding_id}


def dismiss_watchdog_finding(finding_id: int, actor_email: str) -> dict[str, Any]:
    """Mark a Watchdog finding as dismissed/acknowledged so it stays silent unless data changes."""
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT id, order_id, title FROM watchdog_findings WHERE id = ?", (finding_id,)).fetchone()
        if not row:
            raise KeyError("找不到此巡檢異常項目")
        conn.execute(
            "UPDATE watchdog_findings SET status = 'dismissed', dismissed_by = ?, updated_at = ? WHERE id = ?",
            (actor_email, now, finding_id),
        )
        log_audit(
            conn,
            actor_email=actor_email,
            action="watchdog_dismiss",
            target_type="watchdog_finding",
            target_id=str(finding_id),
            after={"order_id": row["order_id"], "title": row["title"]},
        )
    return {"dismissed": True, "finding_id": finding_id}
