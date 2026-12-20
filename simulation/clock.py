"""Simulated time. SimPy orders the events; agent calls stay asynchronous."""
from collections import deque

import simpy


class Clock:
    """A SimPy clock whose processes can wait for asynchronous agent operations.

    Inside a process:  ``result = yield clock.call(lambda: agent_operation())``
    The call takes no simulated time. Waiting does: ``yield clock.wait(minutes)``.
    """

    def __init__(self):
        self.env = simpy.Environment()
        self._jobs = deque()

    @property
    def now(self):
        return float(self.env.now)

    def start(self, generator):
        return self.env.process(generator)

    def wait(self, minutes):
        return self.env.timeout(minutes)

    def event(self):
        return self.env.event()

    def call(self, job):
        done = self.env.event()
        self._jobs.append((job, done))
        return done

    def next_minute(self):
        return self.env.peek()

    async def step(self):
        """Process one SimPy event, then every agent operation it asked for."""
        self.env.step()
        while self._jobs:
            job, done = self._jobs.popleft()
            try:
                value = await job()
            except Exception as exc:
                done.fail(exc)
            else:
                done.succeed(value)
