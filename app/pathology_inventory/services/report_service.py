from __future__ import annotations

from ..reports import ReportExporter


class ReportService:
    def __init__(self, exporter: ReportExporter):
        self.exporter = exporter

    def inventory(self):
        return self.exporter.export_inventory()

    def inbound(self):
        return self.exporter.export_inbound_detail()

    def issue(self):
        return self.exporter.export_issue_detail()

    def alerts(self):
        return self.exporter.export_alerts()
