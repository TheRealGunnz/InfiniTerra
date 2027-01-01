"""The "still downloading" notice, played where the video would be.

A player only takes video, so the message is drawn into one: still frames,
ten minutes long, so it doesn't end and roll on to the next episode."""

import asyncio
import hashlib
import logging
from pathlib import Path

from .settings import get_settings

log = logging.getLogger("infiniterra")
_FONTS = ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
_SECONDS = 600
_KEEP = 500             # notices on disk
_LOCK = asyncio.Lock()


def folder() -> Path:
    return Path(get_settings().search_cache_path).parent / "notices"


def time_left(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return "Time left: not known yet"
    if seconds > 24 * 3600:
        return "Time left: more than a day"
    minutes = round(seconds / 60)
    if minutes < 1:
        return "Time left: less than a minute"
    if minutes < 60:
        return f"Time left: about {minutes} minute{'s' if minutes > 1 else ''}"
    return f"Time left: about {minutes // 60} h {minutes % 60} min"


def lines(service: str, progress: dict) -> list[str]:
    percent = progress.get("percent")
    if progress.get("state") == "queued":
        head, done = f"Waiting to download on {service}", "Not started yet"
    else:
        head = f"Still downloading on {service}"
        done = "Just starting" if percent is None else \
            "Less than 1% done" if percent < 1 else f"{min(int(percent), 99)}% done"
    return [head, done, time_left(progress.get("eta")),
            "Go back and open it again to update this.",
            "A result marked ⚡ plays right away."]


async def notice(text: list[str]) -> str | None:
    """The file name of a video showing these lines; None if it can't be made."""
    text = [t.replace("⚡", "as cached") for t in text]       # not in the font
    name = hashlib.sha256("\n".join(text).encode()).hexdigest()[:32] + ".mp4"
    out = folder() / name
    if out.exists():
        return name
    font = next((f for f in _FONTS if Path(f).exists()), None)
    try:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None
    if not font:
        return None
    async with _LOCK:
        out.parent.mkdir(parents=True, exist_ok=True)
        for old in sorted(out.parent.glob("*.mp4"), key=lambda p: p.stat().st_mtime)[:-_KEEP]:
            old.unlink(missing_ok=True)
        draw, sources = [], []
        for i, line in enumerate(text):
            src = out.with_suffix(f".{i}.txt")     # a file: nothing to escape
            src.write_text(line, encoding="utf-8")
            sources.append(src)
            size, colour = (58, "white") if i == 0 else (48, "white") if i < 3 \
                else (30, "0xaaaaaa")
            draw.append(f"drawtext=fontfile={font}:textfile={src}:expansion=none:"
                        f"fontsize={size}:fontcolor={colour}:x=(w-text_w)/2:y={170 + i * 90}")
        part = out.with_suffix(".part.mp4")
        try:
            proc = await asyncio.create_subprocess_exec(
                ffmpeg, "-v", "error", "-y",
                "-f", "lavfi", "-i", f"color=c=0x101014:s=1280x720:r=1:d={_SECONDS}",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-shortest",
                "-vf", ",".join(draw), "-c:v", "libx264", "-preset", "ultrafast",
                "-tune", "stillimage", "-pix_fmt", "yuv420p", "-g", "10",
                "-c:a", "aac", "-b:a", "16k", "-movflags", "+faststart", str(part),
                stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(proc.communicate(), 30)
            if proc.returncode:
                log.warning("notice video failed: %s", err.decode(errors="replace")[:200])
                return None
            part.replace(out)
        except (OSError, asyncio.TimeoutError) as exc:
            log.warning("notice video failed: %s", type(exc).__name__)
            return None
        finally:
            for f in (*sources, part):
                f.unlink(missing_ok=True)
    return name
