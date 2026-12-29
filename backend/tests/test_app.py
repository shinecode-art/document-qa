"""These run the real Claude SDK against a simulated API, so they need no key and cost nothing."""

import json

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app import main
from app.answers import Turn, build_messages
from app.documents import MAX_FILES, SessionStore, read_document

TEXT = "The office opens at nine. Dogs are welcome on Fridays."


def make_pdf(*pages: str) -> bytes:
    """A minimal PDF with one line of text per page."""
    count = len(pages)
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(count))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET" if text else ""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + i * 2} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()


def reply(*deltas: dict, stop_reason: str = "end_turn") -> bytes:
    """A streamed API response in the documented wire format."""
    message = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 1},
    }
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        *({"type": "content_block_delta", "index": 0, "delta": d} for d in deltas),
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
         "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


@pytest.fixture
def api(monkeypatch):
    """A visitor's browser, plus the requests that reached the simulated Claude API."""
    monkeypatch.setattr(main, "store", SessionStore())
    state = {"requests": [], "status": 200, "body": reply({"type": "text_delta", "text": "Hello"})}

    def handle(request: httpx2.Request) -> httpx2.Response:
        state["requests"].append(json.loads(request.content))
        kind = "text/event-stream" if state["status"] == 200 else "application/json"
        return httpx2.Response(state["status"], content=state["body"], headers={"content-type": kind})

    def client() -> anthropic.AsyncAnthropic:
        transport = httpx2.MockTransport(handle)
        return anthropic.AsyncAnthropic(
            api_key="test", max_retries=0, http_client=anthropic.DefaultAsyncHttpxClient(transport=transport)
        )

    main.app.dependency_overrides[main.get_client] = client
    yield TestClient(main.app), state
    main.app.dependency_overrides.clear()


def upload(browser, name="rules.txt", data=TEXT.encode()):
    return browser.post("/api/documents", files={"file": (name, data)})


def ask(browser, question="When does it open?", **extra):
    response = browser.post("/api/ask", json={"question": question, **extra})
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_text_answer_carries_its_exact_source(api):
    browser, state = api
    document = upload(browser).json()
    state["body"] = reply(
        {"type": "text_delta", "text": "It opens at nine."},
        {"type": "citations_delta", "citation": {
            "type": "char_location", "cited_text": "The office opens at nine. ", "document_index": 0,
            "document_title": "rules.txt", "start_char_index": 0, "end_char_index": 26, "file_id": None}},
    )
    text, source, done = ask(browser)
    assert text == {"type": "text", "block": 0, "text": "It opens at nine."}
    assert source["source"]["document_id"] == document["id"]
    assert source["source"]["quote"] == TEXT[source["source"]["start"]:source["source"]["end"]].strip()
    assert done == {"type": "done", "cut_off": False}


def test_pdf_source_points_to_the_page(api):
    browser, state = api
    assert upload(browser, "guide.pdf", make_pdf("Page one", "Refunds take ten days")).json()["pages"] == 2
    state["body"] = reply({"type": "citations_delta", "citation": {
        "type": "page_location", "cited_text": "Refunds take ten days", "document_index": 0,
        "document_title": "guide.pdf", "start_page_number": 2, "end_page_number": 3, "file_id": None}})
    source = ask(browser)[0]["source"]
    assert (source["page"], source["end_page"]) == (2, 2)


def test_request_sent_to_claude(api):
    browser, state = api
    upload(browser)
    ask(browser, "And on Fridays?", history=[{"question": "When does it open?", "answer": "At nine."}])
    sent = state["requests"][0]
    assert sent["model"] == "claude-opus-5-6" and sent["fallbacks"] == "default"
    first, answer, last = sent["messages"]
    assert first["content"][0]["citations"] == {"enabled": True}
    assert first["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["content"][1]["text"] == "When does it open?"
    assert (answer["role"], last["content"]) == ("assistant", "And on Fridays?")


def test_only_the_last_document_is_a_cache_point():
    documents = [read_document(f"{n}.txt", TEXT.encode()) for n in "ab"]
    blocks = build_messages(documents, [Turn(question="q", answer="a")], "next")[0]["content"]
    assert ["cache_control" in b for b in blocks] == [False, True, False]


@pytest.mark.parametrize("name, data, message", [
    ("photo.png", b"\x89PNG", "Only PDF"),
    ("empty.txt", b"  ", "empty"),
    ("binary.txt", b"a\x00b", "not a text file"),
    ("latin.txt", "é".encode("latin-1"), "UTF-8"),
    ("fake.pdf", b"hello", "not a valid PDF"),
    ("broken.pdf", b"%PDF-1.4 nothing here", "could not be read"),
    ("scan.pdf", make_pdf(""), "no readable text"),
    ("long.pdf", make_pdf(*["x"] * 101), "101 pages"),
    ("big.txt", b"a" * (5 * 1024 * 1024 + 1), "larger than 5 MB"),
    ("long.txt", b"a" * 300_001, "longer than"),
])
def test_bad_uploads_are_explained(api, name, data, message):
    response = upload(api[0], name, data)
    assert response.status_code == 422
    assert message in response.json()["detail"]


def test_upload_limit_and_removal(api):
    browser, _ = api
    ids = [upload(browser).json()["id"] for _ in range(MAX_FILES)]
    assert upload(browser).status_code == 422
    assert browser.delete(f"/api/documents/{ids[0]}").status_code == 204
    assert browser.delete(f"/api/documents/{ids[0]}").status_code == 404
    assert upload(browser).status_code == 201


def test_visitors_cannot_see_each_others_documents(api):
    browser, _ = api
    document = upload(browser).json()
    assert browser.get(f"/api/documents/{document['id']}/file").text == TEXT
    stranger = TestClient(main.app, cookies={main.COOKIE: "guessed"})
    listing = stranger.get("/api/documents")
    assert listing.json() == []
    assert "guessed" not in listing.headers["set-cookie"]
    assert stranger.get(f"/api/documents/{document['id']}/file").status_code == 404


def test_html_in_a_text_file_is_never_run(api):
    browser, _ = api
    document = upload(browser, "x.md", b"<script>alert(1)</script>").json()
    response = browser.get(f"/api/documents/{document['id']}/file")
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_question_rules(api):
    browser, _ = api
    assert browser.post("/api/ask", json={"question": "Hi"}).status_code == 409
    upload(browser)
    assert browser.post("/api/ask", json={"question": "   "}).status_code == 422
    for _ in range(30):
        ask(browser)
    assert browser.post("/api/ask", json={"question": "Hi"}).status_code == 429


@pytest.mark.parametrize("status, words", [
    (401, "credentials"), (429, "busy"), (400, "could not process"), (500, "had a problem"),
])
def test_api_failures_become_clear_messages(api, status, words):
    browser, state = api
    upload(browser)
    state["status"] = status
    state["body"] = json.dumps({"type": "error", "error": {"type": "x", "message": "secret detail"}}).encode()
    (event,) = ask(browser)
    assert event["type"] == "error" and words in event["message"]
    assert "secret detail" not in event["message"]


def test_a_long_answer_does_not_block_the_next_question(api):
    browser, _ = api
    upload(browser)
    longest = "word " * 16_000  # about as much as MAX_TOKENS allows
    assert ask(browser, history=[{"question": "Tell me everything", "answer": longest}])[-1]["type"] == "done"


def test_refusals_and_cut_off_answers(api):
    browser, state = api
    upload(browser)
    state["body"] = reply({"type": "text_delta", "text": "Hm"}, stop_reason="refusal")
    assert ask(browser)[-1]["type"] == "error"
    state["body"] = reply({"type": "text_delta", "text": "Hm"}, stop_reason="max_tokens")
    assert ask(browser)[-1] == {"type": "done", "cut_off": True}


def test_missing_credentials_give_a_clear_message(api, monkeypatch, tmp_path):
    browser, _ = api
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME", "ANTHROPIC_CONFIG_DIR"):
        monkeypatch.setenv(name, str(tmp_path))
    main.app.dependency_overrides.clear()
    main.shared_client.cache_clear()
    upload(browser)
    response = browser.post("/api/ask", json={"question": "Hi"})
    # Depending on the setup, the SDK notices when it is created or when it is first used
    assert response.status_code == 503 or '"type": "error"' in response.text
    main.shared_client.cache_clear()
