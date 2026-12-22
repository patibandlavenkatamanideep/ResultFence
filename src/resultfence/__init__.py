"""ResultFence: gate paginated, read-only tool results against a declared
source contract and an explicit delivery policy."""

__version__ = "0.1.0rc2"

from .collector import (
    FetchAuthorizationError,
    FetchError,
    FetchRequest,
    QueryScope,
    Source,
    TransientFetchError,
)
from .config import ConfigurationError, Limits, Policy
from .contracts import CursorContract, LinkContract, OffsetContract
from .delivery import HandoffManifest
from .evidence import EvidenceSink, EvidenceWriteError, InMemoryEvidenceSink, JsonlEvidenceSink
from .fence import Allowed, Blocked, HandoffRequired, RecordsNotDelivered, ResultFence, accept_handoff
from .model import (
    CheckState,
    CollectionState,
    ConsistencyState,
    Decision,
    DeliveryMode,
    DeliveryState,
    InvalidBody,
    PageResponse,
    Reason,
)
from .replay import ReplayInputError, ReplayResult, replay_decision
from .verifier import VERIFIER_VERSION

__all__ = [
    "Allowed",
    "Blocked",
    "CheckState",
    "CollectionState",
    "ConfigurationError",
    "ConsistencyState",
    "CursorContract",
    "Decision",
    "DeliveryMode",
    "DeliveryState",
    "EvidenceSink",
    "EvidenceWriteError",
    "FetchAuthorizationError",
    "FetchError",
    "FetchRequest",
    "HandoffManifest",
    "HandoffRequired",
    "InMemoryEvidenceSink",
    "JsonlEvidenceSink",
    "Limits",
    "LinkContract",
    "OffsetContract",
    "InvalidBody",
    "PageResponse",
    "Policy",
    "QueryScope",
    "Reason",
    "RecordsNotDelivered",
    "ReplayInputError",
    "ReplayResult",
    "ResultFence",
    "Source",
    "TransientFetchError",
    "VERIFIER_VERSION",
    "__version__",
    "accept_handoff",
    "replay_decision",
]
