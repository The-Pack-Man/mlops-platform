"""Capture a real Grafana dashboard from the running ephemeral Compose stack."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:3000"


def main():
    target = Path("smoke-logs/grafana-model-health.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-proxy-server", "--lang=en-US"])
        context = browser.new_context(viewport={"width": 1600, "height": 1000},
                                      device_scale_factor=1, locale="en-US", timezone_id="UTC")
        page = context.new_page()
        page.on("pageerror", lambda error: print(f"Grafana browser error: {error}"))
        page.on("requestfailed", lambda req: print(f"Grafana local request failed: {req.url.split('?')[0]} {req.failure}")
                if req.url.startswith(BASE) else None)
        page.on("response", lambda res: print(f"Grafana local HTTP {res.status}: {res.url.split('?')[0]}")
                if res.url.startswith(BASE) and res.status >= 400 else None)
        try:
            # Use Grafana's actual local login route instead of fragile form selectors.
            # Cookie state is shared with the page via BrowserContext.request.
            password = os.getenv("GF_SECURITY_ADMIN_PASSWORD", "mlops")
            response = context.request.post(BASE + "/login",
                data={"user": "admin", "password": password},
                headers={"Origin": BASE, "Referer": BASE + "/login"})
            if not response.ok:
                raise RuntimeError(f"Grafana login returned HTTP {response.status}")
            identity = context.request.get(BASE + "/api/user")
            if not identity.ok or identity.json().get("login") != "admin":
                raise RuntimeError(f"Grafana session verification failed: HTTP {identity.status}")
            # Verify real Prometheus source metrics exist before displaying them.
            for expression in ["sum(loan_prediction_requests_total)", "loan_model_version"]:
                metric = context.request.get("http://127.0.0.1:9090/api/v1/query",
                                             params={"query": expression})
                rows = metric.json().get("data", {}).get("result", [])
                if not metric.ok or not rows or float(rows[0]["value"][1]) <= 0:
                    raise RuntimeError(f"Missing nonzero Prometheus metric: {expression}")
            page.goto(BASE + "/d/mlops-model-health/model-health?from=now-15m&to=now",
                      wait_until="domcontentloaded")
            page.get_by_text("Total Predictions", exact=True).first.wait_for(timeout=60000)
            page.get_by_text("Current Model Version", exact=True).first.wait_for(timeout=60000)
            # Allow actual Prometheus scrapes and dashboard panels to render.
            page.wait_for_timeout(20000)
            page.screenshot(path=str(target), full_page=True)
        except Exception:
            # Real debugging evidence, distinctly labeled, never a success screenshot.
            page.screenshot(path="smoke-logs/grafana-capture-failure.png", full_page=True)
            print(f"Capture failed; visible page URL: {page.url}")
            print(page.locator("body").inner_text(timeout=5000)[:1000])
            raise
        finally:
            browser.close()
    if not target.is_file() or target.stat().st_size < 10000:
        raise RuntimeError("Grafana capture missing or unexpectedly small")
    print(f"Captured actual local dashboard: {target}")


if __name__ == "__main__":
    main()
