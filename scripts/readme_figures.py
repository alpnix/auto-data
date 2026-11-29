"""
Save the overview page's two figures as PNGs for the README (docs/img/).

Needs Playwright (pip install playwright && playwright install chromium) and the web app
running (python app.py). Run after publishing a new benchmark, so the README matches the site:

    python scripts/readme_figures.py [URL]    # default http://localhost:8080/
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080/"
OUT = Path(__file__).resolve().parents[1] / "docs" / "img"
FIGURES = {"fig-loop": "agent-loop.png", "fig-cost": "accuracy-cost.png"}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        page.goto(URL)
        page.wait_for_selector("#chart svg")
        # Transparent corners, and no caption: the README gives the caption as text.
        page.add_style_tag(content="html, body { background: transparent !important; } figcaption { display: none; }")
        for fig_id, name in FIGURES.items():
            page.locator(f"#{fig_id}").screenshot(path=str(OUT / name), omit_background=True)
            print("wrote", OUT / name)
        browser.close()


if __name__ == "__main__":
    main()
