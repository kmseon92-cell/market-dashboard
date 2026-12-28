"""2027 비전보드 화면 (2026-12-28 Dave 요청). app.py 상단 전환 버튼에서만 호출된다.

⚠️ 이 리포는 공개다. 사진·목표 등 개인 내용은 절대 여기 커밋하지 말 것.
내용은 비공개 리포에서 읽는다 — Streamlit secrets:
  VISION_REPO  = "owner/repo"
  VISION_TOKEN = 그 리포만 Contents 읽기 권한을 준 fine-grained PAT
비공개 리포 구조: vision.json + photos/*
  {"slogan": "...", "center": {"photo": "house.webp"},
   "items": [{"photo": "a.jpg", "text": "캡션"}, {"text": "문구", "style": "pink"}, {}]}
items는 SLOTS 순서대로 콜라주 자리에 들어간다({} = 빈 자리). "pos": [x,y,w,h,각도]로 개별 지정, "top": true면 가운데 사진보다 위. "size": 글자 크기(보드 너비 %).
PC(900px↑)는 "wide": [x,y,w,h,각도](16:9 보드 기준 %)·"wide_size"·"wide_z"로 가로 배치, wide 없는 칸은 PC에서 숨김.
로컬에서는 secrets가 없으면 ../vision-board/ (루트 .gitignore)를 읽는다.
"""
import base64
import html
import io
import json
import os
import urllib.parse
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

EXAMPLE = {"slogan": "2027", "center": {}, "items": []}
LOCAL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vision-board")

# 콜라주 자리 (x%, y%, 너비%, 높이%, 기울기°) — 일부러 크기·각도를 어긋나게, 서로 살짝 겹치게
CENTER = (26, 29, 48, 44.7, 0)
SLOTS = [
    (-1, -1, 21, 21, -1), (18, 0, 30, 13, 1), (46, -1, 29, 32, 0), (73, -1, 28, 20, 1.5),
    (-1, 18, 20, 19, 1.5), (17, 12, 31, 19, -2), (71, 17, 31, 18, 4),
    (-1, 35, 29, 19, -1.5), (-1, 52, 28, 13, 1), (72, 33, 29, 23, -1),
    (71, 54, 30, 20, 1.5), (-1, 63, 29, 38, 0), (24, 71, 27, 15, -2),
    (50, 71, 26, 30, 1), (74, 72, 27, 29, -1),
]
SMALL_SLOT = (26, 85, 24.5, 17, 1)  # 마지막 틈
BLANKS = ("#d6cfc4", "#c9d3d6", "#e3d5d0", "#c5cdbd", "#dcd8d2")

CSS = """<style>
@import url("https://fonts.googleapis.com/css2?family=Gowun+Batang:wght@700&display=swap");
.vb-head{text-align:center;padding:0 0 14px}
.vb-slogan{font-size:2rem;font-weight:800;line-height:1.3}
.vb-dday{opacity:.65}
.vb-wrap{max-width:920px;margin:0 auto;container-type:inline-size}
.vb-board{position:relative;aspect-ratio:4/5;overflow:hidden;background:#efeae4}
.vb-board{--u:1cqw}
.vb-item{position:absolute;left:var(--x);top:var(--y);width:var(--w);height:var(--h);
  transform:rotate(var(--r));z-index:var(--z);overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.22);
  display:flex;align-items:center;justify-content:center}
.vb-item img{width:100%;height:100%;object-fit:cover;display:block}
.vb-cap{position:absolute;left:0;bottom:0;background:#fff;color:#111;padding:.3em .6em;
  font-size:calc(1.9*var(--u));font-weight:600}
.vb-txt{padding:6% 9%;text-align:center;line-height:1.25;font-size:calc(2.6*var(--u))}
.vb-s-gray{background:#dfe3e6;color:#333}.vb-s-gray .vb-txt{font-weight:800;text-transform:uppercase}
.vb-s-type{background:#fff;color:#111}.vb-s-type .vb-txt{font:700 calc(6.4*var(--u))/1 "Courier New",monospace}
.vb-s-bold{background:#fff;color:#000}.vb-s-bold .vb-txt{font-size:calc(4.2*var(--u));font-weight:900}
.vb-s-pink{background:#f3d9d5;color:#3b2c2a}.vb-s-pink .vb-txt{font-family:Georgia,serif;font-size:calc(2.8*var(--u))}
.vb-s-rose{background:#f1efed;color:#a87870}
.vb-s-rose .vb-txt{font-family:Georgia,serif;font-size:calc(4.2*var(--u));font-weight:700;text-align:left}
.vb-s-strip{background:#fff;color:#111}
.vb-s-strip .vb-txt{padding:0;-webkit-text-stroke:.045em currentColor;paint-order:stroke fill;white-space:nowrap;font:700 calc(2.35*var(--u))/1 "Gowun Batang",Georgia,AppleMyungjo,Batang,serif}
.vb-s-green{background:#4f6b45;color:#fff}.vb-s-green .vb-txt{font-family:Georgia,serif}
.vb-txt[style*="--fs"]{font-size:calc(var(--fs)*var(--u))!important}
/* PC: 가로 콜라주(wide 좌표), 한 화면에 들어오게 높이 기준으로 폭 제한. 폰은 세로 유지 */
@media (min-width:900px){
.vb-has-wide .vb-head{display:flex;gap:14px;justify-content:center;align-items:baseline;padding-bottom:18px}
.vb-has-wide .vb-wrap{max-width:max(800px,min(100%,calc((100vh - 235px)*1.7778)))}
.vb-has-wide .vb-board{aspect-ratio:16/9;overflow:visible;background:none;--u:.667cqw}
.vb-has-wide .vb-item{left:var(--wx);top:var(--wy);width:var(--ww);height:var(--wh);
  transform:rotate(var(--wr));z-index:var(--wz)}
.vb-has-wide .vb-nowide{display:none}
.vb-has-wide .vb-txt[style*="--ws"]{font-size:calc(var(--ws)*var(--u))!important}
}
</style>"""


def _secret(name: str) -> str:
    try:
        return st.secrets.get(name, "")
    except Exception:  # secrets.toml 자체가 없는 로컬 환경
        return ""


def _get(path: str) -> bytes:
    if not _secret("VISION_TOKEN"):
        with open(os.path.join(LOCAL_DIR, path), "rb") as f:
            return f.read()
    url = (f"https://api.github.com/repos/{_secret('VISION_REPO')}/contents/"
           + urllib.parse.quote(path))
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {_secret('VISION_TOKEN')}",
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "vision-board",
    })
    return urllib.request.urlopen(req, timeout=10).read()


@st.cache_data(ttl=10, show_spinner=False)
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


def _item_html(item: dict, pos, z: int, failed: list) -> str:
    x, y, w, h, rot = item.get("pos") or pos
    inner, cls, bg = "", "", f"background:{BLANKS[z % len(BLANKS)]};"
    text = html.escape(item.get("text", ""))
    if item.get("photo"):
        try:
            inner = f'<img src="{_photo_uri(item["photo"])}" alt="">'
        except Exception:
            failed.append(item["photo"])
        if text:
            inner += f'<div class="vb-cap">{text}</div>'
    elif text:
        fs, ws = item.get("size"), item.get("wide_size") or item.get("size")
        size = (f' style="{f"--fs:{float(fs)};" if fs else ""}{f"--ws:{float(ws)}" if ws else ""}"'
                if fs or ws else "")
        inner, bg = f'<div class="vb-txt"{size}>{text}</div>', ""
        style = item.get("style")
        cls = " vb-s-" + (style if style in ("gray", "type", "bold", "pink", "rose", "green", "strip") else "pink")
    pos_css = f"--x:{x}%;--y:{y}%;--w:{w}%;--h:{h}%;--r:{rot}deg;--z:{z};"
    wide = item.get("wide")
    if wide:
        wx, wy, ww, wh, wr = wide
        pos_css += (f"--wx:{wx}%;--wy:{wy}%;--ww:{ww}%;--wh:{wh}%;--wr:{wr}deg;"
                    f"--wz:{item.get('wide_z', z)};")
    else:
        cls += " vb-nowide"
    return f'<div class="vb-item{cls}" style="{pos_css}{bg}">{inner}</div>'


def render() -> None:
    board = EXAMPLE
    connected = _secret("VISION_REPO") and _secret("VISION_TOKEN")
    if connected or os.path.exists(os.path.join(LOCAL_DIR, "vision.json")):
        if connected and not _secret("APP_PASSWORD"):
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
    slots = SLOTS + [SMALL_SLOT]
    items = list(board.get("items", []))
    items += [{}] * (len(slots) - len(items))
    pieces = "".join(_item_html(it, slots[i % len(slots)], 60 + i if it.get("top") else i + 1, failed)
                     for i, it in enumerate(items))
    pieces += _item_html(board.get("center") or {}, CENTER, 50, failed)  # 가운데가 항상 맨 위
    root = "vb-has-wide" if any(it.get("wide") for it in items) else ""
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    st.markdown(
        f'{CSS}<div class="{root}"><div class="vb-head"><div class="vb-slogan">'
        f'{html.escape(board.get("slogan", ""))}</div>'
        f'<div class="vb-dday">{_dday(today)}</div></div>'
        f'<div class="vb-wrap"><div class="vb-board">{pieces}</div></div></div>', unsafe_allow_html=True)
    if failed:
        st.warning("못 불러온 사진: " + ", ".join(failed))
