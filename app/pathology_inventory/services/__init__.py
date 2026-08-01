"""Small domain-facing service adapters.

The legacy InventoryService remains the compatibility facade while UI and new
code can depend on one business area at a time.
"""

from .inbound_service import InboundService
from .inventory_service import InventoryQueryService
from .issue_service import IssueService
from .master_data_service import MasterDataService
from .report_service import ReportService
from .stocktake_service import StocktakeService
from .document_service import DocumentService

__all__ = [
    "InboundService", "InventoryQueryService", "IssueService",
    "MasterDataService", "ReportService", "StocktakeService", "DocumentService",
]
