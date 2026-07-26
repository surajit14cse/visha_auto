"""
scratch/inspect_login.py
Inspects the IVAC login page to find real input field selectors.
"""
import asyncio
from playwright_stealth import Stealth

async def inspect():
    from playwright.async_api import async_playwright

    stealth = Stealth(
        navigator_languages_override=("en-US", "en"),
        navigator_platform_override="Win32",
        webgl_vendor_override="Intel Inc.",
        webgl_renderer_override="Intel Iris OpenGL Engine",
        chrome_runtime=True,
    )

    async with stealth.use_async(async_playwright()) as p:
        browser = await p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-infobars",
                "--lang=en-US",
                "--disable-gpu",
            ],
            ignore_default_args=["--enable-automation"],
        )
        ctx = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            locale="en-US",
            timezone_id="Asia/Dhaka",
            extra_http_headers={
                "Accept":           "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language":  "en-US,en;q=0.9",
                "Accept-Encoding":  "gzip, deflate, br",
                "sec-ch-ua":        '"Google Chrome";v="125", "Chromium";v="125", "Not/A)Brand";v="24"',
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": '"Windows"',
                "sec-fetch-dest":   "document",
                "sec-fetch-mode":   "navigate",
                "sec-fetch-site":   "none",
                "sec-fetch-user":   "?1",
                "Cache-Control":    "max-age=0",
            },
        )

        page = await ctx.new_page()

        print("Navigating to https://www.ivacbd.com/login ...")
        await page.goto("https://www.ivacbd.com/login", wait_until="domcontentloaded", timeout=45_000)

        print("Waiting 10s for Cloudflare challenge to clear...")
        await asyncio.sleep(10)

        title = await page.title()
        url   = page.url
        print(f"\nTitle : {title}")
        print(f"URL   : {url}")
        print()

        # --- Inputs ---
        inputs = await page.query_selector_all("input")
        print(f"=== INPUT FIELDS ({len(inputs)} found) ===")
        for inp in inputs:
            name        = await inp.get_attribute("name")
            id_         = await inp.get_attribute("id")
            type_       = await inp.get_attribute("type")
            placeholder = await inp.get_attribute("placeholder")
            cls         = await inp.get_attribute("class")
            print(f"  name={name!r:35} id={id_!r:30} type={type_!r:15} placeholder={placeholder!r}")
            if cls:
                print(f"    class={cls!r}")

        print()

        # --- Buttons ---
        buttons = await page.query_selector_all("button")
        print(f"=== BUTTONS ({len(buttons)} found) ===")
        for btn in buttons:
            text  = (await btn.inner_text()).strip()[:80]
            type_ = await btn.get_attribute("type")
            id_   = await btn.get_attribute("id")
            cls   = await btn.get_attribute("class")
            print(f"  type={type_!r:10} id={id_!r:25} text={text!r}")

        print()

        # --- Forms ---
        forms = await page.query_selector_all("form")
        print(f"=== FORMS ({len(forms)} found) ===")
        for form in forms:
            action = await form.get_attribute("action")
            method = await form.get_attribute("method")
            id_    = await form.get_attribute("id")
            print(f"  id={id_!r:20} method={method!r:10} action={action!r}")

        # --- Save full HTML for deeper inspection ---
        html = await page.content()
        with open("scratch/login_page.html", "w", encoding="utf-8") as f:
            f.write(html)
        print(f"\nFull HTML saved to scratch/login_page.html ({len(html)} bytes)")

        await browser.close()

asyncio.run(inspect())
