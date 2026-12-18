"""Administrar usuarios del equipo desde el server.

    python -m servidor.usuarios crear <usuario> [--admin]   crea un usuario (pide nombre y contraseña)
    python -m servidor.usuarios lista                       muestra los usuarios
    python -m servidor.usuarios contrasena <usuario>        cambia la contraseña (cierra sus sesiones)
    python -m servidor.usuarios plaud <usuario>             conecta la cuenta de Plaud de ese usuario
    python -m servidor.usuarios borrar <usuario>            borra el usuario y oculta sus reuniones
"""
import argparse
import getpass
import shutil
import subprocess
import sys
from pathlib import Path

from . import db, plaud


def _pedir_contrasena() -> str:
    while True:
        c1 = getpass.getpass("Contraseña (mínimo 8 caracteres): ")
        if len(c1) < 8:
            print("Muy corta.")
            continue
        if getpass.getpass("Repetila: ") != c1:
            print("No coinciden.")
            continue
        return c1


def _buscar(usuario: str) -> dict:
    u = db.usuario_por_nombre(usuario)
    if not u:
        sys.exit(f"No existe el usuario '{usuario}'.")
    return u


def crear(usuario: str, admin: bool) -> None:
    if db.usuario_por_nombre(usuario):
        sys.exit(f"Ya existe el usuario '{usuario}'.")
    primero = not db.usuarios()
    nombre = input(f"Nombre para mostrar [{usuario}]: ").strip() or usuario
    db.crear_usuario(usuario, nombre, _pedir_contrasena(), es_admin=admin)
    print(f"Usuario '{usuario}' creado{' como administrador' if admin or primero else ''}.")
    if primero:
        print("Las reuniones que ya estaban en el server quedaron a su nombre.")
        # Si ya habías iniciado sesión en Plaud con `plaud login`, se reutiliza esa sesión
        existente = Path.home() / ".plaud"
        destino = plaud.carpeta_usuario(usuario) / ".plaud"
        if existente.is_dir() and not destino.exists():
            shutil.copytree(existente, destino)
            print("Se reutilizó la sesión de Plaud que ya tenías en el server.")
    if not plaud.conectado(usuario):
        print("Para que baje sus grabaciones de Plaud, que lo conecte desde la app: Cuenta > Plaud.")


def lista() -> None:
    for u in db.usuarios():
        marca = " (admin)" if u["es_admin"] else ""
        estado = "Plaud conectado" if plaud.conectado(u["usuario"]) else "sin Plaud"
        print(f"- {u['usuario']}: {u['nombre']}{marca}, {estado}")


def contrasena(usuario: str) -> None:
    u = _buscar(usuario)
    db.cambiar_contrasena(u["id"], _pedir_contrasena())
    print("Contraseña cambiada. Tiene que volver a iniciar sesión en la app.")


def conectar_plaud(usuario: str) -> None:
    _buscar(usuario)
    plaud.carpeta_usuario(usuario).mkdir(parents=True, exist_ok=True)
    print(f"Se abre el navegador: iniciá sesión con la cuenta de Plaud de {usuario}.")
    subprocess.run([plaud._ejecutable(), "login"], env=plaud.entorno_de(usuario))
    print("Conectado." if plaud.conectado(usuario) else "No quedó conectado; probá de nuevo.")


def borrar(usuario: str) -> None:
    u = _buscar(usuario)
    if input(f"¿Borrar a '{usuario}' y ocultar sus reuniones? (si/no): ").strip().lower() not in ("si", "sí"):
        return
    db.borrar_usuario(u["id"])
    print("Borrado.")


def main() -> None:
    p = argparse.ArgumentParser(description="Usuarios del servidor de transcripción")
    sub = p.add_subparsers(dest="accion", required=True)
    c = sub.add_parser("crear")
    c.add_argument("usuario")
    c.add_argument("--admin", action="store_true")
    sub.add_parser("lista")
    for accion in ("contrasena", "plaud", "borrar"):
        sub.add_parser(accion).add_argument("usuario")
    a = p.parse_args()
    if a.accion == "crear":
        crear(a.usuario, a.admin)
    elif a.accion == "lista":
        lista()
    elif a.accion == "contrasena":
        contrasena(a.usuario)
    elif a.accion == "plaud":
        conectar_plaud(a.usuario)
    elif a.accion == "borrar":
        borrar(a.usuario)


if __name__ == "__main__":
    main()
