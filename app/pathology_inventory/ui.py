from __future__ import annotations

import tkinter as tk
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__

from .config import AppPaths
from .master_data import ItemMasterWorkbook
from .database import format_milli
from .service import BusinessError, InventoryService
from .reports import ReportExporter


COLORS = {
    "nav": "#123A5A", "nav_active": "#1B597F", "accent": "#087565",
    "accent_dark": "#065C50", "bg": "#F4F7FA", "panel": "#FFFFFF",
    "text": "#17324D", "muted": "#52677A", "line": "#D7E2EA",
    "danger": "#B42318", "warning": "#8A5200", "success": "#126B4D",
}


class InventoryApp(tk.Tk):
    def __init__(self, title: str, service: InventoryService, paths: AppPaths):
        super().__init__()
        self.service = service
        self.paths = paths
        self.current_page = "首页"
        self.nav_buttons: dict[str, tk.Button] = {}
        self.title(title)
        self.geometry("1280x780")
        self.minsize(1080, 680)
        self.configure(bg=COLORS["bg"])
        self._configure_styles()
        self._build_shell()
        self.show_page("首页")

    def _configure_styles(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", background="white", fieldbackground="white",
                        foreground=COLORS["text"], rowheight=34, borderwidth=0,
                        font=("Microsoft YaHei UI", 10))
        style.configure("Treeview.Heading", background="#EAF0F5", foreground=COLORS["text"],
                        relief="flat", padding=(8, 9), font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Treeview", background=[("selected", "#D7EEE9")],
                  foreground=[("selected", COLORS["text"])])
        style.configure("TCombobox", padding=7, font=("Microsoft YaHei UI", 10))
        style.configure("TEntry", padding=7, font=("Microsoft YaHei UI", 10))
        style.configure("TScrollbar", arrowsize=14)

    def _build_shell(self) -> None:
        sidebar = tk.Frame(self, bg=COLORS["nav"], width=210)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=COLORS["nav"], height=105)
        brand.pack(fill="x")
        brand.pack_propagate(False)
        tk.Label(brand, text="PATH LAB", bg=COLORS["nav"], fg="#79E0CF",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=22, pady=(20, 3))
        tk.Label(brand, text="试剂耗材管理", bg=COLORS["nav"], fg="white",
                 font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w", padx=20)

        menus = ["首页", "基础资料", "入库管理", "领用管理", "库存管理", "盘点管理", "报表中心", "系统设置"]
        for label in menus:
            button = tk.Button(
                sidebar, text=f"     {label}", anchor="w", bd=0, relief="flat",
                bg=COLORS["nav"], fg="#D8E6F0", activebackground=COLORS["nav_active"],
                activeforeground="white", font=("Microsoft YaHei UI", 11),
                padx=18, pady=11, cursor="hand2", highlightthickness=2,
                highlightbackground=COLORS["nav"], highlightcolor="#79E0CF",
                command=lambda p=label: self.show_page(p),
            )
            button.pack(fill="x")
            self.nav_buttons[label] = button
        tk.Label(sidebar, text=f"本地单机版  ·  v{__version__}", bg=COLORS["nav"], fg="#8FA9BA",
                     font=("Microsoft YaHei UI", 9)).pack(side="bottom", pady=18)

        right = tk.Frame(self, bg=COLORS["bg"])
        right.pack(side="left", fill="both", expand=True)
        top = tk.Frame(right, bg="white", height=64, highlightthickness=1,
                       highlightbackground=COLORS["line"])
        top.pack(fill="x")
        top.pack_propagate(False)
        self.page_title = tk.Label(top, text="工作台", bg="white", fg=COLORS["text"],
                                   font=("Microsoft YaHei UI", 16, "bold"))
        self.page_title.pack(side="left", padx=28)
        tk.Label(top, text="●  数据仅保存在本机", bg="white", fg=COLORS["success"],
                 font=("Microsoft YaHei UI", 9)).pack(side="right", padx=(0, 25))
        tk.Label(top, text="本机管理员", bg="#E8F4F1", fg=COLORS["accent_dark"],
                 font=("Microsoft YaHei UI", 9, "bold"), padx=12, pady=6).pack(side="right", padx=12)

        self.content = tk.Frame(right, bg=COLORS["bg"])
        self.content.pack(fill="both", expand=True, padx=26, pady=22)

    def show_page(self, page: str) -> None:
        self.unbind_all("<Control-s>")
        self.current_page = page
        self.page_title.configure(text=page)
        for name, button in self.nav_buttons.items():
            button.configure(bg=COLORS["nav_active"] if name == page else COLORS["nav"],
                             highlightbackground="#79E0CF" if name == page else COLORS["nav"],
                             fg="white" if name == page else "#D8E6F0")
        for widget in self.content.winfo_children():
            widget.destroy()
        builders = {
            "首页": self._dashboard_page, "入库管理": self._inbound_page,
            "领用管理": self._issue_page, "库存管理": self._inventory_page,
            "盘点管理": self._stocktake_page,
            "库存流水": self._transactions_page, "基础资料": self._items_page,
            "报表中心": self._reports_page,
            "操作记录": self._audit_page, "数据备份": self._backup_page,
            "系统设置": self._settings_page,
        }
        builders[page]()

    def _panel(self, parent, **pack_options) -> tk.Frame:
        frame = tk.Frame(parent, bg=COLORS["panel"], highlightthickness=1,
                         highlightbackground=COLORS["line"])
        frame.pack(**pack_options)
        return frame

    def _header(self, parent, title: str, subtitle: str = "") -> tk.Frame:
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x", pady=(0, 16))
        left = tk.Frame(row, bg=parent.cget("bg"))
        left.pack(side="left")
        tk.Label(left, text=title, bg=parent.cget("bg"), fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(left, text=subtitle, bg=parent.cget("bg"), fg=COLORS["muted"],
                     font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(3, 0))
        return row

    def _primary_button(self, parent, text: str, command, **pack_options) -> tk.Button:
        btn = tk.Button(parent, text=text, command=command, bg=COLORS["accent"], fg="white",
                        activebackground=COLORS["accent_dark"], activeforeground="white",
                        bd=0, padx=18, pady=9, font=("Microsoft YaHei UI", 10, "bold"),
                        cursor="hand2", highlightthickness=2, highlightbackground=COLORS["accent"],
                        highlightcolor=COLORS["text"], takefocus=True)
        btn.pack(**pack_options)
        return btn

    def _secondary_button(self, parent, text: str, command, **pack_options) -> tk.Button:
        btn = tk.Button(parent, text=text, command=command, bg="white", fg=COLORS["text"],
                        activebackground="#ECF3F7", bd=1, relief="solid", padx=15, pady=8,
                        font=("Microsoft YaHei UI", 10), cursor="hand2", takefocus=True,
                        highlightthickness=2, highlightbackground="white", highlightcolor=COLORS["accent"])
        btn.pack(**pack_options)
        return btn

    def _module_metrics(self, data: list[tuple[str, int, str, str]]) -> None:
        cards = tk.Frame(self.content, bg=COLORS["bg"])
        cards.pack(fill="x", pady=(0, 16))
        for index, (name, value, unit, color) in enumerate(data):
            card = tk.Frame(cards, bg="white", highlightthickness=1,
                            highlightbackground=COLORS["line"], height=78)
            card.grid(row=0, column=index, sticky="nsew",
                      padx=(0 if index == 0 else 6, 0 if index == len(data) - 1 else 6))
            cards.grid_columnconfigure(index, weight=1)
            card.grid_propagate(False)
            tk.Frame(card, bg=color, width=4).pack(side="left", fill="y")
            body = tk.Frame(card, bg="white")
            body.pack(side="left", fill="both", expand=True, padx=13, pady=10)
            tk.Label(body, text=name, bg="white", fg=COLORS["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(anchor="w")
            value_row = tk.Frame(body, bg="white")
            value_row.pack(anchor="w")
            tk.Label(value_row, text=str(value), bg="white", fg=COLORS["text"],
                     font=("Segoe UI", 18, "bold")).pack(side="left")
            tk.Label(value_row, text=unit, bg="white", fg=COLORS["muted"],
                     font=("Microsoft YaHei UI", 8)).pack(side="left", padx=4, pady=(7, 0))

    def _export_report(self, kind: str, month: str | None = None,
                       manager: str = "本机管理员") -> None:
        month = month or date.today().strftime("%Y-%m")
        exporter = ReportExporter(self.service, self.paths)
        actions = {
            "ledger": ("病理科耗材二级台账", exporter.export_ledger),
            "issue": ("病理科耗材领用登记表", exporter.export_issue),
            "stocktake": ("病理科耗材月度盘点记录表", exporter.export_stocktake),
            "discrepancy": ("病理科耗材盘盈盘亏处理记录表", exporter.export_discrepancy),
            "inventory": ("实时库存表", lambda _m, _p: exporter.export_inventory()),
            "inbound_detail": ("入库明细表", lambda _m, _p: exporter.export_inbound_detail()),
            "issue_detail": ("领用明细表", lambda _m, _p: exporter.export_issue_detail()),
            "alerts": ("近效期和低库存表", lambda _m, _p: exporter.export_alerts()),
        }
        try:
            name, action = actions[kind]
            output = action(month, manager)
            self.service.record_export(name, self.service.validate_month(month), manager, output)
        except (BusinessError, OSError, ValueError) as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        self._show_export_success(output)

    def _show_export_success(self, output: Path) -> None:
        choice = messagebox.askyesnocancel(
            "导出成功", f"已生成：\n{output}\n\n是：打开文件　否：打开所在目录　取消：关闭",
            parent=self,
        )
        if choice is True:
            os.startfile(output)
        elif choice is False:
            os.startfile(output.parent)

    def _dashboard_page(self) -> None:
        metrics = self.service.dashboard()
        header = self._header(self.content, "今日概览", "库存、效期和安全库存状态一目了然")
        self._primary_button(header, "+ 新建入库", lambda: self.show_page("入库管理"), side="right")
        self._secondary_button(header, "新建领用", lambda: self.show_page("领用管理"),
                               side="right", padx=10)

        cards = tk.Frame(self.content, bg=COLORS["bg"])
        cards.pack(fill="x")
        data = [
            ("在库品种", metrics["item_count"], "种", COLORS["accent"]),
            ("在库批次", metrics["batch_count"], "批", "#3978C5"),
            ("90 天内到期", metrics["expiring"], "项", COLORS["warning"]),
            ("低库存", metrics["low_stock"], "项", COLORS["danger"]),
        ]
        for index, (name, value, unit, color) in enumerate(data):
            card = tk.Frame(cards, bg="white", highlightthickness=1,
                            highlightbackground=COLORS["line"], height=118)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 7, 0 if index == 3 else 7))
            cards.grid_columnconfigure(index, weight=1)
            card.grid_propagate(False)
            tk.Frame(card, bg=color, height=4).pack(fill="x")
            tk.Label(card, text=name, bg="white", fg=COLORS["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=18, pady=(15, 4))
            value_row = tk.Frame(card, bg="white")
            value_row.pack(anchor="w", padx=18)
            tk.Label(value_row, text=str(value), bg="white", fg=COLORS["text"],
                     font=("Segoe UI", 25, "bold")).pack(side="left")
            tk.Label(value_row, text=unit, bg="white", fg=COLORS["muted"],
                     font=("Microsoft YaHei UI", 9)).pack(side="left", padx=5, pady=(12, 0))

        lower = tk.Frame(self.content, bg=COLORS["bg"])
        lower.pack(fill="both", expand=True, pady=(20, 0))
        recent = self._panel(lower, side="left", fill="both", expand=True)
        right = self._panel(lower, side="left", fill="y", padx=(18, 0))
        right.configure(width=310)
        right.pack_propagate(False)
        tk.Label(recent, text="最近库存变动", bg="white", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", padx=18, pady=(16, 8))
        rows = self.service.transactions(8)
        if not rows:
            self._empty(recent, "还没有库存流水\n从新增入库开始建立批次库存")
        else:
            for row in rows:
                line = tk.Frame(recent, bg="white")
                line.pack(fill="x", padx=18, pady=7)
                color = COLORS["success"] if row["quantity_milli"] > 0 else COLORS["warning"]
                tk.Label(line, text=row["transaction_type"], bg="#EDF7F4" if row["quantity_milli"] > 0 else "#FFF4E6",
                         fg=color, font=("Microsoft YaHei UI", 8, "bold"), padx=8, pady=4).pack(side="left")
                tk.Label(line, text=f"{row['item_name']}  ·  批号 {row['batch_no']}", bg="white",
                         fg=COLORS["text"], font=("Microsoft YaHei UI", 9)).pack(side="left", padx=12)
                sign = "+" if row["quantity_milli"] > 0 else ""
                tk.Label(line, text=f"{sign}{format_milli(row['quantity_milli'])} {row['unit']}", bg="white",
                         fg=color, font=("Microsoft YaHei UI", 9, "bold")).pack(side="right")

        tk.Label(right, text="系统状态", bg="white", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", padx=18, pady=(16, 12))
        statuses = [("本地数据库", "运行正常"), ("过期冻结", f"{metrics['expired']} 项"),
                    ("数据目录", "已就绪")]
        for name, value in statuses:
            row = tk.Frame(right, bg="white")
            row.pack(fill="x", padx=18, pady=7)
            tk.Label(row, text="●", bg="white", fg=COLORS["success"] if value in ("运行正常", "已就绪") else COLORS["warning"]).pack(side="left")
            tk.Label(row, text=name, bg="white", fg=COLORS["muted"], font=("Microsoft YaHei UI", 9)).pack(side="left", padx=7)
            tk.Label(row, text=value, bg="white", fg=COLORS["text"], font=("Microsoft YaHei UI", 9, "bold")).pack(side="right")

    def _inbound_page(self) -> None:
        month = date.today().strftime("%Y-%m")
        metrics = self.service.inbound_statistics(month)
        header = self._header(self.content, "批次入库", "验收后立即过账，并生成不可修改的库存流水")
        self._primary_button(header, "导出本月台账", lambda: self._export_report("ledger"), side="right")
        self._secondary_button(header, "查看实时库存", lambda: self.show_page("库存管理"), side="right")
        self._module_metrics([
            ("本月入库单", metrics["document_count"], "单", COLORS["accent"]),
            ("入库品种", metrics["item_count"], "种", "#3978C5"),
            ("入库批次", metrics["batch_count"], "批", COLORS["warning"]),
            ("经办人数", metrics["operator_count"], "人", "#7A64C5"),
        ])
        panel = self._panel(self.content, fill="both", expand=True)
        form = tk.Frame(panel, bg="white")
        form.pack(anchor="n", fill="x", padx=35, pady=26)
        items = self.service.list_items()
        locations = self.service.list_locations()
        persons = self.service.list_persons()
        item_map = {f"{r['code']}  {r['name']}  / {r['unit']}": r["id"] for r in items}
        loc_map = {f"{r['code']}  {r['name']}": r["id"] for r in locations}
        person_map = {f"{r['code']}  {r['name']}  {r['position']}": r for r in persons}
        fields = {}
        self._form_title(form, "入库信息")
        fields["item"] = self._searchable_combo_field(
            form, "耗材（可输入名称或编码检索）*", list(item_map), 0, 0
        )
        fields["location"] = self._combo_field(form, "存放库位 *", list(loc_map), 0, 1)
        fields["batch"] = self._entry_field(form, "生产批号 *", 1, 0)
        fields["expiry"] = self._entry_field(form, "有效期 *", 1, 1)
        fields["expiry"].insert(0, (date.today() + timedelta(days=365)).isoformat())
        fields["quantity"] = self._entry_field(form, "实收数量 *", 2, 0)
        fields["source"] = self._entry_field(form, "一级库 / SPD 来源单号", 2, 1)
        fields["operator"] = self._combo_field(form, "验收经办人 *", list(person_map), 3, 0)
        fields["note"] = self._entry_field(form, "备注", 3, 1)
        fields["posted_at"] = self._entry_field(form, "入库时间 *", 4, 0)
        fields["posted_at"].insert(0, datetime.now().strftime("%Y-%m-%d %H:%M"))
        if loc_map:
            fields["location"].current(0)
        if person_map:
            default_index = next((i for i, row in enumerate(person_map.values())
                                  if row["name"] == "本机管理员"), 0)
            fields["operator"].current(default_index)

        actions = tk.Frame(form, bg="white")
        actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(24, 0))

        def submit():
            try:
                document = self.service.post_inbound(
                    item_id=item_map[fields["item"].get()], location_id=loc_map[fields["location"].get()],
                    batch_no=fields["batch"].get(), expiry_date=fields["expiry"].get(),
                    quantity=fields["quantity"].get(), source_no=fields["source"].get(),
                    operator=person_map[fields["operator"].get()]["name"], note=fields["note"].get(),
                    posted_at=fields["posted_at"].get(),
                )
            except (BusinessError, ValueError, KeyError) as exc:
                messagebox.showerror("无法过账", str(exc), parent=self)
                return
            messagebox.showinfo("入库成功", f"入库单 {document} 已过账，库存已更新。", parent=self)
            self.show_page("入库管理")

        self._primary_button(actions, "确认验收并过账", submit, side="right")
        tk.Label(form, text="过账后数量、批号和有效期不能直接修改；纠错需通过冲销流程。",
                 bg="#F1F7FA", fg=COLORS["muted"], font=("Microsoft YaHei UI", 9),
                 padx=14, pady=10).grid(row=11, column=0, columnspan=2, sticky="ew", pady=(18, 0))

    def _issue_page(self) -> None:
        month = date.today().strftime("%Y-%m")
        metrics = self.service.issue_statistics(month)
        header = self._header(self.content, "领用发放", "系统按近效期优先、同效期先进先出的规则自动分配批次")
        self._primary_button(header, "导出本月领用表", lambda: self._export_report("issue"), side="right")
        self._secondary_button(header, "领用退回", self._open_issue_return_dialog, side="right", padx=8)
        self._secondary_button(header, "查看库存", lambda: self.show_page("库存管理"), side="right")
        self._module_metrics([
            ("本月领用单", metrics["document_count"], "单", COLORS["accent"]),
            ("发放批次", metrics["allocation_count"], "批", "#3978C5"),
            ("领用品种", metrics["item_count"], "种", COLORS["warning"]),
            ("领用人数", metrics["recipient_count"], "人", "#7A64C5"),
        ])
        panel = self._panel(self.content, fill="both", expand=True)
        form = tk.Frame(panel, bg="white")
        form.pack(anchor="n", fill="x", padx=35, pady=26)
        items = self.service.list_items()
        persons = self.service.list_persons()
        item_map = {f"{r['code']}  {r['name']}  / {r['unit']}": r["id"] for r in items}
        person_map = {f"{r['code']}  {r['name']}  {r['position']}": r for r in persons}
        fields = {}
        self._form_title(form, "领用登记")
        fields["item"] = self._searchable_combo_field(
            form, "领用耗材（可输入名称或编码检索）*", list(item_map), 0, 0, span=2
        )
        fields["quantity"] = self._entry_field(form, "领用数量 *", 1, 0)
        fields["recipient"] = self._combo_field(form, "领用人 *", list(person_map), 1, 1)
        fields["position"] = self._entry_field(form, "岗位", 2, 0)
        fields["purpose"] = self._combo_field(form, "用途 / 使用环节 *",
                                               ["常规制片", "免疫组化", "特殊染色", "分子病理", "其他"], 2, 1)
        fields["operator"] = self._combo_field(form, "发放人 *", list(person_map), 3, 0)
        fields["signature"] = self._combo_field(form, "领用签认人", list(person_map), 3, 1)
        fields["note"] = self._entry_field(form, "备注", 4, 0, span=2)
        fields["posted_at"] = self._entry_field(form, "领用时间 *", 5, 0)
        fields["posted_at"].insert(0, datetime.now().strftime("%Y-%m-%d %H:%M"))
        fields["purpose"].current(0)
        if person_map:
            fields["recipient"].current(0)
            fields["signature"].current(0)
            default_index = next((i for i, row in enumerate(person_map.values())
                                  if row["name"] == "本机管理员"), 0)
            fields["operator"].current(default_index)

        def recipient_changed(*_):
            selected = fields["recipient"].get()
            if selected not in person_map:
                return
            person = person_map[selected]
            fields["position"].delete(0, "end")
            fields["position"].insert(0, person["position"])
            fields["signature"].set(selected)

        fields["recipient"].bind("<<ComboboxSelected>>", recipient_changed)
        recipient_changed()
        actions = tk.Frame(form, bg="white")
        actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(24, 0))

        def submit():
            try:
                document, allocations = self.service.post_issue(
                    item_id=item_map[fields["item"].get()], quantity=fields["quantity"].get(),
                    recipient=person_map[fields["recipient"].get()]["name"], position=fields["position"].get(),
                    purpose=fields["purpose"].get(), operator=person_map[fields["operator"].get()]["name"],
                    signature=person_map[fields["signature"].get()]["name"], note=fields["note"].get(),
                    posted_at=fields["posted_at"].get(),
                )
            except (BusinessError, ValueError, KeyError) as exc:
                messagebox.showerror("无法发放", str(exc), parent=self)
                return
            detail = "\n".join(f"批号 {a['batch_no']} · {a['location']} · {a['quantity']}" for a in allocations)
            messagebox.showinfo("发放成功", f"领用单 {document} 已完成。\n\n自动分配：\n{detail}", parent=self)
            self.show_page("领用管理")

        self._primary_button(actions, "发放并保存登记", submit, side="right")
        tk.Label(form, text="发放过账即扣减本机库存；已过期批次会自动排除，库存不足时禁止发放。",
                 bg="#F1F7FA", fg=COLORS["muted"], font=("Microsoft YaHei UI", 9),
                 padx=14, pady=10).grid(row=11, column=0, columnspan=2, sticky="ew", pady=(18, 0))

    def _open_issue_return_dialog(self) -> None:
        dialog = tk.Toplevel(self); dialog.title("领用退回"); dialog.geometry("520x300"); dialog.transient(self)
        form = tk.Frame(dialog); form.pack(fill="both", expand=True, padx=18, pady=18)
        fields = {}
        for row, (label, key) in enumerate((("原领用单号", "document"), ("退回数量", "quantity"), ("退回原因", "reason"))):
            tk.Label(form, text=label + "：").grid(row=row, column=0, sticky="e", padx=6, pady=8)
            entry = tk.Entry(form, width=42); entry.grid(row=row, column=1, sticky="ew", pady=8); fields[key] = entry
        def submit():
            try:
                with self.service.db.connect() as conn:
                    allocation = conn.execute("""SELECT a.id FROM biz_issue_allocation a JOIN biz_issue i ON i.id=a.issue_id
                        WHERE i.document_no=? ORDER BY a.id LIMIT 1""", (fields["document"].get().strip(),)).fetchone()
                if not allocation: raise BusinessError("原领用单不存在或没有批次明细")
                no = self.service.return_issue(document_no=fields["document"].get(), allocation_id=allocation[0],
                                                quantity=fields["quantity"].get(), reason=fields["reason"].get())
            except (BusinessError, ValueError) as exc:
                messagebox.showerror("退回失败", str(exc), parent=dialog); return
            dialog.destroy(); messagebox.showinfo("退回成功", f"已生成领用退回单：{no}", parent=self); self.show_page("领用发放")
        self._primary_button(dialog, "确认退回", submit, side="right", padx=18, pady=12)

    def _inventory_page(self) -> None:
        metrics = self.service.inventory_statistics()
        header = self._header(self.content, "实时库存", "按耗材、批号、有效期和库位独立核算")
        self._primary_button(header, "导出盘点表", lambda: self._export_report("stocktake"), side="right")
        search = ttk.Entry(header, width=26)
        search.pack(side="right", padx=(8, 0))
        tk.Label(header, text="搜索", bg=COLORS["bg"], fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(side="right")
        self._module_metrics([
            ("在库品种", metrics["item_count"], "种", COLORS["accent"]),
            ("在库批次", metrics["batch_count"], "批", "#3978C5"),
            ("存放库位", metrics["location_count"], "处", "#7A64C5"),
            ("90天内到期", metrics["expiring_count"], "项", COLORS["warning"]),
        ])
        panel = self._panel(self.content, fill="both", expand=True)
        columns = [
            ("code", "耗材编码", 95), ("name", "耗材名称", 150), ("spec", "规格", 145),
            ("batch", "批号", 110), ("expiry", "有效期", 105), ("days", "剩余天数", 85),
            ("qty", "可用库存", 90), ("unit", "单位", 55), ("location", "存放库位", 150),
        ]
        tree = self._tree(panel, columns)
        tree.tag_configure("warning", foreground=COLORS["warning"])
        tree.tag_configure("danger", foreground=COLORS["danger"])

        def load(*_):
            for row in tree.get_children():
                tree.delete(row)
            for row in self.service.inventory(search.get()):
                tag = "danger" if row["days_left"] < 0 else "warning" if row["days_left"] <= 90 else ""
                tree.insert("", "end", values=(row["code"], row["name"], row["specification"],
                            row["batch_no"], row["expiry_date"], row["days_left"],
                            format_milli(row["quantity_milli"]), row["unit"], row["location_name"]),
                            tags=(tag,) if tag else ())
        search.bind("<KeyRelease>", load)
        load()

    def _stocktake_page(self) -> None:
        month = date.today().strftime("%Y-%m")
        metrics = self.service.stocktake_statistics(month)
        header = self._header(self.content, "盘点与差异", "查看本月盘点范围、差异数量和待处理事项")
        self._primary_button(header, "导出盘盈盘亏表", lambda: self._export_report("discrepancy"), side="right")
        self._primary_button(header, "开始盘存", self._open_stocktake_dialog, side="right", padx=8)
        self._secondary_button(header, "导出盘点表", lambda: self._export_report("stocktake"), side="right", padx=10)
        self._module_metrics([
            ("待盘点批次", metrics["inventory_count"], "批", "#3978C5"),
            ("本月差异", metrics["discrepancy_count"], "项", COLORS["warning"]),
            ("盘盈 / 盘亏", f"{metrics['surplus_count']} / {metrics['shortage_count']}", "项", "#7A64C5"),
            ("待处理", metrics["pending_count"], "项", COLORS["danger"]),
        ])
        panel = self._panel(self.content, fill="both", expand=True)
        columns = [
            ("date", "发现日期", 105), ("item", "耗材名称", 145), ("spec", "规格", 130),
            ("batch", "批号", 105), ("book", "账面数量", 85), ("actual", "实盘数量", 85),
            ("difference", "差异数量", 85), ("type", "差异类型", 80),
            ("reason", "差异原因", 150), ("status", "处理状态", 90),
        ]
        tree = self._tree(panel, columns)
        for row in self.service.discrepancy_report(month):
            tree.insert("", "end", values=(
                row["discovered_at"][:10], row["item_name"], row["specification"],
                row["batch_no"], format_milli(row["book_milli"]),
                format_milli(row["actual_milli"]), format_milli(row["difference_milli"]),
                row["difference_type"], row["reason"], row["status"],
            ))

    def _open_stocktake_dialog(self) -> None:
        rows = self.service.stocktake_candidates()
        if not rows:
            messagebox.showinfo("暂无库存", "当前没有可盘存的在库批次。", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("开始盘存")
        dialog.geometry("1100x650")
        dialog.transient(self)
        try:
            stocktake_id, document_no = self.service.create_stocktake(month=date.today().strftime("%Y-%m"))
            with self.service.db.connect() as conn:
                line_ids = [row["id"] for row in conn.execute(
                    "SELECT id FROM biz_stocktake_line WHERE stocktake_id=? ORDER BY id", (stocktake_id,)
                ).fetchall()]
        except BusinessError as exc:
            dialog.destroy(); messagebox.showerror("无法创建盘点单", str(exc), parent=self); return
        dialog.protocol("WM_DELETE_WINDOW", lambda: (self.service.cancel_stocktake(stocktake_id=stocktake_id), dialog.destroy()))
        top = tk.Frame(dialog); top.pack(fill="x", padx=12, pady=10)
        tk.Label(top, text=f"共读取 {len(rows)} 个库存批次。请填写实盘数量；有盘盈或盘亏时必须填写原因。", anchor="w").pack(side="left")
        body = tk.Frame(dialog); body.pack(fill="both", expand=True, padx=12)
        headers = ["耗材", "批号", "库位", "账面数量", "实盘数量", "差异原因"]
        for col, title in enumerate(headers): tk.Label(body, text=title, width=(24, 16, 16, 12, 12, 34), anchor="w").grid(row=0, column=col, padx=4, pady=4)
        editors = []
        for index, (row, line_id) in enumerate(zip(rows, line_ids), start=1):
            tk.Label(body, text=row["name"], width=24, anchor="w").grid(row=index, column=0, padx=4, pady=2)
            tk.Label(body, text=row["batch_no"], width=16, anchor="w").grid(row=index, column=1, padx=4, pady=2)
            tk.Label(body, text=row["location_name"], width=16, anchor="w").grid(row=index, column=2, padx=4, pady=2)
            tk.Label(body, text=format_milli(row["quantity_milli"]), width=12, anchor="e").grid(row=index, column=3, padx=4, pady=2)
            actual = tk.Entry(body, width=12); actual.insert(0, format_milli(row["quantity_milli"])); actual.grid(row=index, column=4, padx=4, pady=2)
            reason = tk.Entry(body, width=34); reason.grid(row=index, column=5, padx=4, pady=2)
            editors.append((line_id, actual, reason))
        def save():
            lines = []
            try:
                for line_id, actual, reason in editors:
                    self.service.update_stocktake_line(line_id=line_id, actual=actual.get(), reason=reason.get())
                document = self.service.confirm_stocktake(stocktake_id=stocktake_id)
            except (BusinessError, ValueError) as exc:
                messagebox.showerror("盘存失败", str(exc), parent=dialog); return
            dialog.destroy(); messagebox.showinfo("盘存完成", f"盘存单 {document} 已保存，差异已生成库存流水。", parent=self); self.show_page("盘点差异")
        self._primary_button(dialog, "保存盘存结果", save, side="right", padx=12, pady=10)

    def _transactions_page(self) -> None:
        header = self._header(self.content, "库存流水", "每一次库存变化均保留过账前后数量和来源单据")
        self._primary_button(header, "导出库存流水", self._export_transactions, side="right")
        panel = self._panel(self.content, fill="both", expand=True)
        columns = [
            ("time", "发生时间", 145), ("type", "类型", 65), ("doc", "业务单号", 130),
            ("item", "耗材", 135), ("batch", "批号", 100), ("location", "库位", 135),
            ("change", "变动", 75), ("before", "变动前", 75), ("after", "变动后", 75),
            ("operator", "经办人", 90),
        ]
        tree = self._tree(panel, columns)
        for row in self.service.transactions():
            tree.insert("", "end", values=(row["occurred_at"].replace("T", " "), row["transaction_type"],
                        row["document_no"], row["item_name"], row["batch_no"], row["location_name"],
                        format_milli(row["quantity_milli"]), format_milli(row["before_milli"]),
                        format_milli(row["after_milli"]), row["operator"]))

    def _export_transactions(self) -> None:
        try:
            output = ReportExporter(self.service, self.paths).export_transactions("本机管理员")
            self.service.record_export("库存流水", "", "本机管理员", output)
        except (BusinessError, OSError, ValueError) as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        self._show_export_success(output)

    def _items_page(self) -> None:
        header = self._header(self.content, "基础资料维护", "统一维护耗材、人员和库位，业务表单自动使用最新可用选项")
        self._primary_button(header, "+ 新增耗材", self._open_add_item, side="right")
        self._secondary_button(header, "导出耗材", self._export_item_master, side="right", padx=8)
        self._secondary_button(header, "导入耗材", self._import_item_master, side="right", padx=8)
        self._secondary_button(header, "+ 新增人员", self._open_add_person, side="right", padx=8)
        self._secondary_button(header, "+ 新增库位", self._open_add_location, side="right")
        panel = self._panel(self.content, fill="both", expand=True)
        notebook = ttk.Notebook(panel)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)
        item_tab = tk.Frame(notebook, bg="white")
        person_tab = tk.Frame(notebook, bg="white")
        location_tab = tk.Frame(notebook, bg="white")
        notebook.add(item_tab, text="  耗材资料  ")
        notebook.add(person_tab, text="  人员资料  ")
        notebook.add(location_tab, text="  库位资料  ")

        item_actions = tk.Frame(item_tab, bg="white")
        item_actions.pack(fill="x", padx=10, pady=(10, 0))
        person_actions = tk.Frame(person_tab, bg="white")
        person_actions.pack(fill="x", padx=10, pady=(10, 0))
        location_actions = tk.Frame(location_tab, bg="white")
        location_actions.pack(fill="x", padx=10, pady=(10, 0))

        item_columns = [
            ("checked", "选择", 48), ("code", "编码", 100), ("name", "名称", 165), ("spec", "规格", 165),
             ("manufacturer", "生产厂家", 140), ("category", "分类", 100), ("unit", "单位", 60), ("price", "参考单价", 85),
            ("safety", "安全库存", 90), ("target", "目标库存", 90), ("warning", "预警天数", 80), ("status", "状态", 70),
        ]
        item_tree = self._tree(item_tab, item_columns)
        items_by_id = {}
        for row in self.service.list_items(active_only=False):
            items_by_id[row["id"]] = row
            item_tree.insert("", "end", iid=str(row["id"]), values=("☐", row["code"], row["name"], row["specification"],
                               row["manufacturer"], row["category"], row["unit"], format_milli(row["unit_price_milli"]),
                               format_milli(row["safety_stock_milli"]), format_milli(row["target_stock_milli"]),
                              row["expiry_warning_days"], "启用" if row["active"] else "停用"))

        person_columns = [
            ("checked", "选择", 48), ("code", "人员编码", 120), ("name", "姓名", 160), ("position", "岗位", 180),
            ("type", "人员类别", 150), ("status", "状态", 100),
        ]
        person_tree = self._tree(person_tab, person_columns)
        persons_by_id = {}
        for row in self.service.list_persons(active_only=False):
            persons_by_id[row["id"]] = row
            person_tree.insert("", "end", iid=str(row["id"]), values=("☐", row["code"], row["name"], row["position"],
                                row["person_type"], "启用" if row["active"] else "停用"))

        location_columns = [
            ("checked", "选择", 48), ("code", "库位编码", 130), ("name", "库位名称", 220),
            ("area", "所属区域", 200), ("status", "状态", 100),
        ]
        location_tree = self._tree(location_tab, location_columns)
        locations_by_id = {}
        for row in self.service.list_locations(active_only=False):
            locations_by_id[row["id"]] = row
            location_tree.insert("", "end", iid=str(row["id"]), values=("☐", row["code"], row["name"], row["area"],
                                   "启用" if row["active"] else "停用"))

        def selected(tree, records, label):
            chosen = tree.selection()
            if not chosen:
                messagebox.showwarning("请选择记录", f"请先选择一条{label}资料。", parent=self)
                return None
            return records[int(chosen[0])]

        def add_bulk_controls(actions, tree, records, kind, label, edit):
            checked: set[str] = set()

            def refresh_marks():
                for iid in tree.get_children():
                    tree.set(iid, "checked", "☑" if iid in checked else "☐")

            def toggle_mark(event):
                if tree.identify_column(event.x) != "#1":
                    return
                iid = tree.identify_row(event.y)
                if not iid:
                    return
                if iid in checked:
                    checked.remove(iid)
                else:
                    checked.add(iid)
                refresh_marks()
                return "break"

            def checked_ids() -> list[int]:
                if not checked:
                    messagebox.showwarning("请选择资料", f"请勾选至少一条{label}资料。", parent=self)
                    return []
                return [int(iid) for iid in checked]

            def update_active(active: bool):
                ids = checked_ids()
                if not ids:
                    return
                verb = "启用" if active else "停用"
                if not messagebox.askyesno(f"确认{verb}", f"确定{verb}已勾选的 {len(ids)} 条{label}资料吗？", parent=self):
                    return
                try:
                    self.service.set_many_active(kind, ids, active)
                except BusinessError as exc:
                    messagebox.showerror(f"无法{verb}", str(exc), parent=self)
                    return
                self.show_page("基础资料")

            def delete_checked():
                ids = checked_ids()
                if not ids:
                    return
                if not messagebox.askyesno("确认删除", f"确定删除已勾选的 {len(ids)} 条{label}资料吗？", parent=self):
                    return
                try:
                    self.service.delete_many_master_data(kind, ids)
                except BusinessError as exc:
                    messagebox.showerror("无法删除", str(exc), parent=self)
                    return
                self.show_page("基础资料")

            tree.bind("<Button-1>", toggle_mark, add="+")
            self._secondary_button(actions, "全选", lambda: (checked.update(tree.get_children()), refresh_marks()), side="left")
            self._secondary_button(actions, "反选", lambda: (checked.symmetric_difference_update(tree.get_children()), refresh_marks()), side="left", padx=8)
            self._primary_button(actions, "启用", lambda: update_active(True), side="left")
            self._secondary_button(actions, "停用", lambda: update_active(False), side="left", padx=8)
            self._secondary_button(actions, "删除勾选", delete_checked, side="left")
            self._secondary_button(actions, "编辑选中", lambda: edit(selected(tree, records, label)), side="right")

        add_bulk_controls(item_actions, item_tree, items_by_id, "item", "耗材", self._open_add_item)
        add_bulk_controls(person_actions, person_tree, persons_by_id, "person", "人员", self._open_add_person)
        add_bulk_controls(location_actions, location_tree, locations_by_id, "location", "库位", self._open_add_location)

    def _export_item_master(self) -> None:
        target = filedialog.asksaveasfilename(
            parent=self, title="导出耗材基础资料", initialfile="耗材基础资料.xlsx",
            defaultextension=".xlsx", filetypes=[("Excel 工作簿", "*.xlsx")],
        )
        if not target:
            return
        try:
            output = ItemMasterWorkbook.export(
                self.service.list_items(active_only=False), Path(target)
            )
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        messagebox.showinfo("导出成功", f"已生成：\n{output}", parent=self)

    def _import_item_master(self) -> None:
        source = filedialog.askopenfilename(
            parent=self, title="导入耗材基础资料", filetypes=[("Excel 文件", "*.xlsx *.xls")],
        )
        if not source:
            return
        if not messagebox.askyesno("确认导入", "将按耗材编码新增或更新基础资料，是否继续？", parent=self):
            return
        try:
            if Path(source).suffix.lower() == ".xls":
                inserted, skipped = ItemMasterWorkbook.import_v7pis_xls(Path(source), self.service)
                updated = 0
            else:
                inserted, updated = ItemMasterWorkbook.import_items(Path(source), self.service)
                skipped = 0
        except (BusinessError, OSError, ValueError) as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        messagebox.showinfo("导入完成", f"新增 {inserted} 条，跳过已有 {skipped} 条。", parent=self)
        self.show_page("基础资料")

    def _audit_page(self) -> None:
        self._header(self.content, "操作记录", "关键业务操作按人员、时间和对象留痕")
        panel = self._panel(self.content, fill="both", expand=True)
        columns = [("time", "操作时间", 150), ("operator", "操作人", 100), ("action", "动作", 100),
                   ("type", "对象类型", 95), ("no", "业务编号", 140), ("detail", "详情", 320)]
        tree = self._tree(panel, columns)
        for row in self.service.audits():
            tree.insert("", "end", values=(row["occurred_at"].replace("T", " "), row["operator"],
                        row["action"], row["object_type"], row["object_no"], row["detail"]))

    def _reports_page(self) -> None:
        header = self._header(self.content, "报表中心", "库存、入库、领用、流水、盘点和预警报表统一导出")
        self._secondary_button(header, "打开导出目录", lambda: os.startfile(self.paths.exports), side="right")
        panel = self._panel(self.content, fill="both", expand=True)
        controls = tk.Frame(panel, bg="white")
        controls.pack(fill="x", padx=28, pady=(24, 16))
        tk.Label(controls, text="导出月份", bg="white", fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w")
        month_entry = ttk.Entry(controls, width=16)
        month_entry.insert(0, date.today().strftime("%Y-%m"))
        month_entry.grid(row=1, column=0, sticky="w", pady=(5, 0))
        tk.Label(controls, text="管理员 / 经办人", bg="white", fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).grid(row=0, column=1, sticky="w", padx=(20, 0))
        persons = self.service.list_persons()
        manager_map = {f"{r['code']}  {r['name']}  {r['position']}": r for r in persons}
        manager_entry = ttk.Combobox(controls, values=list(manager_map), state="readonly", width=25)
        if manager_map:
            default_index = next((i for i, row in enumerate(manager_map.values())
                                  if row["name"] == "本机管理员"), 0)
            manager_entry.current(default_index)
        manager_entry.grid(row=1, column=1, sticky="w", padx=(20, 0), pady=(5, 0))

        exporter = ReportExporter(self.service, self.paths)

        def run_export(kind: str):
            month = month_entry.get()
            manager = manager_map[manager_entry.get()]["name"]
            actions = {
                "ledger": ("病理科耗材二级台账", exporter.export_ledger),
                "issue": ("病理科耗材领用登记表", exporter.export_issue),
                "stocktake": ("病理科耗材月度盘点记录表", exporter.export_stocktake),
                "discrepancy": ("病理科耗材盘盈盘亏处理记录表", exporter.export_discrepancy),
                "inventory": ("实时库存表", lambda _m, _p: exporter.export_inventory()),
                "inbound_detail": ("入库明细表", lambda _m, _p: exporter.export_inbound_detail()),
                "issue_detail": ("领用明细表", lambda _m, _p: exporter.export_issue_detail()),
                "alerts": ("近效期和低库存表", lambda _m, _p: exporter.export_alerts()),
            }
            try:
                name, action = actions[kind]
                output = action(month, manager)
                self.service.record_export(name, self.service.validate_month(month), manager, output)
            except (BusinessError, OSError, ValueError) as exc:
                messagebox.showerror("导出失败", str(exc), parent=self)
                return
            self._show_export_success(output)

        def run_all():
            try:
                manager = manager_map[manager_entry.get()]["name"]
                outputs = exporter.export_all(month_entry.get(), manager)
            except (BusinessError, OSError, ValueError) as exc:
                messagebox.showerror("导出失败", str(exc), parent=self)
                return
            choice = messagebox.askyesno("月度归档四表已生成",
                f"已生成二级台账、领用登记表、月度盘点表、盘盈盘亏处理表，共 {len(outputs)} 份。\n\n是否打开归档目录？",
                parent=self)
            if choice:
                os.startfile(outputs[0].parent)

        toolbar = tk.Frame(panel, bg="#EDF6F4", highlightthickness=1, highlightbackground="#BBD8D1")
        toolbar.pack(fill="x", padx=28, pady=(0, 14))
        archive_text = tk.Frame(toolbar, bg="#EDF6F4"); archive_text.pack(side="left", fill="x", expand=True, padx=16, pady=12)
        tk.Label(archive_text, text="月度归档四表", bg="#EDF6F4", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        tk.Label(archive_text, text="二级台账、领用登记表、月度盘点表、盘盈盘亏处理表",
                 bg="#EDF6F4", fg=COLORS["muted"], font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(3, 0))
        self._primary_button(toolbar, "一键导出月度归档四表", run_all, side="right", padx=14, pady=12)

        report_list = tk.Frame(panel, bg="white", highlightthickness=1, highlightbackground=COLORS["line"])
        report_list.pack(fill="both", expand=True, padx=28, pady=(0, 24))
        list_header = tk.Frame(report_list, bg="#EAF0F5")
        list_header.pack(fill="x")
        tk.Label(list_header, text="报表名称与用途", bg="#EAF0F5", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=16, pady=10)
        tk.Label(list_header, text="操作", bg="#EAF0F5", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="right", padx=28)
        report_body = tk.Frame(report_list, bg="white")
        report_body.pack(fill="both", expand=True)
        report_body.grid_columnconfigure(0, weight=1, uniform="reports")
        report_body.grid_columnconfigure(1, weight=1, uniform="reports")
        reports = [
            ("实时库存表", "导出当前全部批次库存和状态。", "inventory"),
            ("入库明细表", "导出全部入库单及批次明细。", "inbound_detail"),
            ("领用明细表", "导出实际分配批次、领用人和用途。", "issue_detail"),
            ("库存流水表", "导出全部库存变动流水和关联业务单号。", "transactions"),
            ("近效期和低库存表", "导出近效期、已过期和低库存预警。", "alerts"),
            ("二级台账", "从库存流水导出入库、领用、库存余额与经办信息。", "ledger"),
            ("领用登记表", "按实际发放批次导出领用人、用途及双方签认。", "issue"),
            ("月度盘点表", "自动带出当前批次账面库存，实盘数量留待盘点填写。", "stocktake"),
            ("盘盈盘亏处理表", "导出已登记差异；本月无差异时生成原格式空表。", "discrepancy"),
        ]
        for index, (title, description, kind) in enumerate(reports):
            row = tk.Frame(report_body, bg="white", highlightthickness=1, highlightbackground=COLORS["line"])
            row.grid(row=index // 2, column=index % 2, sticky="nsew", padx=4, pady=4)
            report_body.grid_rowconfigure(index // 2, weight=1)
            action = self._export_transactions if kind == "transactions" else lambda k=kind: run_export(k)
            self._secondary_button(row, "导出", action, side="right", padx=10, pady=7)
            text = tk.Frame(row, bg="white"); text.pack(side="left", fill="x", expand=True, padx=12, pady=7)
            tk.Label(text, text=title, bg="white", fg=COLORS["text"],
                     font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
            tk.Label(text, text=description, bg="white", fg=COLORS["muted"],
                     justify="left", wraplength=420, font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(2, 0))

    def _settings_page(self) -> None:
        self._header(self.content, "系统设置", "数据备份、操作记录和本机运行信息")
        panel = self._panel(self.content, fill="both", expand=True)
        actions = tk.Frame(panel, bg="white")
        actions.pack(fill="x", padx=30, pady=30)
        self._primary_button(actions, "立即备份", lambda: self.show_page("数据备份"), side="left")
        self._secondary_button(actions, "查看操作记录", lambda: self.show_page("操作记录"), side="left", padx=12)
        self._secondary_button(actions, "打开数据目录", lambda: os.startfile(self.paths.data), side="left")
        health = self.service.db.health_check()
        tk.Label(panel, text=f"数据库版本：{health['schema_version']}　完整性：{health['integrity']}　外键异常：{len(health['foreign_keys'])}",
                 bg="white", fg=COLORS["muted"], font=("Microsoft YaHei UI", 10)).pack(anchor="w", padx=30)

    def _backup_page(self) -> None:
        header = self._header(self.content, "数据备份", "生成可独立恢复的 SQLite 数据库副本")
        panel = self._panel(self.content, fill="both", expand=True)
        inner = tk.Frame(panel, bg="white")
        inner.pack(fill="x", padx=38, pady=34)
        tk.Label(inner, text="本地数据库", bg="white", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        tk.Label(inner, text=str(self.paths.database), bg="white", fg=COLORS["muted"],
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(7, 22))
        info = tk.Frame(inner, bg="#F1F7FA")
        info.pack(fill="x", pady=(0, 22))
        tk.Label(info, text="建议每天下班前备份，并将备份文件复制到医院批准的安全存储介质。",
                 bg="#F1F7FA", fg=COLORS["text"], font=("Microsoft YaHei UI", 9),
                 padx=15, pady=13).pack(anchor="w")

        def backup_default():
            filename = f"病理科耗材备份_{date.today().strftime('%Y%m%d')}.db"
            destination = self.paths.backups / filename
            self.service.backup(destination)
            messagebox.showinfo("备份完成", f"备份已保存到：\n{destination}", parent=self)

        def backup_as():
            target = filedialog.asksaveasfilename(parent=self, title="保存数据库备份",
                                                  initialfile=f"病理科耗材备份_{date.today().strftime('%Y%m%d')}.db",
                                                  defaultextension=".db", filetypes=[("SQLite 数据库", "*.db")])
            if target:
                self.service.backup(Path(target))
                messagebox.showinfo("备份完成", f"备份已保存到：\n{target}", parent=self)

        row = tk.Frame(inner, bg="white")
        row.pack(anchor="w")
        self._primary_button(row, "立即备份", backup_default, side="left")
        self._secondary_button(row, "另存为…", backup_as, side="left", padx=12)

    def _open_add_person(self, existing=None) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("编辑人员" if existing else "新增人员")
        dialog.geometry("650x430")
        dialog.resizable(False, False)
        dialog.configure(bg="white")
        dialog.transient(self)
        dialog.grab_set()
        container = tk.Frame(dialog, bg="white")
        container.pack(fill="both", expand=True, padx=28, pady=22)
        self._form_title(container, "编辑人员资料" if existing else "新增人员资料")
        f = {}
        f["code"] = self._entry_field(container, "人员编码 *", 0, 0)
        existing_numbers = []
        for person in self.service.list_persons(active_only=False):
            try:
                existing_numbers.append(int(person["code"].split("-")[-1]))
            except ValueError:
                pass
        f["code"].insert(0, existing["code"] if existing else f"RY-{max(existing_numbers, default=0) + 1:04d}")
        f["name"] = self._entry_field(container, "姓名 *", 0, 1)
        f["position"] = self._entry_field(container, "岗位", 1, 0)
        f["type"] = self._combo_field(
            container, "人员类别", ["科室人员", "耗材管理员", "科室负责人", "盘点人", "复核人", "审计人员"], 1, 1
        )
        f["type"].current(0)
        if existing:
            f["name"].insert(0, existing["name"])
            f["position"].insert(0, existing["position"])
            f["type"].set(existing["person_type"])
        tk.Label(container, text="保存后，该人员会出现在验收、领用、发放、签认及报表经办人的下拉列表中。",
                 bg="#F1F7FA", fg=COLORS["muted"], font=("Microsoft YaHei UI", 9),
                 padx=14, pady=11).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        actions = tk.Frame(container, bg="white")
        actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(24, 0))

        def save():
            try:
                if existing:
                    self.service.update_person(person_id=existing["id"], code=f["code"].get(), name=f["name"].get(),
                                               position=f["position"].get(), person_type=f["type"].get(), active=bool(existing["active"]))
                else:
                    self.service.add_person(code=f["code"].get(), name=f["name"].get(),
                                            position=f["position"].get(), person_type=f["type"].get())
            except BusinessError as exc:
                messagebox.showerror("无法保存", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.show_page("基础资料")

        self._secondary_button(actions, "取消", dialog.destroy, side="left", padx=(0, 10))
        self._primary_button(actions, "保存修改" if existing else "保存人员", save, side="left")

    def _open_add_location(self, existing=None) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("编辑库位" if existing else "新增库位")
        dialog.geometry("650x430")
        dialog.resizable(False, False)
        dialog.configure(bg="white")
        dialog.transient(self)
        dialog.grab_set()
        container = tk.Frame(dialog, bg="white")
        container.pack(fill="both", expand=True, padx=28, pady=22)
        self._form_title(container, "编辑库位资料" if existing else "新增库位资料")
        f = {}
        f["code"] = self._entry_field(container, "库位编码 *", 0, 0)
        f["name"] = self._entry_field(container, "库位名称 *", 0, 1)
        f["area"] = self._entry_field(container, "所属区域", 1, 0, span=2)
        if existing:
            f["code"].insert(0, existing["code"])
            f["name"].insert(0, existing["name"])
            f["area"].insert(0, existing["area"])
        tk.Label(container, text="保存后，该库位会立即出现在入库存放库位等业务下拉列表中。",
                 bg="#F1F7FA", fg=COLORS["muted"], font=("Microsoft YaHei UI", 9),
                 padx=14, pady=11).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        actions = tk.Frame(container, bg="white")
        actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(24, 0))

        def save():
            try:
                if existing:
                    self.service.update_location(location_id=existing["id"], code=f["code"].get(), name=f["name"].get(),
                                                 area=f["area"].get(), active=bool(existing["active"]))
                else:
                    self.service.add_location(code=f["code"].get(), name=f["name"].get(), area=f["area"].get())
            except BusinessError as exc:
                messagebox.showerror("无法保存", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.show_page("基础资料")

        self._secondary_button(actions, "取消", dialog.destroy, side="left", padx=(0, 10))
        self._primary_button(actions, "保存修改" if existing else "保存库位", save, side="left")

    def _open_add_item(self, existing=None) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("编辑耗材" if existing else "新增耗材")
        dialog.geometry("670x640")
        dialog.resizable(False, False)
        dialog.configure(bg="white")
        dialog.transient(self)
        dialog.grab_set()
        container = tk.Frame(dialog, bg="white")
        container.pack(fill="both", expand=True, padx=28, pady=22)
        self._form_title(container, "编辑耗材基础资料" if existing else "新增耗材基础资料")
        f = {}
        f["code"] = self._entry_field(container, "耗材编码 *", 0, 0)
        f["name"] = self._entry_field(container, "耗材名称 *", 0, 1)
        f["spec"] = self._entry_field(container, "规格型号", 1, 0)
        f["manufacturer"] = self._entry_field(container, "生产厂家", 1, 1)
        f["category"] = self._entry_field(container, "分类", 2, 0)
        f["category"].insert(0, "常规耗材")
        f["unit"] = self._entry_field(container, "基础单位 *", 2, 1)
        f["safety"] = self._entry_field(container, "安全库存", 3, 0)
        f["target"] = self._entry_field(container, "目标库存", 3, 1)
        f["warning"] = self._entry_field(container, "近效期预警天数", 4, 0)
        f["price"] = self._entry_field(container, "参考单价（元）", 4, 1)
        f["warning"].insert(0, str(existing["expiry_warning_days"]) if existing else "90")
        if existing:
            f["code"].insert(0, existing["code"])
            f["name"].insert(0, existing["name"])
            f["spec"].insert(0, existing["specification"])
            f["manufacturer"].insert(0, existing["manufacturer"])
            f["category"].delete(0, "end")
            f["category"].insert(0, existing["category"])
            f["unit"].insert(0, existing["unit"])
            f["safety"].insert(0, format_milli(existing["safety_stock_milli"]))
            f["target"].insert(0, format_milli(existing["target_stock_milli"]))
            f["price"].insert(0, format_milli(existing["unit_price_milli"]))
        actions = tk.Frame(container, bg="white")
        actions.grid(row=10, column=0, columnspan=2, sticky="e", pady=(25, 0))

        def save():
            try:
                values = dict(code=f["code"].get(), name=f["name"].get(), specification=f["spec"].get(),
                              manufacturer=f["manufacturer"].get(), category=f["category"].get(), unit=f["unit"].get(),
                              safety_stock=f["safety"].get(), target_stock=f["target"].get(),
                              warning_days=int(f["warning"].get()), unit_price=f["price"].get())
                if existing:
                    self.service.update_item(item_id=existing["id"], active=bool(existing["active"]), **values)
                else:
                    self.service.add_item(**values)
            except (BusinessError, ValueError) as exc:
                messagebox.showerror("无法保存", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.show_page("基础资料")
        self._secondary_button(actions, "取消", dialog.destroy, side="left", padx=(0, 10))
        self._primary_button(actions, "保存修改" if existing else "保存耗材", save, side="left")

    @staticmethod
    def _form_title(parent, text: str) -> None:
        tk.Label(parent, text=text, bg="white", fg=COLORS["text"],
                 font=("Microsoft YaHei UI", 13, "bold")).grid(row=0, column=0, columnspan=2,
                                                                  sticky="w", pady=(0, 16))
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_columnconfigure(1, weight=1)

    @staticmethod
    def _entry_field(parent, label: str, row: int, column: int, span: int = 1) -> ttk.Entry:
        offset = row + 1
        holder = tk.Frame(parent, bg="white")
        holder.grid(row=offset, column=column, columnspan=span, sticky="ew",
                    padx=(0 if column == 0 else 12, 12 if column == 0 and span == 1 else 0), pady=8)
        tk.Label(holder, text=label, bg="white", fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 5))
        entry = ttk.Entry(holder)
        entry.pack(fill="x")
        return entry

    @staticmethod
    def _combo_field(parent, label: str, values: list[str], row: int, column: int,
                     span: int = 1) -> ttk.Combobox:
        offset = row + 1
        holder = tk.Frame(parent, bg="white")
        holder.grid(row=offset, column=column, columnspan=span, sticky="ew",
                    padx=(0 if column == 0 else 12, 12 if column == 0 and span == 1 else 0), pady=8)
        tk.Label(holder, text=label, bg="white", fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 5))
        combo = ttk.Combobox(holder, values=values, state="readonly")
        combo.pack(fill="x")
        return combo

    @staticmethod
    def _searchable_combo_field(parent, label: str, values: list[str], row: int, column: int,
                                span: int = 1) -> ttk.Combobox:
        offset = row + 1
        holder = tk.Frame(parent, bg="white")
        holder.grid(row=offset, column=column, columnspan=span, sticky="ew",
                    padx=(0 if column == 0 else 12, 12 if column == 0 and span == 1 else 0), pady=8)
        tk.Label(holder, text=label, bg="white", fg=COLORS["muted"],
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(0, 5))
        combo = ttk.Combobox(holder, values=values, state="normal")
        combo.pack(fill="x")

        def filter_values(_event=None):
            keyword = combo.get().strip().casefold()
            combo["values"] = [value for value in values if keyword in value.casefold()] if keyword else values

        combo.bind("<KeyRelease>", filter_values)
        combo.bind("<Button-1>", filter_values)
        return combo

    @staticmethod
    def _tree(parent, columns: list[tuple[str, str, int]]) -> ttk.Treeview:
        holder = tk.Frame(parent, bg="white")
        holder.pack(fill="both", expand=True, padx=1, pady=1)
        tree = ttk.Treeview(holder, columns=[c[0] for c in columns], show="headings")
        ybar = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(holder, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        for key, heading, width in columns:
            tree.heading(key, text=heading)
            tree.column(key, width=width, minwidth=50, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        return tree

    @staticmethod
    def _empty(parent, text: str) -> None:
        tk.Label(parent, text=text, bg="white", fg=COLORS["muted"], justify="center",
                 font=("Microsoft YaHei UI", 10)).pack(expand=True, pady=50)
