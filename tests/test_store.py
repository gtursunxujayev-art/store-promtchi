import re
from datetime import UTC, datetime, timedelta

from .conftest import ADMIN_KEY, admin, make_product, post, register, send_event, upload

PDF = b"%PDF-1.4 prompt pack " + bytes(range(256)) * 9  # several 1 KB chunks


def future(days: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def test_pages_render(client):
    p = make_product(client)
    for path in (
        "/",
        "/ru/",
        "/plans",
        "/ru/plans",
        "/support",
        "/terms",
        "/ru/privacy",
        f"/p/{p['slug']}",
        f"/ru/p/{p['slug']}",
        "/cart",
        "/login",
        "/register",
    ):
        r = client.get(path)
        assert r.status_code == 200, path
    assert "ChatGPT promtlari" in client.get("/").text
    assert client.get("/p/nope").status_code == 404
    assert client.get("/ru").status_code == 200  # redirected to /ru/
    assert "chatgpt-prompts" in client.get("/sitemap.xml").text
    health = client.get("/health").json()
    assert health["ok"] and health["missing"] == []
    assert "Content-Security-Policy" in client.get("/").headers


def test_draft_and_hidden_products(client):
    make_product(client, slug="draft-one", status="draft", name_uz="Qoralama")
    make_product(client, slug="hidden-one", status="hidden", name_uz="Yaşirin")
    home = client.get("/").text
    assert "Qoralama" not in home and "Yaşirin" not in home
    assert client.get("/p/draft-one").status_code == 404
    assert client.get("/p/hidden-one").status_code == 200


def test_admin_api_needs_key(client):
    assert client.get("/api/admin/products").status_code == 401
    assert (
        client.get("/api/admin/products", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )


def test_forms_need_csrf(client):
    r = client.post("/register", data={"name": "x"}, follow_redirects=False)
    assert r.status_code == 403


def test_register_login_logout(client):
    register(client)
    assert "Aziz" in client.get("/account").text
    post(client, "/logout")
    assert client.get("/account", follow_redirects=False).status_code == 303
    r = post(client, "/login", {"phone": "90 123 45 67", "password": "wrong-pass"})
    assert r.status_code == 400
    r = post(
        client, "/login", {"phone": "+998 90 123-45-67", "password": "secret123", "next": "/plans"}
    )
    assert r.status_code == 303 and r.headers["location"] == "/plans"
    # same phone cannot register twice
    post(client, "/logout")
    r = post(
        client,
        "/register",
        {"name": "B", "phone": "+998901234567", "password": "secret123", "password2": "secret123"},
    )
    assert r.status_code == 400


def test_login_limiter(client):
    register(client)
    post(client, "/logout")
    for _ in range(8):
        post(client, "/login", {"phone": "+998901234567", "password": "bad-password"})
    r = post(client, "/login", {"phone": "+998901234567", "password": "secret123"})
    assert r.status_code == 400


def test_open_redirect_blocked(client):
    register(client)
    post(client, "/logout")
    r = post(
        client, "/login", {"phone": "+998901234567", "password": "secret123", "next": "//evil.test"}
    )
    assert r.headers["location"] == "/account"


def test_digital_purchase_flow(client, fake):
    fid = upload(client, PDF, "prompts.pdf", "application/pdf")
    p = make_product(client)
    detail = admin(
        client,
        "POST",
        f"/api/admin/products/{p['id']}/files",
        json={"file_id": fid, "title": "Promt paketi"},
    )
    pf_id = detail["files"][0]["id"]
    register(client)
    assert client.get(f"/download/{pf_id}").status_code == 403
    r = post(client, "/buy/chatgpt-prompts")
    assert r.status_code == 303 and r.headers["location"] == "https://payment.test/pay/cs_1"
    method, path, body = fake.calls[-1]
    assert body["mode"] == "payment" and body["amount"] == 49000 * 100
    assert body["customer"]["external_id"].startswith("buyer-")
    assert body["success_url"].startswith("https://store.test/orders/")
    # paid by webhook
    r = send_event(
        client,
        "checkout.completed",
        {
            "object": "checkout_session",
            "id": "cs_1",
            "mode": "payment",
            "status": "completed",
            "payment_id": "pay_1",
            "client_reference_id": body["client_reference_id"],
        },
    )
    assert r.status_code == 200
    order_id = int(body["client_reference_id"].split("-")[1])
    order = admin(client, "GET", f"/api/admin/orders/{order_id}")
    assert order["status"] == "paid" and order["payment_id"] == "pay_1"
    lib = client.get("/library/chatgpt-prompts")
    assert lib.status_code == 200 and "Promt paketi" in lib.text
    dl = client.get(f"/download/{pf_id}")
    assert dl.status_code == 200 and dl.content == PDF
    assert "attachment" in dl.headers["content-disposition"]
    # the product page now offers the library instead of buying
    assert "/library/chatgpt-prompts" in client.get("/p/chatgpt-prompts").text
    # a refund closes access again
    send_event(
        client, "payment.refunded", {"object": "payment", "id": "pay_1", "status": "refunded"}
    )
    assert client.get(f"/download/{pf_id}").status_code == 403


def test_webhook_signature_and_duplicates(client):
    from .conftest import event

    body, headers = event("checkout.completed", {"id": "cs_x"}, "evt_1")
    assert (
        client.post(
            "/hooks/payments", content=body, headers={**headers, "Promtchi-Signature": "t=1,v1=00"}
        ).status_code
        == 401
    )
    assert client.post("/hooks/payments", content=body, headers=headers).json() == {"ok": True}
    assert client.post("/hooks/payments", content=body, headers=headers).json()["duplicate"] is True


def test_order_page_syncs_when_webhook_is_late(client, fake):
    make_product(client)
    register(client)
    post(client, "/buy/chatgpt-prompts")
    fake.sessions["cs_1"].update(status="completed", payment_id="pay_9")
    page = client.get("/orders/1")
    assert page.status_code == 200
    assert admin(client, "GET", "/api/admin/orders/1")["status"] == "paid"
    assert client.get("/library/chatgpt-prompts").status_code == 200


def test_free_product_opens_at_once(client, fake):
    make_product(client, slug="free-guide", price_uzs=0, name_uz="Bepul qöllanma")
    register(client)
    r = post(client, "/buy/free-guide")
    assert r.status_code == 303 and r.headers["location"].startswith("/orders/")
    assert not fake.calls
    assert client.get("/library/free-guide").status_code == 200


def test_cart_and_merch_with_stock(client, fake):
    merch = make_product(client, slug="hoodie", kind="physical", name_uz="Xudi", price_uzs=250000)
    admin(
        client,
        "POST",
        f"/api/admin/products/{merch['id']}/variants",
        json={"name": "M", "stock": 2},
    )
    detail = admin(
        client,
        "POST",
        f"/api/admin/products/{merch['id']}/variants",
        json={"name": "L", "stock": 0},
    )
    m_id, l_id = (v["id"] for v in detail["variants"])
    digital = make_product(client)
    admin(
        client,
        "PUT",
        "/api/admin/settings",
        json={
            "delivery_fee_uzs": 30000,
            "delivery_note_uz": "Toşkent böyiça 1 kun",
            "delivery_mxik_code": "22222222222",
            "delivery_package_code": "1000002",
        },
    )
    post(client, "/cart/add", {"product": str(merch["id"]), "variant": str(m_id), "qty": "2"})
    post(client, "/cart/add", {"product": str(digital["id"])})
    cart = client.get("/cart").text
    assert "Xudi" in cart and "ChatGPT promtlari" in cart and "Toşkent böyiça 1 kun" in cart
    # checkout needs login
    r = post(client, "/checkout")
    assert r.headers["location"].startswith("/login")
    register(client)
    r = post(client, "/checkout")
    assert r.headers["location"] == "/cart?err=err_ship"
    r = post(
        client,
        "/checkout",
        {
            "ship_name": "Aziz",
            "ship_phone": "901234567",
            "ship_region": "Toşkent",
            "ship_address": "Çilonzor 1",
        },
    )
    assert r.headers["location"].startswith("https://payment.test/pay/")
    body = fake.calls[-1][2]
    assert body["amount"] == (250000 * 2 + 49000 + 30000) * 100
    # One receipt line per item and the delivery, each with its tax code; they add up.
    assert [(i["mxik_code"], i["amount"], i["quantity"]) for i in body["receipt_items"]] == [
        ("11111111111000000", 250000 * 2 * 100, 2),
        ("10399001001000000", 49000 * 100, 1),
        ("22222222222000000", 30000 * 100, 1),
    ]
    assert sum(i["amount"] for i in body["receipt_items"]) == body["amount"]
    send_event(
        client,
        "payment.succeeded",
        {"object": "payment", "id": "pay_2", "checkout_session_id": "cs_1", "status": "succeeded"},
    )
    order = admin(client, "GET", "/api/admin/orders/1")
    assert (
        order["status"] == "paid"
        and order["fulfillment"] == "new"
        and order["ship"]["phone"] == "+998901234567"
    )
    variants = admin(client, "GET", f"/api/admin/products/{merch['id']}")["variants"]
    assert [v["stock"] for v in variants] == [0, 0]
    # sold out: the size can no longer be put in the cart for checkout
    assert l_id
    page = client.get("/p/hoodie").text
    assert "Omborda qolmagan" in page
    # admin ships it, the buyer sees it
    admin(
        client, "PATCH", "/api/admin/orders/1", json={"fulfillment": "shipped", "tracking": "UZ123"}
    )
    assert "UZ123" in client.get("/orders/1").text
    # the paid lines left the cart
    assert "Xudi" not in client.get("/cart").text


def test_payment_error_keeps_cart(client, fake):
    make_product(client)
    register(client)
    fake.fail_create = True
    r = post(client, "/buy/chatgpt-prompts")
    assert r.headers["location"] == "/cart?err=pay_error"


def test_admin_delete_archives_sold_product(client):
    p = make_product(client)
    other = make_product(client, slug="unsold")
    register(client)
    post(client, "/buy/chatgpt-prompts")
    assert admin(client, "DELETE", f"/api/admin/products/{p['id']}") == {
        "archived": True,
        "deleted": False,
    }
    assert admin(client, "DELETE", f"/api/admin/products/{other['id']}") == {
        "archived": False,
        "deleted": True,
    }


def test_upload_checks(client):
    import hashlib

    data = b"x" * 3000
    f = admin(
        client,
        "POST",
        "/api/admin/uploads",
        json={"filename": "a.zip", "size": 3000, "sha256": hashlib.sha256(b"other").hexdigest()},
    )
    for seq in range(3):
        admin(
            client,
            "PUT",
            f"/api/admin/uploads/{f['id']}/chunks/{seq}",
            content=data[seq * 1024 : (seq + 1) * 1024],
        )
    r = client.post(
        f"/api/admin/uploads/{f['id']}/finish", headers={"Authorization": "Bearer admin-key"}
    )
    assert r.status_code == 422 and "SHA-256" in r.text
    r = client.post(
        "/api/admin/uploads",
        headers={"Authorization": "Bearer admin-key"},
        json={
            "filename": "a.pdf",
            "size": 10,
            "sha256": "0" * 64,
            "public": True,
            "content_type": "application/pdf",
        },
    )
    assert r.status_code == 422
    r = client.put(
        f"/api/admin/uploads/{f['id']}/chunks/0",
        headers={"Authorization": "Bearer admin-key"},
        content=b"y" * 2000,
    )
    assert r.status_code == 413


def test_public_images(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 1500
    fid = upload(client, png, "cover.png", "image/png", public=True)
    p = make_product(client)
    admin(client, "POST", f"/api/admin/products/{p['id']}/images", json={"file_id": fid})
    assert admin(client, "GET", f"/api/admin/products/{p['id']}")["cover_file_id"] == fid
    r = client.get(f"/media/{fid}")
    assert r.status_code == 200 and r.content == png and "immutable" in r.headers["cache-control"]
    private = upload(client, b"secret", "s.txt", "text/plain")
    assert client.get(f"/media/{private}").status_code == 404


def test_course_lessons_and_preview(client):
    c = make_product(client, slug="ai-course", kind="course", name_uz="AI kurs", price_uzs=990000)
    admin(
        client,
        "POST",
        f"/api/admin/products/{c['id']}/lessons",
        json={"title_uz": "Kiriş", "video_url": "https://youtu.be/abcdefghijk", "is_preview": True},
    )
    admin(
        client,
        "POST",
        f"/api/admin/products/{c['id']}/lessons",
        json={"title_uz": "Ikkinçi dars", "video_url": "https://vimeo.com/12345"},
    )
    page = client.get("/p/ai-course").text
    assert "youtube-nocookie.com/embed/abcdefghijk" in page and "Ikkinçi dars" in page
    assert "player.vimeo.com" not in page
    r = client.post(
        f"/api/admin/products/{c['id']}/variants",
        headers={"Authorization": "Bearer admin-key"},
        json={"name": "M"},
    )
    assert r.status_code == 422


def make_plan(client, products, includes_all=False, **kw):
    body = {
        "slug": "pro",
        "name_uz": "Pro",
        "price_uzs": 99000,
        "includes_all": includes_all,
        "product_ids": [p["id"] for p in products],
        "payment_price_id": "price_1",
        "status": "live",
    }
    body.update(kw)
    return admin(client, "POST", "/api/admin/plans", json=body)


def test_plan_needs_payment_price_to_go_live(client):
    r = client.post(
        "/api/admin/plans",
        headers={"Authorization": "Bearer admin-key"},
        json={"slug": "x-plan", "name_uz": "X", "price_uzs": 5000, "status": "live"},
    )
    assert r.status_code == 422
    merch = make_product(client, slug="cap", kind="physical")
    r = client.post(
        "/api/admin/plans",
        headers={"Authorization": "Bearer admin-key"},
        json={"slug": "x-plan", "name_uz": "X", "price_uzs": 5000, "product_ids": [merch["id"]]},
    )
    assert r.status_code == 422


def test_subscription_flow(client, fake):
    a = make_product(client)
    b = make_product(client, slug="claude-skills", name_uz="Claude skillari")
    c = make_product(client, slug="not-in-plan", name_uz="Alohida")
    make_plan(client, [a, b])
    assert "Pro" in client.get("/plans").text
    assert "Pro" in client.get("/p/chatgpt-prompts").text  # "in a plan" offer
    register(client)
    r = post(client, "/plans/pro/subscribe", {"consent": "1"})
    assert r.headers["location"] == "https://payment.test/pay/cs_1"
    body = fake.calls[-1][2]
    assert body["mode"] == "subscription" and body["price_id"] == "price_1"
    assert body["metadata"] == {"plan_id": "1", "buyer_id": "1"}
    assert client.get("/library/claude-skills").status_code == 403
    sub = {**fake.subs["sub_1"], "status": "active", "current_period_end": future()}
    send_event(client, "subscription.activated", sub)
    assert client.get("/library/claude-skills").status_code == 200
    assert client.get("/library/chatgpt-prompts").status_code == 200
    assert client.get("/library/not-in-plan").status_code == 403
    account = client.get("/account").text
    assert "Claude skillari" in account and "Alohida" not in account
    # a second subscribe goes to the account, not to a new payment
    n = len(fake.calls)
    r = post(client, "/plans/pro/subscribe", {"consent": "1"})
    assert r.headers["location"] == "/account" and len(fake.calls) == n
    # cancel: renewals stop, access stays until the period end
    fake.subs["sub_1"].update(sub)
    r = post(client, "/account/subscriptions/1/cancel")
    assert r.headers["location"] == "/account?sub=canceled"
    assert fake.calls[-1][1] == "/v2/subscriptions/sub_1/cancel"
    assert client.get("/library/claude-skills").status_code == 200
    # period over: closed
    send_event(
        client,
        "subscription.canceled",
        {**sub, "status": "canceled", "current_period_end": future(-1)},
    )
    assert client.get("/library/claude-skills").status_code == 403
    assert c


def test_all_inclusive_plan(client, fake):
    make_product(client)
    make_product(client, slug="merch-cap", kind="physical", name_uz="Kepka")
    make_plan(client, [], includes_all=True, slug="all")
    register(client)
    post(client, "/plans/all/subscribe", {"consent": "1"})
    send_event(
        client,
        "subscription.activated",
        {**fake.subs["sub_1"], "status": "active", "current_period_end": future()},
    )
    # a product added later is in it too
    make_product(client, slug="new-pack", name_uz="Yangi paket")
    assert client.get("/library/new-pack").status_code == 200
    assert client.get("/library/merch-cap").status_code == 403
    overview = admin(client, "GET", "/api/admin/overview")
    assert overview["subscriptions_open"] == 1 and overview["monthly_recurring_uzs"] == 99000


def test_late_subscription_webhook_synced_on_account(client, fake):
    a = make_product(client)
    make_plan(client, [a])
    register(client)
    post(client, "/plans/pro/subscribe", {"consent": "1"})
    fake.subs["sub_1"].update(status="active", current_period_end=future())
    client.get("/account")
    assert client.get("/library/chatgpt-prompts").status_code == 200


def test_admin_resets_buyer_password(client):
    register(client)
    admin(client, "POST", "/api/admin/buyers/1/password", json={"password": "new-pass-1"})
    assert client.get("/account", follow_redirects=False).status_code == 303  # old session ends
    r = post(client, "/login", {"phone": "+998901234567", "password": "new-pass-1"})
    assert r.status_code == 303
    buyers = admin(client, "GET", "/api/admin/buyers?q=901234567")
    assert buyers[0]["phone"] == "+998901234567"


def test_russian_pages_use_russian(client):
    make_product(client, name_ru="Промпты ChatGPT")
    page = client.get("/ru/").text
    assert "Промпты ChatGPT" in page and 'lang="ru"' in page
    assert re.search(r'href="/ru/p/chatgpt-prompts"', page)


def buy(client, slug: str = "chatgpt-prompts") -> int:
    r = post(client, f"/buy/{slug}")
    assert r.status_code == 303
    return int(r.headers["location"].rsplit("cs_", 1)[1])


def test_test_payments_are_kept_out_of_money_totals(client, fake):
    make_product(client)
    make_product(client, slug="claude-skills", name_uz="Claude skillari", price_uzs=99000)
    make_plan(client, [])
    register(client)
    # a real purchase and a test purchase (the payment service marks it `test`)
    for n, slug, test in ((1, "chatgpt-prompts", False), (2, "claude-skills", True)):
        assert buy(client, slug) == n
        send_event(
            client,
            "checkout.completed",
            {
                "object": "checkout_session",
                "id": f"cs_{n}",
                "mode": "payment",
                "status": "completed",
                "payment_id": f"pay_{n}",
                "test": test,
            },
        )
    post(client, "/plans/pro/subscribe", {"consent": "1"})
    send_event(
        client,
        "subscription.activated",
        {**fake.subs["sub_3"], "status": "active", "current_period_end": future(), "test": True},
    )
    # payments are real now: a test purchase or test subscription opens nothing
    assert client.get("/library/claude-skills").status_code == 403
    assert client.get("/library/chatgpt-prompts").status_code == 200
    o = admin(client, "GET", "/api/admin/overview")
    assert o["revenue_uzs"] == 49000 and o["revenue_30d_uzs"] == 49000 and o["orders_30d"] == 1
    assert o["subscriptions_open"] == 0 and o["monthly_recurring_uzs"] == 0
    assert o["test"] == {"orders": 1, "orders_uzs": 99000, "subscriptions_open": 0}
    orders = {x["id"]: x for x in admin(client, "GET", "/api/admin/orders")}
    assert orders[1]["test"] is False and orders[2]["test"] is True
    assert admin(client, "GET", "/api/admin/subscriptions")[0]["test"] is True
    assert admin(client, "GET", "/api/admin/buyers")[0]["spent_uzs"] == 49000
    sold = {p["slug"]: p["sold"] for p in admin(client, "GET", "/api/admin/products")}
    assert sold == {"chatgpt-prompts": 1, "claude-skills": 0}
    assert admin(client, "GET", "/api/admin/plans")[0]["subscribers"] == 0


def test_unknown_test_marker_is_asked_again(client, fake):
    from store.orders import resolve_unknown_tests

    make_product(client)
    register(client)
    buy(client)
    # paid while the payment service did not report `test` yet
    send_event(
        client,
        "checkout.completed",
        {"object": "checkout_session", "id": "cs_1", "mode": "payment", "status": "completed"},
    )
    assert admin(client, "GET", "/api/admin/orders/1")["test"] is None
    svc = client.app.state.services  # run on the app's own event loop (asyncpg needs that)
    fake.sessions["cs_1"]["status"] = "completed"
    assert client.portal.call(resolve_unknown_tests, svc) == 0  # still not reported: left unknown
    fake.sessions["cs_1"]["test"] = True
    assert client.portal.call(resolve_unknown_tests, svc) == 1
    assert admin(client, "GET", "/api/admin/orders/1")["test"] is True
    assert admin(client, "GET", "/api/admin/overview")["revenue_uzs"] == 0


def test_one_unanswered_order_does_not_hold_up_the_rest(client, fake):
    from store.orders import resolve_unknown_tests

    make_product(client)
    make_product(client, slug="claude-skills", name_uz="Claude skillari", price_uzs=99000)
    register(client)
    for n, slug in ((1, "chatgpt-prompts"), (2, "claude-skills")):
        assert buy(client, slug) == n
        send_event(
            client,
            "checkout.completed",
            {
                "object": "checkout_session",
                "id": f"cs_{n}",
                "mode": "payment",
                "status": "completed",
            },
        )
        fake.sessions[f"cs_{n}"]["status"] = "completed"
    # the payment service answers for the second order only
    fake.sessions["cs_2"]["test"] = True
    svc = client.app.state.services
    assert client.portal.call(resolve_unknown_tests, svc) == 1
    assert admin(client, "GET", "/api/admin/orders/1")["test"] is None
    assert admin(client, "GET", "/api/admin/orders/2")["test"] is True


def test_every_sale_carries_its_kind_mxik(client, fake):
    """A prompt PDF goes out as 10399001001, a course as 10399002001 (checked on tasnif)."""
    pdf = make_product(client)
    course = make_product(
        client, slug="ai-kurs", kind="course", name_uz="AI kurs", price_uzs=300000
    )
    assert pdf["receipt_mxik_code"] == "10399001001000000"
    assert course["receipt_mxik_code"] == "10399002001000000"
    register(client)
    post(client, "/cart/add", {"product": str(pdf["id"])})
    post(client, "/cart/add", {"product": str(course["id"])})
    r = post(client, "/checkout")
    assert r.headers["location"].startswith("https://payment.test/pay/")
    lines = fake.calls[-1][2]["receipt_items"]
    assert [(i["mxik_code"], i["package_code"]) for i in lines] == [
        ("10399001001000000", "1501338"),
        ("10399002001000000", "1545637"),
    ]


def test_product_without_mxik_cannot_be_sold(client, fake):
    # Merch has no code of its kind: it cannot go on sale without one.
    r = client.post(
        "/api/admin/products",
        headers={"Authorization": f"Bearer {ADMIN_KEY}"},
        json={
            "slug": "cap",
            "kind": "physical",
            "name_uz": "Kepka",
            "price_uzs": 90000,
            "status": "live",
        },
    )
    assert r.status_code == 422 and "MXIK" in r.text
    # A bad code is refused, and a code we have not checked needs its package code.
    for bad in ({"mxik_code": "123"}, {"mxik_code": "33333333333"}):
        r = client.post(
            "/api/admin/products",
            headers={"Authorization": f"Bearer {ADMIN_KEY}"},
            json={"slug": "cap2", "kind": "digital", "name_uz": "X", "price_uzs": 1, **bad},
        )
        assert r.status_code == 422, r.text
    # One put on sale before this rule (no code) is refused at checkout: no receipt, no sale.
    cap = make_product(client, slug="cap", kind="physical", name_uz="Kepka", price_uzs=90000)
    admin(client, "PATCH", f"/api/admin/products/{cap['id']}", json={"mxik_code": ""})
    calls = len(fake.calls)
    register(client)
    post(client, "/cart/add", {"product": str(cap["id"])})
    ship = {
        "ship_name": "Aziz",
        "ship_phone": "901234567",
        "ship_region": "Toşkent",
        "ship_address": "Çilonzor 1",
    }
    r = post(client, "/checkout", ship)
    assert r.headers["location"] == "/cart?err=err_mxik"
    assert len(fake.calls) == calls
    assert "soliq kodi" in client.get("/cart?err=err_mxik").text
