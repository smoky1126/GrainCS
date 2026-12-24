"""Phase 2 Automated Test Suite:
- Module 3: M18 Drive discovery matchers, shipping tab validator & checklist status API
- Module 4: Forecast Studio 100% numeric parity with prod_cal_v4.py + .xlsx export + rules CRUD
- Module 5: Production Qty workbook parser, formula-safety guard, dough impact, Mom parser & 1-click Undo
"""

from __future__ import annotations

import asyncio
import io
import math
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.config import clear_settings_cache, get_settings
from backend.db import init_db
from backend.main import app
from backend.services.forecast_service import (
    build_forecast_workbook_bytes,
    compute_shop_forecast,
    ingest_xlsx_bytes_to_cache,
    list_forecast_rules,
)
from backend.services.m18_service import (
    match_category_from_sheet_name,
    match_month_folder,
    match_shop_code_from_folder,
    parse_shipping_tab_rows,
    sanitize_m18_export_bytes,
)
from backend.services.production_qty_service import (
    apply_production_edits,
    list_qty_audit_batches,
    load_production_workbook_from_xlsx,
    parse_mom_instruction_deterministic,
    undo_production_batch,
    validate_and_preview_edits,
)


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_phase2.db"
    monkeypatch.setenv("GRAINCS_DB", str(db_file))
    monkeypatch.delenv("GRAINCS_SERVER", raising=False)
    clear_settings_cache()
    init_db(db_file)
    yield db_file
    clear_settings_cache()


def _make_sample_shipping_xlsx() -> bytes:
    """Build a realistic monthly shipping .xlsx with Row 3 header, Row 4+ data, combos, -BC/-S, 6-pack & zero-sale day."""
    wb = openpyxl.Workbook()
    # Tab "2" -> 2026-11-02 (Monday) - normal active day with all special rules
    ws2 = wb.active
    ws2.title = "2"
    ws2.append(["日報表"])
    ws2.append([])
    ws2.append(["產品編號", "項目", "昨天剩貨", "入貨", "生產", "銷售", "壞貨", "鎖貨", "試食", "單價", "銷售金額"])
    ws2.append(["A001", "經典牛角", 2, 0, 18, 20, 0, 0, 0, 22, 440])          # sold==avail (20==20) -> sell-out!
    ws2.append(["A001-BC", "經典牛角(禮盒)", 0, 0, 4, 4, 0, 0, 0, 22, 88])    # -BC merges into A001 (+4 avail, +4 sold)
    ws2.append(["T001", "曲奇蛋撻", 0, 0, 10, 8, 0, 0, 0, 12, 96])
    ws2.append(["T002", "曲奇蛋撻(6件)", 0, 0, 2, 2, 0, 0, 0, 68, 136])       # x6 -> +12 avail, +12 sold into 曲奇蛋撻
    ws2.append(["H013", "原味牛角包", 0, 0, 10, 6, 0, 0, 0, 20, 120])
    ws2.append(["H014", "朱古力牛角包", 0, 0, 10, 5, 0, 0, 0, 22, 110])
    ws2.append(["CB03", "雙拼套裝", 0, 0, 3, 3, 0, 0, 0, 40, 120])            # splits +3 into H013 and H014
    ws2.append(["C021", "松露塩包", 0, 0, 10, 7, 0, 0, 0, 26, 182])
    ws2.append(["C032", "蝦籽包", 0, 0, 8, 4, 0, 0, 0, 26, 104])
    ws2.append(["C033", "味噌包", 0, 0, 6, 3, 0, 0, 0, 26, 78])
    ws2.append(["CB04", "套裝4", 0, 0, 2, 2, 0, 0, 0, 48, 96])                # +2 into C021 & C032
    ws2.append(["CB05", "套裝5", 0, 0, 1, 1, 0, 0, 0, 48, 48])                # +1 into C021 & C033
    ws2.append(["CB06", "套裝6", 0, 0, 2, 2, 0, 0, 0, 48, 96])                # +2 into C032 & C033

    # Tab "9" -> 2026-11-09 (Monday) - second Monday to verify weekday mean
    ws9 = wb.create_sheet("9")
    ws9.append(["日報表"])
    ws9.append([])
    ws9.append(["產品編號", "項目", "昨天剩貨", "入貨", "生產", "銷售", "壞貨", "鎖貨", "試食", "單價", "銷售金額"])
    ws9.append(["A001", "經典牛角", 0, 0, 24, 24, 0, 0, 0, 22, 528])          # avg avail=24, avg sold=24 -> sell-out!
    ws9.append(["T001", "曲奇蛋撻", 0, 0, 26, 16, 0, 0, 0, 12, 192])          # Day2: avail=22,sold=20; Day9: avail=26,sold=16 -> avg avail=24, avg sold=18

    # Tab "16" -> 2026-11-16 (Monday) - zero sales day (must be skipped!)
    ws16 = wb.create_sheet("16")
    ws16.append(["日報表"])
    ws16.append([])
    ws16.append(["產品編號", "項目", "昨天剩貨", "入貨", "生產", "銷售"])
    ws16.append(["A001", "經典牛角", 0, 0, 10, 0])

    # Tab "23" -> 2026-11-23 (Monday) - excluded via exclude_dates range!
    ws23 = wb.create_sheet("23")
    ws23.append(["日報表"])
    ws23.append([])
    ws23.append(["產品編號", "項目", "昨天剩貨", "入貨", "生產", "銷售"])
    ws23.append(["A001", "經典牛角", 0, 0, 99, 99])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_sample_production_qty_xlsx(path: Path) -> None:
    """Create a faithful mini copy of 分店熟包落貨表_v3 including formulas & HKU blank rain cols."""
    wb = openpyxl.Workbook()
    ws_wc = wb.active
    ws_wc.title = "WC"
    ws_wc.append([None, "生效日期:", None, "=TODAY()"])
    ws_wc.append(["店鋪:", "WC SHOP"])
    ws_wc.append(["每日標準出貨量"])
    ws_wc.append(["產品編號", "項目", "Dough Name", "星期一", "星期二", "星期三", "星期四", "星期五", "大雨", "星期六", "大雨", "星期日/公眾假期", "大雨", "Total"])
    ws_wc.append(["A001", "經典牛角", "牛角", 18, 18, 18, 18, 18, 18, 20, 22, 18, 20, "=SUM(D5:H5,J5,L5)"])
    ws_wc.append(["A003", "朱古力酥", "朱酥", 10, 8, 8, 8, 8, 6, 10, 6, 8, 6, "=SUM(D6:H6,J6,L6)"])
    ws_wc.append(["B001", "原味比高", "比高", 24, 24, 24, 30, 24, 26, 26, 20, 24, 22, "=SUM(D7:H7,J7,L7)"])

    for code in ("HKU", "JD", "TW", "TKS"):
        ws = wb.create_sheet(code)
        ws.append([None, "生效日期:", None, "=TODAY()"])
        ws.append(["店鋪:", f"{code} SHOP"])
        ws.append(["每日標準出貨量"])
        if code == "HKU":
            ws.append(["產品編號", "項目", "Dough Name", "星期一", "星期二", "星期三", "星期四", "星期五", None, "星期六/公眾假期", None, "星期日", "大雨", "Total"])
        else:
            ws.append(["產品編號", "項目", "Dough Name", "星期一", "星期二", "星期三", "星期四", "星期五", "大雨", "星期六/公眾假期", "大雨", "星期日", "大雨", "Total"])
        ws.append(["A001", "經典牛角", "牛角", 5, 5, 5, 5, 5, None if code == "HKU" else 4, 8, None if code == "HKU" else 6, 8, 6, "=SUM(D5:H5,J5,L5)"])
        ws.append(["B001", "原味比高", "比高", 10, 10, 10, 10, 10, None if code == "HKU" else 8, 12, None if code == "HKU" else 10, 12, 10, "=SUM(D6:H6,J6,L6)"])

    ws_baked = wb.create_sheet("熟包落貨表")
    ws_baked.append(["今天日期：", "=TODAY()"])
    ws_baked.append(["分店熟包落貨表"])
    ws_baked.append([])
    ws_baked.append(["項目", "熟包 (包)  出貨: Wed"])
    ws_baked.append([])
    ws_baked.append([None, "WC", "JD", "TW", "HKU", "TKS"])
    ws_baked.append(["生吐司 (五片)", 32, 16, 10, 7, 12])

    ws_ment = wb.create_sheet("明太子蒜球")
    ws_ment.append(["開始日期：", "2026-10-04"])
    ws_ment.append([])
    ws_ment.append([])
    ws_ment.append(["項目", "熟包 (包)  出貨: 星期日"])
    ws_ment.append([])
    ws_ment.append([None, "WC", "JD", "TW", "HKU", "TKS"])
    ws_ment.append(["明太子脆法", "=WC!$D$5/2", "=JD!$D$5/2", "=TW!$D$5/2", "=HKU!$D$5/2", "=TKS!$D$5/2"])

    wb.save(path)


def test_m18_matchers_and_validator(isolated_db):
    assert match_shop_code_from_folder("太古") == "TKS"
    assert match_shop_code_from_folder("灣仔") == "WC"
    assert match_month_folder("2026年_11月", 2026, 11) is True
    assert match_month_folder("2026_3月", 2026, 3) is True
    assert match_month_folder("2026年_12月", 2026, 11) is False
    assert match_category_from_sheet_name("「TKS麵包 出貨表 」-12月") == "BREAD"
    assert match_category_from_sheet_name("「JD甜品 出貨表」-11月") == "PASTRY"
    assert match_category_from_sheet_name("「WC雜貨 出貨表」-11月") == "GROCERY"

    # Pre-flight validation detects header typo ('產品編號4'), stock anomaly, unknown SKU & price mismatch
    rows = [
        ["Title"],
        [],
        ["產品編號4", "項目", "昨天剩貨", "入貨", "生產", "銷售", "壞貨", "鎖貨", "試食", "單價", "銷售金額"],
        ["A001", "經典牛角", 0, 0, 10, 12, 0, 0, 0, 20, 240],  # sold 12 > total_avail 10
        ["Z999", "神秘產品", 0, 0, 5, 5, 0, 0, 0, 10, 300],    # unknown SKU + price mismatch (300 vs 50)
    ]
    parsed = parse_shipping_tab_rows(rows, sku_map={"A001": {"sku": "A001", "name_en": "Croissant", "name_zh": "經典牛角", "category": ""}})
    codes = {w["code"] for w in parsed["warnings"]}
    assert "header_typo" in codes
    assert "stock_anomaly" in codes
    assert "unknown_sku" in codes
    assert "amount_mismatch" in codes
    assert parsed["row_count"] == 2
    assert parsed["total_sold"] == 17.0

    # Export sanitizer fixes '產品編號4' -> '產品編號' in both CSV (preserving BOM) and XLSX
    raw_csv = b"\xef\xbb\xbf" + "日期：,,,\r\n標題,,,\r\n產品編號4,項目,銷售\r\nA001,牛角,10\r\n".encode("utf-8")
    fixed_csv = sanitize_m18_export_bytes(raw_csv, "csv")
    assert fixed_csv.startswith(b"\xef\xbb\xbf")
    assert "產品編號,項目,銷售" in fixed_csv.decode("utf-8-sig")
    assert "產品編號4" not in fixed_csv.decode("utf-8-sig")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A3"] = "產品編號4"
    ws["B3"] = "項目"
    buf = io.BytesIO()
    wb.save(buf)
    fixed_xlsx = sanitize_m18_export_bytes(buf.getvalue(), "xlsx")
    wb2 = openpyxl.load_workbook(io.BytesIO(fixed_xlsx))
    assert wb2.active["A3"].value == "產品編號"
    wb2.close()


def test_m18_status_api_and_rbac(isolated_db):
    client = TestClient(app)
    r_ok = client.patch(
        "/api/m18/status",
        headers={"X-Dev-Role": "cs"},
        json={"target_date": "2026-11-10", "shop_code": "JD", "category": "BREAD", "status": "uploaded"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "uploaded"

    # Production role cannot mutate M18 status
    r_deny = client.patch(
        "/api/m18/status",
        headers={"X-Dev-Role": "production"},
        json={"target_date": "2026-11-10", "shop_code": "JD", "category": "BREAD", "status": "pending"},
    )
    assert r_deny.status_code == 403


def test_forecast_exact_prod_cal_v4_parity_and_xlsx_export(isolated_db):
    xlsx_bytes = _make_sample_shipping_xlsx()
    ing = ingest_xlsx_bytes_to_cache("JD", "BREAD", 2026, 11, xlsx_bytes, source_name="test_nov.xlsx")
    assert ing["days_cached"] == 4

    res = compute_shop_forecast(
        shop_code="JD",
        category="BREAD",
        months=[(2026, 11)],
        exclude_dates=["2026-11-23 ~ 2026-11-30"],
        buffer_pct=0.10,
        sell_out_buffer=0.15,
        cutoff_date=date(2026, 11, 30),
    )

    # Tab 16 (zero sales) & Tab 23 (excluded) must both be omitted -> only 2026-11-02 and 2026-11-09 remain!
    assert res["processed_dates"] == ["2026-11-02", "2026-11-09"]
    mon_rows = {r["product_id"]: r for r in res["weekdays"]["Mon (星期一)"]}

    # A001: Day2=(20+4 avail, 20+4 sold)=24/24; Day9=24/24 -> avg 24/24 -> sell-out 15% -> ceil(24*1.15) = 28
    assert mon_rows["A001"]["avg_available"] == 24
    assert mon_rows["A001"]["avg_sold"] == 24
    assert mon_rows["A001"]["is_sell_out"] is True
    assert mon_rows["A001"]["recommended"] == math.ceil(24 * 1.15)
    assert "A001-BC" not in mon_rows

    # T001 (曲奇蛋撻): Day2=(10+12 avail, 8+12 sold)=22/20; Day9=26/16 -> avg avail=24, avg sold=18 -> normal 10% -> ceil(18*1.10)=20
    assert mon_rows["T001"]["avg_available"] == 24
    assert mon_rows["T001"]["avg_sold"] == 18
    assert mon_rows["T001"]["is_sell_out"] is False
    assert mon_rows["T001"]["recommended"] == math.ceil(18 * 1.10)
    assert "T002" not in mon_rows

    # Combo splits on Day2 only:
    # H013: 6 + CB03(3) = 9 sold, 10+3=13 avail -> ceil(9*1.10) = 10
    assert mon_rows["H013"]["avg_sold"] == 9
    assert mon_rows["H013"]["recommended"] == math.ceil(9 * 1.10)
    # C021: 7 + CB04(2) + CB05(1) = 10 sold -> ceil(10*1.10) = 11
    assert mon_rows["C021"]["avg_sold"] == 10
    assert mon_rows["C021"]["recommended"] == math.ceil(10 * 1.10)
    # C032: 4 + CB04(2) + CB06(2) = 8 sold -> ceil(8*1.10) = 9
    assert mon_rows["C032"]["avg_sold"] == 8
    # C033: 3 + CB05(1) + CB06(2) = 6 sold -> ceil(6*1.10) = 7
    assert mon_rows["C033"]["avg_sold"] == 6
    for cb in ("CB03", "CB04", "CB05", "CB06"):
        assert cb not in mon_rows

    # Export .xlsx and verify exact prod_cal_v4 structure
    out_bytes = build_forecast_workbook_bytes(res)
    wb = openpyxl.load_workbook(io.BytesIO(out_bytes))
    assert wb.sheetnames == ["Weekly Summary (每週總表)", "Mon (星期一)"]
    ws_s = wb["Weekly Summary (每週總表)"]
    assert ws_s["A1"].value == "【報表分析結果】"
    assert "2026-11-02 到 2026-11-09" in str(ws_s["A2"].value)
    assert ws_s["A6"].value == "產品編號 (ID)"
    assert ws_s["C6"].value == "Mon (星期一)"
    wb.close()


def test_forecast_rules_crud_api(isolated_db):
    client = TestClient(app)
    r0 = client.get("/api/forecast/rules")
    assert r0.status_code == 200
    assert len(r0.json()["rules"]) >= 7  # Default prod_cal_v4 rules seeded

    r_add = client.put(
        "/api/forecast/rules",
        json={
            "rule_type": "combo_split",
            "source_match": "CB99",
            "target_skus": ["A001", "A003"],
            "multiplier": 1.0,
            "enabled": True,
            "note": "測試新套裝",
        },
    )
    assert r_add.status_code == 200
    new_id = r_add.json()["rule"]["id"]

    r_del = client.delete(f"/api/forecast/rules/{new_id}")
    assert r_del.status_code == 200
    assert all(r["id"] != new_id for r in list_forecast_rules())


def test_production_qty_formula_safety_mom_parser_and_undo(isolated_db, tmp_path: Path):
    sample_xlsx = tmp_path / "shop_order_v3_copy.xlsx"
    _make_sample_production_qty_xlsx(sample_xlsx)
    wb = load_production_workbook_from_xlsx(sample_xlsx)

    # HKU columns I and K have no header -> must be locked!
    hku_a001 = wb["shops"]["HKU"]["products"][0]
    assert hku_a001["cells"]["rain_wkday"]["locked"] is True
    assert hku_a001["cells"]["rain_sat"]["locked"] is True
    assert hku_a001["cells"]["sat"]["locked"] is False

    # Formula-safety guard must reject: Total column N, read-only 明太子蒜球, dough tab, and HKU locked col I
    bad = validate_and_preview_edits(
        wb,
        [
            {"sheet_tab": "WC", "cell_a1": "N5", "new_value": 999},
            {"sheet_tab": "明太子蒜球", "cell_a1": "B7", "new_value": 10},
            {"sheet_tab": "WC麵團數量表", "cell_a1": "C7", "new_value": 10},
            {"sheet_tab": "HKU", "cell_a1": "I5", "new_value": 5},
        ],
    )
    assert len(bad["edits"]) == 0
    assert len(bad["errors"]) == 4

    # Mom's Cantonese instruction parser
    parsed = parse_mom_instruction_deterministic(
        wb,
        "灣仔經典牛角星期六日改做25個，朱古力酥星期一至五減2個，太古原味比高全部加4",
    )
    assert parsed["engine"] == "deterministic"
    assert not parsed["warnings"]

    edit_map = {(e["sheet_tab"], e["cell_a1"]): e for e in parsed["edits"]}
    # WC A001 Sat(J5: 20->25) & Sun(L5: 18->25)
    assert edit_map[("WC", "J5")]["new_value"] == 25
    assert edit_map[("WC", "L5")]["new_value"] == 25
    # WC A003 Mon(D6: 10->8), Tue..Fri(E6..H6: 8->6)
    assert edit_map[("WC", "D6")]["new_value"] == 8
    assert edit_map[("WC", "E6")]["new_value"] == 6
    # TKS B001 Mon..Fri(D6..H6: 10->14), Sat(J6: 12->16), Sun(L6: 12->16)
    assert edit_map[("TKS", "D6")]["new_value"] == 14
    assert edit_map[("TKS", "J6")]["new_value"] == 16

    # Dough impact must reflect WC 牛角 Sat 20->25 (+5) & Sun 18->25 (+7)
    dough_map = {(d["shop_code"], d["dough_name"], d["day_key"]): d for d in parsed["dough_impacts"]}
    assert dough_map[("WC", "牛角", "sat")]["before"] == 20
    assert dough_map[("WC", "牛角", "sat")]["after"] == 25
    assert dough_map[("WC", "牛角", "sat")]["delta"] == 5

    # Dry-run apply + audit history + 1-click Undo
    settings = get_settings()
    applied = asyncio.run(
        apply_production_edits(
            settings,
            parsed["edits"],
            actor_email="cs@example.com",
            instruction_note="媽媽早安指示測試",
            dry_run_workbook=wb,
        )
    )
    assert applied["updated_cells"] == len(parsed["edits"])
    batch_id = applied["batch_id"]

    batches = list_qty_audit_batches()
    assert batches[0]["batch_id"] == batch_id
    assert batches[0]["rolled_back"] is False

    undone = asyncio.run(undo_production_batch(settings, batch_id, actor_email="cs@example.com", dry_run=True))
    assert undone["restored_cells"] == len(parsed["edits"])
    assert list_qty_audit_batches()[0]["rolled_back"] is True


def test_special_production_plan_crud_3f_totals_pdf_and_xlsx(isolated_db, tmp_path: Path, monkeypatch):
    """Verify temporary special-day production plans (CRUD, 3/F dough/product totals, PDF & Excel exports)."""
    from backend.routers import production_qty as pq_router
    from backend.services.special_plan_service import (
        build_special_plan_pdf,
        build_special_plan_xlsx,
        compute_special_plan_matrix,
    )

    sample_xlsx = tmp_path / "shop_order_v3_special.xlsx"
    _make_sample_production_qty_xlsx(sample_xlsx)
    wb = load_production_workbook_from_xlsx(sample_xlsx)

    async def fake_load_wb(_settings, force_refresh=False):
        return wb

    monkeypatch.setattr(pq_router, "load_production_workbook", fake_load_wb)

    client = TestClient(app)

    # 1. Create a temporary Christmas plan (2026-12-24 Thu -> 2026-12-25 Fri Holiday)
    payload = {
        "title": "2026 聖誕特別落貨表",
        "start_date": "2026-12-24",
        "end_date": "2026-12-25",
        "overrides": {
            "WC": {
                "2026-12-24": {"A001": 40},  # Boost WC croissant from Thu normal to 40
            },
            "TKS": {
                "2026-12-25": {"B001": 28},  # Boost TKS bagel on Christmas Day
            },
        },
        "day_templates": {
            "2026-12-24": "sat",  # Base Christmas Eve on Saturday template
        },
        "note": "平安夜提早半小時出爐",
    }
    r_create = client.post("/api/production-qty/special-plans", json=payload)
    assert r_create.status_code == 200
    plan = r_create.json()["plan"]
    assert plan["title"] == "2026 聖誕特別落貨表"
    assert plan["override_count"] == 2

    # 2. List plans includes the saved plan
    r_list = client.get("/api/production-qty/special-plans")
    assert r_list.status_code == 200
    assert len(r_list.json()["plans"]) == 1

    # 3. Verify 3/F & Shop matrix math: 2026-12-25 auto-uses HK Holiday ('sun') template
    matrix = compute_special_plan_matrix(
        wb,
        start_date=payload["start_date"],
        end_date=payload["end_date"],
        overrides=payload["overrides"],
        day_templates=payload["day_templates"],
    )
    assert matrix["days"][0]["template_key"] == "sat"
    assert matrix["days"][1]["holiday"] == "聖誕節"
    assert matrix["days"][1]["template_key"] == "sun"

    wc_a001 = next(r for r in matrix["shops"]["WC"]["rows"] if r["sku"] == "A001")
    assert wc_a001["days"][0]["base_qty"] == 20
    assert wc_a001["days"][0]["qty"] == 40
    assert wc_a001["days"][0]["changed"] is True
    assert wc_a001["days"][0]["diff"] == 20

    # 3/F Dough totals must include the +20 override on day 0
    kf_croissant = next(d for d in matrix["kitchen_3f"]["dough_rows"] if d["dough"] == "牛角")
    assert kf_croissant["changed_days"][0] is True
    assert kf_croissant["qtys"][0] == kf_croissant["base_qtys"][0] + 20
    assert kf_croissant["by_shop"]["WC"][0] == 40
    assert kf_croissant["by_shop_changed"]["WC"][0] is True

    # 4. Export full PDF packet (for 2 days: 1 packed page for baked_3f + 1 packed landscape page for 3/F dough + 1 page per shop)
    baked_pages = 1 if matrix["baked_3f"]["days"] else 0
    r_pdf = client.post("/api/production-qty/special-plans/export-pdf", json={**payload, "scope": "all"})
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"].startswith("application/pdf")
    assert r_pdf.content.startswith(b"%PDF-")
    expected_pages = baked_pages + 1 + len(wb["shop_order"])
    assert f"/Count {expected_pages}".encode() in r_pdf.content

    r_pdf_wc = client.post("/api/production-qty/special-plans/export-pdf", json={**payload, "scope": "WC"})
    assert r_pdf_wc.status_code == 200
    assert r_pdf_wc.content.startswith(b"%PDF-")
    # Single shop handout MUST be strictly 1 page (never spill onto page 2)
    assert b"/Count 1" in r_pdf_wc.content

    r_pdf_3f = client.post("/api/production-qty/special-plans/export-pdf", json={**payload, "scope": "3f"})
    assert r_pdf_3f.status_code == 200
    assert r_pdf_3f.content.startswith(b"%PDF-")
    # 2 days side-by-side pack onto 1 single Landscape A4 page
    assert b"/Count 1" in r_pdf_3f.content

    # 4b. Verify 14-day landscape PDF renders cleanly (1 summary per 3/F section + 1 per shop) with emoji stripped
    long_payload = {
        **payload,
        "start_date": "2026-12-20",
        "end_date": "2027-01-02",
        "note": "🎄 聖誕及新年 14 日特別排班",
    }
    r_pdf_14 = client.post("/api/production-qty/special-plans/export-pdf", json={**long_payload, "scope": "all"})
    assert r_pdf_14.status_code == 200
    assert r_pdf_14.content.startswith(b"%PDF-")
    expected_14 = (1 if baked_pages else 0) + 1 + len(wb["shop_order"])
    assert f"/Count {expected_14}".encode() in r_pdf_14.content

    # 5. Export multi-tab Excel (.xlsx) and verify 3F sheets + all shop sheets exist
    r_xlsx = client.post("/api/production-qty/special-plans/export-xlsx", json=payload)
    assert r_xlsx.status_code == 200
    wb_out = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
    assert "3F_麵團數量表" in wb_out.sheetnames
    if baked_pages:
        assert "3F_熟包落貨表" in wb_out.sheetnames
    assert "WC" in wb_out.sheetnames
    assert "TKS" in wb_out.sheetnames
    wb_out.close()

    # 6. Delete saved plan cleanly
    r_del = client.delete(f"/api/production-qty/special-plans/{plan['id']}")
    assert r_del.status_code == 200
    assert client.get("/api/production-qty/special-plans").json()["plans"] == []

