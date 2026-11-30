//! Mountable Axum handlers. The application owns committed storage, authorization,
//! sessions and logout CSRF policy. No framework enters the core SDK.

use axum::{
    extract::Request,
    http::{HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use cu_sdk::{Client, Identity, Login};
use rand::{TryRngCore, rngs::OsRng};
use std::{
    future::Future,
    num::NonZeroUsize,
    sync::Arc,
    time::{Instant, SystemTime, UNIX_EPOCH},
};
use tokio::sync::Semaphore;

/// An opaque host failure. Never put an exception, SQL, identity or request here.
#[derive(Debug)]
pub struct HostError;

/// Sensitive server-only data returned together by a committed atomic take.
pub struct StoredFlow<C> {
    pub record: String,
    pub context: C,
}

pub enum LoginResult {
    /// Complete Set-Cookie values, returned only after session/audit commit.
    Session(Vec<String>),
    IdentityOnly,
    Denied,
}

pub enum LogoutResult {
    /// Complete clearing cookies, returned only after invalidation commit.
    LoggedOut(Vec<String>),
    Forbidden,
    PayloadTooLarge,
}

/// Implement these operations on the application's store and policy, not the SDK.
pub trait Host: Send + Sync + 'static {
    type Context: Send;
    /// Commit insert-if-absent and request context before returning true.
    fn insert(
        &self,
        login: &Login,
        request: &axum::http::request::Parts,
    ) -> impl Future<Output = Result<bool, HostError>> + Send;
    /// Atomically delete an unexpired record AND context; return only after commit.
    fn take(
        &self,
        key: &str,
        now: u64,
    ) -> impl Future<Output = Result<Option<StoredFlow<Self::Context>>, HostError>> + Send;
    /// Authorize, rotate/create the session and commit any business audit first.
    fn on_authenticated(
        &self,
        identity: Identity,
        request: Request,
        context: Self::Context,
    ) -> impl Future<Output = Result<LoginResult, HostError>> + Send;
    /// Validate exact configured Origin and application CSRF before committing deletion.
    fn on_logout(
        &self,
        request: Request,
    ) -> impl Future<Output = Result<LogoutResult, HostError>> + Send;
}

/// Safe diagnostic metadata attached to every handler response's extensions.
/// Logging is host-owned; do not log the request or other response headers.
#[derive(Clone, Debug)]
pub struct AuthEvent {
    pub event: &'static str,
    pub code: Option<&'static str>,
    pub request_id: String,
    pub status: u16,
    pub duration_ms: u128,
}

pub struct Handlers<H> {
    client: Arc<Client>,
    host: Arc<H>,
    limit: Semaphore,
    cookie_name: String,
}

impl<H: Host> Handlers<H> {
    pub fn new(client: Arc<Client>, host: Arc<H>, max_concurrent_callbacks: NonZeroUsize) -> Self {
        let cookie_name = client.clear_cookie().split_once('=').unwrap().0.to_owned();
        Self {
            client,
            host,
            limit: Semaphore::new(max_concurrent_callbacks.get()),
            cookie_name,
        }
    }

    pub async fn login(&self, request: Request) -> Response {
        self.handle("login", request).await
    }
    pub async fn callback(&self, request: Request) -> Response {
        self.handle("callback", request).await
    }
    pub async fn logout(&self, request: Request) -> Response {
        self.handle("logout", request).await
    }

    async fn handle(&self, operation: &str, request: Request) -> Response {
        let started = Instant::now();
        let mut bytes = [0; 24];
        if OsRng.try_fill_bytes(&mut bytes).is_err() {
            return response(StatusCode::SERVICE_UNAVAILABLE, &[], None).unwrap();
        }
        let request_id = URL_SAFE_NO_PAD.encode(bytes);
        let mut code = None;
        let mut result = match self.route(operation, request, &mut code).await {
            Ok(response) => response,
            Err(_) => {
                code = Some("HostUnavailable");
                response(StatusCode::SERVICE_UNAVAILABLE, &[], None).unwrap()
            }
        };
        if result.status().is_client_error() {
            code.get_or_insert("RequestRejected");
        }
        let event = match (operation, code.is_some()) {
            ("logout", false) => "cu.logout.succeeded",
            ("logout", true) => "cu.logout.failed",
            (_, true) => "cu.login.failed",
            ("login", false) => "cu.login.started",
            _ => "cu.login.succeeded",
        };
        result
            .headers_mut()
            .insert("X-Request-ID", HeaderValue::from_str(&request_id).unwrap());
        let status = result.status().as_u16();
        result.extensions_mut().insert(AuthEvent {
            event,
            code,
            request_id,
            status,
            duration_ms: started.elapsed().as_millis(),
        });
        result
    }

    async fn route(
        &self,
        operation: &str,
        request: Request,
        code: &mut Option<&'static str>,
    ) -> Result<Response, HostError> {
        let method = if operation == "logout" { "POST" } else { "GET" };
        if request.method().as_str() != method {
            let mut result = response(StatusCode::METHOD_NOT_ALLOWED, &[], None)?;
            result
                .headers_mut()
                .insert(header::ALLOW, HeaderValue::from_static(method));
            return Ok(result);
        }
        if operation == "login" {
            let login = match self.client.begin_login() {
                Ok(login) => login,
                Err(error) => {
                    *code = Some(error.code());
                    return response(StatusCode::SERVICE_UNAVAILABLE, &[], None);
                }
            };
            if !self.host.insert(&login, &request.into_parts().0).await? {
                *code = Some("Busy");
                return response(StatusCode::SERVICE_UNAVAILABLE, &[], None);
            }
            return response(
                StatusCode::SEE_OTHER,
                &[login.set_cookie().into()],
                Some(login.authorization_url()),
            );
        }
        if operation == "logout" {
            return match self.host.on_logout(request).await? {
                LogoutResult::LoggedOut(mut cookies) => {
                    cookies.push(self.client.clear_cookie());
                    response(
                        StatusCode::SEE_OTHER,
                        &cookies,
                        Some(&self.client.logout_url()),
                    )
                }
                LogoutResult::Forbidden => response(StatusCode::FORBIDDEN, &[], None),
                LogoutResult::PayloadTooLarge => response(StatusCode::PAYLOAD_TOO_LARGE, &[], None),
            };
        }
        let Ok(headers) = request
            .headers()
            .get_all(header::COOKIE)
            .iter()
            .map(HeaderValue::to_str)
            .collect::<Result<Vec<_>, _>>()
        else {
            *code = Some("InvalidState");
            return response(StatusCode::FORBIDDEN, &[], None);
        };
        let cookies: Vec<_> = headers
            .into_iter()
            .flat_map(|v| v.split(';'))
            .filter_map(|v| v.trim().strip_prefix(&format!("{}=", self.cookie_name)))
            .collect();
        let callback = match self.client.bind_callback(
            request.uri().query().unwrap_or_default(),
            if cookies.len() == 1 { cookies[0] } else { "" },
        ) {
            Ok(callback) => callback,
            Err(error) => {
                *code = Some(error.code());
                return response(StatusCode::FORBIDDEN, &[], None);
            }
        };
        let Ok(_permit) = self.limit.try_acquire() else {
            *code = Some("Busy");
            return response(StatusCode::SERVICE_UNAVAILABLE, &[], None);
        };
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let logout = || {
            response(
                StatusCode::SEE_OTHER,
                &[self.client.clear_cookie()],
                Some(&self.client.logout_url()),
            )
        };
        let Some(flow) = self.host.take(callback.storage_key(), now).await? else {
            *code = Some("ExpiredOrUsedFlow");
            return logout();
        };
        let identity = match self.client.complete_login(callback, &flow.record).await {
            Ok(identity) => identity,
            Err(error) => {
                *code = Some(error.code());
                return logout();
            }
        };
        match self
            .host
            .on_authenticated(identity, request, flow.context)
            .await?
        {
            LoginResult::Session(mut cookies) => {
                cookies.insert(0, self.client.clear_cookie());
                response(StatusCode::SEE_OTHER, &cookies, Some("/"))
            }
            LoginResult::IdentityOnly => logout(),
            LoginResult::Denied => {
                *code = Some("AuthorizationDenied");
                logout()
            }
        }
    }
}

fn response(
    status: StatusCode,
    cookies: &[String],
    location: Option<&str>,
) -> Result<Response, HostError> {
    let mut response = status.into_response();
    let headers = response.headers_mut();
    for (key, value) in [
        ("Cache-Control", "no-store"),
        ("Referrer-Policy", "no-referrer"),
        ("X-Content-Type-Options", "nosniff"),
        (
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        ),
    ] {
        headers.insert(key, HeaderValue::from_static(value));
    }
    if let Some(location) = location {
        headers.insert(
            header::LOCATION,
            HeaderValue::from_str(location).map_err(|_| HostError)?,
        );
    }
    for cookie in cookies {
        headers.append(
            header::SET_COOKIE,
            HeaderValue::from_str(cookie).map_err(|_| HostError)?,
        );
    }
    Ok(response)
}
