"""CAPTCHA solver using Tesseract OCR for EPU portal security code images."""

import hashlib
import io
import logging

import pytesseract
from PIL import Image, ImageFilter

logger = logging.getLogger(__name__)

# Tesseract config: single line, alphanumeric
_TESSERACT_CONFIG = "--psm 7 -c tessedit_char_whitelist=0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def solve_captcha(image_bytes: bytes) -> str:
    """Extract text from CAPTCHA image using Tesseract OCR.

    Tries multiple preprocessing approaches to maximize accuracy.
    """
    image = Image.open(io.BytesIO(image_bytes))

    # Try multiple preprocessing strategies
    strategies = [
        lambda img: img.convert("L"),                                    # Simple grayscale
        lambda img: img.convert("L").point(lambda x: 0 if x < 128 else 255),  # Threshold
        lambda img: img.convert("L").filter(ImageFilter.SHARPEN),        # Sharpen
        lambda img: img.convert("L").resize((img.width * 2, img.height * 2), Image.LANCZOS),  # Upscale
    ]

    results = set()
    for strategy in strategies:
        try:
            processed = strategy(image)
            text = pytesseract.image_to_string(processed, config=_TESSERACT_CONFIG).strip()
            if text:
                results.add(text)
        except Exception:
            continue

    logger.debug("CAPTCHA OCR candidates: %s", results)
    return results  # Return all candidates for MD5 matching


def verify_captcha_md5(ocr_results: set | str, expected_md5: str) -> str | None:
    """Try all OCR candidates against the expected MD5 hash.

    Returns the matching text, or None if no match.
    """
    if isinstance(ocr_results, str):
        ocr_results = {ocr_results}

    for text in ocr_results:
        if hashlib.md5(text.encode("utf-8")).hexdigest() == expected_md5:
            return text

        # Also try lowercase/uppercase variants
        for variant in [text.lower(), text.upper()]:
            if hashlib.md5(variant.encode("utf-8")).hexdigest() == expected_md5:
                return variant

    return None
