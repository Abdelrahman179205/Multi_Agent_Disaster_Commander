"use strict";
// The road, route overlay and vehicle all use the same segment.
function street(a, b, t) {
  const [x, y] = points[a], [u, v] = points[b];
  return [x + (u - x) * t, y + (v - y) * t];
}
function path(ctx, nodes, color, width, dash = []) {
  if (!nodes || nodes.length < 2) return;
  ctx.beginPath();
  ctx.moveTo(...points[nodes[0]]);
  for (const node of nodes.slice(1)) ctx.lineTo(...points[node]);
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
  // Reserve the full street width before laying out any buildings or parks.
  const boundaries = (axis, length) => [
    -16,
    ...[...new Set(Object.values(points).map((p) => p[axis]))].sort((a, b) => a - b),
    length + 16,
  ];
  const xs = boundaries(0, w), ys = boundaries(1, h);
  function block(x, y, width, height, radius, color) {
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, y, width, height, radius);
    ctx.fill();
  }
  ctx.fillStyle = "#1a2c40";
  ctx.fillRect(0, 0, w, h);
  for (let i = 1; i < xs.length; i++) {
    for (let j = 1; j < ys.length; j++) {
      const x = xs[i - 1] + 15, y = ys[j - 1] + 15;
      const width = xs[i] - x - 15, height = ys[j] - y - 15;
      if (width < 18 || height < 18) continue;
      block(x - 2, y - 2, width + 4, height + 4, 7, "#31455a");
      if (random() < 0.18) {
        block(x, y, width, height, 6, "#103c41");
        const count = Math.min(180, width * height / 210);
        for (let n = 0; n < count; n++) {
          const cx = x + 7 + random() * (width - 14);
          const cy = y + 7 + random() * (height - 14);
          ctx.fillStyle = ["#18484a", "#205350", "#0d363d"][n % 3];
          ctx.beginPath();
          ctx.arc(cx, cy, 3 + random() * 4, 0, 2 * Math.PI);
          ctx.fill();
        }
        if (width > 90 && height > 54) {
          const left = x + width / 2 - 33, top = y + height / 2 - 19;
          block(left, top, 66, 38, 2, "#20605a");
          ctx.strokeStyle = "#97c9b682";
          ctx.strokeRect(left + 3, top + 3, 60, 32);
          ctx.beginPath();
          ctx.arc(left + 33, top + 19, 6, 0, Math.PI * 2);
          ctx.stroke();
          ctx.fillStyle = ctx.strokeStyle;
          ctx.fillRect(left + 33, top + 3, 1, 32);
        }
        continue;
      }
      block(x, y, width, height, 6, "#122236");
      const cols = Math.max(1, Math.round(width / (30 + random() * 24)));
      const rows = Math.max(1, Math.round(height / (28 + random() * 14)));
      const dx = width / cols, dy = height / rows;
      for (let col = 0; col < cols; col++) {
        for (let row = 0; row < rows; row++) {
          const left = x + 4 + col * dx, top = y + 3 + row * dy;
          const bw = dx - 8, bh = (dy - 9) * (0.76 + random() * 0.24);
          block(left + 2, top + 4, bw, bh, 2, "#0b1728");
          block(left, top, bw, bh, 2, random() < 0.5 ? "#24394f" : "#1c3046");
          ctx.fillStyle = "#3a5065";
          ctx.fillRect(left + 1, top, bw - 2, 1);
          if (bw > 22 && bh > 16) {
            ctx.fillRect(left + 4, top + 4, 7, 5);
            ctx.fillStyle = "#17293e";
            ctx.fillRect(left + 4, top + 5, 7, 5);
          }
          for (let l = 1; l < bw - 3; l += 5) {
            if (random() < 0.36) {
              ctx.fillStyle = random() < 0.7 ? "#dbad6b88" : "#759ab483";
              ctx.fillRect(left + l, top + bh, 2, 1.5);
            }
          }
        }
      }
    }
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

// Label open links beside the lane so routes and vehicles stay readable.
function drawMinutes(ctx, s) {
  ctx.font = "bold 12px system-ui";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const [a, b, minutes] of s.roads) {
    if (s.closed.some(([x, y]) => x === a && y === b)) continue;
    if (s.calls.some((c) => c.road?.includes(a) && c.road.includes(b))) continue;
    const vertical = points[a][0] === points[b][0];
    const [mx, my] = street(a, b, 0.5);
    // Leave space for the two-line reserved-bed caption above this link.
    const top = points[a][1] < points[b][1] ? a : b;
    const reserved = vertical && s.hospitals.some((h) => h.held && top === "LOCATION-" + h.id);
    const tight = reserved && my - points[top][1] < 54;
    const offset = tight ? (mx > world.clientWidth / 2 ? -48 : 48) : 20;
    const x = Math.round(mx + (vertical ? offset : 0));
    const y = Math.round(my + (vertical ? (reserved && !tight ? 13 : 0) : -19));
    ctx.fillStyle = "#0a192c";
    ctx.beginPath();
    ctx.roundRect(x - 9, y - 9, 18, 18, 5);
    ctx.fill();
    ctx.strokeStyle = "#7c92a8";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#f0f6ff";
    ctx.fillText(minutes, x, y);
  }
}
