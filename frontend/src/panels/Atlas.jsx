import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import GraphCanvas from '../components/GraphCanvas'
import GraphLegend from '../components/GraphLegend'
import { endpointId as endpoint, graphLabel as label, prepareGraph } from '../components/graphAppearance'
import Icon from '../components/Icon'
import AtlasField from '../components/AtlasField'
import { callApi } from '../hooks/useSelene'
import { useResource } from '../hooks/useResource'

export default function Atlas({ visible, ids, startEntity, revision, openIngest, showLibrary }) {
  const stage = useRef(null)
  const fit = useRef(null)
  const searchRef = useRef(null)
  const [search, setSearch] = useState(startEntity || '')
  const [filter, setFilter] = useState('')
  const [selected, setSelected] = useState(null)
  const [hovered, setHovered] = useState(null)
  const [depth, setDepth] = useState(1)
  const [trace, setTrace] = useState(false)
  const [origin, setOrigin] = useState(null)
  const [routeResult, setRouteResult] = useState(null)
  const [pathError, setPathError] = useState('')
  const [routing, setRouting] = useState(false)
  const [loadingAttempt, setLoadingAttempt] = useState(0)
  const pathRequest = useRef(null)
  const latestInteraction = useRef(null)
  const scope = ids?.length ? '?' + new URLSearchParams(ids.map(id => ['doc_id', id])) : ''
  const { data: payload, error, loading } = useResource(`/graph/data${scope}`, `${revision}:${loadingAttempt}`)
  const data = useMemo(() => payload ? prepareGraph(payload) : null, [payload])
  const nodes = data?.nodes
  const types = useMemo(() => [...new Set(nodes?.map(node => node.type) || [])].sort(), [nodes])
  const matches = useMemo(() => nodes?.filter(node => (!filter || node.type === filter) && (!search.trim() || node.name.toLowerCase().includes(search.trim().toLowerCase()))) || [], [nodes, filter, search])
  const matchIds = useMemo(() => filter || search.trim() ? new Set(matches.map(node => node.id)) : null, [matches, filter, search])
  const pathIds = useMemo(() => {
    const keys = new Map(nodes?.map(node => [node.name, node.id]) || [])
    const steps = routeResult?.path || []
    return new Set(steps.slice(1).map((name, i) => JSON.stringify([keys.get(steps[i]), keys.get(name)])))
  }, [routeResult, nodes])

  const active = data?.index.get(selected)
  const connections = active ? data.links.filter(link => endpoint(link.source) === active.id || endpoint(link.target) === active.id) : []
  const menu = Boolean(search.trim() && matches.length)
  const setFit = useCallback(callback => { fit.current = callback }, [])
  const pick = useCallback(id => latestInteraction.current?.(id), [])

  useEffect(() => {
    latestInteraction.current = async id => {
      setSelected(id)
      if (!trace || !id || !data) return
      if (!origin || routeResult) {
        setOrigin(id)
        setRouteResult(null)
        setPathError('')
        return
      }
      if (origin === id || pathRequest.current) return
      const abort = new AbortController()
      pathRequest.current = abort
      setRouting(true)
      setPathError('')
      try {
        let path
        if (ids?.length) {
          const queue = [[origin]]
          const seen = new Set([origin])
          for (const nodes of queue) {
            const tail = nodes.at(-1)
            if (tail === id) { path = { exists: true, path: nodes.map(item => data.index.get(item).name) }; break }
            for (const edge of data.links) {
              const source = endpoint(edge.source), target = endpoint(edge.target)
              if (source === tail && !seen.has(target)) { seen.add(target); queue.push([...nodes, target]) }
            }
          }
          path ??= { exists: false, path: [] }
        } else {
          path = await callApi('/graph/path', 'GET', null, { source: data.index.get(origin).name, target: data.index.get(id).name }, abort.signal)
        }
        if (!abort.signal.aborted) setRouteResult(path)
      } catch (failure) {
        if (!abort.signal.aborted) setPathError(failure.message)
      } finally {
        if (pathRequest.current === abort) {
          pathRequest.current = null
          setRouting(false)
        }
      }
    }
  }, [trace, data, origin, ids, routeResult])

  useEffect(() => {
    if (!visible) return
    function keydown(event) {
      if (document.querySelector('dialog[open]')) return
      if (event.key === '/' && !event.target.closest('input,textarea,select')) {
        event.preventDefault()
        searchRef.current?.focus()
      }
      if (event.key === 'Escape') {
        if (search) setSearch('')
        else setSelected(null)
      }
    }
    document.addEventListener('keydown', keydown)
    return () => document.removeEventListener('keydown', keydown)
  }, [visible, search])

  useEffect(() => () => pathRequest.current?.abort(), [])

  function setPathMode(value) {
    pathRequest.current?.abort()
    pathRequest.current = null
    setRouting(false)
    setTrace(value)
    setOrigin(null)
    setRouteResult(null)
    setPathError('')
  }

  return <main className="workspace-page selene-study relative flex flex-col overflow-hidden bg-black text-white">
    <div className="workspace flex flex-1 flex-col pb-5 pt-5">
      <header className="relative z-20 flex flex-wrap items-center justify-between gap-4 border-b border-white/35 pb-4">
        <div>
          <h1 className="study-title">Graph atlas</h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-4 text-white/80">
            {ids?.length > 0 && <>
              <span>{`Import graph · ${ids.length} ${ids.length === 1 ? 'document' : 'documents'}`}</span>
              <button onClick={showLibrary} className="text-lime hover:underline">Show whole library</button>
            </>}
            {data && <span className="tabular-nums">{data.nodes.length} entities · {data.links.length} relationships</span>}
          </div>
        </div>
        <div className="flex max-w-full flex-wrap items-center gap-2.5">
          <div className="relative w-[245px]">
            <label className="flex min-h-9 items-center gap-2 rounded-[4px] border border-white/40 bg-black px-3 focus-within:border-lime">
              <Icon name="search" className="h-4 w-4 text-lime"/>
              <input ref={searchRef} type="search" aria-label="Find an entity" className="min-w-0 flex-1 bg-transparent text-sm placeholder:text-white/65 focus-visible:outline-none" placeholder="Find an entity" value={search} onChange={event => setSearch(event.target.value)} onKeyDown={event => {
                if (event.key === 'Enter' && matches.length) { event.preventDefault(); pick(matches[0].id); setSearch('') }
              }}/>
              <kbd aria-hidden="true" className="text-xs text-white/70">/</kbd>
            </label>
            {menu && <ul className="absolute z-20 mt-1 max-h-48 w-full overflow-auto border border-white/35 bg-black text-sm">
              {matches.slice(0, 12).map(node => <li key={node.id}><button className="w-full px-3 py-2 text-left hover:bg-white/10 hover:text-lime" onClick={() => { pick(node.id); setSearch('') }}>{node.name}</button></li>)}
            </ul>}
            {search.trim() && !matches.length && !loading && <p className="absolute left-0 top-full mt-1 w-full border border-white/35 bg-black p-2 text-xs" role="status">No matching entities.</p>}
          </div>
          {types.length > 1 && <select className="h-9 rounded-[4px] border border-white/40 bg-black px-2.5 text-sm text-white" value={filter} onChange={event => setFilter(event.target.value)} aria-label="Filter by entity type">
            <option value="">All types</option>{types.map(type => <option key={type} value={type}>{label(type)}</option>)}
          </select>}
          <button className={`${trace ? 'button-dark !border-lime !text-lime' : 'button-lime'} w-36 whitespace-nowrap`} aria-pressed={trace} onClick={() => setPathMode(!trace)} disabled={!data?.links.length}><Icon name="route"/>{trace ? 'Exit trace' : 'Trace path'}</button>
        </div>
      </header>
      <section className="atlas-stage relative min-h-[475px] flex-1 overflow-hidden" ref={stage} aria-label="Interactive knowledge graph">
        <AtlasField stage={stage}/>
        {trace && <aside className="absolute left-0 top-3 z-10 max-w-[250px] space-y-2 border-l border-lime bg-black px-4 py-2 text-sm" aria-live="polite" aria-label="Path trace">
          {routing ? <p>Finding a path…</p> : routeResult ? (routeResult.exists ?
            <ol className="space-y-1 border-l border-lime pl-3">{routeResult.path.map((node, i) => <li key={i} className="text-lime">{node}</li>)}</ol> :
            <p>No directed path between those entities.</p>) :
            <p>{origin ? `From ${data?.index.get(origin)?.name}. Select a destination.` : 'Select a starting entity.'}</p>}
          {pathError && <p role="alert" className="text-coral">{pathError}</p>}
          {origin && <button onClick={() => setPathMode(true)} className="text-xs font-semibold text-lime hover:underline">Clear path</button>}
        </aside>}
        {loading && <p className="absolute left-0 top-5 text-sm text-white/80" role="status">Loading the graph…</p>}
        {error && <div className="absolute left-0 top-5 z-10 space-y-3" role="alert"><p>{error}</p><button className="button-dark" onClick={() => setLoadingAttempt(value => value + 1)}>Retry graph</button></div>}
        {data?.nodes.length === 0 && <div className="absolute inset-x-0 top-[42%] z-10 mx-auto w-fit max-w-[290px] bg-black px-5 py-4 text-center">
          <h2 className="text-xl font-semibold">{ids?.length ? 'No entities in this import' : 'The library graph is empty'}</h2>
          {!ids?.length && <button className="mt-3 inline-flex items-center gap-2 border-b border-lime pb-1 text-sm font-semibold text-lime" onClick={openIngest}>Ingest documents<Icon name="arrow"/></button>}
        </div>}
        {data?.nodes.length > 0 && <GraphCanvas data={data} visible={visible} selected={selected} hovered={hovered} depth={depth} matchIds={matchIds} pathIds={pathIds} onHover={setHovered} onPick={pick} onFit={setFit}/>}
        {active && !trace && <aside aria-label="Entity inspector" className="absolute right-0 top-2 z-10 max-h-[85%] w-[258px] overflow-auto border-l-2 border-lime bg-[#0b0b0e] p-4">
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs font-semibold capitalize text-lime">{label(active.type)}</p>
            <button aria-label="Close entity inspector" className="p-1 text-white hover:text-lime" onClick={() => setSelected(null)}><Icon name="close"/></button>
          </div>
          <h2 className="mt-1 break-words text-2xl font-semibold leading-tight">{active.name}</h2>
          <div className="my-3 flex items-center justify-between gap-3 border-y border-white/25 py-2 text-xs"><span>Neighborhood</span>
            <div className="flex gap-1">{[1, 2].map(count => <button key={count} className={`rounded px-2 py-1 ${depth === count ? 'bg-lime font-semibold text-black' : 'hover:text-lime'}`} aria-pressed={depth === count} onClick={() => setDepth(count)}>{count} {count === 1 ? 'hop' : 'hops'}</button>)}</div>
          </div>
          {!connections.length && <p className="text-xs text-white/75">No direct relationships.</p>}
          <ul className="divide-y divide-white/20">{connections.map((link, i) => {
            const incoming = endpoint(link.target) === active.id
            const other = data.index.get(incoming ? endpoint(link.source) : endpoint(link.target))
            return <li key={link.edge_id || i}><button className="w-full py-2 text-left text-sm hover:text-lime" onClick={() => pick(other.id)}>{other.name}<small className="block capitalize text-white/65">{label(link.type)}{incoming ? ' · incoming' : ''}</small></button></li>
          })}</ul>
        </aside>}
        {data?.nodes.length > 0 && <GraphLegend nodes={data.nodes} className="absolute bottom-3 left-0 z-10 max-w-[calc(100%-110px)]"/>}
        {data?.nodes.length > 0 && <button className="button-dark absolute bottom-1 right-0 z-10" onClick={() => fit.current?.()}><Icon name="fit"/>Fit graph</button>}
      </section>
    </div>
  </main>
}
