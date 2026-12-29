#!/usr/bin/env python3
"""Extrator estrutural PDF -> IR JSON + imagens únicas (MD5) via PyMuPDF."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF


def rgb_hex(fill: tuple[float, ...] | None) -> str | None:
    if not fill or len(fill) < 3:
        return None
    r, g, b = (max(0, min(255, int(round(c * 255)))) for c in fill[:3])
    return f"#{r:02x}{g:02x}{b:02x}"


def is_gray_fill(fill: tuple[float, ...] | None) -> bool:
    if not fill or len(fill) < 3:
        return False
    r, g, b = fill[:3]
    if max(r, g, b) - min(r, g, b) > 0.08:
        return False
    avg = (r + g + b) / 3.0
    return 0.45 <= avg <= 0.96


def rect_center(b: list[float]) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def point_in_rect(px: float, py: float, r: list[float], pad: float = 1.5) -> bool:
    return (r[0] - pad) <= px <= (r[2] + pad) and (r[1] - pad) <= py <= (r[3] + pad)


def extract_unique_images(
    doc: fitz.Document,
    media_dir: Path,
) -> tuple[dict[int, dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """Extrai cada imagem única uma vez (por MD5) e registra todas as ocorrências e duplicatas."""
    media_dir.mkdir(parents=True, exist_ok=True)
    by_md5: dict[str, dict[str, Any]] = {}
    by_xref: dict[int, dict[str, Any]] = {}
    placements: dict[int, list[dict[str, Any]]] = defaultdict(list)

    for pno in range(len(doc)):
        page = doc[pno]
        seen_on_page: set[tuple[int, float, float]] = set()
        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref", 0)
            bbox = info.get("bbox")
            if not xref or not bbox:
                continue
            key = (xref, round(bbox[0], 1), round(bbox[1], 1))
            if key in seen_on_page:
                continue
            seen_on_page.add(key)
            if xref not in by_xref:
                base = doc.extract_image(xref)
                raw = base["image"]
                md5 = hashlib.md5(raw).hexdigest()
                if md5 not in by_md5:
                    ext = base["ext"].lower()
                    if ext == "jpeg":
                        ext = "jpg"
                    idx = len(by_md5) + 1
                    fname = f"img_{idx:03d}_p{pno + 1:03d}.{ext}"
                    (media_dir / fname).write_bytes(raw)
                    by_md5[md5] = {
                        "asset": fname,
                        "md5": md5,
                        "ext": ext,
                        "width": base["width"],
                        "height": base["height"],
                        "bytes": len(raw),
                        "first_page": pno + 1,
                        "xref": xref,
                    }
                by_xref[xref] = by_md5[md5]
            meta = by_xref[xref]
            placements[pno + 1].append({
                "bbox": [round(float(v), 2) for v in bbox],
                "asset": meta["asset"],
                "md5": meta["md5"],
                "width": meta["width"],
                "height": meta["height"],
                "first_page": meta["first_page"],
                "is_duplicate": meta["first_page"] != (pno + 1),
                "xref": xref,
            })

    return by_xref, placements


def detect_filled_rects(page: fitz.Page) -> list[dict[str, Any]]:
    """Retorna retângulos cinzas deduplicados por bbox (evita contagem dobrada tr+td)."""
    rects: list[dict[str, Any]] = []
    for d in page.get_drawings():
        fill = d.get("fill")
        if not is_gray_fill(fill):
            continue
        r = d["rect"]
        if r.width < 12 or r.height < 10:
            continue
        rects.append({
            "bbox": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)],
            "fill": rgb_hex(fill),
            "is_header": (sum(fill[:3]) / 3.0) < 0.80,
        })
    dedup_map: dict[tuple[float, float, float, float], dict[str, Any]] = {}
    for rc in rects:
        k = tuple(round(v, 0) for v in rc["bbox"])
        dedup_map[k] = rc  # type: ignore[assignment]
    return list(dedup_map.values())


def detect_bordered_boxes(page: fitz.Page) -> list[dict[str, Any]]:
    """Detecta caixas retangulares de borda preta fina (fechadas e partidas entre páginas)."""
    hlines = []
    vlines = []
    for d in page.get_drawings():
        if d.get("fill") != (0.0, 0.0, 0.0):
            continue
        r = d["rect"]
        if r.height <= 2.0 and r.width >= 80.0:
            hlines.append(r)
        elif r.width <= 2.0 and r.height >= 12.0:
            vlines.append(r)
    hlines.sort(key=lambda r: (r.y0, r.x0))
    boxes = []
    used: set[int] = set()
    for i, r1 in enumerate(hlines):
        if i in used:
            continue
        for j in range(i + 1, len(hlines)):
            if j in used:
                continue
            r2 = hlines[j]
            dy = r2.y0 - r1.y0
            if 12 <= dy <= 160 and abs(r1.x0 - r2.x0) < 4 and abs(r1.x1 - r2.x1) < 4:
                has_v = any(
                    (abs(v.x0 - r1.x0) < 4 or abs(v.x1 - r1.x1) < 4)
                    and v.y0 <= r1.y0 + 3
                    and v.y1 >= r2.y1 - 3
                    for v in vlines
                )
                if has_v:
                    boxes.append({
                        "bbox": [round(r1.x0, 2), round(r1.y0, 2), round(r1.x1, 2), round(r2.y1, 2)],
                        "closed_top": True,
                        "closed_bottom": True,
                    })
                    used.add(i)
                    used.add(j)
                    break

    for idx, r in enumerate(hlines):
        if idx in used:
            continue
        down_vs = [v for v in vlines if (abs(v.x0 - r.x0) < 4 or abs(v.x1 - r.x1) < 4) and abs(v.y0 - r.y0) < 3 and v.y1 > r.y1 + 10]
        up_vs = [v for v in vlines if (abs(v.x0 - r.x0) < 4 or abs(v.x1 - r.x1) < 4) and abs(v.y1 - r.y1) < 3 and v.y0 < r.y0 - 10]
        if down_vs:
            boxes.append({
                "bbox": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(max(v.y1 for v in down_vs), 2)],
                "closed_top": True,
                "closed_bottom": False,
            })
        elif up_vs:
            boxes.append({
                "bbox": [round(r.x0, 2), round(min(v.y0 for v in up_vs), 2), round(r.x1, 2), round(r.y1, 2)],
                "closed_top": False,
                "closed_bottom": True,
            })
    boxes.sort(key=lambda b: b["bbox"][1])
    return boxes


def group_spans_into_lines(spans: list[dict[str, Any]], y_tol: float = 3.2) -> list[dict[str, Any]]:
    """Agrupa spans inline pela baseline vertical com tolerância extra para sup/sub."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: ((s["bbox"][1] + s["bbox"][3]) / 2.0, s["bbox"][0]))
    groups: list[list[dict[str, Any]]] = []
    for sp in ordered:
        yc = (sp["bbox"][1] + sp["bbox"][3]) / 2.0
        placed = False
        for g in reversed(groups):
            ref_spans = [x for x in g if x["size"] >= 13.0] or g
            ref_yc = sum((x["bbox"][1] + x["bbox"][3]) / 2.0 for x in ref_spans) / len(ref_spans)
            tol = 7.5 if sp["size"] < 13.0 else y_tol
            if abs(yc - ref_yc) <= tol:
                g.append(sp)
                placed = True
                break
        if not placed:
            groups.append([sp])

    lines = []
    for g in groups:
        g.sort(key=lambda s: s["bbox"][0])
        ref_spans = [x for x in g if x["size"] >= 13.0] or g
        base_yc = sum((x["bbox"][1] + x["bbox"][3]) / 2.0 for x in ref_spans) / len(ref_spans)
        out_spans = []
        for s in g:
            if not s["text"]:
                continue
            sc = (s["bbox"][1] + s["bbox"][3]) / 2.0
            script = None
            if s["size"] < 12.8:
                if sc < base_yc - 1.5:
                    script = "sup"
                elif sc > base_yc + 1.5:
                    script = "sub"
            out_spans.append({
                "text": s["text"],
                "bold": s["bold"],
                "italic": s["italic"],
                "color": s["color"],
                "size": s["size"],
                "script": script,
                "bbox": s["bbox"],
            })
        full_text = "".join(s["text"] for s in out_spans)
        if full_text.strip():
            lines.append({
                "bbox": [
                    round(min(s["bbox"][0] for s in g), 2),
                    round(min(s["bbox"][1] for s in g), 2),
                    round(max(s["bbox"][2] for s in g), 2),
                    round(max(s["bbox"][3] for s in g), 2),
                ],
                "text": full_text,
                "spans": out_spans,
            })
    lines.sort(key=lambda l: l["bbox"][1])
    return lines


def group_rects_into_tables(
    filled_rects: list[dict[str, Any]],
    spans: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separa tabelas multi-célula (mesclando linhas alternadas cinza/branco) de blocos simples."""
    if not filled_rects:
        return [], []
    rects_sorted = sorted(filled_rects, key=lambda c: (c["bbox"][1], c["bbox"][0]))
    bands: list[dict[str, Any]] = []
    for rc in rects_sorted:
        ry0, ry1 = rc["bbox"][1], rc["bbox"][3]
        placed = False
        for b in reversed(bands):
            if abs(b["y0"] - ry0) <= 4.0 and abs(b["y1"] - ry1) <= 4.0:
                b["cells"].append(rc)
                b["x0"] = min(b["x0"], rc["bbox"][0])
                b["x1"] = max(b["x1"], rc["bbox"][2])
                b["y0"] = min(b["y0"], ry0)
                b["y1"] = max(b["y1"], ry1)
                placed = True
                break
        if not placed:
            bands.append({"x0": rc["bbox"][0], "y0": ry0, "x1": rc["bbox"][2], "y1": ry1, "cells": [rc]})
    for b in bands:
        b["cells"].sort(key=lambda c: c["bbox"][0])

    def has_intervening_prose(prev_b: dict[str, Any], next_b: dict[str, Any], min_x0: float, max_x1: float) -> bool:
        y_lo, y_hi = prev_b["y1"] + 0.5, next_b["y0"] - 0.5
        if y_hi <= y_lo:
            return False
        gap_spans = [sp for sp in spans if y_lo <= rect_center(sp["bbox"])[1] <= y_hi]
        if not gap_spans:
            return False
        gap_lines = group_spans_into_lines(gap_spans)
        for gl in gap_lines:
            t = gl["text"].strip()
            if re.match(r"^(Quadro\s+\d|Figura\s+\d|Exemplo\s+\d|Exercício|\d+\.\s+[A-ZÁÉÍÓÚ]|Tabela\s+\d|\d+\.\d+)", t):
                return True
            if (gl["bbox"][0] < min_x0 - 5.0 or gl["bbox"][2] > max_x1 + 15.0) and len(t) > 15:
                return True
        return (y_hi - y_lo) > 75.0 and len(gap_lines) >= 3

    groups: list[list[dict[str, Any]]] = []
    for b in bands:
        if len(b["cells"]) == 1:
            if groups:
                prev_g = groups[-1]
                prev_b = prev_g[-1]
                min_x0 = min(x["x0"] for x in prev_g)
                max_x1 = max(x["x1"] for x in prev_g)
                if (b["y0"] - prev_b["y1"]) <= 2.5 and b["x0"] >= min_x0 - 4 and b["x1"] <= max_x1 + 4 and len(prev_g) >= 2:
                    prev_g.append(b)
                    continue
            groups.append([b])
            continue

        if groups and len(groups[-1][-1]["cells"]) >= 2:
            prev_g = groups[-1]
            prev_b = prev_g[-1]
            min_x0 = min(min(x["x0"] for x in prev_g), b["x0"])
            max_x1 = max(max(x["x1"] for x in prev_g), b["x1"])
            overlap = min(prev_b["x1"], b["x1"]) - max(prev_b["x0"], b["x0"])
            width_ref = max(prev_b["x1"] - prev_b["x0"], b["x1"] - b["x0"], 1.0)
            gap = b["y0"] - prev_b["y1"]
            if overlap / width_ref >= 0.85 and -2.0 <= gap <= 85.0 and not has_intervening_prose(prev_b, b, min_x0, max_x1):
                prev_g.append(b)
                continue
        groups.append([b])

    tables, shaded = [], []
    for g in groups:
        all_cells = [c for b in g for c in b["cells"]]
        if len(g) == 1 and len(all_cells) == 1:
            shaded.append(all_cells[0])
        else:
            tables.append({
                "bbox": [
                    round(min(c["bbox"][0] for c in all_cells), 2),
                    round(min(c["bbox"][1] for c in all_cells), 2),
                    round(max(c["bbox"][2] for c in all_cells), 2),
                    round(max(c["bbox"][3] for c in all_cells), 2),
                ],
                "cells": all_cells,
            })
    tables.sort(key=lambda t: t["bbox"][1])
    shaded.sort(key=lambda s: s["bbox"][1])
    return tables, shaded


def build_table_grid(table_info: dict[str, Any], spans: list[dict[str, Any]], imgs: list[dict[str, Any]]) -> dict[str, Any]:
    """Constrói grade rows x cols combinando bandas cinza e intervalos brancos intermediários."""
    cells = table_info["cells"]

    def cluster_vals(vals: list[float], tol: float = 5.0) -> list[float]:
        clusters: list[list[float]] = []
        for v in sorted(vals):
            if not clusters or v - clusters[-1][-1] > tol:
                clusters.append([v])
            else:
                clusters[-1].append(v)
        return [round(sum(c) / len(c), 2) for c in clusters]

    y_tops = cluster_vals([c["bbox"][1] for c in cells], tol=5.0)
    cells_by_y0: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for c in cells:
        ri = min(range(len(y_tops)), key=lambda idx: abs(y_tops[idx] - c["bbox"][1]))
        cells_by_y0[ri].append(c)
    row_ranges = [
        (min(c["bbox"][1] for c in cells_by_y0[ri]), max(c["bbox"][3] for c in cells_by_y0[ri]))
        for ri in sorted(cells_by_y0)
    ]

    tb = table_info["bbox"]
    table_spans = [sp for sp in spans if point_in_rect(*rect_center(sp["bbox"]), tb, pad=3.0)]
    table_imgs = [im for im in imgs if point_in_rect(*rect_center(im["bbox"]), tb, pad=3.0)]

    merged_bands: list[tuple[float, float, bool]] = []
    cur_y = tb[1]
    for ry0, ry1 in sorted(row_ranges, key=lambda r: r[0]):
        if ry0 - cur_y > 8.0:
            gap_has = any(cur_y - 1 <= rect_center(sp["bbox"])[1] <= ry0 + 1 for sp in table_spans) or \
                      any(cur_y - 1 <= rect_center(im["bbox"])[1] <= ry0 + 1 for im in table_imgs)
            if gap_has:
                merged_bands.append((round(cur_y, 2), round(ry0, 2), False))
        merged_bands.append((round(ry0, 2), round(ry1, 2), True))
        cur_y = max(cur_y, ry1)
    if tb[3] - cur_y > 8.0:
        gap_has = any(cur_y - 1 <= rect_center(sp["bbox"])[1] <= tb[3] + 1 for sp in table_spans) or \
                  any(cur_y - 1 <= rect_center(im["bbox"])[1] <= tb[3] + 1 for im in table_imgs)
        if gap_has:
            merged_bands.append((round(cur_y, 2), round(tb[3], 2), False))

    best_row = sorted(max(cells_by_y0.values(), key=len), key=lambda c: c["bbox"][0])
    col_intervals = [(round(c["bbox"][0], 2), round(c["bbox"][2], 2)) for c in best_row]
    col_intervals[0] = (min(col_intervals[0][0], tb[0]), col_intervals[0][1])
    col_intervals[-1] = (col_intervals[-1][0], max(col_intervals[-1][1], tb[2]))

    rows_out = []
    for ry0, ry1, is_shaded in merged_bands:
        band_cells = [c for c in cells if abs(c["bbox"][1] - ry0) < 5.0 and abs(c["bbox"][3] - ry1) < 5.0]
        is_header = bool(band_cells) and all(c["is_header"] for c in band_cells)
        row_cols = (
            [(c["bbox"][0], c["bbox"][2]) for c in sorted(band_cells, key=lambda c: c["bbox"][0])]
            if band_cells and len(band_cells) != len(col_intervals)
            else col_intervals
        )
        row_cells = []
        for ci, (cx0, cx1) in enumerate(row_cols):
            covered = [k for k, (kx0, kx1) in enumerate(col_intervals) if min(cx1, kx1) - max(cx0, kx0) > 0.4 * (kx1 - kx0)]
            px0 = cx0 - (2.0 if ci > 0 else 4.0)
            px1 = cx1 + (2.0 if ci < len(row_cols) - 1 else 4.0)
            c_spans = [sp for sp in table_spans if px0 <= rect_center(sp["bbox"])[0] <= px1 and (ry0 - 1.5) <= rect_center(sp["bbox"])[1] <= (ry1 + 1.5)]
            c_imgs = [im for im in table_imgs if px0 <= rect_center(im["bbox"])[0] <= px1 and (ry0 - 1.5) <= rect_center(im["bbox"])[1] <= (ry1 + 1.5)]
            row_cells.append({
                "colspan": max(1, len(covered)),
                "lines": group_spans_into_lines(c_spans),
                "images": [im["asset"] for im in c_imgs],
                "is_header": is_header,
            })
        rows_out.append({"y0": ry0, "y1": ry1, "is_header": is_header, "is_shaded": is_shaded, "cells": row_cells})

    return {
        "type": "table",
        "bbox": tb,
        "ncols": len(col_intervals),
        "rows": rows_out,
        "used_span_ids": [sp["_id"] for sp in table_spans],
        "used_img_ids": [im["_id"] for im in table_imgs],
    }


def extract_pdf_to_ir(pdf_path: Path, work_dir: Path, toc_pages: list[int] | None = None) -> Path:
    """Extrai o PDF inteiro para <work_dir>/pages_ir.json e <work_dir>/media/."""
    work_dir.mkdir(parents=True, exist_ok=True)
    media_dir = work_dir / "media"
    ir_path = work_dir / "pages_ir.json"

    doc = fitz.open(str(pdf_path))
    _, img_placements = extract_unique_images(doc, media_dir)
    toc_page_set = {p - 1 for p in (toc_pages or []) if 1 <= p <= len(doc)}

    toc_links = []
    fn_links = []
    for pno in range(len(doc)):
        page = doc[pno]
        for lnk in page.get_links():
            if lnk.get("kind") != 1:
                continue
            entry = {
                "source_page": pno + 1,
                "source_bbox": [round(float(v), 2) for v in lnk["from"]],
                "target_page": lnk["page"] + 1,
                "target_y": round(float(lnk["to"].y), 2) if lnk.get("to") else 0.0,
            }
            if pno in toc_page_set:
                entry["title"] = " ".join(page.get_textbox(lnk["from"]).split())
                entry["level"] = 1 if lnk["from"].x0 < 80 else 2
                toc_links.append(entry)
            else:
                fn_links.append(entry)

    pages_out = []
    total_tables = total_shaded = total_boxes = 0

    for pno in range(len(doc)):
        page = doc[pno]
        pnum = pno + 1
        spans: list[dict[str, Any]] = []
        sid = 0
        for blk in page.get_text("dict")["blocks"]:
            if blk["type"] != 0:
                continue
            for ln in blk["lines"]:
                for sp in ln["spans"]:
                    if not sp["text"]:
                        continue
                    spans.append({
                        "_id": sid,
                        "text": sp["text"],
                        "bold": bool(sp["flags"] & 16) or ("Bold" in sp["font"]),
                        "italic": bool(sp["flags"] & 2) or ("Italic" in sp["font"]) or ("Ital" in sp["font"]),
                        "size": round(float(sp["size"]), 2),
                        "color": f"#{sp['color']:06x}",
                        "bbox": [round(float(v), 2) for v in sp["bbox"]],
                    })
                    sid += 1

        imgs = [dict(im, _id=iid) for iid, im in enumerate(img_placements.get(pnum, []))]
        tables_raw, shaded_raw = group_rects_into_tables(detect_filled_rects(page), spans)
        boxes = detect_bordered_boxes(page)

        used_span_ids: set[int] = set()
        used_img_ids: set[int] = set()
        elements: list[dict[str, Any]] = []

        for tinfo in tables_raw:
            t_elem = build_table_grid(tinfo, spans, imgs)
            used_span_ids.update(t_elem.pop("used_span_ids"))
            used_img_ids.update(t_elem.pop("used_img_ids"))
            elements.append(t_elem)
            total_tables += 1

        for sinfo in shaded_raw:
            sb = sinfo["bbox"]
            sb_spans = [sp for sp in spans if sp["_id"] not in used_span_ids and point_in_rect(*rect_center(sp["bbox"]), sb, pad=2.0)]
            if sb_spans:
                used_span_ids.update(sp["_id"] for sp in sb_spans)
                elements.append({"type": "shaded_block", "bbox": sb, "fill": sinfo["fill"], "lines": group_spans_into_lines(sb_spans)})
                total_shaded += 1

        for binfo in boxes:
            bb = binfo["bbox"]
            bb_spans = [sp for sp in spans if sp["_id"] not in used_span_ids and point_in_rect(*rect_center(sp["bbox"]), bb, pad=2.0)]
            if bb_spans:
                used_span_ids.update(sp["_id"] for sp in bb_spans)
                elements.append({
                    "type": "box",
                    "bbox": bb,
                    "closed_top": binfo["closed_top"],
                    "closed_bottom": binfo["closed_bottom"],
                    "lines": group_spans_into_lines(bb_spans),
                })
                total_boxes += 1

        for im in imgs:
            if im["_id"] not in used_img_ids:
                elements.append({"type": "image", "bbox": im["bbox"], "image": {k: v for k, v in im.items() if k != "_id"}})

        for ln in group_spans_into_lines([sp for sp in spans if sp["_id"] not in used_span_ids]):
            elements.append({"type": "line", "bbox": ln["bbox"], "text": ln["text"], "spans": ln["spans"]})

        elements.sort(key=lambda e: (e["bbox"][1], e["bbox"][0]))
        pages_out.append({"page": pnum, "elements": elements})

    unique_assets = {im["asset"] for p_imgs in img_placements.values() for im in p_imgs}
    payload = {
        "page_count": len(doc),
        "toc_links": toc_links,
        "footnote_links": fn_links,
        "pages": pages_out,
    }
    ir_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"IR: {ir_path} | Pages: {len(doc)} | Unique images: {len(unique_assets)} | Tables: {total_tables} | Shaded: {total_shaded} | Boxes: {total_boxes}")
    return ir_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Extrai estrutura geométrica e imagens únicas de um PDF para JSON IR.")
    parser.add_argument("--pdf", default=os.environ.get("PDF_PATH"), required=not os.environ.get("PDF_PATH"), help="Caminho do PDF-fonte.")
    parser.add_argument("--work-dir", default=os.environ.get("WORK_DIR", "work"), help="Diretório para pages_ir.json e media/.")
    parser.add_argument("--config", default=os.environ.get("BOOK_CONFIG"), help="Opcional: JSON com toc_source_pages.")
    args = parser.parse_args()

    toc_pages: list[int] = []
    if args.config:
        cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
        toc_pages = cfg.get("toc_source_pages", [])
    extract_pdf_to_ir(Path(args.pdf), Path(args.work_dir), toc_pages=toc_pages)


if __name__ == "__main__":
    main()
