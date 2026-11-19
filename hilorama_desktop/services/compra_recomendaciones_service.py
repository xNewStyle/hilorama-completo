"""Logica de seleccion y exclusiones para el modulo Que comprar."""

from __future__ import annotations

import json
import os
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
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


def preparar_recomendaciones(recomendaciones, presupuesto=0, exclusiones=None, proveedor=""):
    """Normaliza filas y reparte el presupuesto sin modificar los datos originales."""
    filas = []
    for original in recomendaciones or []:
        fila = deepcopy(dict(original))
        sugerida = _entero(fila.get("cantidad_sugerida", fila.get("comprar")))
        costo = max(0.0, _numero(fila.get("costo_unitario")))
        exclusion = exclusiones.coincidencia(fila, proveedor=proveedor) if exclusiones else None
        fila.update({
            "clave": clave_producto(fila),
            "cantidad_sugerida": sugerida,
            "cantidad_compra": 0,
            "costo_unitario": costo,
            "seleccionado": exclusion is None,
            "edicion_manual": False,
            "exclusion": exclusion,
            "estado_compra": estado_disponibilidad(fila, exclusion),
        })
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


def aplicar_presupuesto(filas, presupuesto=0, respetar_manuales=True):
    """Asigna cantidades sugeridas por prioridad sin exceder el presupuesto."""
    limite = max(0.0, _numero(presupuesto))
    restante = limite
    sin_limite = limite <= 0

    if respetar_manuales and not sin_limite:
        for fila in filas:
            if fila.get("edicion_manual") and fila.get("seleccionado") and not fila.get("exclusion"):
                restante -= _entero(fila.get("cantidad_compra")) * _numero(fila.get("costo_unitario"))
        restante = max(0.0, restante)

    for fila in filas:
        if fila.get("exclusion") or not fila.get("seleccionado"):
            fila["cantidad_compra"] = 0
            continue
        if respetar_manuales and fila.get("edicion_manual"):
            continue

        sugerida = _entero(fila.get("cantidad_sugerida"))
        costo = _numero(fila.get("costo_unitario"))
        if costo <= 0:
            fila["cantidad_compra"] = 0
            fila["estado_compra"] = "Sin costo registrado"
            continue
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


def calcular_totales(filas, presupuesto=0):
    elegidas = [
        fila for fila in (filas or [])
        if fila.get("seleccionado")
        and not fila.get("exclusion")
        and _entero(fila.get("cantidad_compra")) > 0
    ]
    piezas = sum(_entero(fila.get("cantidad_compra")) for fila in elegidas)
    total = sum(
        _entero(fila.get("cantidad_compra")) * _numero(fila.get("costo_unitario"))
        for fila in elegidas
    )
    limite = max(0.0, _numero(presupuesto))
    restante = limite - total if limite > 0 else None
    return {
        "productos": len(elegidas),
        "piezas": piezas,
        "total": round(total, 2),
        "presupuesto": round(limite, 2),
        "restante": round(restante, 2) if restante is not None else None,
        "excedido": bool(restante is not None and restante < -0.005),
    }


def seleccion_exportable(filas):
    resultado = []
    for fila in filas or []:
        cantidad = _entero(fila.get("cantidad_compra"))
        if not fila.get("seleccionado") or fila.get("exclusion") or cantidad <= 0:
            continue
        copia = dict(fila)
        copia["cantidad_compra"] = cantidad
        copia["subtotal"] = round(cantidad * _numero(fila.get("costo_unitario")), 2)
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
        default_path = Path(get_session_file_path()).parent / "que_comprar_exclusiones.json"
        self.path = Path(path) if path else default_path
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc).astimezone())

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
