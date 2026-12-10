"""The command `dmf-approval-service`: start both listeners of the approval service.

The flags name the volumes, the page and the console's service account. No flag sets an
executor or starts an operation session. A volume in use, a pending recovery, corrupt state, a
refused catalogue and an `OSError` from loading the catalogue or opening the counter or the state
give the fixed text. The service doesn't wrap the listeners' errors.
"""

from __future__ import annotations

import argparse
import threading
from pathlib import Path

from ..audit.owner_http import KUBE_DIR, Review, kube_review
from .catalogue_parse import CatalogueError
from .owner_client import AuditClient
from .public_http import PAGE_DIR, page_context
from .service import INSTALLER, ApprovalService, ServiceConfig, VolumeUnusable
from .state import Owner
from .state_io import RecoveryPending, StateCorrupt, VolumeInUse
from .store_client import StoreClient, valid_store_url

REFUSAL = "refusing to start: a volume, the catalogue or the audit owner's record isn't usable"
PAGE_TLS_REFUSAL = "refusing to start: the page's certificate or key isn't usable"


def parser() -> argparse.ArgumentParser:
    flags = argparse.ArgumentParser(description="Serve the approval service's two listeners.")
    for name in ("state-dir", "counter-dir", "catalogue-dir"):
        flags.add_argument(f"--{name}", required=True, type=Path)
    flags.add_argument("--rp-id", required=True)
    flags.add_argument("--origin", required=True)
    flags.add_argument("--console-username", required=True)
    flags.add_argument("--static-dir", default=PAGE_DIR, type=Path)
    flags.add_argument("--public-host", default="0.0.0.0")
    flags.add_argument("--page-cert-file", type=Path)
    flags.add_argument("--page-key-file", type=Path)
    flags.add_argument("--public-port", default=8443, type=int)
    flags.add_argument("--internal-host", default="0.0.0.0")
    flags.add_argument("--internal-port", default=8080, type=int)
    flags.add_argument("--installer-username", default=INSTALLER)
    flags.add_argument("--api-url", default="https://kubernetes.default.svc")
    flags.add_argument("--token-file", default=f"{KUBE_DIR}/token")
    flags.add_argument("--ca-file", default=f"{KUBE_DIR}/ca.crt")
    flags.add_argument("--owner-url", required=True)
    flags.add_argument("--owner-token-file", required=True, type=Path)
    flags.add_argument("--unseal-key-file", type=Path)
    flags.add_argument("--store-url")
    flags.add_argument("--store-ca-file")
    return flags


def build(argv: list[str] | None = None, review: Review | None = None,
          owner: Owner | None = None) -> ApprovalService:
    """Start both listeners and return the service.

    Exit with the fixed text if a volume is in use, a recovery is pending, the state is corrupt,
    the catalogue is refused, or loading the catalogue or opening the counter or the state raises
    an `OSError`. Exit with a second fixed text if the page's certificate or key can't be loaded,
    and with status 2 if only one of the two is given. The service doesn't wrap the listeners'
    errors.
    """
    flags = parser()
    args = flags.parse_args(argv)
    if (args.page_cert_file is None) != (args.page_key_file is None):
        flags.error("--page-cert-file and --page-key-file go together")
    page_tls = None
    if args.page_cert_file is not None:
        try:
            page_tls = page_context(args.page_cert_file, args.page_key_file)
        except OSError:
            raise SystemExit(PAGE_TLS_REFUSAL) from None
    unseal = (args.unseal_key_file, args.store_url, args.store_ca_file)
    if any(unseal) and not all(unseal):
        flags.error("--unseal-key-file, --store-url and --store-ca-file go together")
    if args.store_url and not valid_store_url(args.store_url):
        flags.error("--store-url must be an absolute https URL with no user, query or fragment")
    store = StoreClient(args.store_url, args.store_ca_file) if all(unseal) else None
    config = ServiceConfig(
        args.state_dir, args.counter_dir, args.catalogue_dir, args.static_dir, args.rp_id,
        args.origin, args.console_username, (args.public_host, args.public_port),
        (args.internal_host, args.internal_port), args.installer_username, page_tls,
        args.unseal_key_file, store)
    review = review or kube_review(args.api_url, args.token_file, args.ca_file)
    owner = owner or AuditClient(args.owner_url, args.owner_token_file)
    try:
        service = ApprovalService(config, review, owner)
    except (VolumeInUse, RecoveryPending, StateCorrupt, CatalogueError,
            VolumeUnusable):
        raise SystemExit(REFUSAL) from None
    service.serve()
    return service


def main(argv: list[str] | None = None) -> None:
    service = build(argv)
    for server in (service.public, service.internal):
        host, port = server.server_address[:2]
        print(f"listening on {host}:{port}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
