// Run with Node.js: node tests/test_route_explanation.js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../city_ui/city.js'), 'utf8');
const start = source.indexOf('function routeExplanation(');
const end = source.indexOf('function renderRouteExplanation(', start);
assert(start>=0 && end>start);
const explain = vm.runInNewContext(source.slice(start,end)+'\nrouteExplanation');
const edge = (origin,destination,travel_time,closed=false,available=true)=>({origin,destination,travel_time,closed,available});
const roads=[edge('ZONE-A','ZONE-C',5),edge('ZONE-C','HOSP',3),edge('ZONE-A','HOSP',9),edge('ZONE-C','ZONE-A',5),edge('HOSP','ZONE-A',9)];
let count=0;
function test(name,fn){fn();count++;console.log('PASS',name);}
test('weighted route 8 vs direct 9',()=>{const r=explain(roads,['ZONE-A','ZONE-C','HOSP']);assert.equal(r.selected.minutes,8);assert.equal(r.alternate.minutes,9);assert.equal(r.direct.minutes,9);});
test('closed directed edge excluded',()=>{const r=explain(roads.map((e,i)=>i===1?{...e,closed:true}:e),['ZONE-A','ZONE-C','HOSP']);assert.equal(r.selected.minutes,null);assert.equal(r.shortestOpen.minutes,9);});
test('unavailable edge excluded',()=>{const r=explain(roads.map((e,i)=>i===1?{...e,available:false}:e),['ZONE-A','HOSP']);assert.equal(r.alternate,null);});
test('reverse edge not assumed open',()=>{const r=explain([edge('B','A',1)],['A','B']);assert.equal(r.selected.minutes,null);assert.equal(r.shortestOpen,null);});
test('no route and invalid weights',()=>{const r=explain([edge('A','B',0),edge('A','B',-1)],['A','B']);assert.equal(r.shortestOpen,null);});
test('equal ETA alternative',()=>{const r=explain([edge('A','B',4),edge('B','C',4),edge('A','C',8)],['A','B','C']);assert.equal(r.alternate.minutes,8);});
test('reports suboptimal assigned route honestly',()=>{const r=explain(roads,['ZONE-A','HOSP']);assert.equal(r.selected.minutes,9);assert.equal(r.shortestOpen.minutes,8);});
test('completed road leg omitted',()=>assert.equal(explain(roads,['HOSP']),null));
test('read-only inputs',()=>{const prior=JSON.stringify(roads);explain(roads,['ZONE-A','ZONE-C','HOSP']);assert.equal(JSON.stringify(roads),prior);});
console.log(`${count} explanation checks passed`);
