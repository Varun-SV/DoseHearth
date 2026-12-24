"""Exercise a synthetic prescription through the built web app on an isolated server.

Requires the server dependencies, playwright and a Chromium installation. By
default a loopback fixture provides deterministic image proposals. Pass a local
model ID and API root to exercise a real provider using only the synthetic page.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import socket
import tempfile
import time
from contextlib import contextmanager
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "subject": "Mira Test",
    "medication_exact_wording": "Example A 10 mg",
    "dose_quantity": "2",
    "dose_unit": "tablets",
    "schedule": "09:15 daily",
}


class Provider(BaseHTTPRequestHandler):
    def reply(self, value):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        assert self.path == "/v1/models"
        self.reply({"data": [{"id": "fixture"}]})

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "fixture"
        assert body["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;")
        fields = [{"field_key": k, "candidate": v, "raw_text": v} for k, v in FIELDS.items()]
        self.reply({"choices": [{"message": {"content": json.dumps({"fields": fields})}}]})


@contextmanager
def server():
    with tempfile.TemporaryDirectory(prefix="dosehearth-smoke-") as state:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith("DOSEHEARTH_")}
        env.update(
            DOSEHEARTH_MASTER_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
            DOSEHEARTH_STATE_DIR=state,
            DOSEHEARTH_WEB_ROOT=str(ROOT / "web/dist"),
            DOSEHEARTH_REMINDER_WORKER="false",
        )
        for name in list(os.environ):
            if name.startswith("DOSEHEARTH_"):
                del os.environ[name]
        os.environ.update(env)
        from dosehearth.db import get_engine

        runner = uvicorn.Server(
            uvicorn.Config(
                "dosehearth.api:app",
                host="127.0.0.1",
                port=port,
                log_level="warning",
            )
        )
        thread = Thread(target=runner.run, daemon=True)
        thread.start()
        try:
            with httpx.Client(trust_env=False) as client:
                for _ in range(200):
                    if not thread.is_alive():
                        raise RuntimeError("test server exited")
                    try:
                        if client.get(origin + "/healthz").is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("test server did not start")
            yield origin
        finally:
            runner.should_exit = True
            thread.join(timeout=10)
            get_engine().dispose()


def exercise(page, origin, provider, model):
    api = origin + "/api/v1"
    page.set_content(
        "<pre style='font:36px Arial;padding:24px'>SYNTHETIC TEST RECORD\n"
        "Patient: Mira Test\nMedication: Example A 10 mg\nDose: 2 tablets\n"
        "Schedule: 09:15 daily</pre>"
    )
    png = page.locator("pre").screenshot()

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    page.set_viewport_size({"width": 390, "height": 820})
    page.goto(origin)
    page.get_by_label("Household name").fill("Smoke Test")
    button("Next").click()
    page.get_by_label("Your name").fill("Test Manager")
    button("Next").click()
    page.get_by_label("Login name").fill("manager")
    password = secrets.token_urlsafe(24)
    page.locator("#setup-password").fill(password)
    page.locator("#setup-confirm").fill(password)
    button("Next").click()
    button("Create household").click()
    menu = button("Menu")
    expect(menu).to_be_visible()
    menu.click()
    expect(button("Settings")).to_be_visible()
    expect(button("Sign out")).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_be_focused()
    expect(button("Records & sharing")).not_to_be_visible()
    menu.press("Enter")
    page.get_by_role("button", name="Profiles").click()
    page.get_by_label("Name", exact=True).fill(FIELDS["subject"])
    with page.expect_response("**/profiles") as profile:
        page.get_by_role("dialog").get_by_role("button", name="Add profile").click()
    assert profile.value.status == 201, profile.value.status
    expect(page.get_by_role("dialog")).not_to_be_visible()
    menu.click()
    button("Records & sharing").click()
    expect(menu).to_have_attribute("aria-expanded", "false")
    button("Configure models").click()
    page.get_by_placeholder("http://127.0.0.1:11434/v1").fill(provider)
    page.get_by_text("Advanced connection settings").click()
    page.get_by_role("spinbutton").fill("120")
    button("Save & discover models").click()
    page.get_by_label("Image to fields discovered models").select_option(model)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    button("Save model assignments").click()
    expect(page.get_by_text("AI settings saved on the household server.")).to_be_visible()
    button("Back to documents").click()
    page.locator('select[name="profile_id"]').select_option(label=FIELDS["subject"])
    page.locator('input[type="file"]').set_input_files(
        {
            "name": "Test 処方.png",
            "mimeType": "image/png",
            "buffer": png,
        }
    )
    button("Upload encrypted original").click()
    page.get_by_label("Scan method").select_option("vision")
    with page.expect_response("**/extract", timeout=150_000) as response:
        button("Run scan").click()
    result = response.value.json()
    assert result.get("model_id") == model and not result.get("error_code"), result
    expect(button("Create prescription draft from reviewed fields")).to_be_disabled()
    print("Image received and model returned proposals", flush=True)
    expect(page.get_by_role("article").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.set_viewport_size({"width": 1280, "height": 820})
    for key, value in FIELDS.items():
        row = page.get_by_role("article", name=key.replace("_", " "), exact=True)
        expect(row).to_have_count(1)
        if key == "schedule":
            page.set_viewport_size({"width": 390, "height": 820})
            row.get_by_label("Reviewed schedule").select_option("weekly")
            monday = row.get_by_role("checkbox", name="Mon", exact=True)
            monday.check()
            expect(monday).to_be_checked()
            monday.press("Space")
            expect(monday).not_to_be_checked()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.set_viewport_size({"width": 1280, "height": 820})
            row.get_by_label("Reviewed schedule").select_option("daily")
            row.get_by_label("Local times").fill("09:15")
            row.get_by_text("Save reviewed schedule").click()
        else:
            row.get_by_label("Reviewed value").fill(value)
            row.get_by_role("button", name="Confirm proposal").or_(
                row.get_by_role("button", name="Save correction")
            ).click()
        expect(row.get_by_text("pending", exact=False)).to_have_count(0)
    extra = page.get_by_role("article", name="instructions as written", exact=True)
    if extra.count():
        extra.get_by_role("button", name="Reject").click()
        expect(extra.get_by_text("rejected", exact=False)).to_be_visible()
    with page.expect_response("**/prescription-draft") as draft:
        button("Create prescription draft from reviewed fields").click()
    assert draft.value.status == 201, draft.value.text()
    button("Approve").click()
    assert page.request.get(api + "/regimens").json() == []
    button("Build & activate").click()
    page.get_by_label("Inventory unit").fill("tablets")
    button("Add medication").click()
    activate = button("Activate reviewed regimen")
    expect(activate).to_be_disabled()
    button("Preview").click()
    expect(activate).to_be_enabled()
    page.get_by_label("Inventory unit").fill("tablets ")
    expect(activate).to_be_disabled()
    button("Preview").click()
    with page.expect_response("**/activate") as activated:
        activate.click()
    assert activated.value.status == 201, activated.value.text()
    regimens = page.request.get(api + "/regimens").json()
    assert len(regimens) == 1 and regimens[0]["prescription_version_id"]
    assert regimens[0]["schedule"]["rules"][0]["local_times"] == ["09:15"]
    assert regimens[0]["schedule"]["dose_variants"][0]["prescribed_quantity"] == "2"
    print("Verified review, separate approval, preview invalidation and single activation")

    def remaining():
        lots = page.request.get(api + "/inventory/lots").json()
        assert len(lots) == 1, lots
        return Decimal(lots[0]["quantity"])

    expect(page.get_by_role("dialog")).not_to_be_visible()
    button("Overview").click()
    row = page.locator(".timeline-row").filter(has_text=FIELDS["medication_exact_wording"]).first
    expect(row).to_be_visible()
    button("Add stock").click()
    button("＋ Add stock").click()
    page.get_by_label("Quantity", exact=True).fill("10")
    page.get_by_role("dialog").get_by_role("button", name="Add stock").click()
    expect(page.get_by_role("dialog")).not_to_be_visible()
    assert remaining() == 10
    button("Overview").click()
    with page.expect_response("**/doses") as dose:
        row.get_by_role("button", name="Taken").click()
    assert dose.value.ok, dose.value.text()
    correction = row.get_by_label("Correct outcome", exact=False)
    expect(correction).to_be_visible()
    assert remaining() == 8
    with page.expect_response("**/doses") as corrected:
        correction.select_option("skipped")
    assert corrected.value.ok, corrected.value.text()
    assert remaining() == 10
    print("Verified stock consumption and reversal after correcting a synthetic dose")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider")
    parser.add_argument("--model", default="fixture")
    parser.add_argument("--channel", help="Use an installed browser such as chrome")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as fixture, server() as origin:
        Thread(target=fixture.serve_forever, daemon=True).start()
        provider = args.provider or f"http://127.0.0.1:{fixture.server_port}/v1"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=args.channel)
            page = browser.new_page(timezone_id="UTC")
            page.set_default_timeout(25_000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                exercise(page, origin, provider, args.model)
                assert not errors, errors
            except Exception:
                print(page.get_by_role("alert").all_text_contents(), errors)
                raise
            finally:
                browser.close()
                fixture.shutdown()


if __name__ == "__main__":
    main()
