"""Exercise the manager workflow against a synthetic local provider."""

import base64
import json

import httpx
import pytest

from dosehearth import ai_provider, document_extraction
from dosehearth.document_extraction import ExtractionError

IMAGE = b"\x89PNG\r\n\x1a\nsynthetic fixture"
BASE = "http://127.0.0.1:11434/v1"


@pytest.fixture()
def scan(client, household, tmp_path, monkeypatch):
    monkeypatch.setenv("DOSEHEARTH_DOCUMENT_DIR", str(tmp_path))
    headers = household["headers"]
    profile = household["profile"]["id"]
    settings = client.post(
        "/api/v1/settings/ai",
        headers=headers,
        json={
            "base_url": BASE,
            "api_key": "local-secret",
            "ocr_model": "reader",
            "vision_model": "vision",
            "text_model": "text",
        },
    ).json()

    def upload(content=IMAGE, media="image/png"):
        doc = client.post(
            "/api/v1/documents",
            params={"profile_id": profile, "document_type": "prescription"},
            headers={
                **headers,
                "Content-Type": media,
                "X-DoseHearth-Filename-UTF8": "scan%20%C3%A9.png",
            },
            content=content,
        )
        assert doc.status_code == 201, doc.text
        return f"/api/v1/documents/{doc.json()['id']}"

    return headers, settings, upload


@pytest.mark.parametrize(("task", "model"), [("vision", "vision"), ("ocr", "reader")])
def test_manager_can_send_a_scan_to_the_selected_image_model_without_tesseract(
    client, scan, monkeypatch, task, model
):
    headers, settings, upload = scan
    path = upload()
    sent = []

    def provider(client, method, url, **kwargs):
        sent.append((method, url, kwargs["json"]))
        fields = [{"field_key": "subject", "candidate": "Amma", "raw_text": "Amma"}]
        response = "Amma" if task == "ocr" else json.dumps({"fields": fields})
        return httpx.Response(200, json={"choices": [{"message": {"content": response}}]})

    monkeypatch.setattr(document_extraction, "local_request", provider)
    monkeypatch.setattr(document_extraction.shutil, "which", lambda _: None)
    run = client.post(
        f"{path}/extract",
        headers=headers,
        json={"model_task": task, "settings_updated_at": settings["updated_at"]},
    ).json()
    assert run["status"] == "succeeded", run
    assert run["model_id"] == model
    assert len(sent) == 1
    method, url, body = sent[0]
    assert (method, url, body["model"]) == ("POST", f"{BASE}/chat/completions", model)
    parts = body["messages"][-1]["content"]
    assert parts[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64," + base64.b64encode(IMAGE).decode()},
    }
    fields = client.get(f"{path}/fields", headers=headers).json()
    assert [(f["field_key"], f["review_status"], f["model_id"]) for f in fields] == [
        ("document_text" if task == "ocr" else "subject", "pending", model)
    ]
    assert client.post(f"{path}/prescription-draft", headers=headers).status_code == 409
    assert client.get("/api/v1/regimens", headers=headers).json() == []


def test_ocr_only_and_stale_configuration_never_send_the_original(client, scan, monkeypatch):
    headers, settings, upload = scan
    path = upload()
    monkeypatch.setattr(document_extraction, "local_request", lambda *a, **k: pytest.fail("sent"))
    monkeypatch.setattr(document_extraction.shutil, "which", lambda _: None)
    assert (
        client.post(
            f"{path}/extract", headers=headers, json={"use_structured_model": False}
        ).json()["error_code"]
        == "engine_unavailable"
    )
    client.post("/api/v1/settings/ai", headers=headers, json={"vision_model": "new"})
    stale = client.post(
        f"{path}/extract",
        headers=headers,
        json={"model_task": "vision", "settings_updated_at": settings["updated_at"]},
    )
    assert stale.status_code == 409
    assert (
        client.post(
            f"{path}/extract", headers=headers, json={"model_task": "arbitrary"}
        ).status_code
        == 422
    )


def test_text_model_can_use_a_phone_proposal_but_only_on_its_own_document(
    client, scan, monkeypatch
):
    headers, settings, upload = scan
    path = upload()
    other = upload(IMAGE + b"other")
    field = client.post(
        f"{path}/fields",
        headers=headers,
        json={"field_key": "document_text", "raw_text": "Phone", "candidate": "Phone text"},
    ).json()
    payload = {
        "model_task": "text",
        "source_field_id": field["id"],
        "settings_updated_at": settings["updated_at"],
    }
    monkeypatch.setattr(document_extraction.shutil, "which", lambda _: None)
    sent = []

    def provider(*args, **kwargs):
        sent.append(kwargs["json"])
        field = {"field_key": "subject", "raw_text": "Phone", "candidate": "Phone"}
        return httpx.Response(
            200, json={"choices": [{"message": {"content": {"fields": [field]}}}]}
        )

    monkeypatch.setattr(document_extraction, "local_request", provider)
    assert client.post(f"{other}/extract", headers=headers, json=payload).status_code == 422
    run = client.post(f"{path}/extract", headers=headers, json=payload).json()
    assert run["status"] == "succeeded" and run["model_id"] == "text"
    assert len(sent) == 1
    prompt = sent[0]["messages"][-1]["content"]
    assert isinstance(prompt, str) and "Phone text" in prompt and "image_url" not in prompt


def test_model_failure_retains_usable_ocr_with_redacted_warning(client, scan, monkeypatch):
    headers, _, upload = scan
    path = upload(b"synthetic text", "text/plain")
    monkeypatch.setattr(
        document_extraction,
        "local_request",
        lambda *a, **k: httpx.Response(404, text="sensitive provider error"),
    )
    result = client.post(f"{path}/extract", headers=headers, json={"use_structured_model": True})
    run = result.json()
    assert run["status"] == "succeeded" and run["error_code"] == "model_failed"
    assert "404" in run["error_detail"]
    fields = client.get(f"{path}/fields", headers=headers).json()
    assert fields[0]["candidate"] == "synthetic text"
    assert fields[0]["model_id"] is None and fields[0]["warnings"]
    assert "sensitive provider error" not in result.text + str(fields)
    assert "local-secret" not in result.text + str(fields)


def test_invalid_model_metadata_cannot_break_review(client, scan, monkeypatch):
    headers, _, upload = scan
    path = upload(b"test", "text/plain")
    fields = [
        {
            "field_key": "subject",
            "raw_text": "test",
            "candidate": "test",
            "warnings": None,
            "confidence": "NaN",
            "page_number": 2**85,
        },
        {"field_key": "dose_unit", "raw_text": "empty", "candidate": None},
    ]
    monkeypatch.setattr(
        document_extraction,
        "local_request",
        lambda *a, **k: httpx.Response(
            200, json={"choices": [{"message": {"content": {"fields": fields}}}]}
        ),
    )
    run = client.post(f"{path}/extract", headers=headers, json={}).json()
    assert run["status"] == "succeeded"
    fields = client.get(f"{path}/fields", headers=headers).json()
    assert len(fields) == 1 and fields[0]["confidence"] is None
    assert fields[0]["page_number"] == 1


def test_filename_round_trips(client, scan):
    headers, _, upload = scan
    path = upload()
    assert client.get("/api/v1/documents", headers=headers).json()[0]["original_filename"] == (
        "scan é.png"
    )
    assert path


def test_text_cannot_masquerade_as_a_reviewed_schedule(client, scan):
    headers, _, upload = scan
    path = upload()
    field = client.post(
        f"{path}/fields",
        headers=headers,
        json={"field_key": "schedule", "raw_text": "morning", "candidate": "morning"},
    ).json()
    review_path = f"{path}/fields/{field['id']}/review"
    invalid = client.post(review_path, headers=headers, json={"decision": "confirmed"})
    assert invalid.status_code == 422
    valid = client.post(
        review_path,
        headers=headers,
        json={
            "decision": "corrected",
            "reviewed_value": {"kind": "fixed", "local_times": ["09:15"]},
        },
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["reviewed_value"]["local_times"] == ["09:15"]


def test_empty_or_invalid_dose_cannot_be_confirmed(client, scan):
    headers, _, upload = scan
    path = upload()
    for key, candidate in [
        ("dose_quantity", "NaN"),
        ("dose_quantity", "0"),
        ("dose_unit", "  "),
        ("medication_exact_wording", {}),
        ("subject", None),
        ("schedule", {"kind": "fixed", "local_times": ["12:30", "12:30"]}),
    ]:
        field = client.post(
            f"{path}/fields",
            headers=headers,
            json={"field_key": key, "raw_text": "unknown", "candidate": candidate},
        ).json()
        review = client.post(
            f"{path}/fields/{field['id']}/review", headers=headers, json={"decision": "confirmed"}
        )
        assert review.status_code == 422, review.text


def test_models_and_local_ocr_availability_reflect_the_actual_server(client, scan, monkeypatch):
    headers, _, _ = scan
    monkeypatch.setattr(document_extraction.shutil, "which", lambda _: None)
    body = client.get("/api/v1/settings/ai", headers=headers).json()
    assert body["local_ocr_media_types"] == ["text/plain"]
    assert body["provider_allowed"] is True
    for model in ["example:cloud", "model:8b-cloud"]:
        saved = client.post("/api/v1/settings/ai", headers=headers, json={"vision_model": model})
        assert saved.status_code == 422
    monkeypatch.setenv("DOSEHEARTH_DEPLOYMENT_MODE", "multi_household")
    assert client.get("/api/v1/settings/ai", headers=headers).json()["provider_allowed"] is False


def test_ollama_root_discovers_models_and_uses_same_api_for_inference(monkeypatch):
    requests = []

    def respond(client, method, url, **kwargs):
        requests.append((method, url))
        if url.endswith("/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "local:1"}, {"id": "local:1"}]})
        if url.endswith("/v1/chat/completions"):
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"fields":[]}'}}]}
            )
        return httpx.Response(404)

    monkeypatch.setattr(httpx.Client, "request", respond)
    root = "http://127.0.0.1:11434"
    assert ai_provider.discover_models(root, None, timeout_seconds=5) == ["local:1"]
    document_extraction.structured_field_proposals(
        base_url=root, model_id="local:1", api_key=None, source_text="test", timeout_seconds=5
    )
    assert requests[-1] == ("POST", f"{BASE}/chat/completions")


def test_endpoint_that_stops_resolving_returns_controlled_errors(client, scan, monkeypatch):
    headers, _, upload = scan
    path = upload(b"synthetic", "text/plain")

    def unavailable(*args, **kwargs):
        raise ValueError("no longer a local endpoint")

    monkeypatch.setattr(ai_provider, "_local_endpoint", unavailable)
    response = client.post("/api/v1/settings/ai/models", headers=headers)
    assert response.status_code == 502
    run = client.post(f"{path}/extract", headers=headers, json={}).json()
    assert run["status"] == "succeeded" and run["error_code"] == "model_unreachable"
    with pytest.raises(ExtractionError):
        document_extraction.structured_field_proposals(
            base_url=BASE, api_key=None, model_id="x", source_text="text", timeout_seconds=5
        )


def test_truncated_transcription_is_never_a_complete_proposal(monkeypatch):
    monkeypatch.setattr(
        document_extraction,
        "local_request",
        lambda *a, **k: httpx.Response(
            200, json={"choices": [{"finish_reason": "length", "message": {"content": "half"}}]}
        ),
    )
    with pytest.raises(ExtractionError, match="incomplete"):
        document_extraction.structured_field_proposals(
            base_url=BASE,
            api_key=None,
            model_id="reader",
            image="data:image/png;base64,YQ==",
            transcription=True,
            source_text="",
            timeout_seconds=5,
        )


@pytest.mark.parametrize("transcription", [True, False])
def test_oversized_model_output_is_not_silently_cut_short(monkeypatch, transcription):
    content = (
        "a" * 200_001
        if transcription
        else json.dumps(
            {"fields": [{"field_key": "instructions", "raw_text": "a", "candidate": "x" * 20_001}]}
        )
    )
    monkeypatch.setattr(
        document_extraction,
        "local_request",
        lambda *a, **k: httpx.Response(200, json={"choices": [{"message": {"content": content}}]}),
    )
    with pytest.raises(ExtractionError, match="too long"):
        document_extraction.structured_field_proposals(
            base_url=BASE,
            api_key=None,
            model_id="reader",
            image="data:image/png;base64,YQ==",
            transcription=transcription,
            source_text="",
            timeout_seconds=5,
        )


def test_conflicting_reviewed_doses_require_explicit_resolution(client, scan):
    headers, _, upload = scan
    path = upload()
    for value in ["1", "2"]:
        field = client.post(
            f"{path}/fields",
            headers=headers,
            json={"field_key": "dose_quantity", "raw_text": value, "candidate": value},
        ).json()
        url = f"{path}/fields/{field['id']}/review"
        assert client.post(url, headers=headers, json={"decision": "confirmed"}).status_code == 200
    conflict = client.post(f"{path}/prescription-draft", headers=headers)
    assert conflict.status_code == 409 and "conflicting" in conflict.text
    client.post(url, headers=headers, json={"decision": "rejected"})
    assert "missing_fields" in client.post(f"{path}/prescription-draft", headers=headers).text


def test_another_pending_timing_proposal_cannot_be_ignored_at_draft_time(client, scan):
    headers, _, upload = scan
    path = upload()
    for key, value in [
        ("subject", "Amma"),
        ("medication_exact_wording", "Example A"),
        ("dose_quantity", "2"),
        ("dose_unit", "units"),
        ("schedule", {"kind": "fixed", "local_times": ["09:15"]}),
    ]:
        field = client.post(
            f"{path}/fields",
            headers=headers,
            json={"field_key": key, "raw_text": str(value), "candidate": value},
        ).json()
        result = client.post(
            f"{path}/fields/{field['id']}/review", headers=headers, json={"decision": "confirmed"}
        )
        assert result.status_code == 200
    extra = client.post(
        f"{path}/fields",
        headers=headers,
        json={"field_key": "schedule", "raw_text": "unreadable", "candidate": "uncertain"},
    ).json()
    draft = client.post(f"{path}/prescription-draft", headers=headers)
    assert draft.status_code == 409 and "pending" in draft.text
    client.post(
        f"{path}/fields/{extra['id']}/review", headers=headers, json={"decision": "rejected"}
    )
    assert client.post(f"{path}/prescription-draft", headers=headers).status_code == 201
