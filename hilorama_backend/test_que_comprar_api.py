"""Contrato de lectura para recomendaciones de compra por producto exacto."""

from contextlib import nullcontext
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import hilorama_backend.app as backend


class _Result:
    def __init__(self, rows=None):
        self.rows = rows or []

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if "FROM productos p" in sql:
            return _Result([{
                "producto_id": 228,
                "marca": "KARINA",
                "hilo": "KOMFY MINI",
                "color": "BLANCO",
                "codigo": "1",
                "stock": 10,
                "estado": "OK",
                "costo_unitario": 15,
                "venta_unitaria": 30,
            }])
        return _Result([])


class QueComprarApiTest(unittest.TestCase):
    def setUp(self):
        backend.app.config.update(TESTING=True)
        self.client = backend.app.test_client()

    def test_estadisticas_incluyen_producto_id_sin_escrituras(self):
        conn = _Connection()
        product_columns = {
            "id", "marca", "hilo", "color", "codigo", "stock", "estado",
            "costo_neto", "precio", "tipo_producto", "es_inventariable",
        }
        with (
            patch.object(backend, "_require_license_api", return_value=({"usuario_id": 1}, None)),
            patch.object(backend, "get_conn", return_value=nullcontext(conn)),
            patch.object(backend, "_tabla_existe_api", side_effect=lambda _conn, table: table == "productos"),
            patch.object(backend, "_columnas_tabla_api", return_value=product_columns),
        ):
            response = self.client.get("/api/reportes/estadisticas-almacen?dias=90")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["estadisticas"][0]["producto_id"], 228)
        sql = "\n".join(call[0] for call in conn.calls)
        self.assertIn("p.id", sql)
        self.assertNotIn("UPDATE ", sql.upper())
        self.assertNotIn("INSERT ", sql.upper())
        self.assertNotIn("DELETE ", sql.upper())


if __name__ == "__main__":
    unittest.main()
