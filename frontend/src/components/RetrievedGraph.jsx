import { useCallback, useMemo, useRef, useState } from 'react'
import GraphCanvas from './GraphCanvas'
import GraphLegend from './GraphLegend'
import Icon from './Icon'
import { endpointId, graphLabel } from './graphAppearance'
import { evidenceGraph, evidenceTitle } from './queryEvidence'

export default function RetrievedGraph({ evidence, reference, selectedNode, onReference, onNode, onSource, openAtlas, visible }) {
  const { data, refs, components, first } = useMemo(() => evidenceGraph(evidence), [evidence])
  const fit = useRef(null)
  const [hovered, setHovered] = useState(null)
  const setFit = useCallback(callback => { fit.current = callback }, [])
  const pickEdge = useCallback(edge => onReference(edge.reference), [onReference])
  const selected = refs.get(reference ?? first) || refs.get(first)
  const edge = selected?.edge
  const source = edge && data.index.get(endpointId(edge.source))
  const target = edge && data.index.get(endpointId(edge.target))
  const node = data.index.get(selectedNode || selected?.node)
  const excerpt = !node && edge && evidence.find(item => item.source_type !== 'graph' && edge.chunks.includes(item.source_id))
  const graphItem = edge && evidence.find(item => item.reference === edge.reference)
  const entity = node || source

  if (!data.nodes.length) return <>
    <p className="mt-7 text-sm text-[#aab6bf]">This answer did not retrieve graph evidence.</p>
    {evidence.filter(item => item.source_type === 'graph').map(item =>
      <p key={item.reference} className="mt-3 break-words text-sm text-[#c6d0d8]">{item.content}</p>)}
  </>

  return <>
    <p className="mt-2 text-sm text-[#aab6bf]">{components} connected {components === 1 ? 'component' : 'components'}</p>
    <div className="retrieved-plot relative" aria-label="Retrieved relationships">
      <GraphCanvas data={data} visible={visible} selected={node?.id} hovered={hovered} selectedEdge={!node ? edge : null}
        onHover={setHovered} onPick={onNode} onEdgePick={pickEdge} onFit={setFit} labelAll={data.nodes.length <= 12}/>
      <button className="button-dark absolute bottom-1 right-0 z-10" onClick={() => fit.current?.()}><Icon name="fit"/>Fit graph</button>
    </div>
    <div className="retrieved-readout" aria-live="polite">
      {node ? <>
        <p className="text-sm capitalize text-lime">{graphLabel(node.type)}</p>
        <h3 className="text-lg font-semibold">{node.name}</h3>
        <p className="text-sm text-[#c6d0d8]">{node.degree} {node.degree === 1 ? 'connection' : 'connections'} in this answer</p>
      </> : edge && <>
        <p className="flex items-center gap-2 text-sm capitalize text-lime"><span className="answer-reference is-current">{edge.reference}</span>{graphLabel(edge.type).toLowerCase()}</p>
        <h3 className="mt-1 break-words text-lg font-semibold">{source?.name} → {target?.name}</h3>
        <p className="mt-1 whitespace-pre-wrap break-words text-sm text-[#c6d0d8]">{(excerpt?.content || graphItem?.content)?.slice(0, 500)}</p>
        {excerpt && <button onClick={() => onSource(excerpt.reference)} className="mt-2 text-left text-sm font-semibold text-[#e1ebf2] underline underline-offset-4 hover:text-lime">{evidenceTitle(excerpt)} [{excerpt.reference}]</button>}
      </>}
      {entity && <button onClick={() => openAtlas({ entity: entity.name })} className="mt-2 flex items-center gap-1.5 text-left text-sm font-semibold text-lime hover:underline">Find {entity.name} in Atlas<Icon name="diagonal" className="h-3.5 w-3.5"/></button>}
    </div>
    <div className="my-3 flex flex-wrap justify-between gap-2 text-sm text-[#aab6bf]">
      <span>{data.nodes.length} entities · {data.links.length} {data.links.length === 1 ? 'relationship' : 'relationships'}</span>
      <span>Drag a node or select a link.</span>
    </div>
    <GraphLegend nodes={data.nodes}/>
    <details className="mt-3 border-t border-white/20 pt-2 text-sm">
      <summary className="cursor-pointer text-[#c6d0d8]">Browse graph evidence</summary>
      <ul className="mt-1 divide-y divide-white/15">
        {evidence.filter(item => refs.has(item.reference)).map(item => <li key={item.reference}>
          <button className="flex w-full items-start gap-2 py-2 text-left hover:text-lime" onClick={() => onReference(item.reference)}>
            <span className="answer-reference">{item.reference}</span><span className="break-words">{item.content}</span>
          </button>
        </li>)}
      </ul>
    </details>
  </>
}
