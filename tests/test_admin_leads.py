"""Admin Leads: vendor leads from the website, status new -> contacted -> onboarded, audited."""
import json
import uuid

from sqlalchemy import select

from app.models import AuditLog, VendorLead


async def make_lead(db, **kw) -> VendorLead:
    lead = VendorLead(id=uuid.uuid4(), name="Asha", shop_name="Asha's Kitchen", phone="919876543210",
                      area="Block 34", **kw)
    db.add(lead)
    await db.commit()
    return lead


async def test_list_filter_update_and_audit(client, db_session, factory):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    lead = await make_lead(db_session)
    await make_lead(db_session, status="onboarded")

    listed = (await client.get("/admin/leads", headers=headers)).json()
    new_only = (await client.get("/admin/leads?status=new", headers=headers)).json()
    updated = await client.patch(f"/admin/leads/{lead.id}", headers=headers,
                                 json={"status": "contacted", "admin_note": "Call back Monday"})
    bad = await client.patch(f"/admin/leads/{lead.id}", headers=headers, json={"status": "won"})
    overview = (await client.get("/admin/overview", headers=headers)).json()

    assert listed["counts"] == {"new": 1, "contacted": 0, "onboarded": 1}
    assert [x["id"] for x in new_only["leads"]] == [str(lead.id)]
    assert (updated.json()["status"], updated.json()["admin_note"]) == ("contacted", "Call back Monday")
    assert bad.status_code == 422
    assert overview["new_leads"] == 0
    row = (await db_session.execute(select(AuditLog).where(AuditLog.action == "lead_updated"))).scalar_one()
    assert json.loads(row.old_value)["status"] == "new" and row.admin_id == admin.id


async def test_leads_need_the_admin_token(client, factory):
    shop = await factory.shop()
    staff = await factory.staff(shop)

    assert (await client.get("/admin/leads")).status_code == 401
    assert (await client.get("/admin/leads", headers=factory.staff_headers(staff))).status_code == 403
