//! Shared ClaveÚnica types: `Run`, `Identity`, `LoginDetails` and `Error`.

#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};
use std::fmt;

/// Error categories. Messages and debug output never contain provider data.
#[derive(Clone, Copy, Debug, PartialEq, Eq, thiserror::Error)]
pub enum Error {
    #[error("invalid integration configuration: {field} ({reason})")]
    InvalidConfiguration {
        field: &'static str,
        reason: &'static str,
    },
    #[error("operating system randomness unavailable")]
    EntropyUnavailable,
    #[error("callback is not bound to this browser")]
    InvalidState,
    #[error("malformed callback")]
    InvalidCallback,
    #[error("expired or already used login flow")]
    ExpiredOrUsedFlow,
    #[error("invalid server-side login record")]
    InvalidStoredLogin,
    #[error("authentication denied")]
    AccessDenied,
    #[error("provider rejected the request")]
    ProviderRejected,
    #[error("provider unavailable or deadline exceeded")]
    ProviderUnavailable,
    #[error("provider rejected the authorization code")]
    CodeRejected,
    #[error("provider rejected the client configuration")]
    InvalidClient,
    #[error("unexpected provider response")]
    InvalidResponse,
    #[error("provider returned an invalid RUN")]
    InvalidIdentity,
}

impl Error {
    /// Stable, language-independent error identifier.
    pub fn code(self) -> &'static str {
        match self {
            Self::InvalidConfiguration { .. } => "InvalidConfiguration",
            Self::EntropyUnavailable => "EntropyUnavailable",
            Self::InvalidState => "InvalidState",
            Self::InvalidCallback => "InvalidCallback",
            Self::ExpiredOrUsedFlow => "ExpiredOrUsedFlow",
            Self::InvalidStoredLogin => "InvalidStoredLogin",
            Self::AccessDenied => "AccessDenied",
            Self::ProviderRejected => "ProviderRejected",
            Self::ProviderUnavailable => "ProviderUnavailable",
            Self::CodeRejected => "CodeRejected",
            Self::InvalidClient => "InvalidClient",
            Self::InvalidResponse => "InvalidResponse",
            Self::InvalidIdentity => "InvalidIdentity",
        }
    }

    /// The SDK's fixed configuration field label, never the rejected value.
    pub fn field(self) -> Option<&'static str> {
        match self {
            Self::InvalidConfiguration { field, .. } => Some(field),
            _ => None,
        }
    }

    /// A fixed reason such as `Required` or `HttpsRequired`, safe to log.
    pub fn reason(self) -> Option<&'static str> {
        match self {
            Self::InvalidConfiguration { reason, .. } => Some(reason),
            _ => None,
        }
    }
}

/// Canonical, checksum-validated RUN of one to eight digits.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub struct Run(String);

impl Run {
    pub fn parse(value: &str) -> Result<Self, Error> {
        if value.len() > 12 {
            return Err(Error::InvalidIdentity);
        }
        let value = value.replace('.', "").to_ascii_uppercase();
        let (number, check) = value.split_once('-').ok_or(Error::InvalidIdentity)?;
        if !(1..=8).contains(&number.len())
            || number.starts_with('0')
            || !number.bytes().all(|b| b.is_ascii_digit())
        {
            return Err(Error::InvalidIdentity);
        }
        let sum: u32 = number
            .bytes()
            .rev()
            .zip((2..=7).cycle())
            .map(|(b, weight)| u32::from(b - b'0') * weight)
            .sum();
        let expected = match 11 - sum % 11 {
            11 => '0',
            10 => 'K',
            value => char::from(b'0' + value as u8),
        };
        if check != expected.to_string() {
            return Err(Error::InvalidIdentity);
        }
        Ok(Self(format!("{number}-{expected}")))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl TryFrom<String> for Run {
    type Error = Error;
    fn try_from(value: String) -> Result<Self, Error> {
        Self::parse(&value)
    }
}
impl From<Run> for String {
    fn from(value: Run) -> Self {
        value.0
    }
}
impl fmt::Display for Run {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}
impl fmt::Debug for Run {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Run([redacted])")
    }
}

/// Personal data returned only after the backend UserInfo exchange.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Identity {
    pub run: Run,
    pub nombres: Vec<String>,
    pub apellidos: Vec<String>,
}

impl fmt::Debug for Identity {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Identity([redacted])")
    }
}

impl Identity {
    /// Parse a UserInfo response. This alone does not authenticate a person.
    pub fn from_userinfo(body: &[u8]) -> Result<Self, Error> {
        Ok(LoginDetails::from_userinfo(body)?.identity)
    }
}

/// Identity and account requirements reported for this login.
#[non_exhaustive]
pub struct LoginDetails {
    pub identity: Identity,
    pub password_update_required: bool,
}

impl fmt::Debug for LoginDetails {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("LoginDetails([redacted])")
    }
}

impl LoginDetails {
    /// Parse UserInfo without authenticating the caller. Only JSON `true` sets the flag.
    pub fn from_userinfo(body: &[u8]) -> Result<Self, Error> {
        if body.len() > 65536 {
            return Err(Error::InvalidResponse);
        }
        let info: serde_json::Value =
            serde_json::from_slice(body).map_err(|_| Error::InvalidResponse)?;
        let rol = &info["RolUnico"];
        if !rol["tipo"]
            .as_str()
            .is_some_and(|value| value.eq_ignore_ascii_case("RUN"))
        {
            return Err(Error::InvalidIdentity);
        }
        let number = match &rol["numero"] {
            serde_json::Value::Number(value) => {
                value.as_u64().ok_or(Error::InvalidIdentity)?.to_string()
            }
            serde_json::Value::String(value) if value.bytes().all(|b| b.is_ascii_digit()) => {
                value.clone()
            }
            _ => return Err(Error::InvalidIdentity),
        };
        let check = rol["DV"].as_str().ok_or(Error::InvalidIdentity)?;
        if check.len() != 1 {
            return Err(Error::InvalidIdentity);
        }
        let run = Run::parse(&format!("{number}-{check}"))?;
        let names = |field: &str| -> Result<Vec<String>, Error> {
            match &info["name"][field] {
                serde_json::Value::Null => Ok(Vec::new()),
                serde_json::Value::Array(values) => values
                    .iter()
                    .map(|value| {
                        value
                            .as_str()
                            .map(str::to_owned)
                            .ok_or(Error::InvalidResponse)
                    })
                    .collect(),
                _ => Err(Error::InvalidResponse),
            }
        };
        Ok(Self {
            identity: Identity {
                run,
                nombres: names("nombres")?,
                apellidos: names("apellidos")?,
            },
            password_update_required: info["password_update_required"].as_bool().unwrap_or(false),
        })
    }
}
