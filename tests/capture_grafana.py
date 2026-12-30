"""Capture a real Grafana dashboard from the running ephemeral Compose stack."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:3000"


def main():
    target = Path("smoke-logs/grafana-model-health.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000},
                                device_scale_factor=1)
        page.goto(BASE + "/login", wait_until="domcontentloaded")
        page.locator("input[name=user]").fill("admin")
        # Compose's fixed local-only demo credential; not a real secret.
        page.locator("input[name=password]").fill(os.getenv("GF_SECURITY_ADMIN_PASSWORD", "mlops"))
        page.locator("button[type=submit]").click()
        page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
        page.goto(BASE + "/d/mlops-model-health/model-health?from=now-15m&to=now",
                  wait_until="domcontentloaded")
        page.get_by_text("Total Predictions", exact=True).first.wait_for(timeout=45000)
        page.get_by_text("Current Model Version", exact=True).first.wait_for(timeout=45000)
        # Allow real Prometheus scrapes and Grafana panels to render before capture.
        page.wait_for_timeout(20000)
        page.screenshot(path=str(target), full_page=True)
        browser.close()
    if not target.is_file() or target.stat().st_size < 10000:
        raise RuntimeError("Grafana capture missing or unexpectedly small")
    print(f"Captured actual local dashboard: {target}")


if __name__ == "__main__":
    main()
