"""Render an explainer page frame by frame into an MP4.

The page draws every frame from the time alone: it defines `render(t)` (t in
seconds) and `END` (length in seconds). Needs Playwright with Chromium, PyAV
and Pillow:

    pip install playwright av pillow
    playwright install chromium
    python tools/explainer/render.py tools/explainer/network-setup.html \
        docs/video/network-setup.mp4

Optional: `--poster SECONDS IMAGE` writes a still with a play button.
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path

import av
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

WIDTH, HEIGHT, FPS = 1280, 720, 25


def poster(image: Image.Image, path: Path) -> None:
    """Save `image` at half size with a play button in the middle."""
    image = image.resize((WIDTH // 2, HEIGHT // 2), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image, "RGBA")
    cx, cy, r = image.width // 2, image.height // 2, 44
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(0, 0, 0, 170))
    draw.polygon([(cx - 14, cy - 22), (cx - 14, cy + 22), (cx + 24, cy)], fill="white")
    image.save(path, optimize=True)


def main() -> None:
    """Render the page given on the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("page", type=Path)
    parser.add_argument("video", type=Path)
    parser.add_argument("--poster", nargs=2, metavar=("SECONDS", "IMAGE"))
    args = parser.parse_args()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        page.goto(args.page.resolve().as_uri())

        def frame_at(seconds: float) -> Image.Image:
            page.evaluate(f"render({seconds})")
            png = page.screenshot(type="png")
            return Image.open(io.BytesIO(png)).convert("RGB")

        frames = int(page.evaluate("END") * FPS)
        with av.open(
            str(args.video), "w", format="mp4", options={"movflags": "+faststart"}
        ) as container:
            stream = container.add_stream("libx264", rate=FPS)
            stream.width, stream.height, stream.pix_fmt = WIDTH, HEIGHT, "yuv420p"
            stream.options = {"crf": "24", "preset": "slow", "tune": "animation"}
            for index in range(frames):
                frame = av.VideoFrame.from_image(frame_at(index / FPS))
                container.mux(stream.encode(frame))
            container.mux(stream.encode())
        if args.poster:
            poster(frame_at(float(args.poster[0])), Path(args.poster[1]))
        browser.close()
    print(f"{args.video}: {frames} frames, {args.video.stat().st_size} bytes")


if __name__ == "__main__":
    main()
