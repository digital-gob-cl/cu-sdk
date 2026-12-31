# Guía rápida

Integra el inicio y el cierre de sesión con ClaveÚnica en tu backend, en seis pasos. Esta guía usa
Rust con SQLite. En Python, Bun y Node.js los pasos son los mismos; revisa la
[tabla de nombres](#nombres-en-cada-lenguaje).

## Antes de empezar

Necesitas:

- El identificador y el secreto de cliente que ClaveÚnica entrega a tu institución
- Una dirección de retorno registrada en ClaveÚnica, con HTTPS
- Una dirección de destino después de cerrar sesión, con el mismo protocolo, host y puerto que la dirección de retorno
- Una base de datos que compartan todos los procesos de tu aplicación

Guarda el identificador y el secreto en variables de entorno o en tu gestor de secretos, fuera del código y del
navegador.

## 1. Instala el paquete

| Lenguaje | Comando |
| --- | --- |
| Rust | `cargo add cu-sdk` |
| Python | `pip install claveunica-sdk` |
| Bun | `bun add claveunica-server` |
| Node.js | `npm install claveunica-server` |

## 2. Crea la tabla de flujos

Cada inicio de sesión pendiente queda en esta tabla hasta que ClaveÚnica responde:

```sql
CREATE TABLE flows (
  key TEXT PRIMARY KEY,
  record TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);
```

El registro contiene el verificador PKCE. Protege la tabla como cualquier dato sensible.

## 3. Crea el cliente

Crea un solo cliente al iniciar tu aplicación y reutilízalo en cada solicitud:

```rust
use cu_sdk::{Client, Config};

let config = Config::new(
    std::env::var("CU_CLIENT_ID")?,
    "https://tuservicio.gob.cl/auth/callback".into(),
    "https://tuservicio.gob.cl/".into(),
);
let client = Client::new(config, std::env::var("CU_CLIENT_SECRET")?)?;
```

Usa exactamente las direcciones que registraste en ClaveÚnica. Por defecto, el cliente se conecta a producción.
Para cambiar de proveedor o ajustar los plazos, consulta las opciones de [Rust](../cu-sdk/README.md#configure-your-environments),
[Python](../sdk-uniffi/README.md#environments) o [JavaScript](../sdk-js/README.md#browser-and-environments).

## 4. Inicia sesión

En la ruta `/auth/login`, guarda el flujo hasta `login.expires_at()`. La cookie dura más que el flujo.
Después de confirmar la escritura, redirige al navegador a ClaveÚnica:

```rust
let login = client.begin_login()?;
let mut tx = db.begin().await?;
sqlx::query("INSERT INTO flows VALUES (?, ?, ?)")
    .bind(login.storage_key())
    .bind(login.server_record())
    .bind(login.expires_at() as i64)
    .execute(&mut *tx)
    .await?;
tx.commit().await?;
// Responde 303 a login.authorization_url() con Set-Cookie: login.set_cookie()
```

## 5. Recibe el retorno de ClaveÚnica

En la dirección de retorno, valida la solicitud, consume el flujo y obtén la identidad:

```rust
let callback = client.bind_callback_from_cookies(raw_query, cookie_headers)?;
let mut tx = db.begin().await?;
let record: Option<String> = sqlx::query_scalar(
    "DELETE FROM flows WHERE key = ? AND expires_at > ? RETURNING record",
)
.bind(callback.storage_key())
.bind(now as i64)
.fetch_optional(&mut *tx)
.await?;
tx.commit().await?;
let record = record.ok_or(LoginError::ExpiredOrUsed)?; // vencido o ya usado
let identity = client.complete_login(callback, &record).await?;
```

- Pasa la consulta original, sin `?`, y los encabezados `Cookie` sin procesar. Lee la cookie de tu
  sesión con `read_cookie`.
- Confirma el borrado **antes** de llamar a `complete_login`. Así cada flujo se usa una sola vez,
  aunque tengas varios procesos.
- `identity.run` es el RUN validado. Decide si esa persona tiene acceso a tu servicio.
- Crea tu propia sesión y borra la cookie del flujo con `client.clear_cookie()`.

Si necesitas saber si la persona debe actualizar su contraseña, en Rust usa
`complete_login_with_details` **en lugar de** `complete_login`. El resultado incluye `identity` y
`password_update_required`. En Python, consulta `identity.password_update_required`.
En JavaScript, consulta `identity.passwordUpdateRequired`.

Si ClaveÚnica o tu aplicación rechaza a la persona, redirige al navegador a `client.logout_url()`
sin crear una sesión. Así cierras también su sesión en ClaveÚnica.

## 6. Cierra sesión

Usa un formulario POST protegido contra CSRF:

1. Valida el origen y el token CSRF de la solicitud.
2. Invalida la sesión en tu base de datos y confirma el cambio.
3. Responde 303 a `client.logout_url()`.

El navegador visita esa dirección para cerrar la sesión en ClaveÚnica. Una llamada desde tu
backend no logra ese efecto.

## Nombres en cada lenguaje

| Rust | Python | Bun y Node.js |
| --- | --- | --- |
| `Client::new(config, secret)` | `Client(client_id=…, client_secret=…, redirect_uri=…, post_logout_uri=…)` | `new Client({ clientId, clientSecret, redirectUri, postLogoutUri })` |
| `begin_login()` | `begin_login()` | `beginLogin()` |
| `bind_callback_from_cookies(query, headers)` | `bind_callback_from_cookies(query, header)` | `bindCallbackFromCookies(query, header)` |
| `read_cookie(headers, name)` | `read_cookie(header, name)` | `readCookie(header, name)` |
| `complete_login(callback, &record).await` | `await complete_login(callback, record)` | `await completeLogin(callback, record)` |
| `logout_url()` | `logout_url()` | `logoutUrl()` |

## Qué sigue

- Revisa los [ejemplos completos](../examples/README.md), con rutas, sesiones y CSRF en cada
  lenguaje.
- Ahorra código con los controladores opcionales para
  [Fetch](../sdk-js/README.md#fetch-handlers-for-bun-and-node), [Axum](../cu-axum/README.md) o
  [ASGI](../adapters/asgi/README.md).
- Consulta los [errores y su solución](API.md).
- Prueba tu integración con la [interfaz de pruebas](../tests/README.md).
