#!/usr/bin/env python3
"""Auditoria multi-camada PDF <-> EPUB 3 (XML/ZIP, referências, mídia, tokens e EPUBCheck)."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
from lxml import etree

WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")


def tokenize(text: str) -> Counter[str]:
    return Counter(w.lower() for w in WORD_RE.findall(text))


def run_audit(
    pdf_path: Path,
    epub_path: Path,
    work_dir: Path,
    *,
    epubcheck_jar: Path | None = None,
    report_path: Path | None = None,
    body_start_page: int = 1,
) -> dict[str, Any]:
    stats = json.loads((work_dir / "build_stats.json").read_text(encoding="utf-8"))
    media_dir = work_dir / "media"

    doc = fitz.open(str(pdf_path))
    pdf_body_text = "\n".join(doc[i].get_text("text") for i in range(max(0, body_start_page - 1), len(doc)))
    pdf_tok = tokenize(pdf_body_text)

    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype", "mimetype precisa ser a 1a entrada do ZIP"
        assert infos[0].compress_type == zipfile.ZIP_STORED, "mimetype precisa usar ZIP_STORED"
        assert zf.read("mimetype") == b"application/epub+zip", "bytes de mimetype inválidos"

        names = set(zf.namelist())
        epub_body_texts: list[str] = []
        epub_notes_texts: list[str] = []
        epub_imgs: set[str] = set()
        ids_by_file: dict[str, set[str]] = {}
        links_to_check: list[tuple[str, str]] = []
        curly_in_code = 0
        empty_tables = 0
        table_count = 0
        pre_count = 0
        xml_ok = 0

        ns = {"h": "http://www.w3.org/1999/xhtml"}
        for name in sorted(names):
            if name.startswith("OEBPS/images/"):
                epub_imgs.add(Path(name).name)
            if not name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                continue
            root = etree.fromstring(zf.read(name))
            xml_ok += 1
            if not name.endswith(".xhtml"):
                continue

            ids_by_file[name] = {el.get("id") for el in root.xpath("//*[@id]") if el.get("id")}
            for el in root.xpath("//*[@href or @src]"):
                ref = el.get("href") or el.get("src")
                if ref and not ref.startswith(("http://", "https://", "mailto:", "data:")):
                    links_to_check.append((name, ref))

            if name.startswith("OEBPS/text/") and not name.endswith(("cover.xhtml", "erratas.xhtml")):
                for p_el in root.xpath("//h:p[contains(@class, 'editorial-note')]", namespaces=ns):
                    epub_notes_texts.append(" ".join(t.strip() for t in p_el.itertext() if t.strip()))
                    p_el.getparent().remove(p_el)
                body_el = root.xpath("//h:body", namespaces=ns)[0]
                epub_body_texts.append(" ".join(t.strip() for t in body_el.itertext() if t.strip()))
                for t_el in root.xpath("//h:table", namespaces=ns):
                    table_count += 1
                    if not t_el.xpath(".//h:tr", namespaces=ns) or not "".join(t_el.itertext()).strip():
                        empty_tables += 1
                for pre_el in root.xpath("//h:pre", namespaces=ns):
                    pre_count += 1
                    if any(q in "".join(pre_el.itertext()) for q in ("\u201c", "\u201d", "\u2018", "\u2019")):
                        curly_in_code += 1

        broken_refs: list[tuple[str, str]] = []
        for src_file, ref in links_to_check:
            path_part, frag = ref.split("#", 1) if "#" in ref else (ref, "")
            target = posixpath.normpath(posixpath.join(posixpath.dirname(src_file), path_part)) if path_part else src_file
            if target not in names:
                broken_refs.append((src_file, ref))
            elif frag and target.endswith(".xhtml") and frag not in ids_by_file.get(target, set()):
                broken_refs.append((src_file, ref))

    epub_tok = tokenize("\n".join(epub_body_texts))
    missing_counter = pdf_tok - epub_tok
    missing_total = sum(missing_counter.values())
    pdf_total = sum(pdf_tok.values())
    coverage_pct = round((pdf_total - missing_total) / max(1, pdf_total) * 100.0, 2)

    all_extracted = {p.name for p in media_dir.iterdir() if p.is_file()} if media_dir.exists() else set()
    skipped = set(stats.get("images_skipped_or_replaced", []))
    unaccounted = sorted((all_extracted - epub_imgs) - skipped)

    epubcheck_exit: int | None = None
    epubcheck_out = "EPUBCheck não configurado (defina --epubcheck-jar ou EPUBCHECK_JAR)."
    if epubcheck_jar:
        proc = subprocess.run(
            ["java", "-jar", str(epubcheck_jar), str(epub_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        epubcheck_exit = proc.returncode
        epubcheck_out = (proc.stdout + "\n" + proc.stderr).strip()

    summary: dict[str, Any] = {
        "xml_files_parsed": xml_ok,
        "broken_refs": len(broken_refs),
        "broken_refs_detail": broken_refs,
        "empty_tables": empty_tables,
        "total_tables": table_count,
        "total_pre_blocks": pre_count,
        "curly_quotes_in_code": curly_in_code,
        "pdf_tokens": pdf_total,
        "missing_tokens": missing_total,
        "token_coverage_pct": coverage_pct,
        "top_missing": missing_counter.most_common(15),
        "images_extracted_unique": len(all_extracted),
        "images_packaged": len(epub_imgs),
        "images_unaccounted": unaccounted,
        "epubcheck_exit": epubcheck_exit,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(epubcheck_out)

    if report_path:
        md = [
            "# Relatório de Auditoria — EPUB 3",
            "",
            f"- **Arquivos XML/XHTML/OPF/NCX válidos:** `{xml_ok}`",
            f"- **Cobertura de tokens:** `{coverage_pct}%` (`{missing_total}` ausentes de `{pdf_total}`)",
            f"- **Links quebrados:** `{len(broken_refs)}`",
            f"- **Tabelas:** `{table_count}` (`{empty_tables}` vazias)",
            f"- **Blocos `<pre>`:** `{pre_count}` (`{curly_in_code}` com aspas tipográficas)",
            f"- **Imagens únicas:** `{len(epub_imgs)}` empacotadas / `{len(all_extracted)}` extraídas (`{len(unaccounted)}` sem prestação de contas)",
            f"- **EPUBCheck exit code:** `{epubcheck_exit}`",
            "",
            "```text",
            epubcheck_out,
            "```",
        ]
        report_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    ok = (
        not broken_refs
        and empty_tables == 0
        and curly_in_code == 0
        and not unaccounted
        and (epubcheck_exit in (None, 0))
    )
    if not ok:
        sys.exit(1)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Executa auditoria de integridade multi-camada e EPUBCheck.")
    parser.add_argument("--pdf", default=os.environ.get("PDF_PATH"), required=not os.environ.get("PDF_PATH"))
    parser.add_argument("--epub", default=os.environ.get("EPUB_PATH"), required=not os.environ.get("EPUB_PATH"))
    parser.add_argument("--work-dir", default=os.environ.get("WORK_DIR", "work"))
    parser.add_argument("--epubcheck-jar", default=os.environ.get("EPUBCHECK_JAR"))
    parser.add_argument("--report", default=None, help="Opcional: caminho para gravar relatório Markdown.")
    parser.add_argument("--body-start-page", type=int, default=1)
    args = parser.parse_args()

    run_audit(
        Path(args.pdf),
        Path(args.epub),
        Path(args.work_dir),
        epubcheck_jar=Path(args.epubcheck_jar) if args.epubcheck_jar else None,
        report_path=Path(args.report) if args.report else None,
        body_start_page=args.body_start_page,
    )


if __name__ == "__main__":
    main()
