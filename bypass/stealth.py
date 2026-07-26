"""
bypass/stealth.py
------------------
Phase 2: Anti-Bot Stealth Patches & Human Emulation — Cloudflare Bypass Edition.

Responsibilities:
  - Apply playwright-stealth to the browser context to pass headless
    detection checks (navigator.webdriver, plugins, WebGL, etc.)
  - Provide a curated pool of real, up-to-date Chrome user-agents
  - Provide utility functions for:
      * Randomised delay:   await human_delay(min_ms, max_ms)
      * Natural typing:     await human_type(element, text)
      * Smooth mouse move:  await human_move(page, x, y)
      * Random scroll:      await human_scroll(page)
"""

import asyncio
import random
from typing import Any

from utils.logger import get_logger

logger = get_logger(__name__)

# Try to import playwright-stealth v2; warn if missing
try:
    from playwright_stealth import Stealth  # type: ignore  (v2 API)
    _STEALTH_AVAILABLE = True
except ImportError:
    _STEALTH_AVAILABLE = False
    logger.warning(
        "playwright-stealth not installed — stealth patches will be skipped. "
        "Run: pip install playwright-stealth"
    )

# Build a shared Stealth instance with all evasions enabled + realistic overrides
_STEALTH = None
if _STEALTH_AVAILABLE:
    try:
        _STEALTH = Stealth(
            navigator_languages_override=("en-US", "en"),
            navigator_platform_override="Win32",
            webgl_vendor_override="Intel Inc.",
            webgl_renderer_override="Intel Iris OpenGL Engine",
            chrome_runtime=True,
        )
    except Exception as _e:
        logger.warning("Stealth init failed: %s", _e)
        _STEALTH = Stealth()

# ---------------------------------------------------------------------------
# Curated pool of real, up-to-date Chrome desktop user-agents (Windows)
# These match real Cloudflare "CF-ipcountry" profiles to avoid fingerprinting
# ---------------------------------------------------------------------------
_REAL_USER_AGENTS = [
    # Chrome 124
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    # Chrome 125
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # Chrome 126
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    # Chrome 127
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    # Chrome 124 on Windows 11
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.82 Safari/537.36",
    # Chrome 125 on Windows 11
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.6422.76 Safari/537.36",
    # Edge (Chromium-based) on Windows — also passes Cloudflare
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    # Chrome 123 (slightly older — still common in the wild)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
]


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def get_random_user_agent() -> str:
    """
    Return a random, realistic Chrome user-agent from the curated pool.
    These are verified not to be flagged by Cloudflare's UA classifier.
    """
    try:
        from fake_useragent import UserAgent  # type: ignore
        ua = UserAgent(browsers=["chrome"], os=["windows"], min_version=120.0)
        result = ua.random
        # Sanity check: must contain Chrome and Windows
        if "Chrome" in result and "Windows" in result:
            return result
    except Exception:
        pass
    return random.choice(_REAL_USER_AGENTS)


async def apply_stealth(context: Any) -> None:
    """
    Apply playwright-stealth patches to every page opened on *context*.

    This patches all known bot-detection vectors:
      - navigator.webdriver
      - navigator.plugins
      - window.chrome
      - WebGL fingerprint
      - Permission API
      - iframe contentWindow.navigator.webdriver

    Args:
        context: Playwright BrowserContext to patch.
    """
    if not _STEALTH_AVAILABLE or _STEALTH is None:
        logger.warning(
            "Stealth patches skipped — playwright-stealth not installed. "
            "Run: pip install playwright-stealth"
        )
        return

    try:
        # v2: apply to the full context (patches ALL pages automatically)
        await _STEALTH.apply_stealth_async(context)
        logger.info("Stealth v2: patches applied to BrowserContext.")
    except Exception as exc:
        logger.warning("Stealth apply failed: %s — falling back to per-page patching", exc)

        async def _patch_page(page):
            try:
                await _STEALTH.apply_stealth_async(page)
                logger.debug("Stealth patches applied to page.")
            except Exception as e:
                logger.warning("Stealth page patch failed: %s", e)

        context.on("page", lambda page: asyncio.ensure_future(_patch_page(page)))
        logger.info("Stealth: per-page listener registered on BrowserContext.")


async def human_delay(min_ms: int = 300, max_ms: int = 1200) -> None:
    """
    Sleep for a randomised duration to mimic human hesitation.
    Uses a non-uniform distribution — more realistic than pure random.

    Args:
        min_ms: Minimum delay in milliseconds.
        max_ms: Maximum delay in milliseconds.
    """
    # Gaussian distribution centered in the range — feels more human
    mu    = (min_ms + max_ms) / 2
    sigma = (max_ms - min_ms) / 4
    delay = max(min_ms, min(max_ms, random.gauss(mu, sigma))) / 1000.0
    logger.debug("human_delay: sleeping %.3fs", delay)
    await asyncio.sleep(delay)


async def human_type(element: Any, text: str, wpm: int = 60) -> None:
    """
    Type text into a Playwright element at a human-like WPM rate with
    realistic per-keystroke jitter and occasional hesitations.

    Args:
        element: Playwright Locator or ElementHandle to type into.
        text:    The text string to type.
        wpm:     Approximate words-per-minute typing speed (default: 60).
    """
    if not text:
        return

    # avg chars per word = 5; convert wpm → seconds per char
    chars_per_second = (wpm * 5) / 60.0
    base_delay = 1.0 / chars_per_second

    for i, char in enumerate(text):
        # ±50% jitter per keystroke
        jitter = random.uniform(-0.50, 0.50) * base_delay
        delay_s = max(0.04, base_delay + jitter)

        await element.type(char, delay=0)
        await asyncio.sleep(delay_s)

        # Occasional longer pause (simulates thinking)
        if random.random() < 0.04:  # 4% chance per char
            await asyncio.sleep(random.uniform(0.3, 0.8))

    logger.debug("human_type: typed %d chars at ~%d wpm", len(text), wpm)


async def human_move(page: Any, x: int, y: int, steps: int = 30) -> None:
    """
    Move the mouse to (x, y) via a smooth Bézier curve path to avoid
    linear mouse movement detection by bot-detection systems.

    Args:
        page:  Playwright Page object.
        x:     Target X coordinate.
        y:     Target Y coordinate.
        steps: Number of intermediate mouse positions (higher = smoother).
    """
    # Start from a random position near the target
    start_x = random.randint(max(0, x - 300), min(x + 300, 1366))
    start_y = random.randint(max(0, y - 200), min(y + 200, 768))

    # Two control points for a cubic Bézier curve — creates natural arc
    cp1_x = random.randint(min(start_x, x), max(start_x, x))
    cp1_y = random.randint(min(start_y, y) - 100, max(start_y, y) + 100)
    cp2_x = random.randint(min(start_x, x), max(start_x, x))
    cp2_y = random.randint(min(start_y, y) - 50, max(start_y, y) + 50)

    for i in range(steps + 1):
        t = i / steps
        # Cubic Bézier formula
        bx = int(
            (1 - t) ** 3 * start_x
            + 3 * (1 - t) ** 2 * t * cp1_x
            + 3 * (1 - t) * t ** 2 * cp2_x
            + t ** 3 * x
        )
        by = int(
            (1 - t) ** 3 * start_y
            + 3 * (1 - t) ** 2 * t * cp1_y
            + 3 * (1 - t) * t ** 2 * cp2_y
            + t ** 3 * y
        )
        await page.mouse.move(bx, by)
        # Variable speed — faster in the middle, slower near target
        speed = random.uniform(0.003, 0.018) * (1 + abs(t - 0.5))
        await asyncio.sleep(speed)

    logger.debug("human_move: mouse moved to (%d, %d)", x, y)


async def human_scroll(page: Any, direction: str = "down", amount: int = None) -> None:
    """
    Perform a natural-looking scroll — Cloudflare checks for scroll events
    on pages to confirm human presence.

    Args:
        page:      Playwright Page object.
        direction: 'down' or 'up'.
        amount:    Pixels to scroll (random 200-600 if None).
    """
    if amount is None:
        amount = random.randint(200, 600)

    if direction == "up":
        amount = -amount

    # Scroll in small chunks to look natural
    chunk = random.randint(60, 120)
    scrolled = 0
    while abs(scrolled) < abs(amount):
        step = min(chunk, abs(amount) - abs(scrolled))
        await page.evaluate(f"window.scrollBy(0, {step if amount > 0 else -step})")
        scrolled += step
        await asyncio.sleep(random.uniform(0.05, 0.15))

    logger.debug("human_scroll: scrolled %dpx %s", abs(amount), direction)
