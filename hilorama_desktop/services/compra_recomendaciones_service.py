"""Logica de seleccion y exclusiones para el modulo Que comprar."""

from __future__ import annotations

import json
import os
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

try:
    from ..security.local_secure_store import get_session_file_path
except ImportError:
    from hilorama_desktop.security.local_secure_store import get_session_file_path


PRIORIDAD_ORDEN = {"URGENTE": 0, "ALTA": 1, "MEDIA": 2, "NORMAL": 3}


def _texto(valor):
    return str(valor or "").strip()


def _normalizar(valor):
    return _texto(valor).upper()


def _entero(valor, default=0):
    try:
        return max(0, int(float(valor)))
    except (TypeError, ValueError):
        return default


def _numero(valor, default=0.0):
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return default


def clave_producto(producto):
    producto_id = producto.get("producto_id") or producto.get("id")
    if producto_id not in (None, ""):
        return f"id:{producto_id}"
    partes = (
        _normalizar(producto.get("marca")),
        _normalizar(producto.get("hilo")),
        _normalizar(producto.get("color")),
        _normalizar(producto.get("codigo")),
    )
    return "producto:" + "|".join(partes)


def clave_linea(fila):
    return json.dumps([_normalizar(fila.get(c)) for c in ("marca", "hilo")], ensure_ascii=False)


def piezas_por_paquete(fila, presentaciones):
    linea = clave_linea(fila)
    base = 5 if (_normalizar(fila.get("marca")), _normalizar(fila.get("hilo"))) in {
        ("ALIZE", "VELLUTO"), ("KARINA", "KOMFY MINI")
    } else 0
    return presentaciones.get(clave_producto(fila), presentaciones.get(linea, base))


def aplicar_presentacion(fila, piezas):
    """La demanda y el costo de catálogo son por pieza; el pedido es por paquetes."""
    fila["piezas_por_paquete"] = piezas
    fila["cantidad_sugerida"] = (fila["comprar"] + piezas - 1) // piezas if piezas else 0
    fila["costo_paquete"] = (Decimal(str(fila["costo_unitario"])) * piezas).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def preparar_recomendaciones(recomendaciones, presupuesto=None, exclusiones=None, proveedor="", presentaciones=None):
    """Normaliza filas y reparte el presupuesto sin modificar los datos originales."""
    filas = []
    for original in recomendaciones or []:
        fila = deepcopy(dict(original))
        necesidad = _entero(fila.get("comprar"))
        costo = max(0.0, _numero(fila.get("costo_unitario")))
        exclusion = exclusiones.coincidencia(fila, proveedor=proveedor) if exclusiones else None
        fila.update({
            "clave": clave_producto(fila),
            "comprar": necesidad,
            "cantidad_compra": 0,
            "costo_unitario": costo,
            "seleccionado": exclusion is None,
            "edicion_manual": False,
            "exclusion": exclusion,
            "estado_compra": estado_disponibilidad(fila, exclusion),
        })
        aplicar_presentacion(fila, piezas_por_paquete(fila, presentaciones or {}))
        filas.append(fila)

    filas.sort(key=lambda row: (
        PRIORIDAD_ORDEN.get(_normalizar(row.get("prioridad")), 9),
        -_numero(row.get("score")),
        _normalizar(row.get("marca")),
        _normalizar(row.get("hilo")),
        _normalizar(row.get("color")),
        _normalizar(row.get("codigo")),
    ))
    aplicar_presupuesto(filas, presupuesto)
    return filas


def aplicar_presupuesto(filas, presupuesto=None, respetar_manuales=True):
    """Asigna cantidades sugeridas por prioridad sin exceder el presupuesto."""
    sin_limite = presupuesto is None
    restante = Decimal(str(presupuesto or 0))

    if respetar_manuales and not sin_limite:
        for fila in filas:
            if fila.get("edicion_manual") and fila.get("seleccionado") and not fila.get("exclusion"):
                restante -= _entero(fila.get("cantidad_compra")) * fila["costo_paquete"]
        restante = max(Decimal(0), restante)

    for fila in filas:
        if fila.get("exclusion"):
            fila["estado_compra"] = estado_disponibilidad(fila, fila["exclusion"])
            fila["cantidad_compra"] = 0
            continue
        if not fila["piezas_por_paquete"] or not fila["costo_paquete"]:
            fila["cantidad_compra"] = 0
            fila["estado_compra"] = "Definir paquete" if not fila["piezas_por_paquete"] else "Sin costo registrado"
            continue
        if not fila.get("seleccionado"):
            fila["cantidad_compra"] = 0
            fila["estado_compra"] = "No incluido"
            continue
        if respetar_manuales and fila.get("edicion_manual"):
            fila["estado_compra"] = "Ajuste manual"
            continue

        sugerida = _entero(fila.get("cantidad_sugerida"))
        costo = fila["costo_paquete"]
        if sin_limite:
            cantidad = sugerida
        else:
            cantidad = min(sugerida, int(restante // costo))
            restante -= cantidad * costo
        fila["cantidad_compra"] = max(0, cantidad)
        if fila["cantidad_compra"] == 0 and sugerida > 0 and not sin_limite:
            fila["estado_compra"] = "Fuera de presupuesto"
        elif fila["cantidad_compra"] < sugerida and not sin_limite:
            fila["estado_compra"] = "Ajustado al presupuesto"
        else:
            fila["estado_compra"] = "Disponible"
    return filas


def filtrar_recomendaciones(filas, marcas=None, hilos=None, busqueda="", mostrar_excluidos=True):
    marcas = {_normalizar(valor) for valor in (marcas or []) if _texto(valor)}
    hilos = {_normalizar(valor) for valor in (hilos or []) if _texto(valor)}
    termino = _normalizar(busqueda)
    resultado = []
    for fila in filas or []:
        if marcas and _normalizar(fila.get("marca")) not in marcas:
            continue
        if hilos and _normalizar(fila.get("hilo")) not in hilos:
            continue
        if not mostrar_excluidos and fila.get("exclusion"):
            continue
        texto = " ".join(_texto(fila.get(campo)) for campo in (
            "marca", "hilo", "color", "codigo", "estado_compra", "motivo"
        )).upper()
        if termino and termino not in texto:
            continue
        resultado.append(fila)
    return resultado


def calcular_totales(filas, presupuesto=None):
    elegidas = seleccion_exportable(filas)
    piezas = sum(fila["piezas_pedido"] for fila in elegidas)
    total = sum(fila["subtotal"] for fila in elegidas)
    limite = Decimal(str(presupuesto or 0))
    restante = limite - total if presupuesto is not None else None
    return {
        "productos": len(elegidas),
        "piezas": piezas,
        "paquetes": sum(fila["cantidad_compra"] for fila in elegidas),
        "total": round(total, 2),
        "presupuesto": round(limite, 2),
        "restante": round(restante, 2) if restante is not None else None,
        "excedido": bool(restante is not None and restante < -0.005),
    }


def seleccion_exportable(filas):
    resultado = []
    for fila in filas or []:
        cantidad = _entero(fila.get("cantidad_compra"))
        if not fila.get("seleccionado") or fila.get("exclusion") or cantidad <= 0 or not fila["costo_paquete"]:
            continue
        copia = dict(fila)
        copia["cantidad_compra"] = cantidad
        copia["piezas_pedido"] = cantidad * fila["piezas_por_paquete"]
        copia["subtotal"] = cantidad * fila["costo_paquete"]
        resultado.append(copia)
    return resultado


def estado_disponibilidad(fila, exclusion=None):
    if exclusion:
        hasta = _texto(exclusion.get("expires_at"))[:10]
        proveedor = _texto(exclusion.get("proveedor"))
        detalle = f" con {proveedor}" if proveedor else ""
        return f"Agotado{detalle} hasta {hasta}"
    if _numero(fila.get("costo_unitario")) <= 0:
        return "Sin costo registrado"
    return "Disponible"


class TemporaryExclusionStore:
    """Historial local de exclusiones temporales y reversibles."""

    VERSION = 1

    def __init__(self, path=None, now_provider=None):
        self.path = Path(path) if path else Path(get_session_file_path()).with_name("que_comprar_exclusiones.json")
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc).astimezone())

    def presentaciones(self):
        return self._read().get("piezas_por_linea", {})

    def guardar_presentacion(self, fila, piezas, solo_producto=False):
        if type(piezas) is not int or piezas < 1:
            raise ValueError("Indica un número entero de piezas mayor que cero.")
        data = self._read()
        clave = clave_producto(fila) if solo_producto else clave_linea(fila)
        data.setdefault("piezas_por_linea", {})[clave] = piezas
        self._write(data)

    def listar(self, incluir_inactivas=True):
        entries = self._read().get("exclusiones", [])
        resultado = []
        now = self.now_provider()
        for entry in entries:
            item = dict(entry)
            item["estado"] = self._estado(item, now)
            if incluir_inactivas or item["estado"] == "ACTIVA":
                resultado.append(item)
        resultado.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        return resultado

    def coincidencia(self, producto, proveedor=""):
        proveedor_actual = _normalizar(proveedor)
        for entry in self.listar(incluir_inactivas=False):
            proveedor_regla = _normalizar(entry.get("proveedor"))
            if proveedor_regla and proveedor_regla != proveedor_actual:
                continue
            if entry.get("alcance") == "linea":
                if (
                    _normalizar(entry.get("marca")) == _normalizar(producto.get("marca"))
                    and _normalizar(entry.get("hilo")) == _normalizar(producto.get("hilo"))
                ):
                    return entry
                continue
            entry_id = entry.get("producto_id")
            product_id = producto.get("producto_id") or producto.get("id")
            if entry_id not in (None, "") and product_id not in (None, ""):
                if str(entry_id) == str(product_id):
                    return entry
                continue
            if all(
                _normalizar(entry.get(campo)) == _normalizar(producto.get(campo))
                for campo in ("marca", "hilo", "color", "codigo")
            ):
                return entry
        return None

    def agregar(self, producto, dias, motivo="", proveedor="", alcance="producto"):
        dias = _entero(dias)
        if dias < 1 or dias > 365:
            raise ValueError("La exclusión debe durar entre 1 y 365 días.")
        if alcance not in {"producto", "linea"}:
            raise ValueError("Alcance de exclusión inválido.")
        now = self.now_provider()
        entry = {
            "id": uuid.uuid4().hex,
            "alcance": alcance,
            "producto_id": producto.get("producto_id") or producto.get("id"),
            "marca": _texto(producto.get("marca")),
            "hilo": _texto(producto.get("hilo")),
            "color": _texto(producto.get("color")) if alcance == "producto" else "",
            "codigo": _texto(producto.get("codigo")) if alcance == "producto" else "",
            "proveedor": _texto(proveedor),
            "motivo": _texto(motivo),
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(days=dias)).isoformat(),
            "active": True,
            "restored_at": None,
        }
        data = self._read()
        data.setdefault("exclusiones", []).append(entry)
        self._write(data)
        return dict(entry)

    def restaurar(self, exclusion_id):
        data = self._read()
        found = False
        for entry in data.get("exclusiones", []):
            if entry.get("id") == exclusion_id and entry.get("active", True):
                entry["active"] = False
                entry["restored_at"] = self.now_provider().isoformat()
                found = True
                break
        if found:
            self._write(data)
        return found

    def _estado(self, entry, now):
        if not entry.get("active", True):
            return "RESTAURADA"
        expires_at = _parse_datetime(entry.get("expires_at"))
        if not expires_at or expires_at <= now:
            return "VENCIDA"
        return "ACTIVA"

    def _read(self):
        if not self.path.exists():
            return {"version": self.VERSION, "exclusiones": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError("No se pudo leer el historial de exclusiones.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("exclusiones", []), list):
            raise RuntimeError("El historial de exclusiones tiene un formato inválido.")
        data.setdefault("version", self.VERSION)
        data.setdefault("exclusiones", [])
        return data

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temp_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temp_path, self.path)
        except OSError as exc:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError("No se pudieron guardar las exclusiones temporales.") from exc


def _parse_datetime(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone()
