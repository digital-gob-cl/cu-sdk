//! Node-API ownership and conversions; no authentication logic lives here.
//! Functions with typed arguments use `strict`, and `text` checks the fields of `ClientOptions`,
//! so type errors name types and never values.

use napi::{
    Env, JsError, JsValue, Status, ValueType,
    bindgen_prelude::{JsObjectValue, PromiseRaw, Unknown},
};
use napi_derive::napi;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use zeroize::Zeroizing;

type Result<T> = napi::Result<T>;

/// Error codes. Branch on these, not on messages.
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

/// An Error that isSdkError recognizes. It never contains the rejected value.
#[napi(object)]
pub struct SdkError {
    pub code: ErrorCode,
    pub message: String,
    #[napi(ts_type = "string | null")]
    pub field: Option<String>,
    #[napi(ts_type = "string | null")]
    pub reason: Option<String>,
}

/// Check whether a caught value is an SDK error.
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

/// Integration settings. Load the secret from your secret store.
#[napi(object)]
pub struct ClientOptions<'env> {
    #[napi(ts_type = "string")]
    pub client_id: Unknown<'env>,
    #[napi(ts_type = "string")]
    pub client_secret: Unknown<'env>,
    /// Exact registered HTTPS callback, without userinfo, query or fragment.
    #[napi(ts_type = "string")]
    pub redirect_uri: Unknown<'env>,
    /// Registered HTTPS logout destination on the callback's origin.
    #[napi(ts_type = "string")]
    pub post_logout_uri: Unknown<'env>,
    /// More exact logout destinations, at most eight with postLogoutUri.
    #[napi(ts_type = "Array<string>")]
    pub additional_post_logout_uris: Option<Vec<Unknown<'env>>>,
    /// Defaults to __Host-cu_state. Must keep the __Host- prefix.
    #[napi(ts_type = "string")]
    pub cookie_name: Option<Unknown<'env>>,
    #[napi(ts_type = "string")]
    pub provider_origin: Option<Unknown<'env>>,
    #[napi(ts_type = "number")]
    pub flow_lifetime_seconds: Option<Unknown<'env>>,
    #[napi(ts_type = "number")]
    pub provider_timeout_seconds: Option<Unknown<'env>>,
}

/// NAPI-RS conversion errors quote the rejected value, which may be the client secret.
fn text(field: &str, value: Unknown) -> Result<String> {
    let kind = value.get_type()?;
    if kind != ValueType::String {
        return Err(napi::Error::new(
            Status::InvalidArg,
            format!("{field} must be a string, received {kind}"),
        ));
    }
    value.coerce_to_string()?.into_utf8()?.into_owned()
}

fn seconds(field: &str, value: Unknown) -> Result<Duration> {
    if value.get_type()? == ValueType::Number {
        let number = value.coerce_to_number()?.get_double()?;
        if number >= 0.0 && number.fract() == 0.0 && number <= u32::MAX as f64 {
            return Ok(Duration::from_secs(number as u64));
        }
    }
    Err(napi::Error::new(
        Status::InvalidArg,
        format!("{field} must be an unsigned integer"),
    ))
}

impl ClientOptions<'_> {
    fn into_builder(self) -> Result<cu_sdk::ClientBuilder> {
        let mut config = cu_sdk::Config::new(
            text("clientId", self.client_id)?,
            text("redirectUri", self.redirect_uri)?,
            text("postLogoutUri", self.post_logout_uri)?,
        );
        for uri in self.additional_post_logout_uris.unwrap_or_default() {
            config
                .post_logout_uris
                .push(text("additionalPostLogoutUris", uri)?);
        }
        if let Some(name) = self.cookie_name {
            config.cookie_name = text("cookieName", name)?;
        }
        let mut builder =
            cu_sdk::Client::builder(config, text("clientSecret", self.client_secret)?);
        if let Some(origin) = self.provider_origin {
            builder = builder.provider_origin(text("providerOrigin", origin)?);
        }
        if let Some(value) = self.flow_lifetime_seconds {
            builder = builder.flow_lifetime(seconds("flowLifetimeSeconds", value)?);
        }
        if let Some(value) = self.provider_timeout_seconds {
            builder = builder.provider_timeout(seconds("providerTimeoutSeconds", value)?);
        }
        Ok(builder)
    }
}

/// Personal data from ClaveÚnica. Do not log it.
#[napi(object)]
pub struct Identity {
    pub run: String,
    pub nombres: Vec<String>,
    pub apellidos: Vec<String>,
    /// Optional for existing TypeScript literals. The SDK always returns a boolean.
    pub password_update_required: Option<bool>,
}

#[napi]
pub struct Login(cu_sdk::Login);

#[napi]
impl Login {
    /// Redirect here only after committing serverRecord.
    #[napi]
    pub fn authorization_url(&self) -> String {
        self.0.authorization_url().into()
    }
    /// Complete Set-Cookie value. Keep it out of JSON and logs.
    #[napi]
    pub fn set_cookie(&self) -> String {
        self.0.set_cookie().into()
    }
    /// Key for the stored flow.
    #[napi]
    pub fn storage_key(&self) -> String {
        self.0.storage_key().into()
    }
    /// Expiry in Unix seconds, not milliseconds.
    #[napi]
    pub fn expires_at(&self) -> f64 {
        self.0.expires_at() as f64
    }
    /// Secret record. Store it on the server with its expiry.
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

/// Create one client per integration and reuse it.
#[napi]
pub struct Client(Arc<cu_sdk::Client>);

#[napi]
impl Client {
    #[napi(constructor)]
    pub fn new(env: &Env, options: ClientOptions) -> Result<Self> {
        options
            .into_builder()?
            .build()
            .map(|client| Self(Arc::new(client)))
            .map_err(|value| error(env, value))
    }

    /// Start a login. Commit the record before sending its cookie and redirect.
    #[napi]
    pub fn begin_login(&self, env: &Env) -> Result<Login> {
        self.0
            .begin_login()
            .map(Login)
            .map_err(|value| error(env, value))
    }

    /// Validate the raw query and Cookie header before accessing storage. Makes no network call.
    #[napi(strict)]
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

    /// Call only after atomically deleting the stored flow and committing. Never retry it.
    #[napi(strict)]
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
                    Ok(callback) => client.complete_login_with_details(callback, &record).await,
                    Err(error) => Err(error),
                })
            },
            |env, result| {
                result
                    .map(|login| Identity {
                        run: login.identity.run.into(),
                        nombres: login.identity.nombres,
                        apellidos: login.identity.apellidos,
                        password_update_required: Some(login.password_update_required),
                    })
                    .map_err(|value| error(env, value))
            },
        )
    }

    /// Logout URL for the browser. End the application's session first.
    #[napi]
    pub fn logout_url(&self) -> String {
        self.0.logout_url()
    }
    /// Logout URL with another configured destination. Never pass browser input.
    #[napi(strict)]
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
        options
            .into_builder()?
            .build_for_testing(origin, time.map(u64::from))
            .map(|client| Self(Arc::new(client)))
            .map_err(|value| error(env, value))
    }
}

/// Read a cookie from a raw Cookie header by its exact name. Null unless it appears once.
#[napi(strict)]
pub fn read_cookie(cookie_header: Option<String>, name: String) -> Option<String> {
    cu_sdk::read_cookie(cookie_header.as_deref().map(str::as_bytes), &name).map(str::to_owned)
}

/// Validate and normalize a RUN. This does not authenticate the person.
#[napi(strict)]
pub fn validate_run(env: &Env, value: String) -> Result<String> {
    cu_sdk::Run::parse(&value)
        .map(String::from)
        .map_err(|value| error(env, value))
}

/// Only for fetch.ts. index.js does not export it.
#[napi(strict, skip_typescript)]
pub fn embedded_login(
    site: Option<String>,
    mode: Option<String>,
    destination: Option<String>,
) -> bool {
    cu_sdk::embedded_login(site.as_deref(), mode.as_deref(), destination.as_deref())
}
