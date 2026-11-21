import { useEffect, useRef, useState } from 'react'
import Icon from '../components/Icon'
import { useResource } from '../hooks/useResource'

export default function LibraryStats({ revision, close }) {
  const dialog = useRef(null)
  const [attempt, retry] = useState(0)
  const { data, error, loading } = useResource('/stats', `${revision}:${attempt}`)
  useEffect(() => {
    if (!dialog.current.open) dialog.current.showModal()
  }, [])

  return <dialog ref={dialog} aria-labelledby="stats-heading" className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-dvh w-[min(440px,100%)] max-w-full bg-surface p-0 text-ink backdrop:bg-black/60" onCancel={event => { event.preventDefault(); close() }}>
    <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-3">
      <h2 id="stats-heading" className="text-xl font-semibold">Library stats</h2>
      <button className="button-paper !px-3" onClick={close} aria-label="Close library stats"><Icon name="close"/></button>
    </div>
    <div className="p-5">
      {loading && <p role="status">Loading library stats…</p>}
      {error && <><p className="report-error" role="alert">{error}</p><button className="button-paper mt-3" onClick={() => retry(value => value + 1)}>Try again</button></>}
      {data && <>
        <dl className="divide-y divide-line border-y border-line">{[
          ['Documents', data.total_documents], ['Indexed chunks', data.total_chunks], ['Entities', data.total_nodes], ['Relationships', data.total_edges],
        ].map(([name, value]) => <div key={name} className="flex items-center justify-between gap-4 py-2.5 text-sm"><dt>{name}</dt><dd className="font-semibold tabular-nums">{value.toLocaleString()}</dd></div>)}</dl>
        {[
          ['Documents by type', data.doc_type_counts],
          ['Entities by type', data.node_type_counts],
        ].map(([title, counts]) => <section key={title} className="mt-6">
          <h3 className="section-title">{title}</h3>
          <ul className="mt-2 divide-y divide-line">
            {Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([name, value]) => <li key={name} className="flex justify-between py-2 text-sm capitalize"><span>{name.replaceAll('_', ' ')}</span><strong>{value}</strong></li>)}
          </ul>
          {!Object.keys(counts).length && <p className="text-sm text-muted">No entries yet.</p>}
        </section>)}
      </>}
    </div>
  </dialog>
}
