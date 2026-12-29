# Document Q&A with sources

Upload documents, ask questions, and see the exact passage behind every answer.

![An answer with two numbered sources, and the first passage highlighted in the document](screenshot.png)

*The answer in this picture is test text, not a reply from Claude.*

- **Checkable answers.** Each claim has a numbered source. Click it to see the passage highlighted in a text file, or the right page of a PDF.
- **Honest gaps.** If the documents don't contain the answer, the app is told to say so. Answers with no cited passage are flagged.
- **Live answers.** Text and sources stream in as they are written.

Built with Python, FastAPI, React, TypeScript and the Claude API.

## How it works

1. FastAPI checks each upload (type, size, pages, readable text) and keeps it in memory for that visitor only.
2. A question is sent to Claude with the documents and citations turned on. The API returns each quote together with its position in the document, so the quote comes from the file and not from the model's memory.
3. The answer streams to React as server-sent events, and repeated sources are merged under one number.

Whole documents are sent, with no search index. Within these size limits that is simpler and avoids missing a passage. Prompt caching makes follow-up questions cheaper. A much larger library would need a retrieval step.

## Run it

You need [uv](https://docs.astral.sh/uv/) (it installs Python for you), Node.js, and Claude API access.

```
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

cd frontend
npm install
npm run build

cd ../backend
uv run uvicorn app.main:app
```

Open http://127.0.0.1:8000. The first start can take a while.

To work on the frontend, keep the backend running and use `npm run dev` in `frontend`.

## Test it

```
cd backend
uv run pytest
```

The tests run the real Claude SDK against a simulated API, so they need no key and cost nothing.

## Limits

| | |
|---|---|
| Documents | 5 per visitor, 5 MB each |
| PDF | 100 pages, with selectable text (no scans) |
| Text | TXT or MD, 300,000 characters |
| Questions | 30 per hour per visitor |

## Before putting it online

- Set a spending limit in the Claude Console. The hourly limit is per browser session, so clearing cookies resets it. Add a limit per IP address at your host or proxy.
- Set `COOKIE_SECURE=1` when serving over HTTPS.
- Run one server process. Documents live in its memory and are lost on restart.

## How it was made

I built this with the help of AI coding assistants.
