"""찾아핑 시연 서버. 실행: run_demo.bat (또는 .venv\\Scripts\\python app.py) -> http://127.0.0.1:8000"""
import os
import shutil
import tempfile
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent

# .env 의 ANTHROPIC_API_KEY (M3 용, 없어도 됨)
envf = HERE / ".env"
if envf.exists():
    for line in envf.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            if v.strip():  # 빈 칸은 기본값을 쓴다
                os.environ.setdefault(k.strip(), v.strip())

import datetime  # noqa: E402
import secrets  # noqa: E402
from urllib.parse import urlsplit, urlunsplit  # noqa: E402

from fastapi import Request  # noqa: E402

from engine_image import ImageEngine  # noqa: E402
from engine_site import RUNS, SiteJobs  # noqa: E402

app = FastAPI()
jobs = SiteJobs()
img = ImageEngine()
lock = threading.Lock()

# ---------- 공개 서버용 보호 (DEMO_PASSWORD 가 비어 있으면 로컬처럼 전부 열림) ----------
PASSWORD = os.environ.get("DEMO_PASSWORD", "").strip()
TOKEN = secrets.token_hex(16)  # 서버를 켤 때마다 새로 만든다
M3_DAILY_LIMIT = int(os.environ.get("M3_DAILY_LIMIT", "50"))
MAX_MINUTES = float(os.environ.get("SCAN_MAX_MINUTES", "5"))
MAX_PAGES = int(os.environ.get("SCAN_MAX_PAGES", "300"))
MAX_UPLOAD = 10 * 1024 * 1024
# 비밀번호 없이 열리는 곳: 첫 화면·화면 파일, 상태·로그인, 가상 사이트(검사기가 이 주소를 연다)
OPEN_PREFIXES = ("/api/status", "/api/login", "/testsite")


def _authed(request: Request) -> bool:
    return not PASSWORD or secrets.compare_digest(request.cookies.get("demo_auth", ""), TOKEN)


@app.middleware("http")
async def guard(request: Request, call_next):
    p = request.url.path
    is_open = p == "/" or p.startswith(OPEN_PREFIXES) or (p.startswith("/static/") and not p.startswith("/static/samples/"))
    if not is_open and not _authed(request):
        return JSONResponse({"detail": "시연 비밀번호가 필요합니다"}, status_code=401)
    return await call_next(request)


class LoginReq(BaseModel):
    password: str


@app.post("/api/login")
def login(r: LoginReq):
    if PASSWORD and not secrets.compare_digest(r.password, PASSWORD):
        raise HTTPException(401, "비밀번호가 틀렸습니다")
    resp = JSONResponse({"ok": True})
    resp.set_cookie("demo_auth", TOKEN, httponly=True, samesite="lax", max_age=7 * 24 * 3600)
    return resp


# M3(Claude) 하루 호출 상한: 공개 주소에서 API 비용이 끝없이 나가지 않게
_m3_count = {"day": None, "n": 0}
_m3_lock = threading.Lock()
_ask_m3_orig = img.ask_m3


def _ask_m3_limited(path, text):
    today = datetime.date.today().isoformat()
    with _m3_lock:
        if _m3_count["day"] != today:
            _m3_count.update(day=today, n=0)
        if _m3_count["n"] >= M3_DAILY_LIMIT:
            return {"ok": False, "error": f"오늘 M3 호출 상한({M3_DAILY_LIMIT}번)에 닿음"}
        _m3_count["n"] += 1
    return _ask_m3_orig(path, text)


img.ask_m3 = _ask_m3_limited


def _load():
    try:
        img.load()
    except Exception as e:  # 이미지 모델이 안 떠도 사이트 검사는 된다
        img.err = f"{type(e).__name__}: {e}"
        print("[이미지 모델 불러오기 실패]", img.err)


threading.Thread(target=_load, daemon=True).start()


class ScanReq(BaseModel):
    url: str
    minutes: float = 5
    max_pages: int = 300


@app.post("/api/scan")
def scan(r: ScanReq, request: Request):
    if not r.url.startswith(("http://", "https://")):
        raise HTTPException(400, "http:// 또는 https:// 로 시작하는 주소를 넣어 주세요")
    # 이 서버의 가상 사이트는 127.0.0.1 로 연다. 서버의 Edge 가 자기 공인 IP 주소를 막는다(EC2, net::ERR_BLOCKED_BY_CLIENT)
    u = urlsplit(r.url)
    if u.path.startswith("/testsite") and u.hostname == request.url.hostname:
        r.url = urlunsplit(("http", f"127.0.0.1:{os.environ.get('PORT', '8000')}", u.path, u.query, ""))
    if any(j["status"] == "running" for j in jobs.jobs.values()):
        raise HTTPException(409, "다른 검사가 돌고 있습니다. 끝난 뒤 다시 눌러 주세요")
    minutes = min(max(r.minutes, 0.5), MAX_MINUTES)
    pages = min(max(r.max_pages, 1), MAX_PAGES)
    return {"id": jobs.start(r.url, minutes, pages)}


@app.get("/api/scan/{jid}")
def scan_status(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404)
    return j


@app.get("/api/status")
def status(request: Request):
    return {"image_ready": img.ready, "image_error": img.err, "m3_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "auth_required": bool(PASSWORD), "authed": _authed(request), "max_minutes": MAX_MINUTES}


@app.post("/api/image")
def image(file: UploadFile = File(...), use_m3: bool = Form(True)):
    if not img.ready:
        raise HTTPException(503, img.err or "이미지 모델을 불러오는 중입니다. 잠시 뒤 다시 눌러 주세요")
    suf = Path(file.filename or "x.png").suffix.lower() or ".png"
    if suf not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        raise HTTPException(400, "이미지 파일(PNG·JPG·GIF·WEBP)만 받습니다")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suf, dir=HERE / "runs") as tmp:
        shutil.copyfileobj(file.file, tmp)
        path = tmp.name
    if os.path.getsize(path) > MAX_UPLOAD:
        os.unlink(path)
        raise HTTPException(413, "10MB 이하 이미지만 받습니다")
    try:
        with lock:
            out = img.predict(path, use_m3=use_m3)
        out["filename"] = file.filename
        return JSONResponse(out)
    finally:
        os.unlink(path)


class TextReq(BaseModel):
    text: str


MAX_TEXT = 5000


@app.post("/api/text")
def text_check(r: TextReq):
    if not img.ready:
        raise HTTPException(503, img.err or "모델을 불러오는 중입니다. 잠시 뒤 다시 눌러 주세요")
    t = r.text.strip()
    if not t:
        raise HTTPException(400, "검사할 글을 넣어 주세요")
    if len(t) > MAX_TEXT:
        raise HTTPException(413, f"글은 {MAX_TEXT:,}자까지 받습니다")
    with lock:
        return JSONResponse(img.predict_text(t))


@app.get("/api/samples")
def samples():
    d = HERE / "static" / "samples"
    return sorted(p.name for p in d.glob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")) if d.exists() else []


RUNS.mkdir(exist_ok=True)
app.mount("/runs", StaticFiles(directory=RUNS), name="runs")
app.mount("/testsite", StaticFiles(directory=HERE / "testsite", html=True), name="testsite")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


if __name__ == "__main__":
    # 로컬은 127.0.0.1:8000. 서버에서는 HOST=0.0.0.0 (그리고 DEMO_PASSWORD) 를 .env 에 넣는다
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))
