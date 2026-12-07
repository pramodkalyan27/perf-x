"""Additional edge-case tests for HAR alignment, resource-type inference, and artifact storage."""

from api.correlator.aligner import align_requests
from api.correlator.har_parser import parse_har_data
from api.storage import LocalArtifactStore


def test_aligner_handles_extra_unmatched_request():
    har1 = {
        "log": {
            "version": "1.2",
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://demo.example.org/step1"},
                    "response": {"status": 200, "content": {"mimeType": "text/html", "text": "ok"}},
                },
                {
                    "request": {"method": "POST", "url": "https://demo.example.org/step2"},
                    "response": {"status": 200, "content": {"mimeType": "application/json", "text": "{}"}},
                },
            ],
        }
    }
    har2 = {
        "log": {
            "version": "1.2",
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://demo.example.org/step1"},
                    "response": {"status": 200, "content": {"mimeType": "text/html", "text": "ok"}},
                },
                {
                    "request": {"method": "GET", "url": "https://demo.example.org/healthcheck"},
                    "response": {"status": 200, "content": {"mimeType": "application/json", "text": "{}"}},
                },
                {
                    "request": {"method": "POST", "url": "https://demo.example.org/step2"},
                    "response": {"status": 200, "content": {"mimeType": "application/json", "text": "{}"}},
                },
            ],
        }
    }
    p1 = parse_har_data(har1)
    p2 = parse_har_data(har2)
    aligned = align_requests(p1.requests, p2.requests)
    assert len(aligned) == 2
    assert [a.req1.path for a in aligned] == ["/step1", "/step2"]


def test_local_artifact_store_roundtrip(tmp_path):
    store = LocalArtifactStore(tmp_path / "artifacts")
    uri = store.save_text("2026-12-02_run-001", "hello.txt", "ptlc-ok")
    assert store.read_bytes(uri).decode("utf-8") == "ptlc-ok"
