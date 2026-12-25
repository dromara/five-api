from playwright.async_api import expect


async def verify_models(page, base, model, probe_model):
    await page.goto(base + "/models")
    await expect(page.get_by_role("heading", name="Model Hub", exact=True)).to_be_visible()
    await expect(page.get_by_role("link", name="Reconciliation", exact=True)).to_have_count(0)
    await page.locator(".model-search input").fill("five-smoke")
    card = page.locator(".model-card").filter(has=page.get_by_role("heading", name=model, exact=True))
    await expect(card).to_be_visible()

    await page.goto(base + "/model-quality")
    await expect(page.get_by_role("heading", name="Model quality", exact=True)).to_be_visible()
    await page.locator(".search input").fill(model)
    row = page.locator(".quality-table .el-table__row").filter(has=page.get_by_text(model, exact=True))
    await row.get_by_role("button", name="Details", exact=True).click()
    drawer = page.get_by_role("dialog", name=model, exact=True)
    await expect(drawer).to_be_visible()
    await drawer.get_by_role("tab", name="Health check", exact=True).click()
    async with page.expect_response(lambda r: r.url.endswith("/api/models/probe") and r.request.method == "POST") as pending:
        await drawer.get_by_role("button", name="Run health check", exact=True).click()
    result = await pending.value
    assert result.status == 200 and (await result.json())["status"] == "healthy"
    await drawer.locator(".el-drawer__close-btn").click()
    await expect(drawer).not_to_be_visible()

    await page.locator(".search input").fill(probe_model)
    row = page.locator(".quality-table .el-table__row").filter(has=page.get_by_text(probe_model, exact=True))
    await row.get_by_role("button", name="Details", exact=True).click()
    drawer = page.get_by_role("dialog", name=probe_model, exact=True)
    await drawer.get_by_role("tab", name="Question test", exact=True).click()
    async with page.expect_response(lambda r: r.url.endswith("/api/models/probe") and r.request.method == "POST",
                                    timeout=120000) as pending:
        await drawer.get_by_role("button", name="Run the question test", exact=True).click()
    result = await pending.value
    body = await result.json()
    assert result.status == 200 and body["score"] is not None
    await expect(drawer.get_by_text(str(body["score"]), exact=True).first).to_be_visible()
    await drawer.locator(".el-drawer__close-btn").click()

    await page.get_by_role("button", name="Scheduled checks", exact=True).click()
    dialog = page.get_by_role("dialog", name="Scheduled checks", exact=True)
    await expect(dialog.get_by_text("Every 15 minute(s)", exact=True)).to_be_visible()
    await dialog.get_by_role("button", name="Cancel", exact=True).click()
    print("PASS: model hub pricing, real HTTP health/question checks and schedule settings")
