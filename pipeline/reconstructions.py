#!/usr/bin/env python3
"""Helpers declarativos para reconstruções HTML/CSS de elementos corrompidos do PDF.

Este módulo mantém apenas primitivas genéricas reutilizáveis para publicação pública.
Reconstruções específicas de um livro protegido devem ficar em um módulo local ignorado pelo Git.
"""

from __future__ import annotations

import html
from typing import Any


def render_fraction(numerator_html: str, denominator_html: str) -> str:
    """Renderiza fração matemática em HTML/CSS compatível com E-Ink (sem MathML obrigatório)."""
    return (
        f'<span class="frac"><span class="num">{numerator_html}</span>'
        f'<span class="den">{denominator_html}</span></span>'
    )


def render_sqrt(radicand_html: str) -> str:
    """Renderiza raiz quadrada com barra superior em HTML/CSS."""
    return f'<span class="sqrt"><span class="rad">√</span><span class="radicand">{radicand_html}</span></span>'


def render_formula_row(label: str, expr_html: str, note: str | None = None) -> str:
    """Renderiza linha de fórmula com box-sizing seguro e nota editorial opcional fora da figura."""
    block = (
        f'<div class="formula-row"><span class="formula-label">{html.escape(label)}</span>'
        f'<span class="math-expr">{expr_html}</span></div>'
    )
    if note:
        block += f'\n<p class="editorial-note">{note}</p>'
    return block


# Mapeamentos declarativos específicos do livro (preenchidos em uso real via override local).
IMAGE_REPLACEMENTS: dict[tuple[int, str], str] = {}
SUPPRESS_LINES: list[dict[str, Any]] = []
