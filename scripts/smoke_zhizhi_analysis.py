"""Manual end-to-end check for the two literature-analysis inputs.

Run while serve_zhizhi.py is listening on port 8502. Requires Playwright and Chrome.
"""

from pathlib import Path
import os
import tempfile

from playwright.sync_api import sync_playwright


URL = os.getenv("ZHIZHI_SMOKE_URL", "http://127.0.0.1:8502")
PDF = Path(tempfile.gettempdir()) / "zhizhi_flow_smoke.pdf"
ASSETS = Path(__file__).resolve().parents[1] / "data" / "uploads"


def main() -> None:
    if not PDF.is_file():
        raise SystemExit(f"Missing test PDF: {PDF}")
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        )
        page = browser.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL, wait_until="domcontentloaded")
        page.evaluate("localStorage.removeItem('zhizhi-research-history')")
        page.reload(wait_until="domcontentloaded")
        page.locator("#paper-results .paper-card").first.wait_for(state="attached")

        page.locator('button[data-go="analysis"][data-mode="search"]').first.click()
        page.locator("#analysis-start").click()
        page.get_by_text("分析完成：", exact=False).wait_for(timeout=30000)
        assert page.locator("#analysis-results .paper-analysis-card").count() >= 1
        assert page.locator("#analysis-results").is_visible()

        page.locator("#mode-upload").click()
        page.locator("#pdf-upload").set_input_files(str(PDF))
        page.locator("#analysis-start").click()
        page.get_by_text("分析完成：1 篇", exact=False).wait_for(timeout=30000)
        assert page.locator("#analysis-results .paper-analysis-card").count() == 1
        assert "PDF 可提取文本" in page.locator("#analysis-results").inner_text()
        report = page.evaluate("JSON.parse(localStorage.getItem('zhizhi-research-history'))[0].report")
        assert "llm" not in report
        assert report["documents"][0]["localPdfUrl"].startswith("/api/uploads/")
        assert page.get_by_text("打开 PDF 对应页 ↗").count() >= 1

        page.reload(wait_until="domcontentloaded")
        page.locator('[data-nav="projects"]').click()
        assert page.locator("#project-list .project-card").count() >= 2
        assert not errors, errors
        browser.close()
    for paper in report["documents"]:
        urls = [paper.get("localPdfUrl", ""), *(item.get("url", "") for item in paper.get("modelFigures", []))]
        for url in urls:
            if url.startswith("/api/uploads/") and Path(url).name == url.rsplit("/", 1)[-1]:
                (ASSETS / Path(url).name).unlink(missing_ok=True)
    print("OK: curated paper analysis, PDF upload analysis, history reload")


if __name__ == "__main__":
    main()
