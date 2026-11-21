import { useRef, useState } from 'react'
import Icon from '../components/Icon'
import { callApi } from '../hooks/useSelene'

const accepted = /\.(txt|md|json)$/i
const types = [
  ['auto', 'Auto-detect from fields'], ['document', 'Document'], ['email', 'Email'],
  ['meeting', 'Meeting'], ['ticket', 'Ticket'], ['calendar', 'Calendar'],
]

function decodeJSON(text, filename) {
  let data
  try { data = JSON.parse(text) } catch { throw new Error(`${filename} contains invalid JSON.`) }
  const records = Array.isArray(data) ? data : (Array.isArray(data?.documents) ? data.documents : [data])
  if (!records.length || records.some(record => !record || typeof record !== 'object' || Array.isArray(record))) {
    throw new Error(`${filename} must contain a document object or a list of document objects.`)
  }
  return records
}

export default function Ingest({ onIndexed, openAtlas }) {
  const input = useRef(null)
  const dragDepth = useRef(0)
  const busy = useRef(false)
  const [files, setFiles] = useState([])
  const [type, setType] = useState('auto')
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [dragging, setDragging] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [receipt, setReceipt] = useState(null)

  function addFiles(items) {
    if (busy.current) return
    const selected = [...items]
    const unsupported = selected.filter(file => !accepted.test(file.name))
    setError(unsupported.length ? `Unsupported file: ${unsupported.map(file => file.name).join(', ')}. Choose TXT, Markdown, or JSON.` : '')
    setFiles(previous => {
      const unique = new Map([...previous, ...selected.filter(file => accepted.test(file.name))].map(file => [`${file.name}:${file.size}:${file.lastModified}`, file]))
      return [...unique.values()]
    })
  }

  async function submit(event) {
    event.preventDefault()
    if (busy.current) return
    busy.current = true
    setPending(true)
    setError('')
    try {
      if (type !== 'auto' && type !== 'document' && (text.trim() || files.some(file => !/\.json$/i.test(file.name)))) {
        throw new Error('This document type needs structured JSON. Use Auto-detect or Document for plain text.')
      }
      const batches = await Promise.all(files.map(async file => {
        const contents = await file.text()
        return /\.json$/i.test(file.name)
          ? decodeJSON(contents, file.name)
          : [{ body: contents, title: file.name.replace(accepted, ''), source_path: file.name }]
      }))
      const documents = batches.flat()
      if (text.trim()) documents.push({ title: title.trim() || 'Pasted document', body: text.trim() })
      if (!documents.length) throw new Error('Choose a file or paste a document first.')
      const result = await callApi('/ingest', 'POST', { documents, ...(type !== 'auto' && { doc_type: type }) })
      setReceipt(result)
      setFiles([])
      setText('')
      setTitle('')
      onIndexed()
    } catch (failure) {
      setError(failure.message)
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  return <main className="workspace-page selene-study ingest-study pb-12">
    <div className="workspace max-w-[1294px] pt-10">
      <header className="mb-9">
        <h1 className="study-title">Ingest documents</h1>
      </header>
      <form onSubmit={submit} aria-busy={pending} >
        <fieldset disabled={pending} className="grid min-w-0 gap-x-[clamp(40px,7vw,96px)] gap-y-6 disabled:opacity-60 md:grid-cols-[minmax(240px,0.53fr)_minmax(0,1fr)]">
          <section className="min-w-0" aria-labelledby="files-heading">
            <h2 id="files-heading" className="section-title">Add files</h2>
            <div className={`mt-2 flex min-h-[168px] flex-col items-start justify-center gap-3 border-y border-dashed py-5 transition-colors ${dragging ? 'border-console bg-[#ead7ef]' : 'border-[#9f7aab]'}`}
              onDragOver={event => event.preventDefault()}
              onDragEnter={event => { event.preventDefault(); dragDepth.current += 1; setDragging(true) }}
              onDragLeave={() => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false) }}
              onDrop={event => { event.preventDefault(); dragDepth.current = 0; setDragging(false); addFiles(event.dataTransfer.files) }}>
              <input className="sr-only" ref={input} type="file" tabIndex={-1} aria-label="Document files" accept=".txt,.md,.json" multiple onChange={event => { addFiles(event.target.files); event.target.value = '' }}/>
              <button type="button" className="selene-button !rounded-full bg-[#381751] !px-5 text-white hover:bg-console" onClick={() => input.current?.click()}><Icon name="upload"/>Choose files</button>
              <p className="text-sm text-muted">Drop TXT, Markdown, or JSON files here.</p>
            </div>
            {files.length > 0 && <ul className="divide-y divide-line border-b border-line">
              {files.map((file, i) => <li key={`${file.name}:${file.size}:${file.lastModified}`} className="flex items-center gap-2 py-2 text-sm"><Icon name="file"/><span className="flex-1 truncate">{file.name}</span><button className="p-1 hover:bg-ink/10" type="button" aria-label={`Remove ${file.name}`} onClick={() => setFiles(previous => previous.filter((_, index) => index !== i))}><Icon name="close"/></button></li>)}
            </ul>}
          </section>
          <section className="min-w-0" aria-labelledby="paste-heading">
            <h2 id="paste-heading" className="section-title">Paste text</h2>
            <div className="mt-2 rounded-xl bg-[#ffc999]">
              <input className="w-full border-b border-[#ca8f70] bg-transparent px-4 py-2.5 placeholder:text-[#593528] focus-visible:outline-offset-[-2px]" aria-label="Document title" placeholder="Title (optional)" value={title} onChange={event => setTitle(event.target.value)}/>
              <textarea className="block min-h-[132px] w-full resize-y bg-transparent px-4 py-3 placeholder:text-[#593528] focus-visible:outline-offset-[-2px]" aria-label="Document text" placeholder="Paste the document text here" value={text} onChange={event => setText(event.target.value)}/>
            </div>
          </section>
          <div className="flex flex-wrap items-end justify-between gap-4 md:col-span-2">
            <label className="block text-sm font-semibold">Document type
              <select className="mt-1.5 block min-h-9 border-b border-[#9f7aab] bg-transparent py-2 pr-2 font-normal" value={type} onChange={event => setType(event.target.value)}>
                {types.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <button className="selene-button !rounded-full bg-[#ff735b] !px-5 text-[#2d1425] hover:bg-[#ff8e78]" disabled={pending || (!files.length && !text.trim())}>{pending ? 'Indexing documents…' : 'Index documents'}</button>
          </div>
        </fieldset>
        {error && <p className="report-error mt-4" role="alert">{error}</p>}
        {pending && <p role="status" className="mt-4 text-sm text-muted">Indexing text and extracting relationships…</p>}
      </form>
      {receipt && <section aria-labelledby="receipt-heading" className="mt-9 border-t border-[#c1a6cd] pt-5 text-[#381751]">
        <div className="flex flex-wrap items-start justify-between gap-5">
          <div>
            <h2 id="receipt-heading" className="section-title">Import result</h2>
            <p className="mt-1 text-sm text-muted" role="status">{receipt.message}</p>
          </div>
          <button className="study-link inline-flex items-center gap-2" disabled={!receipt.doc_ids.length} onClick={() => openAtlas({ ids: receipt.doc_ids })}>View imported graph<Icon name="diagonal"/></button>
        </div>
        <dl className="mt-4 flex flex-wrap gap-x-12 gap-y-4">{[
          ['Documents in batch', receipt.doc_ids.length], ['New chunks', receipt.chunks_indexed],
          ['Entities extracted', receipt.entities_extracted], ['Relationships extracted', receipt.edges_extracted],
        ].map(([label, value]) => <div key={label}><dt className="text-sm text-muted">{label}</dt><dd className="mt-1 text-xl font-semibold tabular-nums">{value}</dd></div>)}</dl>
      </section>}
    </div>
  </main>
}
