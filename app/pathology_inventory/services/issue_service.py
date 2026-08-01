from __future__ import annotations

from ..service import InventoryService


class IssueService:
    def __init__(self, facade: InventoryService):
        self.facade = facade

    def confirm(self, **values):
        return self.facade.post_issue(**values)

    def return_stock(self, **values):
        return self.facade.return_issue(**values)
