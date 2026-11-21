import { useRef, useState } from 'react'
import Icon from '../components/Icon'
import { callApi } from '../hooks/useSelene'

const operations = [
  { path: '/health', sample: null },
  { path: '/stats', sample: null },
  { path: '/ingest', method: 'POST', sample: { documents: [{ title: '', body: '' }], doc_type: 'document' } },
  { path: '/query', method: 'POST', sample: { question: '', max_results: 10, include_debug: true } },
  { path: '/search', sample: { q: '', mode: 'lexical' } },
  { path: '/graph/data', sample: {} },
  { path: '/graph/entity/{name}', sample: { name: '' } },
  { path: '/graph/path', sample: { source: '', target: '' } },
  { path: '/debug/graph', sample: { entity: '', hops: 2 } },
  { path: '/debug/retrieval', sample: { q: '' } },
]
const json = value => JSON.stringify(value, null, 2)

export default function Diagnostics({ onIndexed }) {
  const [selected, select] = useState(0)
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState(null)
  const [copyState, setCopyState] = useState('')
  const busy = useRef(false)
  const operation = operations[selected]
  const method = operation.method || 'GET'

  function choose(index) {
    select(index)
    setDraft(operations[index].sample ? json(operations[index].sample) : '')
    setResult(null)
    setCopyState('')
  }

  async function run() {
    if (busy.current) return
    busy.current = true
    setPending(true)
    setResult(null)
    setCopyState('')
    try {
      const values = draft.trim() ? JSON.parse(draft) : {}
      if (!values || typeof values !== 'object' || Array.isArray(values)) throw new Error('Enter a JSON object.')
      let path = operation.path
      if (path.includes('{name}')) {
        if (!String(values.name || '').trim()) throw new Error('Enter an entity name.')
        path = path.replace('{name}', encodeURIComponent(values.name))
        delete values.name
      }
      const data = await callApi(path, method, method === 'POST' ? values : null, method === 'GET' ? values : {})
      setResult({ data, ok: true })
      if (path === '/ingest') onIndexed()
    } catch (failure) {
      setResult({ ok: false, data: { error: failure.message } })
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  async function copy() {
    try { await navigator.clipboard.writeText(json(result.data)); setCopyState('Copied') }
    catch { setCopyState('Select the response text to copy it.') }
  }

  return <main className="workspace-page bg-paper pb-12">
    <div className="workspace pt-8">
      <header className="mb-5"><h1 className="workspace-title">Diagnostics</h1></header>
      <div className="grid grid-cols-[240px_minmax(0,1fr)] rounded-[4px] border border-console/60 bg-console text-white">
        <nav className="border-r border-white/25 p-2" aria-label="Diagnostics endpoints">
          {operations.map((item, index) => <button key={item.path} aria-current={index === selected ? 'true' : undefined} className={`flex min-h-9 w-full items-center gap-2 rounded-[3px] px-2 py-2 text-left font-mono text-xs hover:bg-white/10 disabled:opacity-60 ${index === selected ? 'bg-white/15' : ''}`} onClick={() => choose(index)} disabled={pending}>
            <span className={`rounded border border-current px-1 py-0.5 text-[10px] ${item.method ? 'text-coral' : 'text-mint'}`}>{item.method || 'GET'}</span>{item.path}
          </button>)}
        </nav>
        <section className="min-w-0 overflow-hidden">
          <div className="flex items-center justify-between gap-3 px-4 py-3">
            <h2 className="font-mono text-sm"><span className={method === 'POST' ? 'text-coral' : 'text-mint'}>{method}</span> {operation.path}</h2>
            <button className="selene-button bg-[#ae7bff] text-black hover:bg-[#c69fff]" onClick={run} disabled={pending}>{pending ? 'Running…' : 'Run request'}</button>
          </div>
          <div className="grid min-h-96 grid-cols-2 border-t border-white/25">
            <div className="min-w-0 p-4"><label className="text-sm font-semibold text-coral" htmlFor={operation.sample ? 'request-json' : undefined}>{method === 'POST' ? 'Request body' : 'Query parameters'}</label>
              {operation.sample ? <textarea id="request-json" spellCheck={false} className="mt-4 min-h-80 w-full resize-y bg-transparent font-mono text-sm leading-6" value={draft} onChange={event => setDraft(event.target.value)} readOnly={pending}/> :
                <p className="mt-4 text-sm text-white/75">This endpoint takes no parameters.</p>}
            </div>
            <div className="min-w-0 border-l border-white/25 bg-[#142d2b] p-4">
              <div className="flex items-center justify-between gap-2 text-mint"><h3 className="text-sm font-semibold">Response</h3>{result && <button onClick={copy} className="rounded border border-current px-2 py-1 text-xs">{copyState || 'Copy'}</button>}</div>
              {result ? <pre role={result.ok ? 'status' : 'alert'} className={`mt-4 max-h-[560px] overflow-auto whitespace-pre-wrap break-all font-mono text-xs leading-5 ${result.ok ? 'text-mint' : 'text-coral'}`}>{json(result.data)}</pre> :
                <p className="mt-4 text-sm text-white/75">{pending ? 'Waiting for the API…' : 'Run the request to see the response.'}</p>}
            </div>
          </div>
        </section>
      </div>
    </div>
  </main>
}
