//! Public API consumer used by the cross-language installed-package contract harness.

use cu_sdk::{Client, Config, Error, Run, read_cookie};
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    io::{self, BufRead},
    time::Duration,
};

#[tokio::main]
async fn main() {
    let mut clients = HashMap::new();
    let mut callbacks = HashMap::new();
    let mut serial = 0u64;
    for line in io::stdin().lock().lines() {
        let input: Value = serde_json::from_str(&line.unwrap()).unwrap();
        let text = |field: &str| input[field].as_str().unwrap_or_default();
        let result: Result<Value, Error> = async {
            match text("op") {
                "new" => {
                    let mut config = Config::new(text("clientId").into(), text("redirect").into(), text("logout").into());
                    if let Some(uris) = input["additionalLogoutUris"].as_array() {
                        config.post_logout_uris.extend(uris.iter().map(|uri| uri.as_str().unwrap().to_owned()));
                    }
                    if let Some(name) = input["cookieName"].as_str() { config.cookie_name = name.into(); }
                    let mut builder = Client::builder(config, text("secret").into());
                    if let Some(origin) = input["providerOrigin"].as_str() { builder = builder.provider_origin(origin); }
                    if let Some(seconds) = input["flowLifetimeSeconds"].as_u64() { builder = builder.flow_lifetime(Duration::from_secs(seconds)); }
                    if let Some(seconds) = input["providerTimeoutSeconds"].as_u64() { builder = builder.provider_timeout(Duration::from_secs(seconds)); }
                    #[cfg(cu_test)]
                    let client = if let Some(origin) = input["origin"].as_str() {
                        builder.build_for_testing(origin.into(), input["time"].as_u64())?
                    } else { builder.build()? };
                    #[cfg(not(cu_test))]
                    let client = builder.build()?;
                    serial += 1;
                    clients.insert(serial, client);
                    Ok(json!({"client": serial, "testApi": cfg!(cu_test)}))
                }
                "cookie" => {
                    let header: Vec<u8> = text("header").chars().map(|c| u8::try_from(c).unwrap()).collect();
                    Ok(json!({"value": read_cookie([header.as_slice()], "__Host-cu_state")}))
                }
                "run" => Ok(json!({"run": Run::parse(text("value"))?})),
                operation => {
                    let client = clients.get(&input["client"].as_u64().unwrap()).unwrap();
                    match operation {
                        "begin" => {
                            let flow = client.begin_login()?;
                            Ok(json!({"url": flow.authorization_url(), "cookie": flow.set_cookie(), "key": flow.storage_key(), "expiry": flow.expires_at(), "record": flow.server_record(), "implicit": format!("{flow:?}")}))
                        }
                        "bind" => {
                            let callback = client.bind_callback_from_cookies(text("query"), [text("cookie").as_bytes()])?;
                            serial += 1;
                            let result = json!({"callback": serial, "key": callback.storage_key(), "implicit": format!("{callback:?}")});
                            callbacks.insert(serial, callback);
                            Ok(result)
                        }
                        "complete" => {
                            let callback = callbacks.remove(&input["callback"].as_u64().unwrap()).ok_or(Error::ExpiredOrUsedFlow)?;
                            let result = client.complete_login_with_details(callback, text("record")).await?;
                            let mut identity = serde_json::to_value(result.identity).unwrap();
                            identity["password_update_required"] = result.password_update_required.into();
                            Ok(identity)
                        }
                        "logout" => Ok(json!({"url": client.logout_url(), "cookie": client.clear_cookie()})),
                        "logoutTo" => Ok(json!({"url": client.logout_url_to(text("destination"))?})),
                        _ => panic!("unknown test operation"),
                    }
                }
            }
        }.await;
        println!(
            "{}",
            result.unwrap_or_else(
                |error| json!({"error": error.code(), "message": error.to_string(), "field": error.field(), "reason": error.reason()})
            )
        );
    }
}
