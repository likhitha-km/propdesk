"""End-to-end workflow tests against real PostgreSQL databases (one per customer) and the real models.

Runs the Phase 1 story: a tenant calls -> helpdesk logs the ticket -> linked to CRM records ->
analysed -> allocated (backup when primary is on leave) -> worked and resolved -> SLA and alerts ->
manager dashboard -> reports, plus access control, isolation, migration and failure handling.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import io

import pytest
from sqlalchemy import func, select, update

from app.models import AiPrediction, Notification, Ticket, User
from tests.conftest import client, db, login, tenant_session

S: dict = {}  # shared state across the ordered story


async def find_resident(c, q):
    r = await c.get("/api/v1/residents", params={"q": q})
    assert r.status_code == 200
    return r.json()["items"][0]


async def prop(c, code):
    return next(p for p in (await c.get("/api/v1/properties")).json() if p["code"] == code)


# --- 1. Sign-in -------------------------------------------------------------------------------
async def test_login_and_profile():
    c = await login("priya.sharma@lakeview.example")
    me = (await c.get("/api/v1/auth/me")).json()
    assert me["organisation"]["id"] == "lakeview"
    assert me["user"]["role"] == "Helpdesk Executive"
    assert "tickets.create" in me["user"]["permissions"] and "dashboard.view" not in me["user"]["permissions"]
    bad = await (await client()).post("/api/v1/auth/login", json={"email": "priya.sharma@lakeview.example", "password": "wrong-password1"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "BAD_CREDENTIALS"


async def test_csrf_required_for_changes():
    c = await login("priya.sharma@lakeview.example")
    del c.headers["X-CSRF-Token"]
    r = await c.post("/api/v1/notifications/read", json={"all": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF"


# --- 2-6. Log a call, link records, analyse, allocate with backup ---------------------------------------
async def test_log_call_links_records_analyses_and_allocates_backup():
    c = await login("priya.sharma@lakeview.example")
    sor = await prop(c, "SOR")
    res = await find_resident(c, "Kavitha Hegde")
    assert res["unit"]["code"] == "B-902" and res["lease"]
    r = await c.post("/api/v1/tickets", json={
        "property_id": sor["id"], "resident_id": res["id"], "caller_phone": res["phone"], "channel": "Phone call",
        "subject": "Water leaking from bathroom ceiling",
        "description": "Resident says water is dripping from the bathroom ceiling since morning, probably a pipe leak from the flat above."})
    assert r.status_code == 201, r.text
    number = r.json()["number"]
    assert number == "SOR-00101"  # continues after the imported history
    S["leak"] = number
    t = (await c.get(f"/api/v1/tickets/{number}")).json()
    # CRM links: the active lease and unit were filled from the resident.
    assert t["resident"]["name"] == "Kavitha Hegde" and t["unit"]["code"] == "B-902" and t["lease"]["reference"].startswith("L-SOR-")
    # Automatic analysis stored on the ticket.
    assert t["analysis_status"] == "done"
    assert t["category"]["name"] == "Plumbing" and t["category_source"] == "auto"
    assert t["sentiment"] in ("Negative", "Neutral", "Positive") and t["sentiment_confidence"] is not None
    assert t["resolve_due_at"] and t["respond_due_at"]
    # Allocation: primary plumber (Venkatesh B) is on leave -> first backup Mahesh Naik.
    assert t["assignee"]["name"] == "Mahesh Naik", t["assignments"]
    assert t["status"] == "assigned"
    assert "Venkatesh B is on leave" in t["assignments"][0]["explanation"]
    assert t["backup"]["name"] == "Anil Kumar"
    async with await tenant_session(db("lakeview")) as s:
        tid = await s.scalar(select(Ticket.id).where(Ticket.number == number))
        kinds = set((await s.scalars(select(AiPrediction.kind).where(AiPrediction.ticket_id == tid))).all())
        assert {"category", "sentiment", "urgency"} <= kinds


async def test_primary_assignee_when_available():
    c = await login("priya.sharma@lakeview.example")
    sor = await prop(c, "SOR")
    res = await find_resident(c, "Mary Iyer")
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "resident_id": res["id"], "subject": "Bedroom switch board sparking",
                                               "description": "Switch board in the bedroom gave sparks and the MCB tripped. No power in bedroom."})
    t = (await c.get(f"/api/v1/tickets/{r.json()['number']}")).json()
    assert t["category"]["name"] == "Electrical"
    assert t["priority"] == "Urgent" and "Safety risk" in t["urgency_signals"]
    assert t["assignee"]["name"] == "Raju Shivanna"  # the rule's primary, who is available
    S["sparks"] = t["number"]


async def test_validation_and_cross_property_links_rejected():
    c = await login("priya.sharma@lakeview.example")
    sor, mga = await prop(c, "SOR"), await prop(c, "MGA")
    mga_res = await find_resident(c, "Aditi Menon")
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "resident_id": mga_res["id"], "subject": "Leak",
                                               "description": "Something is leaking in the kitchen area."})
    assert r.status_code == 422 and "not registered at this property" in r.json()["error"]["message"]
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "caller_name": "Visitor", "subject": "Hi", "description": "short"})
    assert r.status_code == 422
    r = await c.post("/api/v1/tickets", json={"property_id": mga["id"], "caller_name": "Guard", "subject": "Gate not closing",
                                               "description": "The main gate motor is jammed and the gate will not close."})
    assert r.status_code == 422 and "unit or the common area" in r.json()["error"]["message"]


async def test_inference_failure_does_not_block_ticket(monkeypatch):
    from app.modules.ai import service as ai
    async def boom(*a, **k):
        raise RuntimeError("model unavailable")
    monkeypatch.setattr(ai, "analyse_text", boom)
    monkeypatch.setattr(ai, "MAX_ATTEMPTS", 1)
    c = await login("priya.sharma@lakeview.example")
    sor = await prop(c, "SOR")
    areas = (await c.get(f"/api/v1/properties/{sor['id']}/common-areas")).json()
    pool = next(a for a in areas if a["name"] == "Swimming pool")
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "common_area_id": pool["id"], "caller_name": "Resident",
                                               "subject": "Pool water cloudy", "description": "The pool water looks cloudy and green today."})
    assert r.status_code == 201
    t = (await c.get(f"/api/v1/tickets/{r.json()['number']}")).json()
    assert t["analysis_status"] == "failed" and t["needs_category_review"] is True
    assert t["resolve_due_at"] is not None  # service levels still apply


# --- 7-8. Staff work the ticket ------------------------------------------------------------------------
async def test_staff_work_reply_resolve_close():
    m = await login("mahesh.naik@lakeview.example")
    mine = (await m.get("/api/v1/tickets", params={"assignee": "me", "status": "active"})).json()
    assert S["leak"] in [x["number"] for x in mine["items"]]
    # Field staff only see their own work.
    assert (await m.get(f"/api/v1/tickets/{S['sparks']}")).status_code == 404
    assert (await m.get("/api/v1/dashboard")).status_code == 403
    r = await m.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "start"})
    assert r.json()["status"] == "in_progress"
    r = await m.post(f"/api/v1/tickets/{S['leak']}/comments", json={"kind": "reply",
                     "body": "Resident called again, very upset that water is still dripping and nobody has come. Unacceptable."})
    assert r.status_code == 201
    t = (await m.get(f"/api/v1/tickets/{S['leak']}")).json()
    reply = [x for x in t["comments"] if x["kind"] == "reply"][0]
    assert reply["sentiment"] == "Negative"  # replies are re-scored
    assert t["sentiment"] == "Negative"
    r = await m.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "hold", "note": "Waiting for the plumber's spare part"})
    assert r.json()["status"] == "on_hold"
    r = await m.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "resolve", "note": ""})
    assert r.status_code == 422
    r = await m.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "resolve", "note": "Replaced the leaking joint in the flat above."})
    assert r.json()["status"] == "resolved"
    # The helpdesk confirms with the resident and closes the ticket.
    h = await login("priya.sharma@lakeview.example")
    r = await h.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "close", "rating": 4})
    assert r.json()["status"] == "closed"
    pm = await login("ananya.rao@lakeview.example")
    t = (await pm.get(f"/api/v1/tickets/{S['leak']}")).json()
    assert t["first_response_at"] and t["resolved_at"] and t["closed_at"] and t["rating"] == 4
    types = [e["type"] for e in t["events"]]
    for expected in ("created", "analysed", "assigned", "started", "reply", "on_hold", "resolved", "closed"):
        assert expected in types


async def test_invalid_transition_rejected():
    pm = await login("ananya.rao@lakeview.example")
    r = await pm.post(f"/api/v1/tickets/{S['leak']}/actions", json={"action": "start"})
    assert r.status_code == 409


async def test_decline_reroutes_to_next_person():
    raju = await login("raju.shivanna@lakeview.example")
    reasons = (await raju.get("/api/v1/decline-reasons")).json()
    r = await raju.post(f"/api/v1/tickets/{S['sparks']}/decline", json={"reason_id": reasons[1]["id"]})
    assert r.status_code == 200
    pm = await login("ananya.rao@lakeview.example")
    t = (await pm.get(f"/api/v1/tickets/{S['sparks']}")).json()
    assert t["assignee"]["name"] == "Imran Pasha"  # next backup in the rule


async def test_manager_reassign_and_reclassify():
    pm = await login("ananya.rao@lakeview.example")
    staff = (await pm.get("/api/v1/staff")).json()
    naveen = next(s for s in staff if s["name"] == "Naveen Kumar")
    r = await pm.post(f"/api/v1/tickets/{S['sparks']}/assign", json={"assignee_id": naveen["id"], "note": "Closer to Tower A"})
    assert r.status_code == 200
    cats = (await pm.get("/api/v1/categories")).json()
    elec = next(c for c in cats if c["name"] == "Electrical" and c["parent_id"] is None)
    sub = next(c for c in cats if c["name"] == "Switch / socket / MCB fault")
    r = await pm.patch(f"/api/v1/tickets/{S['sparks']}/classification", json={"category_id": elec["id"], "subcategory_id": sub["id"], "priority": "High"})
    assert r.status_code == 200
    t = (await pm.get(f"/api/v1/tickets/{S['sparks']}")).json()
    assert t["assignee"]["name"] == "Naveen Kumar" and t["priority"] == "High" and t["priority_source"] == "corrected"
    async with await tenant_session(db("lakeview")) as s:
        tid = await s.scalar(select(Ticket.id).where(Ticket.number == S["sparks"]))
        p = await s.scalar(select(AiPrediction).where(AiPrediction.ticket_id == tid, AiPrediction.kind == "category"))
        if t["category_source"] == "corrected":
            assert p.corrected_label == "Switch / socket / MCB fault"


# --- 9-10. SLA, escalations and alerts ------------------------------------------------------------------
async def test_sla_breach_escalates_and_alerts_manager():
    from app.modules import sla
    c = await login("priya.sharma@lakeview.example")
    sor = await prop(c, "SOR")
    res = await find_resident(c, "Chaitra Mehta")
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "resident_id": res["id"], "priority": "High",
                                               "subject": "No water in the flat", "description": "No water supply in the kitchen and bathrooms since 6 am."})
    number = r.json()["number"]
    async with await tenant_session(db("lakeview")) as s:
        # Move the clock: the ticket was logged 10 hours ago.
        past = datetime.now(timezone.utc) - timedelta(hours=10)
        await s.execute(update(Ticket).where(Ticket.number == number).values(created_at=past, respond_due_at=past + timedelta(minutes=30),
                                                                               resolve_due_at=past + timedelta(hours=8)))
        await s.commit()
        counts = await sla.run_checks(s)
        assert counts["resolve_breached"] >= 1 and counts["escalated_l1"] >= 1
        again = await sla.run_checks(s)  # idempotent
        t = await s.scalar(select(Ticket).where(Ticket.number == number))
        assert t.resolve_breached and t.respond_breached and t.escalation_level == 1 and t.escalation_state == "waiting"
        ananya = await s.scalar(select(User.id).where(User.email == "ananya.rao@lakeview.example"))
        notes = (await s.scalars(select(Notification).where(Notification.user_id == ananya, Notification.ticket_id == t.id,
                                                            Notification.kind == "escalated"))).all()
        assert len(notes) == 1
        assert t.assignee_id  # the person working the ticket is told too
        assert await s.scalar(select(func.count()).select_from(Notification).where(
            Notification.user_id == t.assignee_id, Notification.ticket_id == t.id, Notification.kind == "escalated")) == 1
        # Level 2 after the configured delay, sent only to organisation-wide managers.
        await s.execute(update(Ticket).where(Ticket.id == t.id).values(escalated_at=datetime.now(timezone.utc) - timedelta(hours=3)))
        await s.commit()
        assert (await sla.run_checks(s))["escalated_l2"] == 1
    pm = await login("ananya.rao@lakeview.example")
    feed = (await pm.get("/api/v1/notifications")).json()
    assert any(n["kind"] == "escalated" and n["ticket_number"] == number for n in feed["items"])
    lst = (await pm.get("/api/v1/tickets", params={"sla": "breached"})).json()
    assert number in [x["number"] for x in lst["items"]]
    S["breached"] = number


async def test_negative_frustrated_call_alerts_manager():
    c = await login("deepak.gowda@lakeview.example")
    sor = await prop(c, "SOR")
    res = await find_resident(c, "Nandini Prasad")
    r = await c.post("/api/v1/tickets", json={"property_id": sor["id"], "resident_id": res["id"], "subject": "Garbage not collected again",
                                               "description": "This is the third time this week garbage was not collected. Very angry, the corridor smells terrible."})
    number = r.json()["number"]
    pm = await login("ananya.rao@lakeview.example")
    feed = (await pm.get("/api/v1/notifications")).json()
    assert any(n["kind"] == "negative" and n["ticket_number"] == number for n in feed["items"])


async def test_at_risk_is_reported():
    c = await login("priya.sharma@lakeview.example")
    counts = (await c.get("/api/v1/tickets/counts")).json()
    assert counts["breached"] >= 1 and counts["active"] >= 1


# --- 11, 16, 17. Access control and isolation ------------------------------------------------------------
async def test_property_manager_sees_only_authorised_properties():
    vik = await login("vikram.hegde@lakeview.example")  # Maple Grove only
    props = (await vik.get("/api/v1/properties")).json()
    assert [p["code"] for p in props] == ["MGA"]
    assert (await vik.get(f"/api/v1/tickets/{S['breached']}")).status_code == 404
    lst = (await vik.get("/api/v1/tickets")).json()
    assert all(x["property"]["code"] == "MGA" for x in lst["items"])
    sor_id = (await (await login("ananya.rao@lakeview.example")).get("/api/v1/properties")).json()[0]["id"]
    assert (await vik.get("/api/v1/dashboard", params={"property_id": sor_id})).status_code == 403
    d = (await vik.get("/api/v1/dashboard")).json()
    assert [p["code"] for p in d["by_property"]] == ["MGA"]


async def test_other_customer_cannot_reach_lakeview_data():
    hb = await login("olivia.price@harbourline.example")
    assert (await hb.get(f"/api/v1/tickets/{S['breached']}")).status_code == 404  # different database entirely
    names = [p["name"] for p in (await hb.get("/api/v1/properties")).json()]
    assert "Sorrel Oaks Residency" not in names and "The Foundry" in names
    r = await hb.post("/api/v1/auth/switch", json={"customer_id": "lakeview"})
    assert r.status_code == 403
    roles = [x["name"] for x in (await hb.get("/api/v1/roles")).json()]
    assert "Maintenance Operative" in roles  # renamed role, same permission model


async def test_platform_operator_switches_between_member_customers_only():
    k = await login("kavya.rao@propdesk.example")
    me = (await k.get("/api/v1/auth/me")).json()
    assert {m["id"] for m in me["memberships"]} == {"harbourline", "lakeview"}
    assert (await k.post("/api/v1/auth/switch", json={"customer_id": "skyline"})).status_code == 403
    assert (await k.post("/api/v1/auth/switch", json={"customer_id": "harbourline"})).status_code == 200
    assert (await k.get("/api/v1/auth/me")).json()["organisation"]["id"] == "harbourline"
    plat = (await k.get("/api/v1/platform/customers")).json()
    assert {c["id"] for c in plat} >= {"lakeview", "harbourline", "skyline"}
    staff = await login("priya.sharma@lakeview.example")
    assert (await staff.get("/api/v1/platform/customers")).status_code == 403


async def test_platform_admin_created_by_command_can_use_console_only():
    import argparse
    from scripts.manage import cmd_platform_admin
    await cmd_platform_admin(argparse.Namespace(email="Ops.Admin@example.com", name="Ops Admin", password="Console2026pass"))
    ops = await login("ops.admin@example.com", "Console2026pass")
    me = (await ops.get("/api/v1/auth/me")).json()
    assert me["account"]["is_platform_admin"] and me["memberships"] == [] and me["user"] is None
    assert {c["id"] for c in (await ops.get("/api/v1/platform/customers")).json()} >= {"lakeview", "harbourline"}
    assert (await ops.get("/api/v1/tickets")).status_code in (401, 403)  # no organisation data without a membership


async def test_expired_licence_blocks_every_site():
    c = await login("neha.joshi@skyline.example")
    r = await c.get("/api/v1/tickets")
    assert r.status_code == 403 and r.json()["error"]["code"] == "LICENCE_EXPIRED"
    me = (await c.get("/api/v1/auth/me")).json()
    assert me["licence"]["valid"] is False


async def test_configurable_roles_enforced_on_server():
    admin = await login("meera.krishnan@lakeview.example")
    r = await admin.post("/api/v1/roles", json={"name": "Night Supervisor", "description": "Covers the overnight shift",
                                                 "permissions": ["tickets.create", "tickets.view_all", "tickets.assign"], "property_scope": "assigned"})
    assert r.status_code == 201
    role = r.json()
    sor = await prop(admin, "SOR")
    r = await admin.post("/api/v1/staff", json={"full_name": "Night Supervisor One", "email": "night.sup@lakeview.example", "role_id": role["id"],
                                                 "property_ids": [sor["id"]]})
    assert r.status_code == 201 and r.json()["temporary_password"]
    sup = await login("night.sup@lakeview.example", r.json()["temporary_password"])
    assert (await sup.get(f"/api/v1/tickets/{S['breached']}")).status_code == 200  # view_all at SOR
    assert (await sup.get("/api/v1/dashboard")).status_code == 403  # not granted
    assert (await sup.post("/api/v1/roles", json={"name": "Shadow admin", "permissions": ["roles.manage"]})).status_code == 403
    # The owner role can never lose administration rights.
    roles = (await admin.get("/api/v1/roles")).json()
    owner = next(x for x in roles if x["is_protected"])
    r = await admin.put(f"/api/v1/roles/{owner['id']}", json={"name": owner["name"], "permissions": ["tickets.create"], "property_scope": "all"})
    assert r.status_code == 422


# --- 12-14. Dashboard and reports ----------------------------------------------------------------------
async def test_dashboard_reads_persisted_data_and_matches_report():
    pm = await login("ananya.rao@lakeview.example")
    d = (await pm.get("/api/v1/dashboard", params={"start": "2026-10-01", "end": "2026-10-31"})).json()
    assert d["totals"]["logged"] == 48  # October rows in the sample log
    r = await pm.post("/api/v1/reports/generate", json={"kind": "monthly", "month": "2026-10"})
    assert r.status_code == 201
    rid = r.json()["id"]
    lst = (await pm.get("/api/v1/reports")).json()["items"]
    rep = next(x for x in lst if x["id"] == rid)
    for k in ("logged", "resolved", "on_time_percent", "avg_hours_to_resolve", "open_at_end", "overdue_at_end", "negative_percent"):
        assert rep["totals"][k] == d["totals"][k], k
    x = await pm.get(f"/api/v1/reports/{rid}/download", params={"format": "xlsx"})
    p = await pm.get(f"/api/v1/reports/{rid}/download", params={"format": "pdf"})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert p.status_code == 200 and p.content[:4] == b"%PDF"
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[:2] == ["Summary", "By property"] and wb["Tickets logged"].max_row == 49  # header + 48


async def test_dashboard_updates_after_new_ticket():
    pm = await login("ananya.rao@lakeview.example")
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    before = (await pm.get("/api/v1/dashboard", params={"start": today, "end": today})).json()["totals"]["logged"]
    c = await login("priya.sharma@lakeview.example")
    sor = await prop(c, "SOR")
    res = await find_resident(c, "Ravi Varghese")
    await c.post("/api/v1/tickets", json={"property_id": sor["id"], "resident_id": res["id"], "subject": "Intercom dead",
                                          "description": "Intercom handset in the flat is not working, security cannot call."})
    after = (await pm.get("/api/v1/dashboard", params={"start": today, "end": today})).json()["totals"]["logged"]
    assert after == before + 1


async def test_scheduled_reports_created_once():
    from app.modules.reports import scheduled_reports
    async with await tenant_session(db("lakeview")) as s:
        first = await scheduled_reports(s, "Asia/Kolkata")
        second = await scheduled_reports(s, "Asia/Kolkata")
    assert len(first) == 6 and second == []  # daily + monthly for the organisation and for each of its 2 properties


# --- 15. Historical migration ------------------------------------------------------------------------
async def test_history_import_is_rerun_safe_and_reports_problems():
    admin = await login("meera.krishnan@lakeview.example")
    sor = await prop(admin, "SOR")
    data = open(__import__("tests.conftest", fromlist=["SAMPLE"]).SAMPLE, "rb").read()
    r = await admin.post("/api/v1/imports/validate", data={"property_id": str(sor["id"])}, files={"file": ("Sample_Tickets.csv", data, "text/csv")})
    assert r.status_code == 201
    assert r.json()["summary"]["skip"] == 100 and r.json()["summary"]["importable"] == 0
    bad = ("ticket_number,created_at_ist,category,sub_category,subject,description,priority,status,unit,resident\n"
           "SOR-90001,01-11-2026 10:00,Plumbing,Water leakage,Tap leak,Kitchen tap leaking,High,Closed,A-1204,New Person\n"
           "SOR-90002,not a date,Plumbing,,Leak,Leak,High,Open,,\n"
           "SOR-90003,02-11-2026 10:00,Gardening,,Hedge,Hedge needs trimming,Low,Open,,\n"
           "SOR-90001,03-11-2026 10:00,Plumbing,,Again,Again,High,Open,,\n").encode()
    r = await admin.post("/api/v1/imports/validate", data={"property_id": str(sor["id"])}, files={"file": ("extra.csv", bad, "text/csv")})
    rows = {x["row"]: x for x in r.json()["rows"]}
    assert rows[2]["outcome"] == "warning" and rows[3]["outcome"] == "error" and rows[4]["outcome"] == "error" and rows[5]["outcome"] == "error"
    job = r.json()["job_id"]
    r = await admin.post(f"/api/v1/imports/{job}/commit")
    assert r.json()["imported"] == 1 and r.json()["failed"] == 3
    t = (await admin.get("/api/v1/tickets/SOR-90001")).json()
    assert t["is_imported"] and t["status"] == "closed" and t["unit"]["code"] == "A-1204"
    r = await admin.post(f"/api/v1/imports/{job}/commit")
    assert r.status_code == 422  # a completed import cannot be replayed


async def test_import_sends_one_summary_alert_not_one_per_ticket():
    async with await tenant_session(db("lakeview")) as s:
        ananya = await s.scalar(select(User.id).where(User.email == "ananya.rao@lakeview.example"))
        imported_ids = (await s.scalars(select(Ticket.id).where(Ticket.is_imported.is_(True)))).all()
        per_ticket = await s.scalar(select(__import__("sqlalchemy").func.count()).select_from(Notification).where(
            Notification.user_id == ananya, Notification.ticket_id.in_(imported_ids), Notification.kind == "escalated"))
        summary = (await s.scalars(select(Notification).where(Notification.user_id == ananya, Notification.dedupe_key.like("import_overdue:%")))).all()
        from app.modules import sla
        await sla.run_checks(s)
        after = await s.scalar(select(__import__("sqlalchemy").func.count()).select_from(Notification).where(
            Notification.user_id == ananya, Notification.ticket_id.in_(imported_ids), Notification.kind == "escalated"))
    assert len(summary) == 1 and "already overdue" in summary[0].title
    assert per_ticket == 0 and after == 0


async def test_imported_history_preserved():
    pm = await login("ananya.rao@lakeview.example")
    t = (await pm.get("/api/v1/tickets/SOR-00001")).json()
    assert t["is_imported"] and t["status"] == "closed" and t["rating"] == 5
    assert t["assignee"]["name"] == "Siddaraju" and t["unit"]["code"] == "B-902"
    assert t["created_at"].startswith("2026-10-01T05:56")  # 11:26 IST
    t77 = (await pm.get("/api/v1/tickets/SOR-00077")).json()
    assert t77["escalation_level"] == 2 and t77["status"] == "in_progress"


# --- Filters with several values, configurable report contents ----------------------------------------
async def test_filters_accept_several_properties_and_categories():
    rm = await login("rahul.bhat@lakeview.example")  # every property
    sor, mga = await prop(rm, "SOR"), await prop(rm, "MGA")
    both = (await rm.get("/api/v1/tickets", params={"property_id": f"{sor['id']},{mga['id']}", "page_size": 100})).json()
    one = (await rm.get("/api/v1/tickets", params={"property_id": str(sor["id"]), "page_size": 100})).json()
    only_mga = (await rm.get("/api/v1/tickets", params={"property_id": str(mga["id"]), "page_size": 100})).json()
    assert both["total"] == one["total"] + only_mga["total"] and one["total"] > 0
    assert {x["property"]["code"] for x in both["items"]} <= {"SOR", "MGA"}
    cats = [c for c in (await rm.get("/api/v1/categories")).json() if c["parent_id"] is None][:2]
    two = (await rm.get("/api/v1/tickets", params={"category_id": ",".join(str(c["id"]) for c in cats), "status": "", "page_size": 100})).json()
    assert {x["category"] for x in two["items"]} <= {c["name"] for c in cats}
    d_all = (await rm.get("/api/v1/dashboard", params={"start": "2026-10-01", "end": "2026-10-31"})).json()
    d_two = (await rm.get("/api/v1/dashboard", params={"start": "2026-10-01", "end": "2026-10-31", "priority": "Urgent,High"})).json()
    assert d_two["totals"]["logged"] == sum(d_all["by_priority"].get(p, 0) for p in ("Urgent", "High"))
    # Dashboard filters by status, sentiment and assigned staff agree with the unfiltered breakdowns.
    oct_ = {"start": "2026-10-01", "end": "2026-10-31"}
    d_closed = (await rm.get("/api/v1/dashboard", params={**oct_, "status": "closed"})).json()
    assert d_closed["totals"]["logged"] == d_all["by_status"].get("closed", 0)
    d_neg = (await rm.get("/api/v1/dashboard", params={**oct_, "sentiment": "Negative"})).json()
    assert d_neg["totals"]["logged"] == d_all["sentiment"].get("Negative", 0) == d_all["totals"]["negative"]
    worker = next(x for x in d_all["staff"] if x["assigned"])
    d_one = (await rm.get("/api/v1/dashboard", params={**oct_, "assignee_id": str(worker["user_id"])})).json()
    assert d_one["totals"]["logged"] == worker["assigned"] and d_one["totals"]["negative"] == worker["negative"]
    # Sentiment trend: the per-day negative counts add up to the period total.
    assert sum(p["negative"] for p in d_all["trend"]["points"]) == d_all["totals"]["negative"]
    assert (await rm.get("/api/v1/dashboard", params={"sentiment": "Furious"})).status_code == 422
    assert (await rm.get("/api/v1/dashboard", params={"status": "lost"})).status_code == 422
    assert (await rm.get("/api/v1/tickets", params={"property_id": "1,abc"})).status_code == 422
    assert (await rm.get("/api/v1/dashboard", params={"priority": "Whenever"})).status_code == 422
    # A property manager cannot widen the filter to a property they do not cover.
    vik = await login("vikram.hegde@lakeview.example")
    assert (await vik.get("/api/v1/tickets", params={"property_id": f"{sor['id']},{mga['id']}"})).status_code == 403


async def test_report_contents_can_be_chosen_by_permitted_roles():
    from openpyxl import load_workbook
    pm = await login("ananya.rao@lakeview.example")  # Property Manager: may choose contents, may not manage layouts
    setup = (await pm.get("/api/v1/reports/setup")).json()
    assert setup["can_customise"] and not setup["can_configure"]
    contents = {"sections": ["summary", "by_category", "tickets_logged"], "columns": ["subject", "priority", "status"],
                "formats": ["xlsx"], "priorities": ["Urgent", "High"]}
    r = await pm.post("/api/v1/reports/generate", json={"kind": "monthly", "month": "2026-10", "contents": contents})
    assert r.status_code == 201 and r.json()["formats"] == ["xlsx"]
    rid = r.json()["id"]
    x = await pm.get(f"/api/v1/reports/{rid}/download", params={"format": "xlsx"})
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["Summary", "By category", "Tickets logged"]
    header = [c.value for c in wb["Tickets logged"][1]]
    assert header == ["Ticket number", "Subject", "Priority", "Status"]  # ticket number is always kept
    assert {row[2].value for row in wb["Tickets logged"].iter_rows(min_row=2)} <= {"Urgent", "High"}
    assert (await pm.get(f"/api/v1/reports/{rid}/download", params={"format": "pdf"})).status_code == 404
    rep = next(i for i in (await pm.get("/api/v1/reports")).json()["items"] if i["id"] == rid)
    assert rep["filters"] == "Priorities: Urgent, High" and rep["contents_label"] == "Chosen for this report" and rep["pdf_bytes"] is None
    # A PDF made only of ticket lists would be empty, so it is refused with a plain message.
    r = await pm.post("/api/v1/reports/generate", json={"kind": "daily", "contents": {"sections": ["tickets_logged"], "formats": ["pdf"]}})
    assert r.status_code == 422 and "empty" in r.json()["error"]["message"]
    assert (await pm.post("/api/v1/reports/layouts", json={"name": "Mine", "contents": contents})).status_code == 403
    assert (await pm.put("/api/v1/reports/schedule", json={"daily": False})).status_code == 403


async def test_report_layouts_and_automatic_reports_are_configurable():
    from openpyxl import load_workbook
    admin = await login("meera.krishnan@lakeview.example")
    r = await admin.post("/api/v1/reports/layouts", json={"name": "Board pack", "description": "Figures only, no resident details",
                                                         "contents": {"sections": ["summary", "by_property", "trend"], "formats": ["pdf", "xlsx"]}})
    assert r.status_code == 201
    layout = r.json()
    assert (await admin.post("/api/v1/reports/layouts", json={"name": "board pack", "contents": {"sections": ["summary"], "formats": ["pdf"]}})).status_code == 409
    # Editing a layout returns the saved layout, including the time the database stamped on it.
    r = await admin.put(f"/api/v1/reports/layouts/{layout['id']}", json={"name": "Board pack", "description": "Figures only, no resident details",
                                                                         "contents": {"sections": ["summary", "by_property", "trend"], "formats": ["pdf", "xlsx"]}})
    assert r.status_code == 200 and r.json()["updated_at"]
    assert (await admin.put("/api/v1/reports/schedule", json={"daily": True, "monthly": False, "per_property": False,
                                                              "layout_id": layout["id"]})).status_code == 200
    # Automatic reports now use the layout, cover the organisation only and skip the monthly report.
    from app.modules.reports import scheduled_reports
    async with await tenant_session(db("lakeview")) as tdb:
        made = await scheduled_reports(tdb, "Asia/Kolkata", now=datetime(2027, 3, 2, 9, 0, tzinfo=timezone.utc))
    assert made == ["daily 2027-03-01"]
    rep = next(i for i in (await admin.get("/api/v1/reports", params={"kind": "daily"})).json()["items"] if i["period_start"] == "2027-03-01")
    assert rep["contents_label"] == "Board pack" and rep["generated_by"] == "Scheduled"
    wb = load_workbook(io.BytesIO((await admin.get(f"/api/v1/reports/{rep['id']}/download", params={"format": "xlsx"})).content))
    assert wb.sheetnames == ["Summary", "By property", "Daily trend"]
    # Someone with only "view reports" gets the organisation's layout and cannot choose contents.
    roles = (await admin.get("/api/v1/roles")).json()
    r = await admin.post("/api/v1/roles", json={"name": "Report Reader", "permissions": ["reports.view"], "property_scope": "all"})
    r = await admin.post("/api/v1/staff", json={"full_name": "Report Reader One", "email": "reader@lakeview.example", "role_id": r.json()["id"],
                                                 "property_ids": []})
    reader = await login("reader@lakeview.example", r.json()["temporary_password"])
    assert (await reader.post("/api/v1/reports/generate", json={"kind": "daily", "contents": {"sections": ["summary"], "formats": ["pdf"]}})).status_code == 403
    r = await reader.post("/api/v1/reports/generate", json={"kind": "daily"})
    assert r.status_code == 201
    assert next(i for i in (await reader.get("/api/v1/reports")).json()["items"] if i["id"] == r.json()["id"])["contents_label"] == "Board pack"
    # Removing the layout returns the automatic reports to the standard contents.
    assert (await admin.delete(f"/api/v1/reports/layouts/{layout['id']}")).status_code == 204
    s = (await admin.get("/api/v1/reports/setup")).json()
    assert s["schedule"]["layout_id"] is None and not s["layouts"]
    await admin.put("/api/v1/reports/schedule", json={"daily": True, "monthly": True, "per_property": True, "layout_id": None})
    assert len(roles) >= 5
