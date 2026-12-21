"""The house scenes: motion graphics in the reference look, built from a sentence.

Each builder returns a scene for ``browser.render``: black ground with a soft vignette,
one idea per frame, small mono labels in the film's accent colour, thin rules that draw
on, type that arrives a word at a time, and one slow eased camera move over the whole
shot. Every word on screen comes from the sentence being spoken; nothing is invented.

These run with no AI key. With Claude or a paid Gemini configured, ``author`` asks the
model to write a scene of its own for the sentence, using these as its examples, and
falls back to them when the model's scene does not pass its checks.

Captions are burned low in the frame, so every builder keeps its content above
``SAFE_BOTTOM``.
"""

# ruff: noqa: E501, ASYNC240
from __future__ import annotations

import html
import json
import re
from typing import Any

SAFE_BOTTOM = 860
CAMERAS = ("push", "drift_left", "pull", "rise", "drift_right")
KINDS = ("quote", "document", "figure", "calendar", "timeline", "network")

MONTHS = (
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
)  # fmt: skip
_MONTH = "|".join(m.capitalize() for m in MONTHS)
_DATE = re.compile(
    rf"\b(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{_MONTH}),?(?:\s+(?P<y1>\d{{4}}))?"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y2>\d{{4}}))?"
    rf"|(?P<m3>{_MONTH})\s+(?:of\s+)?(?P<y3>\d{{4}}))\b"
)
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
_FIGURE = re.compile(
    r"(?P<pre>[$£€]|KSh\s?|Sh\s?)?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<suf>%|percent|million|billion|trillion|thousand))?"
    r"(?:\s(?P<unit>shillings|dollars|pounds|euros|people|years|days|hours|miles|"
    r"kilometres|kilometers|times|tickets|votes|deaths|pages|documents))?",
    re.I,
)
_QUOTE = re.compile(r"[“\"]([^”\"]{16,260})[”\"]")
_PAPER = re.compile(
    r"\b(memo|memorandum|ruling|filing|motion|indictment|affidavit|report|letter|email|"
    r"statement|order|opinion|complaint|autopsy|transcript|contract|warrant|verdict|"
    r"lawsuit|petition|decree|testimony|audit)\b",
    re.I,
)

HOUSE_CSS = """
.vignette{position:absolute;inset:0;background:radial-gradient(ellipse at 38% 44%,#16161b 0%,#08080a 55%,#020203 100%)}
.paper-ground{position:absolute;inset:0;background:radial-gradient(ellipse at 50% 40%,#f6f5f1 0%,#e4e2dc 70%,#cfccc4 100%)}
.ghost{position:absolute;left:96px;top:70px;font:700 300px/1 'Inter';color:#fff;opacity:.045;letter-spacing:-12px}
.label{position:absolute;left:120px;top:236px;font:500 19px/1 'JetBrains Mono';letter-spacing:5px;color:var(--accent);white-space:nowrap}
.rule{position:absolute;left:120px;top:274px;width:720px;height:1px;background:#3a3a40;transform-origin:0 50%}
.foot{position:absolute;font:500 15px/1 'JetBrains Mono';letter-spacing:4px;color:var(--accent);white-space:nowrap}
.dim{color:#8a8a92}
.w{display:inline-block;white-space:pre}
"""


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _words(text: str) -> str:
    return "".join(f"<span class='w'>{esc(word)} </span>" for word in text.split())


def _accent(rgb: Any) -> str:
    try:
        r, g, b = (max(0, min(255, int(c))) for c in tuple(rgb)[:3])
    except (TypeError, ValueError):
        return "#e8833a"
    # Near-white or near-black accents vanish on this ground.
    if max(r, g, b) < 90 or min(r, g, b) > 215:
        return "#e8833a"
    return f"#{r:02x}{g:02x}{b:02x}"


def _camera(move: str) -> str:
    """One eased move over the whole shot; the stage is the camera."""
    moves = {
        "push": "tl.fromTo(stage,{scale:1},{scale:1.07,duration:DURATION,ease:'sine.inOut'},0);",
        "pull": "tl.fromTo(stage,{scale:1.08},{scale:1.005,duration:DURATION,ease:'sine.inOut'},0);",
        "drift_left": "tl.fromTo(stage,{scale:1.05,x:26},{scale:1.05,x:-26,duration:DURATION,"
        "ease:'sine.inOut'},0);",
        "drift_right": "tl.fromTo(stage,{scale:1.05,x:-26},{scale:1.05,x:26,duration:DURATION,"
        "ease:'sine.inOut'},0);",
        "rise": "tl.fromTo(stage,{scale:1.05,y:18},{scale:1.05,y:-18,duration:DURATION,"
        "ease:'sine.inOut'},0);",
    }  # fmt: skip
    return moves.get(move, moves["push"])


def _frame(label: str, ghost: str, *, light: bool = False) -> str:
    ground = "paper-ground" if light else "vignette"
    return (
        f"<div class='{ground}'></div><div class='ghost'>{esc(ghost)}</div>"
        f"<div class='label'>{esc(label.upper())}</div><div class='rule'></div>"
    )


_INTRO = (
    "gsap.set('.label,.ghost',{opacity:0});gsap.set('.rule',{scaleX:0});"
    "tl.to('.ghost',{opacity:.045,duration:1},0);tl.to('.label',{opacity:1,duration:.5},.1);"
    "tl.to('.rule',{scaleX:1,duration:.8,ease:'power3.inOut'},.18);"
)


def _scene(kind: str, body: str, css: str, js: str, accent: Any, camera: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "camera": camera,
        "html": body,
        "css": f"#stage{{--accent:{_accent(accent)}}}" + HOUSE_CSS + css,
        "js": _camera(camera) + _INTRO + js,
    }


def quote(*, text: str, speaker: str, label: str, ghost: str, accent: Any = None,
          camera: str = "push") -> dict[str, Any]:  # fmt: skip
    size = 68 if len(text) <= 80 else 54 if len(text) <= 150 else 42
    bars = "".join("<i></i>" for _ in range(72))
    body = (
        _frame(label, ghost)
        + f"<div class='q' style='font-size:{size}px'><span class='w mark'>“</span>{_words(text)}"
        "</div>"
        + (f"<div class='who'>{esc(speaker.upper())}</div>" if speaker else "")
        + f"<div class='wave'>{bars}</div>"
    )
    css = (
        ".q{position:absolute;left:120px;top:330px;width:1480px;font-family:'Inter';"
        "font-weight:400;line-height:1.32;letter-spacing:-.4px;color:#f4f4f2}"
        ".q .mark{color:#6c6c74}"
        ".who{position:absolute;left:120px;top:730px;font:500 17px/1 'JetBrains Mono';"
        "letter-spacing:5px;color:#8a8a92}"
        ".wave{position:absolute;left:120px;top:780px;width:1480px;height:56px;display:flex;"
        "align-items:center;gap:7px}"
        ".wave i{flex:1;height:56px;background:var(--accent);opacity:.85;transform:scaleY(.08)}"
    )
    js = (
        "const ws=gsap.utils.toArray('.q .w');gsap.set(ws,{opacity:0,y:10});"
        "gsap.set('.who,.wave',{opacity:0});"
        "const span=Math.max(1,DURATION*.62);const each=span/ws.length;"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.28},.55+i*each));"
        "tl.to('.wave',{opacity:1,duration:.4},.45);tl.to('.who',{opacity:1,duration:.5},.9);"
        "gsap.utils.toArray('.wave i').forEach((b,i)=>{"
        "const h=.18+.82*Math.abs(Math.sin(i*1.7)*Math.cos(i*.37+1));"
        "const d=.16+.12*Math.abs(Math.sin(i*2.3));"
        "const n=Math.max(1,Math.floor((span)/d));"
        "tl.to(b,{scaleY:h,duration:d,repeat:n,yoyo:true,ease:'sine.inOut'},.5+(i%9)*.03);"
        "tl.to(b,{scaleY:.08,duration:.3},.6+span+.2);});"
    )
    return _scene("quote", body, css, js, accent, camera)


def split_figure(text: str) -> dict[str, Any] | None:
    """The sentence's most telling number, as (prefix, value, suffix) for a count-up."""
    best: tuple[float, re.Match[str]] | None = None
    for match in _FIGURE.finditer(text):
        raw = match.group("num")
        value = float(raw.replace(",", ""))
        pre, suf, unit = match.group("pre"), match.group("suf"), match.group("unit")
        if not (pre or suf or unit) and ("," not in raw or value < 1000):
            continue  # a bare small number or a year says little on its own
        if _YEAR.fullmatch(raw) and not (pre or suf or unit):
            continue
        weight = value * {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}.get(
            (suf or "").lower(), 1
        ) + (1e3 if pre else 0)
        if best is None or weight > best[0]:
            best = (weight, match)
    if best is None:
        return None
    match = best[1]
    raw = match.group("num")
    suffix = match.group("suf") or ""
    return {
        "prefix": (match.group("pre") or "").strip(),
        "value": float(raw.replace(",", "")),
        "decimals": len(raw.split(".")[1]) if "." in raw else 0,
        "suffix": "%" if suffix.lower() in {"%", "percent"} else suffix.lower(),
        "unit": (match.group("unit") or "").lower(),
        "shown": match.group(0).strip(),
    }


def figure(*, text: str, number: dict[str, Any], label: str, ghost: str, accent: Any = None,
           camera: str = "push") -> dict[str, Any]:  # fmt: skip
    suffix = number["suffix"]
    tail = suffix if suffix == "%" else f" {suffix}" if suffix else ""
    ticks = "".join("<i></i>" for _ in range(41))
    body = (
        _frame(label, ghost)
        + "<div class='num'><span class='pre'></span><span class='val'>0</span>"
        f"<span class='suf'>{esc(tail)}</span></div>"
        + (f"<div class='unit'>{esc(number['unit'].upper())}</div>" if number["unit"] else "")
        + f"<div class='scale'>{ticks}<b></b></div>"
        + f"<div class='line'>{_words(text)}</div>"
    )
    long = len(f"{number['prefix']}{number['value']:,.0f}{tail}") > 9
    css = (
        f".num{{position:absolute;left:112px;top:316px;font:600 {168 if long else 216}px/1 'Inter';"
        "letter-spacing:-6px;color:#f6f6f4;white-space:nowrap;font-variant-numeric:tabular-nums}"
        ".num .suf{font-size:.42em;letter-spacing:-1px;color:#b9b9be;font-weight:500}"
        ".unit{position:absolute;left:124px;top:556px;font:500 19px/1 'JetBrains Mono';"
        "letter-spacing:6px;color:var(--accent)}"
        ".scale{position:absolute;left:120px;top:612px;width:1240px;height:22px;display:flex;"
        "justify-content:space-between;align-items:flex-end}"
        ".scale i{width:1px;height:10px;background:#4a4a52}.scale i:nth-child(5n+1){height:22px}"
        ".scale b{position:absolute;left:0;bottom:-7px;height:2px;width:100%;"
        "background:var(--accent);transform-origin:0 50%;transform:scaleX(0)}"
        ".line{position:absolute;left:120px;top:672px;width:1280px;font:400 38px/1.36 'Inter';"
        "color:#9c9ca4;letter-spacing:-.2px;max-height:160px;overflow:hidden}"
    )
    js = (
        f"const N={json.dumps(number['value'])},D={int(number['decimals'])},"
        f"P={json.dumps(number['prefix'])};"
        "const val=document.querySelector('.val');document.querySelector('.pre').textContent=P;"
        "const fmt=v=>v.toLocaleString('en-US',{minimumFractionDigits:D,maximumFractionDigits:D});"
        "const o={v:0};gsap.set('.num,.unit,.scale',{opacity:0});"
        "const ws=gsap.utils.toArray('.line .w');gsap.set(ws,{opacity:0,y:8});"
        "const run=Math.min(2.2,Math.max(.9,DURATION*.32));"
        "tl.fromTo('.num',{opacity:0,y:26},{opacity:1,y:0,duration:.5},.5);"
        "tl.to(o,{v:N,duration:run,ease:'power3.out',"
        "onUpdate:()=>{val.textContent=fmt(o.v);}},.55);"
        "tl.to('.scale',{opacity:1,duration:.3},.6);"
        "tl.to('.scale b',{scaleX:1,duration:run,ease:'power3.out'},.6);"
        "tl.to('.unit',{opacity:1,duration:.4},.55+run*.6);"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.25},.75+run*.5+i*.045));"
    )
    return _scene("figure", body, css, js, accent, camera)


def split_date(text: str) -> dict[str, str] | None:
    match = _DATE.search(text)
    if not match:
        return None
    day = match.group("d1") or match.group("d2") or ""
    month = match.group("m1") or match.group("m2") or match.group("m3") or ""
    year = match.group("y1") or match.group("y2") or match.group("y3") or ""
    if not day and not year:
        return None
    return {"day": day, "month": month, "year": year, "shown": match.group(0)}


def calendar(*, text: str, date: dict[str, str], label: str, ghost: str, accent: Any = None,
             camera: str = "push") -> dict[str, Any]:  # fmt: skip
    big = f"{int(date['day']):02d}" if date["day"] else date["month"][:3].upper()
    under = " ".join(
        part for part in ((date["month"][:3].upper() if date["day"] else ""), date["year"]) if part
    )
    body = (
        _frame(label, ghost)
        + f"<div class='line'>{_words(text)}</div>"
        + "<div class='card'><div class='hole'></div>"
        + f"<div class='big'>{esc(big)}</div><div class='under'>{esc(under)}</div></div>"
        + f"<div class='foot' style='left:1396px;top:770px'>{esc(date['shown'].upper())}</div>"
    )
    css = (
        ".line{position:absolute;left:120px;top:330px;width:1080px;font:400 54px/1.34 'Inter';"
        "letter-spacing:-.4px;color:#f4f4f2;max-height:440px;overflow:hidden}"
        ".card{position:absolute;left:1396px;top:300px;width:380px;height:440px;background:#f2f1ed;"
        "color:#0b0b0d;box-shadow:0 30px 80px rgba(0,0,0,.6);transform-origin:50% 0;"
        "display:flex;flex-direction:column;align-items:center;justify-content:center}"
        ".hole{position:absolute;top:0;left:0;right:0;height:46px;background:var(--accent)}"
        f".big{{font:600 {210 if date['day'] else 132}px/1 'Inter';letter-spacing:-8px;"
        "margin-top:34px}"
        ".under{margin-top:18px;font:500 26px/1 'JetBrains Mono';letter-spacing:8px;color:#55555c}"
    )
    js = (
        "const ws=gsap.utils.toArray('.line .w');gsap.set(ws,{opacity:0,y:10});"
        "gsap.set('.foot',{opacity:0});"
        "tl.fromTo('.card',{opacity:0,rotationX:-82,y:-30,transformPerspective:1400},"
        "{opacity:1,rotationX:0,y:0,duration:.85,ease:'back.out(1.5)'},.45);"
        "tl.fromTo('.big',{opacity:0,y:30},{opacity:1,y:0,duration:.5},.95);"
        "tl.fromTo('.under',{opacity:0},{opacity:1,duration:.4},1.2);"
        "tl.to('.foot',{opacity:1,duration:.4},1.45);"
        "const each=Math.min(.09,Math.max(.03,(DURATION*.5)/ws.length));"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.28},.7+i*each));"
    )
    return _scene("calendar", body, css, js, accent, camera)


def timeline(*, text: str, years: list[str], label: str, ghost: str, accent: Any = None,
             camera: str = "drift_left") -> dict[str, Any]:  # fmt: skip
    years = years[:5]
    low, high = int(min(years)), int(max(years))
    span = max(1, high - low)
    marks = "".join(
        f"<div class='mark' style='left:{120 + round(1560 * (int(y) - low) / span)}px'>"
        f"<i></i><b>{esc(y)}</b></div>"
        for y in years
    )
    body = (
        _frame(label, ghost)
        + f"<div class='line'>{_words(text)}</div>"
        + f"<div class='axis'></div><div class='run'></div>{marks}"
    )
    css = (
        ".line{position:absolute;left:120px;top:320px;width:1400px;font:400 46px/1.34 'Inter';"
        "letter-spacing:-.3px;color:#f4f4f2;max-height:250px;overflow:hidden}"
        ".axis,.run{position:absolute;left:120px;top:690px;width:1560px;height:1px;"
        "background:#44444c;transform-origin:0 50%}"
        ".run{height:3px;top:689px;background:var(--accent)}"
        ".mark{position:absolute;top:660px;width:0}"
        ".mark i{position:absolute;left:-6px;top:24px;width:13px;height:13px;border-radius:50%;"
        "background:#0a0a0c;border:2px solid #f2f2f0}"
        ".mark b{position:absolute;left:-60px;width:120px;text-align:center;top:64px;"
        "font:500 30px/1 'JetBrains Mono';letter-spacing:3px;color:#f2f2f0}"
    )
    stops = [round((int(y) - low) / span, 4) for y in sorted(years, key=int)]
    js = (
        f"const stops={json.dumps(stops)};"
        "const ws=gsap.utils.toArray('.line .w');gsap.set(ws,{opacity:0,y:10});"
        "gsap.set('.axis,.run',{scaleX:0});"
        "const marks=gsap.utils.toArray('.mark').sort((a,b)=>a.offsetLeft-b.offsetLeft);"
        "gsap.set(marks,{opacity:0});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.26},.5+i*.05));"
        "tl.to('.axis',{scaleX:1,duration:.9,ease:'power3.inOut'},.5);"
        "const from=1.2,room=Math.max(1,DURATION-from-.8);"
        "marks.forEach((m,i)=>{const at=from+room*(i/Math.max(1,marks.length-1))*.9;"
        "tl.to('.run',{scaleX:stops[i],duration:.7,ease:'power2.inOut'},Math.max(from,at-.6));"
        "tl.fromTo(m,{opacity:0,y:14},{opacity:1,y:0,duration:.4,ease:'back.out(2)'},at);});"
    )
    return _scene("timeline", body, css, js, accent, camera)


def network(*, centre: str, others: list[str], text: str, label: str, ghost: str,
            accent: Any = None, camera: str = "pull") -> dict[str, Any]:  # fmt: skip
    others = others[:4]
    spots = [(300, 90), (980, 90), (300, 470), (980, 470)]
    cx, cy = 640, 280
    edges = "".join(
        f"<line class='edge' x1='{cx}' y1='{cy}' x2='{x}' y2='{y}'/>"
        for x, y in spots[: len(others)]
    )
    nodes = "".join(
        f"<div class='node o' style='left:{320 + x}px;top:{300 + y}px'>{esc(name.upper())}</div>"
        for name, (x, y) in zip(others, spots, strict=False)
    )
    body = (
        _frame(label, ghost)
        + f"<svg class='net' viewBox='0 0 1280 560'>{edges}</svg>"
        + f"<div class='node c' style='left:{320 + cx}px;top:{300 + cy}px'>{esc(centre.upper())}</div>"
        + nodes
    )
    css = (
        ".net{position:absolute;left:320px;top:300px;width:1280px;height:560px;overflow:visible}"
        ".edge{stroke:#5a5a62;stroke-width:1.5;stroke-dasharray:520;stroke-dashoffset:520}"
        ".node{position:absolute;transform:translate(-50%,-50%);padding:16px 26px;"
        "border:1px solid #6a6a72;background:#0a0a0c;font:500 20px/1 'JetBrains Mono';"
        "letter-spacing:4px;color:#e9e9e6;white-space:nowrap}"
        ".node.c{background:#f2f2f0;color:#0a0a0c;border-color:#f2f2f0}"
    )
    js = (
        "gsap.set('.node',{opacity:0});"
        "tl.fromTo('.node.c',{opacity:0,scale:.85},{opacity:1,scale:1,duration:.5,"
        "ease:'back.out(1.7)'},.5);"
        "const es=gsap.utils.toArray('.edge'),ns=gsap.utils.toArray('.node.o');"
        "const room=Math.max(1,DURATION-1.6);"
        "ns.forEach((n,i)=>{const at=1+room*(i/Math.max(1,ns.length))*.8;"
        "tl.to(es[i],{strokeDashoffset:0,duration:.6,ease:'power2.inOut'},at);"
        "tl.fromTo(n,{opacity:0,y:10},{opacity:1,y:0,duration:.4},at+.4);});"
    )
    return _scene("network", body, css, js, accent, camera)


def document(*, text: str, kind: str, dated: str, label: str, ghost: str, accent: Any = None,
             camera: str = "push") -> dict[str, Any]:  # fmt: skip
    """A paper on a light ground: its words are bars, the sentence is the one line shown.
    It stands for the document; it is not a picture of the real one."""
    bars = "".join(
        "<p>" + "".join(f"<i style='width:{w}px'></i>" for w in row) + "</p>"
        for row in ((180, 90, 60, 140, 40), (120, 60, 150), (200, 70, 110, 50), (90, 160, 80))
    )
    body = (
        "<div class='paper-ground'></div>"
        f"<div class='label' style='color:#6a6a70'>{esc(label.upper()[:20])}</div>"
        "<div class='sheet'>"
        f"<div class='head'>{esc(kind.upper())}</div><div class='date'>{esc(dated)}</div>"
        f"<div class='bars'>{bars}</div><div class='line'>{_words(text)}</div>"
        "<div class='stamp'>ILLUSTRATION</div></div>"
    )
    css = (
        ".label{top:120px}"
        ".sheet{position:absolute;left:480px;top:96px;width:960px;height:770px;background:#fdfdfb;"
        "box-shadow:0 40px 90px rgba(40,36,28,.28);padding:64px 84px;color:#111114}"
        ".head{font:600 40px/1 'Inter';letter-spacing:1px;text-align:center}"
        ".date{margin-top:14px;font:500 17px/1 'JetBrains Mono';letter-spacing:3px;"
        "text-align:center;color:#55555c;min-height:17px}"
        ".bars{margin-top:44px}.bars p{margin:0 0 14px;display:flex;gap:10px}"
        ".bars i{height:22px;background:#9b9ba1;transform-origin:0 50%}"
        ".line{margin-top:34px;font:500 34px/1.36 'Inter';letter-spacing:-.2px;"
        "max-height:330px;overflow:hidden}"
        ".stamp{position:absolute;right:40px;bottom:30px;font:500 14px/1 'JetBrains Mono';"
        "letter-spacing:4px;color:#a4a4aa}"
    )
    js = (
        "gsap.set('.label',{opacity:0});tl.to('.label',{opacity:1,duration:.5},.1);"
        "tl.fromTo('.sheet',{opacity:0,y:70,rotation:-1.4},{opacity:1,y:0,rotation:0,"
        "duration:.9,ease:'power3.out'},.1);"
        "const bs=gsap.utils.toArray('.bars i');gsap.set(bs,{scaleX:0});"
        "bs.forEach((b,i)=>tl.to(b,{scaleX:1,duration:.3,ease:'power2.out'},.6+i*.045));"
        "const ws=gsap.utils.toArray('.line .w');gsap.set(ws,{opacity:0});"
        "const each=Math.min(.09,Math.max(.03,(DURATION*.5)/ws.length));"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,duration:.22},1.4+i*each));"
    )
    scene = _scene("document", body, css, "", accent, camera)
    scene["js"] = _camera(camera) + js  # no dark-ground intro on paper
    return scene


def plan(text: str, *, names: list[str] | None = None, subject: str = "",
         avoid: str = "") -> tuple[str, dict[str, Any]] | None:  # fmt: skip
    """Which house scene explains this sentence, with what it shows; None when the
    sentence has nothing a graphic would explain (a picture serves it better)."""
    text = " ".join(str(text).split())
    names = [n for n in dict.fromkeys(names or []) if 2 < len(n) <= 28]
    options: list[tuple[str, dict[str, Any]]] = []
    said = _QUOTE.search(text)
    if said and len(said.group(1).split()) >= 4:
        options.append(
            ("quote", {"text": said.group(1).strip(), "speaker": names[0] if names else ""})
        )
    date = split_date(text)
    paper = _PAPER.search(text)
    if paper and len(text) <= 230:
        options.append(("document", {"text": text, "kind": paper.group(1),
                                     "dated": date["shown"] if date else ""}))  # fmt: skip
    number = split_figure(text)
    if number and len(text) <= 240:
        options.append(("figure", {"text": text, "number": number}))
    if date and len(text) <= 230:
        options.append(("calendar", {"text": text, "date": date}))
    years = list(dict.fromkeys(_YEAR.findall(text)))
    if len(years) >= 2 and len(text) <= 230:
        options.append(("timeline", {"text": text, "years": years}))
    if len(names) >= 3:
        centre = next(
            (n for n in names if subject and n.casefold() in subject.casefold()), names[0]
        )
        options.append(("network", {"centre": centre, "text": text,
                                    "others": [n for n in names if n != centre]}))  # fmt: skip
    for kind, params in options:
        if kind != avoid:
            return kind, params
    return options[0] if options else None


BUILDERS = {
    "quote": quote, "document": document, "figure": figure, "calendar": calendar,
    "timeline": timeline, "network": network,
}  # fmt: skip


def build(kind: str, params: dict[str, Any], *, label: str, number: int, accent: Any = None,
          ) -> dict[str, Any]:  # fmt: skip
    """The scene for a planned kind; the camera move rotates with the shot number so
    consecutive graphics never move the same way."""
    camera = CAMERAS[number % len(CAMERAS)]
    return BUILDERS[kind](
        **params, label=label, ghost=f"{number % 100:02d}", accent=accent, camera=camera
    )
