"""Consulta por folio y preparación de cambios de material, sin reabrir el empaque."""

import hashlib
import json
import os
import re
import secrets
from decimal import Decimal, ROUND_HALF_UP


class ErrorEmpaque(Exception):
    def __init__(self, mensaje, status=400):
        super().__init__(mensaje)
        self.status = status


def validar_clave(clave):
    esperada = os.environ.get("HILORAMA_EMPAQUE_EDICION_CLAVE", "1")
    if not esperada or not isinstance(clave, str) or not secrets.compare_digest(
        clave.encode(), esperada.encode()
    ):
        raise ErrorEmpaque("Contraseña de modificación incorrecta.", 403)


def _folios(valor):
    valor = valor.strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]{1,64}", valor):
        raise ErrorEmpaque("Escribe el número o folio de la nota.")
    opciones = {valor}
    formato = re.fullmatch(r"(?:(COT|VEN)-?)?([0-9]+)", valor)
    if formato:
        prefijo, numero = formato.groups()
        for tipo in ([prefijo] if prefijo else ["COT", "VEN"]):
            opciones.add(f"{tipo}-{int(numero):05d}")
    return sorted(opciones)


def centavos(valor):
    return int((Decimal(str(valor or 0)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def leer_nota(conn, folio, auth, columnas, *, bloquear=False):
    # El buscador general también compara 'pedido', que agrupa muchas notas.
    campos = columnas(conn, "notas")
    filtro = ""
    params = [_folios(folio)]
    if "cliente_sistema_id" in campos:
        filtro = " AND n.cliente_sistema_id=%s"
        params.append(auth.get("cliente_id"))
    lock = " FOR UPDATE OF n" if bloquear else ""
    seleccion = ", ".join(f"n.{campo}" for campo in
                          ("id", "estado", "cliente_id", "cliente_nombre", "envio", "fecha_pago", "total")
                          if campo in campos)
    filas = conn.execute(f"""
        SELECT {seleccion}, n.xmin::text AS version_fila FROM notas n
        WHERE n.id::text = ANY(%s){filtro} ORDER BY n.id LIMIT 2{lock}
    """, tuple(params)).fetchall()
    if not filas:
        raise ErrorEmpaque("No se encontró la nota.", 404)
    if len(filas) != 1:
        raise ErrorEmpaque("Hay varios resultados. Escribe el folio completo.", 409)
    nota = dict(filas[0])
    # La conversión desde el celular registra la salida antes de recibir el pago.
    if nota.get("estado") == "VENTA_PENDIENTE" and "nota_id" in columnas(conn, "movimientos_almacen"):
        nota["salida_movil"] = bool(conn.execute("""
            SELECT 1 FROM movimientos_almacen
            WHERE nota_id=%s AND tipo='SALIDA_STOCK' AND cantidad < 0 LIMIT 1
        """, (nota["id"],)).fetchone())
    if not nota.get("cliente_nombre") and nota.get("cliente_id"):
        cliente = conn.execute("SELECT nombre FROM clientes WHERE id=%s", (nota["cliente_id"],)).fetchone()
        nota["cliente_nombre"] = (cliente or {}).get("nombre")
    id_producto = "i.producto_id" if "producto_id" in columnas(conn, "items") else "NULL"
    barras = "NULL"
    if id_producto != "NULL" and "codigo_barras" in columnas(conn, "productos"):
        barras = "(SELECT codigo_barras FROM productos WHERE id=i.producto_id)"
    lock = " FOR UPDATE OF i" if bloquear else ""
    items = conn.execute(f"""
        SELECT i.id, {id_producto} AS producto_id, i.marca, i.hilo, i.color, i.codigo,
               i.cantidad, i.empacadas, i.precio, i.xmin::text AS version_fila, {barras} AS codigo_barras
        FROM items i WHERE i.nota_id=%s ORDER BY i.id{lock}
    """, (nota["id"],)).fetchall()
    version = [nota["id"], nota["version_fila"], [(i["id"], i["version_fila"]) for i in items]]
    nota["revision"] = hashlib.sha256(json.dumps(version).encode()).hexdigest()
    return nota, [dict(i) for i in items]


def empresa_para_ajuste(conn, nota_id, auth):
    # El cliente comprador (notas.cliente_id) NO es la licencia del negocio.
    filas = conn.execute("""
        SELECT DISTINCT cliente_sistema_id FROM movimientos_almacen
        WHERE referencia_tipo='NOTA' AND referencia_id=%s AND cliente_sistema_id IS NOT NULL
        LIMIT 2
    """, (str(nota_id),)).fetchall()
    negocios = {r["cliente_sistema_id"] for r in filas}
    if auth.get("cliente_id") is not None:
        negocios.add(auth["cliente_id"])
    if len(negocios) > 1:
        raise ErrorEmpaque("No se pudo verificar el negocio de la nota.", 409)
    return next(iter(negocios), None)


def huella(permiso, sesion):
    return hashlib.sha256(f"{permiso}:{sesion}".encode()).hexdigest()


def verificar_permiso(conn, nota, auth, permiso, sesion):
    # La última acción de este empacador cierra el permiso al guardar o cancelar.
    registro = conn.execute("""
        SELECT id, accion, datos_nuevos_json AS datos
        FROM auditoria_general
        WHERE modulo='empaque' AND entidad_tipo='nota' AND entidad_id=%s
          AND accion IN ('EMPAQUE_EDICION_INICIADA','EMPAQUE_EDICION_CANCELADA','EMPAQUE_MATERIAL_MODIFICADO')
          AND datos_nuevos_json->>'empacador_id'=%s
          AND fecha_creacion > NOW() - INTERVAL '15 minutes'
        ORDER BY id DESC LIMIT 1
    """, (str(nota["id"]), str(auth["empacador_id"]))).fetchone()
    if not (isinstance(permiso, str) and permiso and registro
            and registro["accion"] == "EMPAQUE_EDICION_INICIADA"
            and secrets.compare_digest(registro["datos"]["huella"], huella(permiso, sesion))):
        raise ErrorEmpaque("La autorización no es válida o ya terminó. Vuelve a abrir la nota.", 403)
    if registro["datos"]["revision"] != nota["revision"]:
        raise ErrorEmpaque("La nota cambió. Vuelve a buscarla antes de editar.", 409)
    return registro["id"]


def catalogo(conn, columnas, auth, *, buscar=None, ids=None):
    cols = columnas(conn, "productos")
    filtros, params = [], []
    if "cliente_sistema_id" in cols:
        filtros.append("p.cliente_sistema_id=%s")
        params.append(auth.get("cliente_id"))
    if "activo" in cols:
        filtros.append("p.activo IS TRUE")
    for campo in ("estado", "tipo_producto", "tipo"):
        if campo in cols:
            filtros.append(f"UPPER(COALESCE(p.{campo},'')) NOT IN ('ANULADO','INACTIVO','ELIMINADO')")
    precios = [f"NULLIF(p.{c},0)" for c in ("precio", "precio_venta") if c in cols]
    base = columnas(conn, "precios")
    if {"marca", "venta"} <= base:
        por_hilo = " AND pr.hilo=p.hilo" if "hilo" in base else ""
        precios.append(f"(SELECT pr.venta FROM precios pr WHERE pr.marca=p.marca{por_hilo})")
    precio = "COALESCE(" + ",".join(precios + ["0"]) + ")"
    if ids is not None:
        if not ids:
            return {}
        filtros.append("p.id=ANY(%s)")
        params.append(sorted(ids))
        final = "ORDER BY p.id FOR UPDATE OF p"
    else:
        if not isinstance(buscar, str) or not 1 <= len(buscar.strip()) <= 80:
            raise ErrorEmpaque("Busca por código, marca, hilo o color.")
        campos = ["p." + c for c in ("marca", "hilo", "color", "codigo", "codigo_barras") if c in cols]
        filtros.append(f"STRPOS(UPPER(CONCAT_WS(' ', {','.join(campos)})), UPPER(%s)) > 0")
        params.append(buscar.strip())
        barras = " OR p.codigo_barras::text=%s" if "codigo_barras" in cols else ""
        final = f"ORDER BY (p.codigo::text=%s{barras}) DESC NULLS LAST, p.marca, p.hilo, p.codigo, p.id LIMIT 30"
        params.extend([buscar.strip()] * (2 if barras else 1))
    filas = conn.execute(f"""
        SELECT p.id, p.marca, p.hilo, p.color, p.codigo, {precio} AS precio
        FROM productos p WHERE {' AND '.join(filtros)} {final}
    """, tuple(params)).fetchall()
    return {r["id"]: dict(r) for r in filas}


def material(item):
    return {k: item.get(k) for k in ("marca", "hilo", "color", "codigo")}


def producto_publico(producto):
    return {**material(producto), "producto_id": producto["id"], "precio_centavos": centavos(producto["precio"])}


def _entero(valor, minimo=1):
    if type(valor) is not int or not minimo <= valor <= 2147483647:
        raise ErrorEmpaque("Identificadores y cantidades deben ser números enteros válidos.")
    return valor


def preparar(conn, columnas, auth, originales, cambios, cerrada):
    """Solo admite diferencias explícitas. Omitir una línea nunca la elimina."""
    if not isinstance(cambios, list) or not 1 <= len(cambios) <= 500:
        raise ErrorEmpaque("Selecciona el material que quieres cambiar.")
    por_id = {i["id"]: i for i in originales}
    modificados, nuevos = {}, {}
    for linea in cambios:
        if not isinstance(linea, dict):
            raise ErrorEmpaque("Material inválido.")
        if set(linea) == {"item_id", "cantidad"}:
            item_id = _entero(linea["item_id"])
            if item_id not in por_id or item_id in modificados:
                raise ErrorEmpaque("El renglón no pertenece a la nota o se repite.")
            modificados[item_id] = _entero(linea["cantidad"], 0)
        elif set(linea) == {"producto_id", "cantidad", "precio_centavos"}:
            pid = _entero(linea["producto_id"])
            if pid in nuevos or any(i["producto_id"] == pid for i in originales):
                raise ErrorEmpaque("El producto ya está en la nota. Ajusta su cantidad.")
            nuevos[pid] = (_entero(linea["cantidad"]), _entero(linea["precio_centavos"], 0))
        else:
            raise ErrorEmpaque("Solo se pueden modificar materiales y cantidades.")

    resultado, historial = [], []
    for item in originales:
        cantidad = modificados.get(item["id"], item["cantidad"])
        if cantidad == item["cantidad"]:
            resultado.append(item)
            continue
        empacadas = cantidad if cerrada else min(int(item["empacadas"] or 0), cantidad)
        if cantidad:
            resultado.append({**item, "cantidad": cantidad, "empacadas": empacadas})
        historial.append({**material(item), "producto_id": item["producto_id"], "item_id": item["id"],
                          "anterior": int(item["cantidad"]), "nueva": cantidad})
    productos = catalogo(conn, columnas, auth, ids=nuevos)
    for pid, (cantidad, precio) in nuevos.items():
        producto = productos.get(pid)
        if not producto or precio <= 0 or precio != centavos(producto["precio"]):
            raise ErrorEmpaque("El producto o su precio cambió. Vuelve a seleccionarlo.", 409)
        item = {**material(producto), "producto_id": pid, "precio": producto["precio"],
                "cantidad": cantidad, "empacadas": cantidad if cerrada else 0}
        resultado.append(item)
        historial.append({**material(item), "producto_id": pid, "anterior": 0, "nueva": cantidad})
    if not resultado:
        raise ErrorEmpaque("No se puede dejar una nota sin material.")
    if not historial:
        raise ErrorEmpaque("No hay cambios para guardar.")
    return resultado, historial


def persistir(conn, nota_id, originales, nuevos, total_guardado):
    vigentes = {i["id"]: i for i in nuevos if i.get("id")}
    for item in originales:
        actual = vigentes.get(item["id"])
        if not actual:
            conn.execute("DELETE FROM items WHERE nota_id=%s AND id=%s", (nota_id, item["id"]))
        elif actual["cantidad"] != item["cantidad"]:
            conn.execute("""
                UPDATE items SET cantidad=%s, empacadas=%s WHERE nota_id=%s AND id=%s
            """, (actual["cantidad"], actual["empacadas"], nota_id, item["id"]))
    for item in nuevos:
        if not item.get("id"):
            conn.execute("""
                INSERT INTO items(nota_id, producto_id, marca, hilo, color, codigo, cantidad, empacadas, precio)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (nota_id, item["producto_id"], item["marca"], item["hilo"], item["color"],
                  item["codigo"], item["cantidad"], item["empacadas"], item["precio"]))
    conn.execute("UPDATE notas SET total=%s WHERE id=%s", (total_guardado, nota_id))
