import os
import unittest
from unittest.mock import patch


os.environ.setdefault("HILORAMA_DATA_MODE", "api")

import ver_clientes  # noqa: E402


class EdicionDireccionEnvioTests(unittest.TestCase):
    def test_campos_autocompletados_tienen_control_independiente(self):
        self.assertEqual(
            ver_clientes.CAMPOS_DIRECCION_CP_PROTEGIDOS,
            (
                ("Estado", "estado"),
                ("Municipio", "municipio"),
                ("Colonia", "colonia"),
            ),
        )

    @patch("ver_clientes.is_legacy_sales_override_key", return_value=True)
    def test_autorizacion_incluye_cliente_y_campo(self, validar):
        resultado = ver_clientes._validar_edicion_direccion(
            "clave-de-prueba",
            42,
            "municipio",
        )

        self.assertTrue(resultado)
        validar.assert_called_once_with(
            "clave-de-prueba",
            {
                "accion": "editar_direccion_envio_manual",
                "cliente_id": 42,
                "campo": "municipio",
            },
        )

    @patch("ver_clientes.is_legacy_sales_override_key", return_value=False)
    def test_clave_incorrecta_no_autoriza(self, validar):
        self.assertFalse(
            ver_clientes._validar_edicion_direccion("incorrecta", 42, "estado")
        )


if __name__ == "__main__":
    unittest.main()
