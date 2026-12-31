// La consulta usa el PIN local. Nunca enviar ese PIN ni la cola offline al servicio de empaque.
(() => {
  const dialogo = $("empaqueManual");
  const cuerpo = $("emContenido");
  const buscar = $("emBuscar");
  const folio = $("emFolio");
  const campo = dialogo.querySelector("fieldset");
  const servicio = location.hostname === "hilorama-celular.onrender.com"
    ? "https://hilorama-completo.onrender.com"
    : ["localhost", "127.0.0.1"].includes(location.hostname) ? "http://127.0.0.1:10000" : location.origin;
  const texto = escapeHtml;
  const nombre = p => texto([p.marca, p.hilo, p.color, p.codigo].filter(Boolean).join(" · "));
  const pesos = n => money(n / 100);
  const subtotal = filas => filas.reduce((s, p) => s + p.precio_centavos * p.cantidad, 0);
  let nota, permiso, token, filas, pendientes, revisadas, usuario;
  let ocupado = false;

  function mensaje(valor = "", fallo = false) {
    $("emMensaje").textContent = valor;
    $("emMensaje").className = fallo ? "danger-text" : "small";
  }

  async function ejecutar(tarea) {
    if (ocupado) return;
    ocupado = true;
    campo.disabled = true;
    $("emCerrar").disabled = true;
    mensaje("Consultando…");
    try {
      await tarea();
      if ($("emMensaje").textContent === "Consultando…") mensaje();
    } catch (e) {
      if (e.status === 401) token = null;
      if (permiso && [401, 403, 409].includes(e.status)) reiniciar();
      mensaje(e.status ? e.message : "No hubo respuesta. Vuelve a consultar la nota antes de reintentar.", true);
      dialogo.scrollTop = 0;
    } finally {
      ocupado = false;
      campo.disabled = false;
      $("emCerrar").disabled = false;
    }
  }

  async function empaque(accion, datos) {
    const login = accion === "login";
    const ruta = login ? "/login" : "/empaque/notas/" + encodeURIComponent(nota.id) + (accion ? "/" + accion : "");
    const headers = { "Content-Type": "application/json" };
    if (!login) headers.Authorization = "Bearer " + token;
    const r = await fetch(servicio + ruta, {
      method: accion ? "POST" : "GET", cache: "no-store", credentials: "omit", redirect: "error", headers,
      body: accion ? JSON.stringify(datos) : undefined,
    });
    const data = await r.json();
    if (!r.ok && !data.requiere_autorizacion_stock) {
      const error = new Error(data.error || "No se pudo procesar la solicitud.");
      error.status = r.status;
      throw error;
    }
    return data;
  }

  function reiniciar() {
    permiso = nota = filas = pendientes = null;
    revisadas = [];
    cuerpo.replaceChildren();
    buscar.hidden = false;
    $("emCerrar").hidden = false;
    $("emTitulo").textContent = "Buscar nota manualmente";
    mensaje();
  }

  $("buscarNotaManual").onclick = () => {
    reiniciar();
    folio.value = "";
    dialogo.showModal();
    folio.focus();
  };
  $("emCerrar").onclick = () => dialogo.close();
  dialogo.oncancel = e => { if (permiso || ocupado) e.preventDefault(); };
  dialogo.onclose = () => {
    token = usuario = null;
    reiniciar();
  };
  folio.oninput = reiniciar;
  buscar.onsubmit = e => {
    e.preventDefault();
    const valor = folio.value.trim();
    if (!valor) return;
    reiniciar();
    ejecutar(async () => {
      nota = await apiFetch("/api/empacador/consulta-manual/" + encodeURIComponent(valor));
      folio.value = nota.id;
      consulta();
    });
  };

  function cabecera() {
    return `<div class="section-title"><b>${texto(nota.id)}</b><span class="badge">${texto(nota.estado)}</span></div>
      <h2>${texto(nota.cliente || "Sin nombre")}</h2>`;
  }

  function consulta() {
    permiso = filas = pendientes = null;
    buscar.hidden = false;
    $("emCerrar").hidden = false;
    $("emTitulo").textContent = "Buscar nota manualmente";
    mensaje();
    const anulada = ["ANULADA", "CANCELADA", "ELIMINADA"].includes(nota.estado);
    cuerpo.innerHTML = cabecera() +
      (anulada ? '<p>Solo consulta</p>' : '<button id="emModificar" class="teal" style="margin:12px 0">Modificar nota</button>') +
      `<div class="section-title"><b>Comprobar material</b><b id="emProgreso"></b></div>
       <form id="emScan" class="note-title"><input placeholder="Código de barras o tono" aria-label="Comprobar código" required>
         <button class="light">Comprobar</button></form>
       ${nota.productos.map((p, i) => `<div class="fila-material"><b>${nombre(p)}</b>
         <div class="small">Cantidad: ${p.cantidad} · Empacadas: ${p.empacadas}</div>
         <div class="qtybar"><button class="light" aria-label="Restar comprobada" data-menos="${i}">−</button>
           <b id="emRev${i}"></b><button class="green" aria-label="Sumar comprobada" data-mas="${i}">+</button></div>
         </div>`).join("") || "<p>Sin material.</p>"}`;
    if (!anulada) $("emModificar").onclick = () => token ? pedirClave() : identificar();
    const total = nota.productos.reduce((s, p) => s + p.cantidad, 0);
    function comprobar(i, delta) {
      const cantidad = nota.productos[i].cantidad;
      revisadas[i] = Math.min(cantidad, Math.max(0, (revisadas[i] || 0) + delta));
      $("emRev" + i).textContent = revisadas[i] + " / " + cantidad;
      $("emRev" + i).style.color = revisadas[i] === cantidad ? "var(--green)" : "";
      $("emProgreso").textContent = revisadas.reduce((s, n) => s + n, 0) + " / " + total;
    }
    nota.productos.forEach((p, i) => {
      comprobar(i, 0);
      cuerpo.querySelector('[data-menos="' + i + '"]').onclick = () => comprobar(i, -1);
      cuerpo.querySelector('[data-mas="' + i + '"]').onclick = () => comprobar(i, 1);
    });
    $("emScan").onsubmit = e => {
      e.preventDefault();
      const entrada = e.target.querySelector("input");
      const codigo = entrada.value.trim().toUpperCase();
      entrada.value = "";
      if (!codigo) return;
      const encontrados = nota.productos.filter(p => [p.codigo, p.codigo_barras]
        .some(c => String(c ?? "").trim().toUpperCase() === codigo));
      if (encontrados.length !== 1) {
        mensaje(encontrados.length ? "Código repetido. Comprueba el tono en su renglón." : "No está en la nota.", true);
        return;
      }
      const i = nota.productos.indexOf(encontrados[0]);
      if (revisadas[i] === encontrados[0].cantidad) return mensaje("Ya comprobaste todas las piezas de ese tono.", true);
      comprobar(i, 1);
      mensaje("Comprobadas: " + revisadas[i] + " de " + encontrados[0].cantidad);
    };
    dialogo.scrollTop = 0;
  }

  function formularioClave(titulo, aceptar, cancelar, login = false) {
    buscar.hidden = true;
    mensaje();
    cuerpo.innerHTML = cabecera() + `<form id="emAcceso">
      ${login ? '<label>Usuario de empaque<input name="usuario" autocomplete="off" required></label>' : ""}
      <label>${titulo}<input type="password" name="password" autocomplete="off" required></label>
      <div class="grid2 acciones"><button type="button" class="light">Cancelar</button>
        <button>${login ? "Entrar" : "Autorizar"}</button></div></form>`;
    const form = $("emAcceso");
    form.querySelector("button").onclick = cancelar;
    form.onsubmit = e => {
      e.preventDefault();
      const clave = form.elements.password.value;
      form.elements.password.value = "";
      ejecutar(() => aceptar(clave, form.elements.usuario?.value.trim()));
    };
    form.querySelector("input").focus();
    dialogo.scrollTop = 0;
  }

  function identificar() {
    formularioClave("Contraseña de empaque", async (password, cuenta) => {
      const r = await empaque("login", { usuario: cuenta, password });
      if (!r.token || !["ADMIN", "EMPACADOR"].includes(String(r.rol).toUpperCase())) {
        mensaje("Usa una cuenta de empaque activa.", true);
        return;
      }
      token = r.token;
      usuario = r.nombre || cuenta;
      pedirClave();
    }, consulta, true);
  }

  function pedirClave() {
    formularioClave("Contraseña para modificar", async password => {
      const { nota: actual } = await empaque("");
      if (!actual.editable) {
        consulta();
        mensaje("Esta nota es solo de consulta.", true);
        return;
      }
      const resumen = n => JSON.stringify([n.id, n.estado, n.productos.map(p =>
        [p.item_id, p.producto_id, p.cantidad, p.empacadas, p.marca, p.hilo, p.color, p.codigo])]);
      if (resumen(actual) !== resumen(nota)) {
        reiniciar();
        mensaje("El material cambió. Busca la nota de nuevo.", true);
        return;
      }
      const r = await empaque("autorizar", { password, revision: actual.revision });
      nota = actual;
      permiso = r.permiso;
      filas = nota.productos.map(p => ({ ...p, antes: p.cantidad }));
      $("emCerrar").hidden = true;
      $("emTitulo").textContent = "Modificar nota";
      editar();
    }, consulta);
    mensaje("Empacador: " + usuario);
  }

  function editar() {
    mensaje();
    cuerpo.innerHTML = cabecera() + `
      <form id="emAgregar" class="note-title" style="margin-top:12px">
        <input required placeholder="Código, hilo o color" aria-label="Buscar material" maxlength="80">
        <button>Buscar</button>
      </form><div class="resultados" id="emResultados"></div>
      <div id="emFilas"></div>
      <div class="acciones"><div class="section-title"><b>Nuevo total</b><b id="emTotal"></b></div>
        <div class="grid2"><button class="light" id="emCancelar">Cancelar</button>
        <button id="emGuardar">Guardar cambios</button></div></div>`;
    $("emCancelar").onclick = () => ejecutar(async () => {
      try { await empaque("cancelar", { permiso }); }
      finally { consulta(); }
    });
    $("emGuardar").onclick = confirmar;
    $("emAgregar").oninput = () => $("emResultados").replaceChildren();
    $("emAgregar").onsubmit = e => {
      e.preventDefault();
      const input = e.target.querySelector("input");
      ejecutar(async () => {
        const { productos } = await empaque("productos", { permiso, q: input.value.trim() });
        const lista = $("emResultados");
        lista.innerHTML = productos.map(p => `<button class="light" ${p.precio_centavos ? "" : "disabled"}>
          ${nombre(p)} · ${p.precio_centavos ? "+ " + pesos(p.precio_centavos) : "Sin precio"}</button>`
        ).join("") || "<p>Sin coincidencias.</p>";
        lista.querySelectorAll("button").forEach((boton, i) => {
          boton.onclick = () => {
            const p = productos[i];
            const existente = filas.find(f => f.producto_id === p.producto_id);
            if (existente) existente.cantidad = Number(existente.cantidad) + 1;
            else filas.unshift({ ...p, antes: 0, cantidad: 1 });
            lista.replaceChildren();
            input.value = "";
            renderFilas();
            mensaje("Agregado: " + [p.hilo, p.color, p.codigo].join(" · "));
          };
        });
      });
    };
    renderFilas();
    dialogo.scrollTop = 0;
  }

  function actualizarTotal() {
    pendientes = filas.filter(p => p.cantidad !== p.antes);
    $("emTotal").textContent = pesos(subtotal(filas) + nota.envio_centavos);
    $("emGuardar").disabled = !pendientes.length || !filas.some(p => p.cantidad > 0)
      || filas.some(p => !Number.isSafeInteger(p.cantidad) || p.cantidad < 0);
  }

  function renderFilas() {
    $("emFilas").innerHTML = filas.map(p => `<div class="fila-material">
      <b>${nombre(p)}</b><div class="small">Antes: ${p.antes} · ${pesos(p.precio_centavos)} c/u</div>
      <div class="qtybar editando"><button class="light" aria-label="Restar">−</button>
        <input type="number" inputmode="numeric" min="0" value="${p.cantidad}" aria-label="Cantidad">
        <button class="light" aria-label="Sumar">+</button>
        <button class="light danger-text">${p.cantidad === 0 ? "Restaurar" : "Quitar"}</button></div></div>`).join("");
    $("emFilas").querySelectorAll(".qtybar").forEach((row, i) => {
      const p = filas[i];
      const [menos, mas, quitar] = row.querySelectorAll("button");
      function cambiar(n) {
        p.cantidad = Math.max(0, n);
        if (!p.item_id && !p.cantidad) filas.splice(i, 1);
        renderFilas();
      }
      menos.onclick = () => cambiar(p.cantidad - 1);
      mas.onclick = () => cambiar(Number(p.cantidad) + 1);
      quitar.onclick = () => cambiar(p.cantidad === 0 ? p.antes : 0);
      row.querySelector("input").oninput = e => {
        p.cantidad = e.target.value === "" ? "" : Number(e.target.value);
        if (!p.item_id && p.cantidad === 0) return cambiar(0);
        quitar.textContent = p.cantidad === 0 && p.item_id ? "Restaurar" : "Quitar";
        actualizarTotal();
      };
    });
    actualizarTotal();
  }

  function confirmar() {
    const diferencia = subtotal(filas) - subtotal(nota.productos);
    cuerpo.innerHTML = cabecera() + `<h3>Confirmar cambios</h3>
      ${pendientes.map(p => `<div class="fila-material">${nombre(p)} <b>${p.antes} → ${p.cantidad}</b></div>`).join("")}
      <p>Nuevo total: <strong>${pesos(subtotal(filas) + nota.envio_centavos)}</strong></p>
      <p>${nota.ajusta_inventario ? "Se ajustará el inventario solo por la diferencia." : "Sin descuento de inventario en esta edición."}</p>
      ${nota.pagada && diferencia ? `<p class="banner warning">Diferencia: ${pesos(diferencia)}. El pago no cambia. Revisa en Ventas.</p>` : ""}
      ${nota.cerrada ? "<p>La nota seguirá cerrada y el material modificado quedará empacado.</p>" : ""}
      <div class="grid2 acciones"><button class="light" id="emVolver">Volver a editar</button>
        <button id="emConfirmar" class="green">Confirmar y guardar</button></div>`;
    dialogo.scrollTop = 0;
    $("emVolver").onclick = editar;
    $("emConfirmar").onclick = () => ejecutar(() => guardar(diferencia));
  }

  async function guardar(diferencia, autorizacion_stock) {
    const r = await empaque("guardar", {
      permiso, confirmar: true, autorizacion_stock, diferencia_centavos: diferencia,
      cambios: pendientes.map(p => p.item_id ? { item_id: p.item_id, cantidad: p.cantidad }
        : { producto_id: p.producto_id, precio_centavos: p.precio_centavos, cantidad: p.cantidad }),
    });
    if (r.requiere_autorizacion_stock) {
      formularioClave("Clave de autorización de stock", clave => guardar(diferencia, clave), editar);
      mensaje(r.productos_afectados.map(p =>
        [p.marca, p.hilo, p.color, p.estado, "Stock: " + p.stock_actual, "Solicitadas: " + p.cantidad_solicitada]
          .join(" · ")).join("; "), true);
      return;
    }
    if (!r.ok || !r.nota) throw new Error();
    nota = r.nota;
    revisadas = [];
    consulta();
    mensaje("Cambios guardados." + (nota.pagada && diferencia ? " Revisa en Ventas: " + pesos(diferencia) : ""));
    loadEmpacador();
    loadNotas();
  }
})();
