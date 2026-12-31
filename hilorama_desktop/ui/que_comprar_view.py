"""Vista operativa para preparar pedidos de mercancia sin tocar inventario."""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from hilorama_desktop.services.compra_recomendaciones_service import (
    TemporaryExclusionStore,
    aplicar_presupuesto,
    aplicar_presentacion,
    piezas_por_paquete,
    calcular_totales,
    filtrar_recomendaciones,
    preparar_recomendaciones,
    seleccion_exportable,
)
from hilorama_desktop.services.pedido_compra_export_service import (
    crear_folio_pedido,
    exportar_excel,
    exportar_pdf,
)


NAVY = "#1F3A5F"
BLUE = "#2F6FED"
PALE = "#EEF3F8"
TEXT = "#16263D"
MUTED = "#61738F"
GREEN = "#168447"
RED = "#C53B3B"
AMBER = "#D08B00"


def _money(value):
    try:
        return f"${float(value or 0):,.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def _int(value, default=0):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


class MultiSelectMenu(tk.Frame):
    def __init__(self, parent, label, command=None, width=22):
        super().__init__(parent, bg="white")
        self.label = label
        self.command = command
        self.width = width
        self.variables = {}
        self.button = tk.Menubutton(
            self, text=f"Todas las {label.lower()}", width=width,
            anchor="w", relief="solid", bd=1, bg="white", fg=TEXT,
            activebackground="#F4F7FB", font=("Segoe UI", 9),
        )
        self.menu = tk.Menu(self.button, tearoff=False)
        self.button.configure(menu=self.menu)
        self.button.pack(fill="x")

    def set_options(self, options):
        selected = set(self.selected())
        self.variables = {}
        self.menu.delete(0, "end")
        self.menu.add_command(label="Seleccionar todas", command=self.clear)
        self.menu.add_separator()
        for option in sorted({str(item).strip() for item in options if str(item).strip()}):
            variable = tk.BooleanVar(value=option in selected)
            self.variables[option] = variable
            self.menu.add_checkbutton(
                label=option, variable=variable, command=self._changed,
            )
        self._update_text()

    def selected(self):
        return [option for option, variable in self.variables.items() if variable.get()]

    def clear(self):
        for variable in self.variables.values():
            variable.set(False)
        self._changed()

    def _changed(self):
        self._update_text()
        if self.command:
            self.command()

    def _update_text(self):
        selected = self.selected()
        if not selected:
            text = f"Todas las {self.label.lower()}"
        elif len(selected) == 1:
            text = selected[0]
        else:
            text = f"{len(selected)} seleccionadas"
        self.button.configure(text=text)


class QueComprarWindow(tk.Toplevel):
    def __init__(self, parent, cargar_recomendaciones, cargar_catalogo, exclusion_store=None):
        super().__init__(parent)
        self.cargar_recomendaciones = cargar_recomendaciones
        self.cargar_catalogo = cargar_catalogo
        self.exclusiones = exclusion_store or TemporaryExclusionStore()
        self.filas = []
        self.item_to_row = {}
        self._search_job = None
        self._provider_job = None
        self._editor = None

        self.title("Qué comprar · Hilorama")
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(1340, screen_w - 60)
        height = min(820, screen_h - 110)
        self.geometry(f"{width}x{height}+25+35")
        self.minsize(min(width, 800), min(height, 480))
        self.configure(bg=PALE)
        self._build()
        self.after(30, self.actualizar_recomendaciones)

    def _build(self):
        header = tk.Frame(self, bg=NAVY, padx=16, pady=9)
        header.pack(fill="x")
        tk.Label(header, text="Pedido por paquetes", bg=NAVY, fg="white",
                 font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Button(header, text="Actualizar ventas", command=self.actualizar_recomendaciones).pack(side="right")
        self.days_var = tk.StringVar(value="90")
        days = ttk.Spinbox(header, from_=1, to=3650, textvariable=self.days_var, width=5)
        days.pack(side="right", padx=(4, 12))
        tk.Label(header, text="Historial (días)", bg=NAVY, fg="white").pack(side="right")

        content = ttk.Frame(self, padding=10)
        content.pack(fill="both", expand=True)
        content.grid_rowconfigure(2, weight=1)
        content.grid_columnconfigure(0, weight=1)
        filters = tk.Frame(content, bg="white", padx=8, pady=6)
        filters.grid(row=0, column=0, sticky="ew")
        filters.columnconfigure(2, weight=1)
        self.search_var = tk.StringVar()
        self.provider_var = tk.StringVar()
        self.budget_var = tk.StringVar(value="10000")
        self.show_excluded_var = tk.BooleanVar(value=False)
        self.brand_filter = MultiSelectMenu(filters, "Marcas", self._recalcular, width=15)
        self.line_filter = MultiSelectMenu(filters, "Líneas", self._recalcular, width=17)
        search = ttk.Entry(filters, textvariable=self.search_var, width=14)
        provider = ttk.Entry(filters, textvariable=self.provider_var, width=16)
        budget = ttk.Combobox(filters, textvariable=self.budget_var, width=11,
                              values=("5000", "10000", "20000", "50000"))
        for col, (caption, widget) in enumerate((
            ("Marca", self.brand_filter), ("Línea", self.line_filter), ("Buscar tono o código", search),
            ("Proveedor", provider), ("Presupuesto MXN", budget)
        )):
            self._label(filters, caption, 0, col)
            widget.grid(row=1, column=col, sticky="ew", padx=(0, 8))
        ttk.Button(filters, text="Aplicar", command=self.ajustar_presupuesto).grid(row=1, column=5)

        actions = ttk.Frame(content)
        actions.grid(row=1, column=0, sticky="ew", pady=6)
        ttk.Button(actions, text="Piezas por paquete…", command=self.configurar_paquete).pack(side="left")
        ttk.Button(actions, text="Editar paquetes…", command=self.editar_actual).pack(side="left", padx=4)
        menu_button = ttk.Menubutton(actions, text="Selección")
        menu = tk.Menu(menu_button, tearoff=False)
        menu.add_command(label="Incluir tonos visibles", command=lambda: self._seleccionar_filtrados(True))
        menu.add_command(label="Quitar tonos visibles", command=lambda: self._seleccionar_filtrados(False))
        menu_button.configure(menu=menu)
        menu_button.pack(side="left")
        ttk.Button(actions, text="Marcar agotado…", command=self.excluir_seleccion).pack(side="left", padx=4)
        ttk.Button(actions, text="Exclusiones", command=self.ver_exclusiones).pack(side="left")
        ttk.Checkbutton(actions, text="Ver agotados", variable=self.show_excluded_var,
                        command=self._render).pack(side="left", padx=4)
        self.result_info = ttk.Label(actions)
        self.result_info.pack(side="right")

        table_frame = tk.Frame(content, bg="white", bd=1, relief="solid")
        table_frame.grid(row=2, column=0, sticky="nsew")
        table_frame.grid_rowconfigure(0, weight=1)
        table_frame.grid_columnconfigure(0, weight=1)
        columns = (
            "seleccionar", "producto", "codigo_color", "stock", "tamano",
            "sugerida", "comprar", "costo", "subtotal", "estado",
        )
        style = ttk.Style(self)
        style.configure("Compra.Treeview", rowheight=28)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse", style="Compra.Treeview")
        headings = {
            "seleccionar": "Incluir", "producto": "Marca / línea", "tamano": "Pzas/paq.",
            "codigo_color": "Tono / código", "stock": "Stock (pz)",
            "sugerida": "Paq. sugeridos", "comprar": "Paq. a pedir",
            "costo": "$ / paquete", "subtotal": "Subtotal", "estado": "Estado",
        }
        widths = {
            "seleccionar": 54, "producto": 168, "tamano": 72, "codigo_color": 142,
            "stock": 76, "sugerida": 100, "comprar": 90, "costo": 95,
            "subtotal": 92, "estado": 152,
        }
        for column in columns:
            self.tree.heading(column, text=headings[column])
            anchor = "w" if column in {"producto", "codigo_color", "estado"} else "center"
            self.tree.column(column, width=widths[column], minwidth=widths[column], anchor=anchor)
        self.tree.column("costo", anchor="e")
        self.tree.column("subtotal", anchor="e")
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        xscroll = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.tag_configure("urgent", background="#FFF0F0")
        self.tree.tag_configure("high", background="#FFF8E7")
        self.tree.tag_configure("excluded", background="#F0F1F3", foreground="#7B8491")
        self.tree.tag_configure("not_selected", foreground="#8995A5")
        self.tree.bind("<Double-1>", self._double_click)
        self.tree.bind("<Button-1>", self._click_incluir)
        self.tree.bind("<space>", self._toggle_selected)
        self.tree.bind("<<TreeviewSelect>>", self._detalle)
        self.detail = ttk.Label(content, anchor="w", wraplength=740)
        self.detail.grid(row=3, column=0, sticky="ew", pady=(6, 0))

        footer = tk.Frame(content, bg="white", bd=1, relief="solid", padx=12, pady=8)
        footer.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.products_label = self._metric(footer, "Paquetes a pedir", "0")
        self.pieces_label = self._metric(footer, "Equivalen a", "0 piezas")
        self.total_label = self._metric(footer, "Total pedido", "$0.00")
        self.remaining_label = self._metric(footer, "Presupuesto restante", "$0.00")
        self.warning_label = tk.Label(
            footer, text="", bg="white", fg=RED, font=("Segoe UI", 9, "bold")
        )
        self.warning_label.pack(side="left", padx=14)
        tk.Button(
            footer, text="Exportar a PDF", command=self.exportar_a_pdf,
            bg=NAVY, fg="white", relief="flat", padx=14, pady=7,
            cursor="hand2", font=("Segoe UI", 9, "bold"),
        ).pack(side="right", padx=(6, 0))
        tk.Button(
            footer, text="Exportar a Excel", command=self.exportar_a_excel,
            bg=GREEN, fg="white", relief="flat", padx=14, pady=7,
            cursor="hand2", font=("Segoe UI", 9, "bold"),
        ).pack(side="right", padx=6)

        self.search_var.trace_add("write", lambda *_: self._schedule_render())
        self.provider_var.trace_add("write", lambda *_: self._schedule_provider_refresh())
        search.bind("<Escape>", lambda _event: self.search_var.set(""))
        days.bind("<Return>", lambda _event: self.actualizar_recomendaciones())
        budget.bind("<Return>", lambda _event: self.ajustar_presupuesto())
        budget.bind("<<ComboboxSelected>>", lambda _event: self.ajustar_presupuesto())

    @staticmethod
    def _label(parent, text, row, column):
        tk.Label(
            parent, text=text, bg="white", fg=TEXT,
            font=("Segoe UI", 8, "bold"),
        ).grid(row=row, column=column, sticky="w", pady=(0, 3))

    @staticmethod
    def _metric(parent, title, value):
        frame = tk.Frame(parent, bg="white")
        frame.pack(side="left", padx=(0, 20))
        tk.Label(frame, text=title, bg="white", fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")
        label = tk.Label(frame, text=value, bg="white", fg=TEXT, font=("Segoe UI", 12, "bold"))
        label.pack(anchor="w")
        return label

    def _budget(self):
        raw = self.budget_var.get().replace("$", "").replace(",", "").strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError("Captura un presupuesto válido.") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError("El presupuesto no puede ser negativo.")
        return value

    def _days(self):
        try:
            return max(1, min(3650, int(self.days_var.get())))
        except ValueError as exc:
            raise ValueError("El historial debe ser un número de días válido.") from exc

    def actualizar_recomendaciones(self):
        previous = {
            row["clave"]: {
                "seleccionado": row.get("seleccionado"),
                "cantidad_compra": row.get("cantidad_compra"),
                "edicion_manual": row.get("edicion_manual"),
            }
            for row in self.filas
        }
        try:
            days = self._days()
            budget = self._budget()
            raw_rows = self.cargar_recomendaciones(marca=None, dias=days, presupuesto=None)
            self.filas = preparar_recomendaciones(
                raw_rows, presupuesto=budget, exclusiones=self.exclusiones,
                proveedor=self.provider_var.get(),
                presentaciones=self.exclusiones.presentaciones(),
            )
            for row in self.filas:
                prior = previous.get(row["clave"])
                if not prior or row.get("exclusion"):
                    continue
                row.update(prior)
            self._update_filter_options(raw_rows)
            self._recalcular()
        except Exception as exc:
            messagebox.showerror("No se pudieron actualizar", str(exc), parent=self)

    def _update_filter_options(self, recommendations):
        try:
            catalog = self.cargar_catalogo() or []
        except Exception:
            catalog = recommendations or []
        marcas = [row.get("marca") for row in catalog]
        hilos = [row.get("hilo") for row in catalog]
        self.brand_filter.set_options(marcas)
        self.line_filter.set_options(hilos)

    def ajustar_presupuesto(self):
        try:
            self._recalcular()
        except Exception as exc:
            messagebox.showerror("Presupuesto inválido", str(exc), parent=self)

    def _pedido(self):
        return filtrar_recomendaciones(self.filas, self.brand_filter.selected(), self.line_filter.selected())

    def _recalcular(self):
        try:
            budget = self._budget()
        except ValueError as exc:
            self.warning_label.configure(text=str(exc))
            return
        aplicar_presupuesto(self._pedido(), budget)
        self._render()

    def _visible_rows(self):
        return filtrar_recomendaciones(
            self.filas,
            marcas=self.brand_filter.selected(),
            hilos=self.line_filter.selected(),
            busqueda=self.search_var.get(),
            mostrar_excluidos=self.show_excluded_var.get(),
        )

    def _render(self):
        previo = self._selected_row()
        scroll = self.tree.yview()
        self._close_editor()
        self.tree.delete(*self.tree.get_children())
        self.item_to_row.clear()
        visible = self._visible_rows()
        for index, row in enumerate(visible):
            selected = bool(row.get("seleccionado") and not row.get("exclusion") and row["costo_paquete"])
            quantity = _int(row.get("cantidad_compra"))
            subtotal = quantity * row["costo_paquete"]
            code_color = " / ".join(
                value for value in (str(row.get("color") or "").strip(), str(row.get("codigo") or "").strip()) if value
            )
            if row.get("exclusion"):
                tag = "excluded"
            elif not selected:
                tag = "not_selected"
            elif str(row.get("prioridad") or "").upper() == "URGENTE":
                tag = "urgent"
            elif str(row.get("prioridad") or "").upper() == "ALTA":
                tag = "high"
            else:
                tag = ""
            iid = f"row-{index}"
            self.item_to_row[iid] = row
            self.tree.insert("", "end", iid=iid, tags=(tag,), values=(
                "☑" if selected and quantity else "☐",
                f"{row['marca']} / {row['hilo']}",
                code_color,
                row.get("stock", 0),
                row["piezas_por_paquete"] or "Definir…",
                _int(row.get("cantidad_sugerida")),
                quantity,
                _money(row["costo_paquete"]) if row["costo_paquete"] else "—",
                _money(subtotal),
                row.get("estado_compra") or "Disponible",
            ))
            if previo and previo["clave"] == row["clave"]:
                self.tree.selection_set(iid)
                self.tree.focus(iid)
        if scroll:
            self.tree.yview_moveto(scroll[0])
        self.result_info.configure(text=f"{len(visible)} tonos")
        if visible and not self.tree.selection():
            self.tree.selection_set("row-0")
            self.tree.focus("row-0")
        self._detalle()
        self._update_totals()

    def _detalle(self, _event=None):
        row = self._selected_row()
        if not row:
            self.detail.configure(text="No hay tonos con estos filtros.")
        elif not row["piezas_por_paquete"]:
            self.detail.configure(text=f"{row['hilo']} · {row['color']}: falta definir cuántas piezas trae el paquete.")
        else:
            n = row["piezas_por_paquete"]
            cantidad = row["cantidad_compra"]
            self.detail.configure(text=(
                f"{row['hilo']} · {row['color']}   |   Reposición sugerida: {row['comprar']} piezas   |   "
                f"Pedido: {cantidad} paq. × {n} pzas. = {cantidad*n} piezas"
            ))

    def _update_totals(self):
        try:
            totals = calcular_totales(self._pedido(), self._budget())
        except ValueError:
            totals = calcular_totales(self._pedido())
        self.products_label.configure(text=str(totals["paquetes"]))
        self.pieces_label.configure(text=f"{totals['piezas']:,} piezas")
        self.total_label.configure(text=_money(totals["total"]))
        if totals["restante"] is None:
            self.remaining_label.configure(text="Sin límite", fg=TEXT)
        elif totals["excedido"]:
            self.remaining_label.configure(text=_money(totals["restante"]), fg=RED)
        else:
            self.remaining_label.configure(text=_money(totals["restante"]), fg=GREEN)
        self.warning_label.configure(
            text=(
                "Excede el límite"
                if totals["excedido"] else ""
            )
        )

    def _schedule_render(self):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(180, self._render)

    def _schedule_provider_refresh(self):
        if self._provider_job:
            self.after_cancel(self._provider_job)
        self._provider_job = self.after(350, self._refresh_exclusion_status)

    def _refresh_exclusion_status(self):
        self._provider_job = None
        for row in self.filas:
            old = row.get("exclusion")
            current = self.exclusiones.coincidencia(row, proveedor=self.provider_var.get())
            row["exclusion"] = current
            if current:
                until = str(current.get("expires_at") or "")[:10]
                provider = current.get("proveedor") or "proveedor"
                row["estado_compra"] = f"Agotado con {provider} hasta {until}"
                row["seleccionado"] = False
                row["cantidad_compra"] = 0
            elif old:
                row["seleccionado"] = True
                row["estado_compra"] = "Disponible"
        self._recalcular()

    def _seleccionar_filtrados(self, selected):
        for row in self._visible_rows():
            if row.get("exclusion"):
                continue
            row["seleccionado"] = selected
            if not selected:
                row["cantidad_compra"] = 0
            row["edicion_manual"] = False
        self._recalcular()

    def _selected_row(self):
        selection = self.tree.selection()
        return self.item_to_row.get(selection[0]) if selection else None

    def _toggle_selected(self, _event=None):
        row = self._selected_row()
        if not row or row.get("exclusion") or not row["costo_paquete"]:
            return "break"
        row["seleccionado"] = not (row.get("seleccionado") and row["cantidad_compra"])
        row["edicion_manual"] = False
        self._recalcular()
        return "break"

    def _click_incluir(self, event):
        item = self.tree.identify_row(event.y)
        if item and self.tree.identify_column(event.x) == "#1":
            self.tree.selection_set(item)
            return self._toggle_selected()

    def editar_actual(self):
        sel = self.tree.selection()
        if sel:
            self._edit_quantity(sel[0])
        else:
            messagebox.showinfo("Editar paquetes", "Selecciona un tono.", parent=self)

    def _double_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if not item:
            return
        self.tree.selection_set(item)
        if column == "#5":
            self.configurar_paquete()
        elif column == "#7":
            self._edit_quantity(item)

    def _edit_quantity(self, item):
        row = self.item_to_row.get(item)
        if not row or row.get("exclusion"):
            return
        if not row["piezas_por_paquete"]:
            self.configurar_paquete()
            return
        if not row["costo_paquete"]:
            messagebox.showinfo("Sin costo", "Falta el costo de adquisición de este tono.", parent=self)
            return
        bbox = self.tree.bbox(item, "#7")
        if not bbox:
            return
        self._close_editor()
        x, y, width, height = bbox
        editor = ttk.Spinbox(self.tree, from_=0, to=99999)
        editor.set(str(_int(row.get("cantidad_compra"))))
        editor.select_range(0, "end")
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()
        self._editor = editor

        def save(_event=None):
            if self._editor is not editor:
                return "break"
            try:
                quantity = int(editor.get())
                if quantity < 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Cantidad inválida", "La cantidad debe ser un entero igual o mayor que cero.", parent=self)
                editor.focus_set()
                return "break"
            row["cantidad_compra"] = quantity
            row["seleccionado"] = quantity > 0
            row["edicion_manual"] = True
            self._close_editor()
            self._recalcular()
            return "break"

        editor.bind("<Return>", save)
        editor.bind("<FocusOut>", save)
        editor.bind("<Escape>", lambda _event: self._close_editor())

    def _close_editor(self):
        editor, self._editor = self._editor, None
        if editor is not None:
            try:
                editor.destroy()
            except tk.TclError:
                pass

    def configurar_paquete(self):
        row = self._selected_row()
        if not row:
            messagebox.showinfo("Piezas por paquete", "Selecciona primero un tono de la línea.", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("Piezas por paquete")
        dialog.transient(self)
        dialog.grab_set()
        form = ttk.Frame(dialog, padding=16)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text=f"{row['marca']} / {row['hilo']}", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(form, text="Piezas que contiene un paquete").pack(anchor="w", pady=(12, 2))
        size = tk.StringVar(dialog, value=str(row["piezas_por_paquete"] or ""))
        field = ttk.Spinbox(form, from_=1, to=99999, textvariable=size)
        field.pack(fill="x")
        field.focus_set()
        scope = tk.BooleanVar(dialog, value=False)
        ttk.Radiobutton(form, text="Toda la línea", variable=scope, value=False).pack(anchor="w", pady=(12, 0))
        ttk.Radiobutton(form, text=f"Solo {row['color']} / {row['codigo']}", variable=scope, value=True).pack(anchor="w")

        def guardar(_event=None):
            try:
                n = int(size.get())
                self.exclusiones.guardar_presentacion(row, n, solo_producto=scope.get())
                sizes = self.exclusiones.presentaciones()
            except (ValueError, RuntimeError) as exc:
                messagebox.showerror("No se pudo guardar", str(exc) if isinstance(exc, RuntimeError)
                                     else "Indica un número entero mayor que cero.", parent=dialog)
                return
            for item in self.filas:
                nuevo = piezas_por_paquete(item, sizes)
                if nuevo != item["piezas_por_paquete"]:
                    aplicar_presentacion(item, nuevo)
            dialog.destroy()
            self._recalcular()

        buttons = ttk.Frame(form)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Cancelar", command=dialog.destroy).pack(side="left")
        ttk.Button(buttons, text="Guardar tamaño", command=guardar).pack(side="right")
        dialog.bind("<Return>", guardar)
        dialog.bind("<Escape>", lambda _: dialog.destroy())

    def excluir_seleccion(self):
        row = self._selected_row()
        if not row:
            messagebox.showinfo("Selecciona un producto", "Selecciona primero un producto de la tabla.", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("Exclusión temporal")
        dialog.geometry("470x360")
        dialog.resizable(False, False)
        dialog.configure(bg="white")
        dialog.transient(self)
        dialog.grab_set()
        tk.Label(dialog, text="Agotado con proveedor", bg="white", fg=TEXT, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=18, pady=(16, 2))
        tk.Label(
            dialog,
            text=f"{row.get('marca', '')} · {row.get('hilo', '')} · {row.get('codigo', '')} {row.get('color', '')}",
            bg="white", fg=MUTED, wraplength=420, justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 14))
        form = tk.Frame(dialog, bg="white")
        form.pack(fill="both", expand=True, padx=18)
        provider_var = tk.StringVar(value=self.provider_var.get())
        days_var = tk.StringVar(value="15")
        scope_var = tk.StringVar(value="producto")
        reason_var = tk.StringVar()
        fields = (
            ("Proveedor (opcional)", ttk.Entry(form, textvariable=provider_var)),
            ("Duración en días", ttk.Spinbox(form, from_=1, to=365, textvariable=days_var)),
            ("Observación", ttk.Entry(form, textvariable=reason_var)),
        )
        for index, (label, widget) in enumerate(fields):
            tk.Label(form, text=label, bg="white", fg=TEXT, font=("Segoe UI", 9, "bold")).grid(row=index, column=0, sticky="w", pady=7)
            widget.grid(row=index, column=1, sticky="ew", padx=(12, 0), pady=7)
        form.grid_columnconfigure(1, weight=1)
        tk.Label(form, text="Aplicar a", bg="white", fg=TEXT, font=("Segoe UI", 9, "bold")).grid(row=3, column=0, sticky="w", pady=7)
        scope = ttk.Combobox(form, textvariable=scope_var, state="readonly", values=("producto", "linea"))
        scope.grid(row=3, column=1, sticky="ew", padx=(12, 0), pady=7)
        tk.Label(
            form, text="La exclusión vencerá automáticamente y también puede restaurarse antes.",
            bg="white", fg=MUTED, wraplength=390, justify="left",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 4))

        def save():
            try:
                self.exclusiones.agregar(
                    row, dias=days_var.get(), motivo=reason_var.get(),
                    proveedor=provider_var.get(), alcance=scope_var.get(),
                )
            except Exception as exc:
                messagebox.showerror("No se pudo guardar", str(exc), parent=dialog)
                return
            dialog.destroy()
            self._refresh_exclusion_status()

        buttons = tk.Frame(dialog, bg="white")
        buttons.pack(fill="x", padx=18, pady=16)
        ttk.Button(buttons, text="Cancelar", command=dialog.destroy).pack(side="right")
        tk.Button(
            buttons, text="Guardar exclusión", command=save, bg=AMBER, fg="white",
            relief="flat", padx=14, pady=6, cursor="hand2",
        ).pack(side="right", padx=(0, 8))

    def ver_exclusiones(self):
        dialog = tk.Toplevel(self)
        dialog.title("Exclusiones temporales")
        dialog.geometry("1050x520")
        dialog.configure(bg=PALE)
        dialog.transient(self)
        tk.Label(
            dialog, text="Exclusiones temporales y reversibles", bg=NAVY, fg="white",
            font=("Segoe UI", 15, "bold"), padx=16, pady=12,
        ).pack(fill="x")
        frame = tk.Frame(dialog, bg="white", bd=1, relief="solid")
        frame.pack(fill="both", expand=True, padx=12, pady=12)
        columns = ("alcance", "producto", "proveedor", "vence", "estado", "motivo")
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        widths = (90, 330, 140, 130, 100, 230)
        for column, width in zip(columns, widths):
            tree.heading(column, text=column.capitalize())
            tree.column(column, width=width, anchor="w")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        entries = self.exclusiones.listar(incluir_inactivas=True)
        by_item = {}
        for index, entry in enumerate(entries):
            product = " · ".join(
                value for value in (
                    entry.get("marca"), entry.get("hilo"),
                    entry.get("codigo"), entry.get("color"),
                ) if value
            )
            iid = f"exclusion-{index}"
            by_item[iid] = entry
            tree.insert("", "end", iid=iid, values=(
                entry.get("alcance"), product, entry.get("proveedor") or "Todos",
                str(entry.get("expires_at") or "")[:10], entry.get("estado"),
                entry.get("motivo") or "",
            ))

        def restore():
            selected = tree.selection()
            entry = by_item.get(selected[0]) if selected else None
            if not entry:
                messagebox.showinfo("Selecciona una exclusión", "Selecciona una fila para restaurarla.", parent=dialog)
                return
            if entry.get("estado") != "ACTIVA":
                messagebox.showinfo("Sin cambios", "La exclusión ya no está activa.", parent=dialog)
                return
            if self.exclusiones.restaurar(entry.get("id")):
                dialog.destroy()
                self._refresh_exclusion_status()

        bottom = tk.Frame(dialog, bg=PALE)
        bottom.pack(fill="x", padx=12, pady=(0, 12))
        tk.Button(
            bottom, text="Restaurar disponibilidad", command=restore,
            bg=GREEN, fg="white", relief="flat", padx=14, pady=6, cursor="hand2",
        ).pack(side="right")
        ttk.Button(bottom, text="Cerrar", command=dialog.destroy).pack(side="right", padx=8)

    def exportar_a_excel(self):
        self._export("xlsx")

    def exportar_a_pdf(self):
        self._export("pdf")

    def _export(self, extension):
        try:
            budget = self._budget()
        except ValueError as exc:
            messagebox.showerror("Presupuesto inválido", str(exc), parent=self)
            return
        if self._provider_job:
            self.after_cancel(self._provider_job)
            self._refresh_exclusion_status()
        rows = seleccion_exportable(self._pedido())
        if not rows:
            messagebox.showinfo("Sin productos", "Selecciona al menos un producto con cantidad mayor que cero.", parent=self)
            return
        totals = calcular_totales(self._pedido(), budget)
        if totals["excedido"]:
            proceed = messagebox.askyesno(
                "Presupuesto excedido",
                "La selección supera el presupuesto. ¿Deseas exportarla de todas formas?",
                parent=self,
            )
            if not proceed:
                return
        folio = crear_folio_pedido()
        filename = f"Pedido_Hilorama_{folio}.{extension}"
        path = filedialog.asksaveasfilename(
            parent=self, title=f"Guardar pedido en {extension.upper()}",
            defaultextension=f".{extension}", initialfile=filename,
            filetypes=[("Excel", "*.xlsx")] if extension == "xlsx" else [("PDF", "*.pdf")],
        )
        if not path:
            return
        try:
            if extension == "xlsx":
                result = exportar_excel(path, rows, proveedor=self.provider_var.get(), folio=folio)
            else:
                root = Path(__file__).resolve().parents[2]
                result = exportar_pdf(
                    path, rows, proveedor=self.provider_var.get(), folio=folio,
                    logo_path=root / "logo_hilorama.png",
                )
        except Exception as exc:
            messagebox.showerror("No se pudo exportar", str(exc), parent=self)
            return
        messagebox.showinfo(
            "Pedido exportado",
            f"Archivo guardado correctamente.\n\n{result['productos']} productos · "
            f"{result['paquetes']} paquetes ({result['piezas']} piezas) · {_money(result['total'])}",
            parent=self,
        )


def abrir_que_comprar(parent, cargar_recomendaciones, cargar_catalogo):
    return QueComprarWindow(parent, cargar_recomendaciones, cargar_catalogo)
