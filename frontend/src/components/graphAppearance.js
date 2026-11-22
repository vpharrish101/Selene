const marks = {
  project: { color: '#e5f377', shape: 'circle' },
  topic: { color: '#82afff', shape: 'diamond' },
  task: { color: '#ffc182', shape: 'square' },
  document: { color: '#cbb0ff', shape: 'ring' },
  person: { color: '#ff88b7', shape: 'circle' },
  organization: { color: '#7fe0be', shape: 'diamond' },
  meeting: { color: '#7ee6f1', shape: 'square' },
  email: { color: '#9dc5ff', shape: 'ring' },
  deadline: { color: '#ff967c', shape: 'diamond' },
  ticket: { color: '#f9dc8b', shape: 'square' },
  unknown: { color: '#c5cdd5', shape: 'circle' },
}

export const lime = '#e5f377'
export const graphMark = type => marks[type?.toLowerCase()] || marks.unknown
export const graphLabel = value => (value || 'unknown').replaceAll('_', ' ')
export const motionTime = milliseconds => matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : milliseconds
export const endpointId = node => typeof node === 'object' ? node.id : node
export const nodeRadius = node => 3.4 + Math.min(7.6, Math.sqrt(Math.max(0, node.degree - 1)) * 2.15)

export function prepareGraph(data) {
  const neighbors = new Map(data.nodes.map(node => [node.id, new Set()]))
  const links = data.links.filter(link => neighbors.has(link.source) && neighbors.has(link.target)).map(link => {
    neighbors.get(link.source).add(link.target)
    neighbors.get(link.target).add(link.source)
    return { ...link }
  })
  const nodes = data.nodes.map((node, index) => {
    const angle = index * 2.399963
    const radius = Math.sqrt(index + 1) * 17
    return { ...node, degree: neighbors.get(node.id).size, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius }
  })
  const hubs = new Set([...nodes].sort((a, b) => b.degree - a.degree).slice(0, 4).filter(node => node.degree >= 2).map(node => node.id))
  for (const node of nodes) node.hub = hubs.has(node.id)
  return { nodes, links, neighbors, index: new Map(nodes.map(node => [node.id, node])) }
}

export function graphNeighborhood(neighbors, id, depth) {
  const found = new Set(id ? [id] : [])
  let frontier = found
  for (let hop = 0; hop < depth; hop++) {
    const next = new Set()
    for (const node of frontier) {
      for (const neighbor of neighbors.get(node) || []) if (!found.has(neighbor)) next.add(neighbor)
    }
    next.forEach(node => found.add(node))
    frontier = next
  }
  return found
}

export function paintEntity(ctx, node, scale, active) {
  const radius = nodeRadius(node) / scale
  const { color, shape } = graphMark(node.type)
  ctx.save()
  ctx.translate(node.x, node.y)

  if (node.hub || active) {
    ctx.fillStyle = `${color}19`
    ctx.beginPath()
    ctx.arc(0, 0, radius + 5 / scale, 0, 2 * Math.PI)
    ctx.fill()
  }

  ctx.beginPath()
  if (shape === 'square') {
    const side = radius * .83
    ctx.roundRect(-side, -side, 2 * side, 2 * side, radius * .25)
  } else if (shape === 'diamond') {
    ctx.moveTo(0, -radius)
    ctx.lineTo(radius, 0)
    ctx.lineTo(0, radius)
    ctx.lineTo(-radius, 0)
    ctx.closePath()
  } else ctx.arc(0, 0, radius, 0, 2 * Math.PI)
  ctx.fillStyle = shape === 'ring' ? '#170f1c' : `${color}52`
  ctx.fill()
  ctx.strokeStyle = `${color}${active || node.hub ? 'f0' : 'b5'}`
  ctx.lineWidth = (active || node.hub ? 1.18 : .9) / scale
  ctx.stroke()

  ctx.fillStyle = color
  ctx.shadowColor = color
  ctx.shadowBlur = active || node.hub ? 8 : 3
  ctx.beginPath()
  ctx.arc(0, 0, radius * (shape === 'ring' ? .23 : .42), 0, 2 * Math.PI)
  ctx.fill()
  ctx.shadowBlur = 0

  if (active) {
    ctx.strokeStyle = lime
    ctx.lineWidth = .95 / scale
    ctx.beginPath()
    ctx.arc(0, 0, radius + 4 / scale, 0, 2 * Math.PI)
    ctx.stroke()
  }
  ctx.restore()
  return radius
}
