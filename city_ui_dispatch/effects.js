"use strict";
(() => {
  const heading = document.querySelector("h1"),
    canvas = el("particles"),
    ctx = canvas.getContext("2d");
  const spot = element("div"),
    lens = element("div");
  spot.id = "spot";
  lens.id = "lens";
  lens.hidden = spot.hidden = true;
  // Encode the radial lens as a small displacement texture, once per page.
  const size = 46,
    texture = document.createElement("canvas");
  texture.width = texture.height = size;
  const brush = texture.getContext("2d"),
    image = brush.createImageData(size, size);
  for (let y = 0; y < size; y++)
    for (let x = 0; x < size; x++) {
      const dx = ((x + 0.5) * 2) / size - 1,
        dy = ((y + 0.5) * 2) / size - 1;
      const falloff = Math.max(0, 1 - dx * dx - dy * dy);
      const i = (y * size + x) * 4;
      image.data[i] = 128 - 240 * dx * falloff;
      image.data[i + 1] = 128 - 240 * dy * falloff;
      image.data[i + 3] = 255;
    }
  brush.putImageData(image, 0, 0);
  const filter = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  filter.style.cssText = "position:fixed;width:0;height:0;pointer-events:none";
  filter.innerHTML =
    '<defs><filter id="refract" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB"><feImage width="100%" height="100%" preserveAspectRatio="none" result="surface"/><feDisplacementMap in="SourceGraphic" in2="surface" scale="15" xChannelSelector="R" yChannelSelector="G"/></filter></defs>';
  filter.querySelector("feImage").setAttribute("href", texture.toDataURL());
  document.body.append(filter, spot, lens);
  let particles = [],
    enabled = false,
    frameId = 0,
    pointer = null,
    x = 0,
    y = 0,
    headingBounds;
  function raster() {
    heading.classList.remove("scattered");
    const bounds = heading.getBoundingClientRect(),
      css = getComputedStyle(heading);
    canvas.width = Math.ceil(bounds.width + 56);
    canvas.height = Math.ceil(bounds.height + 56);
    ctx.font = css.fontWeight + " " + css.fontSize + " Inter, sans-serif";
    ctx.letterSpacing = css.letterSpacing;
    ctx.textBaseline = "middle";
    ctx.fillStyle = "white";
    ctx.fillText(heading.textContent, 28, canvas.height / 2);
    const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    particles = [];
    for (let j = 0; j < canvas.height; j++)
      for (let i = 0; i < canvas.width; i++) {
        if (pixels[(j * canvas.width + i) * 4 + 3] > 85)
          particles.push({
            i,
            j,
            x: i,
            y: j,
            angle: Math.random() * Math.PI * 2,
          });
      }
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    headingBounds = bounds;
  }
  function scatter() {
    const inside = pointer && pointer.overTitle && canvas.clientWidth > 0;
    if (!inside && !heading.classList.contains("scattered")) return false;
    let moving = false;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const p of particles) {
      const d = inside
        ? Math.hypot(
            p.i - pointer.x + headingBounds.left - 28,
            p.j - pointer.y + headingBounds.top - 28,
          )
        : Infinity;
      const push = Math.max(0, 1 - d / 35) * 24;
      const vx = p.i + push * Math.cos(p.angle) - p.x,
        vy = p.j + push * Math.sin(p.angle) - p.y;
      p.x += vx * (inside ? 0.25 : 0.105);
      p.y += vy * (inside ? 0.25 : 0.105);
      if (Math.abs(vx) + Math.abs(vy) > 0.25) moving = true;
      ctx.fillRect(p.x, p.y, 1.12, 1.12);
    }
    heading.classList.toggle("scattered", inside || moving);
    if (!inside && !moving) ctx.clearRect(0, 0, canvas.width, canvas.height);
    return moving;
  }
  function draw() {
    frameId = 0;
    if (!enabled) return;
    let follow = false;
    if (pointer) {
      const dx = pointer.x - x,
        dy = pointer.y - y;
      x += dx * 0.3;
      y += dy * 0.3;
      follow = Math.abs(dx) + Math.abs(dy) > 0.5;
      spot.style.transform =
        "translate3d(" + (x - 195) + "px," + (y - 195) + "px,0)";
      lens.style.transform =
        "translate3d(" +
        (x - 23) +
        "px," +
        (y - 23) +
        "px,0) scale(" +
        (1 + Math.min(0.2, Math.abs(dx) * 0.001)) +
        "," +
        (1 + Math.min(0.2, Math.abs(dy) * 0.001)) +
        ")";
    }
    if (scatter() || follow) wake();
  }
  function wake() {
    if (!frameId) frameId = requestAnimationFrame(draw);
  }
  function hide() {
    lens.hidden = spot.hidden = true;
    pointer = null;
    wake();
  }
  function toggle(on) {
    enabled = on && !reduceMotion.matches;
    document.body.classList.toggle("effects", enabled);
    el("effects").setAttribute("aria-pressed", String(enabled));
    el("effects").disabled = reduceMotion.matches;
    if (!enabled) {
      hide();
      raster();
    }
  }
  document.fonts.ready.then(raster);
  new ResizeObserver(raster).observe(heading);
  document.addEventListener(
    "pointermove",
    (e) => {
      if (!enabled || e.pointerType !== "mouse") return;
      if (!pointer) {
        x = e.clientX;
        y = e.clientY;
      }
      const overTitle = heading.contains(e.target);
      if (overTitle && !pointer?.overTitle)
        headingBounds = heading.getBoundingClientRect();
      pointer = { x: e.clientX, y: e.clientY, overTitle };
      spot.hidden = lens.hidden = false;
      wake();
    },
    { passive: true },
  );
  document.documentElement.addEventListener("pointerleave", hide);
  window.addEventListener("blur", hide);
  window.addEventListener("scroll", hide, true);
  reduceMotion.addEventListener("change", () => toggle(!reduceMotion.matches));
  el("effects").onclick = () => toggle(!enabled);
  toggle(true);
})();
