"""Check literal numeric and text evidence without changing powers, signs or units."""
from __future__ import annotations

import re
import unicodedata


PUNCTUATION = str.maketrans({'：': ':', '，': ',', '（': '(', '）': ')', '；': ';'})


def canonical(value: str) -> str:
    # Compatibility normalization of *only* Roman numeral glyphs. Global NFKC
    # destroys significant distinctions such as m² / m³ and formula powers.
    return ''.join(unicodedata.normalize('NFKC', c) if 'ROMAN NUMERAL' in unicodedata.name(c, '') else c
                   for c in unicodedata.normalize('NFC', value))


def normalized(value: str) -> str:
    # NFKC would collapse superscript units; preserve m² versus m³.
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", value))


def literal_supported(value: str, quote: str, *, unit: bool = False) -> bool:
    """Literal support with token boundaries: 4.5 != 4.51, m != mm or m².

    This is a generic lexical guard, not a unit conversion or semantic judge.
    """
    value = normalized(canonical(value).translate(PUNCTUATION))
    quote = canonical(quote).translate(PUNCTUATION)
    if not value:
        return True
    word_boundary = (value[0].isascii() and value[0].isalpha()) or (value[-1].isascii() and value[-1].isalpha())
    # Keep word separators for identifiers/Roman numerals. Removing spaces
    # would make the preceding word look like an identifier prefix.
    # A scalar must match one intact numeric token. Removing whitespace from
    # `1.25\t0.75` invents `1.250.75`, falsely rejecting both real cells (and
    # `1\t2` could otherwise certify a fabricated 12). Keep scalar separators.
    scalar=bool(re.fullmatch(r"[+−-]?\d+(?:\.\d+)?",value))
    if not unit and not word_boundary and not scalar:quote=normalized(quote)
    pattern = r"\s*".join(re.escape(c) for c in value) if unit or word_boundary else re.escape(value)
    for match in re.finditer(pattern, quote):
        before = quote[match.start() - 1] if match.start() else ""
        after = quote[match.end()] if match.end() < len(quote) else ""
        if unit:
            def unit_part(char):
                return bool(char) and ((char.isascii() and char.isalpha()) or char.isdigit() or char in "/^⁻⁺")
            # A numeric value directly before a unit is expected. Prefix letters
            # and following powers/compound units change the unit's meaning.
            if (before and before.isascii() and before.isalpha()) or before in ("/", "^") or unit_part(after):
                continue
            following = quote[match.end():].lstrip()
            if following.startswith(("/", "^", "⁻", "⁺")):
                continue
        else:
            if scalar and value[0].isdigit() and re.search(r"[−-]\s*$",quote[:match.start()]):
                continue
            if value[0].isascii() and value[0].isalpha() and before and before.isascii() and before.isalnum():
                continue
            if value[-1].isascii() and value[-1].isalpha() and after and after.isascii() and after.isalnum():
                continue
            if value[0].isdigit() and before and (before.isdigit() or before in ".−-"):
                continue
            if value[-1].isdigit() and after and (after.isdigit() or (after == "." and match.end() + 1 < len(quote)
                                                                                    and quote[match.end() + 1].isdigit())):
                continue
        return True
    return False


_UNITS = {'平方厘米':'cm^2','立方厘米':'cm^3','平方毫米':'mm^2','立方毫米':'mm^3',
          '平方千米':'km^2','平方米':'m^2','立方米':'m^3','平方分米':'dm^2',
          '千米':'km','厘米':'cm','毫米':'mm','分米':'dm','微米':'μm','米':'m',
          '千克':'kg','毫克':'mg','克':'g','毫升':'mL','升':'L'}
_UNIT_PATTERN = re.compile('|'.join(sorted(_UNITS, key=len, reverse=True)))


def presentation(value):
    """Normalize width only. Formula powers, subscripts and signs stay distinct."""
    return ''.join(chr(ord(c)-0xFEE0) if '\uff01' <= c <= '\uff5e' else
                   ' ' if c == '\u3000' else c for c in str(value))


def canonical_units(value):
    value = unicodedata.normalize('NFC', presentation(value))
    value = _UNIT_PATTERN.sub(lambda m:_UNITS[m[0]], value)
    value=value.replace('²','^2').replace('³','^3')
    return re.sub(r'(?<![A-Za-z])(km|cm|mm|dm|m)([23])(?![A-Za-z0-9])',r'\1^\2',value)


def unit_supported(value, quotes):
    return any(literal_supported(value,q,unit=True) or
               literal_supported(canonical_units(value),canonical_units(q),unit=True) for q in quotes)
