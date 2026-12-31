# ClaveÚnica SDK

[![SDK contracts](https://github.com/digital-gob-cl/cu-sdk/actions/workflows/ci.yml/badge.svg)](https://github.com/digital-gob-cl/cu-sdk/actions/workflows/ci.yml)
[![crates.io](https://img.shields.io/crates/v/cu-sdk.svg)](https://crates.io/crates/cu-sdk)
[![PyPI](https://img.shields.io/pypi/v/claveunica-sdk.svg)](https://pypi.org/project/claveunica-sdk/)
[![npm](https://img.shields.io/npm/v/claveunica-server.svg)](https://www.npmjs.com/package/claveunica-server)
[![Licencia: Apache-2.0](https://img.shields.io/badge/licencia-Apache--2.0-blue)](LICENSE)

Integra ClaveÚnica en el backend de tu servicio con Rust, Python, Bun o Node.js.
El SDK vincula cada inicio de sesión al navegador, canjea el código en el servidor y devuelve
el RUN validado. Tu aplicación decide quién puede acceder y administra la sesión.

El secreto de cliente, el verificador PKCE y los tokens permanecen en el servidor.
Consulta el [manual de integración](https://wikiguias.digital.gob.cl/Manuales/Integraci%C3%B3n_Clave%C3%9Anica)
para conocer los requisitos de ClaveÚnica.

## Instalación

```sh
cargo add cu-sdk                 # Rust
pip install claveunica-sdk       # Python
bun add claveunica-server        # Bun
npm install claveunica-server    # Node.js
```

Los paquetes incluyen binarios para Linux (glibc y Alpine), macOS y Windows. No necesitas
compilar Rust para usarlos desde Python, Bun o Node.js.

## Ejemplo

```rust
use cu_sdk::{Client, Config};

let client = Client::new(Config::new(client_id, redirect_uri, logout_uri), client_secret)?;

// Inicio: guarda login.server_record() y redirige a login.authorization_url()
let login = client.begin_login()?;

// Retorno: valida la consulta y la cookie antes de buscar el registro.
let callback = client.bind_callback_from_cookies(raw_query, cookie_headers)?;
// Elimina el registro vigente de callback.storage_key() y confirma la transacción.
let identity = client.complete_login(callback, &record).await?;
```

La [guía rápida](docs/QUICKSTART.md) muestra cómo guardar y consumir el registro con SQLite,
consultar si la persona debe actualizar su contraseña y cerrar la sesión.
Si usas Flask con Gunicorn, revisa el [ejemplo de retorno síncrono](sdk-uniffi/README.md#finish-a-login-in-flask).

## Paquetes

| Lenguaje | Paquete | Punto de entrada |
| --- | --- | --- |
| Rust | [`cu-sdk`](cu-sdk/README.md) | `cu_sdk::{Client, Config, Identity}` |
| Python | [`claveunica-sdk`](sdk-uniffi/README.md) | `from claveunica import Client` |
| Bun, Node.js y TypeScript | [`claveunica-server`](sdk-js/README.md) | `import { Client } from "claveunica-server"` |
| Navegador | [`claveunica-web`](web/README.md) | Botón oficial en HTML y CSS, sin dependencias |

¿Prefieres no escribir las rutas HTTP? Usa los controladores para
[Fetch](sdk-js/README.md#fetch-handlers-for-bun-and-node), [Axum](cu-axum/README.md) o
[ASGI](adapters/asgi/README.md).

## Tu aplicación y el SDK

El SDK resuelve el protocolo con ClaveÚnica. Tu aplicación conserva sus datos y sus reglas:

- **Guarda cada flujo de inicio de sesión** y consúmelo de forma atómica antes de completar el
  inicio de sesión.
- **Decide quién accede.** Un RUN válido identifica a la persona; tus reglas definen su acceso.
- **Administra tus sesiones** y su protección contra solicitudes falsificadas (CSRF).
- **Mantén el registro del flujo en el servidor.** Contiene el verificador PKCE.

Revisa los [ejemplos completos con SQLite](examples/README.md) para cada lenguaje.

## Documentación

- [Guía rápida](docs/QUICKSTART.md)
- [Errores y diagnóstico](docs/API.md)
- [Ejemplos y proyectos iniciales](examples/README.md)
- [Pruebas de integración para tu aplicación](tests/README.md)
- [Registro de decisiones de arquitectura](docs/ADR.md)
- [Historial de versiones](RELEASES.md)

## Compatibilidad

| Componente | Versiones |
| --- | --- |
| Rust | 1.94 o superior |
| Python | 3.11 o superior |
| Bun | 1.4.4 o superior |
| Node.js | 22 o superior |
| Plataformas | Linux glibc y Alpine (x64 y ARM64), macOS (x64 y ARM64), Windows x64 |

## Desarrollo

Para compilar y verificar el repositorio sin credenciales de ClaveÚnica, instala Rust con rustup
y maturin 1.11.5. Luego ejecuta:

```sh
python -m pip install -r tools/requirements/build.txt
npm ci
npm ci --prefix sdk-js
python tests/verify.py --release
python tests/hosts.py
python tests/smoke_check.py
python tests/starters.py
python tests/packaging.py
```

| Comando | Qué verifica |
| --- | --- |
| `verify.py` | Instala los paquetes en proyectos limpios y ejecuta el mismo contrato en Rust, Python, Bun y Node.js |
| `hosts.py` | Rutas HTTP reales con SQLite y varios procesos, incluidas fallas al guardar |
| `nginx.py` | La [configuración de nginx](examples/README.md#rate-limit-logins) de los ejemplos, delante de cada aplicación |
| `smoke_check.py` | La prueba rápida y la completa contra una aplicación Rust independiente |
| `starters.py` | Cada proyecto inicial, instalado por separado |
| `packaging.py` | El contenido de los paquetes, los tipos y el paquete de código fuente de Python |

Las pruebas usan un proveedor simulado y dejan sus resultados en `target/proof/`. Para probar la
configuración de nginx, instala nginx y ejecuta `python tests/nginx.py` después de `hosts.py`. Para la prueba
en navegador, instala `agent-browser@0.38.1` con `agent-browser install --with-deps` y ejecuta
`python tests/browser.py` después de `hosts.py`.

Antes de cada commit, verifica que pasen [todas las revisiones](docs/CODESTYLE.md#checks).

## Seguridad

¿Encontraste una vulnerabilidad? Repórtala según la [política de seguridad](SECURITY.md), no en un
issue público.

## Cómo contribuir

Revisa la [guía de contribución](CONTRIBUTING.md) antes de abrir un issue o un pull request.

## Licencia y marca

Copyright 2026 Secretaría de Gobierno Digital.

ClaveÚnica SDK se distribuye bajo la [licencia Apache-2.0](LICENSE). Puedes usarlo, estudiarlo,
modificarlo y redistribuirlo bajo sus términos. El software se entrega "tal cual", sin garantías,
según las secciones 7 y 8 de la licencia. Los recursos de terceros del navegador mantienen sus
[propios avisos](web/README.md#asset-notices).

La licencia cubre el código, no el nombre ni el logo de ClaveÚnica (sección 6 de la licencia).
Usa el nombre y el logo solo en el botón oficial de inicio de sesión, como indica la
[guía del botón](https://wikiguias.digital.gob.cl/Manuales/Bot%C3%B3nCU). Para tu producto,
servicio, fork o paquete, elige un nombre propio que no sugiera respaldo del Gobierno de Chile.
