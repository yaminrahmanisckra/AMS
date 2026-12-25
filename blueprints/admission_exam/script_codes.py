"""Random answer-script codes with a check character.

A code is 6 random characters plus 1 check character from an alphabet with no
0/O, 1/I/L or U, so a code read off paper is not misread. The check character
uses the Luhn mod N algorithm: it catches every single-character typo and
almost every swap of two neighbouring characters.
"""
import re
import secrets

ALPHABET = '23456789ABCDEFGHJKMNPQRSTVWXYZ'
BODY_LENGTH = 6
CODE_LENGTH = BODY_LENGTH + 1
_INDEX = {ch: i for i, ch in enumerate(ALPHABET)}


def _check_char(body):
    n = len(ALPHABET)
    factor = 2
    total = 0
    for ch in reversed(body):
        addend = factor * _INDEX[ch]
        factor = 1 if factor == 2 else 2
        total += addend // n + addend % n
    return ALPHABET[(n - total % n) % n]


def new_code():
    body = ''.join(secrets.choice(ALPHABET) for _ in range(BODY_LENGTH))
    return body + _check_char(body)


def normalize_code(raw):
    """Uppercase and drop spaces/dashes; None when it is not a valid code."""
    text = re.sub(r'[\s\-]', '', str(raw or '')).upper()
    if len(text) != CODE_LENGTH or any(ch not in _INDEX for ch in text):
        return None
    if _check_char(text[:BODY_LENGTH]) != text[BODY_LENGTH]:
        return None
    return text


def display_code(code):
    """Readable form printed on the cover, e.g. K7M4-QXZ."""
    return f'{code[:4]}-{code[4:]}' if code and len(code) == CODE_LENGTH else (code or '')
