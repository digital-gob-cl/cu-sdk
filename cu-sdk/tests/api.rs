use cu_sdk::{
    Client, Config, Error, Identity, LOGIN_COMPLETION_TIMEOUT, PROVIDER_REQUEST_TIMEOUT,
    read_cookie,
};
use std::{collections::HashSet, time::Duration};
use url::Url;

#[tokio::test]
async fn production_api_binds_denial_without_contacting_the_provider() {
    assert_eq!(PROVIDER_REQUEST_TIMEOUT, Duration::from_secs(10));
    assert_eq!(LOGIN_COMPLETION_TIMEOUT, Duration::from_secs(20));
    let client = Client::new(
        Config {
            client_id: "test-id".into(),
            redirect_uri: "https://example.gob.cl/callback".into(),
            post_logout_uris: vec!["https://example.gob.cl/".into()],
            cookie_name: "__Host-cu_state".into(),
        },
        "synthetic-secret".into(),
    )
    .unwrap();
    let mut states = HashSet::new();
    for _ in 0..32 {
        let login = client.begin_login().unwrap();
        let url = Url::parse(login.authorization_url()).unwrap();
        let state = url
            .query_pairs()
            .find(|(key, _)| key == "state")
            .unwrap()
            .1
            .into_owned();
        assert_eq!(state.len(), 43);
        assert!(states.insert(state.clone()));
        let cookie = login.set_cookie().split(';').next().unwrap();
        let browser_secret = cookie.strip_prefix("__Host-cu_state=").unwrap();
        assert_ne!(browser_secret, state);
        for secret in [browser_secret, &state] {
            assert!(!login.server_record().contains(secret));
            assert!(!format!("{login:?}").contains(secret));
        }
        assert!(!login.authorization_url().contains(browser_secret));
        let forged = format!("__Host-cu_state={state}");
        assert!(matches!(
            client
                .bind_callback_from_cookies(&format!("state={state}&code=x"), [forged.as_bytes()]),
            Err(Error::InvalidState)
        ));
        let bound = client
            .bind_callback_from_cookies(
                &format!("state={state}&error=access_denied&code=never-exchanged"),
                [cookie.as_bytes()],
            )
            .unwrap();
        assert_eq!(bound.storage_key(), login.storage_key());
        assert_eq!(
            client.complete_login(bound, login.server_record()).await,
            Err(Error::AccessDenied)
        );
    }
}

#[test]
fn builder_rejects_fractional_seconds_instead_of_rounding() {
    let builder = || {
        Client::builder(
            Config::new(
                "test-id".into(),
                "https://example.gob.cl/callback".into(),
                "https://example.gob.cl/".into(),
            ),
            "synthetic-secret".into(),
        )
    };
    for (client, expected) in [
        (
            builder().flow_lifetime(Duration::from_millis(600_001)),
            "flow_lifetime_seconds",
        ),
        (
            builder().provider_timeout(Duration::from_millis(1_500)),
            "provider_timeout_seconds",
        ),
    ] {
        assert!(matches!(client.build(), Err(Error::InvalidConfiguration {
            field, reason: "OutOfRange"
        }) if field == expected));
    }
}

#[test]
fn cookie_names_match_byte_for_byte_after_any_unicode_character() {
    for character in '\0'..=char::MAX {
        let header = format!("a=1; {character}__Host-x=v");
        let expected = matches!(character, ' ' | '\t' | ';').then_some("v");
        assert_eq!(
            read_cookie([header.as_bytes()], "__Host-x"),
            expected,
            "{character:?}"
        );
    }
    let split = [b"a=\xff".as_slice(), b"__Host-x=v"];
    assert_eq!(read_cookie(split, "__Host-x"), Some("v"));
    assert_eq!(read_cookie([split[1], split[1]], "__Host-x"), None);
}

#[test]
fn logout_requires_a_default_and_preserves_configured_order() {
    let mut config = Config::new(
        "test-id".into(),
        "https://example.gob.cl/callback".into(),
        "https://example.gob.cl/auth/failed".into(),
    );
    config
        .post_logout_uris
        .push("https://example.gob.cl/".into());
    let client = Client::new(config.clone(), "synthetic-secret".into()).unwrap();
    assert_eq!(
        client.logout_url(),
        client.logout_url_to(&config.post_logout_uris[0]).unwrap()
    );
    assert_ne!(
        client.logout_url(),
        client.logout_url_to(&config.post_logout_uris[1]).unwrap()
    );
    config.post_logout_uris.clear();
    assert!(matches!(
        Client::new(config, "synthetic-secret".into()),
        Err(Error::InvalidConfiguration {
            field: "post_logout_uris",
            reason: "Required"
        })
    ));
}

#[test]
fn userinfo_cannot_replace_run_with_sub_or_unverified_id_token() {
    let body = br#"{"sub":"12345678-5","id_token":"unverified"}"#;
    assert_eq!(Identity::from_userinfo(body), Err(Error::InvalidIdentity));
    let body = br#"{"sub":"someone-else","RolUnico":{"numero":"10000013","DV":"k","tipo":"run"}}"#;
    assert_eq!(
        Identity::from_userinfo(body).unwrap().run.as_str(),
        "10000013-K"
    );
}

#[test]
fn password_status_does_not_change_the_identity_contract() {
    let body = br#"{"RolUnico":{"numero":10000013,"DV":"K","tipo":"RUN"},"password_update_required":true}"#;
    let identity = Identity::from_userinfo(body).unwrap();
    let result = cu_sdk::LoginDetails::from_userinfo(body).unwrap();
    assert!(result.password_update_required);
    assert_eq!(result.identity, identity);
    assert_eq!(
        identity,
        Identity {
            run: cu_sdk::Run::parse("10000013-K").unwrap(),
            nombres: vec![],
            apellidos: vec![],
        }
    );
    assert_eq!(
        serde_json::to_value(identity).unwrap(),
        serde_json::json!({
            "run": "10000013-K", "nombres": [], "apellidos": []
        })
    );
}
