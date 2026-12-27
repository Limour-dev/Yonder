"""A resident's session backend. Construct from config_dir without contacting the service."""
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

MODES = ('prompt', 'steer', 'follow_up')


def session_id(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError('expected a session ID')
    return value


def check_route(sid, mode):
    if sid is not None:
        session_id(sid)
    if mode not in MODES or (sid is None and mode != 'prompt'):
        raise ValueError('expected prompt, or steer/follow_up with an existing session')


@dataclass(frozen=True)
class Model:
    provider: str
    id: str
    thinking: str | None = None


@dataclass(frozen=True)
class Session:
    id: str
    cwd: str
    status: Literal['idle', 'running', 'awaiting_input', 'subagents']
    title: str | None = None
    modified: str | None = None


class SessionBackend(Protocol):
    # Stable, non-secret identifier. Must change when the destination changes.
    target: str

    def probe(self) -> Literal['ready', 'busy', 'unknown']:
        """Read-only service availability, not the state of unrelated sessions."""
        ...

    def list_sessions(self) -> list[Session]: ...
    def get_session(self, session_id: str) -> Session: ...

    # Submit exactly once; return on acceptance and raise on uncertainty.
    def create(self, cwd: Path, message: str, *, model: Model | None = None) -> str: ...
    def prompt(self, session_id: str, message: str) -> None: ...
    def steer(self, session_id: str, message: str) -> None: ...
    def follow_up(self, session_id: str, message: str) -> None: ...
    def wait(self, session_id: str) -> None: ...
