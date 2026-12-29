#!/usr/bin/env python3
"""Normalização segura de código e contrato declarativo de vetores de indentação.

Cada item em CODE_SPECS usa o formato:
    {
        "page": int,                 # página inicial do bloco no IR
        "sig": str,                  # prefixo normalizado da 1ª linha (garante casamento exato)
        "indents": list[int],        # nível de indentação (x 4 espaços) por linha
        "trim": int | None,          # opcional: mantém apenas N linhas (corta prosa vazada)
        "skip_ast": bool,            # opcional: pseudocódigo, REPL ou bug original preservado
        "note": str,                 # opcional: [Nota ...] exibida abaixo do <pre>
        "errata_title": str,         # opcional: título consolidado em erratas.xhtml
        "errata_desc": str,          # opcional: descrição consolidada em erratas.xhtml
        "replace_html": str,         # opcional: substitui o bloco por reconstrução completa
    }
"""

from __future__ import annotations

from typing import Any


def parse_indents(spec: str) -> list[int]:
    """Converte vetor compacto (ex.: '0001122 0') em lista de níveis inteiros."""
    return [int(ch) for ch in spec.replace(" ", "")]


def norm_code_line(s: str) -> str:
    """Converte aspas tipográficas para ASCII e travessões fora de strings para '-'.

    Aplicar exclusivamente dentro de <pre><code>, nunca em prosa editorial.
    """
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    out: list[str] = []
    in_q: str | None = None
    for i, ch in enumerate(s):
        if ch in ('"', "'") and (i == 0 or s[i - 1] != "\\"):
            if in_q is None:
                in_q = ch
            elif in_q == ch:
                in_q = None
            out.append(ch)
        elif in_q is None and ch in ("\u2013", "\u2212", "\u2014"):
            out.append("-")
        else:
            out.append(ch)
    return "".join(out)


# Vetores específicos do livro (vazio na versão pública genérica).
CODE_SPECS: list[dict[str, Any]] = []
