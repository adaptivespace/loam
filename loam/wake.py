"""Waking the orchestrator: it long-polls GET /runs/due?wait=N (loam.runs), which waits while nothing is
due. A chat turn, Run now, or a run ending while a chat turn waits rings the bell once the request has answered, and the
waiting poll checks again at once, so the run starts within seconds. A ring means only "check now": the poll still
answers only what's due, and two checks at once start one run (loam.runs.start). Nothing is called and nothing listens:
loam still never starts a container itself (ADR 0004).

A second bell, `app.state.chat_bell`, is rung whenever a chat turn may have changed (sent, taken, fetched, written
to, stopped, ended): the Chat page's event streams (loam.chat.get_events) look again when it rings.
"""

import asyncio
import threading

from fastapi import BackgroundTasks, Request


class Bell:
    """Rung from any thread (a request's worker); each poll waits on its own event loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rings = 0  # read before a check, so a ring during the check isn't missed
        self._waiting: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    @property
    def rings(self) -> int:
        return self._rings

    def ring(self) -> None:
        with self._lock:
            self._rings += 1
            waiting = list(self._waiting)
        for loop, event in waiting:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:  # its loop closed as it gave up
                pass

    async def wait(self, since: int, timeout: float) -> None:
        """Until a ring after `since` (at once if there was one), or `timeout` seconds."""
        me = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            if self._rings != since:
                return
            self._waiting.add(me)
        try:
            await asyncio.wait_for(me[1].wait(), timeout)
        except TimeoutError:
            pass
        finally:
            with self._lock:
                self._waiting.discard(me)


def later(request: Request, tasks: BackgroundTasks) -> None:
    """Ring once this request has answered."""
    tasks.add_task(request.app.state.bell.ring)


def chat(request: Request) -> None:
    """Ring the chat bell now: call it once the change is committed."""
    request.app.state.chat_bell.ring()
