"""Checkout regression using a local storefront dev server and mocked API responses."""

import json
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright


def check_checkout(browser, guest_checkout):
    page = browser.new_page(locale="zh-CN")
    order_calls = []
    quote_denied = True

    def mock_api(route):
        path = urlparse(route.request.url).path
        status = 200
        data = {}
        if path.endswith("/config"):
            data = {"entries": [
                {"key": key, "value_json": json.dumps(value)}
                for key, value in {
                    "site.name": "Checkout test",
                    "trade.cart_enabled": True,
                    "trade.guest_checkout": guest_checkout,
                    "trade.contact_required": "email",
                    "trade.query_password": True,
                }.items()
            ]}
        elif path.endswith(("/products/1", "/products/2", "/products/3")):
            product_id = int(path.rsplit("/", 1)[1])
            data = {
                "id": product_id, "name": f"Checkout fixture {product_id}", "price_cents": 3900,
                "stock_type": "card", "stock": 10, "controls": [], "skus": [],
            }
            if product_id == 2:
                data["goods_type"] = "physical"
            if product_id == 3:
                data["card_purchase"] = {"dynamic_quote": True}
        elif path.endswith(("/orders", "/orders/quote")) and route.request.method == "POST":
            order_calls.append(path.rsplit("/", 1)[1])
            if path.endswith("/quote") and not quote_denied:
                data = {"quote_key": "fixture", "total_cents": 3900, "expires_at": 4102444800}
            else:
                status = 401
                data = {"reason": "LOGIN_REQUIRED", "message": "请登录后购买"}
        elif "/orders/" in path:
            amount = "39.00001" if path.endswith("/precise") else "39.00000"
            data = {"status": "pending_payment", "total_cents": 3900, "total_amount": amount, "items": []}
        route.fulfill(status=status, json=data)

    def open_path(path):
        page.goto(f"http://127.0.0.1:9528{path}", wait_until="networkidle")

    def check_login(path, within=None):
        link = (within or page).get_by_role("link", name="请先登录后购买")
        expect(link).to_be_visible()
        target = urlparse(link.get_attribute("href"))
        assert target.path == "/login"
        assert parse_qs(target.query)["redirect"] == [path]

    page.route("**/api/v1/**", mock_api)
    product_path = "/product/1?ref=fixture"
    open_path(product_path)
    if not guest_checkout:
        check_login(product_path)
        expect(page.locator("#checkout-password")).to_have_count(0)
        page.get_by_role("button", name="加入购物车").click()
        expect(page.get_by_role("button", name="移除购物车")).to_be_visible()
        open_path("/cart")
        check_login("/cart")
        expect(page.locator("#checkout-contact")).to_have_count(0)
        assert not order_calls
        page.close()
        return

    password = page.locator("#checkout-password")
    contact = page.locator("#checkout-contact")
    buy = page.get_by_role("button", name="立即购买")
    buy.click()
    for field in (password, contact):
        expect(field).to_have_attribute("aria-invalid", "true")
    expect(password).to_be_focused()
    assert not order_calls
    password.fill("guest123")
    expect(password).to_have_attribute("aria-invalid", "false")
    contact.fill("buyer@example.com")
    buy.click()
    check_login(product_path)
    assert order_calls == ["orders"]

    open_path("/product/2")
    buy.click()
    expect(contact).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#checkout-contact-error")).to_have_text("请填写邮箱")

    for quote_denied in (True, False):
        open_path("/product/3")
        password.fill("guest123")
        contact.fill("buyer@example.com")
        buy.click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="核算实际总价").click()
        if not quote_denied:
            dialog.get_by_role("button", name="确认金额，创建订单").click()
        check_login("/product/3", within=dialog)
    assert order_calls == ["orders", "quote", "quote", "orders"]

    for suffix, amount in (("whole", "¥39.00"), ("precise", "¥39.00001")):
        open_path(f"/payment/{suffix}")
        expect(page.locator(".pay-summary-amount .pay-amount")).to_have_text(amount)
    page.close()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="chrome")
    try:
        check_checkout(browser, guest_checkout=False)
        check_checkout(browser, guest_checkout=True)
    finally:
        browser.close()
print("PASS checkout login, guest field validation and exact CNY amounts")
