import { useEffect, useRef } from 'react'
import ForceGraph from 'force-graph'
import { endpointId, graphNeighborhood, lime, motionTime, nodeRadius, paintEntity } from './graphAppearance'

const emptyPath = new Set()
const ignore = () => {}

export default function GraphCanvas({
  data, visible, selected, hovered, depth = 1, matchIds, pathIds = emptyPath,
  selectedEdge, onHover, onPick, onEdgePick = ignore, onFit, labelAll = false,
}) {
  const container = useRef(null)
  const graph = useRef(null)
  const stroke = useRef(null)

  useEffect(() => {
    const element = container.current
    let dragging = false
    const instance = new ForceGraph(element)
      .backgroundColor('rgba(0,0,0,0)')
      .nodeId('id')
      .nodeLabel(() => '')
      .nodePointerAreaPaint((node, color, ctx, scale) => {
        ctx.fillStyle = color
        ctx.beginPath()
        ctx.arc(node.x, node.y, (nodeRadius(node) + 6) / scale, 0, 2 * Math.PI)
        ctx.fill()
      })
      .linkCurvature(link => link.type === 'RELATED_TO' ? .14 : .06)
      .linkDirectionalArrowRelPos(.94)
      .d3AlphaDecay(.033)
      .d3AlphaMin(.012)
      .d3VelocityDecay(.35)
      .warmupTicks(motionTime(1) ? 60 : 150)
      .cooldownTicks(motionTime(128))
      .onNodeHover(node => onHover(node?.id || null))
      .onNodeClick(node => onPick(node.id))
      .onBackgroundClick(() => onPick(null))
      .onLinkClick(edge => onEdgePick(edge))
      .onNodeDrag(() => {
        if (!dragging && motionTime(1)) instance.d3ReheatSimulation()
        dragging = true
      })
      .onNodeDragEnd(() => { dragging = false })

    instance.d3Force('charge').strength(-175)
    instance.d3Force('link').distance(81)
    graph.current = instance
    function sizeGraph() {
      if (element.clientWidth && element.clientHeight) instance.width(element.clientWidth).height(element.clientHeight)
    }
    sizeGraph()
    const resize = new ResizeObserver(sizeGraph)
    resize.observe(element)
    onFit(() => instance.zoomToFit(motionTime(250), labelAll ? 72 : 75))
    return () => {
      resize.disconnect()
      instance._destructor()
      element.replaceChildren()
      graph.current = null
      onFit(null)
    }
  }, [labelAll, onEdgePick, onFit, onHover, onPick])

  useEffect(() => {
    const instance = graph.current
    let started = false
    let settled = false
    const padding = labelAll ? 72 : 75
    instance?.onEngineTick(() => {
      if (started || !container.current?.clientWidth) return
      started = true
      instance.zoomToFit(0, padding)
    })
    instance?.onEngineStop(() => {
      if (settled || !container.current?.clientWidth) return
      settled = true
      instance.zoomToFit(started ? motionTime(220) : 0, padding)
    })
    instance?.graphData({ nodes: data.nodes, links: data.links })
  }, [data, labelAll, onEdgePick, onFit, onHover, onPick])

  useEffect(() => {
    if (visible) graph.current?.resumeAnimation()
    else graph.current?.pauseAnimation()
  }, [visible, data, labelAll, onEdgePick, onFit, onHover, onPick])

  useEffect(() => {
    const instance = graph.current
    if (!instance) return
    const focus = hovered || selected
    const neighbors = graphNeighborhood(data.neighbors, focus, hovered ? 1 : depth)
    const endpoints = new Set(selectedEdge ? [endpointId(selectedEdge.source), endpointId(selectedEdge.target)] : [])
    const chosen = edge => selectedEdge && edge.edge_id === selectedEdge.edge_id
    function brightEdge(edge) {
      const source = endpointId(edge.source)
      const target = endpointId(edge.target)
      if (pathIds.size) return pathIds.has(JSON.stringify([source, target]))
      return chosen(edge) || Boolean(focus && neighbors.has(source) && neighbors.has(target))
    }
    instance
      .linkColor(edge => brightEdge(edge) ? (pathIds.size || chosen(edge) ? lime : '#9eb8ff') : (focus || selectedEdge || pathIds.size ? '#45526a70' : '#64718b9e'))
      .linkWidth(edge => brightEdge(edge) ? 1.9 : .65)
      .linkDirectionalArrowLength(edge => brightEdge(edge) ? 4.5 : 0)
      .linkCanvasObjectMode(() => 'after')
      .linkCanvasObject((edge, ctx, scale) => {
        if (!chosen(edge) || !edge.reference) return
        const x = (edge.source.x + edge.target.x) / 2
        const y = (edge.source.y + edge.target.y) / 2 - 9 / scale
        ctx.save()
        ctx.fillStyle = lime
        ctx.beginPath()
        ctx.arc(x, y, 9 / scale, 0, 2 * Math.PI)
        ctx.fill()
        ctx.fillStyle = '#1f2712'
        ctx.font = `600 ${11 / scale}px "Source Sans 3", sans-serif`
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.fillText(edge.reference, x, y)
        ctx.restore()
      })
      .nodeCanvasObject((node, ctx, scale) => {
        const active = node.id === selected || node.id === hovered || endpoints.has(node.id)
        const related = focus && neighbors.has(node.id)
        const matches = !matchIds || matchIds.has(node.id)
        const dim = !matches || (focus && !related && !active)
        ctx.save()
        ctx.globalAlpha = dim ? .26 : 1
        const radius = paintEntity(ctx, node, scale, active)
        if (!dim && (labelAll || active || related || node.hub || scale > 2 || Boolean(matchIds))) {
          ctx.font = `${active ? '600 ' : ''}${(active ? 14 : 12) / scale}px "Source Sans 3", sans-serif`
          ctx.textAlign = 'center'
          ctx.textBaseline = 'top'
          ctx.strokeStyle = '#000'
          ctx.lineWidth = 3.4 / scale
          ctx.lineJoin = 'round'
          const y = node.y + radius + (active ? 8 : 5) / scale
          ctx.strokeText(node.name, node.x, y)
          ctx.fillStyle = active ? lime : '#fff'
          ctx.fillText(node.name, node.x, y)
        }
        ctx.restore()
      })
    stroke.current = instance
  }, [data, hovered, selected, depth, matchIds, pathIds, selectedEdge, labelAll, onEdgePick, onFit, onHover, onPick])

  useEffect(() => {
    const instance = stroke.current
    const node = selected && data.index.get(selected)
    if (!visible || !instance || !node || !Number.isFinite(node.x)) return
    // A selection remains where it was clicked. Pan only if it is outside the visible canvas.
    const point = instance.graph2ScreenCoords(node.x, node.y)
    if (point.x < 0 || point.y < 0 || point.x > instance.width() || point.y > instance.height()) {
      instance.centerAt(node.x, node.y, motionTime(220))
    }
  }, [data, selected, visible, labelAll, onEdgePick, onFit, onHover, onPick])

  return <div ref={container} className="graph-simulation absolute inset-0" data-graph-canvas/>
}
