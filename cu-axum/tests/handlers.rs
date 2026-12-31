use axum::{
    body::Body,
    extract::Request,
    http::{HeaderValue, StatusCode, header, request::Parts},
};
use cu_axum::{AuthEvent, Handlers, Host, HostError, LoginResult, LogoutResult, StoredFlow};
use cu_sdk::{Client, Config, Identity, Login};
use std::{collections::HashMap, num::NonZeroUsize, sync::Arc};
use tokio::sync::{Mutex, Notify, Semaphore};

// A real in-memory store with a paused transaction. HTTP/SQLite and provider
// success/rollback coverage lives in the independent consumer and host suites.
struct Store {
    rows: Mutex<HashMap<String, String>>,
    taking: Notify,
    commit: Semaphore,
}

impl Host for Store {
    type Context = ();
    async fn insert(&self, login: &Login, _: &Parts) -> Result<bool, HostError> {
        self.rows.lock().await.insert(
            login.storage_key().to_owned(),
            login.server_record().to_owned(),
        );
        Ok(true)
    }
    async fn take(&self, key: &str, _: u64) -> Result<Option<StoredFlow<()>>, HostError> {
        self.taking.notify_one();
        self.commit.acquire().await.unwrap().forget();
        Ok(self.rows.lock().await.remove(key).map(|record| StoredFlow {
            record,
            context: (),
        }))
    }
    async fn on_authenticated(
        &self,
        _: Identity,
        _: Request,
        _: (),
    ) -> Result<LoginResult, HostError> {
        Ok(LoginResult::Denied)
    }
    async fn on_logout(&self, _: Request) -> Result<LogoutResult, HostError> {
        Ok(LogoutResult::Forbidden)
    }
}

#[tokio::test]
async fn binding_capacity_and_cancel_preserve_the_pending_flow() {
    let client = Arc::new(
        Client::new(
            Config::new(
                "synthetic-id".into(),
                "https://example.gob.cl/callback".into(),
                "https://example.gob.cl/".into(),
            ),
            "synthetic-secret".into(),
        )
        .unwrap(),
    );
    let store = Arc::new(Store {
        rows: Mutex::new(HashMap::new()),
        taking: Notify::new(),
        commit: Semaphore::new(0),
    });
    let auth = Arc::new(Handlers::new(
        client,
        store.clone(),
        NonZeroUsize::new(1).unwrap(),
    ));
    let login = auth.login(Request::new(Body::empty())).await;
    assert_eq!(login.status(), StatusCode::SEE_OTHER);
    let first_record = store.rows.lock().await.values().next().unwrap().clone();
    let cookie = login.headers()[header::SET_COOKIE]
        .to_str()
        .unwrap()
        .split(';')
        .next()
        .unwrap()
        .to_owned();
    let location = login.headers()[header::LOCATION].to_str().unwrap();
    let (_, state) = location.split_once("&state=").unwrap();
    let state = state.split('&').next().unwrap();
    let uri = format!("/callback?state={state}&error=access_denied");
    let callback = || {
        Request::builder()
            .uri(&uri)
            .header(
                header::COOKIE,
                HeaderValue::from_bytes(b"other=\xff").unwrap(),
            )
            .header(header::COOKIE, &cookie)
            .body(Body::empty())
            .unwrap()
    };
    let event = login.extensions().get::<AuthEvent>().unwrap();
    assert_eq!(login.headers()["x-request-id"], event.request_id);
    assert!(!format!("{event:?}").contains(state));

    for cookies in [
        [cookie.as_bytes(), b"; ", cookie.as_bytes()].concat(),
        [b"\xa0", cookie.as_bytes()].concat(),
        [b"\x85", cookie.as_bytes()].concat(),
        [b"\xc2\xa0", cookie.as_bytes()].concat(),
    ] {
        let mut request = callback();
        request
            .headers_mut()
            .insert(header::COOKIE, HeaderValue::from_bytes(&cookies).unwrap());
        let response =
            tokio::time::timeout(std::time::Duration::from_secs(2), auth.callback(request))
                .await
                .unwrap();
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        assert!(!response.headers().contains_key(header::SET_COOKIE));
    }
    let response = auth
        .login(
            Request::builder()
                .method("POST")
                .body(Body::empty())
                .unwrap(),
        )
        .await;
    assert_eq!(response.status(), StatusCode::METHOD_NOT_ALLOWED);
    assert_eq!(response.headers()[header::ALLOW], "GET");
    assert_eq!(store.rows.lock().await.len(), 1);
    // The same requests as SITES in tests/provider.py.
    for (site, mode, destination, status) in [
        ("same-site", "no-cors", "image", 403),
        ("cross-site", "no-cors", "script", 403),
        ("same-site", "navigate", "iframe", 403),
        ("cross-site", "navigate", "document", 303),
        ("cross-site", "navigate", "empty", 303),
        ("same-origin", "same-origin", "empty", 303),
        ("none", "navigate", "document", 303),
    ] {
        let before = store.rows.lock().await.len();
        let request = Request::builder()
            .header("sec-fetch-site", site)
            .header("sec-fetch-mode", mode)
            .header("sec-fetch-dest", destination)
            .body(Body::empty())
            .unwrap();
        let response = auth.login(request).await;
        assert_eq!(
            response.status().as_u16(),
            status,
            "{site} {mode} {destination}"
        );
        let started = usize::from(status == 303);
        assert_eq!(store.rows.lock().await.len(), before + started);
    }
    store
        .rows
        .lock()
        .await
        .retain(|_, record| *record == first_record);

    let pending_request = callback();
    let pending_auth = auth.clone();
    let pending = tokio::spawn(async move { pending_auth.callback(pending_request).await });
    tokio::time::timeout(std::time::Duration::from_secs(2), store.taking.notified())
        .await
        .unwrap();
    let busy = auth.callback(callback()).await;
    assert_eq!(busy.status(), StatusCode::SERVICE_UNAVAILABLE);
    assert!(!busy.headers().contains_key(header::SET_COOKIE));
    assert_eq!(store.rows.lock().await.len(), 1);
    pending.abort();
    assert!(pending.await.unwrap_err().is_cancelled());
    store.commit.add_permits(1);
    let response =
        tokio::time::timeout(std::time::Duration::from_secs(2), auth.callback(callback()))
            .await
            .unwrap();
    assert_eq!(response.status(), StatusCode::SEE_OTHER);
    assert!(
        response.headers()[header::LOCATION]
            .to_str()
            .unwrap()
            .starts_with("https://accounts.claveunica.gob.cl/api/v1/accounts/app/logout?")
    );
    assert!(store.rows.lock().await.is_empty());
    assert_eq!(
        response.extensions().get::<AuthEvent>().unwrap().code,
        Some("AccessDenied")
    );
}
