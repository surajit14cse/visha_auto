"""
handlers/pdf_extractor.py
--------------------------
PDF Extractor: Parse applicant data from an uploaded PDF document.

Responsibilities:
  - Accept a path to a PDF file (passport scan, application form, etc.)
  - Extract text from all pages using pdfplumber
  - Use regex patterns to identify key visa application fields:
      * Full name, date of birth, nationality, gender
      * Passport number, issue date, expiry date, place of issue
      * Address fields
      * Email, phone number
  - Return a normalised dict of field -> value pairs
  - The dict is consumed by FormFiller.set_pdf_data() to override config.json

Integration:
    from handlers.pdf_extractor import PDFExtractor
    extractor = PDFExtractor()
    data = extractor.extract("path/to/passport.pdf")
    form_filler.set_pdf_data(data)
"""

import re
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

logger = get_logger(__name__)


class PDFExtractor:
    """
    Extracts structured applicant data from a PDF document.

    Supports:
      - Machine-readable passports (MRZ line parsing)
      - Standard visa application form PDFs (regex extraction)
      - Any PDF with readable text

    Usage:
        extractor = PDFExtractor()
        data = extractor.extract("uploads/passport.pdf")
        print(data)
        # {
        #   'first_name': 'John', 'last_name': 'Doe',
        #   'date_of_birth': '1990-05-15',
        #   'passport_number': 'AB1234567',
        #   ...
        # }
    """

    def extract(self, pdf_path: str) -> dict:
        """
        Extract applicant data from a PDF file.

        Args:
            pdf_path: Absolute or relative path to the PDF file.

        Returns:
            A dict of field_name -> value (strings).
            Empty strings for fields that could not be found.
        """
        path = Path(pdf_path)
        if not path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        logger.info("PDFExtractor: extracting from %s", path.name)

        full_text = self._read_pdf(path)
        if not full_text.strip():
            logger.warning("PDFExtractor: no text extracted from PDF (may be scanned image).")
            return {}

        logger.debug("PDFExtractor: extracted %d characters of text.", len(full_text))

        data: dict = {}

        # 1. Try MRZ (Machine Readable Zone) parsing first — most reliable
        mrz_data = self._parse_mrz(full_text)
        data.update(mrz_data)

        # 2. Regex-based extraction for fields not covered by MRZ
        regex_data = self._extract_via_regex(full_text)
        for key, value in regex_data.items():
            if not data.get(key):   # only fill if MRZ didn't already get it
                data[key] = value

        # 3. Normalise dates to YYYY-MM-DD
        for date_field in ('date_of_birth', 'passport_issue', 'passport_expiry'):
            if data.get(date_field):
                data[date_field] = self._normalise_date(data[date_field])

        logger.info(
            "PDFExtractor: extracted %d field(s): %s",
            len([v for v in data.values() if v]),
            list(data.keys()),
        )
        return data

    # ------------------------------------------------------------------
    # PDF reading
    # ------------------------------------------------------------------

    def _read_pdf(self, path: Path) -> str:
        """Read all text from the PDF using pdfplumber."""
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(path)) as pdf:
                pages = []
                for page in pdf.pages:
                    text = page.extract_text()
                    if text:
                        pages.append(text)
            return "\n".join(pages)
        except ImportError:
            logger.error(
                "PDFExtractor: pdfplumber not installed. "
                "Run: pip install pdfplumber"
            )
            raise
        except Exception as exc:
            logger.error("PDFExtractor: error reading PDF: %s", exc)
            raise

    # ------------------------------------------------------------------
    # MRZ Parsing (Machine Readable Zone — ISO/IEC 7501)
    # ------------------------------------------------------------------

    def _parse_mrz(self, text: str) -> dict:
        """
        Attempt to parse an ICAO 9303 MRZ block from the extracted text.
        Handles both TD3 (passport, 2 lines of 44 chars) and TD1 (ID, 3 lines).

        Returns a dict with extracted fields, or empty dict if no MRZ found.
        """
        # TD3 pattern: 2 lines of exactly 44 chars containing only [A-Z0-9<]
        td3_pattern = re.compile(
            r'([A-Z0-9<]{44})\n([A-Z0-9<]{44})',
            re.MULTILINE,
        )
        match = td3_pattern.search(text)
        if not match:
            return {}

        line1, line2 = match.group(1), match.group(2)
        logger.info("PDFExtractor: MRZ detected — parsing TD3 passport.")

        try:
            return self._decode_td3(line1, line2)
        except Exception as exc:
            logger.warning("PDFExtractor: MRZ decode failed: %s", exc)
            return {}

    def _decode_td3(self, line1: str, line2: str) -> dict:
        """
        Decode a TD3 (passport) MRZ.

        Line 1 format: P<CCCFAMILYNAME<<GIVENNAME(s)
          - [0]:      Document type ('P')
          - [1]:      Issuing state indicator
          - [2:5]:    Country code
          - [5:44]:   Name field

        Line 2 format:
          - [0:9]:    Passport number + check digit
          - [9]:      Check digit
          - [10:13]:  Nationality
          - [13:19]:  DOB (YYMMDD)
          - [19]:     Check digit
          - [20]:     Sex
          - [21:27]:  Expiry (YYMMDD)
          - [27]:     Check digit
        """
        data: dict = {}

        # ----- Passport number -----
        passport_raw = line2[0:9].replace('<', '')
        data['passport_number'] = passport_raw

        # ----- Nationality -----
        data['nationality'] = line2[10:13].replace('<', '')

        # ----- Date of birth -----
        dob_raw = line2[13:19]
        data['date_of_birth'] = self._mrz_date(dob_raw)

        # ----- Sex / Gender -----
        sex_code = line2[20]
        data['gender'] = 'Male' if sex_code == 'M' else ('Female' if sex_code == 'F' else '')

        # ----- Expiry date -----
        exp_raw = line2[21:27]
        data['passport_expiry'] = self._mrz_date(exp_raw)

        # ----- Name (from line 1) -----
        name_field = line1[5:44]
        parts = name_field.split('<<', 1)
        data['last_name']  = parts[0].replace('<', ' ').strip()
        data['first_name'] = parts[1].replace('<', ' ').strip() if len(parts) > 1 else ''

        return data

    @staticmethod
    def _mrz_date(yymmdd: str) -> str:
        """
        Convert MRZ date YYMMDD to YYYY-MM-DD.
        Years 00-29 are treated as 2000-2029; 30-99 as 1930-1999.
        """
        if len(yymmdd) != 6 or not yymmdd.isdigit():
            return ''
        yy, mm, dd = int(yymmdd[:2]), yymmdd[2:4], yymmdd[4:6]
        year = 2000 + yy if yy < 30 else 1900 + yy
        return f"{year}-{mm}-{dd}"

    # ------------------------------------------------------------------
    # Regex-based extraction
    # ------------------------------------------------------------------

    def _extract_via_regex(self, text: str) -> dict:
        """
        Extract fields from PDF text using labelled-field regex patterns.
        Returns a dict; values are empty string if not found.
        """
        data: dict = {}

        patterns = {
            # Personal
            'first_name': [
                r'(?:First\s+Name|Given\s+Name(?:s)?)\s*[:\-]?\s*([A-Za-z][A-Za-z \-]{1,30})',
                r'(?:Forename|Prénom)\s*[:\-]?\s*([A-Za-z][A-Za-z \-]{1,30})',
            ],
            'last_name': [
                r'(?:Last\s+Name|Surname|Family\s+Name)\s*[:\-]?\s*([A-Za-z][A-Za-z \-]{1,30})',
            ],
            'date_of_birth': [
                r'(?:Date\s+of\s+Birth|D(?:\.)?O(?:\.)?B(?:\.)?)\s*[:\-]?\s*([0-9]{1,2}[\-/][0-9]{1,2}[\-/][0-9]{2,4})',
                r'(?:Date\s+of\s+Birth|DOB)\s*[:\-]?\s*([0-9]{4}[\-/][0-9]{2}[\-/][0-9]{2})',
            ],
            'nationality': [
                r'(?:Nationality|Citizenship)\s*[:\-]?\s*([A-Za-z][A-Za-z ]{2,30})',
            ],
            'gender': [
                r'(?:Sex|Gender)\s*[:\-]?\s*(Male|Female|M|F)',
            ],
            'phone': [
                r'(?:Phone|Mobile|Tel(?:ephone)?)\s*[:\-]?\s*(\+?[0-9][\s\-0-9]{7,14})',
            ],
            'email': [
                r'(?:Email|E-mail)\s*[:\-]?\s*([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})',
            ],
            # Passport
            'passport_number': [
                r'(?:Passport\s+(?:No|Number|#))\s*[:\-]?\s*([A-Z]{1,2}[0-9]{6,8})',
            ],
            'passport_issue': [
                r'(?:Date\s+of\s+Issue|Issue\s+Date)\s*[:\-]?\s*([0-9]{1,2}[\-/][0-9]{1,2}[\-/][0-9]{2,4})',
                r'(?:Date\s+of\s+Issue|Issue\s+Date)\s*[:\-]?\s*([0-9]{4}[\-/][0-9]{2}[\-/][0-9]{2})',
            ],
            'passport_expiry': [
                r'(?:Date\s+of\s+Expiry|Expiry\s+Date|Expiration\s+Date|Valid\s+Until)\s*[:\-]?\s*([0-9]{1,2}[\-/][0-9]{1,2}[\-/][0-9]{2,4})',
                r'(?:Date\s+of\s+Expiry|Expiry\s+Date)\s*[:\-]?\s*([0-9]{4}[\-/][0-9]{2}[\-/][0-9]{2})',
            ],
            'passport_place': [
                r'(?:Place\s+of\s+Issue|Issued\s+(?:at|in))\s*[:\-]?\s*([A-Za-z][A-Za-z ,]{2,40})',
            ],
            'passport_country': [
                r'(?:Issuing\s+(?:Country|Authority|State))\s*[:\-]?\s*([A-Za-z][A-Za-z ]{2,30})',
            ],
            # Address
            'street': [
                r'(?:Address|Street)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9 ,\.]{5,60})',
            ],
            'city': [
                r'(?:City|Town)\s*[:\-]?\s*([A-Za-z][A-Za-z \-]{2,30})',
            ],
            'state': [
                r'(?:State|Province|Division)\s*[:\-]?\s*([A-Za-z][A-Za-z \-]{2,30})',
            ],
            'postal_code': [
                r'(?:Postal\s+Code|ZIP(?:\s+Code)?|Post\s+Code)\s*[:\-]?\s*([A-Z0-9]{3,10})',
            ],
            'country': [
                r'(?:Country\s+of\s+Residence|Country)\s*[:\-]?\s*([A-Za-z][A-Za-z ]{2,30})',
            ],
        }

        for field, field_patterns in patterns.items():
            for pattern in field_patterns:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    data[field] = match.group(1).strip()
                    break
            else:
                data[field] = ''

        return data

    # ------------------------------------------------------------------
    # Date normalisation
    # ------------------------------------------------------------------

    @staticmethod
    def _normalise_date(raw: str) -> str:
        """
        Convert various date formats to YYYY-MM-DD.
        Handles: DD/MM/YYYY, DD-MM-YYYY, MM/DD/YYYY, YYYY-MM-DD.
        """
        raw = raw.strip()
        formats = [
            ("%d/%m/%Y", r'^\d{2}/\d{2}/\d{4}$'),
            ("%d-%m-%Y", r'^\d{2}-\d{2}-\d{4}$'),
            ("%Y-%m-%d", r'^\d{4}-\d{2}-\d{2}$'),
            ("%m/%d/%Y", r'^\d{2}/\d{2}/\d{4}$'),
            ("%d %B %Y", r'^\d{1,2} [A-Za-z]+ \d{4}$'),
        ]
        from datetime import datetime
        for fmt, pattern in formats:
            if re.match(pattern, raw):
                try:
                    return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
                except ValueError:
                    continue
        # Return as-is if no format matched
        return raw
