"""Fuerza de una frase: qué hay en juego, no solo cuánto se habla."""

from __future__ import annotations

import re

#: Vocabulario de combate, amenaza, sacrificio y revelación.
STRONG_WORDS = re.compile(
    r"\b(?:mat|muer|mor[ií]|mur|poder|pele|luch|atac|ataque|destru|venc|derrot|gan(?:ar|as|aré)|reviv|"
    r"viv[oa]|salv|elimin|desaparec|acab(?:ar|es|aré|en)|venganza|guerrer|fuerte|monstruo|transform|invadir|"
    r"deseo|imposible|jamás|nunca|suéltame|huye|detente|herman|hijo|padre|verdad|secreto|perdón|traici|basura|"
    r"kill|die|dead|fight|power|destroy|save|strong|never|impossible|brother|father|betray)",
    re.IGNORECASE,
)


def phrase_strength(text: str) -> float:
    """0-1: exclamaciones, vocabulario de lo que está en juego y nombres."""
    text = text.strip()
    if not text:
        return 0.0
    value = 0.25 * min(2, len(STRONG_WORDS.findall(text)))
    value += 0.2 * ("!" in text) + 0.12 * ("?" in text)
    # Un nombre propio en mitad de frase sitúa al espectador.
    value += 0.15 * bool(re.search(r"[a-záéíóúñ,] [A-ZÁÉÍÓÚÑ]", text))
    # Una interjección suelta («¡Ah!») no cuenta una historia.
    if len(text.split()) < 3:
        value *= 0.5
    return min(1.0, value)
