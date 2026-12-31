from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from hilorama_desktop.services.compra_recomendaciones_service import (
    TemporaryExclusionStore,
    aplicar_presupuesto,
    calcular_totales,
    filtrar_recomendaciones,
    preparar_recomendaciones,
    piezas_por_paquete,
    seleccion_exportable,
)


def _row(producto_id, marca, hilo, codigo, color, sugerida, costo, prioridad="MEDIA"):
    return {
        "producto_id": producto_id,
        "marca": marca,
        "hilo": hilo,
        "codigo": codigo,
        "color": color,
        "stock": 2,
        "comprar": sugerida,
        "costo_unitario": costo,
        "prioridad": prioridad,
        "score": 100,
    }


class CompraRecomendacionesTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)
        self.temp = tempfile.TemporaryDirectory()
        self.store = TemporaryExclusionStore(
            Path(self.temp.name) / "exclusiones.json",
            now_provider=lambda: self.now,
        )
        self.rows = [
            _row(1, "ALIZE", "VELLUTO", "26", "ROJO", 5, 100, "URGENTE"),
            _row(2, "KARINA", "KOMFY MINI", "26", "BLANCO", 4, 50, "ALTA"),
            _row(3, "KARINA", "KOMFY", "7", "AZUL", 6, 25, "MEDIA"),
        ]

    def tearDown(self):
        self.temp.cleanup()

    def test_presupuesto_prioriza_y_no_se_excede(self):
        rows = preparar_recomendaciones(self.rows, presupuesto=550)
        self.assertEqual(rows[0]["cantidad_compra"], 1)
        self.assertEqual(rows[1]["cantidad_compra"], 0)
        self.assertEqual(rows[2]["cantidad_compra"], 0)
        totals = calcular_totales(rows, 550)
        self.assertEqual(totals["total"], 500)
        self.assertEqual(totals["restante"], 50)
        self.assertEqual(totals["paquetes"], 1)
        self.assertEqual(totals["piezas"], 5)
        self.assertFalse(totals["excedido"])

    def test_edicion_manual_puede_advertir_exceso(self):
        rows = preparar_recomendaciones(self.rows, presupuesto=300)
        rows[0]["cantidad_compra"] = 1
        rows[0]["edicion_manual"] = True
        rows[0]["seleccionado"] = True
        aplicar_presupuesto(rows, 300)
        totals = calcular_totales(rows, 300)
        self.assertTrue(totals["excedido"])
        self.assertEqual(totals["restante"], -200)

    def test_filtros_multiples_y_busqueda(self):
        rows = preparar_recomendaciones(self.rows)
        result = filtrar_recomendaciones(rows, marcas={"ALIZE", "KARINA"}, hilos={"VELLUTO", "KOMFY MINI"})
        self.assertEqual([row["producto_id"] for row in result], [1, 2])
        result = filtrar_recomendaciones(rows, busqueda="blanco")
        self.assertEqual([row["producto_id"] for row in result], [2])

    def test_exclusion_producto_es_temporal_y_reversible(self):
        entry = self.store.agregar(self.rows[0], 15, motivo="Sin existencia", proveedor="Proveedor A")
        self.assertIsNone(self.store.coincidencia(self.rows[0], proveedor="Proveedor B"))
        self.assertEqual(self.store.coincidencia(self.rows[0], proveedor="Proveedor A")["id"], entry["id"])
        self.assertTrue(self.store.restaurar(entry["id"]))
        self.assertIsNone(self.store.coincidencia(self.rows[0], proveedor="Proveedor A"))
        history = self.store.listar()
        self.assertEqual(history[0]["estado"], "RESTAURADA")

    def test_exclusion_linea_afecta_solo_linea_y_vence(self):
        self.store.agregar(self.rows[1], 7, alcance="linea")
        self.assertIsNotNone(self.store.coincidencia(self.rows[1]))
        same_line = _row(20, "KARINA", "KOMFY MINI", "99", "NEGRO", 2, 50)
        self.assertIsNotNone(self.store.coincidencia(same_line))
        self.assertIsNone(self.store.coincidencia(self.rows[2]))
        self.now = self.now + timedelta(days=8)
        self.assertIsNone(self.store.coincidencia(self.rows[1]))
        self.assertEqual(self.store.listar()[0]["estado"], "VENCIDA")

    def test_excluidos_no_entran_a_seleccion_exportable(self):
        self.store.agregar(self.rows[0], 30)
        rows = preparar_recomendaciones(self.rows, exclusiones=self.store)
        exported = seleccion_exportable(rows)
        self.assertNotIn(1, [row["producto_id"] for row in exported])
        self.assertEqual({2}, {row["producto_id"] for row in exported})

    def test_costo_faltante_no_consume_presupuesto(self):
        rows = preparar_recomendaciones([
            _row(7, "ALIZE", "VELLUTO", "1", "BLANCO", 10, 0, "URGENTE")
        ], presupuesto=1000)
        self.assertEqual(rows[0]["cantidad_compra"], 0)
        self.assertEqual(rows[0]["estado_compra"], "Sin costo registrado")

    def test_reaplicar_presupuesto_respeta_ediciones_manual(self):
        rows = preparar_recomendaciones(self.rows, presupuesto=500)
        rows[1]["cantidad_compra"] = 2
        rows[1]["seleccionado"] = True
        rows[1]["edicion_manual"] = True
        aplicar_presupuesto(rows, 500, respetar_manuales=True)
        self.assertEqual(rows[1]["cantidad_compra"], 2)

    def test_paquetes_exactos_y_redondeo_de_demanda(self):
        for pz, esperado in [(1, 1), (5, 1), (7, 2), (10, 2)]:
            fila = dict(self.rows[0], comprar=pz, costo_unitario=0.29)
            result = preparar_recomendaciones([fila], presupuesto=2.90)
            self.assertEqual(result[0]["cantidad_sugerida"], esperado)
            self.assertEqual(result[0]["cantidad_compra"], esperado)
            self.assertEqual(result[0]["comprar"], pz)
        self.assertFalse(seleccion_exportable(preparar_recomendaciones(self.rows, presupuesto=0)))

    def test_kayro_se_configura_por_linea_o_por_tono_sin_tocar_stock(self):
        kayro = dict(self.rows[2], hilo="Kayro", comprar=11)
        otro = dict(kayro, producto_id=99, color="Rojo")
        self.assertFalse(seleccion_exportable(preparar_recomendaciones([kayro])))
        self.store.guardar_presentacion(kayro, 6)
        self.store.guardar_presentacion(otro, 10, solo_producto=True)
        saved = TemporaryExclusionStore(self.store.path).presentaciones()
        self.assertEqual(piezas_por_paquete(otro, saved), 10)
        filas = preparar_recomendaciones([kayro, otro], presentaciones=saved)
        self.assertEqual(calcular_totales(filas)["piezas"], 32)
        self.assertEqual(calcular_totales(filas)["paquetes"], 4)
        self.assertEqual(kayro["stock"], 2)

    def test_ventana_muestra_y_edita_paquetes_no_piezas(self):
        import tkinter as tk
        from hilorama_desktop.ui.que_comprar_view import QueComprarWindow

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        try:
            rows = [dict(self.rows[0], comprar=7), dict(self.rows[2], hilo="Kayro")]
            win = QueComprarWindow(root, lambda **_: rows, lambda: rows, self.store)
            win.geometry("880x560")
            root.update()
            root.after(75, root.quit)
            root.mainloop()
            root.update()
            tree = win.tree
            self.assertEqual(tree.set("row-0", "comprar"), "2")
            self.assertEqual(tree.set("row-0", "tamano"), "5")
            self.assertEqual(tree.set("row-1", "estado"), "Definir paquete")
            self.assertEqual(win.products_label.cget("text"), "2")
            self.assertIn("10 piezas", win.detail.cget("text"))
            tree.xview_moveto(0.35)
            root.update()
            win.editar_actual()
            win._editor.set("3")
            win._editor.focus_force()
            root.update()
            win._editor.event_generate("<Return>")
            root.update()
            self.assertEqual(tree.set("row-0", "comprar"), "3")
            self.assertIn("15 piezas", win.detail.cget("text"))
            win.brand_filter.variables["KARINA"].set(True)
            win._recalcular()
            self.assertEqual(win.products_label.cget("text"), "0")
            win.brand_filter.clear()
            self.assertEqual(win.products_label.cget("text"), "3")
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
