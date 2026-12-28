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
보드 밑 "아침 타자"는 style이 strip인 문구를 순서대로 따라 치는 칸(기록은 그 브라우저 localStorage에만 저장).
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
.vb-s-strip .vb-txt{padding:0;-webkit-text-stroke:.028em currentColor;paint-order:stroke fill;white-space:nowrap;font:700 calc(2.35*var(--u))/1 "Gowun Batang",Georgia,AppleMyungjo,Batang,serif}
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
.vt{max-width:760px;margin:34px auto 60px;padding:26px 24px;background:#fff;color:#111;border-radius:14px;
  box-shadow:0 2px 14px rgba(0,0,0,.18);text-align:center}
.vt-top{display:flex;justify-content:space-between;font-size:.9rem;color:#777;margin-bottom:16px}
.vt-line{font:700 clamp(1.05rem,3.4vw,1.55rem)/1.7 "Gowun Batang",AppleMyungjo,Batang,serif;color:#c4beb6;word-break:keep-all}
.vt-line .ok{color:#111}.vt-line .no{color:#d33;background:#fde4e4}.vt-line .now{border-bottom:2px solid #a87870}
.vt-in{width:100%;box-sizing:border-box;margin-top:14px;padding:12px 14px;border:1.5px solid #d8d2ca;border-radius:10px;
  background:#faf8f5;color:#111;text-align:center;font:400 max(16px,1.1rem)/1.5 "Gowun Batang",serif;outline:none}
.vt-in:focus{border-color:#a87870}
.vt-msg{min-height:1.6em;margin-top:12px;color:#7a5a54}
.vt-btn{margin:10px 5px 0;padding:8px 16px;border:1px solid #d8d2ca;border-radius:999px;background:#fff;color:#111;cursor:pointer}
.vt [hidden]{display:none!important}
</style>"""

TYPING_HTML = """<div class="vt" id="vt" data-lines="__LINES__">
<div class="vt-top"><span id="vt-step"></span><span id="vt-streak"></span></div>
<div class="vt-line" id="vt-line"></div>
<input class="vt-in" id="vt-in" type="text" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" placeholder="위 문장을 따라 쳐봐">
<div class="vt-msg" id="vt-msg"></div>
<button class="vt-btn" id="vt-again" hidden>한 번 더</button><button class="vt-btn" id="vt-dash" hidden>대시보드로 →</button>
</div>
<script>
(() => {
  const $ = id => document.getElementById(id), box = $("vt");
  if (!box || box.dataset.on) return;
  box.dataset.on = "1";
  const lines = JSON.parse(box.dataset.lines), inp = $("vt-in"), KEY = "vb-typing";
  const day = back => new Date(Date.now() - back * 864e5).toLocaleDateString("sv-SE", {timeZone: "Asia/Seoul"});
  const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } };
  const hangul = c => /[\u3131-\u3163\uac00-\ud7a3]/.test(c);
  // 두벌식 타수: 겹모음·겹받침은 2타
  const strokes = t => [...t].reduce((n, c) => {
    const k = c.charCodeAt(0) - 0xac00;
    if (k < 0 || k > 11171) return n + 1;
    const v = Math.floor(k / 28) % 21, f = k % 28;
    return n + 1 + ([9,10,11,14,15,16,19].includes(v) ? 2 : 1) + (f ? ([3,5,6,9,10,11,12,13,14,15,18].includes(f) ? 2 : 1) : 0);
  }, 0);
  let step = 0, t0 = 0, ms = 0, keys = 0;
  const streak = () => {
    const days = new Set(load().days || []);
    let n = 0, i = days.has(day(0)) ? 0 : 1;
    while (days.has(day(i))) { n++; i++; }
    $("vt-streak").textContent = n ? "🔥 " + n + "일 연속" : "";
    return n;
  };
  const draw = () => {
    const want = [...lines[step]], got = [...inp.value];
    $("vt-line").replaceChildren(...want.map((c, i) => {
      const s = document.createElement("span");
      s.textContent = c;
      if (i < got.length) {
        // 마지막 한글은 아직 조합 중일 수 있어 틀림 표시를 미룬다
        if (got[i] === c) s.className = "ok";
        else s.className = i === got.length - 1 && hangul(got[i]) ? "now" : "no";
      } else if (i === got.length) s.className = "now";
      return s;
    }));
    $("vt-step").textContent = "아침 타자 " + (step + 1) + " / " + lines.length;
  };
  const finish = () => {
    const d = load(), speed = Math.round(keys / (ms / 60000)), best = speed > (d.best || 0);
    d.days = [...new Set([...(d.days || []), day(0)])].slice(-800);
    d.best = Math.max(d.best || 0, speed);
    try { localStorage.setItem(KEY, JSON.stringify(d)); } catch (e) {}
    streak();
    inp.hidden = true; inp.blur();
    $("vt-step").textContent = "오늘 완료 ✅";
    $("vt-line").replaceChildren(...lines.map(l => {
      const e = document.createElement("div"); e.className = "ok"; e.textContent = l; return e; }));
    $("vt-msg").textContent = "분당 " + speed + "타" + (best ? " · 최고 기록!" : " · 최고 " + d.best + "타");
    $("vt-again").hidden = $("vt-dash").hidden = false;
  };
  const check = composing => {
    if (inp.value && !t0) t0 = performance.now();
    draw();
    if (composing || inp.value.trimEnd() !== lines[step]) return;
    ms += Math.max(performance.now() - t0, 1); keys += strokes(lines[step]); t0 = 0;
    inp.value = "";
    if (++step < lines.length) draw(); else finish();
  };
  const start = () => {
    step = ms = keys = t0 = 0; inp.value = ""; inp.hidden = false;
    $("vt-again").hidden = $("vt-dash").hidden = true;
    $("vt-msg").textContent = (load().days || []).includes(day(0)) ? "오늘은 이미 했어 👍" : "";
    draw(); streak();
  };
  inp.addEventListener("input", e => check(e.isComposing));
  inp.addEventListener("compositionend", () => check(false));
  inp.addEventListener("paste", e => { e.preventDefault(); $("vt-msg").textContent = "붙여넣기는 반칙 ㅋㅋ"; });
  $("vt-again").addEventListener("click", () => { start(); inp.focus(); });
  $("vt-dash").addEventListener("click", () => { const r = document.querySelector('[data-testid="stRadio"] input[type=radio]'); if (r) r.click(); });
  start();
  if (innerWidth >= 900) inp.focus({preventScroll: true});
})();
</script>"""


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
    lines = [" ".join(it["text"].split()) for it in items if it.get("style") == "strip" and it.get("text")]
    if lines:
        st.html(TYPING_HTML.replace("__LINES__", html.escape(json.dumps(lines, ensure_ascii=False))),
                unsafe_allow_javascript=True)
