import { useEffect, useRef } from 'react'

function attachAtlasField(stage, canvas) {
  const motion = matchMedia("(prefers-reduced-motion: reduce)")
  const ctx=canvas.getContext("2d")
  let stars=[], width=0, height=0, scale=1, radius=340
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
    radius=Math.min(365,Math.min(width,height)*.51)
    stars=[]
    let n=0
    for (let y=8;y<height;y+=31) for (let x=11;x<width;x+=31) {
      n++
      stars.push({ x:x+(random(n*3)-.5)*20, y:y+(random(n*3+1)-.5)*20,
        brightness:random(n*3+2), u:0, v:0, du:0, dv:0 })
    }
    schedule()
  }

  function render(time) {
    frame=0
    if (!width || !height) return
    const active=Boolean(target && !motion.matches)
    light+=((active?1:0)-light)*.17
    if (light<.006) light=0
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
      const perimeter=radius*(1+.054*Math.sin(Math.atan2(dy,dx)*3+time*.0011))
      const spread=radius*.45
      const region=1-smooth((distance-spread)/(perimeter-spread))
      const push=radius*.21*(1-smooth(distance/(radius*.73)))*light
      const wave=Math.sin(distance*.040-time*.005)*4.8*region*light
      const wishX=nx*(push+wave)+region*speedX*.20*light
      const wishY=ny*(push+wave)+region*speedY*.20*light
      p.du=(p.du+(wishX-p.u)*.12)*.78
      p.dv=(p.dv+(wishY-p.v)*.12)*.78
      p.u+=p.du; p.v+=p.dv
      if (!light && Math.abs(p.u)+Math.abs(p.v)+Math.abs(p.du)+Math.abs(p.dv)<.075) p.u=p.v=p.du=p.dv=0
      else if (!light) settling=true

      const band=smooth((distance-radius*.10)/(radius*.21))*region
      const luminous=(.55+p.brightness*.43)*band*light
      const base=(.022+p.brightness*.085)*(1-.72*light*(1-band))
      const strength=base+luminous
      const x=p.x+p.u, y=p.y+p.v
      ctx.globalAlpha=strength
      ctx.fillStyle=p.brightness>.69?"#4c87ff":"#2864ff"
      ctx.beginPath()
      ctx.arc(x,y,.68+luminous*1.65,0,Math.PI*2)
      ctx.fill()
    }
    ctx.globalAlpha=1
    if (active || light || settling) schedule()
    else if(center) { center=null; schedule(); }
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
