//! Ownership and type conversion only; authentication is implemented by cu-sdk.

use std::sync::{Arc, LazyLock, Mutex};
use std::time::Duration;
use tokio::runtime::{Builder, Runtime};
use zeroize::Zeroizing;

uniffi::setup_scaffolding!();

/// Error codes. Use the exception's code_name in logs.
#[derive(Debug, uniffi::Enum)]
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

/// Catch SdkError.Refused and check its code. It never contains the rejected value.
#[derive(Debug, thiserror::Error, uniffi::Error)]
pub enum SdkError {
    #[error("{code_name}")]
    Refused {
        code: ErrorCode,
        code_name: String,
        field: Option<String>,
        reason: Option<String>,
    },
}

impl From<cu_sdk::Error> for SdkError {
    fn from(error: cu_sdk::Error) -> Self {
        use cu_sdk::Error;
        let code = match error {
            Error::InvalidConfiguration { .. } => ErrorCode::InvalidConfiguration,
            Error::EntropyUnavailable => ErrorCode::EntropyUnavailable,
            Error::InvalidState => ErrorCode::InvalidState,
            Error::InvalidCallback => ErrorCode::InvalidCallback,
            Error::ExpiredOrUsedFlow => ErrorCode::ExpiredOrUsedFlow,
            Error::InvalidStoredLogin => ErrorCode::InvalidStoredLogin,
            Error::AccessDenied => ErrorCode::AccessDenied,
            Error::ProviderRejected => ErrorCode::ProviderRejected,
            Error::ProviderUnavailable => ErrorCode::ProviderUnavailable,
            Error::CodeRejected => ErrorCode::CodeRejected,
            Error::InvalidClient => ErrorCode::InvalidClient,
            Error::InvalidResponse => ErrorCode::InvalidResponse,
            Error::InvalidIdentity => ErrorCode::InvalidIdentity,
        };
        Self::Refused {
            code,
            code_name: error.code().to_owned(),
            field: error.field().map(str::to_owned),
            reason: error.reason().map(str::to_owned),
        }
    }
}

/// Personal data from ClaveÚnica. Do not log it.
#[derive(uniffi::Record)]
pub struct Identity {
    pub run: String,
    pub nombres: Vec<String>,
    pub apellidos: Vec<String>,
    #[uniffi(default = false)]
    pub password_update_required: bool,
}

/// Create one client after worker processes fork, then reuse it.
#[derive(uniffi::Object)]
pub struct Client(cu_sdk::Client);

#[derive(uniffi::Object)]
pub struct Login(cu_sdk::Login);

#[uniffi::export]
impl Login {
    /// Redirect here only after committing server_record.
    pub fn authorization_url(&self) -> String {
        self.0.authorization_url().into()
    }
    /// Complete Set-Cookie value. Keep it out of JSON and logs.
    pub fn set_cookie(&self) -> String {
        self.0.set_cookie().into()
    }
    /// Key for the stored flow.
    pub fn storage_key(&self) -> String {
        self.0.storage_key().into()
    }
    /// Expiry in Unix seconds.
    pub fn expires_at(&self) -> u64 {
        self.0.expires_at()
    }
    /// Secret record. Store it on the server with its expiry.
    pub fn server_record(&self) -> String {
        self.0.server_record().into()
    }
}

#[derive(uniffi::Object)]
pub struct Callback(Mutex<Option<cu_sdk::Callback>>);

impl Callback {
    fn take(&self) -> Result<cu_sdk::Callback, SdkError> {
        self.0
            .lock()
            .map_err(|_| cu_sdk::Error::ExpiredOrUsedFlow)?
            .take()
            .ok_or_else(|| cu_sdk::Error::ExpiredOrUsedFlow.into())
    }
}

#[uniffi::export]
impl Callback {
    pub fn storage_key(&self) -> Result<String, SdkError> {
        self.0
            .lock()
            .map_err(|_| cu_sdk::Error::ExpiredOrUsedFlow)?
            .as_ref()
            .map(|callback| callback.storage_key().into())
            .ok_or_else(|| cu_sdk::Error::ExpiredOrUsedFlow.into())
    }
}

fn client_builder(
    mut config: cu_sdk::Config,
    secret: String,
    additional_post_logout_uris: Option<Vec<String>>,
    provider_origin: Option<String>,
    flow_lifetime_seconds: Option<u64>,
    provider_timeout_seconds: Option<u64>,
) -> cu_sdk::ClientBuilder {
    if let Some(uris) = additional_post_logout_uris {
        config.post_logout_uris.extend(uris);
    }
    let mut builder = cu_sdk::Client::builder(config, secret);
    if let Some(origin) = provider_origin {
        builder = builder.provider_origin(origin);
    }
    if let Some(seconds) = flow_lifetime_seconds {
        builder = builder.flow_lifetime(Duration::from_secs(seconds));
    }
    if let Some(seconds) = provider_timeout_seconds {
        builder = builder.provider_timeout(Duration::from_secs(seconds));
    }
    builder
}

#[uniffi::export(async_runtime = "tokio")]
impl Client {
    /// Use the exact HTTPS addresses registered with ClaveÚnica.
    #[uniffi::constructor(default(cookie_name = None, additional_post_logout_uris = None, provider_origin = None, flow_lifetime_seconds = None, provider_timeout_seconds = None))]
    #[allow(
        clippy::too_many_arguments,
        reason = "Preserve Python's existing positional arguments and optional keywords"
    )]
    pub fn new(
        client_id: String,
        client_secret: String,
        redirect_uri: String,
        post_logout_uri: String,
        cookie_name: Option<String>,
        additional_post_logout_uris: Option<Vec<String>>,
        provider_origin: Option<String>,
        flow_lifetime_seconds: Option<u64>,
        provider_timeout_seconds: Option<u64>,
    ) -> Result<Arc<Self>, SdkError> {
        let mut config = cu_sdk::Config::new(client_id, redirect_uri, post_logout_uri);
        if let Some(name) = cookie_name {
            config.cookie_name = name;
        }
        let builder = client_builder(
            config,
            client_secret,
            additional_post_logout_uris,
            provider_origin,
            flow_lifetime_seconds,
            provider_timeout_seconds,
        );
        Ok(Arc::new(Self(builder.build()?)))
    }

    /// Start a login. Commit the record before sending its cookie and redirect.
    pub fn begin_login(&self) -> Result<Arc<Login>, SdkError> {
        Ok(Arc::new(Login(self.0.begin_login()?)))
    }

    /// Validate the raw query and Cookie header before accessing storage. Makes no network call.
    /// Join repeated headers with b"; ".
    pub fn bind_callback_from_cookies(
        &self,
        query: String,
        cookie_header: Vec<u8>,
    ) -> Result<Arc<Callback>, SdkError> {
        Ok(Arc::new(Callback(Mutex::new(Some(
            self.0
                .bind_callback_from_cookies(&query, [cookie_header.as_slice()])?,
        )))))
    }

    /// Call only after atomically deleting the stored flow and committing. Never retry it.
    pub async fn complete_login(
        &self,
        callback: Arc<Callback>,
        server_record: String,
    ) -> Result<Identity, SdkError> {
        let record = Zeroizing::new(server_record);
        let result = self
            .0
            .complete_login_with_details(callback.take()?, &record)
            .await?;
        Ok(Identity {
            run: result.identity.run.into(),
            nombres: result.identity.nombres,
            apellidos: result.identity.apellidos,
            password_update_required: result.password_update_required,
        })
    }

    /// Blocking equivalent of `complete_login` for synchronous workers. Use only after fork.
    pub fn complete_login_sync(
        &self,
        callback: Arc<Callback>,
        server_record: String,
    ) -> Result<Identity, SdkError> {
        static RUNTIME: LazyLock<std::io::Result<Runtime>> = LazyLock::new(|| {
            Builder::new_multi_thread()
                .worker_threads(1)
                .enable_all()
                .build()
        });
        let runtime = RUNTIME
            .as_ref()
            .map_err(|_| cu_sdk::Error::ProviderUnavailable)?;
        runtime.block_on(self.complete_login(callback, server_record))
    }

    /// Logout URL for the browser. End the application's session first.
    pub fn logout_url(&self) -> String {
        self.0.logout_url()
    }
    /// Logout URL with another configured destination. Never pass browser input.
    pub fn logout_url_to(&self, destination: String) -> Result<String, SdkError> {
        Ok(self.0.logout_url_to(&destination)?)
    }
    pub fn clear_cookie(&self) -> String {
        self.0.clear_cookie()
    }
}

#[cfg(cu_test)]
#[uniffi::export]
impl Client {
    #[uniffi::constructor(default(additional_post_logout_uris = None, provider_origin = None, flow_lifetime_seconds = None, provider_timeout_seconds = None))]
    #[allow(
        clippy::too_many_arguments,
        reason = "Mirror the public constructor plus the test clock and transport"
    )]
    pub fn for_testing(
        client_id: String,
        secret: String,
        redirect_uri: String,
        post_logout_uri: String,
        origin: String,
        time: Option<u64>,
        additional_post_logout_uris: Option<Vec<String>>,
        provider_origin: Option<String>,
        flow_lifetime_seconds: Option<u64>,
        provider_timeout_seconds: Option<u64>,
    ) -> Result<Arc<Self>, SdkError> {
        let builder = client_builder(
            cu_sdk::Config::new(client_id, redirect_uri, post_logout_uri),
            secret,
            additional_post_logout_uris,
            provider_origin,
            flow_lifetime_seconds,
            provider_timeout_seconds,
        );
        Ok(Arc::new(Self(builder.build_for_testing(origin, time)?)))
    }
}

/// Read a cookie from a raw Cookie header by its exact name. None unless it appears once.
#[uniffi::export]
pub fn read_cookie(cookie_header: Vec<u8>, name: String) -> Option<String> {
    cu_sdk::read_cookie([cookie_header.as_slice()], &name).map(str::to_owned)
}

#[uniffi::export]
/// Validate and normalize a RUN. This does not authenticate the person.
pub fn validate_run(value: String) -> Result<String, SdkError> {
    Ok(cu_sdk::Run::parse(&value)?.into())
}

/// Only for claveunica-asgi. The package renames it to _embedded_login.
#[uniffi::export]
pub fn embedded_login(
    site: Option<String>,
    mode: Option<String>,
    destination: Option<String>,
) -> bool {
    cu_sdk::embedded_login(site.as_deref(), mode.as_deref(), destination.as_deref())
}
