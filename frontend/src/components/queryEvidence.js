import { prepareGraph } from './graphAppearance'

export function queryEvidence(response) {
  const items = response.evidence?.length ? response.evidence : response.citations || []
  return items.map((item, index) => ({
    ...item,
    reference: response.evidence?.length ? index + 1 : item.reference ?? index + 1,
    content: item.content ?? item.content_preview ?? '',
  }))
}

export function evidenceTitle(item) {
  return item.metadata?.title || item.metadata?.source_path || item.metadata?.entity ||
    (item.source_type === 'graph' ? 'Graph evidence' : 'Document excerpt')
}

const named = name => ({ id: name.trim().toLowerCase(), name: name.trim() })

export function evidenceGraph(evidence) {
  const nodes = new Map()
  const edgeIndex = new Map()
  const refs = new Map()

  function addNode(entity) {
    const id = entity.id || named(entity.name).id
    const previous = nodes.get(id)
    nodes.set(id, {
      id,
      name: entity.name,
      type: (entity.type || previous?.type || 'unknown').toLowerCase(),
    })
    return id
  }

  for (const item of evidence) {
    if (item.source_type !== 'graph') continue
    const meta = item.metadata || {}
    if (meta.entity) {
      refs.set(item.reference, { node: addNode({ ...named(meta.entity), id: item.source_id || named(meta.entity).id, type: meta.node_type }) })
      continue
    }
    const legacy = item.content.match(/^(.+?) --\[([^\]]+)\]--> (.+)$/s)
    for (const step of meta.path || [meta]) {
      const source = step.source_entity || (legacy && named(legacy[1]))
      const target = step.target_entity || (legacy && named(legacy[3]))
      if (!source?.name || !target?.name) continue
      const edgeId = step.edge_id || item.source_id || String(item.reference)
      if (!edgeIndex.has(edgeId)) {
        edgeIndex.set(edgeId, {
          edge_id: edgeId, source: addNode(source), target: addNode(target),
          type: step.edge_type || legacy?.[2] || 'RELATED_TO',
          reference: item.reference, chunks: step.source_chunk_ids || [],
        })
      }
      if (!refs.has(item.reference)) refs.set(item.reference, { edge: { ...edgeIndex.get(edgeId), reference: item.reference } })
    }
  }

  const links = [...edgeIndex.values()]
  const data = prepareGraph({ nodes: [...nodes.values()], links })
  const seen = new Set()
  let components = 0
  for (const id of nodes.keys()) {
    if (seen.has(id)) continue
    components++
    const queue = [id]
    seen.add(id)
    for (const member of queue) for (const next of data.neighbors.get(member)) {
      if (seen.has(next)) continue
      seen.add(next)
      queue.push(next)
    }
  }
  return { data, refs, components, first: links[0]?.reference ?? refs.keys().next().value }
}
