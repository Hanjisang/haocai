from __future__ import annotations

from ..service import InventoryService


class MasterDataService:
    def __init__(self, facade: InventoryService):
        self.facade = facade

    def items(self, include_inactive: bool = False):
        return self.facade.list_items(not include_inactive)

    def locations(self, include_inactive: bool = False):
        return self.facade.list_locations(not include_inactive)

    def persons(self, include_inactive: bool = False):
        return self.facade.list_persons(not include_inactive)

    def categories(self, include_inactive: bool = False):
        return self.facade.list_categories(not include_inactive)
