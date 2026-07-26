"""
handlers/otp_reader.py
-----------------------
Phase 6: Real-Time Email OTP Extraction.

Responsibilities:
  - Connect to the user's IMAP inbox (Gmail by default)
  - Poll the inbox for new emails matching the expected OTP sender/subject
  - Extract the numeric OTP from the email body using regex
  - Return the OTP string to the caller
  - Mark the processed email as read
"""

import asyncio
import email
import imaplib
import re
import time
from email.header import decode_header
from typing import Optional

from utils.logger import get_logger

logger = get_logger(__name__)

# Patterns to extract OTPs from email body (4-8 digit codes)
_OTP_PATTERNS = [
    r'\b([0-9]{6})\b',       # 6-digit code (most common)
    r'\b([0-9]{4})\b',       # 4-digit code
    r'\b([0-9]{8})\b',       # 8-digit code
    r'OTP[:\s]+([0-9]{4,8})', # "OTP: 123456"
    r'code[:\s]+([0-9]{4,8})',# "code: 123456"
    r'pin[:\s]+([0-9]{4,8})', # "PIN: 123456"
]


class OTPReader:
    """
    Reads OTP codes from email in real-time using IMAP.

    Usage:
        reader = OTPReader(env)
        otp = await reader.wait_for_otp(timeout_seconds=60)
    """

    def __init__(self, env):
        """
        Args:
            env: EnvConfig from utils.config_loader.
        """
        self._env = env
        logger.debug("OTPReader initialised.")

    async def wait_for_otp(
        self,
        timeout_seconds: int = 60,
        poll_interval: int = 5,
        sender_filter: Optional[str] = None,
        subject_filter: Optional[str] = None,
    ) -> Optional[str]:
        """
        Poll the inbox and return the first OTP found within timeout.

        Args:
            timeout_seconds: How long to poll before giving up.
            poll_interval:   Seconds between inbox checks.
            sender_filter:   Optional sender email to match.
            subject_filter:  Optional subject keyword to match.

        Returns:
            The OTP string if found, otherwise None.
        """
        logger.info(
            "OTPReader: waiting up to %ds for OTP email (sender=%s, subject=%s).",
            timeout_seconds, sender_filter or 'any', subject_filter or 'any',
        )

        start = time.monotonic()
        # Record the time we start watching so we only read NEW emails
        since_date = time.strftime("%d-%b-%Y")

        while time.monotonic() - start < timeout_seconds:
            otp = await asyncio.to_thread(
                self._check_inbox,
                since_date,
                sender_filter,
                subject_filter,
            )
            if otp:
                logger.info("OTPReader: OTP found: %s", otp)
                return otp

            remaining = timeout_seconds - (time.monotonic() - start)
            logger.debug("OTPReader: OTP not found yet. Waiting %ds (%.0fs remaining).",
                         poll_interval, remaining)
            await asyncio.sleep(poll_interval)

        logger.error("OTPReader: timed out waiting for OTP after %ds.", timeout_seconds)
        return None

    # ------------------------------------------------------------------
    # Internal helpers (run in thread via asyncio.to_thread)
    # ------------------------------------------------------------------

    def _check_inbox(
        self,
        since_date: str,
        sender_filter: Optional[str],
        subject_filter: Optional[str],
    ) -> Optional[str]:
        """Synchronous inbox check — called from a thread."""
        try:
            conn = self._connect_imap()
        except Exception as exc:
            logger.error("OTPReader: IMAP connection failed: %s", exc)
            return None

        try:
            conn.select("INBOX")

            # Build search criteria
            criteria = [f'SINCE {since_date}', 'UNSEEN']
            if sender_filter:
                criteria.append(f'FROM "{sender_filter}"')
            if subject_filter:
                criteria.append(f'SUBJECT "{subject_filter}"')

            search_str = " ".join(criteria)
            _, data = conn.search(None, search_str)
            mail_ids = data[0].split()

            if not mail_ids:
                return None

            # Process the most recent matching email
            for mail_id in reversed(mail_ids):
                _, msg_data = conn.fetch(mail_id, "(RFC822)")
                for part in msg_data:
                    if isinstance(part, tuple):
                        msg = email.message_from_bytes(part[1])
                        body = self._get_email_body(msg)
                        otp = self._extract_otp(body)
                        if otp:
                            # Mark as read
                            conn.store(mail_id, '+FLAGS', '\\Seen')
                            return otp

        except Exception as exc:
            logger.error("OTPReader: error reading inbox: %s", exc)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        return None

    def _connect_imap(self) -> imaplib.IMAP4_SSL:
        """Open and return an authenticated imaplib.IMAP4_SSL connection."""
        conn = imaplib.IMAP4_SSL(
            host=self._env.imap_server,
            port=self._env.imap_port,
        )
        conn.login(
            self._env.email_address,
            self._env.email_app_password,
        )
        logger.debug("OTPReader: IMAP connected as %s.", self._env.email_address)
        return conn

    def _get_email_body(self, msg) -> str:
        """Extract plain-text body from an email.Message object."""
        body_parts = []
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    try:
                        body_parts.append(
                            part.get_payload(decode=True).decode(
                                part.get_content_charset() or "utf-8",
                                errors="replace",
                            )
                        )
                    except Exception:
                        continue
        else:
            try:
                body_parts.append(
                    msg.get_payload(decode=True).decode(
                        msg.get_content_charset() or "utf-8",
                        errors="replace",
                    )
                )
            except Exception:
                pass
        return " ".join(body_parts)

    def _extract_otp(self, email_body: str) -> Optional[str]:
        """
        Extract a numeric OTP from an email body string.

        Args:
            email_body: Plain-text email body.

        Returns:
            The OTP string, or None if no OTP pattern was found.
        """
        if not email_body:
            return None
        for pattern in _OTP_PATTERNS:
            match = re.search(pattern, email_body, re.IGNORECASE)
            if match:
                return match.group(1)
        return None
