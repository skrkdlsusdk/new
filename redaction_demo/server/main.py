# server/main.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# 기존 라우터들
from .routes import text            # (선택) 텍스트 관련 라우터가 있다면
from .routes import redaction       # PDF 레닥션 라우터
# 새로 추가된 XML 라우터
from .routes import xml as xml_routes
from .routes import demo as demo_routes

app = FastAPI(title="Redaction Server")

# (선택) CORS — 프런트엔드 데모/개발 편의를 위해 전체 허용
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # 배포 시에는 구체 도메인으로 제한 권장
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 헬스체크
@app.get("/health")
async def health():
    return {"ok": True}

# 라우터 등록
# 순서는 크게 중요하지 않지만, 의존성 없는 라우터부터 나열하는 걸 권장
app.include_router(text.router)
app.include_router(redaction.router)     # /redactions/detect, /redactions/apply (PDF)
app.include_router(xml_routes.router) 
app.include_router(demo_routes.router)# /xml/{fmt}/apply (docx/pptx/xlsx/hwpx)
