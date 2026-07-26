"""
scratch/map_apply_online.py
----------------------------
Visits ivacbd.com, navigates to "Apply Online", and maps
every form step - field names, IDs, selectors, dropdowns, etc.
Saves HTML of each step for offline analysis.
"""
import asyncio
import sys
import os
from pathlib import Path

# Fix Windows console encoding
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from playwright_stealth import Stealth

OUTPUT_DIR = Path("scratch/ivac_pages")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


async def save_page(page, name: str):
    html = await page.content()
    path = OUTPUT_DIR / f"{name}.html"
    path.write_text(html, encoding="utf-8")
    print(f"  [saved] {path} ({len(html)} bytes)")


async def dump_inputs(page, label: str):
    print(f"\n--- {label} ---")
    inputs = await page.query_selector_all("input, select, textarea")
    print(f"  Fields ({len(inputs)}):")
    for el in inputs:
        tag   = await el.evaluate("e => e.tagName.toLowerCase()")
        name  = await el.get_attribute("name")        or ""
        id_   = await el.get_attribute("id")          or ""
        type_ = await el.get_attribute("type")        or tag
        ph    = await el.get_attribute("placeholder") or ""
        req   = await el.get_attribute("required")
        label_text = ""
        try:
            label_text = await page.evaluate(
                """el => {
                    if (el.id) {
                        const lb = document.querySelector('label[for="' + el.id + '"]');
                        if (lb) return lb.innerText.trim();
                    }
                    const p = el.closest('div,td,li,tr');
                    if (p) {
                        const lb = p.querySelector('label');
                        if (lb) return lb.innerText.trim();
                    }
                    return '';
                }""",
                el
            )
        except Exception:
            pass
        req_flag = " [REQUIRED]" if req is not None else ""
        print(f"    <{tag}> name={name!r:35} id={id_!r:30} type={type_!r:12} ph={ph!r:25} label={label_text!r}{req_flag}")

    buttons = await page.query_selector_all("button, input[type=submit], input[type=button]")
    print(f"  Buttons ({len(buttons)}):")
    for btn in buttons:
        text  = (await btn.inner_text()).strip()[:80]
        type_ = await btn.get_attribute("type") or "button"
        id_   = await btn.get_attribute("id")   or ""
        print(f"    type={type_!r:12} id={id_!r:20} text={text!r}")


async def main():
    # Load proxy from .env if available
    from dotenv import load_dotenv
    load_dotenv()
    proxy_list_raw = os.getenv("PROXY_LIST", "")
    proxies = [p.strip() for p in proxy_list_raw.split(",") if p.strip()
               and "example.com" not in p and "proxy1." not in p and "proxy2." not in p]
    proxy_url = proxies[0] if proxies else None

    if proxy_url:
        print(f"Using proxy: {proxy_url[:40]}...")
    else:
        print("WARNING: No real proxy configured - direct connection (may be blocked)")

    stealth = Stealth(
        navigator_languages_override=("en-US", "en"),
        navigator_platform_override="Win32",
        webgl_vendor_override="Intel Inc.",
        webgl_renderer_override="Intel Iris OpenGL Engine",
        chrome_runtime=True,
    )

    from playwright.async_api import async_playwright

    async with stealth.use_async(async_playwright()) as p:
        # Parse proxy for playwright
        proxy_config = None
        if proxy_url:
            from urllib.parse import urlparse
            parsed = urlparse(proxy_url)
            proxy_config = {
                "server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
            }
            if parsed.username:
                proxy_config["username"] = parsed.username
            if parsed.password:
                proxy_config["password"] = parsed.password

        browser = await p.chromium.launch(
            headless=False,
            slow_mo=100,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-infobars",
                "--lang=en-US",
                "--start-maximized",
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
            viewport={"width": 1366, "height": 768},
            proxy=proxy_config,
            extra_http_headers={
                "Accept":             "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language":    "en-US,en;q=0.9",
                "Accept-Encoding":    "gzip, deflate, br",
                "sec-ch-ua":          '"Google Chrome";v="125", "Chromium";v="125", "Not/A)Brand";v="24"',
                "sec-ch-ua-mobile":   "?0",
                "sec-ch-ua-platform": '"Windows"',
                "sec-fetch-dest":     "document",
                "sec-fetch-mode":     "navigate",
                "sec-fetch-site":     "none",
                "sec-fetch-user":     "?1",
                "Cache-Control":      "max-age=0",
            },
        )

        page = await ctx.new_page()

        # Step 0: Homepage
        print("\n[Step 0] Navigating to https://ivacbd.com ...")
        try:
            await page.goto("https://ivacbd.com/", wait_until="domcontentloaded", timeout=45_000)
        except Exception as e:
            print(f"  Navigation error: {e}")

        await asyncio.sleep(6)
        title = await page.title()
        url   = page.url
        print(f"  Title: {title}")
        print(f"  URL  : {url}")
        await save_page(page, "00_homepage")

        if "Cloudflare" in title or "blocked" in title.lower() or "attention" in title.lower():
            print("\n  *** CLOUDFLARE BLOCK - browser window is open ***")
            print("  If you have a working proxy, set it in .env PROXY_LIST=")
            print("  OR manually navigate to the Apply Online page in the browser.")
            print("  Waiting 60 seconds for manual navigation...")
            await asyncio.sleep(60)
            title = await page.title()
            url = page.url
            print(f"  After wait - Title: {title}")
            print(f"  After wait - URL  : {url}")
            await save_page(page, "00_homepage_after_wait")

        # Print all nav links
        print("\n  All navigation links found on page:")
        all_links = await page.query_selector_all("a")
        for lnk in all_links:
            href = await lnk.get_attribute("href") or ""
            text = (await lnk.inner_text()).strip()
            if text and len(text) < 60:
                print(f"    [{text!r:40}] -> {href!r}")

        # Look for Apply Online
        print("\n[Step 1] Searching for Apply Online link...")
        apply_selectors = [
            "a:has-text('Apply Online')",
            "a:has-text('Apply Now')",
            "a:has-text('Online Application')",
            "a:has-text('New Application')",
            "a:has-text('Apply')",
            "[href*='apply']",
            "[href*='application']",
            "[href*='online']",
        ]
        clicked = False
        for sel in apply_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    href = await loc.get_attribute("href") or ""
                    text = (await loc.inner_text()).strip()
                    print(f"  Found: selector={sel!r} href={href!r} text={text!r}")
                    if href and "cloudflare" not in href.lower():
                        print(f"  Clicking...")
                        await loc.click()
                        await asyncio.sleep(5)
                        clicked = True
                        break
            except Exception as ex:
                continue

        if not clicked:
            print("  Could not auto-click Apply Online - please click it manually in the browser")
            print("  Waiting 30 seconds...")
            await asyncio.sleep(30)

        print(f"\n[Step 2] After clicking Apply Online:")
        title = await page.title()
        url   = page.url
        print(f"  Title: {title}")
        print(f"  URL  : {url}")
        await save_page(page, "01_apply_online_landing")
        await dump_inputs(page, "Apply Online Landing Page")

        # Walk through form steps
        for step_num in range(2, 10):
            await asyncio.sleep(3)
            current_url = page.url
            title       = await page.title()
            print(f"\n[Form Step {step_num}]  URL: {current_url}")
            print(f"  Title: {title}")
            await save_page(page, f"step_{step_num:02d}")
            await dump_inputs(page, f"Form Step {step_num}")

            # Look for a "next" button
            next_found = False
            for next_sel in [
                "button:has-text('Next')", "button:has-text('Continue')",
                "button:has-text('Proceed')", "button:has-text('Submit')",
                "button:has-text('Save')", "input[type=submit]",
                "a.btn-primary", "a:has-text('Next')"
            ]:
                try:
                    loc = page.locator(next_sel).first
                    if await loc.count() > 0:
                        txt = (await loc.inner_text()).strip()
                        print(f"  Next button found: {next_sel!r} text={txt!r} - NOT auto-clicking")
                        next_found = True
                        break
                except Exception:
                    pass

            if not next_found:
                print("  No more Next buttons found - end of form or different structure")
                break

        print("\n\n" + "="*60)
        print("INSPECTION COMPLETE")
        print(f"HTML pages saved to: {OUTPUT_DIR.resolve()}")
        print("="*60)
        print("Browser left open for 120 seconds. Press Ctrl+C to close early.")
        await asyncio.sleep(120)
        await browser.close()


asyncio.run(main())
