"""
core/form_filler.py
--------------------
Phase 5: Full IVAC Bangladesh — Indian Tourist Visa Automation.

TWO-PORTAL WORKFLOW:
  Portal 1: indianvisa-bangladesh.nic.in  — Visa Application Form (Web File Number)
  Portal 2: ivacbd.com                   — Appointment Booking (uses Web File Number)

Step-by-Step Flow:
  Step 1  → Go to indianvisa-bangladesh.nic.in/visa/Registration
  Step 2  → Fill Registration form (email, DOB, passport) → get Temp ID
  Step 3  → Fill Personal Particulars (name, gender, religion, etc.)
  Step 4  → Fill Passport Details
  Step 5  → Fill Address & Contact Details
  Step 6  → Fill Family Details (father, mother, spouse)
  Step 7  → Fill Visa Details (type, entries, travel dates)
  Step 8  → Solve CAPTCHA & Submit → get Web File Number
  Step 9  → Go to ivacbd.com/appointment
  Step 10 → Enter Web File Number + DOB → verify
  Step 11 → Select visa center, category, number of applicants
  Step 12 → OTP verification (mobile)
  Step 13 → Confirm & pay (online)
  Step 14 → Screenshot confirmation
"""

import asyncio
import re
from pathlib import Path
from typing import Optional, Any
from datetime import datetime

from playwright.async_api import Page, TimeoutError as PlaywrightTimeoutError

from bypass.stealth import human_delay, human_type, human_move, human_scroll
from utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Portal URLs
# ---------------------------------------------------------------------------
VISA_FORM_URL   = "https://indianvisa-bangladesh.nic.in/visa/Registration"
IVAC_APPT_URL   = "https://www.ivacbd.com/appointment"
IVAC_LOGIN_URL  = "https://www.ivacbd.com/login"


class FormFiller:
    """
    Full IVAC Bangladesh Indian Tourist Visa automation.

    Usage:
        filler = FormFiller(page, cfg, env)
        filler.set_pdf_data(extracted_dict)  # optional
        success = await filler.fill_and_submit(slot)
    """

    def __init__(self, page: Page, cfg, env):
        self._page     = page
        self._cfg      = cfg
        self._env      = env
        self._pdf_data: dict = {}
        self._web_file_number: str = ""   # extracted after Portal 1 submission
        logger.debug("FormFiller initialised.")

    def set_pdf_data(self, data: dict) -> None:
        self._pdf_data = data
        logger.info("FormFiller: PDF data loaded (%d fields).", len(data))

    # ------------------------------------------------------------------
    # Helper: unified field value getter (PDF > config)
    # ------------------------------------------------------------------

    def _get(self, key: str, default: str = "") -> str:
        if key in self._pdf_data and self._pdf_data[key]:
            return str(self._pdf_data[key])
        ap = self._cfg.applicant
        config_map = {
            "title":             ap.title,
            "first_name":        ap.first_name,
            "last_name":         ap.last_name,
            "full_name":         f"{ap.first_name} {ap.last_name}",
            "date_of_birth":     ap.date_of_birth,
            "nationality":       ap.nationality,
            "gender":            ap.gender,
            "phone":             ap.phone,
            "email":             ap.email,
            "passport_number":   ap.passport.number,
            "passport_issue":    ap.passport.issue_date,
            "passport_expiry":   ap.passport.expiry_date,
            "passport_country":  ap.passport.issue_country,
            "passport_place":    ap.passport.issue_place,
            "street":            ap.address.street,
            "city":              ap.address.city,
            "state":             ap.address.state,
            "postal_code":       ap.address.postal_code,
            "country":           ap.address.country,
            # Visa details from config portal section
            "visa_category":     self._cfg.portal.visa_category,
            "visa_sub_category": self._cfg.portal.visa_sub_category,
            "visa_center":       self._cfg.portal.visa_center,
            "num_applicants":    str(self._cfg.scanner.num_applicants),
        }
        return config_map.get(key, default)

    def _dob_formatted(self, fmt: str = "%d/%m/%Y") -> str:
        """Return DOB in the requested format."""
        try:
            dt = datetime.strptime(self._get("date_of_birth"), "%Y-%m-%d")
            return dt.strftime(fmt)
        except ValueError:
            return self._get("date_of_birth")

    # ------------------------------------------------------------------
    # Main entry: fill_and_submit (called by scanner on slot found)
    # ------------------------------------------------------------------

    async def fill_and_submit(self, slot=None) -> bool:
        """
        Run the full two-portal form fill workflow.
        slot: AppointmentSlot (optional, used for ivacbd.com appointment step)
        """
        logger.info("FormFiller: starting full IVAC India visa automation.")
        screenshot_dir = Path(self._cfg.notifications.screenshot_dir)
        screenshot_dir.mkdir(parents=True, exist_ok=True)

        try:
            # ── Portal 1: Indian Visa Application Form ────────────────────
            success_p1 = await self._run_portal1_visa_form()
            if not success_p1:
                logger.error("FormFiller: Portal 1 (visa form) failed.")
                await self._screenshot(screenshot_dir, "portal1_failed")
                return False

            logger.info("FormFiller: Portal 1 complete. Web File Number: %s", self._web_file_number)
            await self._screenshot(screenshot_dir, "portal1_success")

            # ── Portal 2: IVAC Appointment Booking ───────────────────────
            success_p2 = await self._run_portal2_appointment(slot)
            if not success_p2:
                logger.error("FormFiller: Portal 2 (appointment) failed.")
                await self._screenshot(screenshot_dir, "portal2_failed")
                return False

            await self._screenshot(screenshot_dir, "portal2_success")
            logger.info("FormFiller: Full automation complete!")
            return True

        except Exception as exc:
            logger.error("FormFiller: unexpected error: %s", exc, exc_info=True)
            await self._screenshot(screenshot_dir, "error")
            return False

    # ==================================================================
    # PORTAL 1: indianvisa-bangladesh.nic.in
    # ==================================================================

    async def _run_portal1_visa_form(self) -> bool:
        """Fill the Indian Visa Online Application Form."""
        logger.info("FormFiller [P1]: Navigating to Indian Visa registration form.")
        await self._goto(VISA_FORM_URL)
        await human_delay(2000, 4000)

        # ── Step 1: Registration page ────────────────────────────────────
        logger.info("FormFiller [P1]: Step 1 — Registration.")
        if not await self._p1_step1_registration():
            return False

        # ── Step 2: Personal Particulars ─────────────────────────────────
        logger.info("FormFiller [P1]: Step 2 — Personal Particulars.")
        if not await self._p1_step2_personal():
            return False

        # ── Step 3: Passport Details ─────────────────────────────────────
        logger.info("FormFiller [P1]: Step 3 — Passport Details.")
        if not await self._p1_step3_passport():
            return False

        # ── Step 4: Address / Contact ─────────────────────────────────────
        logger.info("FormFiller [P1]: Step 4 — Address & Contact.")
        if not await self._p1_step4_address():
            return False

        # ── Step 5: Family Details ───────────────────────────────────────
        logger.info("FormFiller [P1]: Step 5 — Family Details.")
        if not await self._p1_step5_family():
            return False

        # ── Step 6: Visa Details ─────────────────────────────────────────
        logger.info("FormFiller [P1]: Step 6 — Visa Details.")
        if not await self._p1_step6_visa():
            return False

        # ── Step 7: CAPTCHA & Submit ─────────────────────────────────────
        logger.info("FormFiller [P1]: Step 7 — Captcha & Submit.")
        if not await self._p1_step7_submit():
            return False

        return True

    async def _p1_step1_registration(self) -> bool:
        """
        Fill the Registration page:
        - Nationality → Bangladesh
        - Expected date of journey
        - Visa category
        - Sub-category
        - Port of arrival
        - Email address
        - Re-enter Email
        - Passport number
        - Date of birth
        - [Captcha if any]
        - Click "Next >"
        """
        try:
            await human_delay(1000, 2000)
            await human_scroll(self._page)

            # Nationality
            await self._select_by_label_or_value(
                'select[name="nationality"], select[id*="nationality"]',
                "Bangladesh"
            )
            await human_delay(400, 800)

            # Expected Date of Journey
            journey_date = self._cfg.scanner.preferred_dates.earliest
            await self._fill_date(
                'input[name*="journey"], input[id*="journey"], input[placeholder*="journey"]',
                journey_date,
                fmt="%d/%m/%Y"
            )
            await human_delay(300, 700)

            # Visa Category
            await self._select_by_label_or_value(
                'select[name*="visacat"], select[name*="visa_cat"], select[id*="visa"]',
                "Tourist"
            )
            await human_delay(300, 600)

            # Sub-category (e.g. Single Entry / Double Entry)
            sub = self._get("visa_sub_category")  # "Single Entry"
            await self._select_by_label_or_value(
                'select[name*="subcat"], select[name*="sub_cat"]',
                sub.replace(" Entry", "").strip()
            )
            await human_delay(300, 600)

            # Port of arrival — default Dhaka
            await self._select_by_label_or_value(
                'select[name*="port"], select[id*="port"]',
                "Dhaka"
            )
            await human_delay(300, 600)

            # Email
            await self._type_into(
                'input[name*="email"], input[type="email"]',
                self._get("email"),
                clear=True
            )
            await human_delay(400, 800)

            # Re-enter email
            await self._type_into(
                'input[name*="reemail"], input[id*="reemail"], input[placeholder*="Re-enter"]',
                self._get("email"),
                clear=True
            )
            await human_delay(300, 600)

            # Passport number
            await self._type_into(
                'input[name*="passport"], input[id*="passport"]',
                self._get("passport_number"),
                clear=True
            )
            await human_delay(300, 600)

            # Date of birth
            await self._fill_date(
                'input[name*="dob"], input[name*="birth"], input[id*="dob"]',
                self._get("date_of_birth"),
                fmt="%d/%m/%Y"
            )
            await human_delay(400, 800)

            # Solve CAPTCHA if present on this page
            await self._handle_captcha()

            # Click Next
            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step1 error: %s", exc, exc_info=True)
            return False

    async def _p1_step2_personal(self) -> bool:
        """
        Personal Particulars:
        Surname, Given Names, Gender, DOB, Place of Birth,
        Religion, Visible Identification Mark,
        Educational Qualification, Nationality
        """
        try:
            await human_delay(1500, 3000)

            # Surname (last name)
            await self._type_into(
                'input[name*="surname"], input[name*="last_name"], input[id*="surname"]',
                self._get("last_name").upper()
            )
            await human_delay(300, 600)

            # Given names (first name)
            await self._type_into(
                'input[name*="given"], input[name*="first_name"], input[id*="given"]',
                self._get("first_name").upper()
            )
            await human_delay(300, 600)

            # Gender radio button
            gender = self._get("gender").capitalize()  # Male / Female
            await self._click_radio(
                f'input[type="radio"][value="{gender}"], '
                f'input[type="radio"][value="{gender.upper()}"], '
                f'input[type="radio"][value="{gender.lower()}"]'
            )
            await human_delay(300, 600)

            # Date of birth
            await self._fill_date(
                'input[name*="dob"], input[name*="birth"], input[id*="dob"]',
                self._get("date_of_birth"),
                fmt="%d/%m/%Y"
            )
            await human_delay(300, 600)

            # Place of birth → city from address
            await self._type_into(
                'input[name*="place_birth"], input[name*="placebirth"], input[id*="place"]',
                self._get("city")
            )
            await human_delay(300, 600)

            # Religion — default "Islam" for Bangladesh
            await self._select_by_label_or_value(
                'select[name*="religion"], select[id*="religion"]',
                self._pdf_data.get("religion", "Islam")
            )
            await human_delay(300, 600)

            # Visible identification mark
            await self._type_into(
                'input[name*="ident"], input[name*="mark"], textarea[name*="mark"]',
                self._pdf_data.get("identification_mark", "NIL")
            )
            await human_delay(300, 600)

            # Educational qualification — default "Graduate"
            await self._select_by_label_or_value(
                'select[name*="education"], select[name*="qual"]',
                self._pdf_data.get("education", "Graduate")
            )
            await human_delay(300, 600)

            # Nationality
            await self._select_by_label_or_value(
                'select[name*="nationality"], select[id*="nationality"]',
                "Bangladesh"
            )
            await human_delay(400, 800)

            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step2 error: %s", exc, exc_info=True)
            return False

    async def _p1_step3_passport(self) -> bool:
        """
        Passport Details:
        Passport Type, Number, Place of Issue, Date of Issue, Date of Expiry
        """
        try:
            await human_delay(1500, 3000)

            # Passport type → "Ordinary"
            await self._select_by_label_or_value(
                'select[name*="passport_type"], select[name*="type"]',
                "Ordinary"
            )
            await human_delay(300, 600)

            # Passport number
            await self._type_into(
                'input[name*="passport"], input[id*="passport"]',
                self._get("passport_number")
            )
            await human_delay(300, 600)

            # Place of issue
            await self._type_into(
                'input[name*="place_issue"], input[name*="placeissue"], input[id*="place"]',
                self._get("passport_place")
            )
            await human_delay(300, 600)

            # Date of issue
            await self._fill_date(
                'input[name*="issue_date"], input[name*="issuedate"], input[id*="issue"]',
                self._get("passport_issue"),
                fmt="%d/%m/%Y"
            )
            await human_delay(300, 600)

            # Date of expiry
            await self._fill_date(
                'input[name*="expiry_date"], input[name*="expirydate"], input[id*="expiry"]',
                self._get("passport_expiry"),
                fmt="%d/%m/%Y"
            )
            await human_delay(400, 800)

            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step3 error: %s", exc, exc_info=True)
            return False

    async def _p1_step4_address(self) -> bool:
        """
        Address & Contact Details:
        House No., Street, City/Village, State, Postal Code,
        Country, Phone, Mobile, Email
        """
        try:
            await human_delay(1500, 3000)

            # Present address
            await self._type_into(
                'input[name*="house"], input[name*="street"], textarea[name*="address"]',
                self._get("street")
            )
            await human_delay(300, 600)

            # Village / Town / City
            await self._type_into(
                'input[name*="city"], input[name*="town"], input[name*="village"]',
                self._get("city")
            )
            await human_delay(300, 600)

            # State
            await self._type_into(
                'input[name*="state"], input[name*="district"]',
                self._get("state")
            )
            await human_delay(300, 600)

            # Postal code
            await self._type_into(
                'input[name*="postal"], input[name*="zip"], input[name*="pin"]',
                self._get("postal_code")
            )
            await human_delay(300, 600)

            # Country → Bangladesh
            await self._select_by_label_or_value(
                'select[name*="country"]',
                "Bangladesh"
            )
            await human_delay(300, 600)

            # Phone / Mobile
            await self._type_into(
                'input[name*="phone"], input[name*="mobile"], input[name*="tel"]',
                self._get("phone")
            )
            await human_delay(300, 600)

            # Email
            await self._type_into(
                'input[name*="email"]',
                self._get("email")
            )
            await human_delay(400, 800)

            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step4 error: %s", exc, exc_info=True)
            return False

    async def _p1_step5_family(self) -> bool:
        """
        Family Details:
        Father's Name/Nationality, Mother's Name/Nationality,
        Marital status, Spouse name (if applicable),
        Reference in India (optional)
        """
        try:
            await human_delay(1500, 3000)

            # Father's name
            father_name = self._pdf_data.get("father_name") or getattr(self._cfg.applicant, "father_name", "YOUR_FATHER_NAME")
            await self._type_into(
                'input[name*="father"], input[id*="father"]',
                father_name
            )
            await human_delay(300, 600)

            # Father's nationality
            await self._select_by_label_or_value(
                'select[name*="father_nat"]',
                "Bangladesh"
            )
            await human_delay(300, 600)

            # Mother's name
            mother_name = self._pdf_data.get("mother_name") or getattr(self._cfg.applicant, "mother_name", "YOUR_MOTHER_NAME")
            await self._type_into(
                'input[name*="mother"], input[id*="mother"]',
                mother_name
            )
            await human_delay(300, 600)

            # Mother's nationality
            await self._select_by_label_or_value(
                'select[name*="mother_nat"]',
                "Bangladesh"
            )

            await human_delay(300, 600)

            # Marital status
            marital = self._pdf_data.get("marital_status", "Single")
            await self._select_by_label_or_value(
                'select[name*="marital"], select[id*="marital"]',
                marital
            )
            await human_delay(400, 800)

            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step5 error: %s", exc, exc_info=True)
            return False

    async def _p1_step6_visa(self) -> bool:
        """
        Visa Details:
        Visa type, No. of entries, Ports of departure/arrival,
        Duration of stay, Countries visited in last 10 years,
        Have you visited India before?
        """
        try:
            await human_delay(1500, 3000)

            # Visa type — already set in registration, may repeat
            await self._select_by_label_or_value(
                'select[name*="visa"], select[id*="visa_type"]',
                "Tourist"
            )
            await human_delay(300, 600)

            # No of entries
            await self._select_by_label_or_value(
                'select[name*="entries"], select[name*="entry"]',
                "Single"
            )
            await human_delay(300, 600)

            # Duration of stay — 30 days
            await self._type_into(
                'input[name*="duration"], input[name*="stay"]',
                "30"
            )
            await human_delay(300, 600)

            # Ports of departure → Dhaka / Hazrat Shahjalal
            await self._select_by_label_or_value(
                'select[name*="depart"], select[name*="port_depart"]',
                "Dhaka"
            )
            await human_delay(300, 600)

            # Ports of arrival in India → multiple choices, try Kolkata/Delhi
            await self._select_by_label_or_value(
                'select[name*="arrive"], select[name*="port_arrive"]',
                self._pdf_data.get("port_of_arrival_india", "Kolkata")
            )
            await human_delay(300, 600)

            # Have you visited India before? → No
            visited = self._pdf_data.get("visited_india_before", "No")
            await self._click_radio(
                f'input[type="radio"][name*="visit"][value="{visited}"]'
            )
            await human_delay(400, 800)

            await self._click_next_button()
            await human_delay(2000, 4000)
            return True

        except Exception as exc:
            logger.error("FormFiller [P1] Step6 error: %s", exc, exc_info=True)
            return False

    async def _p1_step7_submit(self) -> bool:
        """
        Final step: solve CAPTCHA, submit form, extract Web File Number.
        """
        try:
            await human_delay(1500, 3000)
            await human_scroll(self._page)

            # Solve CAPTCHA
            await self._handle_captcha()
            await human_delay(1000, 2000)

            # Click Submit / Save & Continue
            await self._click_submit_button()
            await self._page.wait_for_load_state("networkidle", timeout=30_000)
            await human_delay(2000, 4000)

            # Extract Web File Number from the confirmation page
            web_file = await self._extract_web_file_number()
            if web_file:
                self._web_file_number = web_file
                logger.info("FormFiller [P1]: Web File Number: %s", web_file)
                return True
            else:
                logger.warning("FormFiller [P1]: Could not extract Web File Number — check page.")
                # Still continue — number may be in email
                self._web_file_number = ""
                return True  # Non-fatal; user can check email

        except Exception as exc:
            logger.error("FormFiller [P1] Step7 error: %s", exc, exc_info=True)
            return False

    async def _extract_web_file_number(self) -> str:
        """Extract Web File Number / Application Number from confirmation page."""
        try:
            body = await self._page.inner_text("body")
            # Common patterns: "Web File No: XXXX", "Application No: XXXX", etc.
            patterns = [
                r"Web File No[\s.:]+([A-Z0-9/\-]+)",
                r"Application No[\s.:]+([A-Z0-9/\-]+)",
                r"File No[\s.:]+([A-Z0-9/\-]+)",
                r"Reference No[\s.:]+([A-Z0-9/\-]+)",
                r"Temporary ID[\s.:]+([A-Z0-9/\-]+)",
            ]
            for pattern in patterns:
                match = re.search(pattern, body, re.IGNORECASE)
                if match:
                    return match.group(1).strip()
        except Exception as exc:
            logger.warning("Could not extract web file number: %s", exc)
        return ""

    # ==================================================================
    # PORTAL 2: ivacbd.com — Appointment Booking
    # ==================================================================

    async def _run_portal2_appointment(self, slot=None) -> bool:
        """Book appointment on ivacbd.com using the Web File Number."""
        logger.info("FormFiller [P2]: Starting IVAC appointment booking.")
        await self._goto(IVAC_APPT_URL)
        await human_delay(2000, 4000)

        try:
            # Step 1: Enter Web File Number + DOB to look up application
            logger.info("FormFiller [P2]: Step 1 — Enter Web File Number.")
            await self._p2_step1_lookup()

            # Step 2: Select visa category and center
            logger.info("FormFiller [P2]: Step 2 — Select category & center.")
            await self._p2_step2_select_center()

            # Step 3: OTP verification (mobile number)
            logger.info("FormFiller [P2]: Step 3 — OTP verification.")
            await self._p2_step3_otp()

            # Step 4: Confirm & pay
            logger.info("FormFiller [P2]: Step 4 — Confirm & pay.")
            return await self._p2_step4_confirm()

        except Exception as exc:
            logger.error("FormFiller [P2] error: %s", exc, exc_info=True)
            return False

    async def _p2_step1_lookup(self) -> None:
        """Enter Web File Number and Date of Birth on ivacbd.com."""
        await human_delay(1000, 2000)

        # Web File Number field
        web_file_selectors = [
            'input[name*="webfile"]',
            'input[name*="web_file"]',
            'input[name*="file_no"]',
            'input[name*="fileno"]',
            'input[id*="webfile"]',
            'input[placeholder*="Web File"]',
            'input[placeholder*="File Number"]',
            'input[placeholder*="Application"]',
        ]
        wfn = self._web_file_number or self._pdf_data.get("web_file_number", "")
        for sel in web_file_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await loc.click()
                    await human_delay(200, 400)
                    await loc.fill(wfn)
                    await human_delay(300, 600)
                    break
            except Exception:
                continue

        # Date of Birth
        dob_selectors = [
            'input[name*="dob"]',
            'input[name*="birth"]',
            'input[id*="dob"]',
            'input[placeholder*="Date of Birth"]',
            'input[placeholder*="DOB"]',
        ]
        for sel in dob_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await loc.click()
                    await human_delay(200, 400)
                    await loc.fill(self._dob_formatted("%d/%m/%Y"))
                    await human_delay(300, 600)
                    break
            except Exception:
                continue

        await self._click_next_button()
        await human_delay(2000, 4000)

    async def _p2_step2_select_center(self) -> None:
        """Select visa center (Dhaka), category (Tourist), number of applicants."""
        await human_delay(1000, 2000)

        # Visa center dropdown
        await self._select_by_label_or_value(
            'select[name*="center"], select[name*="ivac"], select[id*="center"]',
            self._get("visa_center")  # "Dhaka"
        )
        await human_delay(400, 800)

        # Visa category
        await self._select_by_label_or_value(
            'select[name*="category"], select[name*="visa_cat"]',
            self._get("visa_category")  # "Tourist Visa"
        )
        await human_delay(400, 800)

        # Number of applicants
        await self._select_by_label_or_value(
            'select[name*="applicants"], select[name*="num_app"], select[name*="quantity"]',
            self._get("num_applicants")  # "1"
        )
        await human_delay(400, 800)

        await self._click_next_button()
        await human_delay(2000, 4000)

    async def _p2_step3_otp(self) -> None:
        """Handle OTP verification via mobile (sent by IVAC)."""
        # Wait for OTP field to appear
        otp_selectors = [
            'input[name*="otp"]',
            'input[id*="otp"]',
            'input[placeholder*="OTP"]',
            'input[placeholder*="Verification"]',
            'input[placeholder*="Code"]',
            'input[name*="code"]',
        ]
        otp_field_sel = None
        for sel in otp_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    otp_field_sel = sel
                    break
            except Exception:
                continue

        if not otp_field_sel:
            logger.info("FormFiller [P2]: No OTP field found — skipping OTP step.")
            return

        logger.info("FormFiller [P2]: OTP field detected — reading from email.")
        try:
            from handlers.otp_reader import OTPReader
            reader = OTPReader(self._env)
            otp = await reader.wait_for_otp(timeout_seconds=120, poll_interval=5)
            if otp:
                loc = self._page.locator(otp_field_sel).first
                await loc.click()
                await human_delay(200, 500)
                await loc.fill(otp)
                await human_delay(500, 1000)
                await self._click_next_button()
                await human_delay(2000, 4000)
            else:
                logger.error("FormFiller [P2]: OTP timed out.")
        except Exception as exc:
            logger.error("FormFiller [P2] OTP error: %s", exc)

    async def _p2_step4_confirm(self) -> bool:
        """Confirm appointment and handle payment."""
        await human_delay(1500, 3000)
        await human_scroll(self._page)

        # Click confirm / pay button
        confirm_selectors = [
            'button:has-text("Confirm")',
            'button:has-text("Pay")',
            'button:has-text("Proceed to Pay")',
            'button:has-text("Submit")',
            'a:has-text("Confirm")',
            'input[type="submit"]',
        ]
        for sel in confirm_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await human_move(self._page, 600, 500)
                    await loc.click()
                    await self._page.wait_for_load_state("networkidle", timeout=30_000)
                    await human_delay(2000, 4000)
                    break
            except Exception:
                continue

        # Verify success
        url  = self._page.url.lower()
        body = ""
        try:
            body = (await self._page.inner_text("body")).lower()
        except Exception:
            pass

        success_signals = ["confirm", "success", "booking", "reference", "receipt", "invoice", "payment"]
        if any(sig in url for sig in success_signals) or any(sig in body for sig in success_signals):
            logger.info("FormFiller [P2]: Appointment confirmed! URL: %s", self._page.url)
            return True

        logger.warning("FormFiller [P2]: Could not verify appointment confirmation. URL: %s", self._page.url)
        return False

    # ==================================================================
    # Low-level field helpers
    # ==================================================================

    async def _goto(self, url: str) -> None:
        """Navigate with error handling."""
        try:
            await self._page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        except PlaywrightTimeoutError:
            logger.warning("FormFiller: goto timeout for %s — continuing anyway.", url)

    async def _type_into(self, selector: str, text: str, clear: bool = True) -> None:
        """Type text into the first visible matching element."""
        if not text:
            return
        try:
            loc = self._page.locator(selector).first
            await loc.wait_for(state="visible", timeout=6_000)
            await loc.click()
            await human_delay(150, 350)
            if clear:
                await loc.fill("")
            await human_type(loc, text)
        except Exception as exc:
            logger.debug("_type_into skipped [%s]: %s", selector[:50], exc)

    async def _select_by_label_or_value(self, selector: str, value: str) -> None:
        """Select a dropdown option by label text or value attribute."""
        if not value:
            return
        try:
            loc = self._page.locator(selector).first
            await loc.wait_for(state="visible", timeout=6_000)
            try:
                await loc.select_option(label=value)
            except Exception:
                try:
                    await loc.select_option(value=value)
                except Exception:
                    # Try partial label match via JS
                    await self._page.evaluate(
                        """([sel, val]) => {
                            const el = document.querySelector(sel);
                            if (!el) return;
                            const opts = Array.from(el.options);
                            const opt = opts.find(o =>
                                o.text.toLowerCase().includes(val.toLowerCase()) ||
                                o.value.toLowerCase().includes(val.toLowerCase())
                            );
                            if (opt) el.value = opt.value;
                        }""",
                        [selector.split(",")[0].strip(), value]
                    )
            await human_delay(200, 500)
        except Exception as exc:
            logger.debug("_select_by_label_or_value skipped [%s]: %s", selector[:50], exc)

    async def _click_radio(self, selector: str) -> None:
        """Click a radio button."""
        try:
            loc = self._page.locator(selector).first
            if await loc.count() > 0 and await loc.is_visible():
                await loc.click()
                await human_delay(200, 500)
        except Exception as exc:
            logger.debug("_click_radio skipped [%s]: %s", selector[:50], exc)

    async def _fill_date(self, selector: str, date_str: str, fmt: str = "%d/%m/%Y") -> None:
        """Fill a date input in the specified format."""
        if not date_str:
            return
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            formatted = dt.strftime(fmt)
        except ValueError:
            formatted = date_str
        await self._type_into(selector, formatted)

    async def _click_next_button(self) -> None:
        """Click the Next / Continue / Save button on current step."""
        next_selectors = [
            'button:has-text("Next")',
            'input[type="submit"][value*="Next"]',
            'button:has-text("Continue")',
            'button:has-text("Proceed")',
            'button:has-text("Save")',
            'a.btn:has-text("Next")',
            'input[type="button"][value*="Next"]',
        ]
        for sel in next_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await human_move(self._page, 600, 500)
                    await human_delay(300, 600)
                    await loc.click()
                    await self._page.wait_for_load_state("domcontentloaded", timeout=20_000)
                    return
            except Exception:
                continue
        logger.warning("FormFiller: No Next/Continue button found on this step.")

    async def _click_submit_button(self) -> None:
        """Click the final Submit button."""
        submit_selectors = [
            'button[type="submit"]',
            'input[type="submit"]',
            'button:has-text("Submit")',
            'button:has-text("Confirm")',
            'button:has-text("Book")',
        ]
        for sel in submit_selectors:
            try:
                loc = self._page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await human_move(self._page, 600, 500)
                    await human_delay(300, 600)
                    await loc.click()
                    return
            except Exception:
                continue

    async def _handle_captcha(self) -> None:
        """Solve any CAPTCHA on the current page."""
        try:
            from bypass.captcha_solver import CaptchaSolver
            solver = CaptchaSolver(self._cfg, self._env)
            token = await solver.solve(self._page)
            if token:
                logger.info("FormFiller: CAPTCHA solved.")
        except Exception as exc:
            logger.warning("FormFiller: CAPTCHA handler error: %s", exc)

    async def _screenshot(self, directory: Path, name: str) -> None:
        """Take a screenshot and save it."""
        try:
            path = directory / f"{name}.png"
            await self._page.screenshot(path=str(path), full_page=True)
            logger.info("Screenshot saved: %s", path)
        except Exception as exc:
            logger.warning("Screenshot failed: %s", exc)
