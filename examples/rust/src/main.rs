//! Host-owned SQL transactions and sessions; protocol behavior lives in cu-sdk.

use axum::{
    Router,
    body::to_bytes,
    extract::{Request, State},
    http::{HeaderMap, HeaderValue, Method, StatusCode, header},
    response::{IntoResponse, Response},
    routing::any,
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use cu_axum::{AuthEvent, Handlers, HostError, LoginResult, LogoutResult, StoredFlow};
use cu_sdk::{Client, Config, Identity};
use rand::{TryRngCore, rngs::OsRng};
use sha2::{Digest, Sha256};
use sqlx::{
    Row, SqlitePool,
    sqlite::{SqliteConnectOptions, SqliteJournalMode, SqliteRow, SqliteSynchronous},
};
use std::{
    env,
    io::Write,
    sync::Arc,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use subtle::ConstantTimeEq;

const SESSION_SECONDS: i64 = 3600;
// The browser keeps the cookie after the session ends. A cookie without an active session
// shows that someone left without logging out, so ClaveÚnica may still be open for them.
const COOKIE_SECONDS: u32 = 86400;

struct Host {
    client: Arc<Client>,
    origin: String,
    db: SqlitePool,
    allowed_run: Option<String>,
    identity_only: bool,
    profile: String,
    log_level: usize,
}

const PROFILES: &[&str] = &["development", "qa", "production"];
const LEVELS: &[&str] = &["debug", "info", "warn", "error", "off"];

struct Configuration {
    profile: String,
    origin: String,
    database: String,
    port: u16,
    log_level: usize,
}

#[derive(Debug)]
struct SettingError(&'static str, &'static str);

impl std::fmt::Display for SettingError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Invalid host configuration: {} ({})", self.0, self.1)
    }
}
impl std::error::Error for SettingError {}

fn configuration() -> Result<Configuration, Box<dyn std::error::Error>> {
    let profile = env::var("CU_PROFILE").unwrap_or_else(|_| "development".into());
    if !PROFILES.contains(&profile.as_str()) {
        return Err(SettingError("CU_PROFILE", "UnknownProfile").into());
    }
    let mut values = serde_json::Map::new();
    if let Ok(path) = env::var("CU_PROFILES_FILE") {
        let bytes =
            std::fs::read(path).map_err(|_| SettingError("CU_PROFILES_FILE", "Unreadable"))?;
        let invalid = || SettingError("CU_PROFILES_FILE", "InvalidProfileFile");
        let data: serde_json::Value = serde_json::from_slice(&bytes).map_err(|_| invalid())?;
        let entries = data.as_object().ok_or_else(invalid)?;
        let fields = ["APP_ORIGIN", "CU_DATABASE", "PORT", "LOG_LEVEL"];
        if entries.iter().any(|(name, entry)| {
            !PROFILES.contains(&name.as_str())
                || !entry.as_object().is_some_and(|entry| {
                    entry
                        .iter()
                        .all(|(key, value)| fields.contains(&key.as_str()) && value.is_string())
                })
        }) {
            return Err(invalid().into());
        }
        values = entries
            .get(&profile)
            .and_then(|value| value.as_object())
            .ok_or_else(invalid)?
            .clone();
    }
    let get = |key: &str, fallback: &str| {
        env::var(key).unwrap_or_else(|_| {
            values
                .get(key)
                .and_then(|value| value.as_str())
                .unwrap_or(fallback)
                .into()
        })
    };
    let origin = get("APP_ORIGIN", "");
    if origin.is_empty() {
        return Err(SettingError("APP_ORIGIN", "Required").into());
    }
    let url = url::Url::parse(&origin).map_err(|_| SettingError("APP_ORIGIN", "InvalidOrigin"))?;
    if url.origin().ascii_serialization() != origin {
        return Err(SettingError("APP_ORIGIN", "InvalidOrigin").into());
    }
    let database = get("CU_DATABASE", &format!("{profile}.sqlite"));
    if database.is_empty() {
        return Err(SettingError("CU_DATABASE", "Required").into());
    }
    let port = get("PORT", "3000");
    let log_level = LEVELS
        .iter()
        .position(|level| *level == get("LOG_LEVEL", "info"))
        .ok_or(SettingError("LOG_LEVEL", "InvalidLogLevel"))?;
    if port.len() > 5 || !port.bytes().all(|b| b.is_ascii_digit()) {
        return Err(SettingError("PORT", "InvalidPort").into());
    }
    let port: u16 = port
        .parse()
        .map_err(|_| SettingError("PORT", "InvalidPort"))?;
    if port == 0 {
        return Err(SettingError("PORT", "InvalidPort").into());
    }
    Ok(Configuration {
        profile,
        origin,
        database,
        port,
        log_level,
    })
}

fn log_request(
    host: &Host,
    operation: &str,
    code: Option<&str>,
    status: u16,
    request_id: &str,
    started: Instant,
) {
    let code = code.or(if status >= 500 {
        Some("HostUnavailable")
    } else if status >= 400 {
        Some("RequestRejected")
    } else {
        None
    });
    let level = if status >= 500 {
        3
    } else if operation == "request" {
        0
    } else if code.is_some() {
        2
    } else {
        1
    };
    if level < host.log_level {
        return;
    }
    let event = if operation == "request" {
        "http.request".into()
    } else {
        format!(
            "cu.{}.{}",
            if operation == "callback" {
                "login"
            } else {
                operation
            },
            if code.is_some() {
                "failed"
            } else if operation == "login" {
                "started"
            } else {
                "succeeded"
            }
        )
    };
    let _ = writeln!(
        std::io::stderr().lock(),
        "{}",
        serde_json::json!({
            "timestamp_ms": SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis(),
            "level": LEVELS[level], "event": event, "environment": host.profile,
            "request_id": request_id, "status": status, "code": code,
            "duration_ms": started.elapsed().as_millis(),
        })
    );
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64
}
fn digest(value: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(value.as_bytes()))
}
fn random() -> Result<String, StatusCode> {
    let mut bytes = [0u8; 32];
    OsRng
        .try_fill_bytes(&mut bytes)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    Ok(URL_SAFE_NO_PAD.encode(bytes))
}
fn unavailable(_: sqlx::Error) -> StatusCode {
    StatusCode::SERVICE_UNAVAILABLE
}
fn cookie(headers: &HeaderMap, name: &str) -> String {
    let cookies = headers.get_all(header::COOKIE);
    cu_sdk::read_cookie(cookies.iter().map(HeaderValue::as_bytes), name)
        .unwrap_or_default()
        .into()
}
fn session_cookie(value: &str, age: u32) -> String {
    format!("__Host-cu_session={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}")
}
async fn active_session(host: &Host, value: &str) -> Result<Option<SqliteRow>, sqlx::Error> {
    sqlx::query("SELECT * FROM sessions WHERE key = ? AND expires_at > ?")
        .bind(digest(value))
        .bind(now())
        .fetch_optional(&host.db)
        .await
}
async fn must_close_claveunica(
    host: &Host,
    method: &Method,
    path: &str,
    headers: &HeaderMap,
) -> Result<bool, StatusCode> {
    let value = cookie(headers, "__Host-cu_session");
    Ok(method == Method::GET
        && matches!(path, "/" | "/auth/login")
        && !value.is_empty()
        && active_session(host, &value)
            .await
            .map_err(unavailable)?
            .is_none())
}
fn redirect(destination: &str, cookies: &[String]) -> Response {
    let mut response = StatusCode::SEE_OTHER.into_response();
    response.headers_mut().insert(
        header::LOCATION,
        HeaderValue::from_str(destination).unwrap(),
    );
    for cookie in cookies {
        response
            .headers_mut()
            .append(header::SET_COOKIE, HeaderValue::from_str(cookie).unwrap());
    }
    response
}
fn escaped(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
fn page(identity: Option<Identity>, csrf: &str) -> String {
    let content = if let Some(identity) = identity {
        format!(
            r#"<p class="eyebrow">Sesión activa</p><h1>Hola, {}</h1><p>Verificamos tu identidad en el servidor.</p><dl><dt>RUN</dt><dd>{}</dd></dl><form method="post" action="/auth/logout"><input type="hidden" name="csrf" value="{csrf}"><button class="secondary" type="submit">Cerrar sesión</button></form>"#,
            escaped(&identity.nombres.join(" ")),
            identity.run
        )
    } else {
        r#"<p class="eyebrow">Ejemplo de integración</p><h1>Una identidad<br>para tu aplicación</h1><p>Ingresa con tu ClaveÚnica.<br>Tus datos viajan protegidos y las credenciales se quedan en el servidor.</p><a class="btn-cu" href="/auth/login" aria-label="Iniciar sesión con ClaveÚnica"><span class="cl-claveunica" aria-hidden="true"></span><span class="text">Iniciar sesión</span></a>"#.into()
    };
    format!(
        r#"<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ClaveÚnica · SDK</title><link rel="stylesheet" href="/assets/cu/claveunica.css"><link rel="stylesheet" href="/example.css"></head><body><header><a href="/">cu<span> / sdk</span></a><span>Rust · Python · Bun · Node.js</span></header><main>{content}<footer>ClaveÚnica verifica tu identidad. Esta aplicación administra tu sesión.</footer></main></body></html>"#
    )
}

async fn handle(
    State((host, auth)): State<(Arc<Host>, Arc<Handlers<Host>>)>,
    request: Request,
) -> Response {
    let started = Instant::now();
    let Ok(mut request_id) = random() else {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    };
    let closing = must_close_claveunica(
        &host,
        request.method(),
        request.uri().path(),
        request.headers(),
    )
    .await;
    let operation = match (request.method().as_str(), request.uri().path()) {
        ("GET", "/auth/login") if closing == Ok(false) => "login",
        ("GET", "/auth/callback") => "callback",
        ("POST", "/auth/logout") => "logout",
        _ => "request",
    };
    let mut code = None;
    let mut response = match request.uri().path() {
        _ if closing == Ok(true) => redirect(&host.client.logout_url(), &[session_cookie("", 0)]),
        _ if closing.is_err() => StatusCode::SERVICE_UNAVAILABLE.into_response(),
        "/auth/login" => auth.login(request).await,
        "/auth/callback" => auth.callback(request).await,
        "/auth/logout" => auth.logout(request).await,
        _ => route(&host, request)
            .await
            .unwrap_or_else(IntoResponse::into_response),
    };
    if let Some(event) = response.extensions().get::<AuthEvent>() {
        code = event.code;
        request_id.clone_from(&event.request_id);
    }
    log_request(
        &host,
        operation,
        code,
        response.status().as_u16(),
        &request_id,
        started,
    );
    let headers = response.headers_mut();
    headers.insert("X-Request-ID", HeaderValue::from_str(&request_id).unwrap());
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    // no-referrer makes an ordinary POST form send Origin: null in Chrome.
    let policy = if headers
        .get(header::CONTENT_TYPE)
        .is_some_and(|value| value == "text/html; charset=utf-8")
    {
        "same-origin"
    } else {
        "no-referrer"
    };
    headers.insert("Referrer-Policy", HeaderValue::from_static(policy));
    headers.insert(
        "X-Content-Type-Options",
        HeaderValue::from_static("nosniff"),
    );
    let provider = url::Url::parse(&host.client.logout_url())
        .unwrap()
        .origin()
        .ascii_serialization();
    headers.insert("Content-Security-Policy", HeaderValue::from_str(&format!("default-src 'self'; frame-ancestors 'none'; form-action 'self' {provider}; base-uri 'none'")).unwrap());
    response
}

async fn route(host: &Host, request: Request) -> Result<Response, StatusCode> {
    let get = request.method() == "GET";
    let path = request.uri().path();
    if get {
        let asset: Option<(&[u8], &str)> = match path {
            "/assets/cu/claveunica.css" => {
                Some((include_bytes!("../../../web/claveunica.css"), "text/css"))
            }
            "/assets/cu/claveunica.js" => Some((
                include_bytes!("../../../web/claveunica.js"),
                "text/javascript",
            )),
            "/assets/cu/assets/cu-blanco.svg" => Some((
                include_bytes!("../../../web/assets/cu-blanco.svg"),
                "image/svg+xml",
            )),
            "/assets/cu/assets/roboto-latin-wght-normal.woff2" => Some((
                include_bytes!("../../../web/assets/roboto-latin-wght-normal.woff2"),
                "font/woff2",
            )),
            "/example.css" => Some((include_bytes!("../../example.css"), "text/css")),
            _ => None,
        };
        if let Some((bytes, content_type)) = asset {
            return Ok(([(header::CONTENT_TYPE, content_type)], bytes).into_response());
        }
    }
    let value = cookie(request.headers(), "__Host-cu_session");
    let session = active_session(host, &value).await.map_err(unavailable)?;
    if get && path == "/auth/session" {
        return Ok(match session {
            Some(row) => (
                [(header::CONTENT_TYPE, "application/json")],
                row.get::<String, _>("identity"),
            )
                .into_response(),
            None => (
                StatusCode::UNAUTHORIZED,
                [(header::CONTENT_TYPE, "application/json")],
                "null",
            )
                .into_response(),
        });
    }
    if get && path == "/" {
        let identity = session
            .as_ref()
            .map(|row| serde_json::from_str(&row.get::<String, _>("identity")).unwrap());
        let csrf = session
            .as_ref()
            .map(|row| row.get::<String, _>("csrf"))
            .unwrap_or_default();
        return Ok((
            [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
            page(identity, &csrf),
        )
            .into_response());
    }
    Ok(StatusCode::NOT_FOUND.into_response())
}

fn host_failure(_: impl std::fmt::Debug) -> HostError {
    HostError
}

impl cu_axum::Host for Host {
    type Context = ();

    async fn insert(
        &self,
        login: &cu_sdk::Login,
        _: &axum::http::request::Parts,
    ) -> Result<bool, HostError> {
        let mut tx = self.db.begin().await.map_err(host_failure)?;
        sqlx::query("DELETE FROM flows WHERE expires_at <= ?")
            .bind(now())
            .execute(&mut *tx)
            .await
            .map_err(host_failure)?;
        // Evict the oldest flows instead of refusing: a global refusal lets
        // anonymous logins lock everyone out. Rate-limit /auth/login upstream.
        sqlx::query(
            "DELETE FROM flows WHERE rowid IN (SELECT rowid FROM flows ORDER BY expires_at, rowid LIMIT max(0, (SELECT count(*) FROM flows) - 999))",
        )
        .execute(&mut *tx)
        .await
        .map_err(host_failure)?;
        sqlx::query("INSERT INTO flows VALUES (?, ?, ?)")
            .bind(login.storage_key())
            .bind(login.server_record())
            .bind(login.expires_at() as i64)
            .execute(&mut *tx)
            .await
            .map_err(host_failure)?;
        tx.commit().await.map_err(host_failure)?;
        Ok(true)
    }

    async fn take(&self, key: &str, time: u64) -> Result<Option<StoredFlow<()>>, HostError> {
        let mut tx = self.db.begin().await.map_err(host_failure)?;
        let record: Option<String> = sqlx::query_scalar(
            "DELETE FROM flows WHERE key = ? AND expires_at > ? RETURNING record",
        )
        .bind(key)
        .bind(time as i64)
        .fetch_optional(&mut *tx)
        .await
        .map_err(host_failure)?;
        tx.commit().await.map_err(host_failure)?;
        Ok(record.map(|record| StoredFlow {
            record,
            context: (),
        }))
    }

    async fn on_authenticated(
        &self,
        identity: Identity,
        request: Request,
        _: (),
    ) -> Result<LoginResult, HostError> {
        if self
            .allowed_run
            .as_ref()
            .is_some_and(|run| identity.run.as_str() != run)
        {
            return Ok(LoginResult::Denied);
        }
        if self.identity_only {
            return Ok(LoginResult::IdentityOnly);
        }
        let session = random().map_err(host_failure)?;
        let mut tx = self.db.begin().await.map_err(host_failure)?;
        sqlx::query("DELETE FROM sessions WHERE key = ? OR expires_at <= ?")
            .bind(digest(&cookie(request.headers(), "__Host-cu_session")))
            .bind(now())
            .execute(&mut *tx)
            .await
            .map_err(host_failure)?;
        sqlx::query("INSERT INTO sessions VALUES (?, ?, ?, ?)")
            .bind(digest(&session))
            .bind(serde_json::to_string(&identity).map_err(host_failure)?)
            .bind(random().map_err(host_failure)?)
            .bind(now() + SESSION_SECONDS)
            .execute(&mut *tx)
            .await
            .map_err(host_failure)?;
        tx.commit().await.map_err(host_failure)?;
        Ok(LoginResult::Session(vec![session_cookie(
            &session,
            COOKIE_SECONDS,
        )]))
    }

    async fn on_logout(&self, request: Request) -> Result<LogoutResult, HostError> {
        if request
            .headers()
            .get(header::ORIGIN)
            .and_then(|v| v.to_str().ok())
            != Some(&self.origin)
            || !request
                .headers()
                .get(header::CONTENT_TYPE)
                .and_then(|v| v.to_str().ok())
                .is_some_and(|v| v.starts_with("application/x-www-form-urlencoded"))
        {
            return Ok(LogoutResult::Forbidden);
        }
        let value = cookie(request.headers(), "__Host-cu_session");
        let Some(session) = active_session(self, &value).await.map_err(host_failure)? else {
            // The local session has ended. CSRF has nothing left to protect.
            return Ok(if value.is_empty() {
                LogoutResult::Forbidden
            } else {
                LogoutResult::LoggedOut(vec![session_cookie("", 0)])
            });
        };
        let Ok(body) = to_bytes(request.into_body(), 1024).await else {
            return Ok(LogoutResult::PayloadTooLarge);
        };
        let fields: Vec<_> = url::form_urlencoded::parse(&body)
            .filter(|(key, _)| key == "csrf")
            .collect();
        let csrf: String = session.get("csrf");
        if fields.len() != 1 || !bool::from(fields[0].1.as_bytes().ct_eq(csrf.as_bytes())) {
            return Ok(LogoutResult::Forbidden);
        }
        let mut tx = self.db.begin().await.map_err(host_failure)?;
        sqlx::query("DELETE FROM sessions WHERE key = ?")
            .bind(digest(&value))
            .execute(&mut *tx)
            .await
            .map_err(host_failure)?;
        tx.commit().await.map_err(host_failure)?;
        Ok(LogoutResult::LoggedOut(vec![session_cookie("", 0)]))
    }
}

#[tokio::main]
async fn main() {
    if let Err(error) = run().await {
        let (code, field, reason) = if let Some(error) = error.downcast_ref::<SettingError>() {
            ("InvalidHostConfiguration", Some(error.0), Some(error.1))
        } else if let Some(error) = error.downcast_ref::<cu_sdk::Error>() {
            (error.code(), error.field(), error.reason())
        } else {
            ("StartupFailed", None, None)
        };
        let _ = writeln!(
            std::io::stderr().lock(),
            "{}",
            serde_json::json!({
                "timestamp_ms": SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis(),
                "level": "error", "event": "cu.host.failed", "code": code,
                "field": field, "reason": reason,
            })
        );
        std::process::exit(1);
    }
}

async fn run() -> Result<(), Box<dyn std::error::Error>> {
    let settings = configuration()?;
    let origin = settings.origin;
    let config = Config::new(
        env::var("CU_CLIENT_ID").unwrap_or_default(),
        format!("{origin}/auth/callback"),
        format!("{origin}/"),
    );
    let secret = env::var("CU_CLIENT_SECRET").unwrap_or_default();
    let arguments: Vec<_> = env::args().skip(1).collect();
    if !arguments.is_empty() {
        if arguments != ["--check-config"] {
            return Err(SettingError("arguments", "UnknownArgument").into());
        }
        // Even an instrumented binary uses production validation in diagnostic mode.
        Client::new(config, secret)?;
        println!(
            "{}",
            serde_json::json!({"event": "cu.config.valid", "environment": settings.profile})
        );
        return Ok(());
    }
    #[cfg(cu_test)]
    let client = if let Ok(provider) = env::var("CU_TEST_PROVIDER") {
        Client::for_testing(config, secret, provider, None)?
    } else {
        Client::new(config, secret)?
    };
    #[cfg(not(cu_test))]
    let client = Client::new(config, secret)?;
    let options = SqliteConnectOptions::new()
        .filename(settings.database)
        .create_if_missing(true)
        .journal_mode(SqliteJournalMode::Wal)
        .synchronous(SqliteSynchronous::Full)
        .busy_timeout(Duration::from_secs(5));
    let db = SqlitePool::connect_with(options).await?;
    sqlx::raw_sql(include_str!("../../schema.sql"))
        .execute(&db)
        .await?;
    let host = Arc::new(Host {
        client: Arc::new(client),
        origin,
        db,
        allowed_run: env::var("CU_ALLOWED_RUN").ok(),
        identity_only: env::var("CU_IDENTITY_ONLY").is_ok_and(|v| v == "1"),
        profile: settings.profile,
        log_level: settings.log_level,
    });
    let auth = Arc::new(Handlers::new(
        host.client.clone(),
        host.clone(),
        32.try_into().unwrap(),
    ));
    let app = Router::new().fallback(any(handle)).with_state((host, auth));
    let listener = tokio::net::TcpListener::bind(format!("127.0.0.1:{}", settings.port)).await?;
    axum::serve(listener, app).await?;
    Ok(())
}
