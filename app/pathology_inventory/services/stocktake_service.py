from __future__ import annotations

from ..service import InventoryService


class StocktakeService:
    def __init__(self, facade: InventoryService):
        self.facade = facade

    def create(self, **values):
        return self.facade.create_stocktake(**values)

    def record_count(self, **values):
        return self.facade.update_stocktake_line(**values)

    def confirm(self, **values):
        return self.facade.confirm_stocktake(**values)

    def cancel(self, **values):
        return self.facade.cancel_stocktake(**values)
