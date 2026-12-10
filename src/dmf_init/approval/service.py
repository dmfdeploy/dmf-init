"""The approval service: both listeners over one state, one session table and one flow.

It starts nothing by itself; the command `dmf-approval-service` (in `serve.py`) starts it.
`ApprovalService` takes what a process needs, opens the state volume and
the counter, loads the catalogue and binds the two listeners. It raises, and serves nothing, if
another process holds a volume, the audit owner hasn't answered a pending entry, the state
is corrupt, the catalogue is refused, or an `OSError` comes from loading the catalogue or
opening the counter or the state (`VolumeUnusable`). It doesn't wrap the listeners' errors.

The service has no setting that lets an operation session start. `executor` is a constructor
argument for slice E and for test code, and nothing reads it from a flag or an environment
variable. The console's service account name is required and has no default.
"""

from __future__ import annotations

import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..audit.counter import FailedAttempts
from ..audit.owner_http import Review
from .approve_flow import ApproveFlow, Executor, Site
from .catalogue import load_catalogue
from .enroll_flow import EnrollFlow
from .internal_http import InternalServer
from .limits import Limits
from .public_http import PublicServer
from .sessions import SessionTable
from .state import ApprovalState, Owner
from .unseal_flow import Store, UnsealFlow, UnsealSetup

INSTALLER = "system:serviceaccount:dmf-approval:approval-installer"


class VolumeUnusable(Exception):
    """An `OSError` from loading the catalogue or opening the counter or the state.

    The message holds no path.
    """


@dataclass(frozen=True)
class ServiceConfig:
    state_dir: Path
    counter_dir: Path
    catalogue_dir: Path
    static_dir: Path
    rp_id: str
    origin: str  # with the port if it isn't 443
    console_username: str  # the console's full name, `system:serviceaccount:<ns>:<name>`
    public_address: tuple[str, int] = ("0.0.0.0", 8443)
    internal_address: tuple[str, int] = ("0.0.0.0", 8080)
    installer_username: str = INSTALLER  # who may start and confirm a first enrollment (G5)
    page_tls: ssl.SSLContext | None = None  # the page listener's TLS context, or plain
    unseal_key_file: Path | None = None  # the service's key; with `store`, it enables unseal
    store: Store | None = None


class ApprovalService:
    def __init__(
        self,
        config: ServiceConfig,
        review: Review,
        owner: Owner,
        *,
        clock: Callable[[], float] = time.time,
        executor: Executor | None = None,
    ) -> None:
        self._threads: list[threading.Thread] = []
        try:
            catalogue = load_catalogue(config.catalogue_dir)
            self._counter = FailedAttempts(config.counter_dir)
            try:
                self.state = ApprovalState(config.state_dir, owner)
            except BaseException:
                self._counter.close()
                raise
        except OSError:
            raise VolumeUnusable(
                "the catalogue, the counter or the state couldn't be opened") from None
        table = SessionTable(clock)
        site = Site(config.rp_id, config.origin, clock)
        flow = ApproveFlow(self.state, table, catalogue, site, executor)
        enrollment = EnrollFlow(self.state, table, site)
        setup = None
        if config.unseal_key_file is not None and config.store is not None:
            setup = UnsealSetup(config.unseal_key_file, owner, config.store)
        unseal = UnsealFlow(self.state, table, site, setup)
        limits = Limits(self._counter, clock)
        try:
            flows = (flow, enrollment, unseal)
            self.public = PublicServer(config.public_address, flows, table, limits,
                                       config.static_dir)
            self.public.page_tls = config.page_tls
            self.internal = InternalServer(config.internal_address, flows, review,
                                           (config.console_username, config.installer_username))
        except BaseException:
            self.close()
            raise

    def serve(self) -> None:
        """Serve both listeners on threads. Returns when they are listening."""
        for server in (self.public, self.internal):
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            self._threads.append(thread)

    def close(self) -> None:
        for name in ("public", "internal"):
            server = getattr(self, name, None)
            if server is not None:
                if self._threads:
                    server.shutdown()
                server.server_close()
        self.state.close()
        self._counter.close()
