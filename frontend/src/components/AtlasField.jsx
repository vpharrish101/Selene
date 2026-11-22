import { useEffect, useRef } from 'react'

function attachAtlasField(stage, canvas) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)")
  const ctx=canvas.getContext("2d")
  let stars=[], width=0, height=0, scale=1, radius=460
  let target=null, center=null, speedX=0, speedY=0, light=0, frame=0
  const random = n => {
    const f=Math.sin(n*37.351+5.62)*43157.23
    return f-Math.floor(f)
  }
  const smooth = x => {
    const t=Math.max(0,Math.min(1,x))
    return t*t*(3-2*t)
  }

  function prepare() {
    width=stage.clientWidth; height=stage.clientHeight
    if (!width || !height) {
      target=null; center=null; light=0
      return
    }
    scale=Math.min(2,devicePixelRatio||1)
    canvas.width=Math.round(width*scale)
    canvas.height=Math.round(height*scale)
    radius=Math.min(650,Math.max(360,Math.hypot(width,height)*.38))
    stars=[]
    let n=0
    for (let y=12;y<height;y+=54) for (let x=12;x<width;x+=54) {
      n++
      stars.push({ x:x+(random(n*3)-.5)*46, y:y+(random(n*3+1)-.5)*46,
        brightness:random(n*3+2), u:0, v:0, du:0, dv:0 })
    }
    schedule()
  }

  function render() {
    frame=0
    if (!width || !height) return
    const active=Boolean(target && !motion.matches)
    light+=((active?1:0)-light)*.14
    if (light<.006) light=0
    if (light>.995) light=1
    if (active) {
      center ||= {...target}
      speedX=speedX*.74+(target.x-center.x)*.26
      speedY=speedY*.74+(target.y-center.y)*.26
      center.x+=(target.x-center.x)*.19
      center.y+=(target.y-center.y)*.19
    } else { speedX*=.8; speedY*=.8; }

    ctx.setTransform(scale,0,0,scale,0,0)
    ctx.clearRect(0,0,width,height)
    let settling=false
    for (const p of stars) {
      const dx=center?p.x-center.x:width, dy=center?p.y-center.y:height
      const distance=Math.hypot(dx,dy)||.1
      const nx=dx/distance, ny=dy/distance
      const region=1-smooth(distance/radius)
      const push=19*region*smooth(distance/70)*light
      const wishX=nx*push+region*speedX*.13*light
      const wishY=ny*push+region*speedY*.13*light
      p.du=(p.du+(wishX-p.u)*.12)*.78
      p.dv=(p.dv+(wishY-p.v)*.12)*.78
      p.u+=p.du; p.v+=p.dv
      if (!light && Math.abs(p.u)+Math.abs(p.v)+Math.abs(p.du)+Math.abs(p.dv)<.075) p.u=p.v=p.du=p.dv=0
      else if (Math.abs(wishX-p.u)+Math.abs(wishY-p.v)+Math.abs(p.du)+Math.abs(p.dv)>.075) settling=true

      const luminous=(.16+p.brightness*.25)*region*light
      const base=.025+p.brightness*.10
      const x=p.x+p.u, y=p.y+p.v
      ctx.globalAlpha=base+luminous
      ctx.fillStyle=p.brightness>.69?"#698dff":"#3b6fff"
      ctx.beginPath()
      ctx.arc(x,y,.54+p.brightness*.36+luminous*.9,0,Math.PI*2)
      ctx.fill()
    }
    ctx.globalAlpha=1
    const moving=active && Math.abs(target.x-center.x)+Math.abs(target.y-center.y)>.04
    if (moving || settling || (active ? light<1 : light>0)) schedule()
    else if (!active && center) { center=null; schedule(); }
  }

  function schedule() { if (!frame) frame=requestAnimationFrame(render); }
  function leave() { target=null; schedule(); }

  function move(event) {
    if (motion.matches || event.pointerType === "touch" || event.target.closest("aside, button, .graph-legend")) {
      leave()
      return
    }
    const box = stage.getBoundingClientRect()
    target = { x: event.clientX - box.left, y: event.clientY - box.top }
    schedule()
  }

  function preference() {
    if (motion.matches) {
      target = null
      center = null
      light = 0
      for (const star of stars) star.u = star.v = star.du = star.dv = 0
    }
    schedule()
  }

  stage.addEventListener("pointermove", move)
  stage.addEventListener("pointerleave", leave)
  motion.addEventListener("change", preference)
  const resize = new ResizeObserver(prepare)
  resize.observe(stage)
  return () => {
    resize.disconnect()
    cancelAnimationFrame(frame)
    stage.removeEventListener("pointermove", move)
    stage.removeEventListener("pointerleave", leave)
    motion.removeEventListener("change", preference)
  }
}

export default function AtlasField({ stage }) {
  const canvas = useRef(null)
  useEffect(() => attachAtlasField(stage.current, canvas.current), [stage])
  return <canvas ref={canvas} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true" data-atlas-field/>
}
