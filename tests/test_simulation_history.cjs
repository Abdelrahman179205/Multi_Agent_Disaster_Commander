'use strict';
const test=require('node:test');const assert=require('node:assert/strict');
const {SimulationHistory}=require('../city_ui_parallel/replay.js');
test('empty history has no previous or next state',()=>{const h=new SimulationHistory();assert.equal(h.canBack,false);assert.equal(h.canForward,false);assert.equal(h.reviewing,false);});
test('review preserves the actual recorded hospital states',()=>{const h=new SimulationHistory();const initial={beds:2},later={beds:0};h.record(initial,'initial','',2);h.record(later,'hospital_full','',2);assert.equal(h.select(0).snapshot.beds,2);assert.equal(h.latest.snapshot.beds,0);assert.equal(h.reviewing,true);assert.equal(h.select(1).snapshot.beds,0);assert.equal(h.reviewing,false);});
test('cannot append a new action while reviewing',()=>{const h=new SimulationHistory();h.record({},'initial','',2);h.record({},'step','',2);h.select(0);assert.throws(()=>h.record({},'step','',2));assert.equal(h.length,2);});
test('limit retains original step numbers',()=>{const h=new SimulationHistory(3);for(let i=0;i<7;i++)h.record({i},'step','',2);assert.equal(h.length,3);assert.equal(h.at(0).number,4);assert.equal(h.latest.number,6);assert.equal(h.index,2);});
test('reset discards old scenario history',()=>{const h=new SimulationHistory();h.record({},'initial','',2);h.record({},'step','',2);h.clear();h.record({},'reset','',3);assert.equal(h.latest.number,0);assert.equal(h.canBack,false);});
test('invalid history indices are rejected',()=>{const h=new SimulationHistory();h.record({},'initial','',2);assert.throws(()=>h.select(-1));assert.throws(()=>h.select(1));assert.throws(()=>h.select(.5));assert.equal(h.index,0);});
