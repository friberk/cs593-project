//! Asking an engine whether it is up.

use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Health {
    /// It answered an authenticated health check, healthy (200) or degraded (503).
    Running,
    Unreachable,
}

pub trait HealthChecker {
    fn check(&self, url: &str, token: &str) -> Health;
}

/// `GET <url>/api/health` with the bearer token. `Running` for a 200 or 503 whose body is a JSON
/// object; anything else, including a 401 for a wrong token, is `Unreachable`.
pub struct UreqHealthChecker {
    agent: ureq::Agent,
}

impl UreqHealthChecker {
    pub fn new() -> Self {
        let config = ureq::Agent::config_builder()
            .timeout_global(Some(Duration::from_secs(1)))
            // The engine is on 127.0.0.1: a redirect or a proxy could only carry the token away.
            .max_redirects(0)
            .proxy(None)
            .http_status_as_error(false)
            .build();
        Self {
            agent: ureq::Agent::new_with_config(config),
        }
    }
}

impl HealthChecker for UreqHealthChecker {
    fn check(&self, url: &str, token: &str) -> Health {
        let response = self
            .agent
            .get(format!("{url}/api/health"))
            .header("Authorization", format!("Bearer {token}"))
            .call();
        let Ok(mut response) = response else {
            return Health::Unreachable;
        };
        if !matches!(response.status().as_u16(), 200 | 503) {
            return Health::Unreachable;
        }
        let is_json_object = response.body_mut().read_to_string().is_ok_and(|body| {
            serde_json::from_str::<serde_json::Value>(&body).is_ok_and(|value| value.is_object())
        });
        if is_json_object {
            Health::Running
        } else {
            Health::Unreachable
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::fakes::run_ignored_test;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread::{self, JoinHandle};
    use std::time::{Duration, Instant};

    const OK_JSON: &str = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\
        Content-Length: 15\r\nConnection: close\r\n\r\n{\"status\":\"ok\"}";

    /// Answers one request with `response` and hands back the request it read.
    fn serve_once(response: &'static str) -> (String, JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let handle = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = Vec::new();
            let mut buf = [0u8; 1024];
            while !request.ends_with(b"\r\n\r\n") {
                let n = stream.read(&mut buf).unwrap();
                if n == 0 {
                    break;
                }
                request.extend_from_slice(&buf[..n]);
            }
            stream.write_all(response.as_bytes()).unwrap();
            String::from_utf8(request).unwrap()
        });
        (url, handle)
    }

    #[test]
    fn an_authenticated_200_with_json_is_running() {
        let (url, server) = serve_once(OK_JSON);
        assert_eq!(
            UreqHealthChecker::new().check(&url, "tok-1"),
            Health::Running
        );
        let request = server.join().unwrap().to_ascii_lowercase();
        assert!(request.starts_with("get /api/health "), "{request}");
        assert!(
            request.contains("authorization: bearer tok-1\r\n"),
            "{request}"
        );
    }

    #[test]
    fn a_degraded_503_with_json_is_running() {
        let (url, _server) = serve_once(
            "HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\n\
             Content-Length: 21\r\nConnection: close\r\n\r\n{\"status\":\"degraded\"}",
        );
        assert_eq!(UreqHealthChecker::new().check(&url, "t"), Health::Running);
    }

    #[test]
    fn a_401_is_unreachable() {
        let (url, _server) = serve_once(
            "HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\n\
             Content-Length: 2\r\nConnection: close\r\n\r\n{}",
        );
        assert_eq!(
            UreqHealthChecker::new().check(&url, "t"),
            Health::Unreachable
        );
    }

    #[test]
    fn a_200_without_json_is_unreachable() {
        let (url, _server) = serve_once(
            "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\
             Content-Length: 5\r\nConnection: close\r\n\r\n<html",
        );
        assert_eq!(
            UreqHealthChecker::new().check(&url, "t"),
            Health::Unreachable
        );
    }

    #[test]
    fn a_200_with_json_that_is_not_an_object_is_unreachable() {
        // A stray local service answering `[]` or `5` is not the engine.
        for response in [
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\
             Content-Length: 2\r\nConnection: close\r\n\r\n[]",
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\
             Content-Length: 1\r\nConnection: close\r\n\r\n5",
        ] {
            let (url, _server) = serve_once(response);
            assert_eq!(
                UreqHealthChecker::new().check(&url, "t"),
                Health::Unreachable,
                "{response}"
            );
        }
    }

    #[test]
    fn a_redirect_is_never_followed() {
        let elsewhere = TcpListener::bind("127.0.0.1:0").unwrap();
        elsewhere.set_nonblocking(true).unwrap();
        let response: &'static str = format!(
            "HTTP/1.1 302 Found\r\nLocation: http://{}/api/health\r\n\
             Content-Length: 0\r\nConnection: close\r\n\r\n",
            elsewhere.local_addr().unwrap()
        )
        .leak();
        let (url, _server) = serve_once(response);
        assert_eq!(
            UreqHealthChecker::new().check(&url, "t"),
            Health::Unreachable
        );
        assert!(
            elsewhere.accept().is_err(),
            "the redirect target was contacted"
        );
    }

    #[test]
    fn nothing_listening_is_unreachable() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        drop(listener);
        assert_eq!(
            UreqHealthChecker::new().check(&url, "t"),
            Health::Unreachable
        );
    }

    #[test]
    fn a_silent_engine_times_out_after_a_second() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let started = Instant::now();
        assert_eq!(
            UreqHealthChecker::new().check(&url, "t"),
            Health::Unreachable
        );
        let took = started.elapsed();
        assert!(took >= Duration::from_millis(900), "{took:?}");
        assert!(took < Duration::from_secs(3), "{took:?}");
    }

    #[test]
    fn a_proxy_in_the_environment_never_sees_the_token() {
        // Re-run this test binary with proxy variables set, rather than mutating this process's
        // environment under parallel tests.
        let proxy = TcpListener::bind("127.0.0.1:0").unwrap();
        proxy.set_nonblocking(true).unwrap();
        let proxy_url = format!("http://{}", proxy.local_addr().unwrap());
        let (url, _server) = serve_once(OK_JSON);
        run_ignored_test("engine::health::tests::check_under_a_proxy", |child| {
            child
                .env("MAGE_TEST_HEALTH_URL", &url)
                .env_remove("NO_PROXY")
                .env_remove("no_proxy");
            for key in ["HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"] {
                child.env(key, &proxy_url);
            }
        });
        assert!(proxy.accept().is_err(), "the proxy was contacted");
    }

    #[test]
    #[ignore = "run by a_proxy_in_the_environment_never_sees_the_token"]
    fn check_under_a_proxy() {
        let url = std::env::var("MAGE_TEST_HEALTH_URL").unwrap();
        assert_eq!(UreqHealthChecker::new().check(&url, "t"), Health::Running);
    }
}
