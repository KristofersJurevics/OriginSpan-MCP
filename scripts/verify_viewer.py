"""Optional headless UI acceptance check; uses an installed browser, no user profile."""
from pathlib import Path
import os
import sys
import threading
import time
import json
import socket
import tempfile

from playwright.sync_api import sync_playwright, expect
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from diamond_mcp.engine import Actor, Config
from diamond_mcp.service import DiscoveryService as Engine
from diamond_mcp.web import create_web


def main():
    with tempfile.TemporaryDirectory(prefix="originspan-viewer-") as directory:
        verify(Path(directory))


def verify(state):
    source = state / "source"
    source.mkdir(parents=True)
    (source / "schema.sql").write_text("CREATE TABLE agreement (C_ID INT, X17 DATE, active BOOLEAN);")
    (source / "dictionary.md").write_text("# Agreement\nX17 is the renewal deadline of a contract. C_ID identifies that contract.")
    empty_source = state / "empty-source"
    empty_source.mkdir()
    (empty_source / "README.md").write_text("Approved synthetic metadata, not yet analyzed.")
    engine = Engine(Config(state / "state", (source, empty_source)))
    actor = Actor("local-ai-client", frozenset({"local"}))
    app = engine.register(actor, "local", "Agreement discovery", source)["id"]
    empty_app = engine.register(actor, "local", "No snapshot yet", empty_source)["id"]
    job = engine.start(actor, "local", app, background=False)
    found = engine.search(actor, "local", app, job["id"], "X17", "exact")["findings"][0]
    engine.propose(actor, "local", app, job["id"], [{"subject":"X17", "meaning":"Renewal deadline", "evidence_ids":[found["id"]]}])
    token = "viewer-integration-test-token-no-real-credentials"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_web(engine, local_token=token, local_project="local"), host="127.0.0.1", port=port,
        log_level="error", access_log=False))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.03)
    assert server.started, "Synthetic viewer failed to start"
    output = ROOT / "artifacts/viewer"
    output.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as pw:
            executable = os.getenv("DIAMOND_TEST_BROWSER")
            if executable is None and os.name == "nt":
                chrome = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
                if chrome.is_file():
                    executable = str(chrome)
            browser = pw.chromium.launch(headless=True, chromium_sandbox=True, **({"executable_path": executable} if executable else {}))
            page = browser.new_page(viewport={"width":1440, "height":1000})
            errors = []
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(f"http://127.0.0.1:{port}/") else route.abort())
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{port}")
            assert page.locator("#search").is_disabled()
            assert page.locator("#application").is_disabled()
            page.locator("#token").fill(token)
            page.get_by_role("button", name="Connect", exact=True).click()
            page.locator("#application option[value='" + app + "']").wait_for(state="attached")
            page.locator("#application").select_option(app)
            page.locator("#graph svg rect").first.wait_for()
            expect(page.locator("#status")).to_contain_text("Snapshot loaded",timeout=15000)
            first_node = page.locator("#graph svg g[role=button]").first
            first_node.focus()
            first_node.press("Space")
            assert page.locator("#details").evaluate("(el) => document.activeElement === el")
            assert page.locator("#details h2").inner_text() != "Node details"
            page.get_by_text("Diagram source and extraction coverage",exact=True).click()
            page.get_by_role("button",name="Inspect coverage",exact=True).click()
            page.locator("#coverage p").first.wait_for()
            page.screenshot(path=str(output / "architecture.png"), full_page=True)
            page.get_by_role("button", name="Evidence & review", exact=True).click()
            page.locator("#query").fill("renewal deadline")
            page.get_by_role("button", name="Search", exact=True).click()
            page.locator("#findings article").first.wait_for()
            page.get_by_role("button", name="Accept interpretation", exact=True).click()
            page.locator("#suggestions .tag").filter(has_text="ACCEPTED").wait_for()
            page.screenshot(path=str(output / "evidence.png"), full_page=True)
            page.get_by_role("button", name="Lineage", exact=True).click()
            page.get_by_role("button",name="Find SQL in the application",exact=True).click()
            page.locator("#inventory article").first.wait_for()
            page.locator("#sql").fill("SELECT a.X17 AS expiry FROM agreement a WHERE a.active=TRUE")
            page.get_by_role("button", name="Explain static SQL", exact=True).click()
            page.locator("#sqlresult").get_by_text("Value sources", exact=True).wait_for()
            assert "expiry" in page.locator("#sqlresult").inner_text()
            assert "WHERE" in page.locator("#sqlresult").inner_text()
            page.screenshot(path=str(output / "lineage.png"), full_page=True)
            for width in (390, 320):
                page.set_viewport_size({"width":width,"height":844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Horizontal overflow at {width}px"
            page.screenshot(path=str(output / "mobile.png"), full_page=True)
            # Switching applications must remove the previous evidence, review,
            # SQL and source-excerpt state before an unanalysed app is shown.
            page.get_by_role("button", name="Evidence & review", exact=True).click()
            page.locator("#excerpts").check()
            page.locator("#application").select_option(empty_app)
            expect(page.locator("#status")).to_contain_text("No analysis snapshots",timeout=15000)
            assert not page.locator("#graph svg rect").count()
            assert not page.locator("#findings article").count()
            assert not page.locator("#suggestions article").count()
            assert not page.locator("#inventory article").count()
            assert page.locator("#sql").input_value() == ""
            assert not page.locator("#excerpts").is_checked()
            assert page.locator("#search").is_disabled()
            # Reconnect and reject invalid identity without retaining old data.
            page.locator("#application").select_option(app)
            page.get_by_role("button", name="Architecture", exact=True).click()
            page.locator("#graph svg rect").first.wait_for()
            expect(page.locator("#status")).to_contain_text("Snapshot loaded",timeout=15000)
            page.locator("#token").fill("fixture-invalid-identity")
            assert not page.locator("#graph svg rect").count()
            page.get_by_role("button", name="Connect", exact=True).click()
            expect(page.locator("#status")).to_contain_text("Access denied",timeout=15000)
            assert page.locator("#application").is_disabled()
            assert page.locator("#analysis").is_disabled()
            assert not page.locator("#suggestions article").count()
            assert not errors, errors
            browser.close()
        result = {"status":"PASSED", "checks":["connect", "application/snapshot selection", "service architecture", "coverage", "SQL inventory", "metadata search", "separate human acceptance", "value/predicate lineage", "keyboard graph selection", "320/390px mobile overflow", "application-scope reset", "invalid identity clearing", "no page errors"]}
        (output / "results.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()
        engine.store.engine.dispose()


if __name__ == "__main__":
    main()
