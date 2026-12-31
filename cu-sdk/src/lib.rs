//! Server-side ClaveÚnica login. Delete each stored flow and commit before completing it.

#![forbid(unsafe_code)]

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
pub use cu_common::{Error, Identity, LoginDetails, Run};
use rand::{TryRngCore, rngs::OsRng};
use secrecy::{ExposeSecret, SecretString};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fmt,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use subtle::ConstantTimeEq;
use url::Url;
use zeroize::{Zeroize, ZeroizeOnDrop, Zeroizing};

pub const PROVIDER: &str = "https://accounts.claveunica.gob.cl";
pub const FLOW_LIFETIME_SECONDS: u64 = 600;
const FLOW_LIFETIMES: std::ops::RangeInclusive<u64> = FLOW_LIFETIME_SECONDS..=1800;
/// Default and maximum time for each token or UserInfo request.
pub const PROVIDER_REQUEST_TIMEOUT: Duration = Duration::from_secs(10);
/// Time limit for all requests in [`Client::complete_login`].
pub const LOGIN_COMPLETION_TIMEOUT: Duration = Duration::from_secs(20);
const MAX_RESPONSE: usize = 64 * 1024;
/// The cookie outlives the flow, so a late callback is recognized and can log out of ClaveÚnica.
const FLOW_COOKIE_SECONDS: u64 = 3600;
/// How far ahead the clock of the worker that started a login may run.
const CLOCK_TOLERANCE_SECONDS: u64 = 60;

/// Integration settings, validated by [`Client::new`] or [`ClientBuilder::build`].
#[derive(Clone, Debug)]
pub struct Config {
    pub client_id: String,
    /// Exact registered HTTPS callback, without userinfo, query or fragment.
    pub redirect_uri: String,
    /// One to eight exact HTTPS logout URLs on the callback's origin. The first is the default.
    pub post_logout_uris: Vec<String>,
    /// Unique for each integration on one origin. Must keep the `__Host-` prefix.
    pub cookie_name: String,
}

impl Config {
    /// The cookie name defaults to `__Host-cu_state`.
    pub fn new(client_id: String, redirect_uri: String, post_logout_uri: String) -> Self {
        Self {
            client_id,
            redirect_uri,
            post_logout_uris: vec![post_logout_uri],
            cookie_name: "__Host-cu_state".into(),
        }
    }
}

/// Optional settings for [`Client::builder`].
#[must_use]
pub struct ClientBuilder {
    config: Config,
    secret: SecretString,
    provider_origin: String,
    flow_lifetime: Duration,
    provider_timeout: Duration,
}

/// Holds pooled HTTP connections. Create it after forking, then reuse it.
pub struct Client {
    config: Config,
    secret: SecretString,
    provider_origin: String,
    flow_lifetime_seconds: u64,
    binding: String,
    http: reqwest::Client,
    #[cfg(cu_test)]
    test_now: Option<u64>,
}

/// A started login. Contains secrets.
pub struct Login {
    authorization_url: String,
    set_cookie: String,
    storage_key: String,
    expires_at: u64,
    record: SecretString,
}

impl Login {
    /// Redirect here only after committing the server record.
    pub fn authorization_url(&self) -> &str {
        &self.authorization_url
    }
    /// Complete `Set-Cookie` value. Keep it out of JSON and logs.
    pub fn set_cookie(&self) -> &str {
        &self.set_cookie
    }
    /// Key for the stored flow.
    pub fn storage_key(&self) -> &str {
        &self.storage_key
    }
    /// Expiry in Unix seconds. The record is invalid from this time on.
    pub fn expires_at(&self) -> u64 {
        self.expires_at
    }
    /// Secret record with the PKCE verifier, not encrypted. Keep it in protected server storage.
    pub fn server_record(&self) -> &str {
        self.record.expose_secret()
    }
}

/// A validated callback, usable once. Delete the stored flow before completing it.
pub struct Callback {
    state: SecretString,
    code: Option<SecretString>,
    key: String,
    binding: String,
    denied: bool,
}

impl Callback {
    /// Atomically delete the unexpired record at this key and commit before completing the login.
    pub fn storage_key(&self) -> &str {
        &self.key
    }
}

macro_rules! redact {
    ($($ty:ty),*) => { $(impl fmt::Debug for $ty {
        fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str(concat!(stringify!($ty), "([redacted])"))
        }
    })* };
}
redact!(Client, Login, Callback);

#[derive(Serialize, Deserialize, Zeroize, ZeroizeOnDrop)]
#[serde(deny_unknown_fields)]
struct StoredLogin {
    version: u32,
    state_hash: String,
    verifier: String,
    created_at: u64,
    expires_at: u64,
    binding: String,
}

fn now() -> Result<u64, Error> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|time| time.as_secs())
        .map_err(|_| Error::InvalidStoredLogin)
}

fn digest(value: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(value))
}

fn random() -> Result<String, Error> {
    let mut bytes = Zeroizing::new([0u8; 32]);
    OsRng
        .try_fill_bytes(bytes.as_mut())
        .map_err(|_| Error::EntropyUnavailable)?;
    Ok(URL_SAFE_NO_PAD.encode(bytes.as_ref()))
}

/// Read a cookie from raw `Cookie` headers by its exact name. `None` unless it appears once.
pub fn read_cookie<'a>(headers: impl IntoIterator<Item = &'a [u8]>, name: &str) -> Option<&'a str> {
    let mut found = None;
    for mut pair in headers
        .into_iter()
        .flat_map(|header| header.split(|byte| *byte == b';'))
    {
        while let [b' ' | b'\t', rest @ ..] | [rest @ .., b' ' | b'\t'] = pair {
            pair = rest;
        }
        let Some(value) = pair
            .strip_prefix(name.as_bytes())
            .and_then(|rest| rest.strip_prefix(b"="))
        else {
            continue;
        };
        if found.replace(value).is_some() {
            return None;
        }
    }
    found
        .filter(|value| value.is_ascii())
        .and_then(|value| std::str::from_utf8(value).ok())
}

/// Whether another site loads the login as an image, script or frame, from the request's
/// `Sec-Fetch-Site`, `Sec-Fetch-Mode` and `Sec-Fetch-Dest` headers. Its cookie would replace the
/// one of a login in progress. A service worker sends a real navigation with an empty destination.
#[doc(hidden)]
pub fn embedded_login(site: Option<&str>, mode: Option<&str>, destination: Option<&str>) -> bool {
    matches!(site, Some("cross-site" | "same-site"))
        && (mode != Some("navigate")
            || matches!(destination, Some("iframe" | "frame" | "embed" | "object")))
}

fn state_valid(value: &str) -> bool {
    value.len() == 43
        && URL_SAFE_NO_PAD
            .decode(value)
            .is_ok_and(|bytes| bytes.len() == 32)
}

fn checked_url(value: &str, field: &'static str, test: bool) -> Result<Url, Error> {
    let invalid = |reason| Error::InvalidConfiguration { field, reason };
    if value.is_empty() {
        return Err(invalid("Required"));
    }
    let url = Url::parse(value).map_err(|_| invalid("InvalidUrl"))?;
    let loopback = url.host_str().is_some_and(|host| {
        host.trim_end_matches('.') == "localhost"
            || host.trim_end_matches('.').ends_with(".localhost")
            || host
                .trim_matches(['[', ']'])
                .parse::<std::net::IpAddr>()
                .map(|ip| ip.to_canonical())
                .is_ok_and(|ip| ip.is_loopback() || ip.is_unspecified())
    });
    if url.host().is_none() {
        return Err(invalid("InvalidUrl"));
    }
    if !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(invalid("ForbiddenUrlComponent"));
    }
    if url.as_str() != value {
        return Err(invalid("NonCanonicalUrl"));
    }
    if !(url.scheme() == "https" && !loopback || test && loopback && url.scheme() == "http") {
        return Err(invalid(if loopback {
            "LoopbackNotAllowed"
        } else {
            "HttpsRequired"
        }));
    }
    Ok(url)
}

impl Client {
    pub fn new(config: Config, client_secret: String) -> Result<Self, Error> {
        Self::builder(config, client_secret).build()
    }

    pub fn builder(config: Config, client_secret: String) -> ClientBuilder {
        ClientBuilder {
            config,
            secret: SecretString::new(client_secret),
            provider_origin: PROVIDER.into(),
            flow_lifetime: Duration::from_secs(FLOW_LIFETIME_SECONDS),
            provider_timeout: PROVIDER_REQUEST_TIMEOUT,
        }
    }

    #[cfg(cu_test)]
    pub fn for_testing(
        config: Config,
        client_secret: String,
        origin: String,
        time: Option<u64>,
    ) -> Result<Self, Error> {
        Self::builder(config, client_secret).build_for_testing(origin, time)
    }
}

impl ClientBuilder {
    /// Trusted HTTPS origin without a trailing slash. Defaults to [`PROVIDER`].
    pub fn provider_origin(mut self, origin: impl Into<String>) -> Self {
        self.provider_origin = origin.into();
        self
    }

    /// Lifetime for new logins (600 to 1800 whole seconds). Pending logins keep their deadlines.
    pub fn flow_lifetime(mut self, lifetime: Duration) -> Self {
        self.flow_lifetime = lifetime;
        self
    }

    /// Per-request timeout for token and UserInfo calls (1 to 10 whole seconds).
    pub fn provider_timeout(mut self, timeout: Duration) -> Self {
        self.provider_timeout = timeout;
        self
    }

    pub fn build(self) -> Result<Client, Error> {
        self.build_client(false)
    }

    fn build_client(self, test: bool) -> Result<Client, Error> {
        let Self {
            config,
            secret,
            provider_origin,
            flow_lifetime,
            provider_timeout,
        } = self;
        let redirect = checked_url(&config.redirect_uri, "redirect_uri", test)?;
        if config.post_logout_uris.is_empty() || config.post_logout_uris.len() > 8 {
            return Err(Error::InvalidConfiguration {
                field: "post_logout_uris",
                reason: if config.post_logout_uris.is_empty() {
                    "Required"
                } else {
                    "TooMany"
                },
            });
        }
        for destination in &config.post_logout_uris {
            let logout = checked_url(destination, "post_logout_uris", test)?;
            if redirect.origin() != logout.origin() {
                return Err(Error::InvalidConfiguration {
                    field: "post_logout_uris",
                    reason: "OriginMismatch",
                });
            }
        }
        // A space, a no-break space from a pasted value and an editor's byte order mark.
        let edge = [' ', '\u{a0}', '\u{feff}'];
        for (field, value, limit) in [
            ("client_id", config.client_id.as_str(), 1024),
            ("client_secret", secret.expose_secret().as_str(), 4096),
        ] {
            let reason = if value.is_empty() {
                "Required"
            } else if value.len() > limit {
                "TooLong"
            } else if value.bytes().any(|b| b.is_ascii_control()) {
                "ControlCharacter"
            } else if value.starts_with(edge) || value.ends_with(edge) {
                "SurroundingSpace"
            } else {
                continue;
            };
            return Err(Error::InvalidConfiguration { field, reason });
        }
        if !config.cookie_name.starts_with("__Host-")
            || config.cookie_name == "__Host-"
            || config.cookie_name.len() > 64
            || !config
                .cookie_name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        {
            return Err(Error::InvalidConfiguration {
                field: "cookie_name",
                reason: "InvalidCookieName",
            });
        }
        let origin = checked_url(&format!("{provider_origin}/"), "provider_origin", false)?;
        if origin.path() != "/" || origin.port() == Some(0) {
            return Err(Error::InvalidConfiguration {
                field: "provider_origin",
                reason: "InvalidOrigin",
            });
        }
        if flow_lifetime.subsec_nanos() != 0 || !FLOW_LIFETIMES.contains(&flow_lifetime.as_secs()) {
            return Err(Error::InvalidConfiguration {
                field: "flow_lifetime_seconds",
                reason: "OutOfRange",
            });
        }
        if provider_timeout.subsec_nanos() != 0
            || provider_timeout.is_zero()
            || provider_timeout > PROVIDER_REQUEST_TIMEOUT
        {
            return Err(Error::InvalidConfiguration {
                field: "provider_timeout_seconds",
                reason: "OutOfRange",
            });
        }
        let mut fields = vec![&config.client_id, &config.redirect_uri, &config.cookie_name];
        // Preserve pending production logins from clients that predate custom origins.
        if provider_origin != PROVIDER {
            fields.push(&provider_origin);
        }
        let binding =
            digest(
                &serde_json::to_vec(&fields).map_err(|_| Error::InvalidConfiguration {
                    field: "client",
                    reason: "InitializationFailed",
                })?,
            );
        let http = reqwest::Client::builder()
            // Another crate can enable reqwest's native TLS or system roots, which become defaults.
            .use_rustls_tls()
            .tls_built_in_root_certs(false)
            .tls_built_in_webpki_certs(true)
            .redirect(reqwest::redirect::Policy::none())
            .retry(reqwest::retry::never())
            .https_only(!test)
            .no_proxy()
            .min_tls_version(reqwest::tls::Version::TLS_1_2)
            .connect_timeout(Duration::from_secs(5))
            .timeout(provider_timeout)
            .build()
            .map_err(|_| Error::InvalidConfiguration {
                field: "transport",
                reason: "InitializationFailed",
            })?;
        Ok(Client {
            config,
            secret,
            provider_origin,
            flow_lifetime_seconds: flow_lifetime.as_secs(),
            binding,
            http,
            #[cfg(cu_test)]
            test_now: None,
        })
    }

    /// Only compiled into explicitly instrumented test artifacts, never release packages.
    #[cfg(cu_test)]
    pub fn build_for_testing(self, origin: String, time: Option<u64>) -> Result<Client, Error> {
        let invalid = || Error::InvalidConfiguration {
            field: "test_origin",
            reason: "InvalidTestOrigin",
        };
        let url = Url::parse(&origin).map_err(|_| invalid())?;
        if url.scheme() != "http"
            || url.host_str() != Some("127.0.0.1")
            || url.path() != "/"
            || url.query().is_some()
            || url.fragment().is_some()
            || !url.username().is_empty()
            || url.password().is_some()
        {
            return Err(invalid());
        }
        let mut client = self.build_client(true)?;
        client.provider_origin = url.as_str().trim_end_matches('/').to_owned();
        client.test_now = time;
        Ok(client)
    }
}

impl Client {
    fn clock(&self) -> Result<u64, Error> {
        #[cfg(cu_test)]
        if let Some(time) = self.test_now {
            return Ok(time);
        }
        now()
    }

    fn endpoint(&self, path: &str) -> String {
        format!("{}{path}", self.provider_origin)
    }

    fn record_binding(&self, created_at: u64, expires_at: u64) -> Result<String, Error> {
        let lifetime = expires_at
            .checked_sub(created_at)
            .ok_or(Error::InvalidStoredLogin)?;
        if !FLOW_LIFETIMES.contains(&lifetime) {
            return Err(Error::InvalidStoredLogin);
        }
        // Keep the 0.2.2 binding for its only supported lifetime.
        if lifetime == FLOW_LIFETIME_SECONDS {
            return Ok(self.binding.clone());
        }
        Ok(digest(
            format!("{}:{created_at}:{expires_at}", self.binding).as_bytes(),
        ))
    }

    /// Start a login. Commit the server record before sending the cookie and redirect.
    pub fn begin_login(&self) -> Result<Login, Error> {
        // Only the cookie holds this secret. The URL carries its hash, so reading the URL
        // is not enough to finish the login in another browser.
        let browser_secret = SecretString::new(random()?);
        let state = SecretString::new(digest(browser_secret.expose_secret().as_bytes()));
        let verifier = random()?;
        let created_at = self.clock()?;
        let expires_at = created_at
            .checked_add(self.flow_lifetime_seconds)
            .ok_or(Error::InvalidStoredLogin)?;
        let storage_key = digest(state.expose_secret().as_bytes());
        let mut url = Url::parse(&self.endpoint("/openid/authorize/")).map_err(|_| {
            Error::InvalidConfiguration {
                field: "transport",
                reason: "InitializationFailed",
            }
        })?;
        url.query_pairs_mut().extend_pairs([
            ("client_id", self.config.client_id.as_str()),
            ("response_type", "code"),
            ("scope", "openid run name"),
            ("redirect_uri", &self.config.redirect_uri),
            ("state", state.expose_secret()),
            ("code_challenge", &digest(verifier.as_bytes())),
            ("code_challenge_method", "S256"),
        ]);
        let stored = StoredLogin {
            version: 1,
            state_hash: storage_key.clone(),
            verifier,
            created_at,
            expires_at,
            binding: self.record_binding(created_at, expires_at)?,
        };
        let record = SecretString::new(
            serde_json::to_string(&stored).map_err(|_| Error::InvalidStoredLogin)?,
        );
        Ok(Login {
            authorization_url: url.into(),
            set_cookie: self.cookie(browser_secret.expose_secret(), FLOW_COOKIE_SECONDS),
            storage_key,
            expires_at,
            record,
        })
    }

    fn cookie(&self, value: &str, age: u64) -> String {
        format!(
            "{}={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}",
            self.config.cookie_name
        )
    }

    /// `Set-Cookie` instruction clearing this integration's flow cookie, not a host session.
    pub fn clear_cookie(&self) -> String {
        self.cookie("", 0)
    }

    /// Validate the original query (without `?`) and raw `Cookie` headers before storage access.
    /// Preserves duplicate-parameter detection and makes no network call.
    pub fn bind_callback_from_cookies<'a>(
        &self,
        query: &str,
        cookie_headers: impl IntoIterator<Item = &'a [u8]>,
    ) -> Result<Callback, Error> {
        let browser_secret =
            read_cookie(cookie_headers, &self.config.cookie_name).unwrap_or_default();
        if query.len() > 8192 {
            return Err(Error::InvalidCallback);
        }
        let bytes = query.as_bytes();
        for (i, byte) in bytes.iter().enumerate() {
            if *byte == b'%'
                && (i + 2 >= bytes.len()
                    || !bytes[i + 1].is_ascii_hexdigit()
                    || !bytes[i + 2].is_ascii_hexdigit())
            {
                return Err(Error::InvalidCallback);
            }
        }
        percent_encoding::percent_decode_str(query)
            .decode_utf8()
            .map_err(|_| Error::InvalidCallback)?;
        let (mut state, mut code, mut error) = (None, None, None);
        for (key, value) in url::form_urlencoded::parse(bytes) {
            let field = match key.as_ref() {
                "state" => &mut state,
                "code" => &mut code,
                "error" => &mut error,
                _ => continue,
            };
            if field.replace(value.into_owned()).is_some() {
                return Err(Error::InvalidCallback);
            }
        }
        let state = state.ok_or(Error::InvalidState)?;
        if !state_valid(&state)
            || !state_valid(browser_secret)
            || !bool::from(
                state
                    .as_bytes()
                    .ct_eq(digest(browser_secret.as_bytes()).as_bytes()),
            )
        {
            return Err(Error::InvalidState);
        }
        if error.as_ref().is_some_and(|value| value.is_empty())
            || error.is_none()
                && code
                    .as_ref()
                    .is_none_or(|value| value.is_empty() || value.len() > 4096)
        {
            return Err(Error::InvalidCallback);
        }
        Ok(Callback {
            key: digest(state.as_bytes()),
            state: SecretString::new(state),
            code: code.map(SecretString::new),
            denied: error.is_some(),
            binding: self.binding.clone(),
        })
    }

    /// Call only after atomically deleting the stored flow and committing.
    pub async fn complete_login(
        &self,
        callback: Callback,
        server_record: &str,
    ) -> Result<Identity, Error> {
        Ok(self
            .complete_login_with_details(callback, server_record)
            .await?
            .identity)
    }

    /// Use instead of [`Self::complete_login`] when the host needs account requirements.
    /// Atomically delete the stored flow and commit before calling either method.
    pub async fn complete_login_with_details(
        &self,
        callback: Callback,
        server_record: &str,
    ) -> Result<LoginDetails, Error> {
        if server_record.len() > 4096 {
            return Err(Error::InvalidStoredLogin);
        }
        let record: StoredLogin =
            serde_json::from_str(server_record).map_err(|_| Error::InvalidStoredLogin)?;
        if record.version != 1
            || record.state_hash != callback.key
            || record.binding != self.record_binding(record.created_at, record.expires_at)?
            || callback.binding != self.binding
            || !state_valid(&record.verifier)
            || record.created_at > self.clock()?.saturating_add(CLOCK_TOLERANCE_SECONDS)
        {
            return Err(Error::InvalidStoredLogin);
        }
        if self.clock()? >= record.expires_at {
            return Err(Error::ExpiredOrUsedFlow);
        }
        if callback.denied {
            return Err(Error::AccessDenied);
        }
        tokio::time::timeout(LOGIN_COMPLETION_TIMEOUT, self.exchange(&callback, &record))
            .await
            .map_err(|_| Error::ProviderUnavailable)?
    }

    async fn exchange(
        &self,
        callback: &Callback,
        record: &StoredLogin,
    ) -> Result<LoginDetails, Error> {
        let code = callback.code.as_ref().ok_or(Error::InvalidCallback)?;
        let request = self.http.post(self.endpoint("/openid/token/")).form(&[
            ("client_id", self.config.client_id.as_str()),
            ("client_secret", self.secret.expose_secret()),
            ("redirect_uri", self.config.redirect_uri.as_str()),
            ("grant_type", "authorization_code"),
            ("code", code.expose_secret()),
            ("state", callback.state.expose_secret()),
            ("code_verifier", record.verifier.as_str()),
        ]);
        let (status, body) = self.answer(request).await?;
        if status >= 400 {
            let value: serde_json::Value = serde_json::from_slice(&body).unwrap_or_default();
            return Err(match value["error"].as_str() {
                Some("invalid_grant") => Error::CodeRejected,
                Some("invalid_client") => Error::InvalidClient,
                _ => Error::ProviderRejected,
            });
        }
        #[derive(Deserialize, Zeroize, ZeroizeOnDrop)]
        struct Token {
            access_token: String,
            token_type: String,
        }
        let token: Token = serde_json::from_slice(&body).map_err(|_| Error::InvalidResponse)?;
        if token.access_token.is_empty()
            || !token.access_token.bytes().all(|b| b.is_ascii_graphic())
            || !token.token_type.eq_ignore_ascii_case("bearer")
        {
            return Err(Error::InvalidResponse);
        }
        let (status, body) = self
            .answer(
                self.http
                    .post(self.endpoint("/openid/userinfo/"))
                    .bearer_auth(&token.access_token),
            )
            .await?;
        if status >= 400 {
            return Err(Error::ProviderRejected);
        }
        LoginDetails::from_userinfo(&body)
    }

    /// Returns only 2xx and 4xx answers. An error page of any size means the provider is unavailable.
    async fn answer(
        &self,
        request: reqwest::RequestBuilder,
    ) -> Result<(u16, Zeroizing<Vec<u8>>), Error> {
        let mut response = request
            .send()
            .await
            .map_err(|_| Error::ProviderUnavailable)?;
        let status = response.status().as_u16();
        if !matches!(status, 200..300 | 400..500) {
            return Err(Error::ProviderUnavailable);
        }
        if response
            .content_length()
            .is_some_and(|length| length > MAX_RESPONSE as u64)
        {
            return Err(Error::InvalidResponse);
        }
        let mut body = Zeroizing::new(Vec::new());
        while let Some(chunk) = response
            .chunk()
            .await
            .map_err(|_| Error::ProviderUnavailable)?
        {
            if body.len() + chunk.len() > MAX_RESPONSE {
                return Err(Error::InvalidResponse);
            }
            body.extend_from_slice(&chunk);
        }
        Ok((status, body))
    }

    /// Logout URL for the browser, with the first destination. End the local session first.
    pub fn logout_url(&self) -> String {
        self.logout_url_to(&self.config.post_logout_uris[0])
            .expect("validated default logout destination")
    }

    /// Logout URL with another configured destination. Never pass browser input.
    pub fn logout_url_to(&self, destination: &str) -> Result<String, Error> {
        if !self
            .config
            .post_logout_uris
            .iter()
            .any(|uri| uri == destination)
        {
            return Err(Error::InvalidConfiguration {
                field: "post_logout_uris",
                reason: "UnregisteredDestination",
            });
        }
        let mut url = Url::parse(&self.endpoint("/api/v1/accounts/app/logout"))
            .expect("validated provider URL");
        url.query_pairs_mut().append_pair("redirect", destination);
        Ok(url.into())
    }
}

#[cfg(test)]
mod sandbox {
    use super::*;

    // This boundary intentionally has no public arbitrary-token API.
    #[tokio::test]
    #[ignore = "requires authorized CU_SANDBOX_* configuration and contacts the real provider"]
    async fn userinfo_rejects_unissued_token() {
        fn required(name: &str) -> String {
            std::env::var(name).unwrap_or_else(|_| panic!("{name} is required"))
        }

        let redirect = required("CU_SANDBOX_REDIRECT_URI");
        let client = Client::new(
            Config::new(required("CU_SANDBOX_CLIENT_ID"), redirect.clone(), redirect),
            required("CU_SANDBOX_CLIENT_SECRET"),
        )
        .expect("invalid sandbox configuration");
        let (status, _) = client
            .answer(
                client
                    .http
                    .post(client.endpoint("/openid/userinfo/"))
                    .bearer_auth("a-token-that-was-never-issued"),
            )
            .await
            .expect("sandbox UserInfo request failed");
        assert_eq!(status, 401, "UserInfo must reject an unissued token");
    }
}
