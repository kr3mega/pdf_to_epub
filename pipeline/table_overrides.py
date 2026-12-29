#!/usr/bin/env python3
"""Renderizador declarativo de tabelas e contrato de overrides/supressão.

Contrato de cada entrada em TABLE_OVERRIDES:
    {
        "id": str,
        "page": int,                 # página onde o HTML reconstruído é inserido
        "y": float,                  # coordenada y de inserção
        "suppress": [                # elementos originais do IR substituídos
            (page, y_min, y_max, ("table", "line", "image", "shaded_block"))
        ],
        "html": str,                 # string vazia "" para apenas suprimir cabeçalho fantasma
    }
"""

from __future__ import annotations

import html
from typing import Any


def _esc(val: str) -> str:
    return html.escape(val, quote=False)


def render_table(
    headers: list[str] | None,
    rows: list[list[str]],
    *,
    caption: str | None = None,
    note: str | None = None,
    banner: str | None = None,
    raw_html_cells: bool = False,
    css_class: str = "book-table",
    align_cols: dict[int, str] | None = None,
) -> str:
    """Emite <figure> com <table> XHTML5 estrito e <p class='editorial-note'> fora de <figure>."""
    align_cols = align_cols or {}
    ncols = len(headers) if headers else (len(rows[0]) if rows else 1)
    parts = ['<figure class="book-table-wrap">', f'  <table class="{css_class}">']

    if banner or headers:
        parts.append("    <thead>")
        if banner:
            b_txt = banner if raw_html_cells else _esc(banner)
            parts.append(f'      <tr class="table-banner"><th colspan="{ncols}">{b_txt}</th></tr>')
        if headers:
            ths = [
                f'<th{f" class={chr(34)}{align_cols[ci]}{chr(34)}" if ci in align_cols else ""}>'
                f"{h if raw_html_cells else _esc(h)}</th>"
                for ci, h in enumerate(headers)
            ]
            parts.append("      <tr>" + "".join(ths) + "</tr>")
        parts.append("    </thead>")

    parts.append("    <tbody>")
    for row in rows:
        tds = [
            f'<td{f" class={chr(34)}{align_cols[ci]}{chr(34)}" if ci in align_cols else ""}>'
            f"{cell if raw_html_cells else _esc(cell)}</td>"
            for ci, cell in enumerate(row)
        ]
        parts.append("      <tr>" + "".join(tds) + "</tr>")
    parts.append("    </tbody>")
    parts.append("  </table>")
    if caption:
        parts.append(f'  <figcaption class="table-caption">{caption}</figcaption>')
    parts.append("</figure>")
    if note:
        parts.append(f'<p class="editorial-note">{note}</p>')
    return "\n".join(parts)


# Overrides declarativos específicos do livro (vazio na versão pública genérica).
TABLE_OVERRIDES: list[dict[str, Any]] = []
