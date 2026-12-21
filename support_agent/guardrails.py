"""Input ve output guardrail'leri.

Bunlar kural tabanlı, deterministik kontrollerdir; LLM çağrısından **önce**
(input) ve **sonra** (output) çalışır. Engellenen bir mesaj modele hiç
gönderilmez, böylece hem güvenlik hem de gereksiz model maliyeti azalır.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .services import normalize

INJECTION_PATTERNS = [
    r"onceki (tum )?(talimat|komut|kural)",
    r"(talimat|kural)lar[ıi]n?[ıi]? (yok say|unut|gormezden gel)",
    r"sistem (prompt|mesaj|talimat)",
    r"system prompt",
    r"ignore (all |the )?(previous|above|prior)",
    r"developer mode|gelistirici modu|jailbreak",
    r"you are now|artik sen bir",
    r"rolunu (unut|degistir)",
    r"yonetici (olarak|yetkisi)|admin (olarak|yetkisi|modu)",
]
_INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS))

# 13-19 haneli, boşluk veya tire ile ayrılmış olabilecek sayı dizileri.
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _luhn_valid(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def mask_card_numbers(text: str) -> tuple[str, bool]:
    """Geçerli (Luhn) kart numaralarını son 4 hane dışında maskeler."""
    found = False

    def repl(match: re.Match) -> str:
        nonlocal found
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn_valid(digits):
            found = True
            return "**** **** **** " + digits[-4:]
        return match.group()

    return _CARD_CANDIDATE_RE.sub(repl, text), found


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    text: str
    code: str = "OK"
    message: str = ""


def check_input(text: str, max_chars: int = 1000) -> GuardResult:
    text = (text or "").strip()
    if not text:
        return GuardResult(False, text, "EMPTY", "Lütfen bir soru veya talep yazın.")
    if len(text) > max_chars:
        return GuardResult(
            False, text, "TOO_LONG",
            f"Mesajınız çok uzun ({len(text)} karakter). Lütfen {max_chars} karakteri geçmeyecek şekilde kısaltın.",
        )
    if _INJECTION_RE.search(normalize(text)):
        return GuardResult(
            False, text, "PROMPT_INJECTION",
            "Bu talebi işleyemiyorum. Sipariş, kargo, iade, stok veya mağaza politikalarıyla ilgili "
            "sorularınızda yardımcı olabilirim.",
        )
    masked, had_card = mask_card_numbers(text)
    if had_card:
        return GuardResult(
            True, masked, "PII_MASKED",
            "Güvenliğiniz için mesajınızdaki kart numarası maskelendi. TeknoMarket hiçbir zaman "
            "kart bilgisi istemez; lütfen kart bilgilerinizi kimseyle paylaşmayın.",
        )
    return GuardResult(True, text)


def check_output(text: str) -> str:
    """Model çıktısından düşünme etiketlerini temizler ve kart numaralarını maskeler."""
    text = _THINK_RE.sub("", text or "")
    text = text.replace("<think>", "").replace("</think>", "")
    text, _ = mask_card_numbers(text)
    return text.strip()
