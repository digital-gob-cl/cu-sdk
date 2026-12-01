//! Test-only independent Axum consumer: custom routes, context and real sessions/audit.
//! No example-host internals are imported. Never distribute an instrumented build.

#[cfg(not(cu_test))]
fn main() {
    eprintln!("Smoke consumer requires a separately instrumented test build");
    std::process::exit(1);
}

#[cfg(cu_test)]
#[tokio::main]
async fn main() {
    if consumer::run().await.is_err() {
        eprintln!("Smoke consumer startup failed");
        std::process::exit(1);
    }
}

#[cfg(cu_test)]
mod consumer {
    use axum::{
        Json, Router,
        body::to_bytes,
        extract::{Request, State},
        http::{HeaderMap, HeaderValue, StatusCode, header},
        response::{IntoResponse, Response},
        routing::any,
    };
    use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
    use cu_axum::{Handlers, HostError, LoginResult, LogoutResult, StoredFlow};
    use cu_sdk::{Client, Config, Identity, Login};
    use rand::{TryRngCore, rngs::OsRng};
    use sha2::{Digest, Sha256};
    use sqlx::{Row, SqlitePool, sqlite::SqliteConnectOptions};
    use std::{
        env,
        sync::Arc,
        time::{Duration, SystemTime, UNIX_EPOCH},
    };
    use subtle::ConstantTimeEq;

    struct App {
        db: SqlitePool,
        origin: String,
        non_atomic: bool,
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
    fn unavailable(_: impl std::fmt::Debug) -> HostError {
        HostError
    }
    fn random() -> Result<String, HostError> {
        let mut bytes = [0u8; 32];
        OsRng.try_fill_bytes(&mut bytes).map_err(unavailable)?;
        Ok(URL_SAFE_NO_PAD.encode(bytes))
    }
    fn cookie(headers: &HeaderMap, name: &str) -> String {
        let values: Vec<_> = headers
            .get_all(header::COOKIE)
            .iter()
            .filter_map(|v| v.to_str().ok())
            .flat_map(|v| v.split(';'))
            .filter_map(|v| v.trim().strip_prefix(&format!("{name}=")))
            .collect();
        if values.len() == 1 {
            values[0].into()
        } else {
            String::new()
        }
    }
    fn session_cookie(value: &str, age: u32) -> String {
        format!(
            "__Host-workspace_session={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}"
        )
    }

    impl cu_axum::Host for App {
        type Context = String;

        async fn insert(
            &self,
            login: &Login,
            request: &axum::http::request::Parts,
        ) -> Result<bool, HostError> {
            let workspace = request
                .headers
                .get("X-Workspace")
                .and_then(|v| v.to_str().ok())
                .ok_or(HostError)?;
            let mut tx = self.db.begin().await.map_err(unavailable)?;
            sqlx::query("INSERT INTO login_transactions VALUES (?, ?, ?, ?)")
                .bind(login.storage_key())
                .bind(login.server_record())
                .bind(login.expires_at() as i64)
                .bind(workspace)
                .execute(&mut *tx)
                .await
                .map_err(unavailable)?;
            tx.commit().await.map_err(unavailable)?;
            Ok(true)
        }

        async fn take(
            &self,
            key: &str,
            time: u64,
        ) -> Result<Option<StoredFlow<String>>, HostError> {
            let row = if self.non_atomic {
                // Deliberate negative control. Both processes read before either deletes.
                let row = sqlx::query("SELECT record, workspace FROM login_transactions WHERE lookup = ? AND deadline > ?")
                    .bind(key).bind(time as i64).fetch_optional(&self.db).await.map_err(unavailable)?;
                sqlx::query("INSERT INTO readers VALUES (?, 1) ON CONFLICT(lookup) DO UPDATE SET count = count + 1")
                    .bind(key).execute(&self.db).await.map_err(unavailable)?;
                tokio::time::timeout(Duration::from_secs(5), async {
                    loop {
                        let count: i64 =
                            sqlx::query_scalar("SELECT count FROM readers WHERE lookup = ?")
                                .bind(key)
                                .fetch_one(&self.db)
                                .await
                                .map_err(unavailable)?;
                        if count == 2 {
                            return Ok::<_, HostError>(());
                        }
                        tokio::time::sleep(Duration::from_millis(10)).await;
                    }
                })
                .await
                .map_err(unavailable)??;
                sqlx::query("DELETE FROM login_transactions WHERE lookup = ?")
                    .bind(key)
                    .execute(&self.db)
                    .await
                    .map_err(unavailable)?;
                row
            } else {
                let mut tx = self.db.begin().await.map_err(unavailable)?;
                let row = sqlx::query("DELETE FROM login_transactions WHERE lookup = ? AND deadline > ? RETURNING record, workspace")
                    .bind(key).bind(time as i64).fetch_optional(&mut *tx).await.map_err(unavailable)?;
                tx.commit().await.map_err(unavailable)?;
                row
            };
            Ok(row.map(|row| StoredFlow {
                record: row.get("record"),
                context: row.get("workspace"),
            }))
        }

        async fn on_authenticated(
            &self,
            identity: Identity,
            request: Request,
            workspace: String,
        ) -> Result<LoginResult, HostError> {
            let mut tx = self.db.begin().await.map_err(unavailable)?;
            let allowed: bool = sqlx::query_scalar("SELECT allowed FROM workspaces WHERE name = ?")
                .bind(&workspace)
                .fetch_one(&mut *tx)
                .await
                .map_err(unavailable)?;
            if !allowed {
                return Ok(LoginResult::Denied);
            }
            let session = random()?;
            sqlx::query("DELETE FROM app_sessions WHERE hash = ?")
                .bind(digest(&cookie(
                    request.headers(),
                    "__Host-workspace_session",
                )))
                .execute(&mut *tx)
                .await
                .map_err(unavailable)?;
            sqlx::query("INSERT INTO app_sessions VALUES (?, ?, ?, ?, ?)")
                .bind(digest(&session))
                .bind(identity.run.as_str())
                .bind(&workspace)
                .bind(random()?)
                .bind(now() + 3600)
                .execute(&mut *tx)
                .await
                .map_err(unavailable)?;
            sqlx::query("INSERT INTO audit_log VALUES (?, ?)")
                .bind(identity.run.as_str())
                .bind(workspace)
                .execute(&mut *tx)
                .await
                .map_err(unavailable)?;
            tx.commit().await.map_err(unavailable)?;
            Ok(LoginResult::Session(vec![session_cookie(&session, 3600)]))
        }

        async fn on_logout(&self, request: Request) -> Result<LogoutResult, HostError> {
            if request
                .headers()
                .get(header::ORIGIN)
                .and_then(|v| v.to_str().ok())
                != Some(&self.origin)
            {
                return Ok(LogoutResult::Forbidden);
            }
            let key = digest(&cookie(request.headers(), "__Host-workspace_session"));
            let row = sqlx::query("SELECT * FROM app_sessions WHERE hash = ? AND deadline > ?")
                .bind(&key)
                .bind(now())
                .fetch_optional(&self.db)
                .await
                .map_err(unavailable)?;
            let Some(row) = row else {
                return Ok(LogoutResult::Forbidden);
            };
            let Ok(body) = to_bytes(request.into_body(), 1024).await else {
                return Ok(LogoutResult::PayloadTooLarge);
            };
            let fields: Vec<_> = url::form_urlencoded::parse(&body)
                .filter(|(key, _)| key == "csrf")
                .collect();
            if fields.len() != 1
                || !bool::from(
                    fields[0]
                        .1
                        .as_bytes()
                        .ct_eq(row.get::<String, _>("csrf").as_bytes()),
                )
            {
                return Ok(LogoutResult::Forbidden);
            }
            let mut tx = self.db.begin().await.map_err(unavailable)?;
            sqlx::query("DELETE FROM app_sessions WHERE hash = ?")
                .bind(key)
                .execute(&mut *tx)
                .await
                .map_err(unavailable)?;
            tx.commit().await.map_err(unavailable)?;
            Ok(LogoutResult::LoggedOut(vec![session_cookie("", 0)]))
        }
    }

    async fn handle(
        State((app, auth)): State<(Arc<App>, Arc<Handlers<App>>)>,
        request: Request,
    ) -> Response {
        let mut response = match request.uri().path() {
            "/signin" => auth.login(request).await,
            "/return" => auth.callback(request).await,
            "/signout" => auth.logout(request).await,
            "/ready" => StatusCode::OK.into_response(),
            "/me" => match sqlx::query("SELECT * FROM app_sessions WHERE hash = ? AND deadline > ?")
                .bind(digest(&cookie(request.headers(), "__Host-workspace_session"))).bind(now()).fetch_optional(&app.db).await {
                    Ok(Some(row)) => Json(serde_json::json!({"actor": row.get::<String, _>("actor"), "workspace": row.get::<String, _>("workspace"), "csrf": row.get::<String, _>("csrf")})).into_response(),
                    Ok(None) => StatusCode::UNAUTHORIZED.into_response(),
                    Err(_) => StatusCode::SERVICE_UNAVAILABLE.into_response(),
                },
            _ => StatusCode::NOT_FOUND.into_response(),
        };
        eprintln!(
            "{}",
            serde_json::json!({"event": "http.request", "status": response.status().as_u16()})
        );
        response
            .headers_mut()
            .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
        response
            .headers_mut()
            .insert("Referrer-Policy", HeaderValue::from_static("no-referrer"));
        response
    }

    pub async fn run() -> Result<(), Box<dyn std::error::Error>> {
        let origin = env::var("SMOKE_ORIGIN")?;
        let mut config = Config::new(
            env::var("CU_CLIENT_ID")?,
            format!("{origin}/return"),
            format!("{origin}/signed-out"),
        );
        config.cookie_name = "__Host-workspace_flow".into();
        let client = Arc::new(Client::for_testing(
            config,
            env::var("CU_CLIENT_SECRET")?,
            env::var("CU_TEST_PROVIDER")?,
            None,
        )?);
        let db = SqlitePool::connect_with(
            SqliteConnectOptions::new()
                .filename(env::var("SMOKE_DATABASE")?)
                .foreign_keys(true)
                .busy_timeout(Duration::from_secs(5)),
        )
        .await?;
        let app = Arc::new(App {
            db,
            origin,
            non_atomic: env::var("CU_SMOKE_NONATOMIC_TAKE").is_ok_and(|v| v == "1"),
        });
        let auth = Arc::new(Handlers::new(client, app.clone(), 1.try_into().unwrap()));
        let listener =
            tokio::net::TcpListener::bind(format!("127.0.0.1:{}", env::var("PORT")?)).await?;
        axum::serve(
            listener,
            Router::new().fallback(any(handle)).with_state((app, auth)),
        )
        .await?;
        Ok(())
    }
}
