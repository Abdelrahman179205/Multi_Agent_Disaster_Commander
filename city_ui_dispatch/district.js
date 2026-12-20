"use strict";
// Each street and the vehicles travelling along it share this curve.
function street(a, b, t) {
  const [x, y] = points[a],
    [u, v] = points[b];
  const dx = u - x,
    dy = v - y;
  const bend = (a < b ? 1 : -1) * 0.08;
  const k = bend * 4 * t * (1 - t);
  return [x + dx * t - dy * k, y + dy * t + dx * k];
}
function path(ctx, nodes, color, width, dash = []) {
  if (!nodes || nodes.length < 2) return;
  ctx.beginPath();
  ctx.moveTo(...points[nodes[0]]);
  for (let i = 1; i < nodes.length; i++) {
    const a = nodes[i - 1],
      b = nodes[i],
      [mx, my] = street(a, b, 0.5);
    const [x, y] = points[a],
      [u, v] = points[b];
    ctx.quadraticCurveTo(2 * mx - (x + u) / 2, 2 * my - (y + v) / 2, u, v);
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.setLineDash(dash);
  ctx.stroke();
  ctx.setLineDash([]);
}
function cityBlocks(ctx, w, h, seed) {
  let state = seed >>> 0;
  const random = () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
  const scale = Math.max(0.8, Math.min(w / 950, h / 520));
  ctx.fillStyle = "#25364a";
  ctx.fillRect(0, 0, w, h);
  ctx.save();
  ctx.translate(w / 2, h / 2);
  ctx.scale(scale, scale);
  ctx.rotate((random() - 0.5) * 0.56);
  const span = Math.hypot(w, h) / scale / 2 + 140;
  for (let x = -span; x < span; x += 108) {
    for (let y = -span; y < span; y += 76) {
      const park = random() < 0.16;
      ctx.fillStyle = park ? "#123f43" : "#142439";
      ctx.beginPath();
      ctx.roundRect(x, y, 102, 69, 6);
      ctx.fill();
      if (park) {
        for (let i = 0; i < 44; i++) {
          ctx.fillStyle = ["#18484a", "#205350", "#0d363d"][i % 3];
          ctx.beginPath();
          ctx.arc(
            x + 6 + random() * 90,
            y + 6 + random() * 56,
            2 + random() * 5,
            0,
            Math.PI * 2,
          );
          ctx.fill();
        }
      } else {
        const cols = 2 + Math.floor(random() * 4);
        for (let i = 0; i < cols; i++)
          for (let j = 0; j < 2; j++) {
            if (random() < 0.13) continue;
            const left = x + 6 + (i * 92) / cols,
              top = y + 7 + j * 31,
              bw = 92 / cols - 4,
              bh = 13 + random() * 13;
            ctx.fillStyle = "#0e1a2b";
            ctx.fillRect(left + 2, top + 4, bw, bh);
            ctx.fillStyle = random() < 0.5 ? "#21354a" : "#1c3046";
            ctx.fillRect(left, top, bw, bh);
            ctx.fillStyle = "#31455a";
            ctx.fillRect(left, top, bw, 1);
            for (let l = 0; l < bw - 4; l += 5)
              if (random() < 0.29) {
                ctx.fillStyle = random() < 0.7 ? "#b68b5866" : "#759ab483";
                ctx.fillRect(left + l + 1, top + bh, 2, 1.4);
              }
          }
      }
    }
  }
  ctx.restore();
  const x = w * (0.28 + random() * 0.44);
  ctx.beginPath();
  ctx.moveTo(x, -60);
  ctx.bezierCurveTo(
    x + w * 0.34,
    h * 0.32,
    x - w * 0.28,
    h * 0.65,
    x + 20,
    h + 60,
  );
  for (const [color, width] of [
    ["#102437", 68],
    ["#32637a", 58],
    ["#0a324f", 54],
    ["#0b3858", 45],
  ]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width * scale;
    ctx.stroke();
  }
}
function streets(bg, s) {
  bg.lineCap = "round";
  bg.lineJoin = "round";
  for (const [color, width] of [
    ["#0c1828", 23],
    ["#677b90", 18],
    ["#34485e", 16],
    ["#8393a2", 1],
  ]) {
    for (const [a, b] of s.roads)
      path(bg, [a, b], color, width, width === 1 ? [6, 7] : []);
  }
  for (const [a, b] of s.roads) {
    for (let t = 0.13; t < 0.94; t += 0.25) {
      const [x, y] = street(a, b, t),
        [x2, y2] = street(a, b, t + 0.01);
      const angle = Math.atan2(y2 - y, x2 - x);
      const px = x - 11 * Math.sin(angle),
        py = y + 11 * Math.cos(angle);
      const lamp = bg.createRadialGradient(px, py, 0, px, py, 11);
      lamp.addColorStop(0, "#ffd18485");
      lamp.addColorStop(1, "#ffbe5700");
      bg.fillStyle = lamp;
      bg.fillRect(px - 11, py - 11, 22, 22);
      bg.fillStyle = "#ffdb91";
      bg.fillRect(px - 1, py - 1, 2, 2);
    }
  }
}
