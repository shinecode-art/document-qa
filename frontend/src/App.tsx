import { useEffect, useRef, useState, type DragEvent, type SubmitEvent } from 'react';
import { addDocument, ask, fileUrl, listDocuments, readText, removeDocument, type Doc, type Source } from './api';

type Block = { id: number; text: string; sources: Source[] };
type Entry = { id: string; question: string; blocks: Block[]; status: 'writing' | 'done' | 'failed'; note?: string };

const SAMPLE_NAME = 'Sample - Lantern Cafe handbook.txt';
const SAMPLE = `Lantern Cafe staff handbook (a made-up example)

Opening hours
The cafe opens at 7:30 on weekdays and at 9:00 on weekends. The kitchen closes thirty minutes before the cafe does.

Shifts
Every shift over five hours includes a paid break of twenty minutes. Shift swaps must be agreed with the floor manager at least one day in advance.

Refunds
Staff may refund any order up to 20 dollars without approval. Larger refunds need the floor manager.

Allergies
Always read the ingredient binder before answering an allergy question. Never answer from memory.
`;
const EXAMPLES = ['Can I refund a 35 dollar order myself?', 'What are the rules for swapping shifts?', 'How much is the staff discount?'];

const message = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong.');
const plain = (entry: Entry) => entry.blocks.map((b) => b.text).join('');
const place = (s: Source) =>
  s.page === undefined ? '' : s.end_page && s.end_page > s.page ? `pages ${s.page}–${s.end_page}` : `page ${s.page}`;

/** Gives each distinct passage in an answer one number, in order of appearance. */
function numberSources(blocks: Block[]) {
  const list: Source[] = [];
  const numbers = new Map<string, number>();
  const numberOf = (s: Source) => {
    const key = `${s.document_id}|${s.page ?? s.start}|${s.quote}`;
    if (!numbers.has(key)) numbers.set(key, list.push(s));
    return numbers.get(key)!;
  };
  const perBlock = blocks.map((b) => [...new Set(b.sources.map(numberOf))]);
  return { list, perBlock };
}

export function App() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [question, setQuestion] = useState('');
  const [problem, setProblem] = useState('');
  // True at first: uploading before the list has loaded would race it for the visitor's session
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [open, setOpen] = useState<Source | null>(null);
  const request = useRef<AbortController | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const busy = entries.at(-1)?.status === 'writing';

  useEffect(() => {
    listDocuments()
      .then(setDocs, (e) => setProblem(message(e)))
      .finally(() => setLoading(false));
    return () => request.current?.abort();
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [entries.length]);

  async function upload(files: File[]) {
    if (!files.length || loading || uploading) return;
    setUploading(true);
    setProblem('');
    for (const file of files) {
      try {
        const doc = await addDocument(file);
        setDocs((all) => [...all, doc]);
      } catch (error) {
        setProblem(message(error));
        break;
      }
    }
    setUploading(false);
  }

  async function remove(doc: Doc) {
    setProblem('');
    try {
      await removeDocument(doc.id);
      setDocs((all) => all.filter((d) => d.id !== doc.id));
      setOpen((s) => (s?.document_id === doc.id ? null : s));
    } catch (error) {
      setProblem(message(error));
    }
  }

  async function send(text: string) {
    const asked = text.trim();
    if (!asked || busy || !docs.length) return;
    const id = crypto.randomUUID();
    const history = entries
      .filter((e) => e.status === 'done' && plain(e).trim())
      .slice(-10)
      .map((e) => ({ question: e.question, answer: plain(e) }));
    const update = (change: (entry: Entry) => Entry) =>
      setEntries((all) => all.map((e) => (e.id === id ? change(e) : e)));
    const editBlock = (index: number, change: (block: Block) => Block) =>
      update((e) => {
        const found = e.blocks.some((b) => b.id === index);
        const blocks = found ? e.blocks : [...e.blocks, { id: index, text: '', sources: [] }];
        return { ...e, blocks: blocks.map((b) => (b.id === index ? change(b) : b)) };
      });

    setQuestion('');
    setEntries((all) => [...all, { id, question: asked, blocks: [], status: 'writing' }]);
    const controller = new AbortController();
    request.current = controller;
    try {
      await ask(asked, history, controller.signal, (event) => {
        if (event.type === 'text') editBlock(event.block, (b) => ({ ...b, text: b.text + event.text }));
        else if (event.type === 'source') editBlock(event.block, (b) => ({ ...b, sources: [...b.sources, event.source] }));
        else if (event.type === 'error') update((e) => ({ ...e, status: 'failed', note: event.message }));
        else update((e) => ({ ...e, status: 'done', note: event.cut_off ? 'This answer was cut off at the length limit.' : undefined }));
      });
    } catch (error) {
      const note = controller.signal.aborted ? 'Stopped.' : message(error);
      update((e) => ({ ...e, status: 'failed', note }));
    }
  }

  const drag = (over: boolean) => (e: DragEvent) => {
    e.preventDefault();
    setDragging(over);
  };

  return (
    <div className={open ? 'app with-source' : 'app'}>
      <aside>
        <h1>Document Q&amp;A</h1>
        <p>Ask about your files and check the passage behind every answer.</p>
        <label
          className={dragging ? 'drop over' : 'drop'}
          onDragOver={drag(true)}
          onDragLeave={drag(false)}
          onDrop={(e) => {
            drag(false)(e);
            void upload([...e.dataTransfer.files]);
          }}
        >
          <input
            type="file"
            multiple
            accept=".pdf,.txt,.md"
            disabled={loading || uploading}
            onChange={(e) => {
              void upload([...(e.target.files ?? [])]);
              e.target.value = '';
            }}
          />
          <strong>{uploading ? 'Reading your file…' : 'Add documents'}</strong>
          <span>PDF, TXT or MD, up to 5 MB each</span>
        </label>
        {problem && <p className="problem" role="alert">{problem}</p>}
        <ul className="docs">
          {docs.map((d) => (
            <li key={d.id}>
              <a href={fileUrl(d.id)} target="_blank" rel="noopener">{d.name}</a>
              <span>{d.pages ? `${d.pages} ${d.pages === 1 ? 'page' : 'pages'}` : 'Text'}</span>
              <button type="button" onClick={() => void remove(d)} disabled={busy} aria-label={`Remove ${d.name}`}>×</button>
            </li>
          ))}
        </ul>
        <small>Files are held in memory for up to two hours. Their text is sent to Claude to answer you.</small>
      </aside>

      <main>
        <div className="talk" aria-live="polite">
          {!entries.length && (
            <div className="start">
              <h2>{docs.length ? 'What would you like to know?' : 'Start with a document'}</h2>
              {docs.length ? (
                docs.some((d) => d.name === SAMPLE_NAME) && (
                  <div className="examples">
                    {EXAMPLES.map((q) => <button type="button" key={q} onClick={() => void send(q)}>{q}</button>)}
                  </div>
                )
              ) : (
                <>
                  <p>Add your own file, or try a short made-up staff handbook.</p>
                  <button type="button" className="primary" disabled={loading || uploading}
                    onClick={() => void upload([new File([SAMPLE], SAMPLE_NAME, { type: 'text/plain' })])}>
                    Use the sample
                  </button>
                </>
              )}
            </div>
          )}
          {entries.map((e) => <Answer key={e.id} entry={e} selected={open} onOpen={setOpen} />)}
          <div ref={end} />
        </div>
        <form
          onSubmit={(e: SubmitEvent) => {
            e.preventDefault();
            void send(question);
          }}
        >
          <textarea
            id="question"
            aria-label="Your question"
            rows={2}
            maxLength={2000}
            value={question}
            disabled={!docs.length}
            placeholder={docs.length ? 'Ask a question about your documents' : 'Add a document to start asking'}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send(question);
              }
            }}
          />
          {busy ? (
            <button type="button" className="primary" onClick={() => request.current?.abort()}>Stop</button>
          ) : (
            <button className="primary" disabled={!docs.length || !question.trim()}>Ask</button>
          )}
        </form>
      </main>

      {open && <SourcePanel source={open} available={docs.some((d) => d.id === open.document_id)} onClose={() => setOpen(null)} />}
    </div>
  );
}

function Answer({ entry, selected, onOpen }: { entry: Entry; selected: Source | null; onOpen: (s: Source) => void }) {
  const { list, perBlock } = numberSources(entry.blocks);
  const chip = (n: number) => {
    const source = list[n - 1]!;
    return (
      <button type="button" key={n} className={source === selected ? 'chip on' : 'chip'} onClick={() => onOpen(source)}
        aria-label={`Source ${n}: ${source.document} ${place(source)}`}>
        {n}
      </button>
    );
  };
  return (
    <article>
      <h2>{entry.question}</h2>
      {entry.status === 'writing' && !entry.blocks.length && <p className="reading">Reading the documents…</p>}
      <div className="answer">
        {entry.blocks.map((b, i) => <span key={b.id}>{b.text}{perBlock[i]!.map(chip)}</span>)}
      </div>
      {entry.note && <p className={entry.status === 'failed' ? 'problem' : 'reading'}>{entry.note}</p>}
      {entry.status === 'done' && !list.length && (
        <p className="reading">No passage was cited for this answer, so check it yourself.</p>
      )}
      {list.length > 0 && (
        <ol className="sources">
          {list.map((s, i) => (
            <li key={i}>
              <button type="button" onClick={() => onOpen(s)}>
                <b>{i + 1}</b>
                <span>{s.quote}</span>
                <em>{s.document}{place(s) && `, ${place(s)}`}</em>
              </button>
            </li>
          ))}
        </ol>
      )}
    </article>
  );
}

function SourcePanel({ source, available, onClose }: { source: Source; available: boolean; onClose: () => void }) {
  const [text, setText] = useState<string[] | null>(null);
  const [problem, setProblem] = useState('');
  const mark = useRef<HTMLElement>(null);
  const isText = source.start !== undefined;

  useEffect(() => {
    let current = true;
    setText(null);
    setProblem('');
    if (isText && available) {
      readText(source.document_id).then(
        // The API counts whole characters, so split by character and not by UTF-16 unit
        (t) => current && setText(Array.from(t)),
        (e) => current && setProblem(message(e)),
      );
    }
    return () => {
      current = false;
    };
  }, [source.document_id, isText, available]);

  useEffect(() => {
    // Braces matter: newer browsers return a promise here, which React would take for a cleanup function
    mark.current?.scrollIntoView({ block: 'center' });
  }, [text, source]);

  useEffect(() => {
    const close = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    addEventListener('keydown', close);
    return () => removeEventListener('keydown', close);
  }, [onClose]);

  return (
    <section className="panel" aria-label="Source">
      <header>
        <div>
          <strong>{source.document}</strong>
          {place(source) && <span>{place(source)}</span>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close source">×</button>
      </header>
      <blockquote>{source.quote}</blockquote>
      {!available && <p className="problem">This document was removed.</p>}
      {problem && <p className="problem">{problem}</p>}
      {available && !isText && (
        <iframe key={`${source.document_id}-${source.page}`} title={source.document} src={`${fileUrl(source.document_id)}#page=${source.page}`} />
      )}
      {text && (
        <pre>
          {text.slice(0, source.start).join('')}
          <mark ref={mark}>{text.slice(source.start, source.end).join('')}</mark>
          {text.slice(source.end).join('')}
        </pre>
      )}
    </section>
  );
}
