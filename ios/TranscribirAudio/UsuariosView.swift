import SwiftUI

/// Solo para el administrador: ver el equipo, crear usuarios y poner contraseñas temporales.
struct UsuariosView: View {
    @Environment(Ajustes.self) private var ajustes
    @State private var usuarios: [UsuarioEquipo] = []
    @State private var error: String?
    @State private var creando = false
    @State private var paraTemporal: UsuarioEquipo?

    var body: some View {
        List {
            Section {
                ForEach(usuarios) { u in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(u.nombre).font(.headline)
                            if u.esAdmin { Text("admin").font(.caption).foregroundStyle(.secondary) }
                        }
                        Text(u.usuario).font(.subheadline).foregroundStyle(.secondary)
                        HStack(spacing: 12) {
                            Label(u.plaudConectado ? "Plaud conectado" : "Sin Plaud",
                                  systemImage: u.plaudConectado ? "checkmark.circle" : "circle")
                            if u.cambiarContrasena {
                                Label("Falta que elija su contraseña", systemImage: "key")
                            }
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                    .swipeActions {
                        if u.usuario != ajustes.usuario {
                            Button("Contraseña") { paraTemporal = u }.tint(.orange)
                        }
                    }
                }
            } footer: {
                Text("Deslizá a la izquierda para ponerle una contraseña temporal a quien se la olvidó.")
            }
            if let error { Text(error).font(.footnote).foregroundStyle(.red) }
        }
        .navigationTitle("Usuarios")
        .toolbar {
            Button { creando = true } label: { Image(systemName: "person.badge.plus") }
        }
        .task { await cargar() }
        .refreshable { await cargar() }
        .sheet(isPresented: $creando, onDismiss: { Task { await cargar() } }) { NuevoUsuarioView() }
        .sheet(item: $paraTemporal) { u in ContrasenaTemporalView(usuario: u) }
    }

    private func cargar() async {
        do {
            usuarios = try await API(ajustes: ajustes).usuarios()
            error = nil
        } catch {
            self.error = mensajeDe(error)
        }
    }
}

/// Contraseña temporal fácil de dictar: 4 letras y 4 números.
private func contrasenaAlAzar() -> String {
    let letras = Array("abcdefghjkmnpqrstuvwxyz")
    let numeros = Array("23456789")
    return String((0 ..< 4).map { _ in letras.randomElement()! }) + String((0 ..< 4).map { _ in numeros.randomElement()! })
}

struct NuevoUsuarioView: View {
    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var usuario = ""
    @State private var nombre = ""
    @State private var contrasena = contrasenaAlAzar()
    @State private var esAdmin = false
    @State private var guardando = false
    @State private var error: String?
    @State private var creado = false

    var body: some View {
        NavigationStack {
            Form {
                if creado {
                    Section {
                        Text("Listo. Pasale estos datos a \(nombre.isEmpty ? usuario : nombre):")
                        LabeledContent("Server", value: ajustes.direccion)
                        LabeledContent("Usuario", value: usuario.lowercased())
                        LabeledContent("Contraseña", value: contrasena)
                        ShareLink(item: "Para entrar a la app Transcribir:\nServer: \(ajustes.direccion)\nUsuario: \(usuario.lowercased())\nContraseña temporal: \(contrasena)\nAl entrar te pide elegir una propia. Después conectá tu Plaud en Cuenta > Mi Plaud.") {
                            Label("Mandárselos", systemImage: "square.and.arrow.up")
                        }
                    } footer: {
                        Text("Al entrar por primera vez le va a pedir que elija su propia contraseña. Después conecta su Plaud en Cuenta > Mi Plaud.")
                    }
                } else {
                    Section {
                        TextField("Usuario (por ejemplo: jessi)", text: $usuario)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        TextField("Nombre (por ejemplo: Jessi)", text: $nombre)
                    } footer: {
                        Text("El usuario va en minúscula, sin espacios ni tildes.")
                    }
                    Section {
                        HStack {
                            TextField("Contraseña temporal", text: $contrasena)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .monospaced()
                            Button { contrasena = contrasenaAlAzar() } label: { Image(systemName: "arrow.clockwise") }
                        }
                        Toggle("Es administrador", isOn: $esAdmin)
                    } footer: {
                        Text("Es temporal: la persona elige la suya la primera vez que entra.")
                    }
                    if let error { Text(error).font(.footnote).foregroundStyle(.red) }
                }
            }
            .navigationTitle("Usuario nuevo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(creado ? "Cerrar" : "Cancelar") { cerrar() }
                }
                if !creado {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Crear") { Task { await crear() } }
                            .disabled(usuario.trimmingCharacters(in: .whitespaces).count < 2 || contrasena.count < 8 || guardando)
                    }
                }
            }
        }
    }

    private func crear() async {
        guardando = true
        defer { guardando = false }
        do {
            try await API(ajustes: ajustes).crearUsuario(usuario: usuario.trimmingCharacters(in: .whitespaces),
                                                         nombre: nombre.trimmingCharacters(in: .whitespaces),
                                                         contrasena: contrasena, esAdmin: esAdmin)
            creado = true
        } catch {
            self.error = mensajeDe(error)
        }
    }
}

struct ContrasenaTemporalView: View {
    let usuario: UsuarioEquipo
    @Environment(Ajustes.self) private var ajustes
    @Environment(\.dismiss) private var cerrar
    @State private var contrasena = contrasenaAlAzar()
    @State private var listo = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Contraseña temporal") { Text(contrasena).monospaced() }
                } footer: {
                    Text(listo
                        ? "Listo. Pasale esta contraseña a \(usuario.nombre): al entrar le va a pedir elegir una propia."
                        : "\(usuario.nombre) va a tener que volver a iniciar sesión con esta contraseña y elegir una propia.")
                }
                if !listo {
                    Button("Poner esta contraseña") { Task { await poner() } }
                } else {
                    ShareLink(item: "Tu contraseña temporal para la app Transcribir es: \(contrasena)") {
                        Label("Mandársela", systemImage: "square.and.arrow.up")
                    }
                }
                if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            }
            .navigationTitle(usuario.nombre)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cerrar") { cerrar() } }
            }
        }
    }

    private func poner() async {
        do {
            try await API(ajustes: ajustes).contrasenaTemporal(usuario: usuario.id, contrasena: contrasena)
            listo = true
        } catch {
            self.error = mensajeDe(error)
        }
    }
}
