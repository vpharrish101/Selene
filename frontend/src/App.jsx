import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import Icon from './components/Icon'
import Workbench from './panels/Workbench'
import Atlas from './panels/Atlas'
import Ingest from './panels/Ingest'
import Diagnostics from './panels/Diagnostics'
import LibraryStats from './panels/LibraryStats'

const tabs = [
  ['ask', 'Ask'],
  ['atlas', 'Graph atlas'],
  ['ingest', 'Ingest'],
]

function readRoute() {
  const [path, query = ''] = location.hash.slice(1).split('?')
  const params = new URLSearchParams(query)
  const page = ['atlas', 'ingest', 'diagnostics'].includes(path) ? path : 'ask'
  return { page, ids: page === 'atlas' ? params.getAll('doc') : [], entity: page === 'atlas' ? params.get('entity') : null }
}

export default function App() {
  const [route, setRoute] = useState(readRoute)
  const [revision, setRevision] = useState(0)
  const [stats, setStats] = useState(false)
  const [menu, setMenu] = useState(false)
  const activeTransition = useRef(null)
  const sequence = useRef(0)
  const currentPage = useRef(route.page)
  const { page, ids, entity } = route

  const changeRoute = useCallback((next, animate) => {
    const visit = ++sequence.current
    activeTransition.current?.skipTransition()
    const previous = currentPage.current
    const atmospheric = (previous === 'ask' && next.page === 'atlas') || (previous === 'atlas' && next.page === 'ask')
    currentPage.current = next.page
    if (!animate || !atmospheric || !document.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setRoute(next)
      setMenu(false)
      return
    }

    document.documentElement.dataset.sweep = next.page === 'atlas' ? 'in' : 'out'
    const effect = document.startViewTransition(() => {
      if (sequence.current !== visit) return
      flushSync(() => {
        setRoute(next)
        setMenu(false)
      })
    })
    activeTransition.current = effect
    effect.finished.catch(() => {}).finally(() => {
      if (activeTransition.current === effect) {
        activeTransition.current = null
        delete document.documentElement.dataset.sweep
      }
    })
  }, [])

  useEffect(() => {
    function historyChanged() { changeRoute(readRoute(), true) }
    window.addEventListener('hashchange', historyChanged)
    return () => window.removeEventListener('hashchange', historyChanged)
  }, [changeRoute])

  useEffect(() => {
    window.scrollTo(0, 0)
  }, [page])

  function go(destination, options = {}) {
    const params = new URLSearchParams()
    options.ids?.forEach(id => params.append('doc', id))
    if (options.entity) params.set('entity', options.entity)
    const target = '#' + destination + (params.size ? '?' + params : '')
    if (target === location.hash) {
      setMenu(false)
      return
    }
    history.pushState(null, '', target)
    changeRoute(readRoute(), true)
  }

  function link(event, destination) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    go(destination)
  }

  const atlasKey = JSON.stringify([ids, entity])
  const onIndexed = () => setRevision(value => value + 1)
  return <>
    <header className="selene-header" data-page={page}>
      <div className="workspace flex h-full items-center">
        <a href="#ask" onClick={event => link(event, 'ask')} className="mr-5 border-r border-white/25 pr-5 text-lg font-semibold leading-6 tracking-tight">Selene</a>
        <nav className="flex h-full items-center gap-1" aria-label="Main navigation">
          {tabs.map(([id, title]) => <a href={`#${id}`} className="nav-link" aria-current={page === id ? 'page' : undefined} key={id} onClick={event => link(event, id)}>{title}</a>)}
        </nav>
        <div className="relative ml-auto flex items-center gap-1">
          <button className="selene-button text-current hover:bg-current/10" aria-label="Library stats" onClick={() => { setStats(true); setMenu(false) }}><Icon name="stats"/><span className="hidden sm:inline">Library stats</span></button>
          <button className="selene-button !px-2.5 text-current hover:bg-current/10" aria-label="More tools" aria-expanded={menu} onClick={() => setMenu(value => !value)}><Icon name="more"/></button>
          {menu && <div className="absolute right-0 top-10 rounded border border-white/30 bg-black p-1 text-white">
            <a className="selene-button hover:bg-white/10" href="#diagnostics" onClick={event => link(event, 'diagnostics')}><Icon name="code"/>Diagnostics</a>
          </div>}
        </div>
      </div>
    </header>
    <div hidden={page !== 'ask'}><Workbench visible={page === 'ask'} openIngest={() => go('ingest')} openAtlas={options => go('atlas', options)}/></div>
    <div hidden={page !== 'atlas'}><Atlas key={atlasKey} visible={page === 'atlas'} ids={ids} startEntity={entity} revision={revision} openIngest={() => go('ingest')} showLibrary={() => go('atlas')}/></div>
    <div hidden={page !== 'ingest'}><Ingest onIndexed={onIndexed} openAtlas={options => go('atlas', options)}/></div>
    {page === 'diagnostics' && <Diagnostics onIndexed={onIndexed}/>}
    {stats && <LibraryStats revision={revision} close={() => setStats(false)}/>}
  </>
}
