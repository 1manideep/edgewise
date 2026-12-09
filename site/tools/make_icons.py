"""Make the site's tab and home-screen icons from the Edgewise mark.

The mark is the header's #i-mark (src/page.html): three points joined like a walk on the graph, the first
two filled and the last hollow, on a 24-unit grid, in the brand blue #7c8cff (--brand in page.html).
This writes, into public/:

  icon.svg              the tab icon: the bare mark, no backing, cropped close so it fills the tab's 16 px
  favicon.ico           the same at 16, 32 and 48 px, for browsers and tools that ask for /favicon.ico
  apple-touch-icon.png  180 px for a phone's home screen: the mark on the night sky (#04050b), full bleed,
                        since the phone rounds the corners itself and fills transparency with black

Run it after changing the mark: python3 site/tools/make_icons.py. It needs Pillow and nothing else, and
draws each PNG at 16 times its size and scales it down, so the edges are smooth.
"""

from pathlib import Path

from PIL import Image, ImageDraw

BRAND = "#7c8cff"
SKY = "#04050b"
# The mark on its 24-unit grid, as in #i-mark: two filled points, one hollow point, two links.
R = 2.4
STROKE = 2.0
FILLED = [(5.0, 17.0), (12.0, 7.0)]
HOLLOW = (19.0, 15.0)
LINKS = [((6.4, 15.0), (10.6, 9.0)), ((13.6, 8.6), (17.6, 13.2))]
# The tab icon's crop: the mark spans x 2.6 to 22.4 and y 4.6 to 19.4, so a 22-unit square round its
# middle (12.5, 12) leaves a hair of room on the left and right.
TAB_BOX = (1.5, 1.0, 22.0)

PUBLIC = Path(__file__).resolve().parent.parent / "public"


def svg() -> str:
    x, y, s = TAB_BOX
    dots = "".join(f'<circle cx="{cx:g}" cy="{cy:g}" r="{R:g}" fill="{BRAND}"/>' for cx, cy in FILLED)
    path = "".join(f"M{a[0]:g} {a[1]:g} {b[0]:g} {b[1]:g}" for a, b in LINKS)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:g} {y:g} {s:g} {s:g}">'
        f"{dots}"
        f'<circle cx="{HOLLOW[0]:g}" cy="{HOLLOW[1]:g}" r="{R:g}" fill="none" stroke="{BRAND}" stroke-width="{STROKE:g}"/>'
        f'<path d="{path}" fill="none" stroke="{BRAND}" stroke-width="{STROKE:g}" stroke-linecap="round"/>'
        "</svg>\n"
    )


def draw(px: int, box: tuple[float, float, float], back: str | None) -> Image.Image:
    """The mark at px by px: box is the grid square shown (x, y, size); back fills the square, or None."""
    ss = 16
    n = px * ss
    im = Image.new("RGBA", (n, n), back or (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x0, y0, size = box
    k = n / size

    def at(x: float, y: float) -> tuple[float, float]:
        return ((x - x0) * k, (y - y0) * k)

    def disc(c: tuple[float, float], r: float) -> None:
        cx, cy = at(*c)
        d.ellipse((cx - r * k, cy - r * k, cx + r * k, cy + r * k), fill=BRAND)

    for c in FILLED:
        disc(c, R)
    for a, b in LINKS:   # a line with round caps
        d.line((*at(*a), *at(*b)), fill=BRAND, width=round(STROKE * k))
        disc(a, STROKE / 2)
        disc(b, STROKE / 2)
    cx, cy = at(*HOLLOW)
    ro, w = (R + STROKE / 2) * k, STROKE * k
    d.ellipse((cx - ro, cy - ro, cx + ro, cy + ro), outline=BRAND, width=round(w))
    return im.resize((px, px), Image.LANCZOS)


def main() -> None:
    (PUBLIC / "icon.svg").write_text(svg())
    # each size drawn at its own size, not scaled down from one picture
    ico = [draw(px, TAB_BOX, None) for px in (48, 32, 16)]
    ico[0].save(PUBLIC / "favicon.ico", sizes=[(48, 48), (32, 32), (16, 16)], append_images=ico[1:])
    # the home-screen icon: the mark at about 62% of the square's width, centred, on the sky
    size = 19.8 / 0.62
    draw(180, (12.5 - size / 2, 12.0 - size / 2, size), SKY).convert("RGB").save(PUBLIC / "apple-touch-icon.png", optimize=True)
    for f in ("icon.svg", "favicon.ico", "apple-touch-icon.png"):
        print(f"wrote public/{f}", (PUBLIC / f).stat().st_size, "bytes")


if __name__ == "__main__":
    main()
