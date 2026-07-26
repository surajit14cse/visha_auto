"""
core/scanner.py
----------------
Phase 4: Asynchronous Appointment Slot Scanner.

Responsibilities:
  - Run an async polling loop that checks the visa portal for available
    appointment slots at randomised intervals
  - Filter results against the user's preferred date window and times
  - Implement exponential backoff (tenacity) on network errors or 403/502
  - Emit slot-found events consumed by core.form_filler and handlers.notifier
  - Support graceful shutdown on SIGINT / SIGTERM
"""

import asyncio
import random
from dataclasses import dataclass
from datetime import date, time, datetime
from typing import Callable, Awaitable, Optional

from playwright.async_api import Page, TimeoutError as PlaywrightTimeoutError
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from bypass.stealth import human_delay
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class AppointmentSlot:
    """Represents a discovered available appointment slot."""
    date:     date
    time:     time
    center:   str
    category: str


# Type alias for slot-found callbacks
SlotCallback = Callable[[AppointmentSlot], Awaitable[None]]


class SlotScanner:
    """
    Continuously scans the visa portal for available appointment slots.

    Usage:
        scanner = SlotScanner(page, cfg, on_slot_found=book_and_notify)
        await scanner.run()
    """

    def __init__(
        self,
        page: Page,
        cfg,
        on_slot_found: Optional[SlotCallback] = None,
    ):
        """
        Args:
            page:          Playwright Page object (authenticated).
            cfg:           AppConfig from utils.config_loader.
            on_slot_found: Async callback invoked whenever a slot is found.
        """
        self._page          = page
        self._cfg           = cfg
        self._on_slot_found = on_slot_found
        self._running       = False
        logger.debug("SlotScanner initialised.")

    async def run(self) -> None:
        """
        Start the continuous polling loop.
        Runs until stop() is called or max_retries consecutive errors occur.
        """
        self._running = True
        consecutive_errors = 0
        max_errors = self._cfg.scanner.max_retries
        logger.info("SlotScanner: polling loop started.")

        while self._running:
            try:
                async for attempt in AsyncRetrying(
                    retry=retry_if_exception_type(Exception),
                    stop=stop_after_attempt(3),
                    wait=wait_exponential(
                        multiplier=self._cfg.scanner.backoff_base_seconds,
                        min=1,
                        max=60,
                    ),
                    reraise=True,
                ):
                    with attempt:
                        slots = await self._check_slots()

                if slots:
                    consecutive_errors = 0
                    logger.info("SlotScanner: %d slot(s) found!", len(slots))
                    for slot in slots:
                        if self._on_slot_found:
                            await self._on_slot_found(slot)
                else:
                    consecutive_errors = 0
                    logger.info("SlotScanner: no slots available this round.")

            except Exception as exc:
                consecutive_errors += 1
                logger.error(
                    "SlotScanner error (%d/%d): %s",
                    consecutive_errors, max_errors, exc,
                )
                if consecutive_errors >= max_errors:
                    logger.critical(
                        "SlotScanner: max consecutive errors reached. Stopping."
                    )
                    self._running = False
                    break

            if not self._running:
                break

            # Wait a randomised interval before next poll
            wait_s = random.uniform(
                self._cfg.scanner.poll_interval_min_seconds,
                self._cfg.scanner.poll_interval_max_seconds,
            )
            logger.info("SlotScanner: next check in %.1fs.", wait_s)
            await asyncio.sleep(wait_s)

        logger.info("SlotScanner: polling loop stopped.")

    async def stop(self) -> None:
        """Gracefully stop the polling loop."""
        self._running = False
        logger.info("SlotScanner: stop requested.")

    async def _check_slots(self) -> list[AppointmentSlot]:
        """
        Navigate to the appointment page and scrape available slots.
        Returns a list of AppointmentSlot instances matching the user's
        preferred date window and times.
        """
        logger.debug("SlotScanner: checking for available slots...")

        try:
            await self._page.goto(
                self._cfg.portal.appointment_url,
                wait_until="domcontentloaded",
                timeout=30_000,
            )
        except PlaywrightTimeoutError:
            logger.warning("SlotScanner: page load timed out — retrying.")
            raise

        await human_delay(1500, 3000)

        slots: list[AppointmentSlot] = []

        # -----------------------------------------------------------
        # Generic slot detection strategy:
        # 1. Look for <button> or <td> elements that are NOT disabled
        #    and contain a date-like text.
        # 2. Cross-check against preferred date window.
        # -----------------------------------------------------------
        slot_candidates = await self._page.query_selector_all(
            "button.slot-available, "
            "td.available, "
            "[data-date]:not([disabled]), "
            ".appointment-slot:not(.disabled), "
            "[class*='available']:not([class*='unavailable'])"
        )

        earliest = datetime.strptime(
            self._cfg.scanner.preferred_dates.earliest, "%Y-%m-%d"
        ).date()
        latest = datetime.strptime(
            self._cfg.scanner.preferred_dates.latest, "%Y-%m-%d"
        ).date()

        for el in slot_candidates:
            try:
                # Try to extract a date from data-date attribute or inner text
                raw_date = await el.get_attribute("data-date")
                if not raw_date:
                    raw_date = (await el.inner_text()).strip()

                slot_date = self._parse_date(raw_date)
                if slot_date is None:
                    continue

                # Filter to preferred window
                if not (earliest <= slot_date <= latest):
                    continue

                # Try to extract time
                raw_time = await el.get_attribute("data-time") or "09:00"
                slot_time = self._parse_time(raw_time)

                # Filter to preferred times (if configured)
                preferred = self._cfg.scanner.preferred_times
                if preferred:
                    time_str = slot_time.strftime("%H:%M")
                    if not any(time_str.startswith(t[:5]) for t in preferred):
                        continue

                slots.append(
                    AppointmentSlot(
                        date=slot_date,
                        time=slot_time,
                        center=self._cfg.portal.visa_center,
                        category=self._cfg.portal.visa_category,
                    )
                )

            except Exception as exc:
                logger.debug("SlotScanner: could not parse slot element: %s", exc)
                continue

        logger.debug("SlotScanner: found %d matching slot(s).", len(slots))
        return slots

    @staticmethod
    def _parse_date(raw: str) -> Optional[date]:
        """Try common date formats and return a date or None."""
        formats = [
            "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y",
            "%d-%m-%Y", "%d %B %Y", "%B %d, %Y",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(raw.strip(), fmt).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def _parse_time(raw: str) -> time:
        """Parse a time string; default to 09:00 on failure."""
        for fmt in ("%H:%M", "%I:%M %p", "%H:%M:%S"):
            try:
                return datetime.strptime(raw.strip(), fmt).time()
            except ValueError:
                continue
        return time(9, 0)
