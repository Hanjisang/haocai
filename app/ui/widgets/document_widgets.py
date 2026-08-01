from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def filter_combobox_values(values: list[str], query: str) -> list[str]:
    """Return case-insensitive substring matches while preserving display order."""
    terms = [term for term in query.casefold().split() if term]
    if not terms:
        return list(values)
    return [value for value in values if all(term in value.casefold() for term in terms)]


class SearchableCombobox(ttk.Combobox):
    """Editable ttk combobox with live filtering and keyboard selection."""

    def __init__(self, parent, *, values: list[str], **kwargs):
        self._all_values = list(values)
        super().__init__(parent, values=self._all_values, state="normal", **kwargs)
        self.bind("<KeyRelease>", self._on_key_release, add="+")
        self.bind("<Return>", self._accept_first_match, add="+")
        self.bind("<Escape>", self._reset_filter, add="+")
        self.bind("<<ComboboxSelected>>", lambda _event: self.configure(values=self._all_values), add="+")

    def set_values(self, values: list[str]) -> None:
        self._all_values = list(values)
        self.configure(values=self._all_values)

    def _on_key_release(self, event) -> None:
        if event.keysym in {"Up", "Down", "Left", "Right", "Return", "Escape", "Tab", "Shift_L", "Shift_R"}:
            return
        matches = filter_combobox_values(self._all_values, self.get().strip())
        self.configure(values=matches)
        if matches:
            try:
                self.tk.call("ttk::combobox::Post", self)
            except tk.TclError:
                pass

    def _accept_first_match(self, _event=None):
        current = self.get().strip()
        if current in self._all_values:
            return "break"
        matches = filter_combobox_values(self._all_values, current)
        if matches:
            self.set(matches[0])
            self.configure(values=self._all_values)
            self.event_generate("<<ComboboxSelected>>")
        return "break"

    def _reset_filter(self, _event=None):
        self.set("")
        self.configure(values=self._all_values)
        return "break"


class DocumentLineTable(ttk.Treeview):
    def __init__(self, parent, columns: list[tuple[str,str,int]]):
        super().__init__(parent,columns=[c[0] for c in columns],show="headings",selectmode="browse")
        self._empty_label = tk.Label(
            parent, text="暂无明细", bg="white", fg="#52677A",
            font=("Microsoft YaHei UI", 11), justify="center",
        )
        for key,title,width in columns:
            self.heading(key,text=title)
            anchor = "e" if key in {"quantity","price","amount","book","actual","diff","scope","counted"} else (
                "center" if key in {"date","month","expiry","status","created"} else "w"
            )
            self.column(key,width=width,anchor=anchor)
        y=ttk.Scrollbar(parent,orient="vertical",command=self.yview)
        x=ttk.Scrollbar(parent,orient="horizontal",command=self.xview)
        self.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        self.grid(row=0,column=0,sticky="nsew")
        y.grid(row=0,column=1,sticky="ns"); x.grid(row=1,column=0,sticky="ew")
        parent.grid_rowconfigure(0,weight=1); parent.grid_columnconfigure(0,weight=1)
        self.set_empty_message("暂无明细")

    def set_empty_message(self, text: str) -> None:
        self._empty_label.configure(text=text)
        self._sync_empty_state()

    def insert(self, parent, index, iid=None, **kw):
        result = super().insert(parent, index, iid=iid, **kw)
        self._sync_empty_state()
        return result

    def delete(self, *items):
        result = super().delete(*items)
        self._sync_empty_state()
        return result

    def _sync_empty_state(self) -> None:
        if self.get_children():
            self._empty_label.place_forget()
        else:
            self._empty_label.place(relx=.5, rely=.48, anchor="center")
