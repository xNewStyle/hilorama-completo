"""Exportacion profesional de pedidos sugeridos a Excel y PDF."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path


def crear_folio_pedido(now=None):
    now = now or datetime.now()
    return now.strftime("PC-%Y%m%d-%H%M%S")


def exportar_excel(path, filas, proveedor="", folio=None, fecha=None):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError(
            "No está disponible el exportador de Excel. Instala openpyxl desde requirements_cliente.txt."
        ) from exc

    fecha = fecha or datetime.now()
    folio = folio or crear_folio_pedido(fecha)
    filas = [dict(fila) for fila in filas or []]
    if not filas:
        raise ValueError("No hay productos seleccionados para exportar.")

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Pedido"
    navy = "1F3A5F"
    blue = "DCE8F7"
    green = "E8F5EC"
    border_color = "B7C5D6"
    thin = Side(style="thin", color=border_color)

    sheet.merge_cells("A1:H1")
    sheet["A1"] = "HILORAMA"
    sheet["A1"].font = Font(size=20, bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor=navy)
    sheet["A1"].alignment = Alignment(horizontal="center")
    sheet.row_dimensions[1].height = 30

    sheet.merge_cells("A2:H2")
    sheet["A2"] = "PEDIDO DE MERCANCÍA"
    sheet["A2"].font = Font(size=14, bold=True, color=navy)
    sheet["A2"].alignment = Alignment(horizontal="center")

    sheet["A4"] = "Fecha"
    sheet["B4"] = fecha.strftime("%d/%m/%Y %H:%M")
    sheet["D4"] = "Folio"
    sheet["E4"] = folio
    sheet["A5"] = "Proveedor"
    sheet["B5"] = proveedor or "No especificado"
    for cell in ("A4", "D4", "A5"):
        sheet[cell].font = Font(bold=True, color=navy)

    headers = ("Marca", "Línea / hilo", "Código / color", "Paquetes", "MXN / paquete", "Subtotal MXN", "Pzas / paquete", "Piezas totales")
    header_row = 7
    for column, title in enumerate(headers, 1):
        cell = sheet.cell(header_row, column, title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=navy)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)

    first_data_row = header_row + 1
    for index, fila in enumerate(filas, first_data_row):
        cantidad = int(fila.get("cantidad_compra") or 0)
        costo = fila["costo_paquete"]
        codigo_color = " / ".join(
            valor for valor in (str(fila.get("codigo") or "").strip(), str(fila.get("color") or "").strip()) if valor
        )
        values = (
            fila.get("marca") or "",
            fila.get("hilo") or "",
            codigo_color,
            cantidad,
            costo,
        )
        for column, value in enumerate(values, 1):
            cell = sheet.cell(index, column, value)
            if column <= 3:
                cell.data_type = "s"
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            cell.alignment = Alignment(
                horizontal="center" if column in (4, 5) else "left",
                vertical="center",
            )
        subtotal_cell = sheet.cell(index, 6, f"=D{index}*E{index}")
        subtotal_cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        subtotal_cell.alignment = Alignment(horizontal="right")
        sheet.cell(index, 7, fila["piezas_por_paquete"])
        sheet.cell(index, 8, f"=D{index}*G{index}")
        if index % 2 == 0:
            for column in range(1, 9):
                sheet.cell(index, column).fill = PatternFill("solid", fgColor="F5F8FC")

    last_data_row = first_data_row + len(filas) - 1
    total_row = last_data_row + 2
    sheet.cell(total_row, 3, "Total paquetes").font = Font(bold=True, color=navy)
    sheet.cell(total_row, 8, f"=SUM(H{first_data_row}:H{last_data_row})")
    sheet.cell(total_row, 4, f"=SUM(D{first_data_row}:D{last_data_row})")
    sheet.cell(total_row, 5, "TOTAL").font = Font(bold=True, color=navy)
    sheet.cell(total_row, 6, f"=SUM(F{first_data_row}:F{last_data_row})")
    for column in range(3, 7):
        cell = sheet.cell(total_row, column)
        cell.fill = PatternFill("solid", fgColor=green)
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        cell.alignment = Alignment(horizontal="right" if column >= 5 else "center")
    sheet.cell(total_row, 6).font = Font(bold=True, color="176B35", size=12)

    for row in range(first_data_row, total_row + 1):
        sheet.cell(row, 5).number_format = '$#,##0.00'
        sheet.cell(row, 6).number_format = '$#,##0.00'

    widths = (18, 24, 28, 12, 18, 18, 18, 18)
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = f"A{first_data_row}"
    sheet.auto_filter.ref = f"A{header_row}:H{last_data_row}"
    sheet.sheet_view.showGridLines = False
    sheet.print_title_rows = f"1:{header_row}"
    sheet.print_area = f"A1:H{total_row}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.oddFooter.center.text = "Hilorama - Pedido de mercancía"
    sheet.oddFooter.right.text = "Página &P de &N"

    workbook.save(destination)
    return {
        "path": str(destination),
        "folio": folio,
        "productos": len(filas),
        "paquetes": sum(fila["cantidad_compra"] for fila in filas),
        "piezas": sum(fila["piezas_pedido"] for fila in filas),
        "total": sum(fila["subtotal"] for fila in filas),
    }


def exportar_pdf(path, filas, proveedor="", folio=None, fecha=None, logo_path=None):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    fecha = fecha or datetime.now()
    folio = folio or crear_folio_pedido(fecha)
    filas = [dict(fila) for fila in filas or []]
    if not filas:
        raise ValueError("No hay productos seleccionados para exportar.")

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    navy = colors.HexColor("#1F3A5F")
    light_blue = colors.HexColor("#EEF3F8")
    border = colors.HexColor("#B7C5D6")
    green = colors.HexColor("#176B35")
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "HiloramaTitle", parent=styles["Title"], fontName="Helvetica-Bold",
        fontSize=18, leading=21, textColor=navy, alignment=TA_CENTER,
    )
    subtitle_style = ParagraphStyle(
        "HiloramaSubtitle", parent=styles["Heading2"], fontName="Helvetica-Bold",
        fontSize=11, leading=14, textColor=navy, alignment=TA_CENTER,
    )
    cell_style = ParagraphStyle(
        "PedidoCell", parent=styles["BodyText"], fontSize=8, leading=10,
    )
    money_style = ParagraphStyle(
        "PedidoMoney", parent=cell_style, alignment=TA_RIGHT,
    )

    document = SimpleDocTemplate(
        str(destination), pagesize=landscape(A4),
        leftMargin=14 * mm, rightMargin=14 * mm,
        topMargin=12 * mm, bottomMargin=14 * mm,
        title="Hilorama - Pedido de mercancía", author="Hilorama",
    )
    story = []
    logo = Path(logo_path) if logo_path else None
    if logo and logo.exists():
        image = Image(str(logo), width=28 * mm, height=17 * mm, kind="proportional")
        story.append(Table([[image]], colWidths=[document.width], style=[("ALIGN", (0, 0), (-1, -1), "CENTER")]))
    story.append(Paragraph("HILORAMA", title_style))
    story.append(Paragraph("PEDIDO DE MERCANCÍA", subtitle_style))
    story.append(Spacer(1, 4 * mm))

    info = Table([
        ["Fecha", fecha.strftime("%d/%m/%Y %H:%M"), "Folio", folio],
        ["Proveedor", proveedor or "No especificado", "Productos", str(len(filas))],
    ], colWidths=[25 * mm, 75 * mm, 28 * mm, 80 * mm])
    info.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (-1, -1), navy),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(info)
    story.append(Spacer(1, 4 * mm))

    data = [[
        "Marca", "Línea / hilo", "Código / color", "Paquetes", "Pzas / paquete",
        "Piezas", "MXN / paquete", "Subtotal MXN",
    ]]
    total_piezas = 0
    total = total_paquetes = 0
    for fila in filas:
        cantidad = int(fila.get("cantidad_compra") or 0)
        costo = fila["costo_paquete"]
        subtotal = fila["subtotal"]
        total_paquetes += cantidad
        total_piezas += fila["piezas_pedido"]
        total += subtotal
        codigo_color = " / ".join(
            valor for valor in (str(fila.get("codigo") or "").strip(), str(fila.get("color") or "").strip()) if valor
        )
        data.append([
            Paragraph(_escape(fila.get("marca")), cell_style),
            Paragraph(_escape(fila.get("hilo")), cell_style),
            Paragraph(_escape(codigo_color), cell_style),
            Paragraph(str(cantidad), cell_style),
            Paragraph(str(fila["piezas_por_paquete"]), cell_style),
            Paragraph(str(fila["piezas_pedido"]), cell_style),
            Paragraph(f"${costo:,.2f}", money_style),
            Paragraph(f"${subtotal:,.2f}", money_style),
        ])

    table = Table(
        data, repeatRows=1,
        colWidths=[v * mm for v in (31, 40, 53, 22, 30, 19, 33, 32)],
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ALIGN", (3, 1), (3, -1), "CENTER"),
        ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.35, border),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), (colors.white, light_blue)),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(table)
    story.append(Spacer(1, 5 * mm))
    totals = Table([
        [f"{total_paquetes:,} paquetes", f"{total_piezas:,} piezas", "TOTAL MXN", f"${total:,.2f}"],
    ], colWidths=[42 * mm, 34 * mm, 36 * mm, 42 * mm], hAlign="RIGHT")
    totals.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#E8F5EC")),
        ("TEXTCOLOR", (0, 0), (-1, -1), green),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("ALIGN", (3, 0), (3, 0), "RIGHT"),
        ("BOX", (0, 0), (-1, -1), 0.6, border),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, border),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(totals)

    def page_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#61738F"))
        canvas.drawString(14 * mm, 8 * mm, f"Hilorama · {folio}")
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 8 * mm, f"Página {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    return {
        "path": str(destination),
        "folio": folio,
        "productos": len(filas),
        "piezas": total_piezas,
        "paquetes": total_paquetes,
        "total": round(total, 2),
    }


def _escape(value):
    from xml.sax.saxutils import escape
    return escape(str(value or ""))
