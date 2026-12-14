"""The application's use cases, over the ports in `AppPorts`. No IO beyond the ports."""

from mage_core.usecases.browse import browse
from mage_core.usecases.codemap import code_map, excerpt, node_details, search_nodes
from mage_core.usecases.derive import (
    DeriveBaselineUnavailable,
    DeriveInvalidReason,
    DeriveNoDrift,
    DeriveRequestInvalid,
    DeriveStart,
    ModelView,
    derive_finished,
    follow_derive_endings,
    published_model,
    start_derive,
    start_derive_without_waiting,
)
from mage_core.usecases.ports import AppPorts, DriftCheck, DriftSummary
from mage_core.usecases.repositories import (
    RepositoryView,
    add_repository,
    get_repository,
    list_repositories,
    remove_repository,
)
from mage_core.usecases.runs import (
    ReconcileReport,
    cancel_run,
    list_runs,
    reconcile_runs,
)
from mage_core.usecases.trace import TraceNotFound, published_trace_text
from mage_core.usecases.views import ModelNotPublished, ModelViewRendered, model_view, model_views
from mage_core.usecases.viewstate import code_map_view, save_code_map_view

__all__ = [
    "AppPorts",
    "DeriveBaselineUnavailable",
    "DeriveInvalidReason",
    "DeriveNoDrift",
    "DeriveRequestInvalid",
    "DeriveStart",
    "DriftCheck",
    "DriftSummary",
    "ModelNotPublished",
    "ModelView",
    "ModelViewRendered",
    "ReconcileReport",
    "RepositoryView",
    "TraceNotFound",
    "add_repository",
    "browse",
    "cancel_run",
    "code_map",
    "code_map_view",
    "derive_finished",
    "excerpt",
    "follow_derive_endings",
    "get_repository",
    "list_repositories",
    "list_runs",
    "model_view",
    "model_views",
    "node_details",
    "published_model",
    "published_trace_text",
    "reconcile_runs",
    "remove_repository",
    "save_code_map_view",
    "search_nodes",
    "start_derive",
    "start_derive_without_waiting",
]
