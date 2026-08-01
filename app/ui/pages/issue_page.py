from __future__ import annotations

import tkinter as tk
from datetime import datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from pathology_inventory.service import BusinessError
from pathology_inventory.services.document_service import DocumentService
from ui.widgets.document_widgets import DocumentLineTable, SearchableCombobox


class IssuePage:
    def __init__(self,app):
        self.app=app; self.lines=[]; self.editing=None; self.documents=DocumentService(app.service)
    def build(self):
        header=self.app._header(self.app.content,"领用管理","多个耗材整单预检查，按 FEFO/FIFO 自动分配批次")
        self.app._secondary_button(header,"原单退回",self._return_dialog,side="right")
        panel=self.app._panel(self.app.content,fill="both",expand=True)
        head=tk.LabelFrame(panel,text=" 单据信息 ",bg="white"); head.pack(fill="x",padx=18,pady=(12,6))
        self.date=self._entry(head,"领用日期 *",0,0,datetime.now().strftime("%Y-%m-%d %H:%M"))
        persons=self.app.service.list_persons(); self.person_map={f"{r['code']}  {r['name']}":r for r in persons}
        self.recipient=self._combo(head,"领用人 *",0,1,list(self.person_map)); self.purpose=self._combo(head,"用途 *",0,2,["常规制片","免疫组化","特殊染色","分子病理","其他"]); self.note=self._entry(head,"备注",0,3)
        if self.person_map:self.recipient.current(0)
        self.purpose.current(0)
        editor=tk.LabelFrame(panel,text=" 明细编辑区 ",bg="white"); editor.pack(fill="x",padx=18,pady=6)
        items=self.app.service.list_items(); self.item_map={f"{r['code']}  {r['name']} / {r['unit']}":r for r in items}
        self.item=self._combo(editor,"耗材 *",0,0,list(self.item_map),34,searchable=True); self.quantity=self._entry(editor,"领用数量 *",0,1); self.line_note=self._entry(editor,"明细备注",0,2)
        actions=tk.Frame(editor,bg="white"); actions.grid(row=0,column=3,sticky="sew",padx=8,pady=6)
        self.app._primary_button(actions,"添加 / 更新明细",self._add,side="left")
        foot=tk.Frame(panel,bg="white"); foot.pack(side="bottom",fill="x",padx=18,pady=(8,14)); self.total=tk.Label(foot,text="共 0 条",bg="white",fg="#17324D",font=("Microsoft YaHei UI",10,"bold")); self.total.pack(side="left")
        self.save_status=tk.Label(foot,text="",bg="white",fg="#52677A",font=("Microsoft YaHei UI",10)); self.save_status.pack(side="left",padx=18)
        self.app._primary_button(foot,"确认提交",self._submit,side="right"); self.app._secondary_button(foot,"保存草稿  Ctrl+S",self._save,side="right",padx=8)
        frame=tk.Frame(panel,bg="white"); frame.pack(fill="both",expand=True,padx=18,pady=8)
        tools=tk.Frame(frame,bg="white"); tools.grid(row=0,column=0,columnspan=2,sticky="ew",pady=(0,6))
        tk.Label(tools,text="明细列表（双击编辑）",bg="white",fg="#17324D",font=("Microsoft YaHei UI",10,"bold")).pack(side="left")
        self.app._secondary_button(tools,"清空全部",self._clear,side="right")
        self.delete_button=self.app._secondary_button(tools,"删除选中",self._delete,side="right",padx=8)
        grid=tk.Frame(frame,bg="white"); grid.grid(row=1,column=0,columnspan=2,sticky="nsew"); frame.grid_rowconfigure(1,weight=1); frame.grid_columnconfigure(0,weight=1)
        self.table=DocumentLineTable(grid,[("item","耗材",300),("quantity","申请数量",100),("note","备注",220)])
        self.table.set_empty_message("尚未添加领用明细\n请在上方选择耗材并填写申请数量")
        self.table.bind("<Double-1>",self._edit); self.table.bind("<Delete>",lambda _e:self._delete()); self.quantity.bind("<Return>",lambda _e:self._add()); self.app.bind_all("<Control-s>",lambda _e:self._save())
        self.table.bind("<<TreeviewSelect>>",lambda _e:self._update_actions()); self._load(); self._update_actions(); self.item.focus_set()
    def _entry(self,parent,label,row,col,value=""):
        box=tk.Frame(parent,bg="white"); box.grid(row=row,column=col,sticky="ew",padx=8,pady=5); tk.Label(box,text=label,bg="white",fg="#17324D",font=("Microsoft YaHei UI",10)).pack(anchor="w"); e=ttk.Entry(box,width=25); e.pack(fill="x"); e.insert(0,value); parent.grid_columnconfigure(col,weight=1); return e
    def _combo(self,parent,label,row,col,values,width=25,searchable=False):
        box=tk.Frame(parent,bg="white"); box.grid(row=row,column=col,sticky="ew",padx=8,pady=5); tk.Label(box,text=label,bg="white",fg="#17324D",font=("Microsoft YaHei UI",10)).pack(anchor="w")
        e=SearchableCombobox(box,values=values,width=width) if searchable else ttk.Combobox(box,values=values,state="readonly",width=width)
        e.pack(fill="x"); parent.grid_columnconfigure(col,weight=1); return e
    def _add(self):
        errors=[]
        try:q=Decimal(self.quantity.get())
        except InvalidOperation:q=Decimal(0); errors.append("数量必须是数字")
        if q<=0:errors.append("数量必须大于 0")
        if self.item.get() not in self.item_map:errors.append("请选择耗材")
        if errors:messagebox.showerror("明细校验","\n".join(errors),parent=self.app); return
        item=self.item_map[self.item.get()]
        if any(i!=self.editing and x["item_id"]==item["id"] for i,x in enumerate(self.lines)):
            messagebox.showerror("重复明细","同一耗材请编辑原明细并合并数量。",parent=self.app); return
        line={"item_id":item["id"],"item":self.item.get(),"quantity":str(q),"note":self.line_note.get().strip()}
        if self.editing is None:self.lines.append(line)
        else:self.lines[self.editing]=line
        self.editing=None; self._refresh(); self.quantity.delete(0,"end"); self.line_note.delete(0,"end"); self.item.focus_set()
    def _refresh(self):
        self.table.delete(*self.table.get_children())
        for i,x in enumerate(self.lines):self.table.insert("","end",iid=str(i),values=(x["item"],x["quantity"],x["note"]))
        self.total.config(text=f"共 {len(self.lines)} 条领用明细")
    def _edit(self,_e=None):
        s=self.table.selection()
        if not s:return
        self.editing=int(s[0]); x=self.lines[self.editing]; self.item.set(x["item"])
        self.quantity.delete(0,"end"); self.quantity.insert(0,x["quantity"]); self.line_note.delete(0,"end"); self.line_note.insert(0,x["note"])
    def _delete(self):
        s=self.table.selection()
        if s:self.lines.pop(int(s[0])); self.editing=None; self._refresh()
    def _clear(self):
        if not self.lines:return
        if not messagebox.askyesno("清空全部明细","确定清空当前领用单的全部明细吗？",parent=self.app):return
        self.lines.clear(); self.editing=None; self._refresh()
    def _update_actions(self):
        self.delete_button.configure(state="normal" if self.table.selection() else "disabled")
    def _draft(self):return {"head":{"date":self.date.get(),"recipient":self.recipient.get(),"purpose":self.purpose.get(),"note":self.note.get()},"lines":self.lines}
    def _save(self):
        self.documents.save_draft("issue",self._draft())
        self.save_status.configure(text=f"草稿已保存 {datetime.now().strftime('%H:%M')}")
    def _load(self):
        draft=self.documents.load_draft("issue")
        if not draft:return
        self.lines=draft.get("lines",[]); h=draft.get("head",{}); self.note.insert(0,h.get("note","")); self._refresh()
    def _submit(self):
        errors=[]
        if not self.lines:errors.append("至少添加一条领用明细")
        if self.recipient.get() not in self.person_map:errors.append("请选择领用人")
        if not self.purpose.get().strip():errors.append("请选择用途")
        if errors:messagebox.showerror("提交前检查","\n".join(errors),parent=self.app); return
        try:number,allocations=self.documents.post_issue(issue_date=self.date.get(),recipient=self.person_map[self.recipient.get()]["name"],purpose=self.purpose.get(),note=self.note.get(),details=self.lines)
        except (BusinessError,ValueError) as exc:messagebox.showerror("整单未提交",str(exc),parent=self.app); return
        self.documents.clear_draft("issue")
        detail="\n".join(f"分配ID {a['allocation_id']} / {a['batch_no']} / {a['location']} / {a['quantity']}" for a in allocations[:8])
        if messagebox.askyesno("领用成功",f"领用单 {number} 已完成。\n\n批次分配：\n{detail}\n\n是否继续新增？",parent=self.app):self.app.show_page("领用管理")
        else:self.app.show_page("库存管理")
    def _return_dialog(self):
        d=tk.Toplevel(self.app); d.title("多明细领用退回"); d.geometry("500x330"); d.transient(self.app)
        no=self._entry(d,"原领用单号 *",0,0); reason=self._entry(d,"退回原因 *",1,0)
        allocation_id=self._entry(d,"原批次分配 ID（留空为整单）",2,0); quantity=self._entry(d,"退回数量（按批次时必填）",3,0)
        tk.Label(d,text="留空分配 ID：整单退回；填写分配 ID 和数量：按原明细、原批次退回。",fg="#6D7F90").grid(row=4,column=0,pady=8)
        def run():
            try:
                selected=None if not allocation_id.get().strip() else {int(allocation_id.get()):quantity.get()}
                numbers=self.documents.return_issue(document_no=no.get(),reason=reason.get(),allocation_quantities=selected)
            except (BusinessError,ValueError) as exc:messagebox.showerror("退回失败",str(exc),parent=d); return
            messagebox.showinfo("退回完成",f"已生成 {len(numbers)} 条批次退回记录。",parent=d); d.destroy()
        ttk.Button(d,text="确认退回",command=run).grid(row=5,column=0,pady=12)
