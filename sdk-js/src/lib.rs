//! Node-API ownership and conversions; no authentication logic lives here.

use napi::{
    Env, JsError, JsValue,
    bindgen_prelude::{JsObjectValue, PromiseRaw, Unknown},
};
use napi_derive::napi;
use std::sync::{Arc, Mutex};
use zeroize::Zeroizing;

type Result<T> = napi::Result<T>;

/// Stable error categories. Never branch on human-readable messages.
#[napi(string_enum)]
pub enum ErrorCode {
    InvalidConfiguration,
    EntropyUnavailable,
    InvalidState,
    InvalidCallback,
    ExpiredOrUsedFlow,
    InvalidStoredLogin,
    AccessDenied,
    ProviderRejected,
    ProviderUnavailable,
    CodeRejected,
    InvalidClient,
    InvalidResponse,
    InvalidIdentity,
}

/// An Error recognized by isSdkError. Configuration details never contain input values.
#[napi(object)]
pub struct SdkError {
    pub code: ErrorCode,
    pub message: String,
    #[napi(ts_type = "string | null")]
    pub field: Option<String>,
    #[napi(ts_type = "string | null")]
    pub reason: Option<String>,
}

/// Narrow an unknown caught value to the SDK's documented error shape.
#[napi(ts_return_type = "value is SdkError")]
pub fn is_sdk_error(value: Unknown) -> bool {
    value.is_error().unwrap_or(false)
        && value.coerce_to_object().is_ok_and(|object| {
            object
                .get_named_property::<String>("name")
                .is_ok_and(|name| name == "SdkError")
                && object.get_named_property::<ErrorCode>("code").is_ok()
                && object.get_named_property::<Option<String>>("field").is_ok()
                && object
                    .get_named_property::<Option<String>>("reason")
                    .is_ok()
        })
}

fn error(env: &Env, value: cu_sdk::Error) -> napi::Error {
    let result = (|| {
        let exception =
            JsError::from(napi::Error::new(value.code(), value.to_string())).into_unknown(*env);
        let mut object = exception.coerce_to_object()?;
        object.set_named_property("name", "SdkError")?;
        object.set_named_property("field", value.field())?;
        object.set_named_property("reason", value.reason())?;
        Ok::<_, napi::Error>(exception)
    })();
    match result {
        Ok(exception) => napi::Error::from(exception),
        Err(error) => error,
    }
}

/// Immutable server-side integration settings. Supply secrets from your host's secret store.
#[napi(object)]
pub struct ClientOptions {
    pub client_id: String,
    pub client_secret: String,
    /// Exact registered HTTPS callback, without userinfo, query or fragment.
    pub redirect_uri: String,
    /// Registered HTTPS logout destination on the callback's origin.
    pub post_logout_uri: String,
    /// Additional exact logout destinations; at most eight including postLogoutUri.
    pub additional_post_logout_uris: Option<Vec<String>>,
    /// Defaults to __Host-cu_state; must retain the __Host- prefix.
    pub cookie_name: Option<String>,
}

impl ClientOptions {
    fn into_parts(self) -> (cu_sdk::Config, String) {
        let mut config =
            cu_sdk::Config::new(self.client_id, self.redirect_uri, self.post_logout_uri);
        if let Some(uris) = self.additional_post_logout_uris {
            config.post_logout_uris.extend(uris);
        }
        if let Some(name) = self.cookie_name {
            config.cookie_name = name;
        }
        (config, self.client_secret)
    }
}

/// Personal data from authenticated backend UserInfo. Do not log it.
#[napi(object)]
pub struct Identity {
    pub run: String,
    pub nombres: Vec<String>,
    pub apellidos: Vec<String>,
}

#[napi]
pub struct Login(cu_sdk::Login);

#[napi]
impl Login {
    /// Navigate the browser here only after committing serverRecord to storage.
    #[napi]
    pub fn authorization_url(&self) -> String {
        self.0.authorization_url().into()
    }
    /// Complete Set-Cookie header value; never put it in a JSON response or log.
    #[napi]
    pub fn set_cookie(&self) -> String {
        self.0.set_cookie().into()
    }
    /// SHA-256 state lookup key for the host's pending-flow store.
    #[napi]
    pub fn storage_key(&self) -> String {
        self.0.storage_key().into()
    }
    /// Expiry in Unix seconds, not milliseconds.
    #[napi]
    pub fn expires_at(&self) -> f64 {
        self.0.expires_at() as f64
    }
    /// Sensitive server-only record. Commit it with expiry; never expose it to the browser.
    #[napi]
    pub fn server_record(&self) -> String {
        self.0.server_record().into()
    }
}

#[napi]
pub struct Callback(Mutex<Option<cu_sdk::Callback>>);

impl Callback {
    fn take(&self) -> std::result::Result<cu_sdk::Callback, cu_sdk::Error> {
        self.0
            .lock()
            .map_err(|_| cu_sdk::Error::ExpiredOrUsedFlow)?
            .take()
            .ok_or(cu_sdk::Error::ExpiredOrUsedFlow)
    }
}

#[napi]
impl Callback {
    #[napi]
    pub fn storage_key(&self, env: &Env) -> Result<String> {
        self.0
            .lock()
            .map_err(|_| error(env, cu_sdk::Error::ExpiredOrUsedFlow))?
            .as_ref()
            .map(|callback| callback.storage_key().into())
            .ok_or_else(|| error(env, cu_sdk::Error::ExpiredOrUsedFlow))
    }
}

/// Reuse one client per integration. No environment loading, session storage or global logger.
#[napi]
pub struct Client(Arc<cu_sdk::Client>);

#[napi]
impl Client {
    #[napi(constructor)]
    pub fn new(env: &Env, options: ClientOptions) -> Result<Self> {
        let (config, secret) = options.into_parts();
        cu_sdk::Client::new(config, secret)
            .map(|client| Self(Arc::new(client)))
            .map_err(|value| error(env, value))
    }

    /// Generate a fresh state/PKCE flow. Persist it before sending its cookie and redirect.
    #[napi]
    pub fn begin_login(&self, env: &Env) -> Result<Login> {
        self.0
            .begin_login()
            .map(Login)
            .map_err(|value| error(env, value))
    }

    /// Validate the raw query and Cookie header before accessing storage. Makes no network call.
    #[napi]
    pub fn bind_callback_from_cookies(
        &self,
        env: &Env,
        query: String,
        cookie_header: Option<String>,
    ) -> Result<Callback> {
        self.0
            .bind_callback_from_cookies(&query, cookie_header.as_deref().map(str::as_bytes))
            .map(|callback| Callback(Mutex::new(Some(callback))))
            .map_err(|value| error(env, value))
    }

    /// Call only after committed atomic flow consumption. Single-use; never retry a code exchange.
    #[napi]
    pub fn complete_login<'env>(
        &self,
        env: &'env napi::Env,
        callback: &Callback,
        server_record: String,
    ) -> napi::Result<PromiseRaw<'env, Identity>> {
        let record = Zeroizing::new(server_record);
        let client = Arc::clone(&self.0);
        let callback = callback.take();
        // Resolve on the JS thread so synchronous and asynchronous errors retain the same code.
        env.spawn_future_with_callback(
            async move {
                Ok(match callback {
                    Ok(callback) => client.complete_login(callback, &record).await,
                    Err(error) => Err(error),
                })
            },
            |env, result| {
                result
                    .map(|identity| Identity {
                        run: identity.run.into(),
                        nombres: identity.nombres,
                        apellidos: identity.apellidos,
                    })
                    .map_err(|value| error(env, value))
            },
        )
    }

    /// Browser navigation URL. Invalidate the application's session before redirecting here.
    #[napi]
    pub fn logout_url(&self) -> String {
        self.0.logout_url()
    }
    /// Exact allowlisted destination selected by host policy, never a browser-supplied URL.
    #[napi]
    pub fn logout_url_to(&self, env: &Env, destination: String) -> Result<String> {
        self.0
            .logout_url_to(&destination)
            .map_err(|value| error(env, value))
    }
    #[napi]
    pub fn clear_cookie(&self) -> String {
        self.0.clear_cookie()
    }
}

#[cfg(cu_test)]
#[napi]
impl Client {
    #[napi(factory)]
    pub fn for_testing(
        env: &Env,
        options: ClientOptions,
        origin: String,
        time: Option<u32>,
    ) -> Result<Self> {
        let (config, secret) = options.into_parts();
        cu_sdk::Client::for_testing(config, secret, origin, time.map(u64::from))
            .map(|client| Self(Arc::new(client)))
            .map_err(|value| error(env, value))
    }
}

/// Read a cookie from a raw Cookie header by its exact name. Null unless it appears once.
#[napi]
pub fn read_cookie(cookie_header: Option<String>, name: String) -> Option<String> {
    cu_sdk::read_cookie(cookie_header.as_deref().map(str::as_bytes), &name).map(str::to_owned)
}

/// Validate and normalize a RUN; this does not authenticate the person.
#[napi]
pub fn validate_run(env: &Env, value: String) -> Result<String> {
    cu_sdk::Run::parse(&value)
        .map(String::from)
        .map_err(|value| error(env, value))
}
