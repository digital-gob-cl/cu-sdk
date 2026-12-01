# cu-common

[![crates.io](https://img.shields.io/crates/v/cu-common.svg)](https://crates.io/crates/cu-common)
[![docs.rs](https://img.shields.io/docsrs/cu-common)](https://docs.rs/cu-common)

Shared ClaveÚnica types for [`cu-sdk`](https://crates.io/crates/cu-sdk): the validated `Run`, the `Identity` you receive after login and the `Error` codes. Debug output and error messages never include provider data. The crate has no networking or async runtime.

Most applications use `cu-sdk`, which re-exports these types as `cu_sdk::{Error, Identity, Run}`. Depend on `cu-common` directly to validate or store these types without the HTTP client.
