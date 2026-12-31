from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from hilorama_desktop.services.pedido_compra_export_service import exportar_excel, exportar_pdf


def _rows(count):
    return [
        {
            "marca": "ALIZE" if index % 2 == 0 else "KARINA",
            "hilo": "VELLUTO" if index % 2 == 0 else "KOMFY MINI",
            "codigo": str(index + 1),
            "color": f"COLOR {index + 1}",
            "cantidad_compra": index % 5 + 1,
            "costo_unitario": 35.5 + index,
            "piezas_por_paquete": 5,
            "piezas_pedido": (index % 5 + 1) * 5,
            "costo_paquete": (35.5 + index) * 5,
            "subtotal": (index % 5 + 1) * (35.5 + index) * 5,
        }
        for index in range(count)
    ]


class PedidoCompraExportTest(unittest.TestCase):
    def test_pdf_pequeno_y_grande_son_validos(self):
        with tempfile.TemporaryDirectory() as temp:
            for count in (2, 85):
                path = Path(temp) / f"pedido-{count}.pdf"
                result = exportar_pdf(
                    path, _rows(count), proveedor="Proveedor de prueba",
                    folio=f"TEST-{count}", fecha=datetime(2026, 11, 19, 10, 30),
                )
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_size, 1000)
                self.assertEqual(path.read_bytes()[:4], b"%PDF")
                self.assertEqual(result["productos"], count)
                self.assertEqual(result["piezas"], 5 * result["paquetes"])

    def test_excel_real_con_filtros_y_formulas(self):
        try:
            from openpyxl import load_workbook
        except ImportError:
            self.skipTest("openpyxl no instalado")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "pedido.xlsx"
            result = exportar_excel(
                path, _rows(4), proveedor="Proveedor de prueba",
                folio="TEST-XLSX", fecha=datetime(2026, 11, 19, 10, 30),
            )
            workbook = load_workbook(path, data_only=False)
            sheet = workbook["Pedido"]
            self.assertEqual(sheet["A1"].value, "HILORAMA")
            self.assertEqual(sheet["A2"].value, "PEDIDO DE MERCANCÍA")
            self.assertEqual(sheet.freeze_panes, "A8")
            self.assertTrue(sheet.auto_filter.ref.startswith("A7:H"))
            self.assertEqual(sheet["D7"].value, "Paquetes")
            self.assertEqual(sheet["E8"].value, 177.5)
            self.assertEqual(sheet["H8"].value, "=D8*G8")
            self.assertEqual(sheet["F8"].value, "=D8*E8")
            self.assertEqual(result["productos"], 4)
            workbook.close()

    def test_exportar_sin_filas_falla_claro(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "No hay productos"):
                exportar_pdf(Path(temp) / "vacio.pdf", [])


if __name__ == "__main__":
    unittest.main()
