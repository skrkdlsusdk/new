# server/xml/hwpx_redaction.py
# - RULES(dict/list) 정규화
# - 하이픈/대시/공백 보존
# - HWPX: 모든 xml 파트 순회, 문단/런 계열은 그룹화 처리 + 단독 텍스트 노드까지 처리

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

logger = logging.getLogger("hwpx_redaction")
logger.setLevel(logging.INFO)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
    logger.addHandler(ch)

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

# 로컬명 얻기
def _lname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag

# 문단/런 그룹 후보 로컬명 집합
TEXT_NODE_NAMES = {"t", "text", "char", "span"}
PARA_NAMES = {"p", "para", "paragraph", "run", "r", "line"}

def _process_xml_generic(path: str, mask=DEFAULT_MASK) -> int:
    try:
        tree = ET.parse(path)
    except Exception:
        return 0
    root = tree.getroot()
    changed = False
    total = 0

    # 1) 문단/런 수준 그룹화: para류 하위의 텍스트 노드들을 모아서 처리
    for el in root.iter():
        lname = _lname(el.tag).lower()
        if lname not in PARA_NAMES:
            continue
        # 하위 텍스트태그 수집
        nodes = []
        for tnode in el.iter():
            ln = _lname(tnode.tag).lower()
            if ln in TEXT_NODE_NAMES and (tnode.text or ""):
                nodes.append([tnode, tnode.text or ""])
        if not nodes:
            continue
        joined = "".join(txt for _n, txt in nodes)
        spans = _find_matches(joined)
        if not spans:
            continue
        _apply_replacements_to_nodes(nodes, spans, mask=mask)
        total += len(spans)
        changed = True

    # 2) 개별 텍스트 노드 단독 처리(그룹화에 안 잡힌 나머지)
    singles = []
    for tnode in root.iter():
        ln = _lname(tnode.tag).lower()
        if ln in TEXT_NODE_NAMES and (tnode.text or ""):
            singles.append(tnode)
    for t in singles:
        text = t.text or ""
        spans = _find_matches(text)
        if not spans:
            continue
        arr = list(text)
        mchar = (mask or DEFAULT_MASK)[0]
        for s, e in spans:
            piece = "".join(arr[s:e])
            arr[s:e] = list(_mask_piece(piece, mchar))
        t.text = "".join(arr)
        total += len(spans)
        changed = True

    if changed:
        tree.write(path, encoding="utf-8", xml_declaration=True)
    return total

def redact_hwpx(input_hwpx: str, output_hwpx: str, mask: str = DEFAULT_MASK):
    tmpdir = input_hwpx + "_unzip"
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir)
    os.makedirs(tmpdir, exist_ok=True)

    with zipfile.ZipFile(input_hwpx, "r") as z:
        z.extractall(tmpdir)

    total = 0
    # HWPX는 패키지 내부에 contents*.xml 등 여러 XML이 존재 → 전수 처리
    for base, _dirs, files in os.walk(tmpdir):
        for f in files:
            if not f.endswith(".xml"):
                continue
            path = os.path.join(base, f)
            add = _process_xml_generic(path, mask=mask)
            if add:
                logger.info("[HWPX] %s redacted(+%d)", os.path.relpath(path, tmpdir), add)
                total += add

    logger.info("[HWPX] total redacted groups=%d", total)

    if os.path.exists(output_hwpx):
        os.remove(output_hwpx)
    with zipfile.ZipFile(output_hwpx, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _dirs, files in os.walk(tmpdir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, tmpdir).replace(os.sep, "/")
                z.write(full, rel)

    shutil.rmtree(tmpdir, ignore_errors=True)
    logger.info("[HWPX] DONE: %s", output_hwpx)
