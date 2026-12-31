import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from './App';
import AppEmpacador from './AppEmpacador';
import NotaManual from './NotaManual';

const nota = {
  id: "COT-00582", cliente: "Cliente de prueba", estado: "COMPLETA", pagada: true,
  revision: "r1", cerrada: true, editable: true, envio_centavos: 1500,
  productos: [{ item_id: 11, producto_id: 19, marca: "Ejemplo", hilo: "Hilo A", color: "Azul",
    codigo: "26", codigo_barras: "12345", cantidad: 2, empacadas: 2, precio_centavos: 2000 }],
};
const original = global.fetch;
const respuesta = (datos, status = 200) => ({ ok: status === 200, status, json: async () => datos });

beforeEach(() => {
  global.fetch = jest.fn(async (url) => {
    if (url.endsWith("/login")) return respuesta({ token: "ficticio", rol: "EMPACADOR" });
    if (url.endsWith("/notas-pagadas")) return respuesta([]);
    if (url.endsWith("/582") || url.endsWith("/COT-00582")) return respuesta({ nota });
    if (url.endsWith("/progreso")) return respuesta({ porcentaje: 100 });
    if (url.endsWith("/autorizar")) return respuesta({ permiso: "temporal" });
    if (url.endsWith("/cancelar")) return respuesta({ ok: true });
    if (url.endsWith("/productos")) return respuesta({ productos: [
      { producto_id: 24, marca: "Ejemplo", hilo: "Hilo B", color: "Rosa", codigo: "26", precio_centavos: 3000 },
    ] });
    if (url.endsWith("/guardar")) return respuesta({ nota: { ...nota, revision: "r2",
      productos: [{ ...nota.productos[0], cantidad: 3, empacadas: 3 }] } });
    throw Error("Ruta no esperada");
  });
});

afterEach(() => { global.fetch = original; });

async function buscar() {
  userEvent.type(screen.getByLabelText("Número de nota"), "582{enter}");
  await screen.findByText(nota.cliente);
}

async function editar() {
  userEvent.click(screen.getByText("Modificar nota"));
  userEvent.type(screen.getByLabelText("Contraseña para modificar"), "prueba{enter}");
  await screen.findByText("Guardar cambios");
}

test("desde la lista permite buscar con Enter y comprobar sin escribir ni reabrir una nota", async () => {
  render(<App />);
  userEvent.click(screen.getByText("Entrar"));
  userEvent.click(await screen.findByText("Buscar nota manualmente"));
  await buscar();
  expect(screen.getByText("COMPLETA")).toBeInTheDocument();
  userEvent.type(screen.getByLabelText("Código de material"), "12345{enter}26{enter}");
  expect(screen.getByText("Comprobado")).toBeInTheDocument();
  userEvent.click(screen.getByText(/Notas asignadas/));
  expect(screen.queryByText(nota.cliente)).toBeNull();
  expect(global.fetch.mock.calls.map(([url]) => url.split("/").pop())).toEqual(["login", "notas-pagadas", "582"]);
});

test("cancelar descarta cambios y exige de nuevo la contraseña", async () => {
  render(<NotaManual token="demo" />);
  await buscar();
  await editar();
  userEvent.click(screen.getByText("Quitar"));
  expect(screen.getByText("Guardar cambios")).toBeDisabled();
  userEvent.type(screen.getByLabelText("Buscar material"), "26{enter}");
  userEvent.click(await screen.findByText(/Hilo B/));
  userEvent.click(screen.getByText("Cancelar"));
  await screen.findByText("Modificar nota");
  await editar();
  expect(screen.queryByText(/Hilo B/)).toBeNull();
  expect(screen.getByLabelText(/Cantidad de/)).toHaveValue(2);
  expect(global.fetch.mock.calls.filter(([url]) => url.endsWith("/autorizar"))).toHaveLength(2);
  expect(global.fetch.mock.calls.some(([url]) => url.endsWith("/guardar"))).toBe(false);
});

test("desde la nota abierta vuelve al empaque y refleja el cambio sin reenviar un escaneo", async () => {
  global.fetch.mockResolvedValueOnce(respuesta([{ ...nota, productos: [
    { ...nota.productos[0], id: 11, pz_empacadas: 2, pz_requeridas: 2 },
  ] }]));
  render(<AppEmpacador token="demo" />);
  userEvent.click(await screen.findByText(nota.id));
  await screen.findByText("100% completado");
  userEvent.click(screen.getByText("Buscar nota manualmente"));
  expect(screen.getByLabelText("Número de nota")).toHaveValue(nota.id);
  userEvent.click(screen.getByText("Buscar"));
  await screen.findByText("Modificar nota");
  await editar();
  userEvent.click(screen.getByLabelText(/Sumar/));
  userEvent.click(screen.getByText("Guardar cambios"));
  userEvent.click(screen.getByText("Confirmar y guardar"));
  userEvent.click(await screen.findByText(/Volver a COT-00582/));
  expect(await screen.findByText("3 / 3")).toBeInTheDocument();
  expect(global.fetch.mock.calls.some(([url]) => url.endsWith("/scan"))).toBe(false);
});

test("guarda solo después de confirmar, sin reenviar contraseña, y actualiza cantidades", async () => {
  const alGuardar = jest.fn();
  render(<NotaManual token="demo" alGuardar={alGuardar} />);
  await buscar();
  await editar();
  userEvent.click(screen.getByLabelText(/Sumar/));
  userEvent.click(screen.getByText("Guardar cambios"));
  expect(screen.getByText(/El pago registrado no cambia/)).toBeInTheDocument();
  expect(global.fetch).toHaveBeenCalledTimes(2);
  userEvent.click(screen.getByText("Confirmar y guardar"));
  await waitFor(() => expect(alGuardar).toHaveBeenCalledTimes(1));
  const body = JSON.parse(global.fetch.mock.calls[2][1].body);
  expect(body).toEqual({ permiso: "temporal", confirmar: true, diferencia_centavos: 2000,
    cambios: [{ item_id: 11, cantidad: 3 }] });
  expect(screen.getByText("Cantidad: 3 · Empacadas: 3")).toBeInTheDocument();
});

test("una clave inválida no abre la edición; el stock bajo requiere una autorización adicional", async () => {
  render(<NotaManual token="demo" alGuardar={jest.fn()} />);
  await buscar();
  userEvent.click(screen.getByText("Modificar nota"));
  global.fetch.mockResolvedValueOnce(respuesta({ error: "Contraseña incorrecta" }, 403));
  userEvent.type(screen.getByLabelText("Contraseña para modificar"), "mal{enter}");
  await screen.findByText("Contraseña incorrecta");
  expect(screen.queryByText("Guardar cambios")).toBeNull();
  userEvent.type(screen.getByLabelText("Contraseña para modificar"), "prueba{enter}");
  userEvent.click(await screen.findByLabelText(/Sumar/));
  userEvent.click(screen.getByText("Guardar cambios"));
  global.fetch.mockResolvedValueOnce(respuesta({ requiere_autorizacion_stock: true,
    productos_afectados: [{ estado: "STOCK BAJO", stock_actual: 10, cantidad_solicitada: 1 }] }, 409));
  userEvent.click(screen.getByText("Confirmar y guardar"));
  await screen.findByText("Autorización de inventario");
  expect(screen.queryByText(/Cambios guardados/)).toBeNull();
  userEvent.click(screen.getByText("Cancelar"));
  expect(screen.getByLabelText(/Cantidad de/)).toHaveValue(3);
});
