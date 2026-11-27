"""Local browser qualification only; uses installed Chrome with a fresh profile."""
import json
import argparse
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "results/demo-ui-validation-2026-11-12"
URL = "http://127.0.0.1:8501"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="browser-verified")
    tag = parser.parse_args().tag
    assert tag and Path(tag).name == tag
    out = REPORTS / tag
    out.mkdir(exist_ok=False)
    with urlopen(URL + "/_stcore/health", timeout=10) as response:
        assert response.status == 200
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--disable-background-networking"])
        page = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=1)
        errors, outbound = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: outbound.append(request.url) if not request.url.startswith(URL) else None)
        page.goto(URL, wait_until="networkidle")
        expect(page.get_by_role("heading", name="Explore the detector.")).to_be_visible()
        expect(page.get_by_test_id("stVegaLiteChart")).to_have_count(2)
        page.screenshot(path=str(out / "research-desktop.png"))
        run_select = page.get_by_test_id("stSelectbox").filter(has_text="Development run").get_by_role("button", name="Open", exact=True)
        run_select.click()
        expect(page.get_by_role("option")).to_have_count(13)
        page.get_by_role("option").nth(0).click()
        expect(page.get_by_test_id("stMetricValue").nth(0)).to_have_text("1,334")
        for label, count in [("Baseline", 1), ("Linear TF", 1), ("Both versions", 2)]:
            page.get_by_role("radiogroup", name="Score views").get_by_text(label, exact=True).click()
            expect(page.get_by_test_id("stVegaLiteChart")).to_have_count(count)
            page.wait_for_timeout(600)  # Let the server rerun finish before opening the next widget.
        window_slider = page.get_by_role("slider").first
        previous = window_slider.input_value()
        window_slider.press("ArrowRight")
        expect(window_slider).not_to_have_value(previous)
        expect(page.get_by_text("Original linked records", exact=False).first).to_be_visible()
        page.get_by_role("heading", name="Follow the evidence.").scroll_into_view_if_needed()
        page.get_by_role("tab", name="RCA hypotheses").click()
        page.get_by_role("button", name="postgresql.jsonl:1", exact=True).filter(visible=True).first.click()
        citation = page.get_by_test_id("stSelectbox").filter(has_text="Synthetic citation inspector")
        expect(citation.get_by_role("combobox")).to_have_value("postgresql.jsonl:1")
        page.get_by_role("heading", name="Follow the evidence.").scroll_into_view_if_needed()
        page.screenshot(path=str(out / "synthetic-desktop.png"))
        page.get_by_role("radiogroup", name="Saved response source").get_by_text("Mocked response", exact=True).click()
        expect(page.get_by_text("Mocked structural example.", exact=False)).to_be_visible()
        page.get_by_role("radiogroup", name="Saved response source").get_by_text("Saved live smoke", exact=True).click()
        expect(page.get_by_text("gpt-5.4-mini-2026-03-17 · 2 saved attempts", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("heading", name="From logs to explanations.").scroll_into_view_if_needed()
        page.screenshot(path=str(out / "research-mobile.png"))
        assert not errors, errors
        assert not outbound, outbound
        result = {"status": "passed", "url": URL, "health_http": 200,
                  "browser": "installed Google Chrome, headless fresh profile", "version": browser.version,
                  "run_switch": True, "allowlisted_options": 13, "both_score_views": True,
                  "window_switch": True, "rca_citation_navigation": True,
                  "response_source_switch": True, "page_errors": errors, "outbound_page_requests": outbound,
                  "screenshots": ["research-desktop.png", "synthetic-desktop.png", "research-mobile.png"],
                  "missing_and_incompatible_artifacts": "exercised separately with AppTest and isolated loader fixtures"}
        with (out / "browser-verification.json").open("x") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
        browser.close()
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
