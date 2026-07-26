"""
bypass/proxy_manager.py
------------------------
Phase 2 Implementation Target: Rotating Residential Proxy Management.

Responsibilities (Phase 2):
  - Load the proxy list from .env (PROXY_LIST, comma-separated URLs)
  - Rotate proxies in a round-robin or random order for each new browser
    context to distribute requests across IPs
  - Test proxy health before use and skip dead proxies automatically
  - Provide graceful fallback to direct connection if all proxies fail
    (with a warning logged)
  - Format proxy configuration for Playwright's browser launch options

Phase 1 Status: STUB — module is importable; implementation is pending.
"""

import random
from utils.logger import get_logger

logger = get_logger(__name__)


class ProxyManager:
    """
    [Phase 2] Manages a rotating pool of residential proxy servers.

    Usage (Phase 2+):
        pm = ProxyManager(env)
        proxy_url = pm.get_next()
        # Pass proxy_url to build_browser_context(proxy=proxy_url)
    """

    def __init__(self, env):
        """
        Args:
            env: EnvConfig from utils.config_loader (proxy_list used).
        """
        raw_pool = list(env.proxy_list)
        # Strip obviously-placeholder proxy URLs (from the .env template)
        self._pool = [p for p in raw_pool if not self._is_placeholder(p)]
        self._index = 0

        skipped = len(raw_pool) - len(self._pool)
        if skipped:
            logger.warning(
                "ProxyManager: skipped %d placeholder proxy value(s). "
                "Replace them with real proxy URLs in your .env file.",
                skipped,
            )

        if self._pool:
            logger.info("ProxyManager: %d real proxy(ies) loaded.", len(self._pool))
        else:
            logger.warning(
                "ProxyManager: No proxies configured (or all were placeholders) "
                "— will use direct connection."
            )

    @staticmethod
    def _is_placeholder(proxy_url: str) -> bool:
        """
        Return True if the proxy URL looks like an unfilled template value.
        Checks for common placeholder hostnames and credential patterns.
        """
        placeholder_signals = [
            "example.com",
            "your-proxy",
            "user1:pass1",
            "user2:pass2",
            "proxy1.",
            "proxy2.",
            "<",
            ">",
        ]
        lower = proxy_url.lower()
        return any(signal in lower for signal in placeholder_signals)

    def get_next(self) -> str | None:
        """
        Return the next proxy URL from the pool (round-robin).

        Returns:
            A proxy URL string, or None if no proxies are configured.
        """
        if not self._pool:
            return None
        proxy = self._pool[self._index % len(self._pool)]
        self._index += 1
        logger.debug("ProxyManager: using proxy index %d → %s", self._index - 1, proxy)
        return proxy

    def get_random(self) -> str | None:
        """
        Return a random proxy from the pool.

        Returns:
            A proxy URL string, or None if no proxies are configured.
        """
        if not self._pool:
            return None
        return random.choice(self._pool)

    def mark_failed(self, proxy_url: str) -> None:
        """
        [Phase 2] Remove a known-bad proxy from the pool.

        Args:
            proxy_url: The proxy URL to remove.
        """
        if proxy_url in self._pool:
            self._pool.remove(proxy_url)
            logger.warning(
                "ProxyManager: proxy marked as failed and removed — %s "
                "(%d remaining).",
                proxy_url, len(self._pool),
            )

    @property
    def has_proxies(self) -> bool:
        """True if at least one proxy is available in the pool."""
        return len(self._pool) > 0
