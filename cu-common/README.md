# cu-common

Shared ClaveÚnica data types for [`cu-sdk`](https://crates.io/crates/cu-sdk): the validated `Run`, the `Identity` returned after login, and the `Error` categories. Debug output and error messages never contain provider data. It has no networking or async runtime dependencies.

Applications normally depend on `cu-sdk`, which re-exports these types as `cu_sdk::{Error, Identity, Run}`. Depend on `cu-common` directly only to validate or store these types without the HTTP client.
