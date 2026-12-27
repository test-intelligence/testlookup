"""Run via run.py --chromium only. All navigations intercepted before network."""

import os

import pytest
from app.core.assistant_link import PATH
from playwright.async_api import async_playwright, expect
from test_assistant_grants_postgres import browser_fixture, query

# Register the shared lab fixture explicitly; removing its import alone loses it.
pytest_plugins = ("test_assistant_grants_postgres",)


@pytest.mark.asyncio
@pytest.mark.parametrize("width,approve", [(360, True), (1200, False)])
async def test_chromium_consent(lab, width, approve):
    client, _ = await browser_fixture(lab, "browser")
    url = "https://app.invalid" + PATH
    requests, blocked = [], []

    async def intercept(route):
        request = route.request
        if request.url != url or not request.is_navigation_request():
            blocked.append(request.resource_type)
            await route.abort()
            return
        headers = await request.all_headers()
        response = await client.request(
            request.method, PATH, headers=headers, content=request.post_data_buffer
        )
        requests.append((request.method, response.status_code))
        await route.fulfill(
            status=response.status_code, headers=dict(response.headers), body=response.content
        )

    async with client, async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.environ["TL_LAB_CHROME"],
            headless=True,
            args=["--disable-background-networking", "--disable-gpu", "--disable-sync"],
        )
        try:
            ctx = await browser.new_context(
                viewport={"width": width, "height": 800}, java_script_enabled=False, service_workers="block"
            )
            await ctx.route("**/*", intercept)
            page = await ctx.new_page()
            page.set_default_timeout(5000)
            await page.goto(url)
            await expect(page.get_by_role("heading", name="Choose a project")).to_be_visible()
            await page.get_by_role("button", name="Link and review").click()
            assert len(requests) == 1
            await page.get_by_role("combobox").select_option(str(lab[4]))
            await page.get_by_role("checkbox").check()
            await page.get_by_role("button", name="Link and review").click()
            await expect(page.get_by_role("heading", name="Review access")).to_be_visible()
            assert str(lab[4]) in await page.locator("main").inner_text()
            assert await page.locator("script").count() == 0
            for element in [page.locator("main"), page.get_by_role("button", name="Allow read-only access")]:
                box = await element.bounding_box()
                assert box and box["x"] >= 0 and box["x"] + box["width"] <= width
            await page.get_by_role("button", name="Allow read-only access" if approve else "Decline").click()
            await expect(
                page.get_by_role("heading", name="Access approved" if approve else "Access declined")
            ).to_be_visible()
            assert requests == [("GET", 200), ("POST", 200), ("POST", 200)] and not blocked
            async with lab[0].begin() as db:
                assert await query(db, "SELECT count(*) FROM assistant_oauth_grant") == int(approve)
                assert await query(db, "SELECT count(*) FROM lab_decisions") == 1
            await ctx.close()
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_chromium_disconnect(lab):
    from secrets import token_urlsafe

    import httpx
    from app.core.assistant_owner import API, PAGE, Browser, owner_app
    from test_assistant_grants_postgres import approve, consent_context

    _, tx, native = await consent_context(lab)
    async with lab[0].begin() as db:
        grant = await approve(db, tx.binding)
    proof = Browser(native, token_urlsafe(32))

    async def authenticate(request):
        return proof

    app = owner_app(engine=lab[0], host="app.invalid", authenticate=authenticate, enabled=lambda: True)
    origin = "https://app.invalid"
    revoke = f"{API}/{grant['grant_id']}/revoke"
    requests = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=origin, follow_redirects=False
    ) as client:
        # Playwright route callbacks omit the browser's redirected request.
        # Intercept each Chromium request before transport, including the 303 hop.
        async def intercept(event):
            from base64 import b64encode

            req = event["request"]
            key = event["requestId"]
            if req["url"] not in {origin + PAGE, origin + revoke} or event["resourceType"] != "Document":
                await session.send("Fetch.failRequest", {"requestId": key, "errorReason": "BlockedByClient"})
                return
            result = await client.request(
                req["method"], req["url"], headers=req["headers"], content=req.get("postData")
            )
            requests.append((req["method"], result.status_code))
            await session.send(
                "Fetch.fulfillRequest",
                {
                    "requestId": key,
                    "responseCode": result.status_code,
                    "responseHeaders": [{"name": k, "value": v} for k, v in result.headers.items()],
                    "body": b64encode(result.content).decode("ascii"),
                },
            )

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path=os.environ["TL_LAB_CHROME"],
                headless=True,
                args=["--disable-background-networking", "--disable-gpu", "--disable-sync"],
            )
            try:
                ctx = await browser.new_context(java_script_enabled=False, service_workers="block")
                page = await ctx.new_page()
                session = await ctx.new_cdp_session(page)
                session.on("Fetch.requestPaused", intercept)
                await session.send(
                    "Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}
                )
                page.set_default_timeout(5000)
                await page.goto(origin + PAGE)
                await page.get_by_role("button", name=f"Disconnect consumer from {lab[4]}").click()
                await expect(page.get_by_text("No active connections.")).to_be_visible()
                assert requests == [("GET", 200), ("POST", 303), ("GET", 200)]
                async with lab[0].begin() as db:
                    assert await query(db, "SELECT revoke_reason FROM assistant_oauth_grant") == "withdrawn"
                await ctx.close()
            finally:
                await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "decline"])
async def test_chromium_exchange(lab, decision):
    from base64 import b64encode
    from dataclasses import replace
    from hashlib import sha256
    from secrets import token_urlsafe
    from urllib.parse import parse_qs, urlsplit

    import httpx
    from app.core import assistant_exchange as x
    from app.services.assistant_consent import Enrollment

    unused, state = await browser_fixture(lab, "browser")
    await unused.aclose()
    verifier = token_urlsafe(48)
    secret = token_urlsafe(32)
    f = replace(state["flow"], challenge=x._challenge(verifier), redirect="https://consumer.invalid/finish")
    p = Enrollment(f.issuer, f.client_id, f.redirect, f.resource, 1, True)
    reg = x.Registration(p, "https://auth.invalid", sha256(secret.encode()).digest())
    proof = x.Session(f, token_urlsafe(32))

    async def active(a):
        return a.provider == f.provider and a.binding.user_id == lab[2] and a.binding.project_id == lab[4]

    async def load(db, request):
        return proof

    adapter = x.Exchange(engine=lab[0], registration=lambda: reg, active=active, offline=lambda: False)
    async with lab[0].begin() as db:
        await adapter.begin(db, proof)
    origin = "https://app.invalid"
    callbacks = []
    blocked = []
    statuses = []
    app = adapter.browser(host="app.invalid", load=load)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=origin, follow_redirects=False
    ) as client:

        async def intercept(event):
            req = event["request"]
            key = event["requestId"]
            if event["resourceType"] == "Document" and req["url"] == origin + PATH:
                response = await client.request(
                    req["method"], PATH, headers=req["headers"], content=req.get("postData")
                )
                if len(statuses) == 2:
                    assert response.headers["cache-control"] == "no-store"
                    assert response.headers["referrer-policy"] == "no-referrer"
                    assert "form-action 'self'" in response.headers["content-security-policy"]
                    assert "<script" not in response.text and "<form" not in response.text
                    assert all(v not in response.text for v in (secret, verifier, f.nonce, f.native.session))
                statuses.append(response.status_code)
                code, headers, body = response.status_code, response.headers, response.content
            elif (
                event["resourceType"] == "Document"
                and req["method"] == "GET"
                and urlsplit(req["url"])._replace(query="").geturl() == f.redirect
                and not any(k.lower() in ("authorization", "referer", "cookie") for k in req["headers"])
            ):
                callbacks.append(
                    parse_qs(urlsplit(req["url"]).query, strict_parsing=True, keep_blank_values=True)
                )
                code, headers, body = (
                    200,
                    {"content-type": "text/html", "cache-control": "no-store"},
                    b"<p>Lab callback</p>",
                )
            else:
                blocked.append(event["resourceType"])
                await session.send("Fetch.failRequest", {"requestId": key, "errorReason": "BlockedByClient"})
                return
            await session.send(
                "Fetch.fulfillRequest",
                {
                    "requestId": key,
                    "responseCode": code,
                    "responseHeaders": [{"name": k, "value": v} for k, v in headers.items()],
                    "body": b64encode(body).decode("ascii"),
                },
            )

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path=os.environ["TL_LAB_CHROME"],
                headless=True,
                args=["--disable-background-networking", "--disable-gpu", "--disable-sync"],
            )
            try:
                ctx = await browser.new_context(java_script_enabled=False, service_workers="block")
                page = await ctx.new_page()
                session = await ctx.new_cdp_session(page)
                session.on("Fetch.requestPaused", intercept)
                await session.send(
                    "Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]}
                )
                page.set_default_timeout(5000)
                await page.goto(origin + PATH)
                await page.get_by_role("combobox").select_option(str(lab[4]))
                await page.get_by_role("checkbox").check()
                await page.get_by_role("button", name="Link and review").click()
                await page.get_by_role(
                    "button", name="Allow read-only access" if decision == "approve" else "Decline"
                ).click()
                await expect(page.get_by_text("Lab callback")).to_be_visible()
                assert len(callbacks) == 1 and not blocked and statuses == [200, 200, 200]
                args = callbacks.pop()
                issuer = args.pop("iss")
                callback_state = args.pop("state")
                assert issuer == [reg.issuer] and callback_state == [proof.state]
                if decision == "decline":
                    assert args == {"error": ["access_denied"]}
                else:
                    assert list(args) == ["code"] and len(args["code"]) == 1
                    pair = await adapter.redeem(
                        client_id=f.client_id,
                        secret=secret,
                        resource=f.resource,
                        scope=f.scope,
                        code=args["code"][0],
                        redirect=f.redirect,
                        verifier=verifier,
                    )
                    assert (await adapter.resolve(pair.access)).binding.project_id == lab[4]
                await ctx.close()
            finally:
                await browser.close()
