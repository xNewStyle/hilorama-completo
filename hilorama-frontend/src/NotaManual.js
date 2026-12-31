import { useRef, useState } from "react";
import { API_URL } from "./config";
import "./NotaManual.css";

const pesos = centavos => (centavos / 100).toLocaleString("es-MX", {
  style: "currency", currency: "MXN",
});
const subtotal = filas => filas.reduce((s, p) => s + p.precio_centavos * p.cantidad, 0);
const nombre = p => [p.marca, p.hilo, p.color, p.codigo].filter(Boolean).join(" · ");
const claveFila = p => p.item_id ? "item-" + p.item_id : "nuevo-" + p.producto_id;

async function solicitar(token, id, accion, datos) {
  const url = API_URL + "/empaque/notas/" + encodeURIComponent(id);
  const respuesta = await fetch(accion ? url + "/" + accion : url, {
    method: accion ? "POST" : "GET", cache: "no-store",
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: accion ? JSON.stringify(datos) : undefined,
  });
  const resultado = await respuesta.json();
  if (!respuesta.ok) {
    const error = new Error(resultado.error || "No se pudo consultar la nota.");
    error.stock = resultado.requiere_autorizacion_stock && resultado.productos_afectados;
    error.status = respuesta.status;
    throw error;
  }
  return resultado;
}

function Clave({ titulo, aceptar, cancelar, ocupado }) {
  const entrada = useRef(null);
  return (
    <form className="nm-clave" onSubmit={e => {
      e.preventDefault();
      const valor = entrada.current.value;
      entrada.current.value = "";
      aceptar(valor);
    }}>
      <label>{titulo}
        <input autoFocus required type="password" autoComplete="off" ref={entrada} />
      </label>
      <div className="nm-acciones">
        <button type="button" onClick={cancelar}>Cancelar</button>
        <button disabled={ocupado} className="primario">Autorizar</button>
      </div>
    </form>
  );
}

export default function NotaManual({ token, volver, alGuardar, oscuro, folioInicial }) {
  const [folio, setFolio] = useState(folioInicial || "");
  const [nota, setNota] = useState(null);
  const [modo, setModo] = useState("consulta");
  const [filas, setFilas] = useState([]);
  const [revisadas, setRevisadas] = useState({});
  const [codigo, setCodigo] = useState("");
  const [busqueda, setBusqueda] = useState("");
  const [resultados, setResultados] = useState(null);
  const [stock, setStock] = useState(null);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [ocupado, setOcupado] = useState(false);
  const permiso = useRef(null);
  const pendiente = useRef(false);
  const consultando = modo === "consulta";
  const editando = modo === "editar";
  const originales = nota?.productos || [];
  const cambios = filas.filter(p => p.cantidad !== p.antes);
  const diferencia = subtotal(filas) - subtotal(originales);
  const total = subtotal(originales) + (nota?.envio_centavos || 0);
  const piezas = originales.reduce((s, p) => s + p.cantidad, 0);
  const comprobadas = Object.values(revisadas).reduce((s, n) => s + n, 0);

  function cerrarEdicion() {
    permiso.current = null;
    setModo("consulta");
    setFilas([]);
    setStock(null);
    setBusqueda("");
    setResultados(null);
    setError("");
  }

  async function ejecutar(operacion) {
    if (pendiente.current) return;
    pendiente.current = true;
    setOcupado(true);
    setError("");
    setAviso("");
    try {
      await operacion();
    } catch (e) {
      if (e.stock) {
        setStock(e.stock);
      } else {
        if (permiso.current && [401, 403, 409].includes(e.status)) {
          cerrarEdicion();
          setNota(null);
        }
        setError(e.status ? e.message : "No se recibió respuesta. Vuelve a consultar la nota para verificarla.");
      }
    } finally {
      pendiente.current = false;
      setOcupado(false);
    }
  }

  function buscar(e) {
    e.preventDefault();
    if (!folio.trim()) return;
    ejecutar(async () => {
      setNota(null);
      setCodigo("");
      setRevisadas({});
      const r = await solicitar(token, folio.trim());
      setNota(r.nota);
      setFolio(r.nota.id);
    });
  }

  function iniciar(password) {
    ejecutar(async () => {
      const r = await solicitar(token, nota.id, "autorizar", { password, revision: nota.revision });
      permiso.current = r.permiso;
      setFilas(originales.map(p => ({ ...p, antes: p.cantidad })));
      setModo("editar");
    });
  }

  function cancelar() {
    ejecutar(async () => {
      try {
        await solicitar(token, nota.id, "cancelar", { permiso: permiso.current });
      } finally {
        cerrarEdicion();
      }
    });
  }

  function guardar(autorizacion_stock) {
    ejecutar(async () => {
      const r = await solicitar(token, nota.id, "guardar", {
        permiso: permiso.current, confirmar: true, autorizacion_stock,
        diferencia_centavos: diferencia,
        cambios: cambios.map(p => p.item_id
          ? { item_id: p.item_id, cantidad: p.cantidad }
          : { producto_id: p.producto_id, cantidad: p.cantidad, precio_centavos: p.precio_centavos }),
      });
      cerrarEdicion();
      setRevisadas({});
      setNota(r.nota);
      alGuardar(r.nota);
      setAviso("Cambios guardados. " + (nota.pagada && diferencia
        ? "Revisa la diferencia de " + pesos(diferencia) + " en Ventas. El pago no cambió." : ""));
    });
  }

  function comprobar(p, delta) {
    setError("");
    setAviso("");
    setRevisadas(prev => ({ ...prev, [p.item_id]: Math.max(0,
      Math.min(p.cantidad, (prev[p.item_id] || 0) + delta)) }));
  }

  function escanear(e) {
    e.preventDefault();
    const valor = codigo.trim().toUpperCase();
    if (!valor) return;
    setCodigo("");
    setAviso("");
    const candidatos = originales.filter(p =>
      [p.codigo_barras, p.codigo].some(c => String(c ?? "").trim().toUpperCase() === valor));
    if (candidatos.length !== 1) {
      setError(candidatos.length ? "Código repetido. Comprueba el tono en su renglón." : "No está en esta nota.");
      return;
    }
    const p = candidatos[0];
    if (revisadas[p.item_id] === p.cantidad) {
      setError("Ya comprobaste todas las piezas de " + nombre(p));
      return;
    }
    comprobar(p, 1);
    setAviso(nombre(p) + " · " + ((revisadas[p.item_id] || 0) + 1) + " de " + p.cantidad);
  }

  function buscarMaterial(e) {
    e.preventDefault();
    ejecutar(async () => {
      setResultados(null);
      const r = await solicitar(token, nota.id, "productos", { permiso: permiso.current, q: busqueda.trim() });
      setResultados(r.productos);
    });
  }

  function cambiarCantidad(p, cantidad) {
    if (cantidad !== "" && (!Number.isInteger(cantidad) || cantidad < 0 || cantidad > 2147483647)) return;
    setFilas(prev => prev.map(i => claveFila(i) === claveFila(p) ? { ...i, cantidad } : i)
      .filter(i => i.item_id || i.cantidad !== 0));
    setError("");
  }

  function agregar(p) {
    const existente = filas.find(i => i.producto_id === p.producto_id);
    if (existente) cambiarCantidad(existente, Number(existente.cantidad) + 1);
    else setFilas(prev => [{ ...p, antes: 0, cantidad: 1 }, ...prev]);
    setResultados(null);
    setBusqueda("");
    setAviso("Agregado: " + nombre(p));
  }

  const mensajes = <>
    {error && <div role="alert" className="nm-error">{error}</div>}
    {aviso && <div role="status" className="nm-ok">{aviso}</div>}
  </>;

  return (
    <main className={"nota-manual" + (oscuro ? " oscuro" : "")} aria-busy={ocupado}>
      <fieldset disabled={ocupado}>
        {consultando && <>
          <button className="nm-volver" onClick={volver}>‹ {folioInicial ? "Volver a " + folioInicial : "Notas asignadas"}</button>
          <h2>Buscar nota manualmente</h2>
          <form className="nm-buscar" onSubmit={buscar}>
            <input autoFocus required aria-label="Número de nota" placeholder="Número o folio"
              value={folio} onChange={e => { setFolio(e.target.value); setNota(null); setError(""); setAviso(""); }} />
            <button className="primario" disabled={!folio.trim()}>Buscar</button>
          </form>
        </>}
        {ocupado && <p role="status">Procesando…</p>}
        {nota && <>
          <section className="nm-cabecera">
            <div><strong>{nota.id}</strong><span>{nota.estado}</span></div>
            <h2>{nota.cliente || "Sin nombre"}</h2>
            <div>{piezas} piezas <b>{pesos(total)}</b></div>
          </section>
          {consultando && (nota.editable
            ? <button className="nm-modificar" onClick={() => {
                setModo("clave"); setError(""); setAviso(""); setCodigo("");
              }}>Modificar nota</button>
            : <p>Solo consulta</p>)}
          {modo === "clave" && <Clave titulo="Contraseña para modificar" aceptar={iniciar}
            cancelar={cerrarEdicion} ocupado={ocupado} />}
          {consultando && <>
            <div className="nm-linea"><h3>Comprobar material</h3><b>{comprobadas} / {piezas}</b></div>
            <small>La comprobación no cambia el empaque ni el inventario.</small>
            <form className="nm-buscar" onSubmit={escanear}>
              <input aria-label="Código de material" placeholder="Código de barras o tono"
                value={codigo} onChange={e => setCodigo(e.target.value)} />
              <button>Comprobar</button>
            </form>
          </>}
          {editando && <>
            <h3>Agregar material</h3>
            <form className="nm-buscar" onSubmit={buscarMaterial}>
              <input aria-label="Buscar material" placeholder="Código, hilo o color" value={busqueda}
                onChange={e => { setBusqueda(e.target.value); setResultados(null); }} />
              <button disabled={!busqueda.trim()}>Buscar</button>
            </form>
            {resultados && <div className="nm-resultados">
              {!resultados.length && <p>Sin coincidencias.</p>}
              {resultados.map(p => <button key={p.producto_id} onClick={() => agregar(p)}
                disabled={!p.precio_centavos}>
                {nombre(p)} <b>{p.precio_centavos ? "+ " + pesos(p.precio_centavos) : "Sin precio"}</b>
              </button>)}
            </div>}
          </>}
        </>}
        {modo !== "confirmar" && mensajes}
        {nota && (consultando || editando) && <>
          {!(editando ? filas : originales).length && <p>Sin material en la nota.</p>}
          {(editando ? filas : originales).map(p => {
            const n = editando ? p.cantidad : revisadas[p.item_id] || 0;
            const completo = consultando && n === p.cantidad;
            return <article className={completo ? "nm-completo" : ""} key={claveFila(p)}>
              <strong>{nombre(p)}</strong>
              <div className="nm-linea">
                <small>{editando ? "Antes: " + p.antes + " · " + pesos(p.precio_centavos) + " c/u"
                  : "Cantidad: " + p.cantidad + " · Empacadas: " + p.empacadas}</small>
                {editando && p.cantidad === 0 && <b>Retirar</b>}
                {completo && <b>Comprobado</b>}
              </div>
              <div className="nm-contador">
                <button aria-label={"Restar " + nombre(p)} disabled={!n}
                  onClick={() => editando ? cambiarCantidad(p, n - 1) : comprobar(p, -1)}>−</button>
                {editando ? <input type="number" inputMode="numeric" min="0" value={n}
                  aria-label={"Cantidad de " + nombre(p)}
                  onChange={e => cambiarCantidad(p, e.target.value === "" ? "" : Number(e.target.value))} />
                  : <b>{n} / {p.cantidad}</b>}
                <button aria-label={"Sumar " + nombre(p)} disabled={completo}
                  onClick={() => editando ? cambiarCantidad(p, Number(n) + 1) : comprobar(p, 1)}>+</button>
                {editando && <button className="nm-quitar"
                  onClick={() => cambiarCantidad(p, n === 0 ? p.antes : 0)}>{n === 0 ? "Restaurar" : "Quitar"}</button>}
              </div>
            </article>;
          })}
        </>}
        {editando && <footer>
          <div className="nm-linea"><strong>Nuevo total</strong><b>{pesos(total + diferencia)}</b></div>
          <div className="nm-acciones">
            <button onClick={cancelar}>Cancelar</button>
            <button className="primario" onClick={() => { setModo("confirmar"); setAviso(""); setError(""); }}
              disabled={!cambios.length || filas.some(p => p.cantidad === "") || !filas.some(p => p.cantidad > 0)}>
              Guardar cambios
            </button>
          </div>
        </footer>}
        {modo === "confirmar" && <>
          <h2>Confirmar cambios</h2>
          {cambios.map(p => <div className="nm-linea nm-cambio" key={claveFila(p)}>
            <span>{nombre(p)}</span><b>{p.antes} → {p.cantidad}</b>
          </div>)}
          <p>Nuevo total: <strong>{pesos(total + diferencia)}</strong></p>
          {nota.pagada ? <>
            <p>Se ajustará el inventario solo por la diferencia. El pago registrado no cambia.</p>
            {diferencia !== 0 && <p className="nm-aviso">Revisar en Ventas: {pesos(diferencia)} de diferencia.</p>}
            {nota.cerrada && <p>El material modificado quedará como empacado. La nota seguirá {nota.estado}.</p>}
          </> : <p>{nota.ajusta_inventario ? "El inventario ya se descontó. Se ajustará solo la diferencia."
            : "El inventario se descontará al pagar."}</p>}
          {mensajes}
          {stock ? <>
            <h3>Autorización de inventario</h3>
            {stock.map((p, i) => <p key={i}>{nombre(p)} · {p.estado}. Stock: {p.stock_actual}, solicitadas: {p.cantidad_solicitada}.</p>)}
            <Clave titulo="Clave de autorización de stock" aceptar={guardar}
              cancelar={() => { setStock(null); setModo("editar"); }} ocupado={ocupado} />
          </> : <div className="nm-acciones">
            <button onClick={() => setModo("editar")}>Volver a editar</button>
            <button className="primario" onClick={() => guardar()}>Confirmar y guardar</button>
          </div>}
        </>}
      </fieldset>
    </main>
  );
}
