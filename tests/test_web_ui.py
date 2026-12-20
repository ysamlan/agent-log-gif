"""End-to-end tests for the static web UI.

Uses pytest-playwright to test the web UI served locally.
Run with: just test-web
"""

import subprocess
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SAMPLE_SESSION = Path(__file__).parent / "sample_session.jsonl"
WEB_DIR = Path(__file__).parent.parent / "web"
PORT = 8089


@pytest.fixture(scope="module")
def web_server():
    """Build the web bundle and serve it for the test session."""
    # Build the zip bundle
    subprocess.run(
        ["bash", "scripts/build_web.sh"],
        cwd=WEB_DIR.parent,
        check=True,
        capture_output=True,
    )

    # Start the server
    proc = subprocess.Popen(
        ["python3", "-m", "http.server", str(PORT)],
        cwd=WEB_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1)  # let it bind
    yield f"http://localhost:{PORT}"
    proc.terminate()
    proc.wait()


@pytest.fixture()
def page(browser, web_server):
    """Create a fresh page pointing at the local server."""
    p = browser.new_page()
    p.goto(web_server)
    p.wait_for_load_state("networkidle")
    yield p
    p.close()


# ---------------------------------------------------------------------------
# Page load
# ---------------------------------------------------------------------------


class TestPageLoad:
    def test_title_visible(self, page: Page):
        expect(page.locator("h1")).to_contain_text("agent-log-gif")

    def test_compose_tab_active_by_default(self, page: Page):
        expect(page.locator(".tab-btn.active")).to_contain_text("Compose")
        expect(page.locator("#panel-compose")).to_be_visible()
        expect(page.locator("#panel-upload")).not_to_be_visible()

    def test_dropzone_visible_on_upload_tab(self, page: Page):
        page.locator(".tab-btn", has_text="Upload file").click()
        expect(page.locator(".dropzone")).to_be_visible()

    def test_options_panel_collapsed_by_default(self, page: Page):
        details = page.locator("details.options")
        assert details.get_attribute("open") is None

    def test_options_panel_expands(self, page: Page):
        page.locator("details.options summary").click()
        expect(page.locator("#opt-chrome")).to_be_visible()
        expect(page.locator("#opt-speed")).to_be_visible()
        expect(page.locator("#opt-turns")).to_be_visible()
        expect(page.locator("#opt-scheme")).to_be_visible()

    def test_footer_attribution(self, page: Page):
        footer = page.locator("footer")
        expect(footer).to_contain_text("Pyodide")
        expect(footer).to_contain_text("gifsicle")
        expect(footer).to_contain_text("Lucide")
        expect(footer).to_contain_text("gifsicle-bin")


# ---------------------------------------------------------------------------
# Tab switching
# ---------------------------------------------------------------------------


class TestTabSwitching:
    def test_switch_to_compose_and_back(self, page: Page):
        page.locator("[data-tab='compose']").click()
        expect(page.locator("#panel-upload")).not_to_be_visible()
        expect(page.locator("#panel-compose")).to_be_visible()

        page.locator("[data-tab='upload']").click()
        expect(page.locator("#panel-upload")).to_be_visible()
        expect(page.locator("#panel-compose")).not_to_be_visible()


# ---------------------------------------------------------------------------
# Compose tab
# ---------------------------------------------------------------------------


class TestCompose:
    @pytest.fixture(autouse=True)
    def _open_compose(self, page: Page):
        page.locator("[data-tab='compose']").click()

    def test_starts_with_two_rows(self, page: Page):
        rows = page.locator(".compose-row")
        expect(rows).to_have_count(2)
        expect(rows.nth(0).locator("select")).to_have_value("user")
        expect(rows.nth(1).locator("select")).to_have_value("assistant")

    def test_add_row_alternates_role(self, page: Page):
        page.locator("#compose-add").click()
        rows = page.locator(".compose-row")
        expect(rows).to_have_count(3)
        # Last was agent, so new should be user
        expect(rows.nth(2).locator("select")).to_have_value("user")

        page.locator("#compose-add").click()
        expect(rows).to_have_count(4)
        expect(rows.nth(3).locator("select")).to_have_value("assistant")

    def test_delete_disabled_at_two_rows(self, page: Page):
        buttons = page.locator(".compose-row-delete")
        expect(buttons.nth(0)).to_be_disabled()
        expect(buttons.nth(1)).to_be_disabled()

    def test_delete_enabled_at_three_rows(self, page: Page):
        page.locator("#compose-add").click()
        buttons = page.locator(".compose-row-delete")
        expect(buttons.nth(0)).to_be_enabled()
        expect(buttons.nth(1)).to_be_enabled()
        expect(buttons.nth(2)).to_be_enabled()

    def test_delete_removes_row(self, page: Page):
        page.locator("#compose-add").click()
        expect(page.locator(".compose-row")).to_have_count(3)

        page.locator(".compose-row-delete").nth(2).click()
        expect(page.locator(".compose-row")).to_have_count(2)
        # Back to 2, buttons disabled again
        expect(page.locator(".compose-row-delete").nth(0)).to_be_disabled()

    def test_generate_empty_shows_error(self, page: Page):
        for ta in page.locator(".compose-row textarea").all():
            ta.fill("")
        page.locator("#compose-generate").click()
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#error-text")).to_contain_text("at least one message")

    def test_compose_autofilled_with_quote(self, page: Page):
        textareas = page.locator(".compose-row textarea")
        expect(textareas.nth(0)).not_to_have_value("")
        expect(textareas.nth(1)).not_to_have_value("")

    def test_format_dropdown_options(self, page: Page):
        select = page.locator("#compose-format")
        expect(select).to_have_value("claude")
        expect(select.locator("option")).to_have_count(2)


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


class TestErrors:
    def test_invalid_file_type(self, page: Page):
        page.evaluate(
            """() => {
            const file = new File(['hello'], 'test.txt', {type: 'text/plain'});
            handleFile(file);
        }"""
        )
        expect(page.locator("#error")).to_be_visible()
        expect(page.locator("#error-text")).to_contain_text(".jsonl or .json")


class TestOverlappingRenders:
    @pytest.fixture(autouse=True)
    def controlled_worker(self, page: Page):
        """Hold worker replies so the tests choose the order without sleeps."""
        page.evaluate(
            """() => {
              window.jobs = [];
              window.Worker = class {
                postMessage({jsonl, events}) {
                  const text = events ? events[0][1] : JSON.parse(jsonl.split("\\n")[0]).message.content;
                  jobs.push({
                    text, worker: this,
                    finish: () => this.onmessage?.({data: {
                      type: "done", gif: new TextEncoder().encode(text),
                      minimalEvents: [["u", text]], rawSize: 10, optimizedSize: 10,
                    }}),
                  });
                }
                terminate() { this.stopped = true; }
              };
            }"""
        )

    def test_double_generate_ignores_old_reply(self, page: Page):
        message = page.locator(".compose-row textarea").first
        generate = page.locator("#compose-generate")
        message.fill("first")
        generate.click()
        message.fill("second")
        generate.click()
        page.evaluate("jobs[0].finish()")
        expect(page.locator("#result")).to_be_hidden()
        expect(page.locator("#status")).to_be_visible()
        page.evaluate("jobs[1].finish()")
        self.assert_download(page, "second")
        assert page.evaluate("jobs[0].worker.stopped")

        # A completed worker should still be reusable.
        generate.click()
        assert page.evaluate("jobs[2].worker === jobs[1].worker")

    def test_late_file_read_cannot_replace_compose(self, page: Page):
        page.evaluate(
            """() => {
              window.FileReader = class {
                readAsText() {
                  this.result = JSON.stringify({message: {content: "upload"}});
                  window.finishRead = () => this.onload();
                }
              };
            }"""
        )
        page.locator("#file-input").set_input_files(SAMPLE_SESSION)
        page.locator(".compose-row textarea").first.fill("newer")
        page.locator("#compose-generate").click()
        page.evaluate("finishRead()")
        assert page.evaluate("jobs.map(j => j.text)") == ["newer"]
        page.evaluate("jobs[0].finish()")
        self.assert_download(page, "newer")

    def test_late_share_decode_cannot_change_compose_options(self, page: Page):
        page.locator(".compose-row textarea").first.fill("newer")
        page.evaluate(
            """async () => {
              const url = await encodeShareFragment([["u", "older"]], {speed: 4});
              const loading = loadSharedSession(url.split("#")[1]);
              document.querySelector("#compose-generate").click();
              await loading;
            }"""
        )
        expect(page.locator("#opt-speed")).to_have_value("1")
        assert page.evaluate("jobs.map(j => j.text)") == ["newer"]
        page.evaluate("jobs[0].finish()")
        self.assert_download(page, "newer")

    def test_invalid_upload_keeps_pending_and_completed_render(self, page: Page):
        page.locator(".compose-row textarea").first.fill("finished")
        page.locator("#compose-generate").click()
        page.evaluate("handleFile(new File(['oops'], 'wrong.txt'))")
        expect(page.locator("#status")).to_be_visible()
        expect(page.locator("#toast")).to_contain_text(".jsonl or .json")
        page.evaluate("jobs[0].finish()")
        page.evaluate("handleFile(new File(['oops'], 'wrong.txt'))")
        expect(page.locator("#error")).to_be_visible()
        self.assert_download(page, "finished")

    @staticmethod
    def assert_download(page: Page, expected: str):
        link = page.locator("#download-btn")
        expect(link).to_be_visible()
        expect(link).to_have_attribute("download", "composed.gif")
        assert link.evaluate("async a => (await fetch(a.href)).text()") == expected


# ---------------------------------------------------------------------------
# Full pipeline e2e (slow — loads Pyodide)
# ---------------------------------------------------------------------------


def _wait_for_render(page: Page):
    """Wait for either #result (success) or #error (failure), fail fast on error."""
    page.wait_for_function(
        """() => {
            const result = document.querySelector('#result');
            const error = document.querySelector('#error');
            return (result && result.offsetParent !== null)
                || (error && error.offsetParent !== null);
        }""",
        timeout=60_000,
    )
    error_el = page.locator("#error")
    if error_el.is_visible():
        error_text = page.locator("#error-text").text_content()
        pytest.fail(f"Render failed with JS error: {error_text}")
    # A blob URL alone doesn't prove the browser can decode the worker output.
    page.locator("#result-img").evaluate("img => img.decode()")


@pytest.mark.parametrize(
    "exit_code,output,expected",
    [
        (1, "valid", "error"),
        (0, "truncated", "error"),
        (0, "corrupt", "error"),
        (0, "empty", "error"),
        (0, "larger", "original"),
        (0, "valid", "optimized"),
    ],
)
def test_optimizer_output_checks(page: Page, exit_code, output, expected):
    """Exercise the worker with deterministic CLI results, including a partial file."""
    script = """
        self.createGifsicle = async () => ({
          FS: {
            writeFile() {},
            readFile() {
              const gif = Uint8Array.from(atob("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="),
                                          c => c.charCodeAt(0));
              switch (OUTPUT) {
                case "empty": return new Uint8Array();
                case "truncated": return gif.slice(0, -1);
                case "corrupt": return new TextEncoder().encode("GIF89a;");
                case "larger": return new Uint8Array(200);
                default: return gif;
              }
            },
          },
          _malloc() {}, _free() {}, stringToNewUTF8() {}, setValue() {},
          _run_gifsicle() { return EXIT_CODE; },
        });
    """.replace("OUTPUT", repr(output)).replace("EXIT_CODE", str(exit_code))
    page.context.route(
        "**/lib/gifsicle/gifsicle.js",
        lambda route: route.fulfill(body=script, content_type="text/javascript"),
    )
    result = page.evaluate(
        """() => new Promise((resolve, reject) => {
          const worker = new Worker("gifsicle-worker.js");
          worker.onerror = e => reject(new Error(e.message));
          worker.onmessage = ({data}) => {
            worker.terminate();
            if (data.type === "error") resolve("error");
            else if (data.gif.byteLength === 100 && new Uint8Array(data.gif).every(b => b === 7))
              resolve("original");
            else resolve("optimized");
          };
          worker.postMessage({type: "optimize", gif: new Uint8Array(100).fill(7).buffer, args: []});
        })"""
    )
    assert result == expected


@pytest.mark.slow
class TestGifGeneration:
    """Full pipeline tests. These load Pyodide + Pillow (~10-15s), render
    frames, and run gifsicle.wasm. Use ``pytest -m slow`` to run only these,
    or ``pytest -m 'not slow'`` to skip them.
    """

    def test_compose_supersedes_upload_during_startup(self, page: Page):
        page.locator(".compose-row textarea").first.fill("Latest request")
        page.locator(".options summary").click()
        speed = page.locator("#opt-speed")
        speed.select_option("2")
        with page.expect_worker():
            page.locator("#file-input").set_input_files(SAMPLE_SESSION)
        page.locator("#compose-generate").click()
        speed.select_option("4")
        _wait_for_render(page)
        expect(page.locator("#download-btn")).to_have_attribute(
            "download", "composed.gif"
        )
        expect(page.locator("#result-meta")).to_contain_text("gifsicle savings")

        # The share link must describe the finished GIF, even after editing options.
        page.evaluate("navigator.clipboard.writeText = async () => {}")
        page.locator("#share-btn").click()
        page.wait_for_function("location.hash.startsWith('#v1,')")
        share = page.evaluate("decodeShareFragment(location.hash.slice(1))")
        assert share["events"][0] == ["u", "Latest request"]
        assert share["options"]["speed"] == 2

    @pytest.mark.parametrize("asset", ["agent_log_gif.zip", "pipeline.py"])
    def test_retry_after_startup_failure(self, page: Page, asset):
        page.context.route(
            f"**/{asset}", lambda route: route.fulfill(status=503), times=1
        )
        generate = page.locator("#compose-generate")
        generate.click()
        expect(page.locator("#error")).to_be_visible(timeout=60_000)
        expect(page.locator("#error-text")).to_contain_text(f"{asset} (HTTP 503)")

        generate.click()
        _wait_for_render(page)
        expect(page.locator("#result-img")).to_be_visible()

    def test_upload_generates_gif(self, page: Page):
        jsonl_content = SAMPLE_SESSION.read_text()

        page.evaluate(
            """(content) => {
            const file = new File([content], 'sample_session.jsonl', {type: 'text/plain'});
            handleFile(file);
        }""",
            jsonl_content,
        )

        # Status should appear
        expect(page.locator("#status")).to_be_visible()

        # Wait for result or fail fast on error
        _wait_for_render(page)

        # Should have a blob image
        img = page.locator("#result-img")
        expect(img).to_be_visible()
        assert page.locator("#result-img").get_attribute("src").startswith("blob:")

        # Download button should have correct filename
        btn = page.locator("#download-btn")
        expect(btn).to_be_visible()
        assert btn.get_attribute("href").startswith("blob:")
        assert btn.get_attribute("download") == "sample_session.gif"

        # Metadata should show size, frames, gifsicle savings
        meta = page.locator("#result-meta")
        expect(meta).to_contain_text("KB")
        expect(meta).to_contain_text("frames")
        expect(meta).to_contain_text("gifsicle")

    @pytest.mark.parametrize(
        "asset", ["lib/gifsicle/gifsicle.wasm", "lib/gifsicle/gifsicle.js"]
    )
    def test_optimizer_unavailable_keeps_download(self, page: Page, asset):
        page.context.route(
            f"**/{asset}",
            lambda route: route.fulfill(status=503),
            times=1,
        )
        generate = page.locator("#compose-generate")
        generate.click()
        _wait_for_render(page)
        expect(page.locator("#result-meta")).to_contain_text("original GIF")
        expect(page.locator("#download-btn")).to_have_attribute(
            "href", page.locator("#result-img").get_attribute("src")
        )

        generate.click()
        _wait_for_render(page)
        expect(page.locator("#result-meta")).to_contain_text("gifsicle savings")

    def test_compose_generates_gif(self, page: Page):
        page.locator("[data-tab='compose']").click()

        rows = page.locator(".compose-row")
        rows.nth(0).locator("textarea").fill("What is 2+2?")
        rows.nth(1).locator("textarea").fill("The answer is 4.")

        page.locator("#compose-generate").click()

        expect(page.locator("#status")).to_be_visible()
        _wait_for_render(page)

        assert page.locator("#result-img").get_attribute("src").startswith("blob:")
        expect(page.locator("#result-meta")).to_contain_text("frames")

    def test_share_url_renders_gif(self, browser, web_server):
        """CLI share URL opens in web UI and renders a GIF end-to-end."""
        from agent_log_gif.parsers import parse_session_file
        from agent_log_gif.share import encode_share_url
        from agent_log_gif.timeline import loglines_to_timeline, visible_events

        # Generate a share URL from the test fixture (same as CLI would)
        data = parse_session_file(SAMPLE_SESSION)
        events = loglines_to_timeline(data.get("loglines", []))
        events = visible_events(events)
        transcript_source = data.get("transcript_source", "claude")
        share_url = encode_share_url(events, transcript_source=transcript_source)
        assert share_url is not None

        # Extract fragment and navigate to it on the local server
        fragment = share_url.split("#", 1)[1]
        page = browser.new_page()
        try:
            page.goto(f"{web_server}/#{fragment}")
            page.wait_for_load_state("networkidle")

            # Should auto-render — wait for result or fail fast on error
            _wait_for_render(page)

            # Verify GIF rendered
            img = page.locator("#result-img")
            expect(img).to_be_visible()
            assert img.get_attribute("src").startswith("blob:")
            expect(page.locator("#result-meta")).to_contain_text("frames")
        finally:
            page.close()
