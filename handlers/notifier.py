"""
handlers/notifier.py
---------------------
Phase 7: Real-Time Telegram Notification System.

Responsibilities:
  - Send instant Telegram messages when:
      * A new appointment slot is found (with slot details)
      * An appointment is successfully booked (confirmation summary)
      * A critical error occurs (with error details + screenshot)
      * The scanner is still running (periodic heartbeat / alive ping)
  - Attach screenshots when config.json → notifications.send_screenshots is True
  - Rate-limit outgoing messages to avoid Telegram flood limits
  - Gracefully handle Telegram API errors
"""

import asyncio
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

logger = get_logger(__name__)

# Telegram flood-control: minimum seconds between messages
_MIN_SEND_INTERVAL = 3.0


class TelegramNotifier:
    """
    Sends real-time alerts and status updates via Telegram Bot API.

    Usage:
        notifier = TelegramNotifier(cfg, env)
        await notifier.send_slot_found(slot, screenshot_path)
        await notifier.send_booking_confirmed(slot, confirmation_id)
        await notifier.send_error(error_message, screenshot_path)
    """

    def __init__(self, cfg, env):
        """
        Args:
            cfg: AppConfig from utils.config_loader.
            env: EnvConfig from utils.config_loader.
        """
        self._cfg      = cfg
        self._env      = env
        self._enabled  = cfg.notifications.telegram_enabled
        self._chat_id  = env.telegram_chat_id
        self._bot      = None
        self._last_sent = 0.0
        logger.debug("TelegramNotifier initialised | enabled=%s.", self._enabled)

    def _get_bot(self):
        """Lazily initialise the telegram Bot instance."""
        if self._bot is None:
            from telegram import Bot  # type: ignore
            self._bot = Bot(token=self._env.telegram_bot_token)
        return self._bot

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def send_slot_found(
        self,
        slot,
        screenshot_path: Optional[str] = None,
    ) -> None:
        """
        Notify the user that an appointment slot is available.

        Args:
            slot:            AppointmentSlot instance from core.scanner.
            screenshot_path: Optional path to a portal screenshot.
        """
        message = (
            f"✅ *Appointment Slot Found!*\n\n"
            f"📅 Date   : `{slot.date}`\n"
            f"⏰ Time   : `{slot.time}`\n"
            f"🏢 Center : `{slot.center}`\n"
            f"🏷 Type   : `{slot.category}`\n\n"
            f"🚀 Booking form is being filled automatically..."
        )
        await self._send(message, screenshot_path)

    async def send_booking_confirmed(
        self,
        slot,
        confirmation_id: str,
        screenshot_path: Optional[str] = None,
    ) -> None:
        """
        Notify the user that a booking was successfully confirmed.

        Args:
            slot:             AppointmentSlot that was booked.
            confirmation_id:  The portal's booking reference.
            screenshot_path:  Optional path to a confirmation screenshot.
        """
        message = (
            f"🎉 *Booking Confirmed!*\n\n"
            f"📅 Date   : `{slot.date}`\n"
            f"⏰ Time   : `{slot.time}`\n"
            f"🏢 Center : `{slot.center}`\n"
            f"🏷 Type   : `{slot.category}`\n"
            f"🔖 Ref ID : `{confirmation_id}`\n"
        )
        await self._send(message, screenshot_path)

    async def send_error(
        self,
        message: str,
        screenshot_path: Optional[str] = None,
    ) -> None:
        """
        Send a critical error alert.

        Args:
            message:         Human-readable error description.
            screenshot_path: Optional path to an error-state screenshot.
        """
        formatted = f"🚨 *Error Alert*\n\n`{message}`"
        await self._send(formatted, screenshot_path)

    async def send_heartbeat(
        self,
        status_message: str = "Scanner is running ✅",
    ) -> None:
        """
        Send a periodic 'still alive' status ping.

        Args:
            status_message: Status text to include in the message.
        """
        formatted = f"📶 *Heartbeat*\n{status_message}"
        await self._send(formatted)

    async def send_pdf_parsed(
        self,
        fields: dict,
    ) -> None:
        """
        Notify the user that a PDF was successfully parsed.

        Args:
            fields: Dictionary of extracted field -> value pairs.
        """
        lines = [f"`{k}`: {v}" for k, v in fields.items() if v]
        body  = "\n".join(lines[:20])  # cap at 20 fields
        message = f"📄 *PDF Parsed Successfully*\n\n{body}"
        await self._send(message)

    # ------------------------------------------------------------------
    # Internal send helper
    # ------------------------------------------------------------------

    async def _send(
        self,
        text: str,
        screenshot_path: Optional[str] = None,
    ) -> None:
        """Internal: send a text (and optional photo) to Telegram."""
        if not self._enabled:
            logger.debug("TelegramNotifier: disabled — skipping message.")
            return

        if not self._chat_id or not self._env.telegram_bot_token:
            logger.warning("TelegramNotifier: missing bot token or chat ID — skipping.")
            return

        # Detect unconfigured placeholder values
        placeholders = {"your_telegram_bot_token", "your_telegram_chat_id", ""}
        if (
            self._env.telegram_bot_token in placeholders
            or self._chat_id in placeholders
        ):
            logger.warning(
                "TelegramNotifier: token/chat_id looks like a placeholder — "
                "skipping. Update TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env."
            )
            return


        # Rate limiting
        now = asyncio.get_event_loop().time()
        elapsed = now - self._last_sent
        if elapsed < _MIN_SEND_INTERVAL:
            await asyncio.sleep(_MIN_SEND_INTERVAL - elapsed)
        self._last_sent = asyncio.get_event_loop().time()

        bot = self._get_bot()

        try:
            # Send screenshot if configured and file exists
            send_screenshots = self._cfg.notifications.send_screenshots
            if send_screenshots and screenshot_path and Path(screenshot_path).exists():
                with open(screenshot_path, "rb") as f:
                    await bot.send_photo(
                        chat_id=self._chat_id,
                        photo=f,
                        caption=text,
                        parse_mode="Markdown",
                    )
            else:
                await bot.send_message(
                    chat_id=self._chat_id,
                    text=text,
                    parse_mode="Markdown",
                )
            logger.debug("TelegramNotifier: message sent.")

        except Exception as exc:
            logger.error("TelegramNotifier: failed to send message: %s", exc)
