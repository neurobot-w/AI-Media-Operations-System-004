"""Renders a written motion-graphic scene to film, frame by frame, in headless Chromium.

A scene is three strings (HTML, CSS, JavaScript) that animate a 1920x1080 stage on one
paused GSAP timeline. Nothing runs in real time: for every frame the timeline is moved to
that frame's time and the page is photographed, so the result is identical on every
render and never drops a frame however slow the machine is.

The page is sealed: fonts and GSAP are inlined, the browser is started behind a dead
proxy so it can reach no network address, and scene code runs in the browser's own
sandboxed page, not in our process. Pictures are copied beside the page and are the only
files it is given.

Chromium is found from ``CHROMIUM_BIN``, then ``chromium``/``chromium-browser`` on the
path. Without it ``BrowserUnavailable`` is raised and the caller keeps its own renderer.
"""

# ruff: noqa: E501, ASYNC240
from __future__ import annotations

import asyncio
import base64
import glob
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

VENDOR = Path(__file__).with_name("vendor")
WIDTH, HEIGHT, FPS = 1920, 1080, 30
FONTS = (
    ("Inter", "inter.woff2", "100 900"),
    ("JetBrains Mono", "jetbrains-mono.woff2", "100 800"),
    ("Fraunces", "fraunces.woff2", "100 900"),
)


class BrowserUnavailable(RuntimeError):
    """Chromium is not installed where this worker runs."""


class SceneFailed(RuntimeError):
    """The scene did not load or did not draw."""


def find_browser() -> str | None:
    configured = os.environ.get("CHROMIUM_BIN", "").strip()
    if configured and Path(configured).is_file():
        return configured
    for name in ("chromium", "chromium-browser", "chrome-headless-shell", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    shells = glob.glob(
        str(Path.home() / ".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")
    )
    return sorted(shells)[-1] if shells else None


def _data(name: str, mime: str) -> str:
    return f"data:{mime};base64," + base64.b64encode((VENDOR / name).read_bytes()).decode()


def page(scene: dict[str, Any], seconds: float, assets: dict[str, str] | None = None) -> str:
    """The sealed page for a scene. ``assets`` maps a name to a file beside the page."""
    faces = "\n".join(
        f"@font-face{{font-family:'{family}';src:url({_data(file, 'font/woff2')}) "
        f"format('woff2');font-weight:{weight};font-display:block}}"
        for family, file, weight in FONTS
    )
    gsap = (VENDOR / "gsap.min.js").read_text(encoding="utf-8")
    # "</script" inside scene code would end our script block early.
    js = str(scene.get("js") or "").replace("</script", "<\\/script")
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{faces}
*{{box-sizing:border-box;animation:none!important;transition:none!important}}
html,body{{margin:0;width:{WIDTH}px;height:{HEIGHT}px;overflow:hidden;background:#050505}}
#stage{{position:absolute;inset:0;width:{WIDTH}px;height:{HEIGHT}px;overflow:hidden;
color:#f2f2f0;font-family:'Inter',sans-serif;transform-origin:50% 50%}}
{scene.get("css") or ""}
</style></head><body><div id="stage">{scene.get("html") or ""}</div>
<script>{gsap}</script>
<script>
window.__errors=[];window.onerror=(m)=>{{window.__errors.push(String(m));}};
const DURATION={seconds:.3f};const ASSETS={json.dumps(assets or {})};
const tl=gsap.timeline({{paused:true,defaults:{{ease:"power2.out"}}}});
try{{(function(tl,gsap,DURATION,ASSETS,stage){{
{js}
}})(tl,gsap,DURATION,ASSETS,document.getElementById("stage"));}}
catch(e){{window.__errors.push(String(e&&e.stack||e));}}
window.__length=()=>tl.duration();
window.__seek=(t)=>{{tl.seek(Math.max(0,Math.min(t,Math.max(tl.duration(),0.001))),false);return true;}};
window.__report=()=>{{
  const out=[];const all=document.querySelectorAll("#stage *");
  for(const el of all){{
    const own=[...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim().length>1);
    if(!own)continue;const s=getComputedStyle(el);
    if(+s.opacity<0.05||s.visibility==="hidden"||s.display==="none")continue;
    const r=el.getBoundingClientRect();if(r.width<2||r.height<2)continue;
    out.push({{text:el.textContent.trim().slice(0,60),x:r.left,y:r.top,w:r.width,h:r.height,
      size:parseFloat(s.fontSize),outside:r.left<-2||r.top<-2||r.right>{WIDTH}+2||r.bottom>{HEIGHT}+2}});
  }}
  return JSON.stringify({{errors:window.__errors,texts:out,length:tl.duration(),
    tweens:tl.getChildren(true,true,false).length}});
}};
</script></body></html>"""


class _Session:
    """One page of one headless browser, driven over the DevTools protocol."""

    def __init__(self, process: subprocess.Popen[bytes], socket: Any, profile: str) -> None:
        self.process, self.socket, self.profile = process, socket, profile
        self.counter, self.session_id = 0, ""

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.counter += 1
        message: dict[str, Any] = {"id": self.counter, "method": method, "params": params or {}}
        if self.session_id:
            message["sessionId"] = self.session_id
        await self.socket.send(json.dumps(message))
        while True:
            answer = json.loads(await asyncio.wait_for(self.socket.recv(), timeout=60))
            if answer.get("id") == self.counter:
                if "error" in answer:
                    raise SceneFailed(str(answer["error"].get("message"))[:300])
                return answer.get("result") or {}

    async def evaluate(self, expression: str) -> Any:
        result = await self.call(
            "Runtime.evaluate", {"expression": expression, "returnByValue": True}
        )
        return (result.get("result") or {}).get("value")

    async def shot(self, quality: int = 92) -> bytes:
        result = await self.call(
            "Page.captureScreenshot",
            {"format": "jpeg", "quality": quality, "optimizeForSpeed": True},
        )
        return base64.b64decode(result["data"])

    async def close(self) -> None:
        try:
            await self.socket.close()
        finally:
            self.process.kill()
            self.process.wait(timeout=10)
            shutil.rmtree(self.profile, ignore_errors=True)


async def _open(url: str) -> _Session:
    import websockets

    binary = find_browser()
    if not binary:
        raise BrowserUnavailable("Chromium is not installed on this worker.")
    profile = tempfile.mkdtemp(prefix="scene-browser-")
    process = subprocess.Popen(  # noqa: S603, ASYNC220
        [
            binary, "--headless", "--remote-debugging-port=0", f"--user-data-dir={profile}",
            "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--mute-audio",
            "--disable-background-networking", "--disable-extensions", "--no-first-run",
            # Containers have a small /dev/shm and a service user without a home folder.
            "--disable-dev-shm-usage", "--disable-crash-reporter",
            # A dead proxy: the page can reach no network address, by name or by number.
            "--proxy-server=http://127.0.0.1:9", "--force-device-scale-factor=1",
            f"--window-size={WIDTH},{HEIGHT}", "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        env={**os.environ, "HOME": profile},
    )  # fmt: skip
    endpoint = ""
    loop = asyncio.get_running_loop()
    for _ in range(200):
        line = await loop.run_in_executor(None, process.stderr.readline)  # type: ignore[union-attr]
        if not line:
            break
        text = line.decode("utf-8", "replace")
        if "DevTools listening on" in text:
            endpoint = text.split("DevTools listening on", 1)[1].strip()
            break
    if not endpoint:
        process.kill()
        shutil.rmtree(profile, ignore_errors=True)
        raise BrowserUnavailable("Chromium started but did not open its control port.")
    socket = await websockets.connect(endpoint, max_size=64 * 1024 * 1024)
    session = _Session(process, socket, profile)
    try:
        target = await session.call("Target.createTarget", {"url": "about:blank"})
        attached = await session.call(
            "Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}
        )
        session.session_id = attached["sessionId"]
        await session.call("Page.enable")
        await session.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False},
        )
        await session.call("Page.navigate", {"url": url})
        # Pictures and fonts are inlined or beside the page; on a busy worker they can
        # still take a while to decode, so the page gets half a minute to be ready.
        for _ in range(300):
            if await session.evaluate(
                "document.readyState==='complete' && typeof window.__seek==='function'"
            ):
                break
            await asyncio.sleep(0.1)
        else:
            raise SceneFailed("The scene page did not finish loading.")
        await session.evaluate("document.fonts.ready.then(()=>true)")
    except BaseException:
        await session.close()
        raise
    return session


def _write(scene: dict[str, Any], seconds: float, folder: Path,
           pictures: dict[str, str] | None) -> Path:  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    assets: dict[str, str] = {}
    for name, source in (pictures or {}).items():
        path = Path(source)
        if path.is_file():
            local = f"asset-{len(assets)}{path.suffix.lower() or '.jpg'}"
            shutil.copyfile(path, folder / local)
            assets[name] = local
    target = folder / "scene.html"
    target.write_text(page(scene, seconds, assets), encoding="utf-8")
    return target


async def stills(scene: dict[str, Any], *, seconds: float, folder: Path,
                 pictures: dict[str, str] | None = None,
                 moments: tuple[float, ...] = (0.15, 0.55, 0.95)) -> dict[str, Any]:  # fmt: skip
    """Test frames at the given shares of the shot, with what the page reports there."""
    target = _write(scene, seconds, folder, pictures)
    session = await _open(target.as_uri())
    try:
        frames, reports = [], []
        for number, share in enumerate(moments):
            await session.evaluate(f"window.__seek({seconds * share:.4f})")
            path = folder / f"still-{number}.jpg"
            path.write_bytes(await session.shot())
            frames.append(path)
            reports.append(json.loads(await session.evaluate("window.__report()") or "{}"))
        return {"frames": frames, "reports": reports}
    finally:
        await session.close()


async def render_parallel(scene: dict[str, Any], *, seconds: float, folder: Path, output: Path,
                          pictures: dict[str, str] | None = None, fps: int = FPS,
                          parts: int = 3) -> dict[str, Any]:  # fmt: skip
    """A long shot split into ``parts`` stretches, each photographed by its own browser at
    the same time, then joined without re-encoding. The page is seekable, so every
    stretch draws exactly the frames the whole shot would."""
    count = max(1, round(seconds * fps))
    parts = max(1, min(parts, count // (fps * 4) or 1))
    if parts == 1:
        return await render(scene, seconds=seconds, folder=folder, output=output,
                            pictures=pictures, fps=fps)  # fmt: skip
    bounds = [round(count * i / parts) for i in range(parts + 1)]
    pieces = [folder / f"part-{i}.mp4" for i in range(parts)]
    await asyncio.gather(*(
        render(scene, seconds=seconds, folder=folder / f"part-{i}", output=pieces[i],
               pictures=pictures, fps=fps, frames=range(bounds[i], bounds[i + 1]))
        for i in range(parts)
    ))  # fmt: skip
    listing = folder / "parts.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in pieces), encoding="utf-8")
    joined = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
        "-c", "copy", "-movflags", "+faststart", str(output),
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, problems = await joined.communicate()
    if joined.returncode != 0 or not output.is_file():
        raise SceneFailed(f"The stretches could not be joined: {problems.decode()[-300:]}")
    return {"frames": count, "fps": fps, "width": WIDTH, "height": HEIGHT, "path": str(output),
            "parts": parts}  # fmt: skip


async def render(scene: dict[str, Any], *, seconds: float, folder: Path, output: Path,
                 pictures: dict[str, str] | None = None, fps: int = FPS,
                 frames: range | None = None) -> dict[str, Any]:  # fmt: skip
    """The whole shot as an MP4: every frame sought and photographed, then encoded.
    ``frames`` limits it to a stretch of the shot."""
    target = _write(scene, seconds, folder, pictures)
    span = frames if frames is not None else range(max(1, round(seconds * fps)))
    count = len(span)
    session = await _open(target.as_uri())
    encoder = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(fps),
        "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "16",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
        stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        for frame in span:
            await session.evaluate(f"window.__seek({frame / fps:.5f})")
            encoder.stdin.write(await session.shot(95))  # type: ignore[union-attr]
            await encoder.stdin.drain()  # type: ignore[union-attr]
        encoder.stdin.close()  # type: ignore[union-attr]
        _, problems = await encoder.communicate()
    finally:
        await session.close()
        if encoder.returncode is None:
            encoder.kill()
    if encoder.returncode != 0 or not output.is_file():
        raise SceneFailed(f"The frames could not be encoded: {problems.decode()[-300:]}")
    return {"frames": count, "fps": fps, "width": WIDTH, "height": HEIGHT, "path": str(output)}
