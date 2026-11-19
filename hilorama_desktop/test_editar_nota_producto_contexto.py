import os
import unittest


os.environ.setdefault("HILORAMA_DATA_MODE", "api")

from ver_cotizaciones import (  # noqa: E402
    ProductoContextoAmbiguoError,
    _seleccionar_producto_contexto,
)


class SeleccionProductoContextoTests(unittest.TestCase):
    def setUp(self):
        self.productos = [
            {
                "id": 126,
                "marca": "ALIZE",
                "hilo": "VELLUTO",
                "color": "ROJO",
                "codigo": "026",
            },
            {
                "id": 226,
                "marca": "KARINA",
                "hilo": "KOMFY MINI",
                "color": "AZUL",
                "codigo": 26,
            },
            {
                "id": 326,
                "marca": "OTRA",
                "hilo": "OTRO HILO",
                "color": "VERDE",
                "codigo": "26",
            },
        ]

    def test_codigo_repetido_respeta_marca_e_hilo(self):
        producto = _seleccionar_producto_contexto(
            self.productos,
            "26",
            "ALIZE",
            "VELLUTO",
        )

        self.assertEqual(producto["id"], 126)
        self.assertEqual(producto["marca"], "ALIZE")
        self.assertEqual(producto["hilo"], "VELLUTO")

    def test_codigo_numerico_acepta_ceros_a_la_izquierda(self):
        producto = _seleccionar_producto_contexto(
            self.productos,
            26,
            "alize",
            "velluto",
        )

        self.assertEqual(producto["id"], 126)

    def test_sin_contexto_no_elige_el_primer_codigo_repetido(self):
        with self.assertRaises(ProductoContextoAmbiguoError):
            _seleccionar_producto_contexto(self.productos, "26")

    def test_contexto_inexistente_no_hace_fallback_global(self):
        producto = _seleccionar_producto_contexto(
            self.productos,
            "26",
            "ALIZE",
            "KOMFY MINI",
        )

        self.assertIsNone(producto)


if __name__ == "__main__":
    unittest.main()
