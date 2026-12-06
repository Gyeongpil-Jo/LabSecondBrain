"""The typed service registry of one application (wave-3 preface, docs 03 1.1).

Kept apart from ``backend.app_context`` so that a module which only needs a
``ServiceKey`` (the assistant, the MCP mount) does not pull the vault writer
and Git into its import graph (docs 04 1.1, D-05). This module imports nothing
of the application. ``backend.app_context`` re-exports every name here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar, cast, runtime_checkable

T = TypeVar("T")


@dataclass(frozen=True)
class ServiceKey(Generic[T]):
    """Names one service and the type it must have (a class or a Protocol)."""

    name: str
    type: type[T]


class ServiceNotRegisteredError(LookupError):
    def __init__(self, key: ServiceKey[Any]) -> None:
        super().__init__(f"no service is registered under {key.name!r}")
        self.key = key


class ServiceAlreadyRegisteredError(ValueError):
    def __init__(self, key: ServiceKey[Any]) -> None:
        super().__init__(f"a service is already registered under {key.name!r}")
        self.key = key


@runtime_checkable
class ManagedService(Protocol):
    """A service the application lifespan starts and stops (docs 03 1.1)."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


class ServiceRegistry:
    """Services added by later steps, looked up with their type.

    ``register(key, service, lifecycle=True)`` also hands the service to the
    lifespan, which starts services in registration order and stops them in
    reverse order.
    """

    def __init__(self) -> None:
        self._services: dict[str, object] = {}
        self._lifecycles: list[ManagedService] = []
        self._lock = threading.Lock()

    def register(
        self, key: ServiceKey[T], service: T, *, lifecycle: bool = False
    ) -> None:
        if not isinstance(service, key.type):
            raise TypeError(
                f"service for {key.name!r} must be a {key.type.__name__}, "
                f"got {type(service).__name__}"
            )
        if lifecycle and not isinstance(service, ManagedService):
            raise TypeError(f"service for {key.name!r} has no start() and stop()")
        with self._lock:
            if key.name in self._services:
                raise ServiceAlreadyRegisteredError(key)
            self._services[key.name] = service
            if lifecycle:
                self._lifecycles.append(cast(ManagedService, service))

    def get(self, key: ServiceKey[T]) -> T:
        service = self.find(key)
        if service is None:
            raise ServiceNotRegisteredError(key)
        return service

    def find(self, key: ServiceKey[T]) -> T | None:
        with self._lock:
            service = self._services.get(key.name)
        return cast(T, service) if service is not None else None

    def lifecycles(self) -> list[ManagedService]:
        with self._lock:
            return list(self._lifecycles)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, ServiceKey):
            return False
        with self._lock:
            return key.name in self._services
