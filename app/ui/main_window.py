from __future__ import annotations

from pathology_inventory.ui import InventoryApp

from .pages.inbound_page import InboundPage
from .pages.issue_page import IssuePage
from .pages.stocktake_page import StocktakePage


class MainWindow(InventoryApp):
    """Application shell; pages are replaced incrementally without breaking legacy pages."""

    def _inbound_page(self) -> None:
        InboundPage(self).build()

    def _issue_page(self) -> None:
        IssuePage(self).build()

    def _stocktake_page(self) -> None:
        StocktakePage(self).build()
