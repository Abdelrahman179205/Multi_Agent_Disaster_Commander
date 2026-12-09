'use strict';
// A playback phase uses normalized progress, so changing speed does not restart
// a pending step or an animation. Wall-clock speed never changes network ETAs.
class LivePhase {
  constructor(now, duration) {
    this.start = now;
    this.duration = Math.max(1, duration);
    this.completed = 0;
  }
  progress(now) {
    return Math.max(0, Math.min(1, this.completed + Math.max(0, now-this.start)/this.duration));
  }
  changeDuration(now, duration) {
    this.completed = this.progress(now);
    this.start = now;
    this.duration = Math.max(1, duration);
  }
}
if(typeof module!=='undefined')module.exports={LivePhase};
