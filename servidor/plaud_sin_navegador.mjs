// Se carga antes del CLI de Plaud (NODE_OPTIONS=--import) cuando alguien conecta Plaud desde la app.
// Cambia el paquete "open" (el que abre el navegador en el server) por uno que solo escribe la dirección
// de inicio de sesión, para que el server se la pase al iPhone.
import { register } from "node:module";

const abrir = "data:text/javascript," + encodeURIComponent(
  'export default async function abrir(url) { console.log("PLAUD_URL " + url); return { unref() {}, on() {}, once() {} }; }'
);
const ganchos = "data:text/javascript," + encodeURIComponent(
  "export async function resolve(especificador, contexto, siguiente) {" +
  ` if (especificador === "open") return { url: ${JSON.stringify(abrir)}, shortCircuit: true };` +
  " return siguiente(especificador, contexto); }"
);
register(ganchos);
