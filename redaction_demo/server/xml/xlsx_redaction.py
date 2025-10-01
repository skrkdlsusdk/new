# server/xml/xlsx_redaction.py
# - RULES가 dict/list여도 동작하도록 정규화
# - 하이픈/대시/공백 보존 마스킹
# - sharedStrings, inlineStr, t="str", drawings 텍스트까지 처리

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

logger = logging.getLogger("xlsx_redaction")
logger.setLevel(logging.INFO)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
    logger.addHandler(ch)

NS = {
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}

# 보존 문자: 하이픈/대시류 + 공백
KEEP_CHARS = {"-", "‐", "-", "–", "—", " ", "\u00A0"}  # U+2010, U+2011, U+2013, U+2014, NBSP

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
            except Exception as e:
                logger.debug("[validator err] %s val=%r err=%s", name, val, e)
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

# ── 수집 유틸 ────────────────────────────────────────────────
def _collect_nodes_shared_string(si):
    nodes = []
    runs = si.findall("./s:r", NS)
    if runs:
        for r in runs:
            t = r.find("./s:t", NS)
            if t is not None:
                nodes.append([t, t.text or ""])
        return nodes
    t = si.find("./s:t", NS)
    if t is not None:
        nodes.append([t, t.text or ""])
    return nodes

def _collect_nodes_inline_str(cell):
    nodes = []
    is_el = cell.find("./s:is", NS)
    if is_el is None:
        return nodes
    runs = is_el.findall("./s:r", NS)
    if runs:
        for r in runs:
            t = r.find("./s:t", NS)
            if t is not None:
                nodes.append([t, t.text or ""])
        return nodes
    t = is_el.find("./s:t", NS)
    if t is not None:
        nodes.append([t, t.text or ""])
    return nodes

# ── 처리기: sharedStrings.xml ───────────────────────────────
def _process_shared_strings(tmpdir: str, mask=DEFAULT_MASK) -> int:
    path = os.path.join(tmpdir, "xl", "sharedStrings.xml")
    if not os.path.exists(path):
        return 0
    tree = ET.parse(path)
    root = tree.getroot()
    total = 0
    changed = False
    for si in root.findall("./s:si", NS):
        nodes = _collect_nodes_shared_string(si)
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
        logger.info("[sharedStrings] redacted=%d", total)
    return total

# ── 처리기: 시트 inlineStr ──────────────────────────────────
def _process_sheets_inline(tmpdir: str, mask=DEFAULT_MASK) -> int:
    ws_dir = os.path.join(tmpdir, "xl", "worksheets")
    if not os.path.isdir(ws_dir):
        return 0
    total = 0
    for fname in sorted(os.listdir(ws_dir)):
        if not (fname.startswith("sheet") and fname.endswith(".xml")):
            continue
        fpath = os.path.join(ws_dir, fname)
        tree = ET.parse(fpath)
        root = tree.getroot()
        changed = False
        for c in root.findall(".//s:c", NS):
            if c.get("t") != "inlineStr":
                continue
            nodes = _collect_nodes_inline_str(c)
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
            logger.info("[sheet-inline] %s redacted", fname)
    return total

# ── 처리기: 시트 t="str" 의 <v> ────────────────────────────
def _process_sheets_t_str(tmpdir: str, mask=DEFAULT_MASK) -> int:
    ws_dir = os.path.join(tmpdir, "xl", "worksheets")
    if not os.path.isdir(ws_dir):
        return 0
    total = 0
    for fname in sorted(os.listdir(ws_dir)):
        if not (fname.startswith("sheet") and fname.endswith(".xml")):
            continue
        fpath = os.path.join(ws_dir, fname)
        tree = ET.parse(fpath)
        root = tree.getroot()
        changed = False
        for c in root.findall(".//s:c[@t='str']", NS):
            v = c.find("./s:v", NS)
            if v is None or not (v.text or ""):
                continue
            text = v.text
            spans = _find_matches(text)
            if not spans:
                continue
            arr = list(text)
            mchar = (mask or DEFAULT_MASK)[0]
            for s, e in spans:
                piece = "".join(arr[s:e])
                piece_masked = _mask_piece(piece, mchar)
                arr[s:e] = list(piece_masked)
            v.text = "".join(arr)
            total += len(spans)
            changed = True
        if changed:
            tree.write(fpath, encoding="utf-8", xml_declaration=True)
            logger.info("[sheet-t=str] %s redacted", fname)
    return total

# ── 처리기: 도형/텍스트박스 텍스트 ─────────────────────────
def _process_drawings_text(tmpdir: str, mask=DEFAULT_MASK) -> int:
    drw_dir = os.path.join(tmpdir, "xl", "drawings")
    if not os.path.isdir(drw_dir):
        return 0
    total = 0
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
        # 각 문단(<a:p>) 단위로 run들을 합쳐서 처리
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
            logger.info("[drawing] %s redacted", fname)
    return total

# ── 공개 함수 ───────────────────────────────────────────────
def redact_xlsx(input_xlsx: str, output_xlsx: str, mask: str = DEFAULT_MASK):
    tmpdir = input_xlsx + "_unzip"
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir)
    os.makedirs(tmpdir, exist_ok=True)

    with zipfile.ZipFile(input_xlsx, "r") as z:
        z.extractall(tmpdir)

    total = 0
    total += _process_shared_strings(tmpdir, mask=mask)
    total += _process_sheets_inline(tmpdir, mask=mask)
    total += _process_sheets_t_str(tmpdir, mask=mask)
    total += _process_drawings_text(tmpdir, mask=mask)
    logger.info("Total redacted groups: %d", total)

    # 재압축
    if os.path.exists(output_xlsx):
        os.remove(output_xlsx)
    with zipfile.ZipFile(output_xlsx, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(tmpdir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, tmpdir).replace(os.sep, "/")
                z.write(full, rel)

    shutil.rmtree(tmpdir, ignore_errors=True)
    logger.info("[DONE] Saved: %s", output_xlsx)
