"""The film look: every beat that is type, a figure, a date, a document or a picture is
drawn as a browser scene in the motion-graphic style of the house scenes, then played in
the film as a shot that is never regraded.

Maps, globes, terrain, crowds and real footage keep their own renderers. A beat the
browser cannot draw (no Chromium, a scene that fails) stays as the Origins renderer
draws it, so a section is never lost to this pass.

The camera carries from shot to shot: each move starts the way the last one ended
(a push is answered by a pull, a drift left by a drift right), so consecutive shots
read as one travelling camera rather than unrelated moves.

With a board theme, consecutive drawable beats become one passage on a continuous story
board (``board.py``): a single camera travels from card to card, so the passage is
rendered once and cut into each beat's slice, and each beat carries the sound cues of
what happens in it (a sweep for every flight, paper as a card lands, a ticker under a
count).
"""

# ruff: noqa: E501, ASYNC240
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from pathlib import Path
from typing import Any

from app.visual.browser_scenes import board, browser, house
from app.visual.browser_scenes.house import _camera, _frame, _scene, _words, esc
from app.visual.faces import css_position

logger = logging.getLogger(__name__)

__all__ = ["DRAWN", "next_camera", "plan_board", "restyle", "restyle_sync", "scene_for"]

# Origins beat kinds this pass draws in the browser.
DRAWN = frozenset({
    "statement", "name", "chapter", "number", "year", "dateflip", "timeline", "quote",
    "document", "evidence", "still", "parallax", "photo", "annotated",
})  # fmt: skip

# What answers each move, so the camera keeps travelling instead of restarting.
_FOLLOW = {
    "push": "drift_left",
    "drift_left": "pull",
    "pull": "rise",
    "rise": "drift_right",
    "drift_right": "push",
}
_PICTURE_MOVES = ("slow_push", "pan_left", "slow_pull", "pan_right", "tilt_up")


def next_camera(previous: str) -> str:
    return _FOLLOW.get(previous, "push")


def _picture_camera(move: str) -> str:
    moves = {
        "slow_push": "tl.fromTo('.plate',{scale:1.04},{scale:1.16,duration:DURATION,ease:'sine.inOut'},0);",
        "slow_pull": "tl.fromTo('.plate',{scale:1.18},{scale:1.05,duration:DURATION,ease:'sine.inOut'},0);",
        "pan_left": "tl.fromTo('.plate',{scale:1.14,xPercent:2.6},{scale:1.14,xPercent:-2.6,duration:DURATION,ease:'sine.inOut'},0);",
        "pan_right": "tl.fromTo('.plate',{scale:1.14,xPercent:-2.6},{scale:1.14,xPercent:2.6,duration:DURATION,ease:'sine.inOut'},0);",
        "tilt_up": "tl.fromTo('.plate',{scale:1.14,yPercent:2.2},{scale:1.14,yPercent:-2.2,duration:DURATION,ease:'sine.inOut'},0);",
    }  # fmt: skip
    return moves.get(move, moves["slow_push"])


def statement(*, text: str, highlight: str = "", label: str, ghost: str, accent: Any = None,
              camera: str = "push") -> dict[str, Any]:  # fmt: skip
    """The narration's line, a word at a time, with its key word in the accent colour."""
    words = text.split()
    size = 76 if len(text) <= 70 else 60 if len(text) <= 140 else 48
    strip = ".,;:!?\u201c\u201d\"'"
    lit = {w.strip(strip).casefold() for w in highlight.split()}
    spans = "".join(
        "<span class='w{}'>{} </span>".format(" lit" if w.strip(strip).casefold() in lit else "", esc(w))
        for w in words
    )
    body = _frame(label, ghost) + f"<div class='say' style='font-size:{size}px'>{spans}</div>"
    css = (
        ".say{position:absolute;left:120px;top:330px;width:1500px;font-family:'Inter';"
        "font-weight:500;line-height:1.24;letter-spacing:-1px;color:#f4f4f2;max-height:480px;overflow:hidden}"
        ".say .lit{color:var(--accent)}"
    )
    js = (
        "const ws=gsap.utils.toArray('.say .w');gsap.set(ws,{opacity:0,y:14,filter:'blur(6px)'});"
        "const each=Math.min(.12,Math.max(.035,(DURATION*.55)/ws.length));"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,filter:'blur(0px)',duration:.34},.45+i*each));"
    )
    return _scene("statement", body, css, js, accent, camera)


def name(*, text: str, role: str = "", label: str, ghost: str, accent: Any = None,
         camera: str = "push") -> dict[str, Any]:  # fmt: skip
    """A person or organisation named: the name set large, a rule drawn under it."""
    body = (
        _frame(label, ghost)
        + f"<div class='nm'>{_words(text)}</div><div class='bar'></div>"
        + (f"<div class='role'>{esc(role.upper())}</div>" if role else "")
    )
    css = (
        ".nm{position:absolute;left:120px;top:380px;width:1600px;font:600 128px/1.02 'Inter';"
        "letter-spacing:-5px;color:#f6f6f4}"
        ".bar{position:absolute;left:124px;top:560px;width:420px;height:4px;background:var(--accent);transform-origin:0 50%}"
        ".role{position:absolute;left:124px;top:600px;font:500 20px/1.4 'JetBrains Mono';letter-spacing:6px;color:#8a8a92;width:1400px}"
    )
    js = (
        "const ws=gsap.utils.toArray('.nm .w');gsap.set(ws,{opacity:0,yPercent:40});"
        "gsap.set('.bar',{scaleX:0});gsap.set('.role',{opacity:0});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,yPercent:0,duration:.6,ease:'power3.out'},.4+i*.12));"
        "tl.to('.bar',{scaleX:1,duration:.7,ease:'power3.inOut'},.8);"
        "tl.to('.role',{opacity:1,duration:.5},1.1);"
    )
    return _scene("name", body, css, js, accent, camera)


def chapter(*, number: int, title: str, label: str, accent: Any = None,
            camera: str = "pull") -> dict[str, Any]:  # fmt: skip
    """The chapter card: its number large and faint, the title written on beside it."""
    body = (
        "<div class='vignette'></div>"
        f"<div class='cn'>{number:02d}</div><div class='ck'>{esc(label.upper())}</div>"
        f"<div class='ct'>{_words(title)}</div><div class='cr'></div>"
    )
    css = (
        ".cn{position:absolute;left:110px;top:250px;font:700 360px/1 'Inter';letter-spacing:-16px;color:#fff;opacity:.08}"
        ".ck{position:absolute;left:124px;top:640px;font:500 20px/1 'JetBrains Mono';letter-spacing:7px;color:var(--accent)}"
        ".ct{position:absolute;left:120px;top:680px;width:1600px;font:600 92px/1.05 'Inter';letter-spacing:-3px;color:#f6f6f4}"
        ".cr{position:absolute;left:124px;top:610px;width:1100px;height:1px;background:#3a3a40;transform-origin:0 50%}"
    )
    js = (
        "gsap.set('.cn',{opacity:0,y:40});gsap.set('.ck',{opacity:0});gsap.set('.cr',{scaleX:0});"
        "const ws=gsap.utils.toArray('.ct .w');gsap.set(ws,{opacity:0,y:30});"
        "tl.to('.cn',{opacity:.08,y:0,duration:1.2,ease:'power3.out'},.1);"
        "tl.to('.cr',{scaleX:1,duration:.9,ease:'power3.inOut'},.3);"
        "tl.to('.ck',{opacity:1,duration:.5},.5);"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.55,ease:'power3.out'},.65+i*.1));"
    )
    scene = _scene("chapter", body, css, "", accent, camera)
    scene["js"] = _camera(camera) + js
    return scene


def year(*, value: str, text: str, label: str, ghost: str, accent: Any = None,
         camera: str = "push") -> dict[str, Any]:  # fmt: skip
    """A year: split-flap digits that roll into place, what happened written under them."""
    digits = "".join(f"<div class='d'><span>{esc(c)}</span></div>" for c in value[:6])
    body = _frame(label, ghost) + f"<div class='flap'>{digits}</div><div class='line'>{_words(text)}</div>"
    css = (
        ".flap{position:absolute;left:120px;top:330px;display:flex;gap:18px}"
        ".flap .d{width:170px;height:230px;background:#16161a;border-radius:10px;display:flex;align-items:center;"
        "justify-content:center;font:600 170px/1 'Inter';color:#f6f6f4;box-shadow:inset 0 -115px 0 rgba(255,255,255,.025),0 20px 50px rgba(0,0,0,.5);"
        "position:relative;overflow:hidden}"
        ".flap .d:after{content:'';position:absolute;left:0;right:0;top:50%;height:2px;background:#050505}"
        ".line{position:absolute;left:120px;top:620px;width:1400px;font:400 40px/1.35 'Inter';color:#9c9ca4;max-height:180px;overflow:hidden}"
        ".line .w:first-child{color:var(--accent)}"
    )
    js = (
        "const ds=gsap.utils.toArray('.flap .d');gsap.set(ds,{opacity:0,rotationX:-90,transformPerspective:900});"
        "ds.forEach((d,i)=>tl.to(d,{opacity:1,rotationX:0,duration:.6,ease:'back.out(1.6)'},.4+i*.12));"
        "const ws=gsap.utils.toArray('.line .w');gsap.set(ws,{opacity:0,y:8});"
        "ws.forEach((w,i)=>tl.to(w,{opacity:1,y:0,duration:.25},1.1+i*.05));"
    )
    return _scene("year", body, css, js, accent, camera)


def picture(*, label: str, callout: str = "", accent: Any = None, move: str = "slow_push",
            framed: bool = False, position: str = "50% 30%") -> dict[str, Any]:  # fmt: skip
    """A real picture filling the frame with a slow camera move, a soft vignette and fine
    grain; its label in small mono type, and a callout drawn onto it when it has one.
    ``framed`` sets it as a print on the dark ground instead."""
    plate = f"<div class='plate'><img class='pic' style='object-position:{position}'></div>"
    body = (
        (f"<div class='vignette'></div><div class='print'>{plate}</div>" if framed else plate)
        + "<div class='shade'></div><div class='grain'></div>"
        + (f"<div class='tag'><i></i>{esc(label.upper()[:60])}</div>" if label else "")
        + (f"<div class='co'><div class='dot'></div><div class='ln'></div><div class='bx'>{esc(callout.upper()[:40])}</div></div>" if callout else "")
    )
    css = (
        ".plate{position:absolute;inset:0;overflow:hidden}"
        ".pic{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;filter:grayscale(1) contrast(1.08) brightness(.9)}"
        ".print{position:absolute;left:300px;top:110px;width:1320px;height:740px;overflow:hidden;"
        "box-shadow:0 40px 90px rgba(0,0,0,.7);outline:1px solid rgba(255,255,255,.12)}"
        ".print .plate{inset:0}"
        ".shade{position:absolute;inset:0;background:radial-gradient(ellipse at 50% 45%,rgba(0,0,0,0) 45%,rgba(0,0,0,.62) 100%),"
        "linear-gradient(180deg,rgba(0,0,0,0) 62%,rgba(0,0,0,.55) 100%)}"
        ".grain{position:absolute;inset:-50%;opacity:.07;background-image:repeating-radial-gradient(circle at 17% 32%,#fff 0 1px,transparent 1px 3px);"
        "mix-blend-mode:overlay}"
        ".tag{position:absolute;left:120px;top:96px;font:500 16px/1 'JetBrains Mono';letter-spacing:5px;color:#e6e6e2;display:flex;gap:12px;align-items:center}"
        ".tag i{width:4px;height:16px;background:var(--accent)}"
        ".co{position:absolute;left:930px;top:430px}"
        ".co .dot{position:absolute;left:-7px;top:-7px;width:14px;height:14px;border:2px solid #fff;border-radius:50%}"
        ".co .ln{position:absolute;left:6px;top:0;width:190px;height:1px;background:#fff;transform-origin:0 50%;transform:rotate(-24deg)}"
        ".co .bx{position:absolute;left:180px;top:-104px;padding:9px 14px;background:#f2f1ed;color:#0b0b0d;"
        "font:600 17px/1 'JetBrains Mono';letter-spacing:4px;white-space:nowrap}"
    )
    js = (
        "document.querySelector('.pic').src=ASSETS.picture||'';"
        + _picture_camera(move)
        + "gsap.set('.plate',{opacity:0});tl.to('.plate',{opacity:1,duration:.6},0);"
        + ("tl.fromTo('.print',{y:40,rotation:-.8},{y:0,rotation:0,duration:1,ease:'power3.out'},0);" if framed else "")
        + "tl.to('.grain',{x:13,y:-9,duration:DURATION,ease:'steps('+Math.max(2,Math.round(DURATION*12))+')'},0);"
        "gsap.set('.tag',{opacity:0,x:-14});tl.to('.tag',{opacity:1,x:0,duration:.6},.5);"
        "gsap.set('.co .dot,.co .bx',{opacity:0});gsap.set('.co .ln',{scaleX:0});"
        "tl.to('.co .dot',{opacity:1,duration:.3},.9);tl.to('.co .ln',{scaleX:1,duration:.5,ease:'power2.inOut'},1.0);"
        "tl.fromTo('.co .bx',{opacity:0,y:8},{opacity:1,y:0,duration:.4},1.4);"
    )
    scene = _scene("picture", body, css, "", accent, "none")
    scene["js"] = js
    return scene


def scene_for(beat: dict[str, Any], *, label: str, number: int, accent: Any, camera: str,
              ) -> tuple[dict[str, Any], dict[str, str]] | None:  # fmt: skip
    """The browser scene for one planned beat, with the pictures it needs, or None when
    this beat is better left to the Origins renderer."""
    kind = str(beat.get("kind") or "")
    ghost = f"{number % 100:02d}"
    common = {"label": label, "ghost": ghost, "accent": accent, "camera": camera}
    text = " ".join(str(beat.get("text") or "").split())
    if kind == "chapter":
        title = text or label
        return chapter(number=int(beat.get("number") or 1), title=title, label=label,
                       accent=accent, camera="pull"), {}  # fmt: skip
    if kind == "statement" and text:
        return statement(text=text, highlight=str(beat.get("highlight") or ""), **common), {}
    if kind == "name" and text:
        return name(text=text, role=str(beat.get("role") or ""), **common), {}
    if kind == "number":
        line = f"{beat.get('value') or ''} {beat.get('label') or ''}".strip()
        figure = house.split_figure(line)
        if figure:
            return house.figure(text=str(beat.get("label") or line), number=figure, **common), {}
        return statement(text=line, highlight=str(beat.get("value") or ""), **common), {}
    if kind in {"year", "dateflip"}:
        value = str(beat.get("value") or "").strip()
        if value:
            return year(value=value, text=str(beat.get("label") or ""), **common), {}
        return None
    if kind == "timeline":
        events = beat.get("events") or []
        years = [house._YEAR.search(str(e.get("date") or "")) for e in events]
        found = list(dict.fromkeys(m.group(1) for m in years if m))
        if len(found) >= 2:
            line = "; ".join(str(e.get("label") or "") for e in events if e.get("label"))[:200]
            return house.timeline(text=line or label, years=found, **common), {}
        return None
    if kind == "quote" and text:
        return house.quote(text=text, speaker=str(beat.get("speaker") or ""), **common), {}
    if kind == "document" and text:
        return house.document(text=text, kind=str(beat.get("source") or "record")[:24],
                              dated=str(beat.get("date") or ""), **common), {}  # fmt: skip
    if kind == "evidence":
        headline = " ".join(str(beat.get("headline") or "").split())
        if headline:
            return house.document(text=headline[:220], kind=str(beat.get("kicker") or "record")[:24],
                                  dated=str(beat.get("date") or ""), **common), {}  # fmt: skip
        return None
    if kind in {"still", "parallax", "photo", "annotated"}:
        images = [str(p) for p in beat.get("images") or [] if p]
        if not images or not Path(images[0]).is_file():
            return None
        labels = [str(x) for x in beat.get("labels") or [] if x]
        move = _PICTURE_MOVES[number % len(_PICTURE_MOVES)]
        return picture(label=labels[0] if labels else "", callout=str(beat.get("callout") or ""),
                       accent=accent, move=move, framed=kind == "photo",
                       position=css_position(images[0], (1920, 1080))), {"picture": images[0]}  # fmt: skip
    return None


async def _render_one(scene: dict[str, Any], pictures: dict[str, str], seconds: float,
                      folder: Path, fps: int) -> Path:  # fmt: skip
    key = hashlib.sha256(
        json.dumps([scene, sorted(pictures.items()), round(seconds, 3), fps], sort_keys=True).encode()
    ).hexdigest()[:16]
    output = folder / f"shot-{key}.mp4"
    if not output.is_file():
        await browser.render(scene, seconds=seconds, folder=folder / f"shot-{key}", output=output,
                             pictures=pictures, fps=fps)  # fmt: skip
    return output


def _label(labels: list[str] | None, index: int, fallback: str) -> str:
    return (labels[index] if labels and index < len(labels) else "") or fallback


def plan_board(beats: list[dict[str, Any]], *, theme: str, accent: Any,
               labels: list[str] | None = None, label: str = "") -> list[dict[str, Any]]:  # fmt: skip
    """Group the drawable beats into board passages and give every beat in a passage its
    sound cues; inside a passage the cut is the camera's own flight, so the beats after
    the first are joined by a plain cut. Deterministic: planning the same beats twice
    gives the same passages, so the sound can be designed before the picture exists."""
    indices = [
        i for i, beat in enumerate(beats)
        if str(beat.get("kind") or "") in DRAWN and str(beat.get("kind")) != "chapter"
        and float(beat.get("seconds") or 0) >= 0.6
    ]  # fmt: skip
    passages: list[dict[str, Any]] = []
    for run in board.plan_run(beats, indices):
        order = [i for i, _ in run]
        seconds = [float(beats[i]["seconds"]) for i in order]
        crumb = _label(labels, order[0], label)
        scene, pictures, cues = board.scene([e for _, e in run], seconds, theme=theme,
                                            accent=accent, crumb=crumb)  # fmt: skip
        for n, i in enumerate(order):
            beats[i]["sfx_events"] = cues[n]
            if n:
                beats[i]["transition"] = "cut"
                beats[i].pop("transition_seconds", None)
        passages.append({"indices": order, "seconds": seconds, "scene": scene,
                         "pictures": pictures, "kinds": [e.kind for _, e in run]})  # fmt: skip
    return passages


async def _render_passage(passage: dict[str, Any], folder: Path, fps: int, parts: int) -> list[Path]:
    """One passage rendered once, then cut into a clip per beat (frame-exact, so the
    camera never jumps where one beat hands over to the next)."""
    seconds = passage["seconds"]
    key = hashlib.sha256(
        json.dumps([passage["scene"], sorted(passage["pictures"].items()),
                    [round(s, 3) for s in seconds], fps], sort_keys=True).encode()  # fmt: skip
    ).hexdigest()[:16]
    whole = folder / f"board-{key}.mp4"
    if not whole.is_file():
        await browser.render_parallel(passage["scene"], seconds=sum(seconds), folder=folder / f"board-{key}",
                                      output=whole, pictures=passage["pictures"], fps=fps, parts=parts)  # fmt: skip
    clips: list[Path] = []
    total = 0.0
    for n, length in enumerate(seconds):
        first, last = round(total * fps), round((total + length) * fps)
        total += length
        clip = folder / f"board-{key}-{n}.mp4"
        if not clip.is_file():
            job = await asyncio.create_subprocess_exec(
                "ffmpeg", "-loglevel", "error", "-y", "-i", str(whole),
                "-vf", f"trim=start_frame={first}:end_frame={max(last, first + 1)},setpts=PTS-STARTPTS",
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                str(clip), stderr=asyncio.subprocess.PIPE,
            )  # fmt: skip
            _, problems = await job.communicate()
            if job.returncode != 0 or not clip.is_file():
                raise browser.SceneFailed(f"The passage could not be cut: {problems.decode()[-300:]}")
        clips.append(clip)
    return clips


def _as_footage(beat: dict[str, Any], path: Path, kind: str, seconds: float) -> None:
    kept = {k: beat[k] for k in ("source", "transition", "transition_seconds", "sfx_events") if k in beat}
    beat.clear()
    beat.update({
        "kind": "footage", "own_look": True, "clip": str(path), "url": str(path),
        "drawn_as": kind, "seconds": seconds, "start": 0.0, "label": "", "credit": "",
    }, **kept)  # fmt: skip


async def restyle(beats: list[dict[str, Any]], *, folder: Path, label: str, accent: Any,
                  fps: int = browser.FPS, cancel: threading.Event | None = None,
                  start_number: int = 0, labels: list[str] | None = None,
                  parallel: int = 2, theme: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Turn each drawable beat into a rendered browser shot, in place.

    A converted beat becomes ``footage`` with ``own_look`` and keeps its length and its
    transition, so cuts and wipes between shots still play. Returns what was drawn.
    """
    folder.mkdir(parents=True, exist_ok=True)
    drawn: list[str] = []
    failed: list[str] = []
    on_board: set[int] = set()
    if theme:
        passages = plan_board(beats, theme=theme, accent=accent, labels=labels, label=label)
        for passage in passages:
            if cancel is not None and cancel.is_set():
                break
            clips = None
            # A busy worker can make the split render stumble: try again in one browser
            # before giving the passage up. Its beats then get a drawn scene each below,
            # never a bare picture.
            for parts in (max(2, parallel + 1), 1):
                try:
                    clips = await _render_passage(passage, folder, fps, parts=parts)
                    break
                except browser.BrowserUnavailable:
                    return {"drawn": drawn, "failed": failed + passage["kinds"]}
                except Exception as exc:  # noqa: BLE001 - retried, then drawn shot by shot
                    logger.warning("film_board_failed parts=%s %s: %s", parts,
                                   type(exc).__name__, str(exc)[:300])  # fmt: skip
            if clips is None:
                continue
            on_board.update(passage["indices"])
            for index, clip, seconds in zip(passage["indices"], clips, passage["seconds"], strict=True):
                kind = str(beats[index].get("kind") or "")
                _as_footage(beats[index], clip, kind, seconds)
                drawn.append(kind)
    jobs: list[tuple[int, str, float, dict[str, Any], dict[str, str]]] = []
    camera = "push"
    for index, beat in enumerate(beats):
        kind = str(beat.get("kind") or "")
        seconds = float(beat.get("seconds") or 0)
        if kind not in DRAWN or seconds < 0.6 or index in on_board:
            continue
        camera = next_camera(camera)
        shown = _label(labels, index, label)
        if theme and kind == "chapter":
            planned = (board.chapter_card(number=int(beat.get("number") or 1),
                                          title=" ".join(str(beat.get("text") or shown).split()),
                                          theme=theme, accent=accent), {})  # fmt: skip
        else:
            planned = scene_for(beat, label=shown, number=start_number + index + 1, accent=accent,
                                camera=camera)  # fmt: skip
        if planned is not None:
            jobs.append((index, kind, seconds, *planned))
    # Two browsers at a time: rendering is bound by the screenshots, not one core.
    gate = asyncio.Semaphore(max(1, parallel))
    missing = asyncio.Event()

    async def run(job: tuple[int, str, float, dict[str, Any], dict[str, str]]) -> Path | None:
        index, kind, seconds, scene, pictures = job
        async with gate:
            if missing.is_set() or (cancel is not None and cancel.is_set()):
                return None
            try:
                return await _render_one(scene, pictures, seconds, folder, fps)
            except browser.BrowserUnavailable:
                missing.set()
            except Exception as exc:  # noqa: BLE001 - the Origins drawing of this beat stands
                logger.warning("film_scene_failed %s %s: %s", kind, type(exc).__name__, str(exc)[:300])
            return None

    paths = await asyncio.gather(*(run(job) for job in jobs))
    for job, path in zip(jobs, paths, strict=True):
        index, kind, seconds = job[0], job[1], job[2]
        if path is None:
            failed.append(kind)
            continue
        _as_footage(beats[index], path, kind, seconds)
        drawn.append(kind)
    return {"drawn": drawn, "failed": failed}


def restyle_sync(beats: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """``restyle`` for code running in a worker thread: the browsers get an event loop of
    their own, so a busy server loop can never stall them into timing out."""
    return asyncio.run(restyle(beats, **kwargs))
