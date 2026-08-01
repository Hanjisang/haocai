from __future__ import annotations

import tkinter as tk
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from pathology_inventory.service import BusinessError
from pathology_inventory.services.document_service import DocumentService
from ui.widgets.document_widgets import DocumentLineTable, SearchableCombobox


class InboundPage:
    def __init__(self, app):
        self.app=app; self.lines=[]; self.editing=None
        self.documents=DocumentService(app.service)

    def build(self):
        header=self.app._header(self.app.content,"入库管理","一张入库单录入多个耗材，确认时整单事务过账")
        self.app._secondary_button(header,"整单/明细冲销",self._reverse_dialog,side="right")
        panel=self.app._panel(self.app.content,fill="both",expand=True)
        head=tk.LabelFrame(panel,text=" 单据信息 ",bg="white",fg="#17324D")
        head.pack(fill="x",padx=18,pady=(12,6))
        self.date=self._entry(head,"入库日期 *",0,0,datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.source=self._entry(head,"来源单号",0,1)
        persons=self.app.service.list_persons(); self.person_map={f"{r['code']}  {r['name']}":r for r in persons}
        self.inspector=self._combo(head,"验收人 *",0,2,list(self.person_map)); self.note=self._entry(head,"备注",0,3)
        if self.person_map:self.inspector.current(0)
        editor=tk.LabelFrame(panel,text=" 明细编辑区 ",bg="white",fg="#17324D")
        editor.pack(fill="x",padx=18,pady=6)
        items=self.app.service.list_items(); locations=self.app.service.list_locations()
        self.item_map={f"{r['code']}  {r['name']} / {r['unit']}":r for r in items}; self.loc_map={f"{r['code']}  {r['name']}":r for r in locations}
        self.item=self._combo(editor,"耗材 *",0,0,list(self.item_map),28,searchable=True); self.batch=self._entry(editor,"批号 *",0,1)
        self.expiry=self._entry(editor,"有效期 *",0,2,(date.today()+timedelta(days=365)).isoformat())
        self.location=self._combo(editor,"库位 *",0,3,list(self.loc_map),22)
        self.quantity=self._entry(editor,"数量 *",1,0); self.price=self._entry(editor,"单价",1,1,"0")
        self.line_note=self._entry(editor,"明细备注",1,2); buttons=tk.Frame(editor,bg="white"); buttons.grid(row=1,column=3,sticky="sew",padx=8,pady=6)
        self.app._primary_button(buttons,"添加 / 更新明细",self._add_line,side="left")
        if self.loc_map:self.location.current(0)
        foot=tk.Frame(panel,bg="white"); foot.pack(side="bottom",fill="x",padx=18,pady=(8,14))
        self.total=tk.Label(foot,text="共 0 条，合计金额 0.00 元",bg="white",fg="#17324D",font=("Microsoft YaHei UI",10,"bold")); self.total.pack(side="left")
        self.save_status=tk.Label(foot,text="",bg="white",fg="#52677A",font=("Microsoft YaHei UI",10)); self.save_status.pack(side="left",padx=18)
        self.app._primary_button(foot,"确认提交",self._submit,side="right"); self.app._secondary_button(foot,"保存草稿  Ctrl+S",self._save_draft,side="right",padx=8)
        table_frame=tk.Frame(panel,bg="white"); table_frame.pack(fill="both",expand=True,padx=18,pady=8)
        tools=tk.Frame(table_frame,bg="white"); tools.grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,6))
        tk.Label(tools,text="明细列表（双击编辑）",bg="white",fg="#17324D",font=("Microsoft YaHei UI",10,"bold")).pack(side="left")
        self.app._secondary_button(tools,"清空全部",self._clear,side="right")
        self.delete_button=self.app._secondary_button(tools,"删除选中",self._delete,side="right",padx=8)
        grid=tk.Frame(table_frame,bg="white"); grid.grid(row=1,column=0,columnspan=2,sticky="nsew")
        table_frame.grid_rowconfigure(1,weight=1); table_frame.grid_columnconfigure(0,weight=1)
        self.table=DocumentLineTable(grid,[("item","耗材",190),("batch","批号",100),("expiry","有效期",95),("location","库位",150),("quantity","数量",75),("price","单价",75),("amount","金额",90),("note","备注",140)])
        self.table.set_empty_message("尚未添加入库明细\n请在上方填写后点击“添加 / 更新明细”")
        self.table.bind("<Double-1>",self._edit); self.table.bind("<Delete>",lambda _e:self._delete())
        self.table.bind("<<TreeviewSelect>>",lambda _e:self._update_actions())
        self.quantity.bind("<Return>",lambda _e:self._add_line()); self.app.bind_all("<Control-s>",lambda _e:self._save_draft())
        self._load_draft(); self._update_actions(); self.item.focus_set()

    def _entry(self,parent,label,row,col,value=""):
        box=tk.Frame(parent,bg="white"); box.grid(row=row,column=col,sticky="ew",padx=8,pady=5); tk.Label(box,text=label,bg="white",fg="#17324D",font=("Microsoft YaHei UI",10)).pack(anchor="w"); e=ttk.Entry(box,width=24); e.pack(fill="x"); e.insert(0,value); parent.grid_columnconfigure(col,weight=1); return e
    def _combo(self,parent,label,row,col,values,width=24,searchable=False):
        box=tk.Frame(parent,bg="white"); box.grid(row=row,column=col,sticky="ew",padx=8,pady=5); tk.Label(box,text=label,bg="white",fg="#17324D",font=("Microsoft YaHei UI",10)).pack(anchor="w")
        e=SearchableCombobox(box,values=values,width=width) if searchable else ttk.Combobox(box,values=values,state="readonly",width=width)
        e.pack(fill="x"); parent.grid_columnconfigure(col,weight=1); return e
    def _collect(self):
        errors=[]
        try:q=Decimal(self.quantity.get()); p=Decimal(self.price.get() or "0")
        except InvalidOperation:q=p=Decimal(0); errors.append("数量和单价必须是数字")
        if q<=0:errors.append("数量必须大于 0")
        if p<0:errors.append("单价不能小于 0")
        if self.item.get() not in self.item_map:errors.append("请选择耗材")
        if self.location.get() not in self.loc_map:errors.append("请选择库位")
        if not self.batch.get().strip():errors.append("批号不能为空")
        try:date.fromisoformat(self.expiry.get().strip())
        except ValueError:errors.append("有效期格式应为 YYYY-MM-DD")
        if errors:raise BusinessError("\n".join(errors))
        item=self.item_map[self.item.get()]; loc=self.loc_map[self.location.get()]
        return {"item_id":item["id"],"item":self.item.get(),"batch_no":self.batch.get().strip(),"expiry_date":self.expiry.get().strip(),"location_id":loc["id"],"location":self.location.get(),"quantity":str(q),"unit_price":str(p),"amount":str(q*p),"note":self.line_note.get().strip()}
    def _add_line(self):
        try:line=self._collect()
        except BusinessError as exc:messagebox.showerror("明细校验",str(exc),parent=self.app); return
        key=(line["item_id"],line["batch_no"],line["expiry_date"],line["location_id"])
        for i,old in enumerate(self.lines):
            if i!=self.editing and (old["item_id"],old["batch_no"],old["expiry_date"],old["location_id"])==key:
                messagebox.showerror("重复明细","相同耗材、批号、有效期和库位已存在，请编辑原明细合并数量。",parent=self.app); return
        if self.editing is None:self.lines.append(line)
        else:self.lines[self.editing]=line
        self.editing=None; self._refresh(); self.batch.delete(0,"end"); self.quantity.delete(0,"end"); self.line_note.delete(0,"end"); self.item.focus_set()
    def _refresh(self):
        self.table.delete(*self.table.get_children()); total=Decimal(0)
        for i,x in enumerate(self.lines):self.table.insert("","end",iid=str(i),values=(x["item"],x["batch_no"],x["expiry_date"],x["location"],x["quantity"],x["unit_price"],x["amount"],x["note"])); total+=Decimal(x["amount"])
        self.total.config(text=f"共 {len(self.lines)} 条，合计金额 {total:.2f} 元")
    def _edit(self,_e=None):
        selected=self.table.selection()
        if not selected:return
        self.editing=int(selected[0]); x=self.lines[self.editing]
        self.item.set(x["item"]); self.location.set(x["location"])
        for field,key in ((self.batch,"batch_no"),(self.expiry,"expiry_date"),(self.quantity,"quantity"),(self.price,"unit_price"),(self.line_note,"note")):field.delete(0,"end"); field.insert(0,x[key])
    def _delete(self):
        selected=self.table.selection()
        if selected:self.lines.pop(int(selected[0])); self.editing=None; self._refresh()
    def _clear(self):
        if not self.lines:return
        if not messagebox.askyesno("清空全部明细","确定清空当前入库单的全部明细吗？",parent=self.app):return
        self.lines.clear(); self.editing=None; self._refresh()
    def _update_actions(self):
        self.delete_button.configure(state="normal" if self.table.selection() else "disabled")
    def _draft(self):return {"head":{"date":self.date.get(),"source":self.source.get(),"inspector":self.inspector.get(),"note":self.note.get()},"lines":self.lines}
    def _save_draft(self):
        self.documents.save_draft("inbound",self._draft())
        self.save_status.configure(text=f"草稿已保存 {datetime.now().strftime('%H:%M')}")
    def _load_draft(self):
        draft=self.documents.load_draft("inbound")
        if not draft:return
        self.lines=draft.get("lines",[]); h=draft.get("head",{}); self.source.insert(0,h.get("source","")); self.note.insert(0,h.get("note","")); self._refresh()
    def _submit(self):
        errors=[]
        if not self.lines:errors.append("至少添加一条入库明细")
        if self.inspector.get() not in self.person_map:errors.append("请选择验收人")
        if errors:messagebox.showerror("提交前检查","\n".join(errors),parent=self.app); return
        try:number=self.documents.post_inbound(inbound_date=self.date.get(),source_no=self.source.get(),inspector=self.person_map[self.inspector.get()]["name"],note=self.note.get(),details=self.lines)
        except (BusinessError,ValueError) as exc:messagebox.showerror("整单未提交",str(exc),parent=self.app); return
        self.documents.clear_draft("inbound")
        ids="、".join(str(r["id"]) for r in self.documents.inbound_details(number))
        if messagebox.askyesno("入库成功",f"入库单 {number} 已确认，共 {len(self.lines)} 条明细。\n明细 ID：{ids}\n\n是否继续新增？",parent=self.app):self.app.show_page("入库管理")
        else:self.app.show_page("库存管理")
    def _reverse_dialog(self):
        d=tk.Toplevel(self.app); d.title("多明细入库冲销"); d.geometry("500x330"); d.transient(self.app)
        no=self._entry(d,"原入库单号 *",0,0); reason=self._entry(d,"冲销原因 *",1,0)
        detail_id=self._entry(d,"明细 ID（留空为整单）",2,0); quantity=self._entry(d,"冲销数量（按明细时必填）",3,0)
        tk.Label(d,text="留空明细 ID：整单冲销；填写明细 ID 和数量：按明细冲销。",fg="#6D7F90").grid(row=4,column=0,pady=8)
        def run():
            try:
                selected=None if not detail_id.get().strip() else {int(detail_id.get()):quantity.get()}
                r=self.documents.reverse_inbound(document_no=no.get(),reason=reason.get(),detail_quantities=selected)
            except (BusinessError,ValueError) as exc:messagebox.showerror("冲销失败",str(exc),parent=d); return
            messagebox.showinfo("冲销完成",f"冲销单号：{r}",parent=d); d.destroy()
        ttk.Button(d,text="确认冲销",command=run).grid(row=5,column=0,pady=12)
