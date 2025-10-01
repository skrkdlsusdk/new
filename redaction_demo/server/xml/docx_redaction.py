# server/xml/docx_redaction.py
# - RULES(dict/list 모두) 정규화
# - 하이픈/대시/공백 보존 마스킹
# - Word 주요 파트 처리:
#   word/document.xml, word/header*.xml, word/footer*.xml,
#   word/footnotes.xml, word/endnotes.xml, word/comments*.xml
#   + drawings/charts 내부 a:t 텍스트까지 처리

import os
import re
import zipfile
import shutil
import logging
import xml.etree.ElementTree as ET
from typing import List, Tuple

from ..redac_rules_xml import RULES, DEFAULT_MASK
from ..validators_xml import (
    is_valid_rrn, is_valid_fgn, is_valid_email,
    is_valid_phone_mobile, is_valid_phone_city,
    is_valid_card, is_valid_driver_license,
)

logger = logging.getLogger("docx_redaction")
logger.setLevel(logging.INFO)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
    logger.addHandler(ch)

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}

# 보존 문자: 하이픈/대시류 + 공백/NBSP
KEEP_CHARS = {"-", "‐", "-", "–", "—", " ", "\u00A0"}

# ── RULES 정규화(dict/list 모두 허용) ─────────────────────────
_VALIDATOR_BY_NAME = {
    "rrn": is_valid_rrn,
    "fgn": is_valid_fgn,
    "email": is_valid_email,
    "phone_mobile": is_valid_phone_mobile,
    "phone_city": is_valid_phone_city,
    "card": is_valid_card,
    "driver_license": is_valid_driver_license,
    "passport": (lambda v, _=None: True),
}

def _rules_map():
    R = RULES
    if isinstance(R, dict):
        return R
    if isinstance(R, list):
        out = {}
        for it in R:
            name = it.get("name")
            pat = it.get("regex")
            if not name or not pat:
                continue
            try:
                rgx = re.compile(pat)
            except re.error:
                continue
            out[name] = {"regex": rgx, "validator": _VALIDATOR_BY_NAME.get(name, lambda v, _=None: True)}
        return out
    raise TypeError("RULES must be dict or list")
RULES_MAP = _rules_map()

# ── 공통 유틸 ────────────────────────────────────────────────
def _merge_overlaps(spans: List[Tuple[int, int]]):
    if not spans:
        return []
    spans = sorted(spans)
    merged = [spans[0]]
    for s, e in spans[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged

def _mask_piece(piece: str, mask_char: str) -> str:
    return "".join(ch if ch in KEEP_CHARS else mask_char for ch in piece)

def _apply_replacements_to_nodes(nodes, spans, mask=DEFAULT_MASK):
    if not spans or not nodes:
        return
    mask_char = (mask or DEFAULT_MASK)[0]

    # 전역 오프셋
    offsets, acc = [], 0
    for _node, txt in nodes:
        offsets.append((acc, acc + len(txt)))
        acc += len(txt)

    # 각 span을 노드 텍스트 범위에 맞춰 마스킹
    for s, e in spans:
        i = 0
        while i < len(nodes) and e > s:
            node, txt = nodes[i]
            ns, ne = offsets[i]
            if ne <= s:
                i += 1; continue
            if ns >= e:
                break
            ls = max(ns, s) - ns
            le = max(0, min(ne, e) - ns)
            if ls < le:
                piece = txt[ls:le]
                nodes[i][1] = txt[:ls] + _mask_piece(piece, mask_char) + txt[le:]
            i += 1

    for node, new_text in nodes:
        node.text = new_text

def _find_matches(text: str):
    res = []
    if not text:
        return res
    for name, rule in RULES_MAP.items():
        rgx = rule["regex"]
        validator = rule["validator"]
        for m in rgx.finditer(text):
            val = m.group(0)
            ok = False
            try:
                ok = bool(validator(val))
            except Exception:
                ok = False
            if ok:
                res.append((m.start(), m.end()))
    return _merge_overlaps(res)

def _rezip_dir(tmpdir: str, out_path: str):
    if os.path.exists(out_path):
        os.remove(out_path)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(tmpdir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, tmpdir).replace(os.sep, "/")
                z.write(full, rel)

# ── DOCX 텍스트 수집/처리 ──────────────────────────────────
def _collect_runs_in_paragraph(p):
    """
    <w:p> 내부의 모든 <w:r>/<w:t>를 순서대로 수집하여
    분절跨 텍스트도 하나로 붙여서 처리 가능하게 함.
    """
    nodes = []
    for r in p.findall(".//w:r", NS):
        t = r.find(".//w:t", NS)
        if t is not None:
            nodes.append([t, t.text or ""])
    return nodes

def _process_word_doc_xml(path: str, mask=DEFAULT_MASK) -> int:
    if not os.path.exists(path):
        return 0
    tree = ET.parse(path)
    root = tree.getroot()
    changed = False
    total = 0
    for p in root.findall(".//w:p", NS):
        nodes = _collect_runs_in_paragraph(p)
        if not nodes:
            continue
        joined = "".join(txt for _n, txt in nodes)
        spans = _find_matches(joined)
        if not spans:
            continue
        _apply_replacements_to_nodes(nodes, spans, mask=mask)
        total += len(spans)
        changed = True
    if changed:
        tree.write(path, encoding="utf-8", xml_declaration=True)
    return total

def _process_word_parts(tmpdir: str, mask=DEFAULT_MASK) -> int:
    total = 0
    # 본문 + 머리글/바닥글/주석류
    targets = [
        "word/document.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
    ]
    # headers/footers/comments (와일드카드)
    word_dir = os.path.join(tmpdir, "word")
    if os.path.isdir(word_dir):
        for f in os.listdir(word_dir):
            if f.startswith(("header", "footer", "comments")) and f.endswith(".xml"):
                targets.append(f"word/{f}")

    for rel in targets:
        path = os.path.join(tmpdir, rel)
        total += _process_word_doc_xml(path, mask=mask)
        if total:
            logger.info("[docx] %s redacted(+%d)", rel, total)

    return total

def _process_word_drawings_and_charts(tmpdir: str, mask=DEFAULT_MASK) -> int:
    total = 0
    # drawings: word/drawings/*.xml  (텍스트는 <a:p>/<a:r>/<a:t>)
    drw_dir = os.path.join(tmpdir, "word", "drawings")
    if os.path.isdir(drw_dir):
        for fname in sorted(os.listdir(drw_dir)):
            if not fname.endswith(".xml"):
                continue
            fpath = os.path.join(drw_dir, fname)
            try:
                tree = ET.parse(fpath)
                root = tree.getroot()
            except Exception:
                continue
            changed = False
            for p in root.findall(".//a:p", NS):
                nodes = []
                for r in p.findall("./a:r", NS):
                    t = r.find("./a:t", NS)
                    if t is not None:
                        nodes.append([t, t.text or ""])
                if not nodes:
                    # 다른 구조: 문단 내부 모든 a:t 단독 처리
                    for t in p.findall(".//a:t", NS):
                        if t.text:
                            nodes.append([t, t.text])
                if not nodes:
                    continue
                joined = "".join(txt for _n, txt in nodes)
                spans = _find_matches(joined)
                if not spans:
                    continue
                _apply_replacements_to_nodes(nodes, spans, mask=mask)
                total += len(spans)
                changed = True
            if changed:
                tree.write(fpath, encoding="utf-8", xml_declaration=True)
                logger.info("[docx-drawing] %s redacted", fname)

    # charts: word/charts/*.xml  (텍스트는 대부분 <a:t>)
    charts_dir = os.path.join(tmpdir, "word", "charts")
    if os.path.isdir(charts_dir):
        for fname in sorted(os.listdir(charts_dir)):
            if not fname.endswith(".xml"):
                continue
            fpath = os.path.join(charts_dir, fname)
            try:
                tree = ET.parse(fpath)
                root = tree.getroot()
            except Exception:
                continue
            changed = False
            # chart 내부 텍스트태그(a:t) 전수 처리
            nodes = [[t, t.text or ""] for t in root.findall(".//a:t", NS) if (t.text or "")]
            if nodes:
                joined = "".join(txt for _n, txt in nodes)
                spans = _find_matches(joined)
                if spans:
                    _apply_replacements_to_nodes(nodes, spans, mask=mask)
                    changed = True
                    total += len(spans)
            if changed:
                tree.write(fpath, encoding="utf-8", xml_declaration=True)
                logger.info("[docx-chart] %s redacted", fname)

    return total

# ── 공개 함수 ───────────────────────────────────────────────
def redact_docx(input_docx: str, output_docx: str, mask: str = DEFAULT_MASK):
    tmpdir = input_docx + "_unzip"
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir)
    os.makedirs(tmpdir, exist_ok=True)

    with zipfile.ZipFile(input_docx, "r") as z:
        z.extractall(tmpdir)

    total = 0
    total += _process_word_parts(tmpdir, mask=mask)
    total += _process_word_drawings_and_charts(tmpdir, mask=mask)
    logger.info("[DOCX] total redacted groups=%d", total)

    # 재압축
    if os.path.exists(output_docx):
        os.remove(output_docx)
    with zipfile.ZipFile(output_docx, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(tmpdir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, tmpdir).replace(os.sep, "/")
                z.write(full, rel)

    shutil.rmtree(tmpdir, ignore_errors=True)
    logger.info("[DOCX] DONE: %s", output_docx)
