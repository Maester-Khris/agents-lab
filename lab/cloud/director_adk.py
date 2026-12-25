"""The director as an ADK agent and entry point that owns the fence."""
from __future__ import annotations

import time
from collections.abc import AsyncGenerator, Callable
from typing import Any

from google.adk.agents import BaseAgent, InvocationContext
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

import director_run
import director_start
from director_start import DirectorConfig
from workspace import Workspace

_APP_NAME = "director"
_USER_ID = "director"


class DirectorAgent(BaseAgent):
    """ADK agent that executes one director step. ADK is given no model: the patch pick calls its own."""

    name: str = "director"
    store: Any
    config: DirectorConfig
    verifier: Any
    run_lane: Any
    clock: Callable[[], float] = time.time
    workspace_factory: Any = Workspace

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        """Run one director step from session state and emit its status delta."""
        run_id = ctx.session.state["run_id"]
        fence = ctx.session.state["fence"]
        status = await director_run.run_step(
            self.store,
            run_id,
            fence,
            self.config,
            verifier=self.verifier,
            run_lane=self.run_lane,
            clock=self.clock,
            workspace_factory=self.workspace_factory,
        )
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(state_delta={"status": status}),
        )


class Director:
    """Host-facing entry point for starting and ticking director runs via ADK."""

    def __init__(
        self,
        store,
        config: DirectorConfig,
        *,
        verifier_factory,
        run_lane,
        clock=time.time,
        workspace_factory=Workspace,
    ):
        self.store = store
        self.config = config
        self.verifier_factory = verifier_factory
        self.run_lane = run_lane
        self.clock = clock
        self.workspace_factory = workspace_factory

    def start(self, run_id: str, pack) -> tuple[dict, bool]:
        """Create or fetch the initial run record."""
        return director_start.start(self.store, run_id, pack, self.config, clock=self.clock)

    async def tick(self, run_id: str, fence: int) -> str:
        """Advance an existing run by one ADK runner invocation."""
        run = self.store.get(run_id)
        verifier = self.verifier_factory(
            run_id,
            fence=fence,
            max_dev=2 * len(run["task"]["lanes"]),
        )
        agent = DirectorAgent(
            store=self.store,
            config=self.config,
            verifier=verifier,
            run_lane=self.run_lane,
            clock=self.clock,
            workspace_factory=self.workspace_factory,
        )
        session_service = InMemorySessionService()
        session = await session_service.create_session(
            app_name=_APP_NAME,
            user_id=_USER_ID,
            state={"run_id": run_id, "fence": fence},
        )
        runner = Runner(
            app_name=_APP_NAME,
            agent=agent,
            session_service=session_service,
        )
        last_event: Event | None = None
        async for event in runner.run_async(
            user_id=_USER_ID,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text="tick")]),
        ):
            last_event = event
        if last_event is None:
            raise RuntimeError("director agent produced no events")
        return last_event.actions.state_delta["status"]
