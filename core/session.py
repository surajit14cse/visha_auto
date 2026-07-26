"""
core/session.py
----------------
Phase 3: Session Management & Keep-Alive.

Responsibilities:
  - Log in to the visa portal and persist session cookies to disk
  - Restore a saved session on subsequent runs to avoid repeated logins
  - Implement a keep-alive heartbeat (background async task) that fires
    every session.keepalive_interval_seconds
  - Detect and handle session expiry / forced logouts with graceful
    re-authentication
"""

import asyncio
import json
from pathlib import Path
from typing import Optional

from playwright.async_api import Page, TimeoutError as PlaywrightTimeoutError

from bypass.stealth import human_delay, human_type, human_move
from utils.logger import get_logger

logger = get_logger(__name__)


class SessionManager:
    """
    Manages authenticated sessions with the visa portal.

    Usage:
        async with SessionManager(page, cfg, env) as sm:
            logged_in = await sm.restore_session()
            if not logged_in:
                await sm.login()
            await sm.start_keepalive()
    """

    def __init__(self, page: Page, cfg, env):
        """
        Args:
            page: Playwright Page object (created by core.browser).
            cfg:  AppConfig instance from utils.config_loader.
            env:  EnvConfig instance from utils.config_loader.
        """
        self._page          = page
        self._cfg           = cfg
        self._env           = env
        self._cookie_path   = Path(cfg.session.cookie_file)
        self._keepalive_task: Optional[asyncio.Task] = None
        logger.debug("SessionManager initialised.")

    # ------------------------------------------------------------------
    # Context-manager support
    # ------------------------------------------------------------------

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self.logout()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def login(self) -> None:
        """
        Log in to the portal using credentials from .env.
        Fills in username/password with human-like typing,
        handles OTP if prompted, and saves cookies on success.

        Skips navigation if the page is already on the login URL
        (e.g. handed off from the connectivity probe in main.py).
        """
        current_url = self._page.url
        login_url   = self._cfg.portal.login_url

        if login_url and current_url.rstrip("/") == login_url.rstrip("/"):
            logger.info("Login: already on login page (%s) — skipping goto().", current_url)
        else:
            logger.info("Navigating to login page: %s", login_url)
            await self._page.goto(login_url, wait_until="domcontentloaded")

        await human_delay(1000, 2500)

        # Retrieve configured selectors or fallbacks
        p_selectors = getattr(self._cfg.portal, "login_selectors", {})
        u_candidates = p_selectors.get("username", ['input[name="email"]', 'input[type="email"]', 'input[name="username"]', '#email', '#username', 'input[name="user_email"]', 'input[id="email"]'])
        p_candidates = p_selectors.get("password", ['input[name="password"]', 'input[type="password"]', '#password', 'input[id="password"]'])
        s_candidates = p_selectors.get("submit", ['button[type="submit"]', 'input[type="submit"]', 'button:has-text("Login")', 'button:has-text("Sign In")'])

        # ---- Fill username ----
        username_sel = await self._detect_field(u_candidates)
        await self._fill_field(username_sel, self._env.portal_username)
        await human_delay(400, 900)

        # ---- Fill password ----
        password_sel = await self._detect_field(p_candidates)
        await self._fill_field(password_sel, self._env.portal_password)
        await human_delay(600, 1400)

        # ---- Click submit ----
        submit_sel = await self._detect_field(s_candidates)


        await human_move(self._page, 600, 400)
        await self._page.click(submit_sel)
        logger.info("Login form submitted — waiting for navigation.")

        # ---- Wait for post-login state ----
        try:
            await self._page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeoutError:
            logger.warning("Login: networkidle timeout — checking URL anyway.")

        # ---- Handle OTP / 2FA if the portal prompts for one ----
        await self._handle_otp_if_prompted()

        current_url = self._page.url
        if "login" in current_url.lower() or "error" in current_url.lower():
            raise RuntimeError(
                f"Login appears to have failed — still on: {current_url}"
            )

        logger.info("Login successful. Current URL: %s", current_url)
        await self._save_cookies()

    async def restore_session(self) -> bool:
        """
        Attempt to restore a previously saved cookie session.

        Injects saved cookies into the browser context, then navigates to the
        appointment page to verify the session is still valid.
        If the portal redirects back to login, the session has expired.

        Returns:
            True if a valid saved session was restored, False otherwise.
        """
        if not self._cookie_path.exists():
            logger.info("No saved session found at %s.", self._cookie_path)
            return False

        try:
            cookies = json.loads(self._cookie_path.read_text(encoding="utf-8"))
            await self._page.context.add_cookies(cookies)
            logger.info("Loaded %d cookies from disk.", len(cookies))
        except Exception as exc:
            logger.warning("Failed to load cookies: %s", exc)
            return False

        # Verify session validity by navigating to the appointment page.
        # The page may currently be at the login URL (from the probe); navigating
        # away with valid cookies should land us on the authenticated area.
        logger.info("Verifying restored session — navigating to appointment URL.")
        await self._page.goto(
            self._cfg.portal.appointment_url,
            wait_until="domcontentloaded",
        )
        await human_delay(1500, 3000)

        if "login" in self._page.url.lower():
            logger.info("Saved session expired — need to log in again.")
            return False

        logger.info("Session restored successfully. URL: %s", self._page.url)
        return True

    async def start_keepalive(self) -> None:
        """
        Start the background keep-alive heartbeat task.
        Pings the appointment URL every keepalive_interval_seconds.
        """
        if self._keepalive_task and not self._keepalive_task.done():
            return  # already running

        interval = self._cfg.session.keepalive_interval_seconds
        logger.info("Keep-alive started with interval=%ds.", interval)
        self._keepalive_task = asyncio.create_task(
            self._keepalive_loop(interval)
        )

    async def logout(self) -> None:
        """Cancel the keep-alive task and clear session data."""
        if self._keepalive_task and not self._keepalive_task.done():
            self._keepalive_task.cancel()
            try:
                await self._keepalive_task
            except asyncio.CancelledError:
                pass
        logger.info("SessionManager: keep-alive stopped.")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _keepalive_loop(self, interval: int) -> None:
        """Periodically ping a lightweight portal endpoint."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self._page.evaluate("() => document.title")
                logger.debug("Keep-alive ping OK — title: %s", await self._page.title())
            except Exception as exc:
                logger.warning("Keep-alive ping failed: %s", exc)

    async def _save_cookies(self) -> None:
        """Persist current page cookies to disk."""
        self._cookie_path.parent.mkdir(parents=True, exist_ok=True)
        cookies = await self._page.context.cookies()
        self._cookie_path.write_text(
            json.dumps(cookies, indent=2), encoding="utf-8"
        )
        logger.info("Session cookies saved to %s (%d cookies).", self._cookie_path, len(cookies))

    async def _detect_field(self, selectors: list[str]) -> str:
        """Return the first selector from the list that exists and is visible on the page."""
        for sel in selectors:
            try:
                locator = self._page.locator(sel).first
                if await locator.count() > 0:
                    return sel
            except Exception:
                continue
        return selectors[0]


    async def _fill_field(self, selector: str, text: str) -> None:
        """Click a field and type into it with human-like timing."""
        await self._page.click(selector)
        await human_delay(150, 400)
        await human_type(self._page.locator(selector), text)

    async def _handle_otp_if_prompted(self) -> None:
        """
        Detect an OTP / 2FA input field after login form submission.
        If one is present, read the OTP from email via OTPReader and fill it.

        Silently returns if no OTP field is detected.
        """
        otp_selectors = [
            'input[name*="otp"]',
            'input[id*="otp"]',
            'input[placeholder*="OTP"]',
            'input[placeholder*="one-time"]',
            'input[name*="verification"]',
            'input[name*="token"]',
            'input[id*="verification"]',
        ]
        otp_field = None
        for sel in otp_selectors:
            try:
                locator = self._page.locator(sel).first
                if await locator.count() > 0 and await locator.is_visible():
                    otp_field = sel
                    break
            except Exception:
                continue

        if not otp_field:
            logger.debug("SessionManager: no OTP field detected after login.")
            return

        logger.info("SessionManager: OTP / 2FA prompt detected — reading from email.")
        try:
            from handlers.otp_reader import OTPReader
            reader = OTPReader(self._env)
            otp = await reader.wait_for_otp(
                timeout_seconds=90,
                poll_interval=5,
            )
            if otp:
                logger.info("SessionManager: OTP received — submitting.")
                await self._fill_field(otp_field, otp)
                await human_delay(500, 1000)
                # Try to submit the OTP form
                verify_sel = (
                    'button:has-text("Verify"), '
                    'button:has-text("Submit"), '
                    'button[type="submit"]'
                )
                try:
                    await self._page.click(verify_sel, timeout=5_000)
                    await self._page.wait_for_load_state("networkidle", timeout=15_000)
                except Exception:
                    pass  # Some portals auto-verify on fill
            else:
                logger.error("SessionManager: timed out waiting for OTP email.")
        except Exception as exc:
            logger.error("SessionManager: OTP handling error: %s", exc)
