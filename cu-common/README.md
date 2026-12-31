# cu-common

[![crates.io](https://img.shields.io/crates/v/cu-common.svg)](https://crates.io/crates/cu-common)
[![docs.rs](https://img.shields.io/docsrs/cu-common)](https://docs.rs/cu-common)

Use [`cu-sdk`](https://crates.io/crates/cu-sdk) for login. It re-exports all four types from this crate:

- `Run` validates the number and check digit.
- `Identity` holds the RUN, given names, and family names.
- `LoginDetails` pairs the identity with the password update requirement for this login.
- `Error` identifies what failed without exposing provider data.

Depend on `cu-common` directly if you only need to validate a RUN or store an identity. It requires neither an HTTP client nor an async runtime.
