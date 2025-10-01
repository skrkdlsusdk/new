# server/redac_rules_xml.py
import re

# 모든 XML 레닥션 모듈이 공유하는 기본 마스크 문자
DEFAULT_MASK = "*"

# validators
try:
    from .validators_xml import (
        is_valid_rrn,
        is_valid_fgn,
        is_valid_phone_mobile,
        is_valid_phone_city,
        is_valid_email,
        is_valid_card,
        is_valid_driver_license,
    )
except ImportError:
    from validators_xml import (
        is_valid_rrn,
        is_valid_fgn,
        is_valid_phone_mobile,
        is_valid_phone_city,
        is_valid_email,
        is_valid_card,
        is_valid_driver_license,
    )

# --- 정규식(경계 \b 사용) ---

RRN_RE = re.compile(
    r"\b(?:\d{2}(?:0[1-9]|1[0-2])"
    r"(?:0[1-9]|[12]\d|3[01]))-?[1234]\d{6}\b"
)

FGN_RE = re.compile(
    r"\b(?:\d{2}(?:0[1-9]|1[0-2])"
    r"(?:0[1-9]|[12]\d|3[01]))-?[5678]\d{6}\b"
)

# 카드: 16자리 4-4-4-4 또는 AMEX 15자리 4-6-5 (하이픈/공백 옵션)
CARD_RE = re.compile(
    r"\b(?:(?:\d{4}[- ]?){3}\d{4}|3[47]\d{2}[- ]?\d{6}[- ]?\d{5})\b"
)

EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b"
)

MOBILE_RE = re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b")

CITY_RE = re.compile(r"\b(?:02|0(?:3[1-3]|4[1-4]|5[1-5]|6[1-4]))-?\d{3,4}-?\d{4}\b")

PASSPORT_RE = re.compile(
    r"\b(?:[MSRODG]\d{8}|[MSRODG]\d{3}[A-Z]\d{4})\b"
)

DRIVER_RE = re.compile(r"\b\d{2}-?\d{2}-?\d{6}-?\d{2}\b")

# --- dict 규격의 RULES (표준) ---
RULES = {
    "rrn":            {"regex": RRN_RE,      "validator": is_valid_rrn},
    "fgn":            {"regex": FGN_RE,      "validator": is_valid_fgn},
    "email":          {"regex": EMAIL_RE,    "validator": is_valid_email},
    "phone_mobile":   {"regex": MOBILE_RE,   "validator": is_valid_phone_mobile},
    "phone_city":     {"regex": CITY_RE,     "validator": is_valid_phone_city},
    "card":           {"regex": CARD_RE,     "validator": is_valid_card},
    "passport":       {"regex": PASSPORT_RE, "validator": (lambda v, _=None: True)},
    "driver_license": {"regex": DRIVER_RE,   "validator": is_valid_driver_license},
}

# (선택) 프런트 노출용
PRESET_PATTERNS = [
    {
        "name": name,
        "regex": rule["regex"].pattern,
        "case_sensitive": False,
        "whole_word": False,
    }
    for name, rule in RULES.items()
]
