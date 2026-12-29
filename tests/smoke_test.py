#!/usr/bin/env python3
"""Smoke test end-to-end usando um PDF sintético (sem conteúdo protegido por direitos autorais)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import fitz  # PyMuPDF

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from audit_epub import run_audit
from build_epub import build_epub
from extract_pdf import extract_pdf_to_ir
from parse_document import audit_ir


def make_synthetic_pdf(pdf_path: Path, tmp_dir: Path) -> None:
    """Cria um PDF sintético de 2 páginas: capa em imagem + capítulo com prosa, tabela e código."""
    # Gera imagem de capa sintética apenas com PyMuPDF (sem dependência extra de Pillow)
    tmp_doc = fitz.open()
    tp = tmp_doc.new_page(width=300, height=400)
    tp.draw_rect(fitz.Rect(20, 20, 280, 380), color=(0.15, 0.15, 0.2), fill=(0.94, 0.94, 0.96), width=3)
    tp.insert_text((70, 200), "FIXTURE", fontname="hebo", fontsize=28)
    cover_img_path = tmp_dir / "cover.png"
    tp.get_pixmap(dpi=120).save(str(cover_img_path))
    tmp_doc.close()

    doc = fitz.open()
    # Página 1: capa
    p1 = doc.new_page(width=612, height=792)
    p1.insert_image(fitz.Rect(0, 0, 612, 792), filename=str(cover_img_path))

    # Página 2: heading, prosa, tabela sombreada e bloco de código simples
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 90), "1. Introducao Sintetica", fontname="hebo", fontsize=18)
    p2.insert_text((85, 130), "Este documento sintetico valida o pipeline completo PDF para EPUB.", fontname="helv", fontsize=12)
    p2.insert_text((72, 152), "Todos os componentes devem passar sem erros estruturais.", fontname="helv", fontsize=12)

    # Tabela 2x2 com cabeçalho cinza escuro e linha cinza claro
    p2.draw_rect(fitz.Rect(72, 190, 260, 215), fill=(0.70, 0.70, 0.70), color=None)
    p2.draw_rect(fitz.Rect(262, 190, 450, 215), fill=(0.70, 0.70, 0.70), color=None)
    p2.draw_rect(fitz.Rect(72, 217, 260, 242), fill=(0.90, 0.90, 0.90), color=None)
    p2.draw_rect(fitz.Rect(262, 217, 450, 242), fill=(0.90, 0.90, 0.90), color=None)
    p2.insert_text((80, 207), "Campo", fontname="hebo", fontsize=12)
    p2.insert_text((270, 207), "Valor", fontname="hebo", fontsize=12)
    p2.insert_text((80, 234), "Status", fontname="helv", fontsize=12)
    p2.insert_text((270, 234), "OK", fontname="helv", fontsize=12)

    # Bloco de código simples com aspas tipográficas
    p2.insert_text((87, 290), 'msg = \u201cTeste sintetico\u201d', fontname="helv", fontsize=12)
    p2.insert_text((87, 325), "print(msg)", fontname="helv", fontsize=12)

    doc.save(str(pdf_path))
    doc.close()


def main() -> None:
    epubcheck_env = os.environ.get("EPUBCHECK_JAR")
    epubcheck_jar = Path(epubcheck_env) if epubcheck_env else None

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        pdf_path = tmp / "synthetic.pdf"
        work_dir = tmp / "work"
        epub_path = tmp / "synthetic.epub"
        cfg_path = tmp / "config.json"

        make_synthetic_pdf(pdf_path, tmp)
        cfg_path.write_text(json.dumps({
            "title": "Fixture Sintetica",
            "author": "Teste Automatizado",
            "language": "pt-BR",
            "date": "2026",
            "skip_pages": [1],
            "cover_image_page": 1,
            "sections": [{"id": "cap01", "title": "1. Introducao Sintetica", "page": 2, "y": 0.0}],
            "chapter_pages": [],
            "skip_image_assets": [],
            "footnotes": [],
            "editorial_errata": [],
        }, ensure_ascii=False), encoding="utf-8")

        extract_pdf_to_ir(pdf_path, work_dir)
        ir_report = audit_ir(work_dir)
        assert ir_report["page_count"] == 2
        build_stats = build_epub(work_dir, epub_path, cfg_path)
        assert build_stats["images_packaged"] == 1
        audit_summary = run_audit(
            pdf_path,
            epub_path,
            work_dir,
            epubcheck_jar=epubcheck_jar,
            body_start_page=2,
        )
        assert audit_summary["broken_refs"] == 0
        assert audit_summary["empty_tables"] == 0
        assert audit_summary["curly_quotes_in_code"] == 0
        assert audit_summary["images_unaccounted"] == []
        assert audit_summary["token_coverage_pct"] == 100.0, f"Expected 100% token coverage, got {audit_summary['token_coverage_pct']}"
        assert audit_summary["epubcheck_exit"] in (None, 0)
        print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
