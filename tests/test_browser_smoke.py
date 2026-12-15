"""Browser end-to-end smoke test for the task finder.

Requires the Playwright Python package from ``requirements-dev.txt`` and a
Chromium-compatible browser. Install the managed browser once with::

    python -m playwright install chromium

If the managed browser is not installed, the test tries an installed Google
Chrome or Microsoft Edge. When no browser is available it skips with the
installation instructions instead of failing.

The test launches the Flask application in a subprocess against a temporary
SQLite database. Browser requests to the finder API are fulfilled by an
in-test mock endpoint, so no live Wikidata or other network service is needed.
"""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

playwright_api = pytest.importorskip(
    "playwright.async_api",
    reason=(
        "Install browser test dependencies with "
        "`pip install -r requirements-dev.txt`."
    ),
)

ROOT = Path(__file__).resolve().parent.parent
BROWSER_INSTALL_HINT = (
    "No Playwright-compatible browser is available. Install Chromium with "
    "`python -m playwright install chromium`, or install Google Chrome or "
    "Microsoft Edge, then rerun the browser smoke test."
)


class BrowserUnavailable(RuntimeError):
    """Raised when no browser can be launched for the smoke test."""


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_server(base_url, process, timeout_seconds=20):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout_seconds
    last_error = None

    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            pytest.fail(
                "Scout server exited during startup "
                f"(exit {process.returncode}).\n{output}"
            )
        try:
            with opener.open(base_url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # Server may still be binding/importing.
            last_error = exc
        time.sleep(0.1)

    pytest.fail(f"Scout server did not become ready at {base_url}: {last_error}")


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("browser-smoke") / "tasks.db"
    port = _free_port()
    env = os.environ.copy()
    env.update({
        "SCOUT_DB_PATH": str(db_path),
        "SECRET_KEY": "browser-smoke-test-secret",
        "CAMPAIGN_MAINTAINERS": "",
    })
    startup = (
        "from app import app\n"
        f"app.run(host='127.0.0.1', port={port}, debug=False, "
        "use_reloader=False)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", startup],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_server(base_url, process)
        yield base_url
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


async def _launch_browser(playwright):
    attempts = (
        ("bundled Chromium", {}),
        ("Google Chrome", {"channel": "chrome"}),
        ("Microsoft Edge", {"channel": "msedge"}),
    )
    errors = []
    for label, options in attempts:
        try:
            return await playwright.chromium.launch(headless=True, **options)
        except Exception as exc:
            errors.append(f"{label}: {exc}")

    raise BrowserUnavailable(
        BROWSER_INSTALL_HINT + "\nLaunch attempts:\n" + "\n".join(errors)
    )


def _task_payload(
    qid="Q42",
    label="Example Musician",
    task_type="missing_birthdate",
    message="Missing date of birth",
    action="Find and add a valid birth date from a reliable source",
    property_label="Date of Birth (P569)",
    difficulty="beginner",
    hint="Use a reliable source.",
):
    return {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": message,
        "action": action,
        "property": property_label,
        "wikidataUrl": f"https://www.wikidata.org/wiki/{qid}",
        "difficulty": difficulty,
        "hint": hint,
        "fetchedAt": None,
    }


def _response_payload(tasks, *, discovering=False, total=None):
    return {
        "tasks": tasks,
        "total": len(tasks) if total is None else total,
        "limit": 20,
        "cursor": None,
        "nextCursor": None,
        "capped": False,
        "sampled": False,
        "discovering": discovering,
    }


async def _success_flow(base_url):
    payload = _response_payload([_task_payload()])
    request_started = asyncio.Event()
    release_response = asyncio.Event()
    requests = []

    async def mock_finder(route):
        requests.append(route.request.url)
        request_started.set()
        await release_response.wait()
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)

            response = await page.goto(base_url, wait_until="domcontentloaded")
            assert response is not None and response.status == 200
            await page.wait_for_selector(
                '#country option[value="Q1033"]', state="attached"
            )
            assert await page.input_value("#country") == "all"
            assert await page.is_visible("#finder")
            await page.select_option("#country", "Q1033")
            await page.select_option("#topic", "musicians")
            await page.select_option("#type", "missing_birthdate")
            assert not await page.is_visible("#loadingState")

            await page.click("#findBtn")
            await page.wait_for_selector("#loadingState:not([hidden])")
            assert await page.get_attribute("#loadingState", "aria-busy") == "true"
            assert await page.inner_text("#loadingState p") == "Loading tasks…"
            assert await page.inner_text("#findBtn") == "Finding tasks"
            assert await page.is_disabled("#findBtn")

            await asyncio.wait_for(request_started.wait(), timeout=5)
            assert len(requests) == 1
            parsed = urllib.parse.urlparse(requests[0])
            assert parsed.path == "/api/tasks/"
            assert urllib.parse.parse_qs(parsed.query) == {
                "country": ["Q1033"],
                "topic": ["musicians"],
                "type": ["missing_birthdate"],
                "meta": ["1"],
                "limit": ["20"],
                "lang": ["en"],
            }

            release_response.set()
            await page.wait_for_selector("#taskList li")
            await page.wait_for_selector("#loadingState", state="hidden")

            assert await page.is_visible("#resultsBar")
            assert await page.inner_text("#taskCount") == "1 task"
            assert await page.inner_text("#taskList li .task-title") == (
                "Example Musician"
            )
            detail_href = await page.get_attribute(
                "#taskList li .task-title", "href"
            )
            assert detail_href.startswith("/tasks/Q42/missing_birthdate?")
            assert "country=Nigeria" in detail_href
            assert "topic=musicians" in detail_href
            assert await page.inner_text(".task-missing") == (
                "Missing: Date of Birth (P569)"
            )
            assert "Find and add a valid birth date" in await page.inner_text(
                ".task-detail"
            )
            assert await page.inner_text(".task-hint") == (
                "Where to look: Use a reliable source."
            )
            assert await page.inner_text(".badge") == "Beginner"
            assert not await page.is_visible("#errorState")
            assert await page.inner_text("#findBtn") == "Find tasks"
            assert not await page.is_disabled("#findBtn")
            assert page_errors == []
        finally:
            await browser.close()


async def _wdqs_failure_fallback_flow(base_url):
    cached_payload = _response_payload(
        [_task_payload(
            qid="Q99",
            label="Cached Musician",
            message="Missing place of birth",
            action="Find and add the person's place of birth from a reliable source",
            property_label="Place of birth (P19)",
        )],
        discovering=True,
    )
    empty_payload = _response_payload([], discovering=True)
    responses = [cached_payload, empty_payload]

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(responses.pop(0)),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )

            await page.click("#findBtn")
            await page.wait_for_selector("#taskList li")
            assert await page.inner_text("#taskList li .task-title") == (
                "Cached Musician"
            )
            assert await page.inner_text(".task-missing") == (
                "Missing: Place of birth (P19)"
            )
            assert await page.is_visible("#resultsNote")
            assert await page.inner_text("#resultsNote") == (
                "Scout is discovering more tasks for these filters in the "
                "background. This page will update automatically."
            )
            assert not await page.is_visible("#errorState")

            await page.click("#findBtn")
            await page.wait_for_selector("#emptyState:not([hidden])")
            assert await page.inner_text("#emptyMessage") == (
                "Scout is discovering tasks for these filters — checking again "
                "shortly (1/10)."
            )
            assert not await page.is_visible("#errorState")
            assert await page.inner_text("#findBtn") == "Find tasks"
            assert page_errors == []
        finally:
            await browser.close()


def _run_browser_scenario(scenario, base_url):
    try:
        asyncio.run(scenario(base_url))
    except BrowserUnavailable as exc:
        pytest.skip(str(exc))


def test_browser_smoke_finder_submission_loading_and_success(live_server):
    _run_browser_scenario(_success_flow, live_server)


def test_browser_smoke_wdqs_failure_fallback(live_server):
    _run_browser_scenario(_wdqs_failure_fallback_flow, live_server)
