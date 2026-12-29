#!/usr/bin/env python3
"""Auditor forense do IR: detecta duplicatas MD5, perda de indentação, ícones em tabelas e blocos candidatos."""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

CODE_START_HINT = re.compile(
    r"^(>>>|\.\.\.|def |class |while\b|for\b|if\b|elif\b|else:|else$|try:|except\b|finally:|"
    r"return\b|break\b|continue\b|global\b|import\b|from\s+\w+\s+import|print\(|input\(|"
    r"<!DOCTYPE|<html|<head|<meta|<title|<link|</head|<body|<div|</div|<table|<th|</table|</body|</html|"
    r"create\s+table|insert\s+into|select\s+|update\s+|delete\s+from|#[ ]|\w+\s*=\s|\w+\.\w+\()"
)

COMPOUND_RE = re.compile(r"^(def |class |if |elif |else:|for |while |try:|except\b|finally:)", re.M)


def line_is_bold(line: dict[str, Any]) -> bool:
    non_ws = [s for s in line["spans"] if s["text"].strip()]
    return bool(non_ws) and all(s["bold"] for s in non_ws)


def audit_ir(work_dir: Path) -> dict[str, Any]:
    ir = json.loads((work_dir / "pages_ir.json").read_text(encoding="utf-8"))
    pages = ir["pages"]

    img_refs_by_md5: dict[str, list[dict[str, Any]]] = defaultdict(list)
    table_img_counts: Counter[str] = Counter()
    leading_space_lines = 0
    compound_keyword_lines = 0
    non_bold_h4: list[tuple[int, str]] = []
    ghost_tables: list[tuple[int, float]] = []
    trailing_white_rows: list[tuple[int, float, str]] = []
    candidate_blocks: list[str] = []

    for p in pages:
        pnum = p["page"]
        elems = p["elements"]
        for i, e in enumerate(elems):
            if e["type"] == "image":
                im = e["image"]
                img_refs_by_md5[im["md5"]].append({"page": pnum, "asset": im["asset"], "y": e["bbox"][1]})
            elif e["type"] == "table":
                has_content = False
                for r in e["rows"]:
                    for c in r["cells"]:
                        if c["lines"] or c["images"]:
                            has_content = True
                        for asset in c["images"]:
                            table_img_counts[asset] += 1
                if not has_content:
                    ghost_tables.append((pnum, e["bbox"][1]))
                for j in range(i + 1, min(i + 4, len(elems))):
                    en = elems[j]
                    gap = en["bbox"][1] - e["bbox"][3]
                    if gap > 28:
                        break
                    if en["type"] == "line":
                        t = en["text"].strip()
                        if t and not t.startswith(("Quadro ", "Figura ", "Tabela ", "Exemplo ")):
                            trailing_white_rows.append((pnum, round(gap, 1), t[:70]))
            elif e["type"] == "line":
                raw = e["text"]
                t = raw.strip()
                if raw.startswith(("  ", "\t")):
                    leading_space_lines += 1
                if COMPOUND_RE.match(t):
                    compound_keyword_lines += 1
                if e["bbox"][0] < 80.0 and re.match(r"^\d+\.\d+\.\d+(\.\d+)*\s+[A-Za-zÀ-ÿ]", t) and len(t) < 60:
                    if not line_is_bold(e):
                        non_bold_h4.append((pnum, t))
                if CODE_START_HINT.search(t) and e["bbox"][0] >= 70.0:
                    candidate_blocks.append(f"p{pnum:3d} x={e['bbox'][0]:5.1f} | {t[:90]}")

    duplicates = {md5: refs for md5, refs in img_refs_by_md5.items() if len(refs) > 1}
    report = {
        "page_count": ir["page_count"],
        "toc_links": len(ir["toc_links"]),
        "footnote_links": len(ir["footnote_links"]),
        "leading_space_lines": leading_space_lines,
        "compound_keyword_lines": compound_keyword_lines,
        "duplicate_images": duplicates,
        "table_image_assets": dict(table_img_counts),
        "ghost_tables": ghost_tables,
        "trailing_white_row_suspects": trailing_white_rows,
        "non_bold_subheadings": non_bold_h4,
    }
    (work_dir / "ir_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "code_candidates.txt").write_text("\n".join(candidate_blocks), encoding="utf-8")
    print(f"Audit IR: pages={ir['page_count']} | dup_md5={len(duplicates)} | ghost_tables={len(ghost_tables)} | non_bold_h4={len(non_bold_h4)} | leading_ws={leading_space_lines} | compound_kw={compound_keyword_lines}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Audita anomalias estruturais do pages_ir.json antes do build.")
    parser.add_argument("--work-dir", default=os.environ.get("WORK_DIR", "work"), help="Diretório contendo pages_ir.json.")
    args = parser.parse_args()
    audit_ir(Path(args.work_dir))


if __name__ == "__main__":
    main()
