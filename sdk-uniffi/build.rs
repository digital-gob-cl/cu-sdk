//! Lets the Alpine wheel find the `libgcc_s` that maturin bundles with it.

fn main() {
    println!("cargo::rerun-if-changed=build.rs");
    // maturin points one directory up, but the binding sits two below `claveunica.libs`.
    if std::env::var("CARGO_CFG_TARGET_ENV").is_ok_and(|env| env == "musl") {
        println!("cargo::rustc-link-arg-cdylib=-Wl,-rpath,$ORIGIN/../../claveunica.libs");
    }
}
