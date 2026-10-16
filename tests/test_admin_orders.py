"""Admin order support: find (number + date, or phone, masked), timeline, cancel, idempotent refund."""
from sqlalchemy import func, select

from app.models import AuditLog, Order, OrderStatus, PaymentRefund


async def paid(factory, status=OrderStatus.confirmed, phone="919876512345"):
    shop = await factory.shop("Dosa Point")
    item = await factory.menu_item(shop)
    order = await factory.order(shop, item, status=status, phone=phone)
    order.razorpay_payment_id = f"pay_{order.id.hex[:12]}"
    await factory.session.commit()
    return order


async def test_find_by_number_and_by_phone_masks_the_phone(client, factory):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    order = await paid(factory)

    by_number = (await client.get("/admin/orders?q=1", headers=headers)).json()
    by_phone = (await client.get("/admin/orders?q=98765 12345", headers=headers)).json()
    other = (await client.get("/admin/orders?q=9000000000", headers=headers)).json()

    assert [o["id"] for o in by_number] == [str(order.id)]
    assert [o["id"] for o in by_phone] == [str(order.id)]
    assert other == []
    assert by_phone[0]["phone_masked"] == "+91******2345"
    assert "9876512345" not in str(by_phone)


async def test_admin_cancel_paid_refunds_full_and_audits(client, db_session, factory, fake_razorpay, sent_whatsapp):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    order = await paid(factory)

    resp = await client.post(f"/admin/orders/{order.id}/cancel", headers=headers, json={})
    again = await client.post(f"/admin/orders/{order.id}/cancel", headers=headers, json={})
    detail = (await client.get(f"/admin/orders/{order.id}", headers=headers)).json()

    assert resp.json() == {"status": "cancelled", "was_paid": True, "refund_status": "processed"}
    assert again.status_code == 409
    assert [(r["amount"], r["reason"], r["status"]) for r in detail["refunds"]] == [
        ("82.00", "admin_cancelled", "processed")]
    assert len(fake_razorpay.refunds) == 1
    actions = [t["action"] for t in detail["timeline"]]
    assert "cancelled_by_admin" in actions and "order_cancelled" in actions
    assert any(t["admin_username"] == "root" for t in detail["timeline"])
    assert len(sent_whatsapp) == 1


async def test_refund_twice_is_one_refund(client, db_session, factory, fake_razorpay, sent_whatsapp):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    order = await paid(factory, status=OrderStatus.abandoned)

    first = await client.post(f"/admin/orders/{order.id}/refund", headers=headers, json={})
    second = await client.post(f"/admin/orders/{order.id}/refund", headers=headers, json={})

    assert (first.json()["status"], first.json()["already_refunded"]) == ("processed", False)
    assert (second.json()["status"], second.json()["already_refunded"]) == ("processed", True)
    assert len(fake_razorpay.refunds) == 1
    assert await db_session.scalar(select(func.count(PaymentRefund.id))) == 1
    assert await db_session.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "refund_started")) == 1


async def test_refund_refused_for_live_or_unpaid_orders(client, factory, fake_razorpay):
    admin, _ = await factory.admin()
    headers = factory.admin_headers(admin)
    live = await paid(factory, status=OrderStatus.ready)
    unpaid = await paid(factory, status=OrderStatus.cancelled)
    unpaid.razorpay_payment_id = None
    await factory.session.commit()

    assert (await client.post(f"/admin/orders/{live.id}/refund", headers=headers, json={})).status_code == 409
    assert (await client.post(f"/admin/orders/{unpaid.id}/refund", headers=headers, json={})).status_code == 409
    assert fake_razorpay.refunds == []
    assert (await factory.session.get(Order, live.id)).status == OrderStatus.ready
