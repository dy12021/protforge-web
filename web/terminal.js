/* Shared, dependency-free sign-in scene. The curve, frames and lighting are local. */
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const dialog = byId("login");
  const canvas = byId("sculpture");
  const toggle = byId("motion-toggle");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const ctx = canvas.getContext("2d");
  const { sin, cos, PI, hypot, max, min, round } = Math;
  const tau = 2 * PI;
  const unit = v => { const length = hypot(...v); return v.map(n => n / length); };
  const cross = ([x,y,z], [a,b,c]) => [y*c-z*b, z*a-x*c, x*b-y*a];
  const add = (p, v, k) => p.map((x,i) => x + k*v[i]);
  const knot = t => [sin(t) + 2*sin(2*t), cos(t) - 2*cos(2*t), 1.18*sin(3*t)];

  // Equal arc-length sampling keeps the spacing constant through all three bends.
  function buildFrames() {
    const samples = [[0, 0]];
    let prior = knot(0), length = 0;
    for (let i=1; i<=1800; i++) {
      const t = tau*i/1800, p = knot(t);
      length += hypot(...add(p,prior,-1));
      samples.push([length,t]);
      prior = p;
    }
    let k = 1;
    return Array.from({length: 270}, (_, i) => {
      const target = length*i/270;
      while (samples[k][0] < target) k++;
      const [a,t0] = samples[k-1], [b,t1] = samples[k];
      const t = t0 + (target-a)/(b-a)*(t1-t0);
      const center = knot(t);
      const normal = unit(add(knot(t+.001), knot(t-.001), -1));
      const horizontal = unit(cross(normal, [0,0,1]));
      const vertical = cross(horizontal, normal);
      const twist = .72*sin(3*t+.4) + .12;
      const u = add(horizontal.map(n => n*cos(twist)), vertical, sin(twist));
      const v = cross(u, normal);
      const point = (x,y) => add(add(center, u, x), v, y);
      // Small corner chamfers catch the light on the edge of each plate.
      const w = .51, h = .735, r = .075;
      const corners = [];
      for (let j=0; j<4; j++) {
        const cx = (j===0 || j===3 ? 1 : -1)*(w-r);
        const cy = (j<2 ? 1 : -1)*(h-r);
        for (let l=0; l<=3; l++) {
          const angle = (j+l/3)*PI/2;
          corners.push(point(cx + r*cos(angle), cy + r*sin(angle)));
        }
      }
      return {center, corners, normal, u, v, i};
    });
  }

  let frames, width, height, scale;
  let px = 0, py = 0, rx = 0, ry = 0;
  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    const ratio = min(devicePixelRatio || 1, 2, 1800/max(1,width));
    canvas.width = round(ratio*width);
    canvas.height = round(ratio*height);
    ctx.setTransform(ratio,0,0,ratio,0,0);
    scale = min(width/8.05, height/8.22);
  }
  function draw(seconds) {
    if (!width || !height) return;
    rx += (px-rx)*.08;
    ry += (py-ry)*.08;
    // Rigid camera orbit, orthographic projection and depth-sorted lamellae.
    const pitch = -.24 + .16*cos(seconds*.25) + ry;
    const yaw = -.105 + .32*sin(seconds*.23) + rx;
    const roll = -.30 + .12*sin(seconds*.21);
    const a = cos(pitch), b = sin(pitch), c = cos(yaw), d = sin(yaw);
    const e = cos(roll), f = sin(roll);
    const view = ([x,y,z]) => {
      const u = c*x + d*z, v = a*y - b*(c*z-d*x);
      return [e*u-f*v, f*u+e*v, a*(c*z-d*x)+b*y];
    };
    ctx.clearRect(0,0,width,height);
    ctx.save();
    ctx.translate(width*.51, height*.485);
    ctx.scale(scale, -scale);
    const lamp = [-.35,.82,.45];
    const illuminate = ([x,y,z]) => x*lamp[0]+y*lamp[1]+z*lamp[2];
    const layers = frames.map(plate => ({plate, p:view(plate.center)}));
    layers.sort((a,b) => a.p[2]-b.p[2]);
    ctx.lineJoin = "round";
    for (const {plate, p} of layers) {
      const {normal, corners, i} = plate;
      const n = view(normal), u = view(plate.u), v = view(plate.v);
      const light = illuminate(n)*Math.sign(n[2]);
      const edge = min(1, Math.abs(n[2])*1.3);
      const value = round(192 + light*34 + p[2]*15 + edge*13);
      const accent = (i>=39 && i<=42) || (i>=190 && i<=191);
      const band = (i===38 || i===43 || i===189);
      const path = new Path2D();
      for (let j=0; j<corners.length; j++) {
        const [x,y] = view(corners[j]);
        if (j===0) path.moveTo(x,y); else path.lineTo(x,y);
      }
      path.closePath();
      const grad = ctx.createLinearGradient(
        p[0]-.65*u[0]-.85*v[0], p[1]-.65*u[1]-.85*v[1],
        p[0]+.65*u[0]+.85*v[0], p[1]+.65*u[1]+.85*v[1]);
      const shade = amount => {
        const m = min(251, max(42, value+amount));
        return "rgb("+(m+3)+","+m+","+(m-7)+")";
      };
      if (accent) {
        grad.addColorStop(0,"#a63500"); grad.addColorStop(.53,"#ff6700"); grad.addColorStop(1,"#ffad40");
      } else if (band) {
        grad.addColorStop(0,"#20201f"); grad.addColorStop(1,"#74736b");
      } else {
        grad.addColorStop(0,shade(-65));
        grad.addColorStop(.27,shade(-15));
        grad.addColorStop(.68,shade(36));
        grad.addColorStop(1,shade(7));
      }
      ctx.fillStyle = grad;
      ctx.fill(path);
      ctx.lineWidth = .034;
      ctx.strokeStyle = accent ? "#ed5a00" : band ? "#292923" : shade(-33);
      ctx.stroke(path);
      ctx.save();
      ctx.translate(-.006,.011);
      ctx.lineWidth = .016;
      ctx.strokeStyle = accent ? "#ffad51" : band ? "#65655e" : shade(52);
      ctx.stroke(path);
      ctx.restore();
    }
    ctx.restore();
  }

  const two = n => String(n).padStart(2, "0");
  function tick() {
    const d = new Date();
    byId("local-hm").textContent = two(d.getHours()) + ":" + two(d.getMinutes());
    byId("local-sec").textContent = two(d.getSeconds());
    byId("local-date").textContent = d.getFullYear()+" / "+two(d.getMonth()+1)+" / "+two(d.getDate());
  }
  let paused = reduced.matches, timer = 0, frame = 0, elapsed = 0, last = 0;
  function animate(now) {
    if (now-last >= 1000/24) {
      if (last) elapsed += min(100,now-last)/1000;
      draw(elapsed);
      last = now;
    }
    frame = requestAnimationFrame(animate);
  }
  function sync() {
    clearInterval(timer);
    cancelAnimationFrame(frame);
    last = 0;
    if (!dialog.open || document.hidden) return;
    tick();
    timer = setInterval(tick,1000);
    if (!ctx) { toggle.hidden = true; return; }
    if (!frames) frames = buildFrames();
    resize();
    draw(elapsed);
    toggle.textContent = paused ? "播放动效" : "暂停动效";
    toggle.setAttribute("aria-pressed",String(paused));
    if (!paused) frame = requestAnimationFrame(animate);
  }
  toggle.addEventListener("click", () => { paused = !paused; sync(); });
  reduced.addEventListener("change", event => { paused = event.matches; sync(); });
  dialog.addEventListener("pointermove", event => {
    px = (event.clientX / innerWidth - .5) * .32;
    py = (event.clientY / innerHeight - .5) * .22;
  });
  document.addEventListener("visibilitychange",sync);
  new MutationObserver(sync).observe(dialog,{attributes:true,attributeFilter:["open"]});
  new ResizeObserver(sync).observe(canvas);
  sync();
})();
