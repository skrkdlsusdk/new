# server/routes/demo.py
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

PAGE = """
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8" />
  <title>Redaction Demo</title>
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <style>
    body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif; line-height: 1.4; padding: 24px; max-width: 820px; margin: 0 auto; }
    h1 { font-size: 20px; margin-bottom: 12px; }
    label { display:block; margin: 12px 0 6px; font-weight: 600; }
    input[type="file"], select, input[type="text"] { padding: 8px; font-size: 14px; }
    button { padding: 10px 16px; font-size: 14px; cursor: pointer; }
    .row { display:flex; gap:12px; align-items:center; flex-wrap: wrap; }
    .hint { color:#666; font-size:13px; }
    #log { margin-top: 14px; font-size: 13px; white-space: pre-wrap; color:#333; }
    .ok { color: #0a7a0a; }
    .err { color: #b30000; }
  </style>
</head>
<body>
  <h1>레닥션 데모 (PDF + DOCX/PPTX/XLSX/HWPX)</h1>

  <div class="row">
    <div>
      <label for="fmt">파일 형식</label>
      <select id="fmt">
        <option value="pdf">PDF</option>
        <option value="docx">DOCX</option>
        <option value="pptx">PPTX</option>
        <option value="xlsx">XLSX</option>
        <option value="hwpx">HWPX</option>
      </select>
    </div>
    <div>
      <label for="mask">마스킹 문자</label>
      <input id="mask" type="text" value="*" maxlength="2" style="width:80px" />
      <div class="hint">예: *, # (첫 글자 사용)</div>
    </div>
  </div>

  <label for="file">검사할 파일</label>
  <input id="file" type="file" accept=".pdf,.docx,.pptx,.xlsx,.hwpx" />

  <div style="margin-top:16px;">
    <button id="btn">레닥션 실행</button>
  </div>

  <div id="log"></div>

  <script>
    const fmtSel = document.getElementById('fmt');
    const fileInp = document.getElementById('file');
    const maskInp = document.getElementById('mask');
    const log = document.getElementById('log');
    const btn = document.getElementById('btn');

    function setAccept() {
      const v = fmtSel.value;
      let accept = "";
      if (v === "pdf") accept = ".pdf";
      if (v === "docx") accept = ".docx";
      if (v === "pptx") accept = ".pptx";
      if (v === "xlsx") accept = ".xlsx";
      if (v === "hwpx") accept = ".hwpx";
      fileInp.setAttribute("accept", accept);
    }
    fmtSel.addEventListener('change', setAccept);
    setAccept();

    function logMsg(msg, cls="") {
      log.innerHTML = '<div class="'+cls+'">'+msg+'</div>';
    }

    btn.addEventListener('click', async () => {
      const fmt = fmtSel.value;
      const f = fileInp.files[0];
      const mask = (maskInp.value || "*").slice(0,1);

      if (!f) { logMsg("파일을 선택하세요.", "err"); return; }

      let url = "";
      if (fmt === "pdf") {
        url = "/redactions/apply";
      } else {
        url = "/xml/" + fmt + "/apply";
      }

      const fd = new FormData();
      fd.append("file", f, f.name);
      fd.append("mask", mask);

      logMsg("요청 전송 중...", "");

      try {
        const resp = await fetch(url, { method: "POST", body: fd });
        if (!resp.ok) {
          const text = await resp.text();
          logMsg("실패: " + resp.status + " " + text, "err");
          return;
        }
        // 파일명 추출
        let filename = (f.name.replace(/\\.[^.]+$/, "")) + "_redacted";
        if (fmt === "pdf") filename += ".pdf";
        if (fmt === "docx") filename += ".docx";
        if (fmt === "pptx") filename += ".pptx";
        if (fmt === "xlsx") filename += ".xlsx";
        if (fmt === "hwpx") filename += ".hwpx";

        const cd = resp.headers.get("Content-Disposition");
        if (cd) {
          const m = cd.match(/filename="?([^"]+)"?/i);
          if (m) filename = m[1];
        }

        const blob = await resp.blob();
        const urlObj = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = urlObj;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(urlObj);

        logMsg("완료: " + filename + " 을(를) 다운로드했습니다.", "ok");
      } catch (e) {
        logMsg("에러: " + e, "err");
      }
    });
  </script>
</body>
</html>
"""

@router.get("/demo", response_class=HTMLResponse)
async def demo():
    return HTMLResponse(PAGE)
