// Run with node tests/test_dispatch_playback.cjs. No DOM or Ollama required.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../city_ui_dispatch/motion.js"), "utf8");
const context = vm.createContext({
  document: { addEventListener() {} },
  matchMedia: () => ({ matches: false }),
  cancelAnimationFrame() {},
  frames: [], index: 0, playing: false,
  current: () => context.frames[context.index],
});
vm.runInContext(source, context);

function snapshot(tick, free, held, occupied, kinds) {
  return {
    tick, delivered: occupied, done: occupied === 2, ambulances: [],
    calls: [{delivered: occupied, stage: occupied === 2 ? "Complete" : "Scene cleared"}],
    hospitals: [{id: "HOSP-01", free, held, occupied}],
    log: kinds.map(kind => ({kind, tick, node: "LOCATION-HOSP-01",
      actor: kind === "plan" ? "Commander" : "Dispatch"})),
  };
}
context.frames = [
  snapshot(0, 2, 0, 0, []),
  snapshot(1, 0, 2, 0, ["plan", "reserve", "plan", "reserve"]),
  snapshot(2, 0, 0, 2, ["admit", "admit", "complete"]),
];
const original = JSON.stringify(context.frames);
function replay(index, expected) {
  context.index = index;
  context.resetMotion(true);
  for (const [part, counts] of expected.entries()) {
    vm.runInContext("motion.part = " + part, context);
    const frame = context.displayFrame();
    const h = frame.hospitals[0];
    assert.deepEqual([h.free, h.held, h.occupied], counts);
    assert.equal(frame.delivered, h.occupied);
    assert.equal(frame.calls[0].delivered, h.occupied);
    assert.equal(frame.log.length, part + 1);
    assert.equal(frame.done, index === 2 && part === 2);
  }
}
for (let run = 0; run < 2; run++) {
  replay(1, [[2,0,0], [1,1,0], [1,1,0], [0,2,0]]);
  replay(2, [[0,1,1], [0,0,2], [0,0,2]]);
}
assert.equal(JSON.stringify(context.frames), original);
console.log("Reservation, admission and replay checks passed");
