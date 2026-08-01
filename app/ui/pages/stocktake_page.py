from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from pathology_inventory.database import format_milli
from pathology_inventory.service import BusinessError
from ui.widgets.document_widgets import DocumentLineTable


class StocktakePage:
    def __init__(self, app):
        self.app = app
        self.month = tk.StringVar(value=date.today().strftime("%Y-%m"))

    def build(self):
        header = self.app._header(self.app.content, "盘点管理", "创建盘点单后保留草稿，可反复打开录入，确认后才调整库存")
        self.app._secondary_button(header, "导出盘盈盘亏表", lambda: self.app._export_report("discrepancy"), side="right")
        self.app._secondary_button(header, "导出月度盘点表", lambda: self.app._export_report("stocktake"), side="right", padx=8)
        panel = self.app._panel(self.app.content, fill="both", expand=True)
        toolbar = tk.Frame(panel, bg="white"); toolbar.pack(fill="x", padx=18, pady=14)
        tk.Label(toolbar, text="月份", bg="white", fg="#17324D", font=("Microsoft YaHei UI",10)).pack(side="left")
        ttk.Entry(toolbar, textvariable=self.month, width=12).pack(side="left", padx=6)
        self.app._primary_button(toolbar, "创建盘点单", self._create, side="left", padx=6)
        self.open_button=self.app._secondary_button(toolbar, "打开 / 录入", self._open_selected, side="left", padx=6)
        self.cancel_button=self.app._secondary_button(toolbar, "取消盘点", self._cancel_selected, side="left", padx=6)
        self.app._secondary_button(toolbar, "刷新", self._load, side="left", padx=6)
        self.summary=tk.Label(toolbar,text="",bg="white",fg="#52677A",font=("Microsoft YaHei UI",10)); self.summary.pack(side="right")
        frame = tk.Frame(panel, bg="white"); frame.pack(fill="both", expand=True, padx=18, pady=(0,16))
        self.table = DocumentLineTable(frame, [
            ("no","盘点单号",160),("date","盘点日期",100),("month","月份",80),("status","状态",80),
            ("scope","明细数",70),("counted","已录入",70),("diff","差异数",70),("operator","盘点人",100),("created","创建时间",145),
        ])
        self.table.set_empty_message(f"{self.month.get()} 暂无盘点单\n点击“创建盘点单”生成本月盘点草稿")
        self.table.bind("<Double-1>", lambda _e: self._open_selected())
        self.table.bind("<<TreeviewSelect>>", lambda _e: self._update_actions())
        self._load()

    def _load(self):
        try: rows = self.app.service.list_stocktakes(self.month.get())
        except (BusinessError, ValueError) as exc: messagebox.showerror("查询失败", str(exc), parent=self.app); return
        self.table.delete(*self.table.get_children())
        for row in rows:
            self.table.insert("","end",iid=str(row["id"]),values=(row["document_no"],row["stocktake_date"],row["stocktake_month"],
                row["status"],row["line_count"] or 0,row["counted_count"] or 0,row["difference_count"] or 0,
                row["operator"],row["created_at"].replace("T"," ")))
        self.table.set_empty_message(f"{self.month.get()} 暂无盘点单\n点击“创建盘点单”生成本月盘点草稿")
        self.summary.configure(text=f"共 {len(rows)} 张盘点单")
        self._update_actions()

    def _update_actions(self):
        selected=self.table.selection()
        state="normal" if selected else "disabled"
        self.open_button.configure(state=state)
        self.cancel_button.configure(state=state)

    def _create(self):
        dialog=tk.Toplevel(self.app); dialog.title("创建盘点单"); dialog.geometry("520x320"); dialog.minsize(480,300); dialog.transient(self.app); dialog.grab_set()
        locations=self.app.service.list_locations(); categories=sorted({r["category"] for r in self.app.service.list_items(False) if r["category"]})
        loc_map={"全部库位":None, **{f"{r['code']}  {r['name']}":r["id"] for r in locations}}
        category_values=["全部分类",*categories]
        tk.Label(dialog,text="盘点范围",font=("Microsoft YaHei UI",12,"bold")).pack(anchor="w",padx=22,pady=(18,10))
        tk.Label(dialog,text="库位").pack(anchor="w",padx=22); loc=ttk.Combobox(dialog,values=list(loc_map),state="readonly"); loc.pack(fill="x",padx=22,pady=4); loc.current(0)
        tk.Label(dialog,text="耗材分类").pack(anchor="w",padx=22,pady=(8,0)); category=ttk.Combobox(dialog,values=category_values,state="readonly"); category.pack(fill="x",padx=22,pady=4); category.current(0)
        def submit():
            try:
                stocktake_id, number=self.app.service.create_stocktake(month=self.month.get(),location_id=loc_map[loc.get()],category="" if category.get()=="全部分类" else category.get())
            except (BusinessError,ValueError) as exc: messagebox.showerror("创建失败",str(exc),parent=dialog); return
            dialog.destroy(); self._load(); self.table.selection_set(str(stocktake_id)); self.table.focus(str(stocktake_id)); self._open(stocktake_id,number)
        self.app._primary_button(dialog,"创建并开始录入",submit,pady=18)

    def _selected_id(self):
        selected=self.table.selection()
        if not selected: messagebox.showinfo("请选择盘点单","请先选择一张盘点单。",parent=self.app); return None
        return int(selected[0])
    def _open_selected(self):
        stocktake_id=self._selected_id()
        if stocktake_id is None:return
        values=self.table.item(str(stocktake_id),"values")
        if values[3] in ("已完成","已取消"):
            messagebox.showinfo("盘点单只读",f"盘点单状态为{values[3]}，不能继续录入。",parent=self.app); return
        self._open(stocktake_id,values[0])
    def _cancel_selected(self):
        stocktake_id=self._selected_id()
        if stocktake_id is None:return
        if not messagebox.askyesno("确认取消","取消后该盘点草稿不能继续操作，库存不会变化。",parent=self.app):return
        try:self.app.service.cancel_stocktake(stocktake_id=stocktake_id)
        except BusinessError as exc:messagebox.showerror("取消失败",str(exc),parent=self.app); return
        self._load()
    def _open(self,stocktake_id,number):
        dialog=tk.Toplevel(self.app); dialog.title(f"盘点录入 - {number}"); dialog.geometry("1180x700"); dialog.minsize(940,600); dialog.transient(self.app)
        top=tk.Frame(dialog); top.pack(fill="x",padx=14,pady=10)
        status=tk.Label(top,text="双击明细录入实盘数量；有差异必须填写原因。关闭窗口不会取消草稿。",anchor="w"); status.pack(side="left")
        frame=tk.Frame(dialog); frame.pack(fill="both",expand=True,padx=14,pady=(0,10))
        tree=DocumentLineTable(frame,[("code","编码",90),("item","耗材",170),("batch","批号",110),("expiry","有效期",95),("location","库位",145),("book","账面",75),("actual","实盘",75),("diff","差异",75),("reason","差异原因",180),("status","状态",75)])
        def load_lines():
            tree.delete(*tree.get_children())
            for row in self.app.service.stocktake_lines(stocktake_id):
                actual="" if row["actual_milli"] is None else format_milli(row["actual_milli"])
                diff="" if row["difference_milli"] is None else format_milli(row["difference_milli"])
                tree.insert("","end",iid=str(row["id"]),values=(row["item_code"],row["item_name"],row["batch_no"],row["expiry_date"],row["location_name"],format_milli(row["book_milli"]),actual,diff,row["reason"],row["status"]))
            status.config(text=f"盘点单 {number}：共 {len(tree.get_children())} 条，已录入 {sum(1 for i in tree.get_children() if tree.item(i,'values')[6] != '')} 条。")
        def edit(_e=None):
            selected=tree.selection()
            if not selected:return
            line_id=int(selected[0]); values=tree.item(selected[0],"values")
            edit_dialog=tk.Toplevel(dialog); edit_dialog.title("录入实盘数量"); edit_dialog.geometry("460x270"); edit_dialog.minsize(420,250); edit_dialog.transient(dialog); edit_dialog.grab_set()
            tk.Label(edit_dialog,text=f"{values[1]} / 批号 {values[2]}\n账面数量：{values[5]}",justify="left").pack(anchor="w",padx=20,pady=14)
            actual=tk.StringVar(value=values[6] or values[5]); reason=tk.StringVar(value=values[8])
            row=tk.Frame(edit_dialog); row.pack(fill="x",padx=20); tk.Label(row,text="实盘数量 *",width=12,anchor="w").pack(side="left"); ttk.Entry(row,textvariable=actual).pack(side="left",fill="x",expand=True)
            row2=tk.Frame(edit_dialog); row2.pack(fill="x",padx=20,pady=10); tk.Label(row2,text="差异原因",width=12,anchor="w").pack(side="left"); ttk.Entry(row2,textvariable=reason).pack(side="left",fill="x",expand=True)
            def save():
                try:self.app.service.update_stocktake_line(line_id=line_id,actual=actual.get(),reason=reason.get())
                except (BusinessError,ValueError) as exc:messagebox.showerror("保存失败",str(exc),parent=edit_dialog); return
                edit_dialog.destroy(); load_lines()
            self.app._primary_button(edit_dialog,"保存并返回",save,pady=8); edit_dialog.bind("<Return>",lambda _e:save())
        tree.bind("<Double-1>",edit)
        buttons=tk.Frame(dialog); buttons.pack(fill="x",padx=14,pady=(0,12))
        ttk.Button(buttons,text="录入选中明细",command=edit).pack(side="left")
        def confirm():
            if not messagebox.askyesno("确认盘点调整","确认后将根据盘盈、盘亏差异调整库存，盘点单不能再修改。是否继续？",parent=dialog):return
            try:self.app.service.confirm_stocktake(stocktake_id=stocktake_id)
            except BusinessError as exc:messagebox.showerror("确认失败",str(exc),parent=dialog); return
            dialog.destroy(); self._load(); messagebox.showinfo("盘点完成",f"盘点单 {number} 已完成，差异库存流水已生成。",parent=self.app)
        ttk.Button(buttons,text="确认盘点并调整库存",command=confirm).pack(side="right")
        ttk.Button(buttons,text="关闭，稍后继续",command=dialog.destroy).pack(side="right",padx=8)
        load_lines()
