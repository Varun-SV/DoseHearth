"""structured_field_proposals treats a local model's response as untrusted output."""

from __future__ import annotations

import json

import httpx
import pytest

from dosehearth.document_extraction import structured_field_proposals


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

    def fake_post(
        self: httpx.Client, url: str, *, headers: object = None, json: object = None
    ) -> httpx.Response:
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", fake_post)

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
