// Optional direct test: node tests/test_live_playback.cjs
const assert=require('node:assert/strict');
const {LivePhase}=require('../city_ui_parallel/playback.js');
let p=new LivePhase(0,2400);assert.equal(p.progress(600),.25);p.changeDuration(600,650);assert.equal(p.progress(600),.25);assert.equal(p.progress(925),.75);assert.equal(p.progress(1087.5),1);
p=new LivePhase(0,650);p.changeDuration(325,2400);assert.equal(p.progress(325),.5);assert.equal(p.progress(1525),1);
p=new LivePhase(0,1400);p.changeDuration(700,650);p.changeDuration(862.5,2400);assert.equal(p.progress(862.5),.75);assert.equal(p.progress(1462.5),1);
console.log('3 live-speed timing cases passed');
