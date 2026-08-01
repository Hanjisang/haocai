from __future__ import annotations

from ..service import InventoryService


class InboundService:
    def __init__(self, facade: InventoryService):
        self.facade = facade

    def confirm(self, **values):
        return self.facade.post_inbound(**values)

    def reverse(self, **values):
        return self.facade.reverse_inbound(**values)
