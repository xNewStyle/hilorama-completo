"""Pruebas sin datos reales. HILORAMA_EMPAQUE_PG_BIN habilita un clúster local efímero."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from hilorama_backend.services import empaque_manual as manual
from hilorama_backend.test_stock_autorizacion_postgres import SCHEMA_SQL


class Contratos(unittest.TestCase):
    def test_folios(self):
        self.assertIn("COT-00582", manual._folios("582"))
        self.assertIn("VEN-00582", manual._folios("00582"))
        self.assertEqual(["COT-00582"], manual._folios(" cot-00582 "))
        with self.assertRaises(manual.ErrorEmpaque):
            manual._folios(" ")

    def test_clave_configurable(self):
        with patch.dict(os.environ, {"HILORAMA_EMPAQUE_EDICION_CLAVE": "prueba-local"}):
            manual.validar_clave("prueba-local")
            for valor in (None, "", "1", 1, {"clave": "prueba-local"}):
                with self.assertRaises(manual.ErrorEmpaque):
                    manual.validar_clave(valor)

    def test_solo_cantidades_enteras_y_lineas_propias(self):
        for cambio in ({"item_id": 1, "cantidad": -1}, {"item_id": 1, "cantidad": 1.5},
                       {"item_id": 1, "cantidad": True}, {"item_id": 8, "cantidad": 4},
                       {"item_id": 1, "cantidad": 2, "precio": 0}, {"item_id": 1, "cantidad": 0}):
            with self.subTest(cambio=cambio), self.assertRaises(manual.ErrorEmpaque):
                manual.preparar(None, lambda *_: set(), {}, [{"id": 1, "producto_id": 7, "cantidad": 1, "empacadas": 0}],
                                [cambio], False)


@unittest.skipUnless(os.getenv("HILORAMA_EMPAQUE_PG_BIN"), "Se requiere PostgreSQL local para la integración")
class EmpaquePostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from psycopg2.extras import RealDictCursor
        from psycopg2.pool import ThreadedConnectionPool
        from database import connection
        from hilorama_backend import app as backend

        cls.backend = backend
        entorno = patch.dict(os.environ, {"HILORAMA_EMPAQUE_EDICION_CLAVE": "1"})
        entorno.start()
        cls.addClassCleanup(entorno.stop)
        os.environ.pop("DATABASE_URL", None)
        for key in list(os.environ):
            if key.startswith("PG"):
                del os.environ[key]
        binario = Path(os.environ["HILORAMA_EMPAQUE_PG_BIN"]).resolve(strict=True)
        temp = tempfile.TemporaryDirectory(prefix="hilorama_empaque_")
        cls.addClassCleanup(temp.cleanup)
        data = Path(temp.name) / "pg"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            puerto = sock.getsockname()[1]

        def pg(command, *args):
            exe = binario / (command + (".exe" if os.name == "nt" else ""))
            subprocess.run([str(exe), *args], check=True, stdout=subprocess.DEVNULL, timeout=45)

        pg("initdb", "-D", str(data), "-U", "empaque_test", "-A", "trust", "--no-locale", "-E", "UTF8")
        pg("pg_ctl", "-D", str(data), "-l", str(Path(temp.name) / "pg.log"),
           "-o", f"-h 127.0.0.1 -p {puerto} -F", "-w", "start")
        cls.addClassCleanup(pg, "pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop")
        pool = ThreadedConnectionPool(1, 5, host="127.0.0.1", port=puerto, dbname="postgres",
                                      user="empaque_test", connect_timeout=3)
        cls.addClassCleanup(pool.closeall)
        adaptador = patch.multiple(connection, get_pool=lambda: pool, RealDictCursor=RealDictCursor)
        adaptador.start()
        cls.addClassCleanup(adaptador.stop)
        with backend.get_conn() as conn:
            if Path(conn.execute("SHOW data_directory").fetchone()["data_directory"]).resolve() != data.resolve():
                raise RuntimeError("El servidor no es el clúster temporal de la prueba.")
            conn.execute(SCHEMA_SQL)
            conn.execute("""
                CREATE TABLE empacadores (id INT PRIMARY KEY, nombre TEXT, usuario TEXT, password TEXT,
                  activo BOOLEAN, rol TEXT);
                CREATE TABLE auditoria_general (id BIGSERIAL PRIMARY KEY, fecha_creacion TIMESTAMPTZ DEFAULT NOW(),
                  cliente_sistema_id INT, modulo TEXT, entidad_tipo TEXT, entidad_id TEXT, accion TEXT,
                  datos_anteriores_json JSONB, datos_nuevos_json JSONB, descripcion TEXT);
                ALTER TABLE notas ADD COLUMN empacador_id INT, ADD COLUMN fecha_finalizacion TIMESTAMPTZ,
                    ADD COLUMN fecha_asignacion TIMESTAMPTZ, ADD COLUMN fecha_envio TIMESTAMPTZ;
                INSERT INTO empacadores VALUES (11,'Prueba','empaque','ficticia',TRUE,'EMPACADOR'),
                    (12,'Otra','otra','ficticia',TRUE,'EMPACADOR');
            """)

    def setUp(self):
        self.api = self.backend.app.test_client()
        with self.backend.get_conn() as conn:
            conn.execute("""
                TRUNCATE auditoria_general, movimientos_almacen, items, productos, pagos, notas RESTART IDENTITY;
                INSERT INTO productos(id,marca,hilo,color,codigo,codigo_barras,stock,precio) VALUES
                    (23,'Marca A','Línea','Azul','26','12345',98,20),
                    (24,'Marca B','Línea','Rosa','26','12346',100,30),
                    (25,'Marca B','Línea','Verde','27','12347',1,45);
                INSERT INTO notas(id,cliente_nombre,estado,total,envio,empacador_id,fecha_finalizacion)
                    VALUES ('COT-00582','Prueba','COMPLETA',40,'{"precio":15}',11,NOW()-INTERVAL '5 days');
                INSERT INTO items(nota_id,producto_id,marca,hilo,codigo,color,cantidad,empacadas,precio)
                    VALUES ('COT-00582',23,'Marca A','Línea','26','Azul',2,2,20);
                INSERT INTO pagos(nota_id) VALUES ('COT-00582');
                INSERT INTO movimientos_almacen(tipo,referencia_tipo,referencia_id,producto_id,cantidad,cliente_sistema_id)
                    VALUES ('VENTA','NOTA','COT-00582',23,-2,7);
            """)
        login = self.api.post("/login", json={"usuario": "empaque", "password": "ficticia"})
        self.headers = {"Authorization": "Bearer " + login.get_json()["token"]}
        self.url = "/empaque/notas/COT-00582"

    def sql(self, query):
        with self.backend.get_conn() as conn:
            return conn.execute(query).fetchone() if query.startswith("SELECT") else conn.execute(query)

    def huella(self):
        return self.sql("""SELECT
            (SELECT array_agg(stock ORDER BY id) FROM productos) AS stock,
            (SELECT COUNT(*) FROM movimientos_almacen) AS movimientos,
            (SELECT COUNT(*) FROM pagos) AS pagos,
            (SELECT COUNT(*) FROM auditoria_general WHERE accion='EMPAQUE_MATERIAL_MODIFICADO') AS ajustes,
            (SELECT array_agg(cantidad ORDER BY id) FROM items) AS cantidades,
            estado, total, fecha_finalizacion, fecha_envio, empacador_id, envio FROM notas WHERE id='COT-00582'""")

    def post(self, accion, status=200, **data):
        r = self.api.post(self.url + "/" + accion, headers=self.headers, json=data)
        self.assertEqual(status, r.status_code, r.get_json())
        return r.get_json()

    def permiso(self):
        n = self.api.get(self.url, headers=self.headers).get_json()["nota"]
        return self.post("autorizar", password="1", revision=n["revision"])["permiso"]

    def guardar(self, permiso, cantidad, delta, status=200, **opciones):
        return self.post("guardar", status, permiso=permiso, confirmar=True, diferencia_centavos=delta,
                         cambios=[{"item_id": 1, "cantidad": cantidad}], **opciones)

    def test_buscar_fuera_de_cola_y_seguridad(self):
        antes = self.huella()
        self.assertEqual(self.api.get("/notas-pagadas", headers=self.headers).get_json(), [])
        self.assertEqual(self.api.get(self.url).status_code, 401)
        self.assertEqual(self.api.post(self.url + "/guardar", json={}).status_code, 401)
        detalle = self.api.get("/empaque/notas/582", headers=self.headers).get_json()["nota"]
        self.assertEqual(detalle["productos"][0]["codigo_barras"], "12345")
        self.assertEqual(detalle["envio_centavos"], 1500)
        self.assertEqual(detalle["cliente"], "Prueba")
        self.post("autorizar", 403, password="incorrecta", revision=detalle["revision"])
        self.guardar("invalido", 4, 4000, 403)
        self.assertEqual(antes, self.huella())
        permiso = self.permiso()
        self.post("guardar", 400, permiso=permiso)
        self.post("cancelar", permiso=permiso)
        self.guardar(permiso, 4, 4000, 403)
        self.assertEqual(antes, self.huella())

    def test_cerrada_agregar_retirar_repetir_y_anular(self):
        antes = self.huella()
        permiso = self.permiso()
        resultados = self.post("productos", permiso=permiso, q="26")["productos"]
        self.assertEqual({p["producto_id"] for p in resultados}, {23, 24})
        cambios = [{"item_id": 1, "cantidad": 0}, {"producto_id": 24, "cantidad": 3, "precio_centavos": 3000}]
        data = dict(permiso=permiso, cambios=cambios, confirmar=True, diferencia_centavos=5000)
        nota = self.post("guardar", **data)["nota"]
        self.assertEqual(nota["productos"][0]["empacadas"], 3)
        despues = self.huella()
        self.assertEqual(despues["stock"], [100, 97, 1])
        self.assertEqual((despues["movimientos"], despues["total"], despues["ajustes"]), (3, 90, 1))
        for campo in ("fecha_finalizacion", "estado", "envio", "empacador_id", "pagos"):
            self.assertEqual(antes[campo], despues[campo])
        self.post("guardar", 403, **data)
        self.assertEqual(self.huella(), despues)
        audit = self.sql("SELECT * FROM auditoria_general WHERE accion='EMPAQUE_MATERIAL_MODIFICADO'")
        self.assertTrue(audit["fecha_creacion"])
        datos = audit["datos_nuevos_json"]
        self.assertEqual(datos["usuario"], "empaque")
        self.assertEqual([(x["anterior"], x["nueva"]) for x in datos["cambios"]], [(2, 0), (0, 3)])
        self.assertNotIn(permiso, str(audit))
        with patch.object(self.backend, "_require_license_api", return_value=({"cliente_id": 7}, None)):
            for _ in range(2):
                r = self.api.post("/api/notas/COT-00582/anular", json={"clave": "1"})
                self.assertEqual(r.status_code, 200, r.get_json())
                self.assertEqual(self.huella()["stock"], [100, 100, 1])
        self.assertEqual(self.huella()["movimientos"], 4)

    def test_abierta_progreso_y_ciclos_validos(self):
        self.sql("UPDATE notas SET estado='INCOMPLETA',fecha_finalizacion=NULL")
        self.sql("UPDATE items SET empacadas=1")
        for cantidad, delta in [(3, 2000), (2, -2000), (3, 2000)]:
            nota = self.guardar(self.permiso(), cantidad, delta)["nota"]
            self.assertEqual(nota["estado"], "INCOMPLETA")
            self.assertEqual(nota["productos"][0]["empacadas"], 1)
            self.assertEqual(self.huella()["stock"][0], 100 - cantidad)
        self.assertEqual(self.huella()["movimientos"], 4)

    def test_enviada_y_archivada(self):
        for estado in ("ENVIADO", "ARCHIVADA", "FINALIZADA", "CERRADA"):
            self.sql(f"UPDATE notas SET estado='{estado}', fecha_envio=NOW()")
            antes = self.huella()
            nota = self.guardar(self.permiso(), int(antes["cantidades"][0]) + 1, 2000)["nota"]
            self.assertEqual(nota["estado"], estado)
            self.assertEqual(self.huella()["fecha_envio"], antes["fecha_envio"])
            self.assertEqual(nota["productos"][0]["empacadas"], nota["productos"][0]["cantidad"])

    def test_stock_insuficiente_y_autorizacion_separada(self):
        permiso = self.permiso()
        antes = self.huella()
        with patch.object(self.backend, "_cambiar_stock_con_movimiento_api") as aplicar:
            r = self.guardar(permiso, 101, 198000, 409)
            aplicar.assert_not_called()
        self.assertTrue(r["requiere_autorizacion_stock"])
        self.guardar(permiso, 101, 198000, 409, autorizacion_stock="no")
        self.assertEqual(self.huella(), antes)
        self.guardar(permiso, 101, 198000, autorizacion_stock="1")
        self.assertEqual(self.huella()["stock"][0], -1)
        self.assertEqual(self.huella()["movimientos"], 2)

    def test_doble_guardado_simultaneo(self):
        permiso = self.permiso()
        inicio = threading.Barrier(2, timeout=10)

        def enviar():
            with self.backend.app.test_client() as cliente:
                inicio.wait()
                return cliente.post(self.url + "/guardar", headers=self.headers, json={
                    "permiso": permiso, "confirmar": True, "diferencia_centavos": 2000,
                    "cambios": [{"item_id": 1, "cantidad": 3}],
                }).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = [pool.submit(enviar) for _ in range(2)]
            self.assertEqual(sorted(r.result(timeout=15) for r in resultados), [200, 403])
        huella = self.huella()
        self.assertEqual((huella["stock"][0], huella["movimientos"], huella["ajustes"]), (97, 2, 1))

    def test_no_inventariable_con_precio_de_marca(self):
        self.sql("CREATE TABLE precios(marca TEXT PRIMARY KEY, venta NUMERIC)")
        self.sql("INSERT INTO precios VALUES ('Marca B', 25)")
        self.sql("UPDATE productos SET precio=0, es_inventariable=FALSE, tipo_producto='ITEM' WHERE id=25")
        permiso = self.permiso()
        producto = self.post("productos", permiso=permiso, q="12347")["productos"][0]
        self.assertEqual(producto["precio_centavos"], 2500)
        self.post("guardar", permiso=permiso, confirmar=True, diferencia_centavos=5000,
                  cambios=[{"producto_id": 25, "cantidad": 2, "precio_centavos": 2500}])
        h = self.huella()
        self.assertEqual((h["total"], h["movimientos"], h["stock"][2]), (90, 1, 1))

    def test_dos_folios_mismo_numero_y_pago_inconsistente(self):
        self.sql("INSERT INTO notas(id,estado) VALUES ('VEN-00582','PAGADA')")
        self.assertEqual(self.api.get("/empaque/notas/582", headers=self.headers).status_code, 409)
        self.sql("UPDATE notas SET estado='VENTA_PENDIENTE' WHERE id='COT-00582'")
        n = self.api.get(self.url, headers=self.headers).get_json()["nota"]
        self.post("autorizar", 409, password="1", revision=n["revision"])

    def test_empacador_movil_busca_con_pin_sin_ddl_y_sin_datos_de_pago(self):
        from hilorama_celular import app as movil

        antes = self.huella()
        self.sql("UPDATE notas SET estado='ENVIADO', comprobante='dato_ficticio'")
        cliente = movil.app.test_client()
        url = "/api/empacador/consulta-manual/582"
        pin = {"X-Mobile-Pin": "pin-de-prueba"}
        with patch.dict(os.environ, {"MOBILE_PIN": "pin-de-prueba"}), \
                patch.object(movil, "DB", self.backend.get_conn), patch.object(movil, "ensure_schema") as ddl:
            self.assertEqual(cliente.get(url).status_code, 401)
            self.assertEqual(cliente.get(url, headers={"X-Mobile-Pin": "otro"}).status_code, 401)
            self.assertEqual(cliente.get(url.replace("582", "999"), headers=pin).status_code, 404)
            response = cliente.get(url, headers=pin)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            nota = response.get_json()
            self.assertEqual(set(nota), {"cliente", "estado", "id", "productos"})
            self.assertEqual(nota["id"], "COT-00582")
            self.assertEqual(nota["estado"], "ENVIADO")
            self.assertEqual(nota["productos"][0]["codigo_barras"], "12345")
            ddl.assert_not_called()
        self.assertEqual(self.huella(), {**antes, "estado": "ENVIADO"})

    def test_salida_previa_movil_y_envio_incluido_en_total(self):
        self.sql("ALTER TABLE movimientos_almacen ADD COLUMN IF NOT EXISTS nota_id TEXT")
        self.sql("UPDATE movimientos_almacen SET nota_id='COT-00582', tipo='SALIDA_STOCK', referencia_id=NULL")
        self.sql("UPDATE notas SET estado='VENTA_PENDIENTE', total=55, fecha_finalizacion=NULL")
        self.sql("DELETE FROM pagos")
        self.sql("UPDATE items SET empacadas=0")
        nota = self.guardar(self.permiso(), 3, 2000)["nota"]
        self.assertTrue(nota["ajusta_inventario"])
        self.assertFalse(nota["pagada"])
        self.assertEqual(nota["estado"], "VENTA_PENDIENTE")
        despues = self.huella()
        self.assertEqual((despues["total"], despues["stock"][0], despues["movimientos"]), (75, 97, 2))
        self.assertEqual(despues["pagos"], 0)

    def test_cotizacion_y_venta_pendiente_sin_descuento_y_anulada_solo_lectura(self):
        self.sql("DELETE FROM pagos")
        self.sql("DELETE FROM movimientos_almacen")
        self.sql("UPDATE items SET empacadas=0")
        self.sql("UPDATE notas SET estado='COTIZACION'")
        self.guardar(self.permiso(), 3, 2000)
        self.sql("UPDATE notas SET estado='VENTA_PENDIENTE'")
        self.guardar(self.permiso(), 4, 2000)
        self.assertEqual(self.huella()["movimientos"], 0)
        self.assertEqual(self.huella()["stock"], [98, 100, 1])
        self.sql("UPDATE notas SET estado='ANULADA'")
        n = self.api.get(self.url, headers=self.headers).get_json()["nota"]
        self.assertFalse(n["editable"])
        self.post("autorizar", 409, revision=n["revision"], password="1")

    def test_autorizacion_personal_caducidad_y_cambio_concurrente(self):
        permiso = self.permiso()
        with patch.dict(self.headers, {"Authorization": "Bearer " + self.backend.generar_token(12)}):
            self.guardar(permiso, 3, 2000, 403)
        self.sql("UPDATE auditoria_general SET fecha_creacion=NOW()-INTERVAL '16 minutes'")
        self.guardar(permiso, 3, 2000, 403)
        permiso = self.permiso()
        self.sql("UPDATE items SET empacadas=1")
        self.guardar(permiso, 3, 2000, 409)
        self.assertEqual(self.huella()["movimientos"], 1)

    def test_precio_manipulado_y_rollback_si_falla_historial(self):
        permiso = self.permiso()
        antes = self.huella()
        self.post("guardar", 409, permiso=permiso, confirmar=True, diferencia_centavos=1,
                  cambios=[{"producto_id": 24, "cantidad": 1, "precio_centavos": 1}])
        with patch.object(self.backend, "_auditar_empaque", side_effect=RuntimeError("fallo simulado")):
            self.guardar(permiso, 3, 2000, 500)
        self.assertEqual(self.huella(), antes)
