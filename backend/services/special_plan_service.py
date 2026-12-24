"""Temporary Special-Day / Holiday Production Plan service + Hard-Copy PDF & Excel exporters.

Allows CS staff to create temporary production quantities for special dates / date ranges
(e.g. Christmas Eve, Christmas, CNY, Easter, Typhoon) WITHOUT modifying the permanent master
weekly Google Sheet, and export ready-to-print A4 PDF packets and multi-tab Excel workbooks
for 3/F Central Kitchen and every retail shop.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import openpyxl
from fpdf import FPDF
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backend.db import get_conn, log_audit, utc_now_iso

HK_TZ = timezone(timedelta(hours=8))

HK_PUBLIC_HOLIDAYS: dict[str, str] = {
    "2025-12-25": "聖誕節",
    "2025-12-26": "拆禮物日",
    "2026-01-01": "元旦",
    "2026-02-17": "年初一",
    "2026-02-18": "年初二",
    "2026-02-19": "年初三",
    "2026-04-03": "耶穌受難節",
    "2026-04-04": "受難節翌日",
    "2026-04-06": "清明節翌日",
    "2026-04-07": "復活節翌日",
    "2026-05-01": "勞動節",
    "2026-05-25": "佛誕翌日",
    "2026-06-19": "端午節",
    "2026-07-01": "特區成立紀念日",
    "2026-09-26": "中秋節翌日",
    "2026-10-01": "國慶日",
    "2026-10-19": "重陽節翌日",
    "2026-12-25": "聖誕節",
    "2026-12-26": "拆禮物日",
    "2027-01-01": "元旦",
    "2027-02-06": "年初一",
    "2027-02-08": "年初三",
    "2027-02-09": "年初四",
    "2027-03-26": "耶穌受難節",
    "2027-03-27": "受難節翌日",
    "2027-03-29": "復活節星期一",
    "2027-04-05": "清明節",
    "2027-05-01": "勞動節",
    "2027-05-13": "佛誕",
    "2027-06-09": "端午節",
    "2027-07-01": "特區成立紀念日",
    "2027-09-16": "中秋節翌日",
    "2027-10-01": "國慶日",
    "2027-10-08": "重陽節",
    "2027-12-25": "聖誕節",
    "2027-12-27": "聖誕節後首日",
}

TEMPLATE_LABELS: dict[str, str] = {
    "mon": "星期一",
    "tue": "星期二",
    "wed": "星期三",
    "thu": "星期四",
    "fri": "星期五",
    "sat": "星期六",
    "sun": "日/假",
    "rain_wkday": "平日大雨",
    "rain_sat": "週六大雨",
    "rain_sun": "週日大雨",
}

_DOW_ZH = ["一", "二", "三", "四", "五", "六", "日"]
_DOW_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# Exact 6-group, 22-item 3/F 麵團數量表 structure matching live 分店熟包落貨表_v3
DOUGH_GROUPS: list[tuple[str, list[str]]] = [
    ("酥類", ["牛角", "朱酥", "楓糖吐司", "鳳梨丹麥"]),
    ("甜麵", ["甜1200g", "紫色70g", "甜50g", "琥珀100g"]),
    ("咸麵", ["咸110g", "咸80g", "咸70g", "咸50g", "松露 50g", "紫菜50g", "蝦籽50g"]),
    ("吐司麵", ["吐100g", "抹茶150g"]),
    ("布里歐", ["布70g", "布60g", "朱古力布里歐"]),
    ("其他", ["藜麥米枕", "芝士霸王"]),
]
_CANONICAL_DOUGH_GROUP: dict[str, str] = {
    d: grp for grp, items in DOUGH_GROUPS for d in items
}
_CHOC_BRIOCHE_WEIGHTS_G: dict[str, float] = {
    "可可曲奇": 150.0,
    "咖啡布里歐": 70.0,
    "金莎榛子": 70.0,
}

_CJK_FONT_CANDIDATES = [
    # Linux (Noto CJK / WenQuanYi / Arphic / Droid)
    Path("/usr/share/fonts/opentype/noto/NotoSansTC-Regular.otf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansHK-Regular.otf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansTC-Regular.ttf"),
    Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    Path("/usr/share/fonts/truetype/arphic/uming.ttc"),
    Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
    # Windows
    Path(r"C:\Windows\Fonts\msjh.ttc"),
    Path(r"C:\Windows\Fonts\kaiu.ttf"),
    Path(r"C:\Windows\Fonts\mingliu.ttc"),
    # macOS
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/STHeiti Light.ttc"),
]

_EMOJI_RE = re.compile(r"[\U00010000-\U0010FFFF]")


def _pdf_safe_text(val: Any, max_len: int = 80) -> str:
    """Strip 4-byte emoji / control characters that crash CJK BMP fonts in fpdf2."""
    text = str(val or "").replace("\r", " ").replace("\n", " ").strip()
    text = _EMOJI_RE.sub("", text)
    return text[:max_len]


def _discover_cjk_fonts() -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for candidate in _CJK_FONT_CANDIDATES:
        if candidate.is_file():
            key = str(candidate.resolve())
            if key not in seen:
                seen.add(key)
                found.append(candidate)
    # Dynamic Linux fontconfig lookup for any installed Chinese font
    try:
        out = subprocess.check_output(
            ["fc-list", ":lang=zh", "file"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        for line in out.splitlines():
            p_str = line.split(":", 1)[0].strip()
            if not p_str:
                continue
            p = Path(p_str)
            if p.is_file() and p.suffix.lower() in {".ttf", ".otf", ".ttc"}:
                key = str(p.resolve())
                if key not in seen:
                    seen.add(key)
                    found.append(p)
    except Exception:
        pass
    return found


def _load_cjk_font_into_pdf(pdf: FPDF) -> str | None:
    for font_path in _discover_cjk_fonts():
        try:
            pdf.add_font("CJK", "", str(font_path))
            return "CJK"
        except Exception:
            continue
    return None


def _fmt_qty(val: float | int | None) -> str:
    if val is None:
        return ""
    f = float(val)
    if abs(f - round(f)) < 1e-6:
        return str(int(round(f)))
    return f"{f:.1f}"


def _serialize_plan_row(row: Any) -> dict[str, Any]:
    try:
        overrides = json.loads(row["overrides_json"] or "{}") or {}
    except Exception:
        overrides = {}
    try:
        day_templates = json.loads(row["day_templates_json"] or "{}") or {}
    except Exception:
        day_templates = {}
    override_count = 0
    if isinstance(overrides, dict):
        for shop_d in overrides.values():
            if isinstance(shop_d, dict):
                for date_d in shop_d.values():
                    if isinstance(date_d, dict):
                        override_count += len(date_d)
    return {
        "id": int(row["id"]),
        "title": str(row["title"] or ""),
        "start_date": str(row["start_date"] or ""),
        "end_date": str(row["end_date"] or ""),
        "overrides": overrides,
        "day_templates": day_templates,
        "override_count": override_count,
        "note": str(row["note"] or ""),
        "created_by": str(row["created_by"] or ""),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }


def list_special_plans(limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, title, start_date, end_date, overrides_json, day_templates_json,
                   note, created_by, created_at, updated_at
            FROM special_production_plans
            ORDER BY start_date DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [_serialize_plan_row(r) for r in rows]


def save_special_plan(
    *,
    plan_id: int | None,
    title: str,
    start_date: str,
    end_date: str,
    overrides: dict[str, Any],
    day_templates: dict[str, str],
    note: str,
    actor_email: str,
) -> dict[str, Any]:
    d1 = date.fromisoformat(start_date[:10])
    d2 = date.fromisoformat(end_date[:10])
    if d2 < d1:
        raise ValueError("結束日期不能早於開始日期")
    if (d2 - d1).days + 1 > 14:
        raise ValueError("單次特別落貨表最多支援連續 14 日")

    clean_title = title.strip() or f"特別日落貨表 ({d1.isoformat()} ~ {d2.isoformat()})"
    clean_note = note.strip()
    now = utc_now_iso()

    # Prune empty/invalid override entries cleanly
    clean_overrides: dict[str, dict[str, dict[str, float]]] = {}
    for shop_code, dates_map in (overrides or {}).items():
        if not isinstance(dates_map, dict):
            continue
        sc = str(shop_code).strip().upper()
        for iso_d, items_map in dates_map.items():
            if not isinstance(items_map, dict):
                continue
            for item_key, raw_v in items_map.items():
                if raw_v is None or raw_v == "":
                    continue
                try:
                    num = float(raw_v)
                except (TypeError, ValueError):
                    continue
                if num < 0:
                    continue
                clean_overrides.setdefault(sc, {}).setdefault(str(iso_d)[:10], {})[str(item_key)] = (
                    int(num) if abs(num - round(num)) < 1e-6 else round(num, 2)
                )

    clean_templates = {
        str(k)[:10]: str(v).strip()
        for k, v in (day_templates or {}).items()
        if str(v).strip() in TEMPLATE_LABELS
    }

    with get_conn() as conn:
        if plan_id is not None:
            existing = conn.execute(
                "SELECT id FROM special_production_plans WHERE id = ?",
                (plan_id,),
            ).fetchone()
            if not existing:
                raise KeyError(f"找不到特別落貨表 #{plan_id}")
            conn.execute(
                """
                UPDATE special_production_plans
                SET title = ?, start_date = ?, end_date = ?,
                    overrides_json = ?, day_templates_json = ?,
                    note = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_title,
                    d1.isoformat(),
                    d2.isoformat(),
                    json.dumps(clean_overrides, ensure_ascii=False),
                    json.dumps(clean_templates, ensure_ascii=False),
                    clean_note,
                    now,
                    plan_id,
                ),
            )
            saved_id = plan_id
            action = "special_plan_update"
        else:
            cur = conn.execute(
                """
                INSERT INTO special_production_plans (
                    title, start_date, end_date, overrides_json, day_templates_json,
                    note, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_title,
                    d1.isoformat(),
                    d2.isoformat(),
                    json.dumps(clean_overrides, ensure_ascii=False),
                    json.dumps(clean_templates, ensure_ascii=False),
                    clean_note,
                    actor_email,
                    now,
                    now,
                ),
            )
            saved_id = int(cur.lastrowid)
            action = "special_plan_create"

        log_audit(
            conn,
            actor_email=actor_email,
            action=action,
            target_type="special_production_plan",
            target_id=str(saved_id),
            after={"title": clean_title, "start_date": d1.isoformat(), "end_date": d2.isoformat()},
        )
        row = conn.execute("SELECT * FROM special_production_plans WHERE id = ?", (saved_id,)).fetchone()
    return _serialize_plan_row(row)


def delete_special_plan(plan_id: int, actor_email: str) -> None:
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id, title FROM special_production_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if not existing:
            raise KeyError(f"找不到特別落貨表 #{plan_id}")
        conn.execute("DELETE FROM special_production_plans WHERE id = ?", (plan_id,))
        log_audit(
            conn,
            actor_email=actor_email,
            action="special_plan_delete",
            target_type="special_production_plan",
            target_id=str(plan_id),
            before={"title": existing["title"]},
        )


def compute_special_plan_matrix(
    wb: dict[str, Any],
    *,
    start_date: str,
    end_date: str,
    overrides: dict[str, Any] | None = None,
    day_templates: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compute full per-shop + 3/F Central Kitchen matrices for a special date range."""
    d1 = date.fromisoformat(start_date[:10])
    d2 = date.fromisoformat(end_date[:10])
    if d2 < d1:
        raise ValueError("結束日期不能早於開始日期")
    num_days = (d2 - d1).days + 1
    if num_days > 14:
        raise ValueError("單次特別落貨表最多支援連續 14 日")

    ov_map = overrides or {}
    tpl_map = day_templates or {}

    days: list[dict[str, Any]] = []
    for i in range(num_days):
        dt = d1 + timedelta(days=i)
        iso = dt.isoformat()
        dow = dt.weekday()  # 0=Mon..6=Sun
        holiday = HK_PUBLIC_HOLIDAYS.get(iso, "")
        default_tpl = "sun" if (dow == 6 or holiday) else _DOW_KEYS[dow]
        chosen_tpl = tpl_map.get(iso) if tpl_map.get(iso) in TEMPLATE_LABELS else default_tpl
        days.append(
            {
                "iso": iso,
                "short_date": f"{dt.month}/{dt.day}",
                "dow_label": _DOW_ZH[dow],
                "holiday": holiday,
                "template_key": chosen_tpl,
                "template_label": TEMPLATE_LABELS.get(chosen_tpl, chosen_tpl),
            }
        )

    shop_order: list[str] = list(wb.get("shop_order") or [])
    shops_out: dict[str, dict[str, Any]] = {}

    # 3/F Central Kitchen accumulators (exact 麵團數量表 formulas per shop & date)
    kf_products: dict[str, dict[str, Any]] = {}
    kf_product_order: list[str] = []
    # raw_dough_by_shop[dough_name][shop_code][day_idx] = (final, base)
    raw_dough_final: dict[str, dict[str, list[float]]] = {}
    raw_dough_base: dict[str, dict[str, list[float]]] = {}
    choc_brioche_final: dict[str, list[float]] = {s: [0.0 for _ in days] for s in shop_order}
    choc_brioche_base: dict[str, list[float]] = {s: [0.0 for _ in days] for s in shop_order}
    extra_dough_names: list[str] = []
    kf_day_totals = [0.0 for _ in days]

    def _ensure_dough_bucket(dname: str) -> None:
        if dname not in raw_dough_final:
            raw_dough_final[dname] = {s: [0.0 for _ in days] for s in shop_order}
            raw_dough_base[dname] = {s: [0.0 for _ in days] for s in shop_order}
            if dname not in _CANONICAL_DOUGH_GROUP and dname not in extra_dough_names:
                extra_dough_names.append(dname)

    for sc in shop_order:
        sdata = (wb.get("shops") or {}).get(sc)
        if not sdata:
            continue
        shop_ov = ov_map.get(sc) if isinstance(ov_map.get(sc), dict) else {}
        shop_rows: list[dict[str, Any]] = []
        shop_day_totals = [0.0 for _ in days]
        changed_count = 0

        for prod in sdata.get("products") or []:
            sku = str(prod.get("sku") or "").strip()
            name = str(prod.get("name") or "").strip()
            dough = str(prod.get("dough_name") or "").strip()
            item_key = sku or name
            cells = prod.get("cells") or {}

            day_entries: list[dict[str, Any]] = []
            row_total = 0.0
            row_changed = False

            for idx, d in enumerate(days):
                tpl_key = d["template_key"]
                cell_info = cells.get(tpl_key) or {}
                base_val = cell_info.get("value")
                # Fallback if rain template column is empty for this shop
                if base_val is None and tpl_key.startswith("rain_"):
                    fb_key = "sun" if tpl_key == "rain_sun" else ("sat" if tpl_key == "rain_sat" else _DOW_KEYS[date.fromisoformat(d["iso"]).weekday()])
                    base_val = (cells.get(fb_key) or {}).get("value")
                base_num = float(base_val) if base_val is not None else 0.0

                date_ov = shop_ov.get(d["iso"]) if isinstance(shop_ov.get(d["iso"]), dict) else {}
                has_ov = item_key in date_ov and date_ov[item_key] is not None and date_ov[item_key] != ""
                final_num = float(date_ov[item_key]) if has_ov else base_num
                changed = has_ov and abs(final_num - base_num) > 1e-6
                if changed:
                    changed_count += 1
                    row_changed = True

                day_entries.append(
                    {
                        "iso": d["iso"],
                        "base_qty": base_num,
                        "qty": final_num,
                        "changed": changed,
                        "diff": round(final_num - base_num, 2),
                    }
                )
                row_total += final_num
                shop_day_totals[idx] += final_num
                kf_day_totals[idx] += final_num

                if dough:
                    _ensure_dough_bucket(dough)
                    raw_dough_final[dough][sc][idx] += final_num
                    raw_dough_base[dough][sc][idx] += base_num

                # Exact Google Sheet R30 formula for 朱古力布里歐 (kg):
                # (可可曲奇*150 + 咖啡布里歐*70 + 金莎榛子*70) / 1000
                cb_w = _CHOC_BRIOCHE_WEIGHTS_G.get(name)
                if cb_w:
                    choc_brioche_final[sc][idx] += (final_num * cb_w) / 1000.0
                    choc_brioche_base[sc][idx] += (base_num * cb_w) / 1000.0

                if item_key not in kf_products:
                    kf_product_order.append(item_key)
                    kf_products[item_key] = {
                        "key": item_key,
                        "sku": sku,
                        "name": name,
                        "dough": dough,
                        "qtys": [0.0 for _ in days],
                        "base_qtys": [0.0 for _ in days],
                        "changed_days": [False for _ in days],
                    }
                kf_products[item_key]["qtys"][idx] += final_num
                kf_products[item_key]["base_qtys"][idx] += base_num
                if changed:
                    kf_products[item_key]["changed_days"][idx] = True

            shop_rows.append(
                {
                    "key": item_key,
                    "sku": sku,
                    "name": name,
                    "dough": dough,
                    "days": day_entries,
                    "total": round(row_total, 2),
                    "changed": row_changed,
                }
            )

        shops_out[sc] = {
            "shop_code": sc,
            "shop_label": str(sdata.get("shop_label") or sc),
            "rows": shop_rows,
            "day_totals": [round(x, 2) for x in shop_day_totals],
            "grand_total": round(sum(shop_day_totals), 2),
            "changed_count": changed_count,
        }

    kf_product_rows = []
    for k in kf_product_order:
        p = kf_products[k]
        tot = sum(p["qtys"])
        if tot <= 0 and not any(p["changed_days"]):
            continue
        kf_product_rows.append(
            {
                **p,
                "qtys": [round(x, 2) for x in p["qtys"]],
                "base_qtys": [round(x, 2) for x in p["base_qtys"]],
                "total": round(tot, 2),
            }
        )

    # Build exact 6-group 3/F dough table matching live Google Sheet 麵團數量表
    def _build_dough_entry(group_name: str, dname: str) -> dict[str, Any] | None:
        by_shop: dict[str, list[float]] = {}
        by_shop_base: dict[str, list[float]] = {}
        by_shop_changed: dict[str, list[bool]] = {}
        qtys = [0.0 for _ in days]
        base_qtys = [0.0 for _ in days]
        unit = ""

        for sc in shop_order:
            s_vals: list[float] = []
            s_bases: list[float] = []
            s_chgs: list[bool] = []
            for idx in range(len(days)):
                if dname == "朱古力布里歐" and any(
                    choc_brioche_final[s][i] > 0 or choc_brioche_base[s][i] > 0
                    for s in shop_order
                    for i in range(len(days))
                ):
                    fv = round(choc_brioche_final[sc][idx], 1)
                    bv = round(choc_brioche_base[sc][idx], 1)
                    unit = "kg"
                else:
                    raw_f = (raw_dough_final.get(dname) or {}).get(sc, [0.0] * len(days))[idx]
                    raw_b = (raw_dough_base.get(dname) or {}).get(sc, [0.0] * len(days))[idx]
                    if dname == "甜1200g":
                        fv = round(raw_f / 12.0, 2)
                        bv = round(raw_b / 12.0, 2)
                    else:
                        fv = round(raw_f, 2)
                        bv = round(raw_b, 2)
                s_vals.append(fv)
                s_bases.append(bv)
                s_chgs.append(abs(fv - bv) > 1e-6)
                qtys[idx] += fv
                base_qtys[idx] += bv
            by_shop[sc] = s_vals
            by_shop_base[sc] = s_bases
            by_shop_changed[sc] = s_chgs

        qtys = [round(x, 2) for x in qtys]
        base_qtys = [round(x, 2) for x in base_qtys]
        tot = round(sum(qtys), 2)
        if tot <= 0 and not any(abs(qtys[i] - base_qtys[i]) > 1e-6 for i in range(len(days))):
            return None
        return {
            "group": group_name,
            "dough": dname,
            "unit": unit,
            "qtys": qtys,
            "base_qtys": base_qtys,
            "changed_days": [abs(qtys[i] - base_qtys[i]) > 1e-6 for i in range(len(days))],
            "by_shop": by_shop,
            "by_shop_base": by_shop_base,
            "by_shop_changed": by_shop_changed,
            "total": tot,
        }

    kf_dough_rows: list[dict[str, Any]] = []
    for grp, dlist in DOUGH_GROUPS:
        for dname in dlist:
            entry = _build_dough_entry(grp, dname)
            if entry is not None:
                kf_dough_rows.append(entry)
    for dname in extra_dough_names:
        entry = _build_dough_entry("其他", dname)
        if entry is not None:
            kf_dough_rows.append(entry)

    # 3/F 熟包落貨表 (Baked Breads baked at 3/F and dispatched to WC/JD/TW/HKU/TKS)
    baked_blocks_by_dow: dict[str, dict[str, Any]] = {}
    baked_shop_order: list[str] = []
    for blk in wb.get("baked_dispatch") or []:
        t_low = str(blk.get("title") or "").lower()
        for dk in _DOW_KEYS:
            if dk in t_low:
                baked_blocks_by_dow[dk] = blk
                if not baked_shop_order and blk.get("shops"):
                    baked_shop_order = list(blk["shops"])
                break
    if not baked_shop_order:
        baked_shop_order = list(shop_order)

    baked_days_out: list[dict[str, Any]] = []
    baked_changed_total = 0
    if baked_blocks_by_dow:
        for d in days:
            tpl_key = d["template_key"]
            if tpl_key == "rain_sun":
                dk = "sun"
            elif tpl_key == "rain_sat":
                dk = "sat"
            elif tpl_key == "rain_wkday":
                dk = _DOW_KEYS[date.fromisoformat(d["iso"]).weekday()]
            else:
                dk = tpl_key if tpl_key in baked_blocks_by_dow else _DOW_KEYS[date.fromisoformat(d["iso"]).weekday()]
            blk = baked_blocks_by_dow.get(dk) or next(iter(baked_blocks_by_dow.values()))
            b_rows: list[dict[str, Any]] = []
            shop_totals = {sc: 0.0 for sc in baked_shop_order}
            day_grand = 0.0
            day_changed = 0

            for it in blk.get("items") or []:
                iname = str(it.get("name") or "").strip()
                if not iname:
                    continue
                icells = it.get("cells") or {}
                # Skip items where every shop is 'No input' (e.g. 藜麥米枕)
                all_no_input = all(
                    str((icells.get(sc) or {}).get("raw") or "").strip().lower() == "no input"
                    for sc in baked_shop_order
                )
                if all_no_input:
                    continue

                shop_entries: dict[str, dict[str, Any]] = {}
                row_tot = 0.0
                row_changed = False
                for sc in baked_shop_order:
                    cinfo = icells.get(sc) or {}
                    is_no_input = str(cinfo.get("raw") or "").strip().lower() == "no input"
                    base_num = float(cinfo["value"]) if cinfo.get("value") is not None else 0.0
                    ov_bucket = ov_map.get(f"BAKED_{sc}")
                    date_ov = ov_bucket.get(d["iso"]) if isinstance(ov_bucket, dict) else None
                    has_ov = (
                        isinstance(date_ov, dict)
                        and iname in date_ov
                        and date_ov[iname] is not None
                        and date_ov[iname] != ""
                    )
                    final_num = float(date_ov[iname]) if has_ov else base_num
                    changed = has_ov and abs(final_num - base_num) > 1e-6
                    if changed:
                        row_changed = True
                        day_changed += 1
                        baked_changed_total += 1
                    shop_entries[sc] = {
                        "base_qty": base_num,
                        "qty": final_num,
                        "changed": changed,
                        "diff": round(final_num - base_num, 2),
                        "no_input": is_no_input and not has_ov,
                    }
                    row_tot += final_num
                    shop_totals[sc] += final_num
                day_grand += row_tot
                b_rows.append(
                    {
                        "name": iname,
                        "shops": shop_entries,
                        "total": round(row_tot, 2),
                        "changed": row_changed,
                    }
                )

            baked_days_out.append(
                {
                    "iso": d["iso"],
                    "short_date": d["short_date"],
                    "dow_label": d["dow_label"],
                    "holiday": d["holiday"],
                    "rows": b_rows,
                    "shop_totals": {sc: round(v, 2) for sc, v in shop_totals.items()},
                    "grand_total": round(day_grand, 2),
                    "changed_count": day_changed,
                }
            )

    return {
        "start_date": d1.isoformat(),
        "end_date": d2.isoformat(),
        "days": days,
        "shop_order": shop_order,
        "shops": shops_out,
        "baked_3f": {
            "shop_order": baked_shop_order,
            "days": baked_days_out,
            "changed_count": baked_changed_total,
        },
        "kitchen_3f": {
            "dough_rows": kf_dough_rows,
            "product_rows": kf_product_rows,
            "day_totals": [round(x, 2) for x in kf_day_totals],
            "grand_total": round(sum(kf_day_totals), 2),
        },
    }


def build_special_plan_pdf(
    matrix: dict[str, Any],
    *,
    company_name: str,
    title: str,
    note: str = "",
    scope: str = "all",  # "all" | "3f" | shop_code (e.g. "WC")
) -> bytes:
    """Render a crisp, hard-copy printable A4 PDF packet where 3/F and EVERY retail shop
    each fit cleanly on their own dedicated single A4 page (matching Excel Fit-to-1-Page).
    """
    days = matrix["days"]
    use_landscape = len(days) > 5
    pdf = FPDF(orientation="L" if use_landscape else "P", unit="mm", format="A4")
    pdf.set_margins(8, 8, 8)
    pdf.set_auto_page_break(auto=False)

    font_family = _load_cjk_font_into_pdf(pdf)
    if not font_family:
        raise RuntimeError(
            "伺服器尚未安裝中文字型 (fonts-noto-cjk)，無法生成中文 PDF。"
            "請在伺服器執行 sudo apt-get install -y fonts-noto-cjk，或先使用「一鍵列印全套紙本」/「下載 Excel」。"
        )

    page_w = pdf.w - pdf.l_margin - pdf.r_margin
    printed_at = datetime.now(HK_TZ).strftime("%Y-%m-%d %H:%M")
    date_range_str = (
        days[0]["iso"] if len(days) == 1 else f"{matrix['start_date']} ~ {matrix['end_date']}"
    )
    clean_title = _pdf_safe_text(title, 56) or f"特別日臨時落貨表 ({date_range_str})"
    clean_company = _pdf_safe_text(company_name, 36)
    clean_note = _pdf_safe_text(note, 200)
    scope_clean = (scope or "all").strip().upper()
    n_days = len(days)
    total_w = 15.0 if n_days > 7 else 17.0

    target_shops = (
        list(matrix["shop_order"])
        if scope_clean == "ALL"
        else [s for s in matrix["shop_order"] if s.upper() == scope_clean]
    )
    baked_info = matrix.get("baked_3f") or {}
    baked_days = list(baked_info.get("days") or [])
    include_baked = scope_clean in {"ALL", "BAKED"} and len(baked_days) > 0
    include_3f = scope_clean in {"ALL", "3F"}
    kf_per_day_mode = n_days <= 4
    baked_page_count = (len(baked_days) if kf_per_day_mode else 1) if include_baked else 0
    kf_page_count = (n_days if kf_per_day_mode else 1) if include_3f else 0
    total_handouts = baked_page_count + kf_page_count + sum(
        1 for sc in target_shops if matrix["shops"].get(sc)
    )
    handout_idx = 0

    def _draw_page_header(section_badge: str, subtitle: str) -> None:
        nonlocal handout_idx
        handout_idx += 1
        pdf.add_page()
        pdf.set_fill_color(41, 37, 36)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font(font_family, "", 12)
        left_w = page_w - 32.0
        pdf.cell(left_w, 8.2, _pdf_safe_text(f"  {section_badge}  |  {clean_title}", 82), fill=True)
        pdf.set_font(font_family, "", 8.5)
        pdf.cell(
            32.0,
            8.2,
            f"第 {handout_idx}/{max(total_handouts, 1)} 頁  ",
            fill=True,
            align="R",
            new_x="LMARGIN",
            new_y="NEXT",
        )

        pdf.set_text_color(60, 55, 50)
        pdf.set_font(font_family, "", 8)
        meta_line = _pdf_safe_text(
            f"{clean_company}  |  日期：{date_range_str}（共 {n_days} 日）  |  {subtitle}  |  列印：{printed_at}",
            135,
        )
        pdf.cell(page_w, 5.0, meta_line, new_x="LMARGIN", new_y="NEXT")

        if clean_note:
            pdf.set_fill_color(254, 243, 199)
            pdf.set_text_color(120, 53, 15)
            pdf.set_font(font_family, "", 8)
            pdf.multi_cell(page_w, 4.6, f"特別指示：{clean_note}", border=1, fill=True)
            pdf.ln(1.2)
        else:
            pdf.ln(0.8)
        pdf.set_text_color(20, 20, 20)

    def _fit_row_metrics(num_data_rows: int, has_footer_note: bool = True) -> tuple[float, float, float]:
        """Compute (header_h, row_h, font_size) so the entire table fits cleanly on 1 single A4 page."""
        bottom_reserve = 7.5 if has_footer_note else 2.5
        avail_h = max(40.0, (pdf.h - 8.0) - pdf.get_y() - bottom_reserve)
        total_lines = max(num_data_rows, 1) + 2  # table header + data rows + daily total row
        raw_row_h = avail_h / total_lines
        row_h = min(5.4, max(2.6, raw_row_h))
        header_h = min(6.2, max(3.6, row_h * 1.15))
        # Adjust row_h slightly for the slightly taller header + total rows
        if num_data_rows > 0:
            row_h = min(5.4, max(2.5, (avail_h - header_h - header_h) / num_data_rows))
        max_font = 6.8 if n_days > 7 else 8.0
        font_sz = min(max_font, max(5.6, row_h * 1.55))
        return header_h, row_h, font_sz

    # 0. 3/F Baked Bread Dispatch Sheet (熟包落貨表 — baked at 3/F for each shop)
    if include_baked:
        b_shops = list(baked_info.get("shop_order") or matrix["shop_order"])
        if kf_per_day_mode:
            for bd in baked_days:
                hol_tag = f"（紅日：{bd['holiday']}）" if bd["holiday"] else ""
                _draw_page_header(
                    f"3/F 熟包落貨表 — {bd['short_date']} ({bd['dow_label']}){hol_tag}",
                    f"3/F 烘焙熟包合計：{_fmt_qty(bd['grand_total'])} 包 | 臨時調整 {bd['changed_count']} 格（* 標示）",
                )
                b_rows = bd["rows"]
                hdr_h, row_h, fsz = _fit_row_metrics(len(b_rows), has_footer_note=True)
                name_w = min(60.0, max(40.0, page_w * 0.30))
                tot_w = 22.0
                shop_w = (page_w - name_w - tot_w) / max(len(b_shops), 1)

                pdf.set_fill_color(245, 240, 232)
                pdf.set_font(font_family, "", min(9.2, fsz + 0.4))
                pdf.cell(name_w, hdr_h, "熟包項目 (包)", border=1, fill=True)
                for sc in b_shops:
                    pdf.cell(shop_w, hdr_h, sc, border=1, align="C", fill=True)
                pdf.cell(tot_w, hdr_h, "3/F 總計", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

                for br in b_rows:
                    pdf.set_font(font_family, "", min(8.8, fsz))
                    pdf.cell(name_w, row_h, _pdf_safe_text(br["name"], 24), border=1)
                    for sc in b_shops:
                        scell = br["shops"].get(sc) or {}
                        if scell.get("no_input"):
                            pdf.cell(shop_w, row_h, "-", border=1, align="C")
                        elif scell.get("changed"):
                            pdf.set_fill_color(254, 243, 199)
                            pdf.cell(shop_w, row_h, f"{_fmt_qty(scell.get('qty'))}*", border=1, align="C", fill=True)
                        else:
                            q = float(scell.get("qty") or 0)
                            pdf.cell(shop_w, row_h, _fmt_qty(q) if q > 0 else "0", border=1, align="C")
                    if br["changed"]:
                        pdf.set_fill_color(254, 243, 199)
                        pdf.cell(tot_w, row_h, f"{_fmt_qty(br['total'])}*", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")
                    else:
                        pdf.cell(tot_w, row_h, _fmt_qty(br["total"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

                pdf.set_fill_color(245, 240, 232)
                pdf.set_font(font_family, "", min(9.0, fsz + 0.2))
                pdf.cell(name_w, hdr_h, "各分店合計 (包)", border=1, fill=True)
                for sc in b_shops:
                    pdf.cell(shop_w, hdr_h, _fmt_qty(bd["shop_totals"].get(sc, 0)), border=1, align="C", fill=True)
                pdf.cell(tot_w, hdr_h, _fmt_qty(bd["grand_total"]), border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

                pdf.ln(1.5)
                pdf.set_font(font_family, "", 7.2)
                pdf.set_text_color(110, 100, 90)
                pdf.cell(page_w, 4.5, "備註：黃底及 * 號代表此特別日臨時調整之 3/F 熟包數量（不影響常規落貨表）。", new_x="LMARGIN", new_y="NEXT")
                pdf.set_text_color(20, 20, 20)
        else:
            # 5..14 days -> 1 compact summary page showing 3/F baked totals across all dates
            _draw_page_header(
                "3/F 熟包落貨總表（全線 5 店合計）",
                f"共 {len(baked_days)} 日（* = 特別日臨時調整）",
            )
            item_names = [r["name"] for r in baked_days[0]["rows"]]
            hdr_h, row_h, fsz = _fit_row_metrics(len(item_names), has_footer_note=True)
            name_w = min(50.0, max(32.0, page_w * 0.24))
            day_w = (page_w - name_w - total_w) / max(len(baked_days), 1)

            pdf.set_fill_color(245, 240, 232)
            pdf.set_font(font_family, "", min(8.2, fsz + 0.2))
            pdf.cell(name_w, hdr_h, "熟包項目 (包)", border=1, fill=True)
            for bd in baked_days:
                lbl = f"{bd['short_date']}({bd['dow_label']})" if len(baked_days) <= 9 else bd["short_date"]
                pdf.cell(day_w, hdr_h, lbl, border=1, align="C", fill=True)
            pdf.cell(total_w, hdr_h, "合計", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

            for iname in item_names:
                pdf.set_font(font_family, "", fsz)
                pdf.cell(name_w, row_h, _pdf_safe_text(iname, 22), border=1)
                row_sum = 0.0
                for bd in baked_days:
                    br = next((x for x in bd["rows"] if x["name"] == iname), None)
                    q = float(br["total"]) if br else 0.0
                    row_sum += q
                    if br and br["changed"]:
                        pdf.set_fill_color(254, 243, 199)
                        pdf.cell(day_w, row_h, f"{_fmt_qty(q)}*", border=1, align="C", fill=True)
                    else:
                        pdf.cell(day_w, row_h, _fmt_qty(q) if q > 0 else "-", border=1, align="C")
                pdf.cell(total_w, row_h, _fmt_qty(row_sum), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

            pdf.set_fill_color(245, 240, 232)
            pdf.set_font(font_family, "", min(8.2, fsz + 0.2))
            pdf.cell(name_w, hdr_h, "每日合計 (包)", border=1, fill=True)
            all_sum = 0.0
            for bd in baked_days:
                all_sum += float(bd["grand_total"])
                pdf.cell(day_w, hdr_h, _fmt_qty(bd["grand_total"]), border=1, align="C", fill=True)
            pdf.cell(total_w, hdr_h, _fmt_qty(all_sum), border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

    # 1. 3/F Central Kitchen — Dough Production Sheets ONLY (exact 6-group 22-item 麵團數量表)
    if include_3f:
        kf = matrix["kitchen_3f"]
        dough_rows = kf["dough_rows"]
        shops_list = list(matrix["shop_order"])

        # Count grouped lines (data rows + distinct group headers)
        group_names_seen: list[str] = []
        for dr in dough_rows:
            if dr["group"] not in group_names_seen:
                group_names_seen.append(dr["group"])
        total_visual_rows = len(dough_rows) + len(group_names_seen)

        if kf_per_day_mode:
            # 1 clean A4 page per date showing WC | HKU | JD | TW | TKS | 3/F 總計
            for d_idx, d in enumerate(days):
                hol_tag = f"（紅日：{d['holiday']}）" if d["holiday"] else ""
                _draw_page_header(
                    f"3/F 麵團數量表 — {d['short_date']} ({d['dow_label']}){hol_tag}",
                    f"各分店明細及 3/F 總計（* = 特別日臨時調整）",
                )
                hdr_h, row_h, fsz = _fit_row_metrics(total_visual_rows, has_footer_note=True)
                name_w = min(54.0, max(36.0, page_w * 0.28))
                tot_w = 22.0
                shop_w = (page_w - name_w - tot_w) / max(len(shops_list), 1)

                pdf.set_fill_color(245, 240, 232)
                pdf.set_font(font_family, "", min(8.8, fsz + 0.4))
                pdf.cell(name_w, hdr_h, "麵團項目", border=1, fill=True)
                for sc in shops_list:
                    pdf.cell(shop_w, hdr_h, sc, border=1, align="C", fill=True)
                pdf.cell(tot_w, hdr_h, "3/F 總計", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

                cur_grp = None
                for dr in dough_rows:
                    if dr["group"] != cur_grp:
                        cur_grp = dr["group"]
                        pdf.set_fill_color(240, 236, 229)
                        pdf.set_font(font_family, "", min(8.5, fsz + 0.2))
                        pdf.set_text_color(120, 53, 15)
                        pdf.cell(page_w, row_h, f"  {cur_grp}", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
                        pdf.set_text_color(20, 20, 20)

                    pdf.set_font(font_family, "", fsz)
                    lbl = f"{dr['dough']} ({dr['unit']})" if dr.get("unit") else dr["dough"]
                    pdf.cell(name_w, row_h, _pdf_safe_text(lbl, 22), border=1)
                    for sc in shops_list:
                        v = (dr["by_shop"].get(sc) or [0.0] * n_days)[d_idx]
                        chg = (dr["by_shop_changed"].get(sc) or [False] * n_days)[d_idx]
                        if chg:
                            pdf.set_fill_color(254, 243, 199)
                            pdf.cell(shop_w, row_h, f"{_fmt_qty(v)}*", border=1, align="C", fill=True)
                        else:
                            pdf.cell(shop_w, row_h, _fmt_qty(v) if v > 0 else "-", border=1, align="C")
                    day_tot = dr["qtys"][d_idx]
                    if dr["changed_days"][d_idx]:
                        pdf.set_fill_color(254, 243, 199)
                        pdf.cell(tot_w, row_h, f"{_fmt_qty(day_tot)}*", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")
                    else:
                        pdf.cell(tot_w, row_h, _fmt_qty(day_tot) if day_tot > 0 else "-", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

                pdf.ln(1.5)
                pdf.set_font(font_family, "", 7.2)
                pdf.set_text_color(110, 100, 90)
                pdf.cell(page_w, 4.5, "備註：甜1200g 已按原表 ÷12 換算；朱古力布里歐單位為 kg。黃底及 * 號為特別日臨時調整。", new_x="LMARGIN", new_y="NEXT")
                pdf.set_text_color(20, 20, 20)
        else:
            # 5..14 days -> single compact A4 summary across all dates
            _draw_page_header(
                "3/F 麵團數量總表（全線 5 店合計）",
                f"共 {n_days} 日（* = 特別日臨時調整）",
            )
            hdr_h, row_h, fsz = _fit_row_metrics(total_visual_rows, has_footer_note=True)
            name_w = min(46.0, max(30.0, page_w * 0.22))
            day_w = (page_w - name_w - total_w) / max(n_days, 1)

            pdf.set_fill_color(245, 240, 232)
            pdf.set_font(font_family, "", min(8.2, fsz + 0.2))
            pdf.cell(name_w, hdr_h, "麵團項目", border=1, fill=True)
            for d in days:
                lbl = f"{d['short_date']}({d['dow_label']})" if n_days <= 9 else d["short_date"]
                pdf.cell(day_w, hdr_h, lbl, border=1, align="C", fill=True)
            pdf.cell(total_w, hdr_h, "合計", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

            cur_grp = None
            for dr in dough_rows:
                if dr["group"] != cur_grp:
                    cur_grp = dr["group"]
                    pdf.set_fill_color(240, 236, 229)
                    pdf.set_font(font_family, "", min(8.0, fsz + 0.1))
                    pdf.set_text_color(120, 53, 15)
                    pdf.cell(page_w, row_h, f"  {cur_grp}", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
                    pdf.set_text_color(20, 20, 20)

                pdf.set_font(font_family, "", fsz)
                lbl = f"{dr['dough']}({dr['unit']})" if dr.get("unit") else dr["dough"]
                pdf.cell(name_w, row_h, _pdf_safe_text(lbl, 20), border=1)
                for idx, q in enumerate(dr["qtys"]):
                    if dr["changed_days"][idx]:
                        pdf.set_fill_color(254, 243, 199)
                        pdf.cell(day_w, row_h, f"{_fmt_qty(q)}*", border=1, align="C", fill=True)
                    else:
                        pdf.cell(day_w, row_h, _fmt_qty(q) if q > 0 else "-", border=1, align="C")
                pdf.cell(total_w, row_h, _fmt_qty(dr["total"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

            pdf.ln(1.2)
            pdf.set_font(font_family, "", 7.0)
            pdf.set_text_color(110, 100, 90)
            pdf.cell(page_w, 4.2, "備註：甜1200g 已按原表 ÷12 換算；朱古力布里歐單位為 kg。黃底及 * 號為特別日臨時調整。", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(20, 20, 20)

    # 2. Dedicated Single-Page Handout per Retail Shop (SKU | 項目 | Dates | 合計 — no 麵團 column)
    for sc in target_shops:
        sdata = matrix["shops"].get(sc)
        if not sdata:
            continue
        _draw_page_header(
            f"分店落貨表 — {sdata['shop_label']}",
            f"本店合計：{_fmt_qty(sdata['grand_total'])} 件 | 臨時調整 {sdata['changed_count']} 格（底色 + * 標示）",
        )

        active_rows = [r for r in sdata["rows"] if r["total"] > 0 or r["changed"]]
        hdr_h, row_h, fsz = _fit_row_metrics(len(active_rows), has_footer_note=True)
        sku_w = 15.0
        day_w_shop = min(26.0, max(12.0, (page_w - sku_w - total_w - 50.0) / max(n_days, 1)))
        name_w = max(36.0, page_w - sku_w - total_w - (day_w_shop * n_days))

        pdf.set_fill_color(245, 240, 232)
        pdf.set_font(font_family, "", min(8.2, fsz + 0.3))
        pdf.cell(sku_w, hdr_h, "SKU", border=1, fill=True)
        pdf.cell(name_w, hdr_h, "項目", border=1, fill=True)
        for d in days:
            lbl = f"{d['short_date']}({d['dow_label']})" if n_days <= 9 else d["short_date"]
            pdf.cell(day_w_shop, hdr_h, lbl, border=1, align="C", fill=True)
        pdf.cell(total_w, hdr_h, "合計", border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

        for row in active_rows:
            pdf.set_font(font_family, "", fsz)
            pdf.cell(sku_w, row_h, _pdf_safe_text(row["sku"], 8), border=1)
            pdf.cell(name_w, row_h, _pdf_safe_text(row["name"], 32), border=1)
            for dcell in row["days"]:
                q = dcell["qty"]
                if dcell["changed"]:
                    pdf.set_fill_color(254, 243, 199)
                    pdf.cell(day_w_shop, row_h, f"{_fmt_qty(q)}*", border=1, align="C", fill=True)
                else:
                    pdf.cell(day_w_shop, row_h, _fmt_qty(q) if q > 0 else "-", border=1, align="C")
            pdf.cell(total_w, row_h, _fmt_qty(row["total"]), border=1, align="R", new_x="LMARGIN", new_y="NEXT")

        pdf.set_fill_color(245, 240, 232)
        pdf.set_font(font_family, "", min(8.2, fsz + 0.2))
        pdf.cell(sku_w + name_w, hdr_h, _pdf_safe_text(f"{sdata['shop_label']} 每日合計", 28), border=1, fill=True)
        for dtot in sdata["day_totals"]:
            pdf.cell(day_w_shop, hdr_h, _fmt_qty(dtot), border=1, align="C", fill=True)
        pdf.cell(total_w, hdr_h, _fmt_qty(sdata["grand_total"]), border=1, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

        pdf.ln(1.2)
        pdf.set_font(font_family, "", 7.0)
        pdf.set_text_color(110, 100, 90)
        pdf.cell(
            page_w,
            4.2,
            "備註：黃底及 * 號代表此特別日臨時調整之落貨量（不影響常規每週落貨表）。",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_text_color(20, 20, 20)

    raw = pdf.output()
    return bytes(raw) if isinstance(raw, (bytes, bytearray)) else raw.encode("latin-1")


def build_special_plan_xlsx(
    matrix: dict[str, Any],
    *,
    company_name: str,
    title: str,
    note: str = "",
) -> bytes:
    """Export multi-tab printable Excel workbook (3F_總表 + WC/HKU/JD/TW/TKS) with live SUM formulas."""
    wb = openpyxl.Workbook()
    days = matrix["days"]
    n_days = len(days)
    date_range_str = (
        days[0]["iso"] if n_days == 1 else f"{matrix['start_date']} ~ {matrix['end_date']}"
    )
    clean_title = title.strip() or f"特別日臨時落貨表 ({date_range_str})"

    hdr_fill = PatternFill("solid", fgColor="292524")
    sub_fill = PatternFill("solid", fgColor="F5F0E8")
    chg_fill = PatternFill("solid", fgColor="FEF3C7")
    hdr_font = Font(bold=True, color="FFFFFF", size=11)
    th_font = Font(bold=True, color="292524", size=10)
    bold_font = Font(bold=True, size=10)
    thin = Side(style="thin", color="D6D3D1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def _style_sheet_print(ws: Any) -> None:
        ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if n_days > 5 else ws.ORIENTATION_PORTRAIT
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 1

    # Tab 1: 3F_麵團數量表 (exact per-date shop breakdown + 3/F total with SUM formulas)
    ws3 = wb.active
    ws3.title = "3F_麵團數量表"
    _style_sheet_print(ws3)
    shops_list = list(matrix["shop_order"])
    total_cols_3f = 1 + len(shops_list) + 1
    ws3.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols_3f)
    c1 = ws3.cell(1, 1, f"3/F 麵團數量表 — {clean_title} ({company_name})")
    c1.fill = hdr_fill
    c1.font = hdr_font
    ws3.row_dimensions[1].height = 24

    ws3.cell(
        2,
        1,
        f"日期：{date_range_str}（甜1200g 已 ÷12；朱古力布里歐為 kg）"
        + (f"   |   特別指示：{note.strip()}" if note.strip() else ""),
    )
    ws3.cell(2, 1).font = Font(italic=True, color="78350F", size=10)

    grp_fill = PatternFill("solid", fgColor="EFECE6")
    r = 4
    for d_idx, d in enumerate(days):
        hol_str = f" · 紅日({d['holiday']})" if d["holiday"] else ""
        ws3.merge_cells(start_row=r, start_column=1, end_row=r, end_column=total_cols_3f)
        dc = ws3.cell(r, 1, f"{d['iso']} ({d['dow_label']}){hol_str} — 3/F 麵團數量表")
        dc.font = Font(bold=True, color="92400E", size=10.5)
        r += 1

        headers_d = ["麵團項目", *shops_list, "3/F 總計"]
        for c_idx, h in enumerate(headers_d, start=1):
            hc = ws3.cell(r, c_idx, h)
            hc.font = th_font
            hc.fill = sub_fill
            hc.border = border
            if c_idx >= 2:
                hc.alignment = Alignment(horizontal="center")
        r += 1

        cur_grp = None
        for dr in matrix["kitchen_3f"]["dough_rows"]:
            if dr["group"] != cur_grp:
                cur_grp = dr["group"]
                ws3.merge_cells(start_row=r, start_column=1, end_row=r, end_column=total_cols_3f)
                gc = ws3.cell(r, 1, cur_grp)
                gc.font = Font(bold=True, color="78350F", size=9.5)
                gc.fill = grp_fill
                for ci in range(1, total_cols_3f + 1):
                    ws3.cell(r, ci).border = border
                r += 1

            lbl = f"{dr['dough']} ({dr['unit']})" if dr.get("unit") else dr["dough"]
            ws3.cell(r, 1, lbl).border = border
            for s_idx, sc in enumerate(shops_list):
                v = (dr["by_shop"].get(sc) or [0.0] * n_days)[d_idx]
                chg = (dr["by_shop_changed"].get(sc) or [False] * n_days)[d_idx]
                c = ws3.cell(r, 2 + s_idx, v)
                c.alignment = Alignment(horizontal="center")
                c.border = border
                if chg:
                    c.fill = chg_fill
                    c.font = bold_font
            scol = get_column_letter(2)
            ecol = get_column_letter(1 + len(shops_list))
            tc = ws3.cell(r, total_cols_3f, f"=SUM({scol}{r}:{ecol}{r})")
            tc.font = bold_font
            tc.alignment = Alignment(horizontal="right")
            tc.border = border
            if dr["changed_days"][d_idx]:
                tc.fill = chg_fill
            r += 1
        r += 1

    ws3.column_dimensions["A"].width = 22
    for idx in range(len(shops_list) + 1):
        ws3.column_dimensions[get_column_letter(2 + idx)].width = 12

    # Tab 2 (if baked_dispatch exists): 3F_熟包落貨表
    baked_info = matrix.get("baked_3f") or {}
    baked_days = list(baked_info.get("days") or [])
    if baked_days:
        b_shops = list(baked_info.get("shop_order") or shops_list)
        wsb = wb.create_sheet(title="3F_熟包落貨表", index=0)
        _style_sheet_print(wsb)
        b_cols = 1 + len(b_shops) + 1
        wsb.merge_cells(start_row=1, start_column=1, end_row=1, end_column=b_cols)
        bc1 = wsb.cell(1, 1, f"3/F 熟包落貨表 — {clean_title} ({company_name})")
        bc1.fill = hdr_fill
        bc1.font = hdr_font
        wsb.row_dimensions[1].height = 24
        wsb.cell(2, 1, f"日期：{date_range_str}（黃底為特別日臨時調整數量）" + (f" | {note.strip()}" if note.strip() else ""))
        wsb.cell(2, 1).font = Font(italic=True, color="78350F", size=10)

        rb = 4
        for bd in baked_days:
            hol_str = f" · 紅日({bd['holiday']})" if bd["holiday"] else ""
            wsb.merge_cells(start_row=rb, start_column=1, end_row=rb, end_column=b_cols)
            dc = wsb.cell(rb, 1, f"{bd['iso']} ({bd['dow_label']}){hol_str} — 3/F 熟包 (包)")
            dc.font = Font(bold=True, color="92400E", size=10.5)
            rb += 1

            for c_idx, h in enumerate(["熟包項目", *b_shops, "3/F 總計"], start=1):
                hc = wsb.cell(rb, c_idx, h)
                hc.font = th_font
                hc.fill = sub_fill
                hc.border = border
                if c_idx >= 2:
                    hc.alignment = Alignment(horizontal="center")
            rb += 1
            start_rb = rb
            for br in bd["rows"]:
                wsb.cell(rb, 1, br["name"]).border = border
                for s_idx, sc in enumerate(b_shops):
                    scell = br["shops"].get(sc) or {}
                    c = wsb.cell(rb, 2 + s_idx, None if scell.get("no_input") else scell.get("qty", 0))
                    c.alignment = Alignment(horizontal="center")
                    c.border = border
                    if scell.get("changed"):
                        c.fill = chg_fill
                        c.font = bold_font
                scol = get_column_letter(2)
                ecol = get_column_letter(1 + len(b_shops))
                tc = wsb.cell(rb, b_cols, f"=SUM({scol}{rb}:{ecol}{rb})")
                tc.font = bold_font
                tc.alignment = Alignment(horizontal="right")
                tc.border = border
                if br["changed"]:
                    tc.fill = chg_fill
                rb += 1
            if rb > start_rb:
                wsb.cell(rb, 1, "合計 (包)").font = bold_font
                wsb.cell(rb, 1).fill = sub_fill
                wsb.cell(rb, 1).border = border
                for idx in range(len(b_shops) + 1):
                    col = 2 + idx
                    col_l = get_column_letter(col)
                    tc = wsb.cell(rb, col, f"=SUM({col_l}{start_rb}:{col_l}{rb - 1})")
                    tc.font = bold_font
                    tc.fill = sub_fill
                    tc.alignment = Alignment(horizontal="center")
                    tc.border = border
                rb += 1
            rb += 1

        wsb.column_dimensions["A"].width = 24
        for idx in range(len(b_shops) + 1):
            wsb.column_dimensions[get_column_letter(2 + idx)].width = 12

    # Tabs 2..6: One tab per shop
    for sc in matrix["shop_order"]:
        sdata = matrix["shops"].get(sc)
        if not sdata:
            continue
        ws = wb.create_sheet(title=sc[:31])
        _style_sheet_print(ws)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=3 + n_days)
        c1 = ws.cell(1, 1, f"{sdata['shop_label']} 特別日落貨表 — {clean_title}")
        c1.fill = hdr_fill
        c1.font = hdr_font
        ws.row_dimensions[1].height = 24

        ws.cell(2, 1, f"日期：{date_range_str}（黃底為特別日臨時調整數量）" + (f" | {note.strip()}" if note.strip() else ""))
        ws.cell(2, 1).font = Font(italic=True, color="78350F", size=10)

        headers_s = ["SKU", "項目", *[f"{d['short_date']} ({d['dow_label']})" for d in days], "合計"]
        for c_idx, h in enumerate(headers_s, start=1):
            hc = ws.cell(4, c_idx, h)
            hc.font = th_font
            hc.fill = sub_fill
            hc.border = border
            if c_idx >= 3:
                hc.alignment = Alignment(horizontal="center")

        r = 5
        start_r = r
        for row in sdata["rows"]:
            if row["total"] <= 0 and not row["changed"]:
                continue
            ws.cell(r, 1, row["sku"]).border = border
            ws.cell(r, 2, row["name"]).border = border
            for idx, dcell in enumerate(row["days"]):
                c = ws.cell(r, 3 + idx, dcell["qty"])
                c.alignment = Alignment(horizontal="center")
                c.border = border
                if dcell["changed"]:
                    c.fill = chg_fill
                    c.font = bold_font
            scol = get_column_letter(3)
            ecol = get_column_letter(2 + n_days)
            tc = ws.cell(r, 3 + n_days, f"=SUM({scol}{r}:{ecol}{r})")
            tc.font = bold_font
            tc.alignment = Alignment(horizontal="right")
            tc.border = border
            r += 1

        if r > start_r:
            ws.cell(r, 1, "每日合計").font = bold_font
            for c_idx in range(1, 3):
                ws.cell(r, c_idx).fill = sub_fill
                ws.cell(r, c_idx).border = border
            for idx in range(n_days + 1):
                col = 3 + idx
                col_l = get_column_letter(col)
                tc = ws.cell(r, col, f"=SUM({col_l}{start_r}:{col_l}{r - 1})")
                tc.font = bold_font
                tc.fill = sub_fill
                tc.alignment = Alignment(horizontal="center")
                tc.border = border

        ws.column_dimensions["A"].width = 12
        ws.column_dimensions["B"].width = 28
        for idx in range(n_days + 1):
            ws.column_dimensions[get_column_letter(3 + idx)].width = 12

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
