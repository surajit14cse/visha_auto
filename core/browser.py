"""
core/browser.py
----------------
Phase 2: Playwright Browser Context Builder — Cloudflare/WAF Bypass Edition.

Responsibilities:
  - Launch Chromium with a realistic, non-headless-detectable profile
  - Apply deep CDP fingerprint spoofing (WebGL, canvas noise, audio, platform)
  - Use playwright-stealth to patch navigator.webdriver and all JS leaks
  - Set realistic browser headers, Accept-Language, sec-ch-ua headers
  - Support authenticated rotating residential proxies from .env
"""

import asyncio
import random
from typing import Optional, Tuple

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Playwright,
)

from bypass.stealth import apply_stealth, get_random_user_agent
from utils.config_loader import cfg
from utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Realistic Chrome launch args — avoids every known headless/bot flag leak
# ---------------------------------------------------------------------------
_CHROME_ARGS = [
    # Core anti-detection
    "--disable-blink-features=AutomationControlled",
    "--exclude-switches=enable-automation",
    "--disable-infobars",

    # Disable automation extensions
    "--disable-extensions-except=",
    "--load-extension=",

    # Sandbox / security
    "--no-sandbox",
    "--disable-setuid-sandbox",

    # Startup & UI
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-default-apps",
    "--disable-popup-blocking",
    "--disable-translate",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--password-store=basic",
    "--use-mock-keychain",

    # Avoid WebRTC IP leak
    "--force-webrtc-ip-handling-policy=default_public_interface_only",

    # Language
    "--lang=en-US",
]



async def build_browser_context(
    proxy: Optional[str] = None,
) -> Tuple[Playwright, Browser, BrowserContext]:
    """
    Create and return a deeply stealthed Playwright BrowserContext
    capable of bypassing Cloudflare and similar WAFs.

    Args:
        proxy: Optional proxy URL string (e.g. 'http://user:pass@host:port').
               If None, connects directly.

    Returns:
        Tuple of (playwright_instance, browser, context).
        Caller is responsible for closing all three on shutdown.
    """
    logger.info("Building browser context | headless=%s | proxy=%s",
                cfg.browser.headless, proxy or "direct")

    pw = await async_playwright().start()

    proxy_config = _parse_proxy(proxy) if proxy else None

    user_agent = get_random_user_agent()
    logger.debug("User-Agent: %s", user_agent)

    browser: Browser = await pw.chromium.launch(
        headless=cfg.browser.headless,
        slow_mo=cfg.browser.slow_mo_ms,
        args=_CHROME_ARGS,
        chromium_sandbox=False,
        ignore_default_args=["--enable-automation"],
    )

    # Build realistic sec-ch-ua headers matching the user-agent
    sec_ch_ua = _build_sec_ch_ua(user_agent)

    context: BrowserContext = await browser.new_context(
        viewport={
            "width":  cfg.browser.viewport.width,
            "height": cfg.browser.viewport.height,
        },
        user_agent=user_agent,
        locale=cfg.browser.locale,
        timezone_id=cfg.browser.timezone,
        proxy=proxy_config,
        ignore_https_errors=True,
        java_script_enabled=True,
        # Mimic a real browser's full HTTP header fingerprint
        extra_http_headers={
            "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "sec-ch-ua":                sec_ch_ua,
            "sec-ch-ua-mobile":         "?0",
            "sec-ch-ua-platform":       '"Windows"',
            "Upgrade-Insecure-Requests": "1",
            "sec-fetch-dest":           "document",
            "sec-fetch-mode":           "navigate",
            "sec-fetch-site":           "none",
            "sec-fetch-user":           "?1",
            "Cache-Control":            "max-age=0",
        },
        # Mimic real screen dimensions
        screen={
            "width":  1920,
            "height": 1080,
        },
        # Permissions that a real browser would have
        permissions=[],
        color_scheme="light",
        device_scale_factor=1.0,
    )

    context.set_default_timeout(cfg.browser.default_timeout_ms)

    # Apply playwright-stealth patches (navigator.webdriver, plugins, etc.)
    await apply_stealth(context)

    # Apply deep CDP-level fingerprint overrides
    context.on("page", lambda page: asyncio.ensure_future(_apply_cdp_overrides(page)))

    logger.info("Browser context ready.")
    return pw, browser, context


async def _apply_cdp_overrides(page) -> None:
    """
    Inject JavaScript overrides via CDP to spoof:
      - navigator.webdriver          → undefined
      - navigator.plugins            → realistic plugin list
      - navigator.languages          → ['en-US', 'en']
      - navigator.hardwareConcurrency→ 8
      - navigator.deviceMemory       → 8
      - navigator.platform           → 'Win32'
      - WebGL vendor/renderer        → NVIDIA / realistic GPU string
      - Canvas fingerprint noise     → random pixel noise per session
      - Audio fingerprint noise      → subtle offset
      - window.chrome object         → present (headless Chrome lacks it)
      - Notification.permission      → 'default'
    """
    try:
        canvas_noise = random.uniform(0.0001, 0.0009)
        audio_noise  = random.uniform(0.00001, 0.0001)

        override_script = f"""
        (() => {{
            // 1. Remove webdriver flag
            Object.defineProperty(navigator, 'webdriver', {{
                get: () => undefined,
                configurable: true
            }});

            // 2. Realistic plugins (Chrome has these)
            const makePlugin = (name, desc, filename, mimeTypes) => {{
                const plugin = Object.create(Plugin.prototype);
                Object.defineProperties(plugin, {{
                    name:        {{ value: name, writable: false }},
                    description: {{ value: desc, writable: false }},
                    filename:    {{ value: filename, writable: false }},
                    length:      {{ value: mimeTypes.length, writable: false }},
                }});
                mimeTypes.forEach((mt, i) => {{ plugin[i] = mt; }});
                return plugin;
            }};
            const pluginArr = [
                makePlugin('Chrome PDF Plugin', 'Portable Document Format', 'internal-pdf-viewer', []),
                makePlugin('Chrome PDF Viewer', '', 'mhjfbmdgcfjbbpaeojofohoefgiehjai', []),
                makePlugin('Native Client', '', 'internal-nacl-plugin', []),
            ];
            Object.defineProperty(navigator, 'plugins', {{
                get: () => pluginArr,
                configurable: true
            }});
            Object.defineProperty(navigator, 'mimeTypes', {{
                get: () => {{ return {{ length: 0 }}; }},
                configurable: true
            }});

            // 3. Language
            Object.defineProperty(navigator, 'languages', {{
                get: () => ['en-US', 'en'],
                configurable: true
            }});

            // 4. Hardware
            Object.defineProperty(navigator, 'hardwareConcurrency', {{
                get: () => 8,
                configurable: true
            }});
            Object.defineProperty(navigator, 'deviceMemory', {{
                get: () => 8,
                configurable: true
            }});

            // 5. Platform
            Object.defineProperty(navigator, 'platform', {{
                get: () => 'Win32',
                configurable: true
            }});

            // 6. window.chrome (missing in headless Chromium)
            if (!window.chrome) {{
                window.chrome = {{
                    app: {{ isInstalled: false, InstallState: {{}}, RunningState: {{}} }},
                    runtime: {{
                        OnInstalledReason: {{}},
                        OnRestartRequiredReason: {{}},
                        PlatformArch: {{}},
                        PlatformNaclArch: {{}},
                        PlatformOs: {{}},
                        RequestUpdateCheckStatus: {{}},
                    }},
                }};
            }}

            // 7. Notification.permission
            if (typeof Notification !== 'undefined') {{
                Object.defineProperty(Notification, 'permission', {{
                    get: () => 'default',
                    configurable: true
                }});
            }}

            // 8. WebGL vendor/renderer spoofing
            const getParameterProxyHandler = {{
                apply: function(target, thisArg, args) {{
                    const param = args[0];
                    if (param === 37445) return 'Intel Inc.';       // UNMASKED_VENDOR_WEBGL
                    if (param === 37446) return 'Intel Iris OpenGL Engine'; // UNMASKED_RENDERER_WEBGL
                    return Reflect.apply(target, thisArg, args);
                }}
            }};
            try {{
                const canvas = document.createElement('canvas');
                const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
                if (gl) {{
                    const ext = gl.getExtension('WEBGL_debug_renderer_info');
                    if (ext) {{
                        gl.getParameter = new Proxy(gl.getParameter, getParameterProxyHandler);
                    }}
                }}
            }} catch(e) {{}}

            // 9. Canvas fingerprint noise
            const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
            HTMLCanvasElement.prototype.toDataURL = function(type) {{
                const ctx = this.getContext('2d');
                if (ctx) {{
                    const imageData = ctx.getImageData(0, 0, this.width, this.height);
                    for (let i = 0; i < imageData.data.length; i += 4) {{
                        imageData.data[i]     = Math.min(255, imageData.data[i]     + Math.floor({canvas_noise} * 255));
                        imageData.data[i + 1] = Math.min(255, imageData.data[i + 1] + Math.floor({canvas_noise} * 255));
                    }}
                    ctx.putImageData(imageData, 0, 0);
                }}
                return origToDataURL.apply(this, arguments);
            }};

            // 10. Audio fingerprint noise
            const AudioContext = window.AudioContext || window.webkitAudioContext;
            if (AudioContext) {{
                const origCreateOscillator = AudioContext.prototype.createOscillator;
                AudioContext.prototype.createOscillator = function() {{
                    const osc = origCreateOscillator.apply(this, arguments);
                    const origConnect = osc.connect.bind(osc);
                    osc.frequency.value += {audio_noise};
                    return osc;
                }};
            }}
        }})();
        """

        await page.add_init_script(override_script)
        logger.debug("CDP fingerprint overrides applied to page.")
    except Exception as exc:
        logger.warning("CDP override failed: %s", exc)


def _build_sec_ch_ua(user_agent: str) -> str:
    """
    Build a realistic sec-ch-ua header string from the user-agent.
    Defaults to Chrome 125 hints if version cannot be parsed.
    """
    import re
    match = re.search(r"Chrome/(\d+)", user_agent)
    version = match.group(1) if match else "125"
    return f'"Google Chrome";v="{version}", "Chromium";v="{version}", "Not/A)Brand";v="24"'


def _parse_proxy(proxy_url: str) -> dict:
    """
    Convert a proxy URL string into Playwright's proxy dict format.

    Supports:
      http://user:pass@host:port
      socks5://user:pass@host:port

    Args:
        proxy_url: The raw proxy URL string.

    Returns:
        A dict with keys 'server', and optionally 'username' / 'password'.
    """
    from urllib.parse import urlparse
    parsed = urlparse(proxy_url)
    result: dict = {"server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"}
    if parsed.username:
        result["username"] = parsed.username
    if parsed.password:
        result["password"] = parsed.password
    return result
