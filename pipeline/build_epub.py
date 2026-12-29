#!/usr/bin/env python3
"""Montador genérico EPUB 3 reflowable compatível com Kindle / E-Ink."""

from __future__ import annotations

import argparse
import ast
import html
import json
import mimetypes
import os
import re
import sys
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from code_fixes import CODE_SPECS, norm_code_line
from parse_document import CODE_START_HINT, line_is_bold
from reconstructions import IMAGE_REPLACEMENTS
from table_overrides import TABLE_OVERRIDES

CALLOUT_TITLES = {"Objetivos", "Nota", "Dica", "Observação", "Atenção", "Importante"}


def _slug(s: str) -> str:
    s = s.lower()
    for pat, rep in (("[áàãâä]", "a"), ("[éèêë]", "e"), ("[íìîï]", "i"), ("[óòõôö]", "o"), ("[úùûü]", "u"), ("ç", "c")):
        s = re.sub(pat, rep, s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:64] or "sec"


def render_inline_spans(spans: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for sp in spans:
        txt = sp["text"]
        if not txt:
            continue
        esc = html.escape(txt, quote=False)
        if sp.get("script") == "sup":
            esc = f"<sup>{esc}</sup>"
        elif sp.get("script") == "sub":
            esc = f"<sub>{esc}</sub>"
        if sp.get("italic"):
            esc = f"<em>{esc}</em>"
        if sp.get("bold"):
            esc = f"<strong>{esc}</strong>"
        out.append(esc)
    joined = "".join(out)
    for tag in ("strong", "em"):
        joined = joined.replace(f"</{tag}><{tag}>", "")
    return joined


def _render_cell(cell: dict[str, Any], tag: str, skip_assets: set[str]) -> str:
    colspan = f' colspan="{cell["colspan"]}"' if cell.get("colspan", 1) > 1 else ""
    parts = [render_inline_spans(ln["spans"]) for ln in cell["lines"]]
    for im in cell.get("images", []):
        if im not in skip_assets:
            parts.append(f'<img src="../images/{im}" alt="Ilustração em tabela" />')
    return f"<{tag}{colspan}>" + "<br />".join(parts) + f"</{tag}>"


def render_auto_table(tbl: dict[str, Any], skip_assets: set[str]) -> str:
    rows = tbl["rows"]
    if not rows:
        return ""
    parts = ['<figure class="book-table-wrap">', '  <table class="book-table">']
    if rows[0]["is_header"]:
        parts.append("    <thead>")
        parts.append("      <tr>" + "".join(_render_cell(c, "th", skip_assets) for c in rows[0]["cells"]) + "</tr>")
        parts.append("    </thead>")
        rest = rows[1:]
    else:
        rest = rows
    body_rows = [r for r in rest if any(c["lines"] or c["images"] for c in r["cells"])]
    if not body_rows and not rows[0]["is_header"]:
        return ""
    parts.append("    <tbody>")
    for r in body_rows:
        tag = "th" if r["is_header"] else "td"
        parts.append("      <tr>" + "".join(_render_cell(c, tag, skip_assets) for c in r["cells"]) + "</tr>")
    parts.append("    </tbody>")
    parts.append("  </table>")
    parts.append("</figure>")
    return "\n".join(parts)


def wrap_xhtml(title: str, body_html: str, *, body_class: str = "", lang: str = "pt-BR") -> str:
    cls = f' class="{body_class}"' if body_class else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        f"  <title>{html.escape(title)}</title>\n"
        '  <meta charset="utf-8" />\n'
        '  <link rel="stylesheet" type="text/css" href="../styles/book.css" />\n'
        "</head>\n"
        f"<body{cls}>\n"
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )


def default_config(ir: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": "Livro Convertido",
        "author": "Autor Desconhecido",
        "publisher": "",
        "date": str(datetime.now(timezone.utc).year),
        "isbn": "",
        "language": "pt-BR",
        "skip_pages": [],
        "cover_image_page": None,
        "sections": [{"id": "cap01", "title": "Conteúdo", "page": 1, "y": 0.0}],
        "chapter_pages": [],
        "skip_image_assets": [],
        "footnotes": [],
        "editorial_errata": [],
    }


def build_epub(
    work_dir: Path,
    epub_path: Path,
    config_path: Path | None = None,
) -> dict[str, Any]:
    ir = json.loads((work_dir / "pages_ir.json").read_text(encoding="utf-8"))
    media_dir = work_dir / "media"
    cfg = default_config(ir)
    if config_path and config_path.exists():
        cfg.update(json.loads(config_path.read_text(encoding="utf-8")))

    pages = ir["pages"]
    toc_links: list[dict[str, Any]] = ir.get("toc_links", [])
    skip_pages = set(cfg.get("skip_pages", []))
    skip_assets = set(cfg.get("skip_image_assets", []))
    lang = cfg.get("language", "pt-BR")
    footnotes: list[dict[str, Any]] = cfg.get("footnotes", [])
    chapter_pages = set(cfg.get("chapter_pages", []))

    chapter_icons: dict[int, str] = {}
    for pnum in chapter_pages:
        if 1 <= pnum <= len(pages):
            for e in pages[pnum - 1]["elements"]:
                if e["type"] == "image":
                    im = e["image"]
                    if 130 <= im["width"] <= 210 and 130 <= im["height"] <= 210 and abs(im["width"] - im["height"]) < 25:
                        chapter_icons[pnum] = im["asset"]

    section_starts = [(s["id"], s["title"], int(s["page"]), float(s.get("y", 0.0))) for s in cfg["sections"]]
    for i, (sid, stitle, pnum, y0) in enumerate(section_starts):
        if pnum in chapter_icons:
            for e in pages[pnum - 1]["elements"]:
                if e["type"] == "image" and e["image"]["asset"] == chapter_icons[pnum]:
                    section_starts[i] = (sid, stitle, pnum, e["bbox"][1] - 2.0)
                    break

    def section_for(pnum: int, y0: float) -> str:
        cur = section_starts[0][0]
        for sid, _, sp, sy in section_starts:
            if (pnum > sp) or (pnum == sp and y0 >= sy):
                cur = sid
        return cur

    suppress_rules: dict[int, list[tuple[float, float, tuple[str, ...]]]] = defaultdict(list)
    override_inserts: dict[tuple[int, float], list[str]] = defaultdict(list)
    for ov in TABLE_OVERRIDES:
        for sp_page, y0, y1, types in ov["suppress"]:
            suppress_rules[sp_page].append((y0, y1, types))
        if ov["html"]:
            override_inserts[(ov["page"], ov["y"])].append(ov["html"])

    def is_suppressed(pnum: int, e: dict[str, Any]) -> bool:
        y, et = e["bbox"][1], e["type"]
        return any(y0 <= y <= y1 and et in types for y0, y1, types in suppress_rules.get(pnum, []))

    def is_fn_marker_line(pnum: int, e: dict[str, Any]) -> bool:
        if e["type"] != "line":
            return False
        t = e["text"].strip()
        for fn in footnotes:
            if pnum == fn["ref_page"] and fn["ref_y_range"][0] <= e["bbox"][1] <= fn["ref_y_range"][1] and t == str(fn["marker"]):
                if all(sp.get("size", 15.0) <= 10.5 for sp in e.get("spans", [])):
                    return True
        return False

    toc_entries_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
    toc_flat: list[dict[str, Any]] = []
    for idx, tl in enumerate(toc_links, 1):
        sid = section_for(tl["target_page"], tl["target_y"])
        ent = {
            "id": f"toc-{idx:02d}-{_slug(tl['title'])}",
            "title": tl["title"],
            "level": tl["level"],
            "section": sid,
            "target_page": tl["target_page"],
            "target_y": tl["target_y"],
            "used": False,
        }
        toc_entries_by_sec[sid].append(ent)
        toc_flat.append(ent)

    used_images: set[str] = set()
    cover_asset: str | None = None
    cov_page = cfg.get("cover_image_page")
    if cov_page and 1 <= cov_page <= len(pages):
        for e in pages[cov_page - 1]["elements"]:
            if e["type"] == "image":
                cover_asset = e["image"]["asset"]
                used_images.add(cover_asset)
                break

    sec_streams: dict[str, list[dict[str, Any]]] = {s[0]: [] for s in section_starts}
    for p in pages:
        pnum = p["page"]
        if pnum in skip_pages:
            continue
        combined: list[dict[str, Any]] = []
        for e in p["elements"]:
            if is_suppressed(pnum, e) or is_fn_marker_line(pnum, e):
                continue
            combined.append(dict(e, page=pnum))
        for (op, oy), htmls in override_inserts.items():
            if op == pnum:
                for oh in htmls:
                    combined.append({"type": "raw_html", "page": pnum, "bbox": [72.0, oy, 540.0, oy + 1.0], "html": oh})
        combined.sort(key=lambda x: (x["bbox"][1], x["bbox"][0]))
        for ec in combined:
            sec_streams[section_for(pnum, ec["bbox"][1])].append(ec)

    fn_ref_emitted: set[int] = set()
    fn_def_consumed: set[int] = set()

    def render_inline_with_fn(spans: list[dict[str, Any]], *, page: int, line_y: float) -> str:
        rendered = render_inline_spans(spans)
        for fn in footnotes:
            fid = int(fn["id"])
            if fid in fn_ref_emitted:
                continue
            if page == fn["ref_page"] and fn["ref_y_range"][0] <= line_y <= fn["ref_y_range"][1]:
                needle = fn["after"]
                if needle in rendered:
                    link = f'<a id="fnref-{fid}" epub:type="noteref" class="noteref" href="#fn-{fid}">{html.escape(str(fn["marker"]))}</a>'
                    rendered = rendered.replace(needle, needle + link, 1)
                    fn_ref_emitted.add(fid)
        return rendered

    def merge_split_boxes(elems: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        skip_next = False
        for i, e in enumerate(elems):
            if skip_next:
                skip_next = False
                continue
            if (
                e["type"] == "box"
                and e.get("closed_top")
                and not e.get("closed_bottom")
                and i + 1 < len(elems)
                and elems[i + 1]["type"] == "box"
                and not elems[i + 1].get("closed_top")
                and elems[i + 1].get("closed_bottom")
            ):
                out.append(dict(e, lines=list(e["lines"]) + list(elems[i + 1]["lines"]), closed_bottom=True))
                skip_next = True
            else:
                out.append(e)
        return out

    def match_toc_anchor(sid: str, page: int, y: float, text: str) -> list[str]:
        hits = []
        t_norm = " ".join(text.split())
        for ent in toc_entries_by_sec.get(sid, []):
            if ent["used"]:
                continue
            if ent["target_page"] == page and abs(ent["target_y"] - y) < 28.0:
                ent["used"] = True
                hits.append(ent["id"])
            elif ent["target_page"] == page and t_norm and (ent["title"].startswith(t_norm[:20]) or t_norm.startswith(ent["title"][:20])):
                if re.match(r"^(\d+\.|\d+\.\d+|Bibliografia)", t_norm):
                    ent["used"] = True
                    hits.append(ent["id"])
        return hits

    spec_idx = matched_specs = ast_pass = ast_skip = ast_fail = simple_code_count = compound_code_count = 0
    code_errata_used: list[tuple[str, str]] = []
    section_xhtml: dict[str, str] = {}

    for sid, stitle, _, _ in section_starts:
        if sid == "toc" and toc_flat:
            lines = ['<h1 id="sumario">Sumário</h1>', '<nav class="toc-nav" aria-label="Sumário">', "  <ol>"]
            in_sub = False
            for ti, ent in enumerate(toc_flat):
                href = f'{ent["section"]}.xhtml#{ent["id"]}'
                next_is_sub = (ti + 1 < len(toc_flat)) and (toc_flat[ti + 1]["level"] == 2)
                if ent["level"] == 1:
                    if in_sub:
                        lines.append("    </ol></li>")
                        in_sub = False
                    if next_is_sub:
                        lines.append(f'    <li class="toc-l1"><a href="{href}">{html.escape(ent["title"])}</a><ol>')
                        in_sub = True
                    else:
                        lines.append(f'    <li class="toc-l1"><a href="{href}">{html.escape(ent["title"])}</a></li>')
                else:
                    lines.append(f'      <li class="toc-l2"><a href="{href}">{html.escape(ent["title"])}</a></li>')
            if in_sub:
                lines.append("    </ol></li>")
            lines.append("  </ol></nav>")
            section_xhtml[sid] = wrap_xhtml("Sumário", "\n".join(lines), lang=lang)
            continue

        elems = merge_split_boxes(sec_streams[sid])
        html_blocks: list[str] = []
        chapter_icon_emitted = False
        in_callout = False
        callout_lines: list[dict[str, Any]] = []
        callout_title = ""

        def flush_callout() -> None:
            nonlocal in_callout, callout_lines, callout_title
            if not in_callout:
                return
            parts = ['<div class="callout">', f'  <div class="callout-title">{html.escape(callout_title)}</div>']
            cur_p: list[str] = []
            for cl in callout_lines:
                if cl["bbox"][0] >= 84.0 and cur_p:
                    parts.append("  <p>" + " ".join(cur_p) + "</p>")
                    cur_p = []
                cur_p.append(render_inline_with_fn(cl["spans"], page=cl["page"], line_y=cl["bbox"][1]))
            if cur_p:
                parts.append("  <p>" + " ".join(cur_p) + "</p>")
            parts.append("</div>")
            html_blocks.append("\n".join(parts))
            in_callout = False
            callout_lines = []
            callout_title = ""

        i = 0
        while i < len(elems):
            e = elems[i]
            et, pnum, y = e["type"], e["page"], e["bbox"][1]
            if in_callout and et != "line":
                flush_callout()

            if et == "line":
                fn_hit = next(
                    (fn for fn in footnotes if int(fn["id"]) not in fn_def_consumed and pnum == fn["def_page"] and fn["def_y_range"][0] <= y <= fn["def_y_range"][1]),
                    None,
                )
                if fn_hit is not None:
                    flush_callout()
                    fid = int(fn_hit["id"])
                    fn_lines = []
                    while i < len(elems) and elems[i]["type"] == "line" and elems[i]["page"] == pnum and elems[i]["bbox"][1] <= fn_hit["def_y_range"][1]:
                        fn_lines.append(elems[i])
                        i += 1
                    fn_def_consumed.add(fid)
                    parts = [render_inline_spans(fl["spans"]) for fl in fn_lines if not (fl["text"].strip() == str(fn_hit["marker"]) and fl["bbox"][0] < 76.0)]
                    html_blocks.append(
                        f'<aside id="fn-{fid}" epub:type="footnote" class="footnote"><p>'
                        f'<strong>{html.escape(str(fn_hit["marker"]))}.</strong> {" ".join(parts)} '
                        f'<a class="backlink" href="{fn_hit["ref_sec"]}.xhtml#fnref-{fid}" title="Voltar">&#8617;</a></p></aside>'
                    )
                    continue

            if et == "raw_html":
                flush_callout()
                html_blocks.append(e["html"])
                i += 1
                continue
            if et == "table":
                flush_callout()
                t_html = render_auto_table(e, skip_assets)
                if t_html:
                    html_blocks.append(t_html)
                i += 1
                continue
            if et == "shaded_block":
                flush_callout()
                sb_text = "\n".join(norm_code_line(l["text"].strip()) for l in e["lines"])
                if CODE_START_HINT.search(sb_text):
                    html_blocks.append(f'<pre class="code-block"><code>{html.escape(sb_text, quote=False)}</code></pre>')
                else:
                    inner = "<br />".join(render_inline_spans(l["spans"]) for l in e["lines"])
                    html_blocks.append(f'<div class="callout"><p>{inner}</p></div>')
                i += 1
                continue
            if et == "box":
                flush_callout()
                inner = " ".join(render_inline_spans(l["spans"]) for l in e["lines"])
                html_blocks.append(f'<div class="caption-box">{inner}</div>')
                i += 1
                continue
            if et == "image":
                flush_callout()
                asset = e["image"]["asset"]
                if (pnum, asset) in IMAGE_REPLACEMENTS:
                    html_blocks.append(IMAGE_REPLACEMENTS[(pnum, asset)])
                    i += 1
                    continue
                if pnum in chapter_icons and asset == chapter_icons[pnum] and not chapter_icon_emitted:
                    used_images.add(asset)
                    chapter_icon_emitted = True
                    if i + 1 < len(elems) and elems[i + 1]["type"] == "line":
                        h_el = elems[i + 1]
                        h_txt = h_el["text"].strip()
                        anchors = match_toc_anchor(sid, h_el["page"], h_el["bbox"][1], h_txt)
                        aid_attr = f' id="{anchors[0]}"' if anchors else f' id="{sid}"'
                        html_blocks.append(f'<header class="chapter-header"><img class="chapter-icon" src="../images/{asset}" alt="Capítulo" /><h1{aid_attr}>{html.escape(h_txt)}</h1></header>')
                        i += 2
                        continue
                if asset in skip_assets:
                    i += 1
                    continue
                used_images.add(asset)
                html_blocks.append(f'<figure><img src="../images/{asset}" alt="Figura da página {pnum}" /></figure>')
                i += 1
                continue

            t = e["text"].strip()
            x0 = e["bbox"][0]

            if t in CALLOUT_TITLES and line_is_bold(e) and 72.0 <= x0 <= 78.0:
                flush_callout()
                in_callout = True
                callout_title = t
                i += 1
                continue
            if in_callout:
                prev_el = callout_lines[-1] if callout_lines else elems[i - 1]
                dy = (y - prev_el["bbox"][1]) if pnum == prev_el["page"] else 17.5
                if ((73.0 <= x0 <= 76.0) or (85.0 <= x0 <= 89.0 and not line_is_bold(e))) and dy <= 23.0:
                    callout_lines.append(e)
                    i += 1
                    continue
                flush_callout()

            is_4lvl_heading = bool(re.match(r"^\d+\.\d+\.\d+\.\d+\s+[A-Za-zÀ-ÿ]", t)) and len(t) < 60 and x0 < 80.0
            if (line_is_bold(e) and re.match(r"^\d+(\.\d+)*\s+\S", t) and x0 < 80.0) or is_4lvl_heading:
                anchors = match_toc_anchor(sid, pnum, y, t)
                dots = t.split()[0].rstrip(".").count(".")
                level = 1 if dots == 0 else (2 if dots == 1 else 3)
                aid_attr = f' id="{anchors[0]}"' if anchors else f' id="{_slug(t)}"'
                html_blocks.append(f"<h{level}{aid_attr}>{html.escape(t)}</h{level}>")
                i += 1
                continue

            if line_is_bold(e) and re.match(r"^(Exemplo\s+\d|Exercício\s+resolvido|Exercícios\s+propostos|Anexo\b)", t):
                html_blocks.append(f'<p class="example-title">{render_inline_with_fn(e["spans"], page=pnum, line_y=y)}</p>')
                i += 1
                continue

            if 85.0 <= x0 <= 89.0 and not t.startswith("•") and not line_is_bold(e):
                is_prose_indented = (
                    i + 1 < len(elems)
                    and elems[i + 1]["type"] == "line"
                    and 71.0 <= elems[i + 1]["bbox"][0] <= 75.5
                    and elems[i + 1]["page"] == pnum
                    and 0 < (elems[i + 1]["bbox"][1] - y) < 26.0
                )
                if not is_prose_indented:
                    run = [e]
                    j = i + 1
                    while j < len(elems):
                        en = elems[j]
                        if en["type"] != "line":
                            break
                        nt = en["text"].strip()
                        if not (85.0 <= en["bbox"][0] <= 89.0) or nt.startswith("•") or line_is_bold(en):
                            break
                        if en["page"] == run[-1]["page"] and (en["bbox"][1] - run[-1]["bbox"][1]) > 65.0:
                            break
                        if re.match(r"^(Exemplo\s+\d|Exercício\s+resolvido|Quadro\s+\d|Figura\s+\d|\d+\.\s+[A-ZÁÉÍÓÚ])", nt):
                            break
                        run.append(en)
                        j += 1
                    joined_raw = "\n".join(x["text"].strip() for x in run)
                    if len(run) >= 2 or CODE_START_HINT.search(t):
                        has_compound = bool(re.search(r"^(def |if |elif |else:|for |while |try:|except\b|finally:)", joined_raw, re.M))
                        if has_compound:
                            compound_code_count += 1
                            sp_p = run[0]["page"]
                            first_norm = norm_code_line(run[0]["text"].strip())
                            if spec_idx < len(CODE_SPECS) and CODE_SPECS[spec_idx]["page"] == sp_p and first_norm.startswith(CODE_SPECS[spec_idx]["sig"]):
                                matched = CODE_SPECS[spec_idx]
                                spec_idx += 1
                                matched_specs += 1
                                if "replace_html" in matched:
                                    html_blocks.append(matched["replace_html"])
                                    ast_skip += 1
                                    if matched.get("errata_title"):
                                        code_errata_used.append((matched["errata_title"], matched["errata_desc"]))
                                    i = j
                                    continue
                                if "trim" in matched:
                                    keep_n = matched["trim"]
                                    run = run[:keep_n]
                                    j = i + keep_n
                                ind = matched["indents"]
                                assert len(run) == len(ind), f"Indent length mismatch on p{sp_p}: {len(run)} != {len(ind)}"
                                code_str = "\n".join("    " * lv + norm_code_line(rl["text"].strip()) for lv, rl in zip(ind, run))
                                if matched.get("skip_ast"):
                                    ast_skip += 1
                                else:
                                    try:
                                        ast.parse(code_str)
                                        ast_pass += 1
                                    except SyntaxError:
                                        ast_fail += 1
                                html_blocks.append(f'<pre class="code-block"><code>{html.escape(code_str, quote=False)}</code></pre>')
                                if matched.get("note"):
                                    html_blocks.append(f'<p class="editorial-note">{matched["note"]}</p>')
                                if matched.get("errata_title"):
                                    code_errata_used.append((matched["errata_title"], matched["errata_desc"]))
                                i = j
                                continue
                        else:
                            simple_code_count += 1
                        code_str = "\n".join(norm_code_line(rl["text"].strip()) for rl in run)
                        html_blocks.append(f'<pre class="code-block"><code>{html.escape(code_str, quote=False)}</code></pre>')
                        i = j
                        continue

            if t.startswith("•"):
                items = []
                while i < len(elems) and elems[i]["type"] == "line" and elems[i]["text"].strip().startswith("•"):
                    bl = elems[i]
                    item_html = render_inline_with_fn(bl["spans"], page=bl["page"], line_y=bl["bbox"][1]).lstrip("•").strip()
                    i += 1
                    while i < len(elems) and elems[i]["type"] == "line" and elems[i]["bbox"][0] >= 90.0 and not elems[i]["text"].strip().startswith("•"):
                        en = elems[i]
                        item_html += " " + render_inline_with_fn(en["spans"], page=en["page"], line_y=en["bbox"][1])
                        i += 1
                    items.append(f"  <li>{item_html}</li>")
                html_blocks.append("<ul>\n" + "\n".join(items) + "\n</ul>")
                continue

            p_parts = [render_inline_with_fn(e["spans"], page=pnum, line_y=y)]
            prev_page, prev_y = pnum, y
            i += 1
            while i < len(elems) and elems[i]["type"] == "line":
                en = elems[i]
                nt, nx0, ny = en["text"].strip(), en["bbox"][0], en["bbox"][1]
                dy = (ny - prev_y) if en["page"] == prev_page else 22.5
                if en["page"] == prev_page and dy > 27.5:
                    break
                if nt.startswith("•") or (re.match(r"^\d+\.\d+\.\d+\.\d+\s+[A-Za-zÀ-ÿ]", nt) and len(nt) < 60 and nx0 < 80.0):
                    break
                if line_is_bold(en) and re.match(r"^(\d+\.\d+|Exemplo|Exercício|Quadro|Figura|Nota|Dica|Observação|Objetivos)", nt):
                    break
                if 70.0 <= nx0 <= 76.0 and not (nt in CALLOUT_TITLES and line_is_bold(en)):
                    p_parts.append(render_inline_with_fn(en["spans"], page=en["page"], line_y=ny))
                    prev_page, prev_y = en["page"], ny
                    i += 1
                    continue
                break
            cls_attr = ' class="no-indent"' if x0 < 80.0 else ""
            html_blocks.append(f"<p{cls_attr}>" + " ".join(p_parts) + "</p>")

        flush_callout()
        section_xhtml[sid] = wrap_xhtml(stitle, "\n".join(html_blocks), lang=lang)

    ordered_ids = [s[0] for s in section_starts]
    if cover_asset:
        section_xhtml["cover"] = wrap_xhtml(
            "Capa",
            f'<div class="cover-wrap"><img class="cover-img" src="../images/{cover_asset}" alt="Capa" /></div>',
            body_class="cover-page",
            lang=lang,
        )
        ordered_ids = ["cover"] + ordered_ids

    editorial_errata = cfg.get("editorial_errata", [])
    if code_errata_used or editorial_errata:
        err_lines = ['<div class="errata-section"><h1 id="erratas">Notas de Reconstrução e Erratas</h1>']
        if code_errata_used:
            err_lines.append('<h2>Código</h2><table class="book-table"><thead><tr><th>Local</th><th>Descrição</th></tr></thead><tbody>')
            for t_str, d_str in code_errata_used:
                err_lines.append(f"<tr><td><strong>{html.escape(t_str)}</strong></td><td>{html.escape(d_str)}</td></tr>")
            err_lines.append("</tbody></table>")
        if editorial_errata:
            err_lines.append('<h2>Editorial e Reconstruções</h2><table class="book-table"><thead><tr><th>Local</th><th>Descrição</th></tr></thead><tbody>')
            for item in editorial_errata:
                err_lines.append(f"<tr><td><strong>{html.escape(item[0])}</strong></td><td>{html.escape(item[1])}</td></tr>")
            err_lines.append("</tbody></table>")
        err_lines.append("</div>")
        section_xhtml["erratas"] = wrap_xhtml("Notas de Reconstrução e Erratas", "\n".join(err_lines), lang=lang)
        ordered_ids.append("erratas")

    # Fallback navigation entries if PDF had no internal TOC links
    nav_entries = toc_flat if toc_flat else [
        {"id": sid, "title": stitle, "level": 1, "section": sid, "has_frag": False}
        for sid, stitle, _, _ in section_starts
    ]

    book_uid = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{cfg['title']}-{cfg.get('isbn', '')}"))
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest_items = [
        '<item id="css" href="styles/book.css" media-type="text/css"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    spine_items = []
    for sid in ordered_ids:
        manifest_items.append(f'<item id="{sid}" href="text/{sid}.xhtml" media-type="application/xhtml+xml"/>')
        spine_items.append(f'<itemref idref="{sid}"' + (' linear="no"' if sid == "cover" else "") + "/>")

    cover_meta = ""
    for idx, asset in enumerate(sorted(used_images), 1):
        mt = "image/jpeg" if asset.endswith(".jpg") else (mimetypes.guess_type(asset)[0] or "image/png")
        props = ' properties="cover-image"' if asset == cover_asset else ""
        if asset == cover_asset:
            cover_meta = f'    <meta name="cover" content="img-{idx:03d}"/>\n'
        manifest_items.append(f'<item id="img-{idx:03d}" href="images/{asset}" media-type="{mt}"{props}/>')

    isbn_xml = f'    <dc:identifier id="isbn-id">urn:isbn:{html.escape(cfg["isbn"])}</dc:identifier>\n' if cfg.get("isbn") else ""
    pub_xml = f'    <dc:publisher>{html.escape(cfg["publisher"])}</dc:publisher>\n' if cfg.get("publisher") else ""
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="{lang}">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="pub-id">{book_uid}</dc:identifier>\n'
        f"{isbn_xml}"
        f'    <dc:title>{html.escape(cfg["title"])}</dc:title>\n'
        f'    <dc:creator>{html.escape(cfg["author"])}</dc:creator>\n'
        f"{pub_xml}"
        f'    <dc:date>{html.escape(str(cfg["date"]))}</dc:date>\n'
        f'    <dc:language>{lang}</dc:language>\n'
        f'    <meta property="dcterms:modified">{modified_iso}</meta>\n'
        f"{cover_meta}"
        "  </metadata>\n  <manifest>\n    "
        + "\n    ".join(manifest_items)
        + "\n  </manifest>\n  <spine toc=\"ncx\">\n    "
        + "\n    ".join(spine_items)
        + "\n  </spine>\n</package>\n"
    )

    nav_lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!DOCTYPE html>",
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">',
        '<head><title>Navegação</title><meta charset="utf-8"/><link rel="stylesheet" type="text/css" href="styles/book.css"/></head>',
        '<body><nav epub:type="toc" id="toc"><h1>Sumário</h1><ol>',
    ]
    in_sub = False
    for ti, ent in enumerate(nav_entries):
        frag = f"#{ent['id']}" if ent.get("has_frag", True) else ""
        href = f'text/{ent["section"]}.xhtml{frag}'
        next_is_sub = (ti + 1 < len(nav_entries)) and (nav_entries[ti + 1]["level"] == 2)
        if ent["level"] == 1:
            if in_sub:
                nav_lines.append("</ol></li>")
                in_sub = False
            if next_is_sub:
                nav_lines.append(f'<li><a href="{href}">{html.escape(ent["title"])}</a><ol>')
                in_sub = True
            else:
                nav_lines.append(f'<li><a href="{href}">{html.escape(ent["title"])}</a></li>')
        else:
            nav_lines.append(f'<li><a href="{href}">{html.escape(ent["title"])}</a></li>')
    if in_sub:
        nav_lines.append("</ol></li>")
    if "erratas" in ordered_ids:
        nav_lines.append('<li><a href="text/erratas.xhtml#erratas">Notas de Reconstrução e Erratas</a></li>')
    bodymatter_id = next((s[0] for s in section_starts if s[0].startswith("cap")), section_starts[0][0])
    nav_lines += [
        "</ol></nav>",
        '<nav epub:type="landmarks" hidden="hidden"><ol>',
        *([] if not cover_asset else ['<li><a epub:type="cover" href="text/cover.xhtml">Capa</a></li>']),
        f'<li><a epub:type="bodymatter" href="text/{bodymatter_id}.xhtml">Início</a></li>',
        "</ol></nav></body></html>",
    ]
    nav_xhtml = "\n".join(nav_lines)

    ncx_lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">',
        f'  <head><meta name="dtb:uid" content="{book_uid}"/><meta name="dtb:depth" content="2"/></head>',
        f'  <docTitle><text>{html.escape(cfg["title"])}</text></docTitle>',
        "  <navMap>",
    ]
    play_order = 1
    in_np = False
    for ent in nav_entries:
        frag = f"#{ent['id']}" if ent.get("has_frag", True) else ""
        href = f'text/{ent["section"]}.xhtml{frag}'
        if ent["level"] == 1:
            if in_np:
                ncx_lines.append("    </navPoint>")
            ncx_lines.append(f'    <navPoint id="np-{play_order}" playOrder="{play_order}"><navLabel><text>{html.escape(ent["title"])}</text></navLabel><content src="{href}"/>')
            in_np = True
            play_order += 1
        else:
            ncx_lines.append(f'      <navPoint id="np-{play_order}" playOrder="{play_order}"><navLabel><text>{html.escape(ent["title"])}</text></navLabel><content src="{href}"/></navPoint>')
            play_order += 1
    if in_np:
        ncx_lines.append("    </navPoint>")
    if "erratas" in ordered_ids:
        ncx_lines.append(f'    <navPoint id="np-{play_order}" playOrder="{play_order}"><navLabel><text>Notas de Reconstrução e Erratas</text></navLabel><content src="text/erratas.xhtml#erratas"/></navPoint>')
    ncx_lines += ["  </navMap>", "</ncx>"]
    ncx_xml = "\n".join(ncx_lines)

    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
        "</container>\n"
    )

    epub_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", ncx_xml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/styles/book.css", (SCRIPT_DIR / "book.css").read_text(encoding="utf-8").encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        for sid in ordered_ids:
            zf.writestr(f"OEBPS/text/{sid}.xhtml", section_xhtml[sid].encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        for asset in sorted(used_images):
            zf.writestr(f"OEBPS/images/{asset}", (media_dir / asset).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)

    stats = {
        "epub_path": str(epub_path),
        "epub_bytes": epub_path.stat().st_size,
        "sections": len(ordered_ids),
        "toc_total": len(toc_flat),
        "toc_resolved": sum(1 for e in toc_flat if e["used"]),
        "footnotes_emitted": len(fn_def_consumed),
        "footnotes_refs": len(fn_ref_emitted),
        "footnotes_total": len(footnotes),
        "compound_code_blocks": compound_code_count,
        "simple_code_blocks": simple_code_count,
        "code_specs_matched": matched_specs,
        "code_specs_total": len(CODE_SPECS),
        "ast_pass": ast_pass,
        "ast_skip": ast_skip,
        "ast_fail": ast_fail,
        "images_packaged": len(used_images),
        "images_skipped_or_replaced": sorted(skip_assets),
    }
    (work_dir / "build_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Built EPUB: {epub_path} ({stats['epub_bytes']} bytes) | sections={len(ordered_ids)} | imgs={len(used_images)} | ast={ast_pass}/{ast_skip}/{ast_fail}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Constrói pacote EPUB 3 reflowable compatível com Kindle.")
    parser.add_argument("--work-dir", default=os.environ.get("WORK_DIR", "work"), help="Diretório contendo pages_ir.json e media/.")
    parser.add_argument("--out", default=os.environ.get("EPUB_PATH", "output/book.epub"), help="Caminho de saída do arquivo .epub.")
    parser.add_argument("--config", default=os.environ.get("BOOK_CONFIG"), help="JSON de configuração do livro.")
    args = parser.parse_args()
    build_epub(Path(args.work_dir), Path(args.out), Path(args.config) if args.config else None)


if __name__ == "__main__":
    main()
