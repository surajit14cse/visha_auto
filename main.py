"""
main.py
--------
Entry point for Visha Auto.

Responsibilities:
  - Bootstrap logging (must happen before any other imports)
  - Validate that config + environment are loaded correctly
  - Orchestrate the full async workflow:
      Phase 2 → Build stealth browser context
      Phase 3 → Session login / restore + keep-alive
      Phase 4 → Slot scanner polling loop
      Phase 5 → Form auto-fill & submit on slot found
      Phase 6 → CAPTCHA solving + OTP extraction (wired inside Phase 5)
      Phase 7 → Telegram notifications throughout
      PDF     → Parse uploaded PDF and override applicant data

Usage:
    # Standard run (uses config.json for applicant data)
    python main.py

    # With a PDF to auto-populate applicant data
    python main.py --pdf path/to/passport.pdf
"""

import asyncio
import argparse
import sys
import signal
from pathlib import Path

# ---------------------------------------------------------------------------
# 1.  Bootstrap logger FIRST — before any other project imports
# ---------------------------------------------------------------------------
from utils.logger import setup_root_logger

try:
    import json
    _cfg_raw = json.loads(Path("config.json").read_text(encoding="utf-8"))
    _log_cfg  = _cfg_raw.get("logging", {})
    setup_root_logger(
        log_file     = _log_cfg.get("log_file",     "logs/app.log"),
        max_bytes    = _log_cfg.get("max_bytes",    10_485_760),
        backup_count = _log_cfg.get("backup_count", 5),
    )
except Exception:
    setup_root_logger()

# ---------------------------------------------------------------------------
# 2.  Now safe to import the rest of the project
# ---------------------------------------------------------------------------
from utils.logger        import get_logger
from utils.config_loader import cfg, env

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# 3.  CLI argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="visha_auto",
        description="Visa Auto — Automated Visa Appointment Booking System",
    )
    parser.add_argument(
        "--pdf",
        metavar="PDF_PATH",
        default=None,
        help="Path to a PDF (passport scan / application form) to auto-extract applicant data.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Run the scanner but do NOT submit any forms (useful for testing).",
    )
    return parser


# ---------------------------------------------------------------------------
# 4.  Smoke-test helper
# ---------------------------------------------------------------------------

def _smoke_test() -> bool:
    logger.info("=" * 60)
    logger.info("  VISHA AUTO — Configuration Smoke Test")
    logger.info("=" * 60)

    checks_passed = True

    logger.info("[Portal]")
    logger.info("  Name           : %s", cfg.portal.name)
    logger.info("  Base URL       : %s", cfg.portal.base_url)
    logger.info("  Country        : %s", cfg.portal.country_of_application)
    logger.info("  Visa Category  : %s → %s", cfg.portal.visa_category, cfg.portal.visa_sub_category)
    logger.info("  Center         : %s", cfg.portal.visa_center)

    logger.info("[Applicant]")
    logger.info("  Name           : %s %s", cfg.applicant.first_name, cfg.applicant.last_name)
    logger.info("  DOB            : %s", cfg.applicant.date_of_birth)
    logger.info("  Nationality    : %s", cfg.applicant.nationality)
    logger.info("  Email          : %s", cfg.applicant.email)

    logger.info("[Scanner]")
    logger.info(
        "  Poll interval  : %d – %d seconds",
        cfg.scanner.poll_interval_min_seconds,
        cfg.scanner.poll_interval_max_seconds,
    )
    logger.info(
        "  Date window    : %s → %s",
        cfg.scanner.preferred_dates.earliest,
        cfg.scanner.preferred_dates.latest,
    )
    logger.info("  Max retries    : %d", cfg.scanner.max_retries)

    logger.info("[Browser]")
    logger.info("  Headless       : %s", cfg.browser.headless)
    logger.info(
        "  Viewport       : %dx%d",
        cfg.browser.viewport.width,
        cfg.browser.viewport.height,
    )
    logger.info("  Locale / TZ    : %s / %s", cfg.browser.locale, cfg.browser.timezone)

    logger.info("[Environment (.env)]")

    def _check_required(label: str, value: str) -> None:
        """Mark as failed if a REQUIRED env var is missing."""
        nonlocal checks_passed
        status = "✓ set" if value else "✗ MISSING (required)"
        logger.info("  %-25s : %s", label, status)
        if not value:
            checks_passed = False

    def _check_optional(label: str, value: str) -> None:
        """Warn only — optional env vars do not block startup."""
        status = "✓ set" if value else "⚠ not set (optional)"
        logger.info("  %-25s : %s", label, status)

    # Required for core functionality
    _check_required("PORTAL_USERNAME",    env.portal_username)
    _check_required("PORTAL_PASSWORD",    env.portal_password)
    _check_required("EMAIL_ADDRESS",      env.email_address)
    _check_required("EMAIL_APP_PASSWORD", env.email_app_password)

    # Optional — system runs without these but with reduced functionality
    _check_optional("TELEGRAM_BOT_TOKEN", env.telegram_bot_token)
    _check_optional("TELEGRAM_CHAT_ID",   env.telegram_chat_id)

    proxy_status = (
        f"✓ {len(env.proxy_list)} proxy(ies) configured"
        if env.proxy_list
        else "⚠ none — will use direct connection"
    )
    logger.info("  %-25s : %s", "PROXY_LIST", proxy_status)

    captcha_key = (
        env.twocaptcha_api_key
        if cfg.captcha.provider == "2captcha"
        else env.capsolver_api_key
    )
    _check_optional(f"{cfg.captcha.provider.upper()}_API_KEY", captcha_key)

    logger.info("=" * 60)
    if checks_passed:
        logger.info("✅  Required checks passed.")
    else:
        logger.error("❌  Missing required credentials. Fill in your .env file.")
    logger.info("=" * 60)

    return checks_passed


# ---------------------------------------------------------------------------
# 5.  PDF extraction (optional)
# ---------------------------------------------------------------------------

def _extract_pdf_data(pdf_path: str) -> dict:
    """
    Parse the given PDF and return an applicant data dict.
    Returns empty dict on failure.
    """
    try:
        from handlers.pdf_extractor import PDFExtractor
        extractor = PDFExtractor()
        data = extractor.extract(pdf_path)
        logger.info("PDF extraction complete: %d field(s) found.", len([v for v in data.values() if v]))
        return data
    except FileNotFoundError as exc:
        logger.error("PDF not found: %s", exc)
        sys.exit(1)
    except Exception as exc:
        logger.error("PDF extraction failed: %s", exc, exc_info=True)
        return {}

# ---------------------------------------------------------------------------
# 5b.  Browser launch with graceful proxy fallback
# ---------------------------------------------------------------------------

async def _build_browser_with_fallback(proxy_mgr, proxy_url):
    """
    Build a stealth browser context and verify connectivity by probing the
    target portal URL.  If a proxy causes a network failure at either the
    launch or the navigation stage, the proxy is marked dead and we retry
    — eventually falling back to a direct (no-proxy) connection.

    Returns (playwright, browser, context, probe_page) tuple where
    probe_page is already on the portal's base URL (or login page).
    """
    from core.browser import build_browser_context

    _PROXY_ERR_SIGNALS = (
        "ERR_PROXY_CONNECTION_FAILED",
        "ERR_TUNNEL_CONNECTION_FAILED",
        "ERR_PROXY_AUTH_UNSUPPORTED",
        "net::ERR_",
        "PROXY",
    )

    def _is_proxy_error(exc: Exception) -> bool:
        msg = str(exc)
        return any(sig in msg for sig in _PROXY_ERR_SIGNALS)

    attempted: set = set()

    while True:
        label = proxy_url or "direct connection"
        logger.info("Launching browser via %s...", label)

        pw = browser = context = probe_page = None
        try:
            pw, browser, context = await build_browser_context(proxy=proxy_url)

            # --- Probe navigation: catch proxy errors before handing off ---
            probe_page = await context.new_page()
            probe_url = cfg.portal.login_url  # go straight to the login page
            logger.info("Probing connectivity: %s", probe_url)
            await probe_page.goto(probe_url, wait_until="domcontentloaded", timeout=20_000)
            logger.info("Connectivity probe OK via %s.", label)
            return pw, browser, context, probe_page

        except Exception as exc:
            # Clean up whatever was opened before retrying
            if probe_page:
                try:
                    await probe_page.close()
                except Exception:
                    pass
            if browser:
                try:
                    await browser.close()
                except Exception:
                    pass
            if pw:
                try:
                    await pw.stop()
                except Exception:
                    pass

            if proxy_url and _is_proxy_error(exc):
                logger.warning(
                    "Proxy failed (%s): %s",
                    proxy_url,
                    str(exc).splitlines()[0],
                )
                proxy_mgr.mark_failed(proxy_url)
                attempted.add(proxy_url)

                next_proxy = proxy_mgr.get_next()
                if next_proxy and next_proxy not in attempted:
                    proxy_url = next_proxy
                    logger.info("Retrying with next proxy: %s", proxy_url)
                    continue
                else:
                    logger.warning(
                        "All proxies exhausted. Falling back to direct connection."
                    )
                    proxy_url = None
                    continue
            else:
                # Non-proxy error (e.g. portal is down) — fail immediately
                raise


# ---------------------------------------------------------------------------
# 6.  Async main
# ---------------------------------------------------------------------------

async def main(pdf_path: str | None = None, dry_run: bool = False) -> None:
    """
    Full automation pipeline:
      1. (Optional) Extract applicant data from PDF
      2. Build stealth browser context                        [Phase 2]
      3. Login / restore session + start keep-alive          [Phase 3]
      4. Scan for available slots                            [Phase 4]
      5. On slot found → fill form and submit                [Phase 5]
      6. CAPTCHA / OTP handled inside FormFiller             [Phase 6]
      7. Telegram notifications throughout                   [Phase 7]
    """
    from core.session          import SessionManager
    from core.scanner          import SlotScanner
    from core.form_filler      import FormFiller
    from bypass.proxy_manager  import ProxyManager
    from handlers.notifier     import TelegramNotifier

    # ------------------------------------------------------------------
    # Step 1: PDF extraction
    # ------------------------------------------------------------------
    pdf_data: dict = {}
    if pdf_path:
        logger.info("PDF mode: extracting applicant data from %s", pdf_path)
        pdf_data = _extract_pdf_data(pdf_path)
        if not pdf_data:
            logger.warning("PDF extraction yielded no data — using config.json values only.")

    # ------------------------------------------------------------------
    # Step 2: Build browser context (with proxy fallback + connectivity probe)
    # ------------------------------------------------------------------
    proxy_mgr = ProxyManager(env)
    proxy_url = proxy_mgr.get_next()

    # probe_page is already loaded at cfg.portal.login_url after the probe
    pw, browser, context, page = await _build_browser_with_fallback(proxy_mgr, proxy_url)

    # ------------------------------------------------------------------
    # Step 3: Session management
    # ------------------------------------------------------------------
    notifier = TelegramNotifier(cfg, env)

    async with SessionManager(page, cfg, env) as session:
        # The probe page is already on the login URL — try to restore
        # session cookies first; if that fails, login() will navigate
        # from whatever state the page is already in.
        restored = await session.restore_session()
        if not restored:
            logger.info("No cached session — logging in.")
            try:
                await session.login()
            except Exception as exc:
                logger.critical("Login failed: %s", exc)
                await notifier.send_error(f"Login failed: {exc}")
                await browser.close()
                await pw.stop()
                return

        await session.start_keepalive()

        # ------------------------------------------------------------------
        # Step 4 & 5: Slot scanner + form filler callback
        # ------------------------------------------------------------------
        form_filler = FormFiller(page, cfg, env)
        if pdf_data:
            form_filler.set_pdf_data(pdf_data)
            # Notify user that PDF data is loaded
            await notifier.send_pdf_parsed(pdf_data)

        async def on_slot_found(slot) -> None:
            """Callback: triggered by SlotScanner when a slot is available."""
            logger.info("🎯 Slot found! %s at %s — notifying...", slot.date, slot.time)
            await notifier.send_slot_found(slot)

            if dry_run:
                logger.info("[DRY-RUN] Skipping form submission.")
                return

            success = await form_filler.fill_and_submit(slot)
            if success:
                screenshot = str(
                    Path(cfg.notifications.screenshot_dir)
                    / f"booking_{slot.date}_{slot.time}.png"
                )
                await notifier.send_booking_confirmed(
                    slot,
                    confirmation_id="CONFIRMED",
                    screenshot_path=screenshot,
                )
                logger.info("✅ Booking confirmed! Stopping scanner.")
                await scanner.stop()
            else:
                await notifier.send_error(
                    f"Form submission failed for slot {slot.date} {slot.time}."
                )

        scanner = SlotScanner(page, cfg, on_slot_found=on_slot_found)

        # Graceful shutdown on SIGINT / SIGTERM
        loop = asyncio.get_event_loop()

        def _handle_shutdown(sig, _frame=None):
            logger.info("Signal %s received — stopping scanner.", sig)
            loop.create_task(scanner.stop())

        try:
            signal.signal(signal.SIGINT,  _handle_shutdown)
            signal.signal(signal.SIGTERM, _handle_shutdown)
        except (OSError, ValueError):
            # Signals may not be available on Windows in all contexts
            pass

        # ------------------------------------------------------------------
        # Start the main polling loop
        # ------------------------------------------------------------------
        await notifier.send_heartbeat("Visha Auto started 🚀 — scanning for slots.")
        await scanner.run()

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------
    logger.info("Shutting down browser.")
    await browser.close()
    await pw.stop()
    logger.info("Visha Auto finished.")


# ---------------------------------------------------------------------------
# 7.  Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    args = _build_parser().parse_args()

    if not _smoke_test():
        logger.error("Aborting: fix missing .env values and re-run.")
        sys.exit(1)

    asyncio.run(main(pdf_path=args.pdf, dry_run=args.dry_run))
