"""The story board: a passage drawn as one continuous world the camera travels across.

The reference films rarely cut between graphics. A passage is built up on one large
board (cards, figures, documents, pictures, a ruler of years) and the camera flies from
one element to the next, swinging slightly in depth, pulling back now and then to show
how the pieces connect, and pushing in again. Elements that are not in focus fall back
into the dark, and a thin line is drawn from each element to the next.

``plan_run`` turns consecutive beats into elements on that board, ``scene`` writes the
whole passage as one browser scene, and each beat keeps its own slice of the rendered
clip, so the storyboard's timing and the narration do not move. Every element also
names its sound cues (a sweep for each flight, paper for a card landing, a ticker under
a count, a stamp on a document) so picture and sound are planned together.

The look follows the story: ``navy`` (an investigation board: business, politics,
technology, power), ``paper`` (colour paper, stickers and prints: culture, music, people)
and ``noir`` (black, for crime and history). Every word on screen comes from the beat.
"""

# ruff: noqa: E501
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.visual.browser_scenes import house
from app.visual.browser_scenes.house import esc
from app.visual.faces import css_position

__all__ = ["THEMES", "Element", "chapter_card", "plan_run", "scene", "theme_for"]

W, H = 1920, 1080
# Captions are burned low, so the element in focus sits above this line.
FOCUS_BOTTOM = 830
MAX_RUN_BEATS = 7
MAX_RUN_SECONDS = 42.0

THEMES: dict[str, dict[str, str]] = {
    "navy": {
        "ground": "radial-gradient(ellipse at 40% 35%,#18253b 0%,#0e1828 55%,#080f1b 100%)",
        "grid": "rgba(130,160,210,.075)",
        "card": "#131f33", "edge": "rgba(160,190,240,.22)", "ink": "#edf1f8",
        "dim": "#8592aa", "paper": "#f3f1ea", "paper_ink": "#15181d",
        "head": "'Inter'", "accent": "#e3a33b", "shadow": "0 30px 70px rgba(0,0,0,.45)",
    },
    "paper": {
        "ground": "radial-gradient(ellipse at 45% 40%,#e9dcc0 0%,#dccaa6 60%,#c9b48c 100%)",
        "grid": "rgba(80,60,30,.06)",
        "card": "#fbf8f1", "edge": "rgba(0,0,0,.08)", "ink": "#16140f",
        "dim": "#6f675a", "paper": "#fffdf7", "paper_ink": "#16140f",
        "head": "'Fraunces'", "accent": "#d2452c", "shadow": "0 22px 44px rgba(60,40,10,.32)",
    },
    "slate": {
        "ground": "radial-gradient(ellipse at 42% 36%,#1b2a2b 0%,#101b1c 56%,#080f10 100%)",
        "grid": "rgba(140,200,195,.065)",
        "card": "#142223", "edge": "rgba(160,220,215,.2)", "ink": "#ecf3f1",
        "dim": "#84999a", "paper": "#f1f2ec", "paper_ink": "#131817",
        "head": "'Inter'", "accent": "#40c8e2", "shadow": "0 30px 70px rgba(0,0,0,.5)",
    },
    "ember": {
        "ground": "radial-gradient(ellipse at 40% 38%,#2a1d16 0%,#17100c 56%,#0b0706 100%)",
        "grid": "rgba(230,180,140,.055)",
        "card": "#1f1611", "edge": "rgba(240,200,160,.2)", "ink": "#f5efe8",
        "dim": "#a39386", "paper": "#f2ead9", "paper_ink": "#1a1410",
        "head": "'Fraunces'", "accent": "#ff7a24", "shadow": "0 30px 80px rgba(0,0,0,.6)",
    },
    "noir": {
        "ground": "radial-gradient(ellipse at 40% 40%,#17171b 0%,#0a0a0c 58%,#030304 100%)",
        "grid": "rgba(255,255,255,.035)",
        "card": "#121215", "edge": "rgba(255,255,255,.12)", "ink": "#f2f2f0",
        "dim": "#8a8a92", "paper": "#ecebe6", "paper_ink": "#111113",
        "head": "'Inter'", "accent": "#e8833a", "shadow": "0 30px 80px rgba(0,0,0,.6)",
    },
}

_THEME_WORDS = {
    "noir": r"murder|killer|killed|crime|criminal|homicide|serial|kidnap|disappear|missing|"
            r"detective|police|trial|court|prison|cult|war|massacre|ancient|empire|plague|"
            r"execution|assassin|mafia|cartel|heist",
    "paper": r"music|song|album|band|singer|festival|concert|artist|fashion|food|recipe|"
             r"football|athlete|sport|celebrity|film|movie|culture|family|wedding|church|"
             r"school|village|comedy|dance|art\b|tiktok|influencer|fans?\b",
    "navy": r"company|companies|billion|million|market|bank|oil|trade|government|minister|"
            r"president|election|state|tech|ai\b|chip|startup|investor|shares|deal|"
            r"sanction|military|economy|port|strait|geopolit|ceo|empire",
}  # fmt: skip


def theme_for(text: str) -> str:
    """The board's look for a story, from the words it uses most."""
    low = (text or "").lower()
    scores = {name: len(re.findall(pattern, low)) for name, pattern in _THEME_WORDS.items()}
    best = max(scores, key=lambda k: (scores[k], k == "navy"))
    return best if scores[best] else "navy"


def _accent(theme: str, accent: Any) -> str:
    if accent is None:
        return THEMES[theme]["accent"]
    chosen = house._accent(accent)
    return chosen


# --------------------------------------------------------------------------- elements


@dataclass
class Element:
    kind: str
    w: int
    h: int
    html: str
    js: str  # runs with E (the element), T (the time it lands) and tl in scope
    sfx: list[tuple[float, str]] = field(default_factory=list)
    tilt: float = 0.0
    pictures: dict[str, str] = field(default_factory=dict)
    x: float = 0.0
    y: float = 0.0


def _w(text: str) -> str:
    return "".join(f"<span class='w'>{esc(word)} </span>" for word in text.split())


def _lit_words(text: str, highlight: str) -> str:
    strip = ".,;:!?\u201c\u201d\"'"
    lit = {w.strip(strip).casefold() for w in highlight.split() if len(w.strip(strip)) > 1}
    return "".join(
        "<span class='w{}'>{} </span>".format(" lit" if w.strip(strip).casefold() in lit else "", esc(w))
        for w in text.split()
    )


def _size(text: str, sizes: tuple[tuple[int, int], ...]) -> int:
    for limit, size in sizes:
        if len(text) <= limit:
            return size
    return sizes[-1][1]


_WORDS_IN = (
    "{{const ws=Q(E,'{sel} .w');gsap.set(ws,{{opacity:0,y:14}});"
    "const each=Math.min(.11,Math.max(.03,{span}/Math.max(ws.length,1)));"
    "ws.forEach((w,i)=>tl.to(w,{{opacity:1,y:0,duration:.32}},T+{delay}+i*each));}}"
)


def headline(text: str, highlight: str = "", kicker: str = "") -> Element:
    size = _size(text, ((60, 84), (110, 66), (170, 54), (999, 44)))
    lines = max(2, math.ceil(len(text) * size * 0.5 / 1180))
    h = min(760, 150 + int(lines * size * 1.22))
    html = (
        "<div class='card pad'>"
        + (f"<div class='kick'>{esc(kicker.upper()[:48])}</div>" if kicker else "")
        + f"<div class='say' style='font-size:{size}px'>{_lit_words(text, highlight)}</div></div>"
    )
    js = _WORDS_IN.format(sel=".say", span="1.4", delay=".25") + (
        "Q(E,'.lit').forEach((w,i)=>{w.classList.add('mk');"
        "tl.fromTo(w,{'--mk':0},{'--mk':1,duration:.45,ease:'power2.inOut'},T+.9+i*.15);});"
    )
    sfx = [(0.0, "paper")] + ([(0.9, "marker")] if highlight else [])
    return Element("headline", 1320, h, html, js, sfx)


def person(name: str, role: str = "", picture: str = "") -> Element:
    size = 112 if len(name) <= 16 else 88 if len(name) <= 26 else 66
    portrait = (
        f"<div class='portrait'><img data-asset='p' "
        f"style='object-position:{css_position(picture, (400, 490))}'></div>"
        if picture
        else ""
    )
    html = (
        f"<div class='card pad person{' with' if picture else ''}'>{portrait}"
        f"<div class='who'><div class='nm' style='font-size:{size}px'>{_w(name)}</div>"
        "<div class='bar'></div>"
        + (f"<div class='role'>{esc(role.upper()[:60])}</div>" if role else "")
        + "</div></div>"
    )
    js = (
        "const ws=Q(E,'.nm .w');gsap.set(ws,{opacity:0,yPercent:50});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,yPercent:0,duration:.55,ease:'power3.out'},T+.25+i*.1));"
        "gsap.set(Q(E,'.bar'),{scaleX:0});tl.to(Q(E,'.bar'),{scaleX:1,duration:.6,ease:'power3.inOut'},T+.6);"
        "gsap.set(Q(E,'.role'),{opacity:0});tl.to(Q(E,'.role'),{opacity:1,duration:.4},T+.9);"
        "gsap.set(Q(E,'.portrait'),{clipPath:'inset(0 0 100% 0)'});"
        "tl.to(Q(E,'.portrait'),{clipPath:'inset(0 0 0% 0)',duration:.8,ease:'power2.out'},T+.1);"
    )
    sfx = [(0.1, "shutter")] if picture else [(0.25, "keys")]
    return Element("person", 1360 if picture else 1260, 620 if picture else 480, html, js, sfx,
                   pictures={"p": picture} if picture else {})  # fmt: skip


_PEOPLE = {"people", "tickets", "votes", "deaths", "times", "documents", "pages"}


def _nice_step(value: float, most: int = 120) -> int:
    raw = max(1.0, value / most)
    power = 10 ** math.floor(math.log10(raw))
    for step in (1, 2, 5, 10):
        if raw <= step * power:
            return int(step * power)
    return int(10 * power)


def figure(number: dict[str, Any], caption: str) -> Element:
    """A number counted up, its unit, and the line it belongs to; a count of people
    or tickets becomes a field of dots, one dot to a fixed share of the total."""
    value = float(number["value"]) * {"thousand": 1e3}.get(number["suffix"], 1)
    unit = number["unit"]
    if unit in _PEOPLE and 12 <= value <= 2_000_000 and number["suffix"] in {"", "thousand"}:
        return units(value, unit, caption, number)
    suffix = number["suffix"]
    tail = suffix if suffix == "%" else f" {suffix}" if suffix else ""
    shown = f"{number['prefix']}{number['value']:,.0f}{tail}"
    size = 230 if len(shown) <= 7 else 190 if len(shown) <= 11 else 150
    html = (
        "<div class='card pad fig'>"
        + f"<div class='num' style='font-size:{size}px'><span class='pre'>{esc(number['prefix'])}</span>"
        "<span class='val'>0</span>"
        f"<span class='suf'>{esc(tail)}</span></div>"
        + (f"<div class='kick unit'>{esc(unit.upper())}</div>" if unit else "")
        + "<div class='meter'><b></b></div>"
        + f"<div class='cap'>{_w(caption[:160])}</div></div>"
    )
    js = (
        f"const N={json.dumps(number['value'])},D={int(number['decimals'])};"
        "const val=Q(E,'.val')[0];const fmt=v=>v.toLocaleString('en-US',{minimumFractionDigits:D,maximumFractionDigits:D});"
        "const o={v:0};const run=1.5;"
        "tl.fromTo(Q(E,'.num'),{opacity:0,y:30},{opacity:1,y:0,duration:.45},T+.15);"
        "tl.to(o,{v:N,duration:run,ease:'power3.out',onUpdate:()=>{val.textContent=fmt(o.v);}},T+.2);"
        "gsap.set(Q(E,'.meter b'),{scaleX:0});tl.to(Q(E,'.meter b'),{scaleX:1,duration:run,ease:'power3.out'},T+.2);"
        "gsap.set(Q(E,'.unit'),{opacity:0});tl.to(Q(E,'.unit'),{opacity:1,duration:.3},T+1.0);"
        + _WORDS_IN.format(sel=".cap", span="1.0", delay="1.1")
    )
    return Element("figure", 1300, 700, html, js, [(0.2, "ticker"), (1.7, "hit")])


def units(value: float, unit: str, caption: str, number: dict[str, Any]) -> Element:
    step = _nice_step(value)
    dots = max(1, min(160, round(value / step)))
    cols = 20 if dots > 60 else 12 if dots > 24 else 8
    grid = "".join("<i></i>" for _ in range(dots))
    legend = f"1 \u25cf = {step:,} {unit}" if step > 1 else f"1 \u25cf = 1 {unit.rstrip('s')}"
    html = (
        "<div class='card pad units'>"
        f"<div class='num small'>{esc(number['shown'])}</div>"
        f"<div class='kick legend'>{esc(legend.upper())}</div>"
        f"<div class='dots' style='grid-template-columns:repeat({cols},1fr)'>{grid}</div>"
        f"<div class='cap'>{_w(caption[:150])}</div></div>"
    )
    js = (
        "const ds=Q(E,'.dots i');gsap.set(ds,{scale:0,opacity:0});"
        "const each=Math.min(.03,1.5/ds.length);"
        "ds.forEach((d,i)=>tl.to(d,{scale:1,opacity:1,duration:.22,ease:'back.out(2)'},T+.45+i*each));"
        "tl.fromTo(Q(E,'.num'),{opacity:0,y:20},{opacity:1,y:0,duration:.45},T+.1);"
        "gsap.set(Q(E,'.legend'),{opacity:0});tl.to(Q(E,'.legend'),{opacity:1,duration:.3},T+.35);"
        + _WORDS_IN.format(sel=".cap", span="1.0", delay="1.6")
    )
    rows = math.ceil(dots / cols)
    h = min(820, 330 + rows * (1180 // cols) // 1 + 40) if cols else 700
    sfx = [(0.45, "ticker"), (0.45 + min(1.5, dots * 0.03), "hit")]
    return Element("units", 1300, max(620, min(h, 820)), html, js, sfx)


def bars(numbers: list[dict[str, Any]], caption: str) -> Element:
    """Two to four figures from one sentence as extruded bars, tallest at full height."""
    values = [float(n["value"]) * {"thousand": 1e3, "million": 1e6, "billion": 1e9,
                                   "trillion": 1e12}.get(n["suffix"], 1) for n in numbers]  # fmt: skip
    top = max(values) or 1.0
    cols = "".join(
        f"<div class='col'><div class='b3' style='--h:{max(0.04, v / top) * 380:.0f}px'>"
        "<i class='f'></i><i class='s'></i><i class='t'></i></div>"
        f"<div class='bl'>{esc(n['shown'])}</div></div>"
        for n, v in zip(numbers, values, strict=True)
    )
    html = (
        f"<div class='card pad bars'><div class='stage3'>{cols}</div>"
        f"<div class='cap'>{_w(caption[:150])}</div></div>"
    )
    js = (
        "Q(E,'.b3').forEach((b,i)=>{gsap.set(b,{scaleY:0,transformOrigin:'50% 100%'});"
        "tl.to(b,{scaleY:1,duration:1.0,ease:'power3.out'},T+.35+i*.25);});"
        "const ls=Q(E,'.bl');gsap.set(ls,{opacity:0,y:10});"
        "ls.forEach((l,i)=>tl.to(l,{opacity:1,y:0,duration:.35},T+.9+i*.25));"
        "tl.fromTo(Q(E,'.stage3'),{rotationY:-34},{rotationY:-18,duration:DURATION,ease:'sine.inOut'},T);"
        + _WORDS_IN.format(sel=".cap", span="1.0", delay="1.4")
    )
    sfx = [(0.35, "swell")] + [(1.2 + 0.25 * i, "tick") for i in range(len(numbers))]
    return Element("bars", 1320, 820, html, js, sfx)


def ruler(years: list[str], text: str, focus: str = "") -> Element:
    """A ruler of years that slides under a fixed marker, the dated years lit."""
    found = sorted({int(y) for y in years})
    first, last = found[0], found[-1]
    span = max(last - first, 1)
    pad = max(2, span // 4)
    low, high = first - pad, last + pad
    step = 1 if high - low <= 24 else 5 if high - low <= 120 else 10
    width = 1180
    ticks = []
    for year in range(low - low % step, high + 1, step):
        x = (year - low) / (high - low) * width
        lit = " lit" if year in found else ""
        ticks.append(f"<div class='tk{lit}' style='left:{x:.0f}px'><b></b><span>{year}</span></div>")
    for year in found:
        if year % step:
            x = (year - low) / (high - low) * width
            ticks.append(f"<div class='tk lit' style='left:{x:.0f}px'><b></b><span>{year}</span></div>")
    big = focus or (str(found[-1]) if len(found) == 1 else f"{found[0]}\u2013{found[-1]}")
    html = (
        "<div class='card pad rul'>"
        f"<div class='num yr'>{esc(big)}</div>"
        f"<div class='track'><div class='line'></div>{''.join(ticks)}</div>"
        f"<div class='cap'>{_w(text[:150])}</div></div>"
    )
    js = (
        "gsap.set(Q(E,'.line'),{scaleX:0});tl.to(Q(E,'.line'),{scaleX:1,duration:1.0,ease:'power3.inOut'},T+.1);"
        "const tk=Q(E,'.tk');gsap.set(tk,{opacity:0,y:10});"
        "tk.forEach((t,i)=>tl.to(t,{opacity:1,y:0,duration:.25},T+.2+i*Math.min(.06,1/tk.length)));"
        "const lit=Q(E,'.tk.lit b');lit.forEach((b,i)=>tl.fromTo(b,{scale:0},{scale:1,duration:.4,ease:'back.out(3)'},T+.9+i*.3));"
        "tl.fromTo(Q(E,'.yr'),{opacity:0,y:30},{opacity:1,y:0,duration:.5,ease:'power3.out'},T+.3);"
        + _WORDS_IN.format(sel=".cap", span="1.0", delay="1.2")
    )
    sfx = [(0.1, "ticker")] + [(0.9 + 0.3 * i, "tick") for i in range(min(len(found), 5))]
    return Element("ruler", 1320, 660, html, js, sfx)


def quote(text: str, speaker: str = "") -> Element:
    size = _size(text, ((80, 66), (150, 54), (240, 44), (999, 38)))
    bars_html = "".join("<i></i>" for _ in range(56))
    html = (
        "<div class='card pad quote'><div class='qm'>\u201c</div>"
        f"<div class='qt' style='font-size:{size}px'>{_w(text[:300])}</div>"
        f"<div class='wave'>{bars_html}</div>"
        + (f"<div class='kick spk'>{esc(speaker.upper()[:50])}</div>" if speaker else "")
        + "</div>"
    )
    js = (
        "tl.fromTo(Q(E,'.qm'),{opacity:0,scale:.6},{opacity:1,scale:1,duration:.5,ease:'back.out(2)'},T+.1);"
        + _WORDS_IN.format(sel=".qt", span="2.4", delay=".35")
        + "const bs=Q(E,'.wave i');const o={t:0};"
        "tl.to(o,{t:1,duration:Math.max(DURATION-T,1),ease:'none',onUpdate:()=>{const k=o.t*80;"
        "bs.forEach((b,i)=>{b.style.transform='scaleY('+(.15+.85*Math.abs(Math.sin(k*.7+i*.55)*Math.sin(k*.23+i*.17)))+')';});}},T);"
        "gsap.set(Q(E,'.spk'),{opacity:0});tl.to(Q(E,'.spk'),{opacity:1,duration:.4},T+.8);"
    )
    lines = max(2, math.ceil(len(text) * size * 0.5 / 1120))
    return Element("quote", 1300, min(800, 300 + int(lines * size * 1.3)), html, js, [(0.35, "keys")])


def document(text: str, kind: str = "", dated: str = "") -> Element:
    """A page of the record: rules of grey type around the quoted line, the line marked,
    and the record's kind stamped on it."""
    filler = "".join(f"<i style='width:{w}%'></i>" for w in (96, 88, 92, 70, 94, 84))
    stamped = bool(kind) and bool(house._PAPER.fullmatch(kind.strip()))
    html = (
        "<div class='doc'>"
        f"<div class='dh'>{esc(kind.upper()[:28])}<span>{esc(dated[:28])}</span></div>"
        f"<div class='fill'>{filler}</div>"
        f"<div class='dq'><span class='hl'></span>{_w(text[:220])}</div>"
        f"<div class='fill'>{filler[:len(filler) // 2]}</div>"
        + (f"<div class='stamp'>{esc(kind.upper()[:16])}</div>" if stamped else "")
        + "</div>"
    )
    js = (
        "const ws=Q(E,'.dq .w');gsap.set(ws,{opacity:0});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,duration:.12},T+.35+i*Math.min(.06,1.2/ws.length)));"
        "gsap.set(Q(E,'.hl'),{scaleX:0});tl.to(Q(E,'.hl'),{scaleX:1,duration:.9,ease:'power2.inOut'},T+1.2);"
        "gsap.set(Q(E,'.stamp'),{opacity:0,scale:2.2});"
        "tl.to(Q(E,'.stamp'),{opacity:.9,scale:1,duration:.22,ease:'power4.in'},T+1.9);"
    )
    sfx = [(0.0, "paper"), (1.2, "marker")] + ([(2.1, "stamp")] if stamped else [])
    return Element("document", 1180, 760, html, js, sfx, tilt=-1.6)


def photo(picture: str, label: str = "", callout: str = "", wide: bool = False) -> Element:
    w, h = (1500, 845) if wide else (1220, 690)
    html = (
        "<div class='print'><div class='plate'><img data-asset='p' "
        f"style='object-position:{css_position(picture, (w, h))}'></div><div class='scan'></div></div>"
        + (f"<div class='ptag'>{esc(label.upper()[:56])}</div>" if label else "")
        + (f"<div class='pco'><i></i><span>{esc(callout.upper()[:40])}</span></div>" if callout else "")
    )
    js = (
        "gsap.set(Q(E,'.plate'),{clipPath:'inset(0 0 100% 0)'});"
        "tl.to(Q(E,'.plate'),{clipPath:'inset(0 0 0% 0)',duration:.9,ease:'power2.inOut'},T+.05);"
        "gsap.set(Q(E,'.scan'),{top:'0%',opacity:0});tl.to(Q(E,'.scan'),{opacity:1,duration:.05},T+.05);"
        "tl.to(Q(E,'.scan'),{top:'100%',duration:.9,ease:'power2.inOut'},T+.05);tl.to(Q(E,'.scan'),{opacity:0,duration:.2},T+.95);"
        "tl.fromTo(Q(E,'.plate img'),{scale:1.12},{scale:1.0,duration:Math.max(DURATION-T,2),ease:'sine.out'},T);"
        "gsap.set(Q(E,'.ptag,.pco'),{opacity:0});tl.to(Q(E,'.ptag'),{opacity:1,duration:.4},T+.7);"
        "tl.to(Q(E,'.pco'),{opacity:1,duration:.4},T+1.2);"
    )
    sfx = [(0.05, "shutter")] + ([(1.2, "ping")] if callout else [])
    return Element("photo", w, h, html, js, sfx, tilt=0.0, pictures={"p": picture})


def element_for(beat: dict[str, Any], *, index: int) -> Element | None:
    """The element a beat becomes, chosen from what the beat says."""
    kind = str(beat.get("kind") or "")
    text = " ".join(str(beat.get("text") or "").split())
    if kind == "statement" and text:
        numbers = _figures(text)
        if len(numbers) >= 2:
            return bars(numbers[:4], text)
        found = house.split_figure(text)
        if found and found["value"] >= 1:
            return figure(found, text)
        years = list(dict.fromkeys(house._YEAR.findall(text)))
        if len(years) >= 2:
            return ruler(years, text)
        return headline(text, str(beat.get("highlight") or ""))
    if kind == "name" and text:
        images = [str(p) for p in beat.get("images") or [] if p and Path(str(p)).is_file()]
        return person(text, str(beat.get("role") or ""), images[0] if images else "")
    if kind == "number":
        line = f"{beat.get('value') or ''} {beat.get('label') or ''}".strip()
        caption = str(beat.get("label") or "")
        numbers = _figures(caption)
        if len(numbers) >= 2:
            return bars(numbers[:4], caption)
        found = house.split_figure(line)
        if found:
            return figure(found, caption or line)
        return headline(line, str(beat.get("value") or ""))
    if kind in {"year", "dateflip"}:
        value = str(beat.get("value") or "").strip()
        label = str(beat.get("label") or "")
        years = list(dict.fromkeys(house._YEAR.findall(f"{value} {label}")))
        if years:
            return ruler(years, label, focus=value)
        return headline(f"{value} {label}".strip(), value) if value else None
    if kind == "timeline":
        events = beat.get("events") or []
        years = [m.group(1) for e in events if (m := house._YEAR.search(str(e.get("date") or "")))]
        line = "; ".join(str(e.get("label") or "") for e in events if e.get("label"))[:150]
        if len(set(years)) >= 1:
            return ruler(years, line)
        return None
    if kind == "quote" and text:
        return quote(text, str(beat.get("speaker") or ""))
    if kind == "document" and text:
        return document(text, str(beat.get("source") or "record")[:24], str(beat.get("date") or ""))
    if kind == "evidence":
        headline_text = " ".join(str(beat.get("headline") or "").split())
        if headline_text:
            return document(headline_text, str(beat.get("kicker") or "record")[:24],
                            str(beat.get("date") or ""))  # fmt: skip
        return None
    if kind in {"still", "parallax", "photo", "annotated"}:
        images = [str(p) for p in beat.get("images") or [] if p and Path(str(p)).is_file()]
        if not images:
            return None
        labels = [str(x) for x in beat.get("labels") or [] if x]
        return photo(images[0], labels[0] if labels else "", str(beat.get("callout") or ""),
                     wide=index % 2 == 0)  # fmt: skip
    return None


_UNIT_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9, "trillion": 1e12}


def _figures(text: str) -> list[dict[str, Any]]:
    """Every figure in a sentence that shares the first one's kind (money, percent or
    count), so a comparison is drawn only between like and like."""
    found: list[dict[str, Any]] = []
    for match in house._FIGURE.finditer(text):
        raw = match.group("num")
        pre, suf, unit = match.group("pre"), match.group("suf") or "", match.group("unit") or ""
        if not (pre or suf or unit or ("," in raw and float(raw.replace(",", "")) >= 1000)):
            continue
        if house._YEAR.fullmatch(raw) and not (pre or suf or unit):
            continue
        kind = "money" if pre or unit.lower() in {"shillings", "dollars", "pounds", "euros"} else \
            "pct" if suf.lower() in {"%", "percent"} else "count"
        found.append({
            "prefix": (pre or "").strip(), "value": float(raw.replace(",", "")),
            "decimals": len(raw.split(".")[1]) if "." in raw else 0,
            "suffix": "%" if suf.lower() in {"%", "percent"} else suf.lower(),
            "unit": unit.lower(), "shown": match.group(0).strip(), "family": kind,
        })  # fmt: skip
    if not found:
        return []
    family = found[0]["family"]
    same = [f for f in found if f["family"] == family]
    distinct = {round(f["value"] * _UNIT_SCALE.get(f["suffix"], 1), 2) for f in same}
    return same if len(distinct) >= 2 else []


# --------------------------------------------------------------------------- layout

# Where each next element sits relative to the last: the board meanders to the right,
# up and down, the way an investigation board grows.
_STEPS = ((1, 0), (1, 1), (1, -1), (0, 1), (1, 0), (1, -1), (0, -1))
_GAP = 300


def layout(elements: list[Element]) -> None:
    x = y = 0.0
    for index, element in enumerate(elements):
        if index:
            prev = elements[index - 1]
            dx, dy = _STEPS[(index - 1) % len(_STEPS)]
            x = prev.x + dx * (prev.w / 2 + _GAP + element.w / 2)
            y = prev.y + dy * (prev.h / 2 + _GAP * 0.8 + element.h / 2)
            if dx == 0:
                x += 160 * (1 if index % 2 else -1)
        element.x, element.y = x, y


def _focus_scale(element: Element) -> float:
    return max(0.55, min(1.2, 1500 / element.w, 700 / element.h))


def _wide(elements: list[Element]) -> tuple[float, float, float]:
    left = min(e.x - e.w / 2 for e in elements)
    right = max(e.x + e.w / 2 for e in elements)
    top = min(e.y - e.h / 2 for e in elements)
    bottom = max(e.y + e.h / 2 for e in elements)
    scale = max(0.3, min(0.9, 1760 / (right - left), 760 / (bottom - top)))
    return (left + right) / 2, (top + bottom) / 2, scale


# --------------------------------------------------------------------------- the scene


def _css(theme: str, accent: str) -> str:
    t = THEMES[theme]
    paper = theme == "paper"
    return f"""
#stage{{--accent:{accent};--ink:{t['ink']};--dim:{t['dim']};--card:{t['card']};--edge:{t['edge']};background:#000}}
.ground{{position:absolute;inset:0;background:{t['ground']}}}
.gridbg{{position:absolute;inset:0;background-image:linear-gradient({t['grid']} 1px,transparent 1px),linear-gradient(90deg,{t['grid']} 1px,transparent 1px);background-size:80px 80px}}
.far{{position:absolute;inset:-30%;background:radial-gradient(circle at 30% 40%,rgba(255,255,255,.05) 0,transparent 22%),radial-gradient(circle at 75% 65%,rgba(255,255,255,.035) 0,transparent 26%)}}
.cam{{position:absolute;inset:0;perspective:2200px;perspective-origin:50% 45%}}
.rig,.zoom{{position:absolute;inset:0;transform-origin:960px 470px;transform-style:preserve-3d}}
.pan{{position:absolute;left:960px;top:470px;width:0;height:0;transform-style:preserve-3d}}
.grid{{position:absolute;left:-9000px;top:-6000px;width:24000px;height:16000px;
background-image:linear-gradient({t['grid']} 1px,transparent 1px),linear-gradient(90deg,{t['grid']} 1px,transparent 1px);
background-size:80px 80px}}
.links{{position:absolute;left:0;top:0;overflow:visible}}
.links path{{fill:none;stroke:var(--accent);stroke-width:2.5;opacity:.85}}
.links circle{{fill:var(--accent)}}
.el{{position:absolute}}
.card{{position:absolute;inset:0;background:var(--card);border:1px solid var(--edge);box-shadow:{t['shadow']};color:var(--ink);overflow:hidden{';border-radius:4px' if paper else ''}}}
.pad{{padding:96px 72px 60px}}
.hd{{position:absolute;left:1px;right:1px;top:1px;height:46px;border-bottom:1px solid var(--edge);display:flex;align-items:center;gap:10px;padding:0 22px;font:600 18px/1 'JetBrains Mono';letter-spacing:3px;color:var(--accent);background:{'rgba(0,0,0,.03)' if paper else 'rgba(255,255,255,.03)'}}}
.hd b{{margin-right:auto}}.hd i{{width:9px;height:9px;border-radius:50%;background:var(--edge)}}
.kick{{font:500 26px/1.2 'JetBrains Mono';letter-spacing:5px;color:var(--accent);margin-bottom:26px}}
.say{{font-family:{t['head']};font-weight:{500 if paper else 600};line-height:1.2;letter-spacing:{'-0.5px' if paper else '-1.5px'}}}
.say,.cap,.qt{{position:relative;z-index:0}}
.w{{display:inline-block;white-space:pre}}
.lit{{color:var(--accent);position:relative}}
.mk{{--mk:0}}
.mk:after{{content:'';position:absolute;left:-4px;right:6px;bottom:6%;height:{'38%' if paper else '10%'};background:var(--accent);opacity:{'.28' if paper else '.9'};transform-origin:0 50%;transform:scaleX(var(--mk));z-index:-1}}
.person{{display:flex;gap:60px;align-items:center}}
.portrait{{width:400px;height:490px;flex:none;overflow:hidden;background:#222}}
.portrait img{{width:100%;height:100%;object-fit:cover;filter:grayscale(1) contrast(1.05)}}
.nm{{font-family:{t['head']};font-weight:650;line-height:1;letter-spacing:-3px}}
.bar{{width:360px;height:6px;background:var(--accent);margin:34px 0 28px;transform-origin:0 50%}}
.role{{font:500 30px/1.4 'JetBrains Mono';letter-spacing:5px;color:var(--dim)}}
{'.person .nm .w{background:#f3d33a;padding:0 10px;margin-right:6px}' if paper else ''}
.num{{font-family:{t['head']};font-weight:650;line-height:1;letter-spacing:-6px;white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--ink)}}
.num .suf{{font-size:.4em;letter-spacing:-1px;color:var(--dim);font-weight:500}}
.num .pre{{font-size:.5em;letter-spacing:-1px;color:var(--accent);margin-right:12px;vertical-align:.55em}}
.num.small{{font-size:120px;color:var(--accent)}}
.meter{{position:relative;height:3px;background:var(--edge);margin:36px 0 30px}}
.meter b{{position:absolute;inset:0;background:var(--accent);transform-origin:0 50%}}
.cap{{font:400 40px/1.36 'Inter';color:var(--dim);max-height:150px;overflow:hidden}}
.units .legend{{margin:22px 0 24px}}
.dots{{display:grid;gap:14px;width:1150px;margin-bottom:26px}}
.dots i{{display:block;width:100%;aspect-ratio:1;border-radius:50%;background:var(--accent)}}
.stage3{{height:470px;margin-bottom:70px;display:flex;align-items:flex-end;gap:110px;padding-left:60px;transform:rotateX(-14deg) rotateY(-24deg);transform-style:preserve-3d}}
.col{{display:flex;flex-direction:column;align-items:center;gap:22px;transform-style:preserve-3d}}
.b3{{position:relative;width:150px;height:var(--h);transform-style:preserve-3d}}
.b3 i{{position:absolute;display:block}}
.b3 .f{{inset:0;background:var(--accent)}}
.b3 .s{{top:0;right:-60px;width:60px;height:100%;background:var(--accent);filter:brightness(.62);transform-origin:0 50%;transform:rotateY(90deg)}}
.b3 .t{{left:0;top:-60px;width:100%;height:60px;background:var(--accent);filter:brightness(1.25);transform-origin:50% 100%;transform:rotateX(-90deg)}}
.bl{{font:600 46px/1 'Inter';color:var(--ink);white-space:nowrap}}
.rul .yr{{font-size:180px;color:var(--accent)}}
.track{{position:relative;height:130px;margin:40px 0 24px}}
.track .line{{position:absolute;left:0;right:0;top:40px;height:2px;background:var(--dim);transform-origin:0 50%}}
.tk{{position:absolute;top:22px;width:0}}
.tk b{{position:absolute;left:-1px;top:6px;width:2px;height:24px;background:var(--dim)}}
.tk span{{position:absolute;left:-50px;width:100px;top:48px;text-align:center;font:500 26px/1 'JetBrains Mono';color:var(--dim)}}
.tk.lit b{{left:-11px;top:8px;width:22px;height:22px;border-radius:50%;background:var(--accent)}}
.tk.lit span{{color:var(--ink);font-weight:700}}
.quote .qm{{font:700 200px/0.7 'Fraunces';color:var(--accent);height:110px}}
.qt{{font-family:'Fraunces';font-weight:500;line-height:1.25;color:var(--ink)}}
.wave{{display:flex;gap:7px;align-items:center;height:64px;margin:30px 0 18px}}
.wave i{{display:block;width:7px;height:64px;background:var(--accent);opacity:.8;transform-origin:50% 50%}}
.doc{{position:absolute;inset:0;background:{t['paper']};color:{t['paper_ink']};padding:60px 76px;box-shadow:0 30px 70px rgba(0,0,0,.5)}}
.dh{{display:flex;justify-content:space-between;font:600 26px/1 'JetBrains Mono';letter-spacing:5px;border-bottom:2px solid #22222a;padding-bottom:18px;margin-bottom:26px}}
.fill i{{display:block;height:14px;background:#c9c7c0;margin:0 0 16px}}
.dq{{position:relative;font:500 40px/1.38 'Fraunces';margin:26px 0 30px;z-index:1}}
.hl{{position:absolute;left:-10px;right:-10px;top:4%;bottom:4%;background:#f4d23a;opacity:.55;transform-origin:0 50%;z-index:-1}}
.stamp{{position:absolute;right:70px;bottom:70px;padding:12px 26px;border:6px solid #c0392b;color:#c0392b;font:800 54px/1 'Inter';letter-spacing:6px;transform:rotate(-9deg)}}
.print{{position:absolute;inset:0;background:{'#fffdf7' if paper else '#0b0f17'};padding:{'26px 26px 70px' if paper else '10px'};box-shadow:{t['shadow']};border:1px solid var(--edge)}}
.plate{{position:relative;width:100%;height:100%;overflow:hidden}}
.plate img{{width:100%;height:100%;object-fit:cover;{'' if paper else 'filter:saturate(.85) contrast(1.05)'}}}
.scan{{position:absolute;left:0;right:0;height:3px;background:var(--accent);box-shadow:0 0 24px var(--accent)}}
.ptag{{position:absolute;left:0;top:-62px;font:600 28px/1 'JetBrains Mono';letter-spacing:5px;color:{'#16140f;background:#f3d33a;padding:10px 16px' if paper else 'var(--ink)'}}}
.pco{{position:absolute;right:-30px;bottom:110px;display:flex;align-items:center;gap:0}}
.pco i{{width:90px;height:2px;background:var(--accent)}}
.pco span{{padding:14px 20px;background:var(--accent);color:#111;font:700 26px/1 'JetBrains Mono';letter-spacing:4px}}
.crumb{{position:absolute;left:84px;top:64px;display:flex;align-items:center;gap:14px;font:500 18px/1 'JetBrains Mono';letter-spacing:5px;color:{'#3a3226' if paper else 'var(--dim)'}}}
.crumb b{{display:inline-block;width:12px;height:12px;background:var(--accent)}}
.ticks i{{position:absolute;width:26px;height:26px;border-color:{'rgba(0,0,0,.25)' if paper else 'rgba(255,255,255,.22)'};border-style:solid;border-width:0}}
.grain{{position:absolute;inset:-50%;opacity:{'.10' if paper else '.05'};background-image:repeating-radial-gradient(circle at 17% 32%,{'#000' if paper else '#fff'} 0 1px,transparent 1px 3px);pointer-events:none}}
"""


_HELPERS = """
const Q=(E,s)=>Array.from(E.querySelectorAll(s));
Q(stage,'img[data-asset]').forEach(img=>{const k=img.closest('.el').dataset.k+'-'+img.dataset.asset;img.src=ASSETS[k]||'';});
const rig=stage.querySelector('.rig'),zoom=stage.querySelector('.zoom'),pan=stage.querySelector('.pan'),far=stage.querySelector('.far'),gridbg=stage.querySelector('.gridbg');
"""


def _path(a: Element, b: Element) -> str:
    """A soft curve from the edge of one element to the edge of the next."""
    dx, dy = b.x - a.x, b.y - a.y
    if abs(dx) >= abs(dy):
        sx, sy = a.x + math.copysign(a.w / 2 + 14, dx), a.y
        ex, ey = b.x - math.copysign(b.w / 2 + 14, dx), b.y
        mx = (sx + ex) / 2
        return f"M{sx:.0f},{sy:.0f} C{mx:.0f},{sy:.0f} {mx:.0f},{ey:.0f} {ex:.0f},{ey:.0f}"
    sx, sy = a.x, a.y + math.copysign(a.h / 2 + 14, dy)
    ex, ey = b.x, b.y - math.copysign(b.h / 2 + 14, dy)
    my = (sy + ey) / 2
    return f"M{sx:.0f},{sy:.0f} C{sx:.0f},{my:.0f} {ex:.0f},{my:.0f} {ex:.0f},{ey:.0f}"


def scene(elements: list[Element], seconds: list[float], *, theme: str, accent: Any,
          crumb: str = "") -> tuple[dict[str, Any], dict[str, str], list[list[dict[str, Any]]]]:  # fmt: skip
    """The passage as one browser scene, the pictures it needs, and each beat's sound cues
    (seconds from that beat's start)."""
    theme = theme if theme in THEMES else "navy"
    colour = _accent(theme, accent)
    layout(elements)
    pictures: dict[str, str] = {}
    blocks, links = [], []
    for index, element in enumerate(elements):
        for key, path in element.pictures.items():
            pictures[f"e{index}-{key}"] = path
        blocks.append(
            f"<div class='el' id='e{index}' data-k='e{index}' style='left:{element.x - element.w / 2:.0f}px;"
            f"top:{element.y - element.h / 2:.0f}px;width:{element.w}px;height:{element.h}px;"
            f"transform:rotate({element.tilt}deg)'>{element.html}"
            + (f"<div class='hd'><b>{index + 1:02d}</b><i></i><i></i><i></i></div>"
               if element.kind not in {"document", "photo"} else "")
            + "</div>"
        )
        if index:
            links.append(
                f"<path id='l{index}' d='{_path(elements[index - 1], element)}'/>"
            )
    svg = f"<svg class='links' width='1' height='1'>{''.join(links)}</svg>"
    ticks = (
        "<div class='ticks'><i style='left:40px;top:40px;border-left-width:2px;border-top-width:2px'></i>"
        "<i style='right:40px;top:40px;border-right-width:2px;border-top-width:2px'></i>"
        "<i style='left:40px;bottom:40px;border-left-width:2px;border-bottom-width:2px'></i>"
        "<i style='right:40px;bottom:40px;border-right-width:2px;border-bottom-width:2px'></i></div>"
    )
    body = (
        "<div class='ground'></div><div class='gridbg'></div><div class='far'></div>"
        f"<div class='cam'><div class='rig'><div class='zoom'><div class='pan'>{svg}"
        + "".join(blocks)
        + "</div></div></div></div>"
        + (ticks if theme != "paper" else "")
        + (f"<div class='crumb'><b></b>{esc(crumb.upper()[:48])}</div>" if crumb else "")
        + "<div class='grain'></div>"
    )

    js: list[str] = [_HELPERS]
    cues: list[list[dict[str, Any]]] = []
    starts = [sum(seconds[:i]) for i in range(len(seconds))]
    swing = 1
    current = (elements[0].x, elements[0].y, _focus_scale(elements[0]))
    js.append(
        f"gsap.set(pan,{{x:{-current[0]:.1f},y:{-current[1]:.1f}}});"
        f"gsap.set(zoom,{{scale:{current[2] * 1.12:.4f}}});gsap.set(rig,{{rotationX:4,rotationY:-3}});"
        f"tl.to(zoom,{{scale:{current[2]:.4f},duration:1.2,ease:'power3.out'}},0);"
        "tl.to(rig,{rotationX:0,rotationY:0,duration:1.4,ease:'power2.out'},0);"
        "gsap.set('.crumb',{opacity:0,x:-12});tl.to('.crumb',{opacity:1,x:0,duration:.5},.3);"
    )
    for index, element in enumerate(elements):
        start, length = starts[index], seconds[index]
        beat_cues: list[dict[str, Any]] = []
        # Every third element, once it has played, the camera pulls back to show it
        # beside the one before, then flies on from there.
        last = index == len(elements) - 1
        wide = index >= 1 and index % 3 == 2 and length >= 5.0 and not last
        if index == 0:
            travel = 0.0
            land = 0.25
        else:
            travel = round(min(1.15, max(0.6, length * 0.24)), 3)
            land = travel * 0.55
            tx, ty, ts = element.x, element.y, _focus_scale(element)
            dip = min(current[2], ts) * 0.78
            swing = -swing
            js.append(
                f"tl.to(pan,{{x:{-tx:.1f},y:{-ty:.1f},duration:{travel},ease:'power3.inOut'}},{start:.3f});"
                f"tl.to(zoom,{{scale:{dip:.4f},duration:{travel / 2:.3f},ease:'power2.in'}},{start:.3f});"
                f"tl.to(zoom,{{scale:{ts:.4f},duration:{travel / 2:.3f},ease:'power2.out'}},{start + travel / 2:.3f});"
                f"tl.to(rig,{{rotationY:{3.5 * swing:.2f},rotationX:2.2,duration:{travel / 2:.3f},ease:'sine.inOut'}},{start:.3f});"
                f"tl.to(rig,{{rotationY:0,rotationX:0,duration:{travel / 2 + 0.3:.3f},ease:'sine.out'}},{start + travel / 2:.3f});"
                f"tl.to(far,{{x:{-tx * 0.05:.1f},y:{-ty * 0.05:.1f},duration:{travel},ease:'power3.inOut'}},{start:.3f});"
                f"tl.to(gridbg,{{backgroundPosition:'{-tx * 0.4:.0f}px {-ty * 0.4:.0f}px',duration:{travel},ease:'power3.inOut'}},{start:.3f});"
            )
            # The line from the last element draws on as the camera flies along it.
            js.append(
                f"(function(){{const p=document.getElementById('l{index}');const L=p.getTotalLength();"
                f"gsap.set(p,{{strokeDasharray:L,strokeDashoffset:L}});"
                f"tl.to(p,{{strokeDashoffset:0,duration:{travel:.3f},ease:'power2.inOut'}},{start:.3f});}})();"
            )
            beat_cues.append({"t": 0.0, "sfx": "whoosh", "flight": True})
            current = (tx, ty, ts)
            # Depth of field: the element in focus is lit, the rest fall back into the dark.
            others = ",".join(f"#e{j}" for j in range(index))
            js.append(f"tl.to({json.dumps(others)},{{opacity:.28,duration:.6}},{start + land * 0.6:.3f});")
        at = start + land
        js.append(
            f"(function(E,T){{gsap.set(E,{{opacity:0,y:50,rotation:{element.tilt - 1.2:.2f}}});"
            f"tl.to(E,{{opacity:1,y:0,rotation:{element.tilt:.2f},duration:.7,ease:'power3.out'}},T);"
            f"{element.js}}})(document.getElementById('e{index}'),{at:.3f});"
        )
        # Between flights the camera keeps breathing: a slow push and a slight turn.
        settle = start + (travel or 0.0)
        pull = 1.6 if wide else 0.0
        hold = length - (travel if index else 0.0) - pull
        if hold > 0.8:
            s = current[2]
            js.append(
                f"tl.to(zoom,{{scale:{s * 1.05:.4f},duration:{hold:.3f},ease:'sine.inOut'}},{settle:.3f});"
                f"tl.to(rig,{{rotationY:{-1.4 * swing:.2f},duration:{hold:.3f},ease:'sine.inOut'}},{settle:.3f});"
            )
        if wide:
            wx, wy, ws = _wide(elements[index - 1 : index + 1])
            at_pull = start + length - pull
            js.append(
                f"tl.to(pan,{{x:{-wx:.1f},y:{-wy:.1f},duration:1.3,ease:'power2.inOut'}},{at_pull:.3f});"
                f"tl.to(zoom,{{scale:{ws:.4f},duration:1.3,ease:'power2.inOut'}},{at_pull:.3f});"
                f"tl.to('#e{index - 1}',{{opacity:1,duration:.6}},{at_pull:.3f});"
            )
            beat_cues.append({"t": round(length - pull, 2), "sfx": "swell"})
            current = (wx, wy, ws)
        for offset, name in element.sfx:
            t = round(land + offset, 2)
            if t < length - 0.1:
                beat_cues.append({"t": t, "sfx": name})
        cues.append(beat_cues)
    js.append("tl.to('.grain',{x:13,y:-9,duration:DURATION,ease:'steps('+Math.max(2,Math.round(DURATION*12))+')'},0);")
    css = _css(theme, colour)
    return (
        {"kind": "board", "camera": "travel", "html": body, "css": css, "js": "".join(js)},
        pictures,
        cues,
    )


def chapter_card(*, number: int, title: str, theme: str, accent: Any) -> dict[str, Any]:
    """The chapter opens on its number in a solid block and its title typed beside it."""
    theme = theme if theme in THEMES else "navy"
    colour = _accent(theme, accent)
    t = THEMES[theme]
    body = (
        "<div class='ground'></div><div class='cam'><div class='rig'><div class='zoom'>"
        f"<div class='box'><b>{number}</b><span>{esc(title.upper()[:28])}</span></div>"
        f"<div class='ttl'>{_w(title[:80])}</div>"
        "</div></div></div><div class='grain'></div>"
    )
    css = _css(theme, colour) + (
        f".box{{position:absolute;left:180px;top:300px;width:220px;height:220px;background:var(--accent);color:#111;"
        "display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px}"
        ".box b{font:800 120px/1 'Inter'}.box span{font:700 16px/1.2 'JetBrains Mono';letter-spacing:3px;text-align:center;padding:0 12px}"
        f".ttl{{position:absolute;left:450px;top:330px;width:1300px;font:650 100px/1.04 {t['head']};letter-spacing:-3px;color:{t['ink']}}}"
    )
    js = (
        "const zoom=stage.querySelector('.zoom'),rig=stage.querySelector('.rig');"
        "tl.fromTo(zoom,{scale:1.14},{scale:1.0,duration:DURATION,ease:'power2.out'},0);"
        "tl.fromTo(rig,{rotationY:-6},{rotationY:2,duration:DURATION,ease:'sine.inOut'},0);"
        "tl.fromTo('.box',{scale:0,rotation:-8},{scale:1,rotation:0,duration:.6,ease:'back.out(1.8)'},.2);"
        "const ws=gsap.utils.toArray('.ttl .w');gsap.set(ws,{opacity:0,x:-20});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,x:0,duration:.45,ease:'power3.out'},.6+i*.1));"
    )
    return {"kind": "chapter", "camera": "push", "html": body, "css": css, "js": js}


def plan_run(beats: list[dict[str, Any]], indices: list[int]) -> list[list[tuple[int, Element]]]:
    """Consecutive drawable beats grouped into passages for the board, each passage short
    enough to render in one go. A beat that cannot become an element breaks the run."""
    runs: list[list[tuple[int, Element]]] = []
    current: list[tuple[int, Element]] = []
    total = 0.0
    last = -2
    for index in indices:
        beat = beats[index]
        element = element_for(beat, index=index)
        seconds = float(beat.get("seconds") or 0)
        contiguous = index == last + 1
        if element is None:
            if current:
                runs.append(current)
            current, total, last = [], 0.0, -2
            continue
        if current and (not contiguous or len(current) >= MAX_RUN_BEATS or total + seconds > MAX_RUN_SECONDS):
            runs.append(current)
            current, total = [], 0.0
        current.append((index, element))
        total += seconds
        last = index
    if current:
        runs.append(current)
    return runs
