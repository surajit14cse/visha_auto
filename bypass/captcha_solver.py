"""
bypass/captcha_solver.py
-------------------------
Phase 6: CAPTCHA & Turnstile Solving Integration.

Responsibilities:
  - Detect CAPTCHA challenges on the page (Cloudflare Turnstile, reCAPTCHA v2/v3)
  - Route to the configured solving service (2captcha or CapSolver)
  - Poll the API until a solution token is returned
  - Inject the token back into the page via JavaScript
  - Retry up to captcha.retry_attempts times on solver failure
"""

import asyncio
from typing import Optional

from utils.logger import get_logger

logger = get_logger(__name__)


class CaptchaSolver:
    """
    Detects and solves CAPTCHA challenges via external APIs.

    Usage:
        solver = CaptchaSolver(cfg, env)
        token = await solver.solve(page)
    """

    # Selectors that indicate a CAPTCHA is present on the page
    _CAPTCHA_INDICATORS = [
        "iframe[src*='recaptcha']",
        "iframe[src*='turnstile']",
        "div.g-recaptcha",
        "[data-sitekey]",
        ".cf-turnstile",
        "#cf-challenge-running",
    ]

    def __init__(self, cfg, env):
        """
        Args:
            cfg: AppConfig from utils.config_loader (captcha section used).
            env: EnvConfig from utils.config_loader (API keys used).
        """
        self._cfg      = cfg
        self._env      = env
        self._provider = cfg.captcha.provider  # '2captcha' | 'capsolver'
        logger.debug("CaptchaSolver initialised with provider=%s.", self._provider)

    async def solve(self, page) -> Optional[str]:
        """
        Detect and solve any CAPTCHA present on the page.

        Args:
            page: Playwright Page object.

        Returns:
            The solver token string on success, None if no CAPTCHA was found.
        """
        site_key = await self._detect_sitekey(page)
        if not site_key:
            logger.debug("CaptchaSolver: no CAPTCHA detected on this page.")
            return None

        page_url = page.url
        logger.info("CaptchaSolver: CAPTCHA detected. site_key=%s | url=%s", site_key, page_url)

        # Detect type: Turnstile vs reCAPTCHA
        is_turnstile = await self._is_turnstile(page)

        token: Optional[str] = None
        for attempt in range(1, self._cfg.captcha.retry_attempts + 1):
            try:
                if is_turnstile:
                    token = await self._solve_turnstile(site_key, page_url)
                else:
                    token = await self._solve_recaptcha_v2(site_key, page_url)
                break
            except Exception as exc:
                logger.warning(
                    "CaptchaSolver attempt %d/%d failed: %s",
                    attempt, self._cfg.captcha.retry_attempts, exc,
                )
                if attempt < self._cfg.captcha.retry_attempts:
                    await asyncio.sleep(5 * attempt)

        if token:
            await self._inject_token(page, token, is_turnstile)
            logger.info("CaptchaSolver: token injected into page.")
        else:
            logger.error("CaptchaSolver: all attempts failed.")

        return token

    # ------------------------------------------------------------------
    # Detection helpers
    # ------------------------------------------------------------------

    async def _detect_sitekey(self, page) -> Optional[str]:
        """Return the site key from the CAPTCHA widget, or None if absent."""
        for indicator in self._CAPTCHA_INDICATORS:
            try:
                el = page.locator(indicator).first
                # Try data-sitekey attribute
                sitekey = await el.get_attribute("data-sitekey", timeout=2_000)
                if sitekey:
                    return sitekey
            except Exception:
                continue

        # Fallback: scan all elements with data-sitekey
        try:
            sitekey = await page.evaluate(
                """() => {
                    const el = document.querySelector('[data-sitekey]');
                    return el ? el.getAttribute('data-sitekey') : null;
                }"""
            )
            return sitekey
        except Exception:
            return None

    async def _is_turnstile(self, page) -> bool:
        """Return True if the page has a Cloudflare Turnstile widget."""
        try:
            return await page.locator(".cf-turnstile, [src*='turnstile']").count() > 0
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Solver backends
    # ------------------------------------------------------------------

    async def _solve_turnstile(self, site_key: str, page_url: str) -> str:
        """Solve a Cloudflare Turnstile challenge via the configured API."""
        if self._provider == "capsolver":
            return await self._capsolver_turnstile(site_key, page_url)
        else:
            return await self._twocaptcha_turnstile(site_key, page_url)

    async def _solve_recaptcha_v2(self, site_key: str, page_url: str) -> str:
        """Solve a reCAPTCHA v2 checkbox challenge via the configured API."""
        if self._provider == "capsolver":
            return await self._capsolver_recaptcha(site_key, page_url)
        else:
            return await self._twocaptcha_recaptcha(site_key, page_url)

    # ------------------------------------------------------------------
    # 2Captcha backend
    # ------------------------------------------------------------------

    async def _twocaptcha_turnstile(self, site_key: str, page_url: str) -> str:
        """Solve Turnstile using 2captcha-python."""
        from twocaptcha import TwoCaptcha  # type: ignore
        solver = TwoCaptcha(self._env.twocaptcha_api_key)
        logger.info("CaptchaSolver: submitting Turnstile to 2Captcha...")
        result = await asyncio.to_thread(
            solver.turnstile,
            sitekey=site_key,
            url=page_url,
        )
        return result["code"]

    async def _twocaptcha_recaptcha(self, site_key: str, page_url: str) -> str:
        """Solve reCAPTCHA v2 using 2captcha-python."""
        from twocaptcha import TwoCaptcha  # type: ignore
        solver = TwoCaptcha(self._env.twocaptcha_api_key)
        logger.info("CaptchaSolver: submitting reCAPTCHA v2 to 2Captcha...")
        result = await asyncio.to_thread(
            solver.recaptcha,
            sitekey=site_key,
            url=page_url,
        )
        return result["code"]

    # ------------------------------------------------------------------
    # CapSolver backend
    # ------------------------------------------------------------------

    async def _capsolver_turnstile(self, site_key: str, page_url: str) -> str:
        """Solve Turnstile using the capsolver library."""
        import capsolver  # type: ignore
        capsolver.api_key = self._env.capsolver_api_key
        logger.info("CaptchaSolver: submitting Turnstile to CapSolver...")
        solution = await asyncio.to_thread(
            capsolver.solve,
            {
                "type": "AntiTurnstileTaskProxyLess",
                "websiteURL": page_url,
                "websiteKey": site_key,
            },
        )
        return solution.get("token", "")

    async def _capsolver_recaptcha(self, site_key: str, page_url: str) -> str:
        """Solve reCAPTCHA v2 using the capsolver library."""
        import capsolver  # type: ignore
        capsolver.api_key = self._env.capsolver_api_key
        logger.info("CaptchaSolver: submitting reCAPTCHA to CapSolver...")
        solution = await asyncio.to_thread(
            capsolver.solve,
            {
                "type": "ReCaptchaV2TaskProxyLess",
                "websiteURL": page_url,
                "websiteKey": site_key,
            },
        )
        return solution.get("gRecaptchaResponse", "")

    # ------------------------------------------------------------------
    # Token injection
    # ------------------------------------------------------------------

    async def _inject_token(self, page, token: str, is_turnstile: bool) -> None:
        """Inject the solved CAPTCHA token back into the page DOM."""
        if is_turnstile:
            await page.evaluate(
                """(token) => {
                    const resp = document.querySelector('[name="cf-turnstile-response"]');
                    if (resp) resp.value = token;
                    // Also try Turnstile callback if exposed
                    if (typeof turnstile !== 'undefined') {
                        turnstile.reset();
                    }
                }""",
                token,
            )
        else:
            # reCAPTCHA: inject into textarea and trigger callback
            await page.evaluate(
                """(token) => {
                    const ta = document.querySelector('#g-recaptcha-response, textarea[name="g-recaptcha-response"]');
                    if (ta) {
                        ta.style.display = 'block';
                        ta.value = token;
                    }
                    // Fire the reCAPTCHA callback if registered
                    if (typeof grecaptcha !== 'undefined') {
                        const widgetId = Object.keys(___grecaptcha_cfg.clients)[0];
                        const client = ___grecaptcha_cfg.clients[widgetId];
                        const callbackKey = Object.keys(client).find(k => client[k] && client[k].callback);
                        if (callbackKey) client[callbackKey].callback(token);
                    }
                }""",
                token,
            )
