export type Doc = { id: string; name: string; kind: 'pdf' | 'text'; pages: number | null; size: number };

export type Source = {
  document_id: string;
  document: string;
  quote: string;
  page?: number;
  end_page?: number;
  start?: number;
  end?: number;
};

export type Turn = { question: string; answer: string };

type AnswerEvent =
  | { type: 'text'; block: number; text: string }
  | { type: 'source'; block: number; source: Source }
  | { type: 'done'; cut_off: boolean }
  | { type: 'error'; message: string };

async function check(response: Response): Promise<Response> {
  if (response.ok) return response;
  const body: unknown = await response.json().catch(() => null);
  const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : null;
  throw new Error(typeof detail === 'string' ? detail : 'Something went wrong. Please try again.');
}

export const fileUrl = (id: string) => `/api/documents/${encodeURIComponent(id)}/file`;

export const listDocuments = async (): Promise<Doc[]> => (await check(await fetch('/api/documents'))).json();

export async function addDocument(file: File): Promise<Doc> {
  const form = new FormData();
  form.append('file', file);
  return (await check(await fetch('/api/documents', { method: 'POST', body: form }))).json();
}

export async function removeDocument(id: string): Promise<void> {
  await check(await fetch(`/api/documents/${encodeURIComponent(id)}`, { method: 'DELETE' }));
}

export const readText = async (id: string): Promise<string> => (await check(await fetch(fileUrl(id)))).text();

/** Asks a question and calls onEvent for each piece of the answer as it arrives. */
export async function ask(
  question: string,
  history: Turn[],
  signal: AbortSignal,
  onEvent: (event: AnswerEvent) => void,
): Promise<void> {
  const response = await check(
    await fetch('/api/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, history }),
      signal,
    }),
  );
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  let finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const parts = buffer.split('\n\n');
    buffer = parts.pop() ?? '';
    for (const part of parts) {
      if (!part.startsWith('data: ')) continue;
      const event = JSON.parse(part.slice(6)) as AnswerEvent;
      if (event.type === 'done' || event.type === 'error') finished = true;
      onEvent(event);
    }
  }
  if (!finished) throw new Error('The connection dropped before the answer finished.');
}
