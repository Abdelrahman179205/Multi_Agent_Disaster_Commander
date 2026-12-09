'use strict';
// Browser-only snapshot history. Never changes the server or replays POST requests.
class SimulationHistory {
  constructor(limit=200){
    if(!Number.isInteger(limit)||limit<2)throw new RangeError('History needs at least two states');
    this.limit=limit;this.clear();
  }
  clear(){this.entries=[];this.index=-1;this.sequence=0;}
  get length(){return this.entries.length;}
  get current(){return this.at(this.index);}
  get latest(){return this.at(this.length-1);}
  get reviewing(){return this.length>0&&this.index<this.length-1;}
  get canBack(){return this.index>0;}
  get canForward(){return this.index>=0&&this.index<this.length-1;}
  at(index){return Number.isInteger(index)&&index>=0&&index<this.length?this.entries[index]:undefined;}
  record(snapshot,action,error,count){
    if(this.reviewing)throw new Error('Return to live before recording another action');
    const entry={snapshot,action,error,count,number:this.sequence++};
    this.entries.push(entry);
    if(this.length>this.limit)this.entries.shift();
    this.index=this.length-1;return entry;
  }
  select(index){const entry=this.at(index);if(!entry)throw new RangeError('No recorded step');this.index=index;return entry;}
  updateCount(count){if(!this.reviewing&&this.current)this.current.count=count;}
}
if(typeof module!=='undefined')module.exports={SimulationHistory};
