# server/xml/pptx_redaction.py
# - RULES(dict/list) 정규화
# - 하이픈/대시/공백 보존
# - PPTX 파트 처리:
#   ppt/slides/slide*.xml, ppt/notesSlides/notesSlide*.xml,
#   ppt/slideMasters/*.xml, ppt/slideLayouts/*.xml,
#   ppt/charts/*.xml (a:t)

import os
import re
import zipfile
import shutil
import logging
import xml.etree.ElementTree as ET

from ..redac_rules_xml import RULES, DEFAULT_MASK
from ..validators_xml import (
    is_valid_rrn, is_valid_fgn, is_valid_email,
    is_valid_phone_mobile, is_valid_phone_city,
    is_valid_card, is_valid_driver_license,
)

logger = logging.getLogger("pptx_redaction")
logger.setLevel(logging.INFO)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
    logger.addHandler(ch)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}

KEEP_CHARS = {"-", "‐", "-", "–", "—", " ", "\u00A0"}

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

def _merge_overlaps(spans):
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
    offsets, acc = [], 0
    for _n, txt in nodes:
        offsets.append((acc, acc + len(txt)))
        acc += len(txt)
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
    for n, new in nodes:
        n.text = new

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

def _process_a_paragraphs(tree: ET.ElementTree, mask=DEFAULT_MASK) -> int:
    root = tree.getroot()
    changed = False
    total = 0
    for p in root.findall(".//a:p", NS):
        nodes = []
        for r in p.findall("./a:r", NS):
            t = r.find("./a:t", NS)
            if t is not None:
                nodes.append([t, t.text or ""])
        if not nodes:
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
        return total
    return 0

def _process_dir(tmpdir: str, rel_dir: str, mask=DEFAULT_MASK) -> int:
    count = 0
    d = os.path.join(tmpdir, rel_dir)
    if not os.path.isdir(d):
        return 0
    for fname in sorted(os.listdir(d)):
        if not fname.endswith(".xml"):
            continue
        fpath = os.path.join(d, fname)
        try:
            tree = ET.parse(fpath)
        except Exception:
            continue
        added = _process_a_paragraphs(tree, mask=mask)
        if added:
            tree.write(fpath, encoding="utf-8", xml_declaration=True)
            logger.info("[pptx] %s/%s redacted(+%d)", rel_dir, fname, added)
            count += added
    return count

def redact_pptx(input_pptx: str, output_pptx: str, mask: str = DEFAULT_MASK):
    tmpdir = input_pptx + "_unzip"
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir)
    os.makedirs(tmpdir, exist_ok=True)

    with zipfile.ZipFile(input_pptx, "r") as z:
        z.extractall(tmpdir)

    total = 0
    total += _process_dir(tmpdir, "ppt/slides", mask=mask)
    total += _process_dir(tmpdir, "ppt/notesSlides", mask=mask)
    total += _process_dir(tmpdir, "ppt/slideMasters", mask=mask)
    total += _process_dir(tmpdir, "ppt/slideLayouts", mask=mask)

    # charts 텍스트 (a:t)
    charts_dir = os.path.join(tmpdir, "ppt/charts")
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
            nodes = [[t, t.text or ""] for t in root.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}t") if (t.text or "")]
            if not nodes:
                continue
            joined = "".join(txt for _n, txt in nodes)
            spans = _find_matches(joined)
            if not spans:
                continue
            _apply_replacements_to_nodes(nodes, spans, mask=mask)
            tree.write(fpath, encoding="utf-8", xml_declaration=True)
            add = len(spans)
            total += add
            logger.info("[pptx-charts] %s redacted(+%d)", fname, add)

    logger.info("[PPTX] total redacted groups=%d", total)

    if os.path.exists(output_pptx):
        os.remove(output_pptx)
    with zipfile.ZipFile(output_pptx, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(tmpdir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, tmpdir).replace(os.sep, "/")
                z.write(full, rel)

    shutil.rmtree(tmpdir, ignore_errors=True)
    logger.info("[PPTX] DONE: %s", output_pptx)
