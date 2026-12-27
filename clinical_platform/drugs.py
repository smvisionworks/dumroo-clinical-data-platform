"""Turn RxNorm product descriptions into generic ingredient names."""
import re

from .reference import BRANDS, KEEP_WHOLE, SALTS

SEPARATOR = " / "
_PACKAGE = re.compile(r"^(nda\d+|abuse-deterrent|[\d.]+\s*(hr|ml|actuat))\s+")
_STRENGTH = re.compile(r"\s+[\d.]+\s*(mg|mcg|ug|g|unt|meq|ml)\b.*$")
_FORM = re.compile(r"\s+(transdermal|oral|topical|injectable|injection|chewable)\b.*$")


def _ingredient(text: str) -> str:
    text = text.strip()
    while _PACKAGE.match(text):
        text = _PACKAGE.sub("", text, count=1)
    text = _FORM.sub("", _STRENGTH.sub("", text)).strip()
    if text in KEEP_WHOLE:
        return text
    words = text.split()
    while len(words) > 1 and words[-1] in SALTS:
        words.pop()
    return " ".join(words)


def generic_name(description: str) -> str:
    """'24 HR Metformin hydrochloride 500 MG ... Tablet' -> 'metformin'."""
    text = re.sub(r"\s+", " ", description.lower()).strip()
    for brand, generic in BRANDS.items():
        if re.search(rf"\b{re.escape(brand)}\b", text):
            return generic
    text = re.sub(r"\[.*?\]|\(.*?\)", "", text)
    # Split "a / b" and "a/b", but not the slash inside "mg/ml".
    parts = re.split(r"\s+/\s+|(?<=[a-z]{5})/(?=[a-z]{5})", text)
    return SEPARATOR.join(sorted({p for p in map(_ingredient, parts) if p})) or text
