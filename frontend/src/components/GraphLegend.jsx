import { graphLabel, graphMark } from './graphAppearance'

export default function GraphLegend({ nodes, className = '' }) {
  const types = [...new Set(nodes.map(node => node.type || 'unknown'))].sort()
  return <div aria-label="Entity types and size" className={`graph-legend ${className}`}>
    {types.map(type => {
      const { color, shape } = graphMark(type)
      return <span className="inline-flex items-center gap-1.5" key={type}>
        <i aria-hidden="true" className={`graph-key graph-key-${shape}`} style={{ '--node-color': color }}/>
        <span className="capitalize">{graphLabel(type)}</span>
      </span>
    })}
    <span>Size by connections</span>
  </div>
}
