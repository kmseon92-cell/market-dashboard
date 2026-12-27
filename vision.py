"""2027 비전보드 화면 (2026-12-28 Dave 요청). app.py 상단 전환 버튼에서만 호출된다.

⚠️ 이 리포는 공개다. 사진·목표 등 개인 내용은 절대 여기 커밋하지 말 것.
내용은 비공개 리포에서 읽는다 — Streamlit secrets:
  VISION_REPO  = "owner/repo"
  VISION_TOKEN = 그 리포만 Contents 읽기 권한을 준 fine-grained PAT
비공개 리포 구조: vision.json + photos/*
  {"slogan": "...", "cards": [{"photo": "a.jpg", "area": "여행", "goal": "...", "progress": 30}]}
photo·progress(0~100)는 생략 가능.
"""
import base64
import html
import io
import json
import urllib.parse
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

EXAMPLE = {
    "slogan": "2027년 한 줄 슬로건 자리",
    "cards": [{"area": a, "goal": "사진과 목표를 넣을 자리"}
              for a in ("투자", "커리어", "건강", "가족", "여행", "배움")],
}

CSS = """<style>
.vb-head{text-align:center;padding:8px 0 22px}
.vb-slogan{font-size:2rem;font-weight:800;line-height:1.3}
.vb-dday{opacity:.65;margin-top:6px}
.vb-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.vb-card{position:relative;aspect-ratio:4/5;border-radius:16px;overflow:hidden;
  background:linear-gradient(145deg,#475569,#1e293b)}
.vb-card img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.vb-text{position:absolute;left:0;right:0;bottom:0;padding:60px 16px 16px;color:#fff;
  background:linear-gradient(transparent,rgba(0,0,0,.8))}
.vb-area{font-size:.85rem;opacity:.85}
.vb-goal{font-size:1.2rem;font-weight:700;line-height:1.35}
.vb-bar{height:6px;border-radius:3px;background:rgba(255,255,255,.3);margin-top:10px}
.vb-bar div{height:100%;border-radius:3px;background:#facc15}
</style>"""


def _secret(name: str) -> str:
    try:
        return st.secrets.get(name, "")
    except Exception:  # secrets.toml 자체가 없는 로컬 환경
        return ""


def _get(path: str) -> bytes:
    url = (f"https://api.github.com/repos/{_secret('VISION_REPO')}/contents/"
           + urllib.parse.quote(path))
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {_secret('VISION_TOKEN')}",
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "vision-board",
    })
    return urllib.request.urlopen(req, timeout=10).read()


@st.cache_data(ttl=300, show_spinner=False)
def _load_board() -> dict:
    return json.loads(_get("vision.json"))


@st.cache_data(ttl=86400, max_entries=60, show_spinner=False)
def _photo_uri(name: str) -> str:
    """폰 사진 원본은 수 MB라 회전 보정 후 축소해서 인라인."""
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(_get(f"photos/{name}")))).convert("RGB")
    img.thumbnail((900, 1100))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _dday(today: date) -> str:
    if today < date(2027, 1, 1):
        return f"2027년 시작까지 {(date(2027, 1, 1) - today).days}일"
    return f"2027년 남은 날 {max((date(2027, 12, 31) - today).days, 0)}일"


def _card_html(card: dict, failed: list) -> str:
    img = ""
    if card.get("photo"):
        try:
            img = f'<img src="{_photo_uri(card["photo"])}" alt="">'
        except Exception:
            failed.append(card["photo"])
    bar = ""
    if card.get("progress") is not None:
        pct = min(max(float(card["progress"]), 0), 100)
        bar = f'<div class="vb-bar"><div style="width:{pct:.0f}%"></div></div>'
    return (f'<div class="vb-card">{img}<div class="vb-text">'
            f'<div class="vb-area">{html.escape(card.get("area", ""))}</div>'
            f'<div class="vb-goal">{html.escape(card.get("goal", ""))}</div>{bar}</div></div>')


def render() -> None:
    board = EXAMPLE
    if _secret("VISION_REPO") and _secret("VISION_TOKEN"):
        if not _secret("APP_PASSWORD"):
            st.error("비번이 설정돼 있지 않아서 비전보드 내용을 숨겼어")
            return
        try:
            board = _load_board()
        except Exception as e:
            st.error(f"비전보드 내용을 못 불러왔어 ({type(e).__name__})")
            return
    else:
        st.caption("예시 화면이야. 비공개 저장소를 연결하면 실제 내용이 나와.")

    failed: list = []
    cards = "".join(_card_html(c, failed) for c in board.get("cards", []))
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    st.markdown(
        f'{CSS}<div class="vb-head"><div class="vb-slogan">'
        f'{html.escape(board.get("slogan", ""))}</div>'
        f'<div class="vb-dday">{_dday(today)}</div></div>'
        f'<div class="vb-grid">{cards}</div>', unsafe_allow_html=True)
    if failed:
        st.warning("못 불러온 사진: " + ", ".join(failed))
