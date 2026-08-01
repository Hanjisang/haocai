from __future__ import annotations

from ..service import InventoryService


class InventoryQueryService:
    def __init__(self, facade: InventoryService):
        self.facade = facade

    def stock(self, **filters):
        return self.facade.inventory(**filters)

    def flows(self, limit: int = 200):
        return self.facade.transactions(limit)

    def warnings(self):
        return self.facade.dashboard()
