"""structured_field_proposals treats a local model's response as untrusted output."""

from __future__ import annotations

import json
import socket
import subprocess

import httpx
import pytest

from dosehearth.ai_provider import local_request
from dosehearth.document_extraction import (
    MAX_OCR_PDF_PAGES,
    ExtractionError,
    run_local_ocr,
    structured_field_proposals,
)


def test_a_nonnumeric_page_number_from_the_model_does_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model is an operator-selected but otherwise untrusted local
    process: a field with page_number="first" -- a shape the JSON schema
    request does not guarantee the model actually honors -- must not raise
    past this cleaning step and abort the whole extraction run with an
    unhandled error instead of a normal failed-extraction record."""

    body = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "fields": [
                                {
                                    "field_key": "medication",
                                    "raw_text": "Metformin 500mg",
                                    "candidate": "Metformin 500mg",
                                    "page_number": "first",
                                }
                            ]
                        }
                    )
                }
            }
        ]
    }

    def fake_request(
        self: httpx.Client,
        method: str,
        url: str,
        *,
        headers: object = None,
        extensions: object = None,
        json: object = None,
    ) -> httpx.Response:
        del self, headers, extensions, json
        return httpx.Response(200, json=body, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.Client, "request", fake_request)

    fields = structured_field_proposals(
        base_url="http://127.0.0.1:11434/v1",
        api_key=None,
        model_id="test-model",
        source_text="Metformin 500mg",
        timeout_seconds=5,
    )
    assert fields == [
        {
            "field_key": "medication",
            "raw_text": "Metformin 500mg",
            "candidate": "Metformin 500mg",
            "page_number": 1,
            "confidence": None,
            "warnings": [],
        }
    ]


def test_local_ai_request_connects_to_the_address_that_was_validated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolutions = 0

    def resolve(
        hostname: str,
        _port: object,
        *,
        type: socket.SocketKind,
    ) -> list[tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]]:
        nonlocal resolutions
        assert hostname == "model.home.arpa"
        assert type == socket.SOCK_STREAM
        resolutions += 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 0))]

    captured: dict[str, object] = {}

    def request(
        _self: httpx.Client,
        method: str,
        url: str,
        **kwargs: object,
    ) -> httpx.Response:
        captured.update(method=method, url=url, **kwargs)
        return httpx.Response(200, request=httpx.Request(method, url))

    monkeypatch.setattr("dosehearth.ai_provider.socket.getaddrinfo", resolve)
    monkeypatch.setattr(httpx.Client, "request", request)
    with httpx.Client(trust_env=False) as client:
        local_request(
            client,
            "GET",
            "https://model.home.arpa:8443/v1/models",
            headers={"Accept": "application/json"},
        )

    assert resolutions == 1
    assert captured["method"] == "GET"
    assert captured["url"] == "https://10.20.30.40:8443/v1/models"
    assert httpx.Headers(captured["headers"])["Host"] == "model.home.arpa:8443"
    assert captured["extensions"] == {"sni_hostname": "model.home.arpa"}


def test_pdf_ocr_refuses_a_document_with_too_many_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A compact PDF can still declare thousands of pages. run_local_ocr must
    reject it based on pdfinfo's cheap page-count read and never invoke
    pdftoppm (which would render, and then OCR, every one of them) --
    otherwise one tenant's upload can exhaust shared CPU/disk."""

    monkeypatch.setattr(
        "dosehearth.document_extraction.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )

    rendered: list[list[str]] = []

    def fake_run(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
        encoding: str,
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        del check, capture_output, text, timeout
        assert encoding == "utf-8"
        if command[0] == "pdfinfo":
            return subprocess.CompletedProcess(
                command, 0, stdout="Pages:          9999\n", stderr=""
            )
        rendered.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("dosehearth.document_extraction.subprocess.run", fake_run)

    with pytest.raises(ExtractionError) as excinfo:
        run_local_ocr(b"%PDF-1.4 fake", "application/pdf", None)

    assert excinfo.value.code == "too_many_pages"
    assert str(MAX_OCR_PDF_PAGES) in str(excinfo.value)
    assert rendered == [], "pdftoppm must not run once the page count is rejected"
