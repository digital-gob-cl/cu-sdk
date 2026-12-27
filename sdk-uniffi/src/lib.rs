//! Ownership and type conversion only; authentication is implemented by cu-sdk.

use std::sync::{Arc, Mutex};
use zeroize::Zeroizing;

uniffi::setup_scaffolding!();

/// Stable categories for branching; use the exception's code_name when serializing logs.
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

/// Catch SdkError.Refused and inspect code. Field/reason contain no rejected input values.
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

/// Personal data from authenticated backend UserInfo. Do not log it.
#[derive(uniffi::Record)]
pub struct Identity {
    pub run: String,
    pub nombres: Vec<String>,
    pub apellidos: Vec<String>,
}

/// Reuse after construction; construct after worker processes fork. No session management.
#[derive(uniffi::Object)]
pub struct Client(cu_sdk::Client);

#[derive(uniffi::Object)]
pub struct Login(cu_sdk::Login);

#[uniffi::export]
impl Login {
    /// Navigate here only after committing server_record to storage.
    pub fn authorization_url(&self) -> String {
        self.0.authorization_url().into()
    }
    /// Complete Set-Cookie header value; never put it in JSON or logs.
    pub fn set_cookie(&self) -> String {
        self.0.set_cookie().into()
    }
    /// SHA-256 state lookup key for the host's pending-flow store.
    pub fn storage_key(&self) -> String {
        self.0.storage_key().into()
    }
    /// Expiry in Unix seconds, not milliseconds.
    pub fn expires_at(&self) -> u64 {
        self.0.expires_at()
    }
    /// Sensitive server-only record. Persist with expiry; never expose it to the browser.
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

#[uniffi::export(async_runtime = "tokio")]
impl Client {
    /// Supply exact registered HTTPS destinations and host-loaded credentials.
    #[uniffi::constructor(default(cookie_name = None, additional_post_logout_uris = None))]
    pub fn new(
        client_id: String,
        client_secret: String,
        redirect_uri: String,
        post_logout_uri: String,
        cookie_name: Option<String>,
        additional_post_logout_uris: Option<Vec<String>>,
    ) -> Result<Arc<Self>, SdkError> {
        let mut config = cu_sdk::Config::new(client_id, redirect_uri, post_logout_uri);
        if let Some(uris) = additional_post_logout_uris {
            config.post_logout_uris.extend(uris);
        }
        if let Some(name) = cookie_name {
            config.cookie_name = name;
        }
        Ok(Arc::new(Self(cu_sdk::Client::new(config, client_secret)?)))
    }

    /// Generate state/PKCE. Commit the record before sending its cookie and redirect.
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

    /// Call only after committed atomic flow consumption. Single-use; never retry an exchange.
    pub async fn complete_login(
        &self,
        callback: Arc<Callback>,
        server_record: String,
    ) -> Result<Identity, SdkError> {
        let record = Zeroizing::new(server_record);
        let identity = self.0.complete_login(callback.take()?, &record).await?;
        Ok(Identity {
            run: identity.run.into(),
            nombres: identity.nombres,
            apellidos: identity.apellidos,
        })
    }

    /// Browser navigation URL; invalidate the application's session before redirecting here.
    pub fn logout_url(&self) -> String {
        self.0.logout_url()
    }
    /// Exact allowlisted destination selected by host policy, never a browser-supplied URL.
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
    #[uniffi::constructor(default(additional_post_logout_uris = None))]
    pub fn for_testing(
        client_id: String,
        secret: String,
        redirect_uri: String,
        post_logout_uri: String,
        origin: String,
        time: Option<u64>,
        additional_post_logout_uris: Option<Vec<String>>,
    ) -> Result<Arc<Self>, SdkError> {
        let mut config = cu_sdk::Config::new(client_id, redirect_uri, post_logout_uri);
        if let Some(uris) = additional_post_logout_uris {
            config.post_logout_uris.extend(uris);
        }
        Ok(Arc::new(Self(cu_sdk::Client::for_testing(
            config, secret, origin, time,
        )?)))
    }
}

/// Read a cookie from a raw Cookie header by its exact name. None unless it appears once.
#[uniffi::export]
pub fn read_cookie(cookie_header: Vec<u8>, name: String) -> Option<String> {
    cu_sdk::read_cookie([cookie_header.as_slice()], &name).map(str::to_owned)
}

#[uniffi::export]
/// Validate and normalize a RUN; this does not authenticate the person.
pub fn validate_run(value: String) -> Result<String, SdkError> {
    Ok(cu_sdk::Run::parse(&value)?.into())
}
